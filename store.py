"""Bounded event history with a single asynchronous SQLite writer."""

import asyncio
import json
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

from astrbot import logger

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
        export = trace.export()

        def encode(value):
            return zlib.compress(
                json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(), 3
            )

        pages = []
        spans = export["spans"]
        if export["info"].get("schema") == 3 and len(spans) > SPAN_PAGE:
            pages = [
                (trace.id, i, encode(spans[i : i + SPAN_PAGE]))
                for i in range(0, len(spans), SPAN_PAGE)
            ]
            export = {**export, "spans": [], "spanPages": len(pages)}
        payload = encode(export)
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

    def read(self, key):
        with closing(sqlite3.connect(self.path)) as conn:
            # Read the manifest and pages from the same snapshot during eviction.
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT payload FROM events WHERE id=?", (key,)
            ).fetchone()
            if row:
                doc = json.loads(zlib.decompress(row[0]))
                count = doc.pop("spanPages", 0)
                if count:
                    rows = conn.execute(
                        "SELECT page, data FROM span_pages WHERE event_id=? ORDER BY page",
                        (key,),
                    )
                    for offset, data in rows:
                        if offset != len(doc["spans"]):
                            return None
                        doc["spans"].extend(json.loads(zlib.decompress(data)))
                        count -= 1
                    if count or len(doc["spans"]) != doc["info"]["spanCount"] + 1:
                        return None
                return doc

    def _delete_all(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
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
