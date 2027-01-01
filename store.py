"""Bounded event history with a single asynchronous SQLite writer."""

import asyncio
import json
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

from astrbot import logger

from .storage import expand_pool, pack_page, unpack_page

SPAN_PAGE = 512
MAX_COUNT = 500
MAX_BYTES = 64 * 1024 * 1024


class History:
    def __init__(self, path: Path):
        self.path = path
        self.index = {}
        self.pending = {}
        self.queue = asyncio.Queue(maxsize=16)
        self.worker = None
        self.revision = 0
        self.failures = 0

    def _read_index(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            self.path.chmod(0o600)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, started REAL,"
                " summary TEXT NOT NULL, payload BLOB NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS span_pages (event_id TEXT, page INTEGER,"
                " data BLOB NOT NULL, PRIMARY KEY(event_id, page)) WITHOUT ROWID"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS bookmarks (event_id TEXT, span INTEGER,"
                " edge TEXT, at INTEGER NOT NULL, seq INTEGER, name TEXT NOT NULL,"
                " PRIMARY KEY(event_id, span, edge)) WITHOUT ROWID"
            )
            # A running trace may have been interrupted before it was saved.
            conn.execute(
                "DELETE FROM bookmarks WHERE event_id NOT IN (SELECT id FROM events)"
            )
            return {
                key: json.loads(summary)
                for key, summary in conn.execute(
                    "SELECT id, summary FROM events ORDER BY started DESC"
                )
            }

    async def start(self):
        self.index = await asyncio.to_thread(self._read_index)
        self.worker = asyncio.create_task(self._write_loop())

    def enqueue(self, trace):
        if self.queue.full():
            self.failures += 1
            return
        self.pending[trace.id] = trace
        self.index[trace.id] = trace.summary()
        self.revision += 1
        self.queue.put_nowait(trace)

    def _save(self, trace):
        export = trace.export(packed=True)

        def encode(value):
            return zlib.compress(
                json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(), 3
            )

        pages = []
        spans = export["spans"]
        if export.get("poolCodec") == 1:
            definitions = {}
            for i in range(0, len(spans), SPAN_PAGE):
                page = pack_page(spans[i : i + SPAN_PAGE], definitions)
                pages.append((trace.id, i, encode(page)))
            export = {
                **export,
                "spans": [],
                "spanPages": len(pages),
                "functions": list(definitions),
            }
        payload = encode(export)
        # A very large timing-only trace must not evict every older event
        # just to be evicted itself. Report it via the normal failure counter.
        if len(payload) + sum(len(data) for _, _, data in pages) > MAX_BYTES:
            raise ValueError("Trace exceeds the entire compressed history budget")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO events VALUES (?,?,?,?)",
                (
                    trace.id,
                    trace.started,
                    json.dumps(export["info"], ensure_ascii=False),
                    payload,
                ),
            )
            conn.execute("DELETE FROM span_pages WHERE event_id=?", (trace.id,))
            conn.executemany("INSERT INTO span_pages VALUES (?,?,?)", pages)
            obsolete = []
            size = 0
            for i, (key, length) in enumerate(
                conn.execute(
                    "SELECT id, length(payload) + COALESCE((SELECT sum(length(data)) "
                    "FROM span_pages WHERE event_id = events.id), 0) "
                    "FROM events ORDER BY started DESC"
                )
            ):
                size += length
                if size > MAX_BYTES or i >= MAX_COUNT:
                    obsolete.append((key,))
            conn.executemany("DELETE FROM span_pages WHERE event_id=?", obsolete)
            conn.executemany("DELETE FROM bookmarks WHERE event_id=?", obsolete)
            conn.executemany("DELETE FROM events WHERE id=?", obsolete)
            return obsolete

    async def _write_loop(self):
        while True:
            trace = await self.queue.get()
            try:
                if trace is None:
                    return
                for (key,) in await asyncio.to_thread(self._save, trace):
                    self.index.pop(key, None)
                    self.revision += 1
            except Exception:
                self.index.pop(trace.id, None)
                self.revision += 1
                self.failures += 1
                logger.exception("Could not store event history")
            finally:
                if trace is not None:
                    self.pending.pop(trace.id, None)
                self.queue.task_done()

    def read(self, key, packed=False):
        with closing(sqlite3.connect(self.path)) as conn:
            # Read the manifest and pages from the same snapshot during eviction.
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT payload FROM events WHERE id=?", (key,)
            ).fetchone()
            if row:
                doc = json.loads(zlib.decompress(row[0]))
                count = doc.pop("spanPages", 0)
                definitions = doc.pop("functions", None)
                if count:
                    rows = conn.execute(
                        "SELECT page, data FROM span_pages WHERE event_id=? ORDER BY page",
                        (key,),
                    )
                    for offset, data in rows:
                        if offset != len(doc["spans"]):
                            return None
                        page = json.loads(zlib.decompress(data))
                        doc["spans"].extend(
                            unpack_page(page, definitions, offset)
                            if definitions is not None
                            else page
                        )
                        count -= 1
                    if count or len(doc["spans"]) != doc["info"]["spanCount"] + 1:
                        return None
                if not packed and doc.pop("poolCodec", None) == 1:
                    doc["pool"] = expand_pool(doc["pool"])
                return doc

    def bookmarks(self, key, change=None, live=False):
        """Read or update user annotations independently of the compressed trace."""
        with closing(sqlite3.connect(self.path)) as conn, conn:
            if change is not None:
                span, edge, at, seq, name = change
                conn.execute("BEGIN IMMEDIATE")
                if (
                    not live
                    and not conn.execute(
                        "SELECT 1 FROM events WHERE id=?", (key,)
                    ).fetchone()
                ):
                    return None
                if name is None:
                    conn.execute(
                        "DELETE FROM bookmarks WHERE event_id=? AND span=? AND edge=?",
                        (key, span, edge),
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO bookmarks VALUES (?,?,?,?,?,?)",
                        (key, span, edge, at, seq, name),
                    )
            conn.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT span, edge, at, seq, name FROM bookmarks "
                    "WHERE event_id=? ORDER BY at, seq, span, edge",
                    (key,),
                )
            ]

    def _delete_all(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("DELETE FROM bookmarks")
            conn.execute("DELETE FROM span_pages")
            conn.execute("DELETE FROM events")

    async def clear(self):
        await self.queue.join()
        await asyncio.to_thread(self._delete_all)
        self.index.clear()
        self.revision += 1
        self.failures = 0

    async def close(self):
        if self.worker:
            await self.queue.put(None)
            await self.worker
            self.worker = None
