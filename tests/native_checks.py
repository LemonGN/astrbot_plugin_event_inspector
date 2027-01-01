"""Check execution-tree invariants for the offline fixture, without AstrBot imports."""

import json
from collections import defaultdict
from pathlib import Path


def named(doc, name):
    return [s for s in doc["spans"] if s["name"] == name]


def one(doc, name):
    spans = named(doc, name)
    assert len(spans) == 1, (doc["info"]["message"], name, len(spans))
    return spans[0]


def ancestors(doc, span):
    result = []
    while span["parent"] is not None:
        span = doc["spans"][span["parent"]]
        result.append(span)
    return result


def visible_parent(doc, span):
    return next(
        p for p in ancestors(doc, span) if not (p.get("helper") or p.get("internal"))
    )


def downstream(doc, owner):
    return [
        s
        for s in doc["spans"]
        if s["name"] in ("ResultDecorateStage.process", "RespondStage.process")
        and owner in ancestors(doc, s)
    ]


def invariants(doc):
    info = doc["info"]
    assert info["schema"] in (2, 3)
    if info["schema"] == 3:
        assert info["probeErrors"] == 0
        if doc.get("policy"):
            assert not any(
                "---\nname:" in value for value in doc["pool"] if isinstance(value, str)
            )
            for parser in named(doc, "_parse_frontmatter_description"):
                assert parser.get("restricted") and "preview" not in str(
                    doc["pool"][parser["bound"]]
                )
        assert info["monitoring"]
        bus = one(doc, "EventBus.dispatch")
        pipeline = one(doc, "PipelineScheduler.execute")
        done = one(doc, "EventBus._on_task_done")
        assert pipeline["parent"] == done["parent"] == bus["id"]
        assert done["relation"] == "callback" and done["callback"]
        assert bus["end"] <= pipeline["start"] <= pipeline["end"] <= done["start"]
        assert any(
            link["kind"] == "complete"
            and link["source"] == pipeline["id"]
            and link["target"] == done["id"]
            for link in doc["links"]
        )
        if info["monitoring"]:
            assert any(s.get("internal") for s in doc["spans"])
            assert not named(doc, "Queue.get")
    assert not info["limited"], (
        info["message"],
        info.get("omissions"),
        info.get("snapshotBytes"),
    )
    assert info["state"] == {"/breakhere": "error", "/stalled": "cancelled"}.get(
        info["message"] if info["mode"] != "basic" else "/stalled", "ok"
    )
    intervals = defaultdict(list)
    for i, span in enumerate(doc["spans"]):
        assert i == span["id"]
        assert 0 <= span["start"] <= span["end"] <= info["duration"], span
        if i:
            assert 0 <= span["parent"] < i
            parent = doc["spans"][span["parent"]]
            if info["schema"] == 2 or span.get("relation") in ("call", "yield"):
                assert (
                    parent["start"] <= span["start"] <= span["end"] <= parent["end"]
                ), (parent, span)
                if span.get("taskRoot"):
                    assert parent["id"] == 0
                elif parent["id"]:
                    assert span["task"] == parent["task"]
            elif span.get("relation") == "spawn":
                assert span["taskRoot"] and parent["task"] != span["task"]
                assert parent["id"] == span["creator"]
        assert span["kind"] not in ("hook",)
        for attr in ("active", "waits"):
            prev = span["start"]
            for begin, end in span[attr]:
                assert prev <= begin <= end <= span["end"], (attr, span)
                prev = end
                if end > begin:
                    intervals[span.get("task", ("cb", span.get("callback")))].append(
                        (begin, end, i, attr)
                    )
        prev = span["start"]
        for pause in span["pauses"]:
            assert prev <= pause["start"] <= pause["end"] <= span["end"], span
            prev = pause["end"]
        if span["name"] in (
            "PipelineScheduler._process_stages",
            "call_handler",
            "call_event_hook",
        ):
            assert span["helper"]
    for by_task in intervals.values():
        by_task.sort()
        for a, b in zip(by_task, by_task[1:]):
            assert a[1] <= b[0], (a, b)
    for link in doc["links"]:
        src, tgt = (doc["spans"][link[k]] for k in ("source", "target"))
        assert 0 <= link["at"] <= link["received"] <= info["duration"]
        if link["kind"] == "task":
            assert tgt["creator"] == src["id"]
            assert tgt["taskRoot"] and tgt["task"] != src["task"]
        if link["kind"] == "output":
            assert tgt["name"] == "RespondStage.process"
            assert tgt["task"] != src["task"]


def two_yields(doc):
    handler = one(doc, "Probe.twice")
    assert len(handler["pauses"]) == len(handler["outputs"]) == 2
    assert sum(b - a for a, b in handler["waits"]) >= 10000
    assert [o["op"] for o in handler["outputs"]] == ["yield", "yield"]
    nested = downstream(doc, handler)
    assert [s["name"] for s in nested] == [
        "ResultDecorateStage.process",
        "RespondStage.process",
    ] * 2
    for i, span in enumerate(nested):
        assert visible_parent(doc, span) == handler
        assert span["yieldIndex"] == i // 2 + 1
        pause = handler["pauses"][i // 2]
        assert pause["start"] <= span["start"] <= span["end"] <= pause["end"]
        assert not span.get("empty")
    for a, b in zip(nested, nested[1:]):
        assert a["end"] <= b["start"]
    process = one(doc, "ProcessStage.process")
    tail = [
        s for s in doc["spans"] if s["start"] >= process["end"] and s["kind"] == "stage"
    ]
    assert [s["name"] for s in tail] == [
        "ResultDecorateStage.process",
        "RespondStage.process",
    ]
    assert all(
        s.get("empty") and visible_parent(doc, s)["name"] == "PipelineScheduler.execute"
        for s in tail
    )
    for span in named(doc, "Probe.decorate_first"):
        assert span["hook"] == "OnDecoratingResultEvent"
        assert doc["spans"][span["parent"]]["name"] == "ResultDecorateStage.process"
        assert any(b - a >= 1000 for a, b in span["waits"])
    for span in named(doc, "Probe.after"):
        assert span["hook"] == "OnAfterMessageSentEvent"
        assert doc["spans"][span["parent"]]["name"] == "call_event_hook"
        assert visible_parent(doc, span)["name"] == "RespondStage.process"
    assert (
        len(named(doc, "Probe.decorate_first")) == len(named(doc, "Probe.after")) == 2
    )


def two_sends(doc):
    handler = one(doc, "Probe.direct")
    assert not handler["pauses"] and not downstream(doc, handler)
    sends = [
        s
        for s in doc["spans"]
        if s["kind"] == "send"
        and s["name"].endswith(".send")
        and handler in ancestors(doc, s)
    ]
    assert len(sends) == 2


def requests(doc):
    route = doc["info"]["message"][1:]
    handler = one(doc, "Probe." + route)
    agent = one(doc, "AgentRequestSubStage.process")
    if route == "natural":
        assert "trigger" not in agent
        assert visible_parent(doc, agent)["name"] == "ProcessStage.process"
        return
    assert agent["trigger"] == handler["id"]
    assert any(
        link["source"] == handler["id"]
        and link["target"] == agent["id"]
        and link["kind"] == "request"
        for link in doc["links"]
    )
    if route == "byreturn":
        assert handler["end"] <= agent["start"]
        assert handler not in ancestors(doc, agent)
        assert visible_parent(doc, agent)["name"] == "StarRequestSubStage.process"
        assert handler["outputs"][0]["op"] == "return"
    else:
        assert handler == visible_parent(doc, agent)
        i = int(route == "mixed")
        assert handler["outputs"][i]["op"] == "yield"
        assert (
            handler["pauses"][i]["start"]
            <= agent["start"]
            <= agent["end"]
            <= handler["pauses"][i]["end"]
        )


def runner(doc):
    assert doc["info"]["llm"] == 2 and doc["info"]["tools"] == 1
    loop = one(doc, "ToolLoopAgentRunner.step_until_done")
    assert [len(p["messages"]) for p in loop["checkpoints"]] == [2, 4, 5, 5]
    steps = named(doc, "ToolLoopAgentRunner.step")
    assert [s["round"] for s in steps] == [1, 2]
    assert [[o["kind"] for o in s["operations"]] for s in steps] == [
        ["llm", "tool"],
        ["llm"],
    ]
    for step in steps:
        for op in step["operations"]:
            assert step["start"] <= op["start"] <= op["end"] <= step["end"]
            assert op["state"] == "ok"
    producers = named(doc, "ToolLoopAgentRunner._native_step")
    assert len(producers) == 2
    for producer in producers:
        assert producer["task"] != loop["task"]
        llms = [
            s
            for s in doc["spans"]
            if s["kind"] == "llm" and producer in ancestors(doc, s)
        ]
        assert len(llms) == 1
        waiting = [llms[0]] + [
            s
            for s in doc["spans"]
            if llms[0] in ancestors(doc, s) and s.get("task") == producer["task"]
        ]
        assert sum(b - a for s in waiting for a, b in s["waits"]) >= 15000
    assert len(named(doc, "ToolLoopAgentRunner._recorded_tool_results")) == 1
    pipeline = one(doc, "PipelineScheduler.execute")
    if doc["info"]["message"] == "/inline":
        assert pipeline["task"] == loop["task"]
        assert one(doc, "Probe.inline") in ancestors(doc, loop)
        assert one(doc, "Context.tool_loop_agent") in ancestors(doc, loop)
        assert not named(doc, "AgentRequestSubStage.process")
        return
    task = next(p for p in ancestors(doc, loop) if p.get("taskRoot"))
    assert task["task"] != pipeline["task"]
    assert doc["spans"][task["creator"]]["name"] == "AgentSession.run_turn"
    assert task["created"] <= task["start"]
    assert any(link["kind"] == "output" for link in doc["links"])
    if doc["info"]["schema"] == 3:
        wakes = [link for link in doc["links"] if link["kind"] == "wake"]
        assert wakes
        for link in wakes:
            target = doc["spans"][link["target"]]
            assert target["name"] == "AgentTurn.events"
            assert any(
                start <= link["at"] <= end == link["received"]
                for start, end in target["waits"]
            )


def hooks(doc):
    span = one(doc, "Probe.request")
    assert span["hook"] == "OnLLMRequestEvent"
    assert doc["pool"][doc["pool"][span["args"]]["args"][0]["$v"]]["prompt"] == "before"
    assert (
        doc["pool"][doc["pool"][span["argsAfter"]]["args"][0]["$v"]]["prompt"]
        == "changed"
    )
    assert visible_parent(doc, span)["name"] == "Probe.probe"
    assert one(doc, "Probe.tool")["task"] != span["task"]


def agent_steps(doc):
    a = doc["agent"]
    (loop,) = a["runners"]
    first, last = loop["steps"]
    assert loop["span"] == one(doc, "ToolLoopAgentRunner.step_until_done")["id"]
    assert first["round"] == 1 and last["round"] == 2
    (model,) = first["requests"]
    (again,) = last["requests"]
    (call,) = first["tools"]
    assert model["request_id"] != again["request_id"]
    assert call["model"] == model["span"] and call["status"] == "completed"
    assert call["next"] == again["span"]
    assert doc["spans"][call["append"]]["name"].endswith("_append_context_messages")
    assert (
        doc["spans"][call["requestAppend"]]["name"]
        == "ProviderRequest.append_tool_calls_result"
    )
    assert any(
        doc["pool"][ref].get("tool_call_id") == call["call_id"]
        for ref in again["messages"]["messages"]
    )
    for step in loop["steps"]:
        (context,) = step["contexts"]
        assert context["sameInput"] and context["sameReturned"]
        assert context["before"] == context["returned"] == context["adopted"]
    rows = a["events"]
    for lane in ("R", "D", "E"):
        indexes = [e["n"] for e in rows if e["lane"] == lane]
        assert indexes == list(range(1, len(indexes) + 1))
    for row in rows:
        if row.get("route") == "queue":
            assert (
                row["at"]
                <= row["put"]
                <= row["take"]
                <= row["deliver"]
                <= row["ack"]
                <= row["exit"]
            )
        if "from" in row:
            source = rows[row["from"]]
            assert source["lane"] == "R" and row["lane"] == "E"
            assert source["type"] == row["type"] and source["output"] <= row["at"]
    if doc["info"]["message"] == "/inline":
        assert not a["turns"] and "turn" not in loop
        assert not any(e["lane"] == "E" for e in rows)
        return
    (turn,) = a["turns"]
    assert loop["turn"] == turn["id"]
    assert turn["scheduled"] <= turn["started"] < turn["finished"] <= turn["completed"]
    assert turn["saved"] is False and turn["history"] != turn["callback"]
    assert doc["pool"][turn["metrics"]]["steps"] == 2
    assert rows[-1]["type"] == "turn.finished" and "from" not in rows[-1]
    assert any(
        e.get("route") == "outside" and e["type"] == "message.completed" for e in rows
    )
    if doc["info"]["message"] == "/stream":
        assert turn["streaming"]
        assert len([e for e in rows if e["type"] == "text.delta" and "from" in e]) == 2


def agent_cases(docs):
    by_msg = {d["info"]["message"]: d for d in docs}
    for d in docs:
        assert not d["info"]["probeErrors"] and not d["info"]["limited"]
    doc = by_msg["/agentlab"]
    pool = doc["pool"]
    a = doc["agent"]
    first, replay = a["readers"]
    ids = [e["event_id"] for e in a["events"] if e["lane"] == "E"]
    for reader in (first, replay):
        assert [read["event_id"] for read in reader["reads"]] == ids
    assert (
        doc["spans"][first["span"]]["waits"]
        and not doc["spans"][replay["span"]]["waits"]
    )
    assert replay["reads"][0]["at"] >= a["turns"][0]["finished"]
    step = a["runners"][0]["steps"][0]
    failed, success = step["requests"]
    assert failed["status"] == "failed" and success["status"] == "completed"
    assert failed["request_id"] != success["request_id"]
    assert "contexts" in pool[success["providerArgs"]]
    normal, rejected, broken, direct, parts = step["tools"]
    assert normal["model"] == success["span"] and normal["execution_id"]
    assert pool[normal["proposed"]] == {"city": "上海", "ignored": True}
    assert pool[normal["before"]] == {"city": "上海"}
    assert normal["hookAfter"] == normal["actual"]
    assert pool[normal["actual"]] == {"city": "杭州"}
    handler = doc["spans"][normal["handler"]]
    assert handler["name"] == "Probe.weather"
    assert pool[handler["outputs"][0]["value"]] == "杭州晴"
    assert pool[normal["result"]][0]["text"] == "杭州晴"
    assert normal["progress"] and len(normal["executor"]) >= 2
    assert rejected["status"] == "rejected" and rejected["execution_id"] is None
    assert broken["status"] == "failed" and broken["error"] is not None
    assert direct["sends"] and doc["spans"][direct["sends"][0]]["kind"] == "send"
    assert pool[parts["raw"][0]] == "南京多云"
    saved, declined, cancelled = by_msg["/streamstop"]["agent"]["events"][:3]
    assert saved["lane"] == declined["lane"] == "D"
    assert saved["sinkState"] == "accepted" and declined["sinkState"] == "declined"
    assert saved["ack"] >= saved["sinkEnd"] and declined["ack"] >= declined["sinkEnd"]
    assert cancelled["lane"] == "R" and cancelled["cancel"] >= cancelled["take"]
    assert "ack" not in cancelled
    events = by_msg["/streamstop"]["agent"]["events"]
    assert [r.get("sinkState") for r in events[3:]] == [
        "absent",
        "absent",
        None,
        "error",
    ]
    assert events[3]["n"] == events[-1]["n"] == 1
    assert "cancel" in events[-1] and "ack" not in events[-1]
    a = by_msg["/sessionmix"]["agent"]
    good, failed, queued = a["turns"]
    assert len({t["session"] for t in a["turns"]}) == 1
    assert len({t["task"] for t in a["turns"]}) == 3
    assert good["saved"] is True and failed["saved"] == "error"
    assert good["finished"] <= failed["started"]
    assert failed["status"] == "failed"
    assert (
        queued["status"] == "cancelled"
        and "started" not in queued
        and "history" not in queued
    )
    assert queued["completed"] <= queued["finished"]
    for turn in a["turns"]:
        rows = [x for x in a["events"] if x["turn"] == turn["id"]]
        assert rows[0]["n"] == 1 and rows[-1]["type"] == "turn.finished"


def verify(docs):
    by_msg = {
        d["info"]["message"] if d["info"]["mode"] != "basic" else "/stalled": d
        for d in docs
    }
    assert len(docs) == len(by_msg) == (12 if "/tasks" in by_msg else 11)
    if "/tasks" in by_msg:
        doc = by_msg["/tasks"]
        assert one(doc, "AstrMessageEvent")["coverage"] == "platform"
        assert one(doc, "Platform.commit_event")["parent"] == one(doc, "Platform")["id"]
        assert {m["kind"] for m in doc["markers"]} >= {
            "enqueue",
            "dequeue",
            "register",
            "spawn",
            "callback",
        }
        owner = one(doc, "Probe.tasks")
        prefix = owner["name"] + ".<locals>."
        child = one(doc, prefix + "child")
        done = one(doc, prefix + "complete")
        assert child["creator"] == done["parent"] == owner["id"]
        assert child["task"] != owner["task"]
        assert child["end"] <= done["start"] and done["callback"]
        assert len(named(doc, prefix + "recurse")) == 4
        registrations = named(doc, prefix + "register")
        callbacks = named(doc, prefix + "register.<locals>.report")
        assert len(callbacks) == 2
        assert [c["parent"] for c in callbacks] == [r["id"] for r in registrations]
        moved = one(doc, prefix + "shared")
        segment = next(s for s in doc["spans"] if s.get("continuation") == moved["id"])
        assert segment["parent"] == one(doc, prefix + "next_part")["id"]
        assert segment["task"] != moved["task"] and segment["waits"]
        assert moved["state"] == "closed" and not moved["waits"]
        assert any(
            link["kind"] == "resume" and link["target"] == segment["id"]
            for link in doc["links"]
        )
        gen = one(doc, prefix + "parts")
        assert len(gen["pauses"]) == 2 and len(gen["waits"]) == 1
    for doc in docs:
        invariants(doc)
    two_yields(by_msg["/twice"])
    two_sends(by_msg["/twosends"])
    hooks(by_msg["/testhooks"])
    assert "expected failure" in one(by_msg["/breakhere"], "Probe.broken")["error"]
    assert one(by_msg["/stalled"], "Probe.stalled")["state"] == "cancelled"
    for msg in ("/byreturn", "/byyield", "/natural", "/stream", "/mixed"):
        requests(by_msg[msg])
        runner(by_msg[msg])
    runner(by_msg["/inline"])
    for doc in docs:
        if doc.get("agent", {}).get("runners"):
            agent_steps(doc)


def feature_cases(docs):
    def find(group, record=None, name=None):
        candidates = [
            d
            for d in docs
            if d["info"]["group"] == str(group)
            and d["info"].get("record") == record
            and (not name or d["info"]["worker"]["name"] == name)
        ]
        assert len(candidates) == 1, (group, record, name)
        return candidates[0]

    def rows(doc, kind):
        return [r for r in doc["capabilities"]["rows"] if r["kind"] == kind]

    def first(doc, kind):
        items = rows(doc, kind)
        assert len(items) == 1, kind
        return items[0]

    def linked(d, other):
        return any(x["trace"] == other["info"]["id"] for x in d["info"]["related"])

    for d in docs:
        assert not d["info"]["probeErrors"]
        assert not d["info"]["limited"], d["info"]["omissions"]
        assert d["capabilities"]["version"] == 1
        for row in d["capabilities"]["rows"]:
            assert 0 < row["span"] < len(d["spans"])
        if d["info"].get("record") in {"worker", "delivery", "receipt", "handoff"}:
            assert d["spans"][0]["coverage"] == "background"
            assert not named(d, "PipelineScheduler.execute")
            assert d["spans"][1]["relation"] == "background"
        assert not any(
            token in str(d)
            for token in [
                "SKILL_TEST_BODY_742",
                "MCP_PRIVATE_784",
                "PRIVATE_COMMAND_951",
            ]
        )
    parent = find(251)
    worker = find(251, "worker", "weather")
    other = find(251, "worker", "helper")
    assert first(parent, "wait")["timedOut"]
    assert len(rows(parent, "spawn")) == 2
    assert len(first(parent, "list")["results"]) == 2
    assert not named(parent, "SubAgentService._drive")
    assert linked(worker, parent) and linked(parent, worker)
    assert len(worker["agent"]["turns"]) == 1
    execute = first(worker, "execute")
    assert execute["childTurn"] == worker["agent"]["turns"][0]["id"]
    assert execute["state"] == "completed" and execute["sequence"] == 1
    slot = worker["spans"][execute["slotSpan"]]
    assert slot["name"] == "SubAgentService._slot"
    assert (
        slot["start"] <= execute["acquired"] <= worker["spans"][execute["run"]]["start"]
    )
    assert (
        worker["info"]["originOffset"] + worker["info"]["duration"]
        > parent["info"]["duration"]
    )
    assert not rows(other, "client") and not rows(parent, "client")
    resources = worker["capabilities"]["resources"]
    ids = ["skills/weather", "plugin/probe/skills/weather", "workspace/skills/weather"]
    assert all(resources[k]["name"] == "weather" for k in ids)
    filtered = first(worker, "filter")
    assert filtered["before"] == ids[:2] and filtered["refs"] == ids[:1]
    assert first(worker, "catalog")["before"] == ids[2:]
    assert first(worker, "apply")["present"]
    assert len(rows(worker, "request")) == 2 and all(
        r["present"] for r in rows(worker, "request")
    )
    reads = rows(worker, "read")
    assert [r["result"] for r in reads] == ["denied", "range", "read", "failed"]
    assert (
        reads[1]["refs"] == ids[2:] and reads[1]["limit"] == 2 and not reads[-1]["refs"]
    )
    servers = rows(worker, "available")[0]["servers"]
    assert [s["server"] for s in servers] == ["north zone", "south_zone"]
    assert all(s["remote"] == "weather.lookup" and s["connected"] for s in servers)
    assert servers[0]["alias"] != servers[1]["alias"]
    attempts = rows(worker, "attempt")
    assert [r["result"] for r in attempts] == ["disconnected", "ok", "isError"]
    assert first(worker, "reconnect")["available"]
    assert len({r["execution_id"] for r in attempts}) == 2
    assert (
        attempts[0]["operation"]
        == attempts[1]["operation"]
        == first(worker, "reconnect")["operation"]
    )
    assert attempts[2]["operation"] != attempts[1]["operation"]
    assert (
        worker["pool"][attempts[-1]["response"]]["structuredContent"]["secret"][
            "$state"
        ]
        == "已脱敏"
    )
    calls = worker["agent"]["runners"][0]["steps"][0]["tools"]
    assert len(calls) == 2
    for call, row in zip(calls, rows(worker, "client"), strict=True):
        assert row["call_id"] == call["call_id"] and row["toolSpan"] == call["span"]
        assert (
            call["execution_id"] == row["execution_id"]
            and call["append"]
            and call["next"]
        )
    delivery = find(251, "delivery")
    wakeup = find(251, "wakeup")
    batch = first(delivery, "wakeup")["batch"]
    assert {r["agent"] for r in batch} == {
        d["info"]["worker"]["agent"] for d in [worker, other]
    }
    assert linked(delivery, wakeup) and linked(wakeup, delivery)
    assert len(wakeup["info"]["delegated"]) == 2
    steer = first(find(252, "delivery"), "steer")
    assert steer["submitted"] and steer["receipt"] is True and len(steer["batch"]) == 1
    assert steer["targetTurn"] == find(252)["agent"]["turns"][0]["id"]
    direct = find(254)
    async_job = find(254, "handoff")
    assert not direct["agent"]["turns"] and not async_job["agent"]["turns"]
    for d in [direct, async_job]:
        assert (
            d["spans"][next(r["loop"] for r in rows(d, "handoff") if r.get("loop"))][
                "name"
            ]
            == "Context.tool_loop_agent"
        )
    assert (
        first(async_job, "backgroundWakeup")["job"] == rows(direct, "handoff")[1]["job"]
    )
    assert linked(direct, async_job) and linked(async_job, find(254, "wakeup"))
    assert find(254, "wakeup")["info"]["state"] == "ok"
    masked = find(255)
    assert first(masked, "apply")["present"] and all(
        not r["present"] for r in rows(masked, "request")
    )
    assert "杭州" not in str(masked) and "remote error" not in str(masked)
    assert all(
        r.get("response") is None and r.get("arguments") is None
        for r in rows(masked, "client")
    )
    errors = find(259)
    assert [r["result"] for r in rows(errors, "client")] == [
        "unavailable",
        "timeout",
        "cancelled",
    ]
    assert [r["result"] for r in rows(errors, "attempt")] == [
        "unavailable",
        "timeout",
        "timeout",
        "cancelled",
    ]
    follow = find(256)
    assert first(follow, "send")["sequence"] == 2
    assert first(find(256, "receipt"), "confirm_follow_up")["receipt"] is True
    assert first(follow, "cancel") and first(follow, "result")["state"] == "cancelled"
    assert first(find(256, "worker"), "execute")["state"] == "cancelled"


if __name__ == "__main__":
    verify(json.loads(Path(__file__).with_name("native_examples.json").read_text()))
    if (path := Path(__file__).with_name("agents.json")).exists():
        agent_cases(json.loads(path.read_text()))
        print("AGENT_TESTS_OK")
    if (path := Path(__file__).with_name("features.json")).exists():
        feature_cases(json.loads(path.read_text()))
        print("CAPABILITY_TESTS_OK")
    print("EXECUTION_TESTS_OK")
