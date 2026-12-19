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
    return next(p for p in ancestors(doc, span) if not p.get("helper"))


def downstream(doc, owner):
    return [
        s
        for s in doc["spans"]
        if s["name"] in ("ResultDecorateStage.process", "RespondStage.process")
        and owner in ancestors(doc, s)
    ]


def invariants(doc):
    info = doc["info"]
    assert info["schema"] == 2
    assert not info["limited"]
    assert info["state"] == {"/breakhere": "error", "/stalled": "cancelled"}.get(
        info["message"], "ok"
    )
    intervals = defaultdict(list)
    for i, span in enumerate(doc["spans"]):
        assert i == span["id"]
        assert 0 <= span["start"] <= span["end"] <= info["duration"], span
        if i:
            assert 0 <= span["parent"] < i
            parent = doc["spans"][span["parent"]]
            assert parent["start"] <= span["start"] <= span["end"] <= parent["end"], (
                parent,
                span,
            )
            if span.get("taskRoot"):
                assert parent["id"] == 0
            elif parent["id"]:
                assert span["task"] == parent["task"]
        assert span["kind"] not in ("hook",)
        for attr in ("active", "waits"):
            prev = span["start"]
            for begin, end in span[attr]:
                assert prev <= begin <= end <= span["end"], (attr, span)
                prev = end
                if end > begin:
                    intervals[span["task"]].append((begin, end, i, attr))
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
        if s["name"].endswith(".send") and handler in ancestors(doc, s)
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
        assert sum(b - a for a, b in llms[0]["waits"]) >= 15000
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


def hooks(doc):
    span = one(doc, "Probe.request")
    assert span["hook"] == "OnLLMRequestEvent"
    assert doc["pool"][span["args"]]["args"][0]["prompt"] == "before"
    assert doc["pool"][span["argsAfter"]]["args"][0]["prompt"] == "changed"
    assert visible_parent(doc, span)["name"] == "Probe.probe"
    assert one(doc, "Probe.tool")["task"] != span["task"]


def verify(docs):
    by_msg = {d["info"]["message"]: d for d in docs}
    assert len(docs) == len(by_msg) == 11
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


if __name__ == "__main__":
    verify(json.loads(Path(__file__).with_name("native_examples.json").read_text()))
    print("EXECUTION_TESTS_OK")
