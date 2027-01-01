"""Additional offline acceptance checks for sampling and the shared storage format."""

import asyncio
import json
import sqlite3
import sys
import zlib
from contextlib import closing
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

from astrbot.core.agent.message import Message
from astrbot.core.db.conversation import persistent_messages
from astrbot.core.db.po import Conversation


def check_pool(storage):
    pool = storage.Pool(65536)
    repeated = "shared long field" * 120
    base = {"field" + str(i): i for i in range(25)}
    base.update(messages=[{"role": "user", "content": repeated}] * 32, flag=True)
    versions = []
    for i in range(40):
        state = {**base, "counter": i}
        if i > 3:
            del state["field1"]
        if i > 15:
            state["flag"] = 1
        versions.append((pool.put(state, oid=3), state))
    assert max(pool.depths) == 15
    assert sum(v == repeated for v in pool.records) == 1
    assert len(storage.encode(pool.records)) < 65536
    size, length = pool.size, len(pool.records)
    assert pool.put({"unique": ["x" * 128, "x" * 70000]}) == 0
    assert (pool.size, len(pool.records)) == (size, length)
    data = storage.expand_pool(json.loads(storage.encode(pool.records)))
    for ref, expected in versions:
        assert data[ref] == expected and type(data[ref]["flag"]) is type(
            expected["flag"]
        )
    assert pool.put(base["messages"][0]) == pool.put(base["messages"][1])
    print("SHARING_OK", len(versions), pool.size)


def check_text(Capture, Trace, event):
    prefix = "内容" * 2048
    t = Trace(event("text", 175), Capture.parse("full"))
    assert t.objects.copy(prefix) == prefix
    for i, tail in enumerate(("A", "A", "B")):
        text = t.objects.copy(prefix + tail)
        assert text == {"$state": "已截断", "preview": prefix + "…", "length": 4097}
        t.save({"text": text, "i": i})
    assert t.data.records.count(prefix + "…") == 1
    assert t.summary()["omissions"] == {"长文本": 3}
    assert t.summary()["distinctOmissions"] == {"长文本": 2}
    t.finish()
    assert t.summary()["distinctOmissions"]["长文本"] == 2

    t = Trace(event("text", 176), Capture.parse("full", {"textLimit": 2}))
    assert t.objects.copy("好🌟") == "好🌟"
    assert t.objects.copy("好🌟a")["preview"] == "好🌟…"
    t.finish()

    policy = Capture.parse("full", {"truncateText": False, "textLimit": 2})
    t = Trace(event("text", 177), policy)
    assert t.objects.copy(prefix + "A") == prefix + "A"
    assert "TOKEN_VALUE" not in t.objects.copy(prefix + " token=TOKEN_VALUE")
    assert t.objects.copy("x" * (policy.limit + 1))["$state"] == "超出快照预算"
    assert "长文本" not in t.omissions
    payload = "U0VDUkVU" * 900

    def _decode_base64_payload(payload):
        s = t.begin(
            0,
            "function",
            "_decode_base64_payload",
            frame=sys._getframe(),
            detached=True,
        )
        t.end(s, frame=sys._getframe())
        return s

    s = _decode_base64_payload(payload)
    for k in ("bound", "boundAfter"):
        media = t.export()["pool"][s[k]]["payload"]
        assert media["$type"] == "Base64" and media["length"] == len(payload)
    for value in (
        "data:image/png;base64," + payload,
        "base64://" + payload,
        "iVBORw0KGgo" + payload,
    ):
        media = t.objects.copy(value)
        assert media["$state"] == "媒体已省略" and media["length"] == len(value)
        t.save(media)
    t.save(t.objects.copy({"base64_data": payload}))
    assert t.summary()["distinctOmissions"]["媒体数据"] == 4
    assert t.omissions["媒体数据"] == 6
    media = t.objects.copy({"data_url": "data:image/png;base64," + payload})["data_url"]
    assert media["$type"] == "image/png" and media["length"] == len(payload) + 22
    inline = t.objects.copy("start (data:image/png;base64," + payload + ") end")
    assert inline == "start (<image/png · 7222 字符>) end"
    assert t.summary()["distinctOmissions"]["媒体数据"] == 4
    assert t.omissions["媒体数据"] == 8
    assert t.objects.copy(payload)["$state"] == "媒体已省略"
    assert t.objects.copy(b"secret")["length"] == 6
    assert t.objects.copy({"api_key": payload})["api_key"]["$state"] == "已脱敏"
    assert payload[:30] not in json.dumps(t.export())
    t.interrupt("test timeout")
    t.finish()
    assert t.summary()["earlyStop"] == "test timeout"
    t = Trace(
        event("large", 178),
        Capture.parse("full", {"truncateText": False, "limit": 65536}),
    )
    version = t.save(t.objects.copy({"huge": "好" * 30000, "kept": True}))
    assert version and t.export()["pool"][version]["kept"]
    assert t.omissions == {"单段文本超过快照预算": 1}
    t.finish()
    print("TEXT_LIMITS_OK")


async def check_snapshots(core, tracer, history, event):
    mod = type(tracer).__module__.rsplit(".", 1)[0]
    Capture = import_module(mod + ".capture").Capture
    Trace = import_module(mod + ".trace").Trace
    storage = import_module(mod + ".storage")
    check_pool(storage)
    check_text(Capture, Trace, event)

    # schema 3 records from before the shared codec used plain span pages.
    legacy = {
        "info": {"schema": 3, "spanCount": 1},
        "pool": [None, "old"],
        "spans": [{"id": 0}, {"id": 1}],
    }
    manifest = {**legacy, "spans": [], "spanPages": 1}
    with closing(sqlite3.connect(history.path)) as db, db:
        db.execute(
            "INSERT INTO events VALUES ('old-page',0,'{}',?)",
            (zlib.compress(storage.encode(manifest)),),
        )
        db.execute(
            "INSERT INTO span_pages VALUES ('old-page',0,?)",
            (zlib.compress(storage.encode(legacy["spans"])),),
        )
    assert history.read("old-page") == history.read("old-page", True) == legacy
    await history.clear()
    print("LEGACY_PAGES_OK")

    e = event("repeat", 177)
    t = Trace(e, Capture.parse("learn"))

    def change(data, edit):
        s = t.begin(0, "function", "example", frame=sys._getframe(), detached=True)
        assert s["snapshot"] == "candidate" and "bound" not in s
        if edit:
            data.append(3)
        t.end(s, frame=sys._getframe(), result=0)
        return s

    equal = change([1], False)
    assert equal["snapshot"] == "discarded" and len(t.data.records) == 1
    assert equal["in"]["seq"] < equal["out"]["seq"] and "versions" not in equal["out"]
    changed = change([1], True)
    p = t.export()["pool"]
    assert changed["snapshot"] == "change"
    assert p[changed["bound"]]["data"] == [1] and p[changed["boundAfter"]]["data"] == [
        1,
        3,
    ]
    assert t.objects.temporary == 0
    t.finish()

    old = [
        {"role": "user", "content": [{"type": "text", "text": f"OMIT-ME-{i:05d}"}]}
        for i in range(1024)
    ]
    current = [
        {"role": "user", "content": "NEW_INPUT"},
        {"role": "tool", "content": "NEW_TOOL", "tool_call_id": "c"},
    ]
    for scope in ("turn", "recent", "all"):
        t = Trace(e, Capture.parse("full", {"history": scope, "recent": 2}))
        h = t.objects.history
        entries = [{"id": str(i), "message": m} for i, m in enumerate(old)]
        h.observe(
            {"name": "ConversationStore.read_for_execution", "id": 1},
            None,
            "out",
            (None, SimpleNamespace(entries=entries)),
        )
        values = [{"role": "system", "content": "NEW_SYSTEM"}, *old, *current]
        point = t.message_snapshot(values)
        assert (
            point["historyOmitted"] == {"turn": 1024, "recent": 1022, "all": 0}[scope]
        )
        for v in (
            {"entries": entries, "contexts": values},
            (old[0],),
            old[1]["content"][0],
            Message.model_validate(old[0]),
            old[0]["content"][0]["text"],
            Conversation("lab", "u", "id", json.dumps(old)),
        ):
            t.save(t.objects.copy(v))
        exported = json.dumps(t.export(packed=True))
        assert ("OMIT-ME-00000" in exported) == (scope == "all")
        assert ("OMIT-ME-01023" in exported) == (scope != "turn")
        assert "NEW_INPUT" in exported and "NEW_TOOL" in exported
        assert t.objects.copy({"prompt": "OMIT-ME-00000"})["prompt"] == "OMIT-ME-00000"
        if scope == "turn":
            assert h.legacy(json.dumps([*old, *current])) == (current, len(old))
            assert h.filter([*old, old[0]]) == ([old[0]], len(old))
            assert h.filter([current[0], old[-1], current[1]]) == (current, 1)
            assert h.filter([{"role": "assistant", "content": "new summary"}])[1] == 0
            t.objects.select_turn({"turnId": "child", "name": "task", "parent": 0})
            assert not t.objects.history.old
        t.finish()
    print("TURN_HISTORY_OK")

    # Exhaust ordinary data, then create a new reply. Both its own version
    # and the event pointing at it must survive into the terminal stage.
    e = event("tail", 178)
    t = Trace(e, Capture.parse("learn", {"limit": 65536}))
    for _ in range(2):
        assert not t.save("x" * 70000)
    assert t.summary()["distinctOmissions"] == {"快照字节": 1}
    assert t.omissions == {"快照字节": 2}
    for i in range(200):
        t.save(str(i) * 1024)
    assert t.omissions.get("快照字节")
    e.set_result(e.plain_result("FINAL_REPLY"))
    s = t.begin(0, "stage", "RespondStage.process")
    t.end(s)
    t.finish()
    pool = t.export()["pool"]
    assert pool[pool[s["before"]]["_result"]["$v"]]["chain"][0]["text"] == "FINAL_REPLY"
    assert t.data.size <= 65536
    print("RESERVED_TAIL_OK")

    for mode, config in (
        ("learn", {}),
        ("full", {}),
        (
            "custom",
            {
                "options": ["plugins", "event", "arguments"],
                "scope": "custom",
                "includeKey": True,
            },
        ),
    ):
        tracer.configure(True, mode, config)
        e = event("/byyield", 179)
        e.test_history = old[:6]
        core.event_queue.put_nowait(e)
        await asyncio.sleep(0)
        await asyncio.gather(*core.event_bus._pending_tasks)
        await history.queue.join()
        assert len(history.index) == 1
        key = next(iter(history.index))
        d = history.read(key)
        packed = history.read(key, True)
        if mode == "learn":
            Path("/lab/packed.json").write_text(json.dumps(packed))
        assert packed.pop("poolCodec") == 1
        packed["pool"] = storage.expand_pool(packed["pool"])
        assert d == packed and not d["info"]["probeErrors"], d["info"]
        assert "OMIT-ME-" not in json.dumps(d)
        assert not d["info"]["omissions"], d["info"]
        spans = d["spans"]
        helper = next(s for s in spans if s["name"] == "Message.serialize")
        reader = next(s for s in spans if s["name"] == "AstrMessageEvent.get_messages")
        assert reader["snapshot"] == ("custom" if mode == "full" else "helper")
        assert reader["in"]["seq"] < reader["out"]["seq"]
        if mode == "full":
            assert helper["snapshot"] == "custom" and helper["in"]["versions"]
        else:
            assert helper["snapshot"] == "helper" and "versions" not in helper["in"]
        assert any(
            s["name"] == "AstrMessageEvent.set_result" and s["after"] for s in spans
        )
        assert any(s["name"] == "RespondStage.process" and s["before"] for s in spans)
        if mode != "custom":
            runner = next(s for s in spans if s["kind"] == "runner")
            assert runner["checkpoints"][0]["historyOmitted"] == 6
            assert len(runner["checkpoints"][0]["messages"]) == 2
        print(
            "SCOPE_OK",
            mode,
            len(spans),
            d["info"]["snapshotBytes"],
            d["info"]["retainedEdges"],
            d["info"]["snapshotUs"],
        )
        await history.clear()

    # Real interpreter monitoring with the old span AND interval thresholds crossed.
    tracer.configure(True, "basic")
    e = event("long", 180)
    tracer._start(e)
    for i in range(25000):
        e.get_extra("x")
    persistent_messages([{"role": "user", "content": [{"type": "text", "text": "x"}]}])
    t = tracer.running[id(e)]
    tracer._finish(t)
    await history.queue.join()
    d = history.read(t.id)
    assert d["info"]["spanCount"] >= 25003 and not d["info"]["limited"]
    assert all(s["end"] is not None for s in d["spans"])
    assert d["spans"][-1]["active"] and d["spans"][-1]["out"]["seq"]
    assert len(d["pool"]) == 1
    print("UNBOUNDED_SPANS_OK", d["info"]["spanCount"])
    await history.clear()
    tracer.configure(True, "full")
