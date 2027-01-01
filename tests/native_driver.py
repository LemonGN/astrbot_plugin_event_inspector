"""Exercise AstrBot core in a fresh offline container with the local probe plugin.

The model provider, tool, setup and outgoing platform use offline fixtures.
"""

import asyncio
import json
import os
import sqlite3
import sys
import traceback
import zlib
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

from feature_driver import check_features
from mcp.types import CallToolResult, TextContent
from snapshot_checks import check_snapshots

from astrbot.api.web import bind_request_context
from astrbot.core import LogBroker, db_helper
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.astr_agent_runtime.main_session import MainAgentSession
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.db.po import Conversation
from astrbot.core.message.components import Plain
from astrbot.core.pipeline.scheduler import PipelineScheduler
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform import Platform
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.provider.entities import LLMResponse
from astrbot.core.provider.provider import Provider

PLUGIN = "astrbot_plugin_event_inspector"


class TestEvent(AstrMessageEvent):
    async def send(self, message):
        self.outputs.append(message.get_plain_text())
        await asyncio.sleep(0.002)
        await super().send(message)

    async def send_streaming(self, generator, use_fallback=False):
        async for message in generator:
            self.outputs.append(message.get_plain_text())
            await asyncio.sleep(0.002)
        await super().send_streaming(generator, use_fallback)


def event(msg, n):
    m = AstrBotMessage()
    m.type = MessageType.GROUP_MESSAGE
    m.message = [Plain(text=msg)]
    m.message_str = msg
    m.message_id = str(n)
    m.group_id = str(100 + n)
    m.sender = MessageMember(user_id=str(1000 + n), nickname="sample")
    m.self_id = "333"
    m.raw_message = None
    e = TestEvent(msg, m, PlatformMetadata("test", "sample", "demo"), m.group_id)
    e.set_extra("enable_streaming", False)
    e.set_extra("access_token", "DO_NOT_WRITE")
    e.outputs = []
    return e


async def _prepare_turn(self, turn, build_config):
    e = turn.input.event
    req = e.get_extra("provider_request") or e.request_llm(prompt=e.message_str)
    req.system_prompt = "Test"
    if hasattr(e, "test_history"):
        req.conversation = Conversation(
            "lab", "u", "legacy", json.dumps(e.test_history)
        )
        req.contexts = e.test_history
    lab = getattr(e, "lab_tool", None)
    provider = fake_provider(bool(lab))
    if type(e).__name__ == "AgentWakeupEvent":

        async def wakeup_answer(**kwargs):
            return LLMResponse(role="assistant", completion_text="received")

        provider.text_chat = wakeup_answer
    req.func_tool = ToolSet(
        [FunctionTool(name="get_weather", description="get weather", parameters={})]
    )
    fallback = []
    if lab:
        fallback = [provider]
        provider = fake_provider()
        provider.provider_config["id"] = "unavailable"

        async def unavailable(**kwargs):
            raise RuntimeError("offline provider unavailable")

        provider.text_chat = unavailable
        req.func_tool = ToolSet([lab, e.lab_parts])

        async def replay():
            await turn.result()
            return [x.event_id async for x in turn.events()]

        e.replay = asyncio.create_task(replay())
    runner = ToolLoopAgentRunner()
    await runner.reset(
        provider=provider,
        fallback_providers=fallback,
        request=req,
        agent_hooks=getattr(e, "lab_hooks", BaseAgentRunHooks()),
        run_context=ContextWrapper(context=NS(event=e, _output_turn=None)),
        streaming=bool(turn.input.streaming),
        tool_executor=FunctionToolExecutor(),
    )
    return NS(
        agent_runner=runner,
        provider_request=req,
        provider=provider,
        conversation_events=None,
    )


def fake_provider(lab=False):
    provider = Mock(spec=Provider, provider_config={"id": "fake"})
    provider.get_model.return_value = "offline"
    provider.meta.return_value = NS(type="demo")
    calls = 0

    async def text_chat(**payload):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        if calls == 1 and lab:
            return LLMResponse(
                role="assistant",
                tools_call_ids=["A", "B", "C", "D", "E"],
                tools_call_name=[
                    "inspector_weather",
                    "absent_tool",
                    "inspector_weather",
                    "inspector_weather",
                    "inspector_yield",
                ],
                tools_call_args=[
                    {"city": "上海", "ignored": True},
                    {},
                    {"city": "fail"},
                    {"city": "send"},
                    {"city": "南京"},
                ],
            )
        if calls == 1:
            return LLMResponse(
                role="assistant",
                tools_call_ids=["1"],
                tools_call_args=[{"city": "上海"}],
                tools_call_name=["get_weather"],
            )
        return LLMResponse(role="assistant", completion_text="上海今天晴，气温 25°C。")

    async def text_chat_stream(**payload):
        result = await text_chat(**payload)
        if result.completion_text:
            for token in ["上海今天晴，", "气温 25°C。"]:
                await asyncio.sleep(0.01)
                yield LLMResponse(
                    role="assistant", completion_text=token, is_chunk=True
                )
        yield result

    provider.text_chat = text_chat
    provider.text_chat_stream = text_chat_stream
    return provider


async def fake_tool(self, *, tool, run_context, **options):
    assert tool.name == "get_weather"
    await asyncio.sleep(0.01)
    yield CallToolResult(content=[TextContent(type="text", text="晴，25°C")])


def plugin(core):
    return next(
        api[1].__self__
        for api in core.star_context.registered_web_apis
        if api[0] == f"/{PLUGIN}/state"
    )


async def check_preferences(monitor):
    admin = monitor.context.get_config()["dashboard"]["username"]

    async def save(patch, username=admin):
        with bind_request_context(
            NS(username=username, json=AsyncMock(return_value=patch))
        ):
            return (await monitor.save_preferences()).status_code

    assert await save({"dock": "right"}, None) == 403
    assert await save({"dock": "right", "right": 0.45, "treeWidth": 300}) == 200
    assert (
        await save({"listHidden": True, "showTasks": False, "layout": "tasks"}) == 200
    )
    for patch in (
        {"dock": "wide"},
        {"treeWidth": True},
        {"right": 1.1},
        {"hidden": 1},
        {"user": "private", "dock": "bottom"},
    ):
        assert await save(patch) == 400
    with bind_request_context(NS(username=admin, query={})):
        state = json.loads((await monitor.state()).body)
        assert state["preferences"] == {
            "dock": "right",
            "right": 0.45,
            "treeWidth": 300,
            "listHidden": True,
            "showTasks": False,
            "layout": "tasks",
        }
    with bind_request_context(NS(username=admin, query={"version": state["version"]})):
        assert "preferences" not in json.loads((await monitor.state()).body)
    assert await save({"treeWidth": None}) == 200
    print("VIEW_PREFERENCES_OK")


async def check_settings(monitor):
    admin = monitor.context.get_config()["dashboard"]["username"]

    async def post(enabled, mode, **kwargs):
        body = dict(enabled=enabled, mode=mode, **kwargs)
        with bind_request_context(
            NS(username=admin, json=AsyncMock(return_value=body), query={})
        ):
            response = await monitor.capture()
            return response.status_code, json.loads(response.body)

    config = {
        "scope": "custom",
        "includeKey": True,
        "history": "recent",
        "recent": 7,
        "options": ["event", "messages", "plugins"],
        "truncateText": False,
        "textLimit": 8888,
        "once": True,
        "user": "test",
    }
    code, state = await post(False, "custom", config=config)
    assert code == 200 and not state["enabled"]
    saved = state["config"]
    assert all(saved[k] == v for k, v in config.items())
    for key, value, hint in (
        ("recent", 0, "历史条数"),
        ("limit", 1, "快照池"),
        ("objects", 257, "对象数"),
        ("truncateText", 1, "截断长文本"),
        ("textLimit", True, "文本长度"),
        ("textLimit", 0, "文本长度"),
        ("textLimit", 6000001, "文本长度"),
        ("locals", ["bad"], "局部变量"),
        ("new_option", False, "不支持的字段"),
    ):
        code, error = await post(False, "custom", config={**config, key: value})
        assert code == 400 and hint in str(error), error
        assert monitor.inspector.policy.export() == saved
    for enabled in (True, False):
        code, state = await post(enabled, "custom")
        assert code == 200 and state["enabled"] is enabled and state["config"] == saved
    code, state = await post(False, "learn")
    assert code == 200 and state["mode"] == "learn"
    assert state["config"]["truncateText"] and state["config"]["textLimit"] == 4096
    print("CAPTURE_SETTINGS_API_OK")


async def check_bookmarks(monitor, doc):
    key = doc["info"]["id"]
    span = next(s for s in doc["spans"] if s.get("out"))
    admin = monitor.context.get_config()["dashboard"]["username"]
    body = {
        "event": key,
        "span": span["id"],
        "edge": "end",
        "action": "save",
        "name": "出口",
    }
    with bind_request_context(NS(username=None)):
        assert (await monitor.bookmark()).status_code == 403
    with bind_request_context(NS(username=admin, json=AsyncMock(return_value=body))):
        body["at"] = -1
        body["seq"] = -1
        response = await monitor.bookmark()
        assert response.status_code == 200, response.body
        (mark,) = json.loads(response.body)["bookmarks"]
        assert mark["at"] == span["end"] and mark["seq"] == span["out"]["seq"]
        detail = await monitor.detail(key)
        assert json.loads(detail.body)["bookmarks"] == [mark]
        body["name"] = "  "
        assert (await monitor.bookmark()).status_code == 400
        body["action"] = "delete"
        assert json.loads((await monitor.bookmark()).body)["bookmarks"] == []
        body["span"] = -1
        assert (await monitor.bookmark()).status_code == 400
    print("BOOKMARK_API_OK")


async def check_isolation(core, tracer, history):
    """Reuse the same dispatch worker while an older background task is alive."""
    first, second = (event("/overlap", n) for n in (70, 71))
    for e in (first, second):
        e.entered = asyncio.Event()
        e.release = asyncio.Event()
        e.finish = asyncio.Event()
        core.event_queue.put_nowait(e)
        await asyncio.wait_for(e.entered.wait(), 4)
    assert len(tracer.running) == 2
    tracer.configure(True, "basic")
    assert all(t.policy.preset == "full" for t in tracer.running.values())
    tracer.configure(True, "full")
    first.finish.set()
    first_pipeline = next(
        t for t, e in core.event_bus._pending_tasks.items() if e is first
    )
    await asyncio.wait_for(first_pipeline, 4)
    await asyncio.sleep(0)
    assert id(first) not in tracer.running and id(second) in tracer.running
    first.release.set()
    assert await asyncio.wait_for(first.child, 4) == "70"
    assert second.get_extra("completed") is None
    second.release.set()
    assert await asyncio.wait_for(second.child, 4) == "71"
    second.finish.set()
    await asyncio.gather(*core.event_bus._pending_tasks)
    await history.queue.join()
    assert not tracer.running and len(history.index) == 2
    for key, meta in history.index.items():
        doc = history.read(key)
        spans = doc["spans"]
        jobs = [s for s in spans if s["name"].endswith(".background")]
        assert len(jobs) == 1
        assert jobs[0]["state"] == ("closed" if meta["user"] == "1070" else "ok")
        assert len([s for s in spans if s["name"] == "EventBus.dispatch"]) == 1
        assert not meta["probeErrors"]
    await history.clear()

    # Cancel after dispatch but before the pipeline coroutine can enter.
    early = event("/twice", 72)
    core.event_queue.put_nowait(early)
    await asyncio.sleep(0)
    task = next(t for t, e in core.event_bus._pending_tasks.items() if e is early)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await history.queue.join()
    assert len(history.index) == 1 and not tracer.running
    doc = history.read(next(iter(history.index)))
    assert doc["info"]["state"] == "cancelled"
    assert not any(s["kind"] == "pipeline" for s in doc["spans"])
    assert doc["spans"][-1]["name"] == "EventBus._on_task_done"
    await history.clear()
    print("ISOLATION_OK", flush=True)


async def check_policy(core, tracer, history):
    """Inspect saved values after filter, sampling and privacy decisions."""

    async def dispatch(*events):
        for e in events:
            core.event_queue.put_nowait(e)
        await asyncio.sleep(0)
        await asyncio.gather(*core.event_bus._pending_tasks)
        await history.queue.join()
        assert len(history.index) == 1
        key = next(iter(history.index))
        doc = history.read(key)
        assert doc["info"]["probeErrors"] == 0
        assert "SECRET_301_SENSITIVE" not in str(doc)
        await history.clear()
        return doc

    local = "Probe.versions.<locals>.update:local_number"
    opt = [
        "plugins",
        "core",
        "body",
        "tools",
        "prompts",
        "arguments",
        "returns",
        "event",
        "result",
        "request",
    ]
    tracer.configure(
        True,
        "custom",
        {
            "options": opt,
            "locals": [local],
            "user": "1080",
            "group": "180",
            "platform": "demo",
            "once": True,
        },
    )
    doc = await dispatch(
        event("/versions", 81), event("/versions", 80), event("/versions", 80)
    )
    assert not tracer.enabled and not tracer.running and tracer.monitor.tool is None
    assert doc["info"]["user"] == "1080"
    span = next(s for s in doc["spans"] if s["name"].endswith(".<locals>.update"))
    pool = doc["pool"]
    assert pool[span["bound"]]["value"] == 4
    assert pool[span["locals"]["local_number"]["out"]] == 5
    assert pool[span["outputs"][0]["value"]] is None
    before, after = (pool[span[k]]["_extras"] for k in ("before", "after"))
    assert before["temporary"] is True and "temporary" not in after
    assert after["counter"] == 5 and after["nullable"] is None
    requests = [o for o in doc["objects"] if o["group"] == "request"]
    assert len(requests) == 2
    versions = [
        snap["_extras"]["selected"]
        for snap in pool
        if isinstance(snap, dict) and "selected" in snap.get("_extras", {})
    ]
    assert (
        versions[0]["$id"] != versions[-1]["$id"]
        and versions[0]["$v"] == versions[-1]["$v"]
    )
    assert "PROMPT_301_SENSITIVE" in str(doc)
    Path("/lab/versions.json").write_text(json.dumps(doc, ensure_ascii=False))

    for opts in (
        [
            "arguments",
            "returns",
            "yields",
            "plugins",
            "event",
            "core",
            "messages",
            "result",
        ],
        ["event", "plugins"],
        [],
    ):
        tracer.configure(
            True, "custom", {"options": opts, "plugin": "probe", "once": True}
        )
        restricted = await dispatch(event("/versions", 82))
        assert "PROMPT_301_SENSITIVE" not in str(restricted)
        assert "BODY_301_SENSITIVE" not in str(restricted)
        assert "/versions" not in str(restricted)
        assert not any(o["group"] == "request" for o in restricted["objects"])
        if "arguments" not in opts:
            assert all(
                not any(k in s for k in ("args", "argsAfter", "bound", "locals"))
                and not s["outputs"]
                for s in restricted["spans"]
            )
        if not opts:
            assert not restricted["objects"] and len(restricted["pool"]) == 1
    tracer.configure(True, "learn", {"once": True})
    learning = await dispatch(event("/versions", 84))
    assert learning["policy"]["preset"] == "learn" and learning["info"]["monitoring"]
    assert not any(s.get("checkpoints") for s in learning["spans"])
    assert any(
        s["name"] == "AstrMessageEvent.set_extra" and s["before"] != s["after"]
        for s in learning["spans"]
    )
    tracer.configure(True, "standard", {"once": True})
    standard = await dispatch(event("/versions", 85))
    assert "PROMPT_301_SENSITIVE" not in str(standard)
    assert any(s["name"].endswith(".<locals>.update") for s in standard["spans"])
    assert any(
        s["name"] == "AstrMessageEvent.set_extra"
        and s["snapshot"] == "excluded"
        and "bound" not in s
        for s in standard["spans"]
    )
    tracer.configure(True, "custom", {"options": opt, "objects": 1, "once": True})
    capped = await dispatch(event("/versions", 83))
    assert capped["info"]["limited"] and capped["info"]["omissions"].get("对象数量")
    assert all(s["end"] is not None for s in capped["spans"])
    tracer.configure(True, "full")
    tracer.configure(
        True,
        "custom",
        {
            "options": [
                "core",
                "plugins",
                "agent",
                "arguments",
                "returns",
                "yields",
                "errors",
            ],
            "once": True,
        },
    )
    reduced = await dispatch(event("/byyield", 87))
    assert reduced["agent"]["events"] and all(
        "value" not in x for x in reduced["agent"]["events"]
    )
    assert "上海" not in str(reduced)
    assert "25°C" not in str(reduced)
    assert all("checkpoints" not in s for s in reduced["spans"])
    tracer.configure(True, "full")
    print("CAPTURE_POLICY_OK", flush=True)


async def check_agents(core, tracer, history):
    lab = event("/agentlab", 88)
    stop = event("/streamstop", 89)
    stop.runner_config = {
        "provider": fake_provider(),
        "request": stop.request_llm(prompt="test"),
        "agent_hooks": BaseAgentRunHooks(),
        "run_context": ContextWrapper(context=NS(event=stop, _output_turn=None)),
        "streaming": False,
        "tool_executor": FunctionToolExecutor(),
    }
    turns = event("/sessionmix", 90)
    for item in (lab, stop, turns):
        core.event_queue.put_nowait(item)
    await asyncio.sleep(0)
    await asyncio.gather(*core.event_bus._pending_tasks)
    await history.queue.join()
    docs = [history.read(k) for k in history.index]
    for doc in docs:
        print(
            "AGENT_LAB",
            doc["info"]["message"],
            doc["info"]["probeErrors"],
            doc["info"]["omissions"],
            flush=True,
        )
    Path("/lab/agents.json").write_text(json.dumps(docs))
    await history.clear()


async def main():
    core = AstrBotCoreLifecycle(LogBroker(), db_helper)
    await core.initialize()
    manager = core.star_context.provider_manager
    lookup = manager.get_provider_by_id

    async def find_provider(provider_id):
        if provider_id == "fake":
            return fake_provider()
        return await lookup(provider_id)

    manager.get_provider_by_id = find_provider
    MainAgentSession._prepare_turn = _prepare_turn
    real_executor = vars(FunctionToolExecutor)["execute"]
    FunctionToolExecutor.execute = fake_tool
    monitor = plugin(core)
    tracer, history = monitor.inspector, monitor.history
    await check_settings(monitor)
    await check_preferences(monitor)
    worker = asyncio.create_task(core.event_bus.dispatch(), name="event_bus")
    await asyncio.sleep(0)
    original = PipelineScheduler.execute
    # Establish the uninstrumented output before starting, on the same adapter.
    references = [
        event(msg, i) for i, msg in enumerate(("/twice", "/tasks", "/byyield"), 50)
    ]
    reference = references[0]
    for ref in references:
        core.event_queue.put_nowait(ref)
    await asyncio.sleep(0)
    await asyncio.gather(*core.event_bus._pending_tasks)
    for reserved in (3, 4):
        sys.monitoring.use_tool_id(reserved, "offline debugger")
    tracer.configure(True, "full")
    assert tracer.monitor.error and tracer.monitor.tool is None
    fallback = event("/twice", 55)
    core.event_queue.put_nowait(fallback)
    await asyncio.sleep(0)
    await asyncio.gather(*core.event_bus._pending_tasks)
    await history.queue.join()
    assert fallback.outputs == reference.outputs and len(history.index) == 1
    doc = history.read(next(iter(history.index)))
    assert not doc["info"]["monitoring"] and not doc["info"]["probeErrors"]
    assert all(not s.get("internal") for s in doc["spans"])
    assert any(s["name"] == "Probe.twice" for s in doc["spans"])
    await history.clear()
    tracer.configure(False, "full")
    for reserved in (3, 4):
        assert sys.monitoring.get_tool(reserved) == "offline debugger"
        sys.monitoring.free_tool_id(reserved)
    tracer.configure(True, "full")
    slot = tracer.monitor.tool
    assert slot is not None, tracer.monitor.error
    try:
        await check_isolation(core, tracer, history)
        await check_policy(core, tracer, history)
        await check_snapshots(core, tracer, history, event)
        FunctionToolExecutor.execute = real_executor
        await check_agents(core, tracer, history)
        await check_features(core, tracer, history, event, fake_provider)
        FunctionToolExecutor.execute = fake_tool
        msgs = [
            "/twice",
            "/twosends",
            "/byreturn",
            "/byyield",
            "/testhooks",
            "/breakhere",
            "/stream",
            "/inline",
            "/mixed",
            "/natural",
            "/tasks",
        ]
        recorded = asyncio.Event()
        enqueue = history.enqueue

        def signal(trace):
            enqueue(trace)
            if len(history.index) >= len(msgs):
                recorded.set()

        history.enqueue = signal
        events = [event(msg, i) for i, msg in enumerate(msgs)]
        adapter = NS(_event_queue=core.event_queue)
        for e in events:
            if e is events[-1]:
                Platform.commit_event(adapter, e)
            else:
                core.event_queue.put_nowait(e)
        await asyncio.wait_for(recorded.wait(), 25)
        assert not tracer.running
        await history.queue.join()
        for e in events:
            print("SENT", e.message_str, e.outputs, flush=True)

        tracer.configure(False, "full")
        assert original is PipelineScheduler.execute
        assert sys.monitoring.get_tool(slot) is None
        assert not tracer.monitor.local
        assert "get_nowait" not in vars(core.event_queue)
        # Re-enable on a dispatch task already suspended in queue.get.
        tracer.configure(True, "full")
        assert tracer.monitor.tool is not None
        # Real QQ conversion and submission with a disabled test adapter.
        # No network or bot connection is constructed.
        from aiocqhttp import Event

        from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
            AiocqhttpAdapter,
        )

        adapter = object.__new__(AiocqhttpAdapter)
        adapter.metadata = PlatformMetadata("aiocqhttp", "offline", "fake-qq")
        adapter._event_queue = core.event_queue
        adapter.bot = None
        core.event_bus.stopped_platforms.add("fake-qq")
        recorded.clear()
        message = await adapter.convert_message(
            Event(
                post_type="message",
                message_type="private",
                self_id=333,
                message_id=1234,
                sender={"user_id": 456},
                message=[{"type": "text", "data": {"text": "test-ingress"}}],
            )
        )
        await adapter.handle_msg(message)
        await asyncio.wait_for(recorded.wait(), 3)
        await history.queue.join()
        qq_id = next(
            k for k, v in history.index.items() if v["message"] == "test-ingress"
        )
        qq = history.read(qq_id)
        assert qq["info"]["state"] == "cancelled"
        assert [s["name"] for s in qq["spans"][:7]] == [
            "AstrMessageEvent",
            "Platform",
            "AiocqhttpAdapter.convert_message",
            "AiocqhttpAdapter.handle_msg",
            "AiocqhttpAdapter.create_event",
            "Platform.commit_event",
            "EventBus.dispatch",
        ], qq["spans"][:7]
        assert qq["spans"][4]["parent"] == qq["spans"][5]["parent"] == 3
        assert not any(s["kind"] == "pipeline" for s in qq["spans"])
        assert qq["spans"][0]["queued"] <= qq["spans"][0]["dequeued"]
        print("PLATFORM_OK")
        tracer.configure(True, "basic")
        assert tracer.monitor.tool is not None
        paused = event("/stalled", 20)
        paused.entered = asyncio.Event()
        core.event_queue.put_nowait(paused)
        await asyncio.wait_for(paused.entered.wait(), 8)
        live = tracer.running[id(paused)].export()
        assert live["info"]["state"] == "running"
        assert live["info"]["duration"] > 0
        tracer.configure(False, "basic")
        assert len(tracer.running) == 1
        await core.event_bus.close()
        assert not tracer.running
        assert original is PipelineScheduler.execute
        await history.queue.join()
        docs = [history.read(key) for key in history.index if key != qq_id]
        assert len(docs) == len(msgs) + 1
        assert not history.failures
        for doc in docs:
            ranges = doc["snapshotRanges"]
            assert doc["info"]["snapshotUs"] == sum(
                r["end"] - r["start"] for r in ranges
            )
            previous = 0
            for r in ranges:
                owner = doc["spans"][r["owner"]]
                assert previous <= r["start"] <= r["end"] <= doc["info"]["duration"]
                assert owner["start"] <= r["start"] and owner["end"] >= r["end"]
                assert all(b <= r["start"] or a >= r["end"] for a, b in owner["active"])
                previous = r["end"]
            print(
                "EVENT",
                doc["info"]["message"],
                doc["info"]["state"],
                doc["info"]["spanCount"],
                doc["info"]["probeErrors"],
                doc["info"]["snapshotUs"],
                doc["info"]["snapshotBytes"],
                doc["info"]["omissions"],
                flush=True,
            )
        assert "DO_NOT_WRITE" not in str(docs)
        Path("/lab/native_examples.json").write_text(
            json.dumps(docs, ensure_ascii=False)
        )
        assert (
            events[0].outputs
            == events[1].outputs
            == reference.outputs
            == ["first", "second"]
        )
        for ref in references:
            assert ref.outputs == next(
                e.outputs for e in events if e.message_str == ref.message_str
            )
        assert events[3].get_extra("resumed")
        assert events[-1].outputs == ["ab3"]
        for i in (2, 3, 6, 7, 8, 9):
            assert "上海今天晴" in "".join(events[i].outputs)
        assert events[8].outputs == ["first", "上海今天晴，气温 25°C。", "last"]
        legacy = {
            "info": {"id": "legacy", "schema": 2, "time": 1},
            "spans": [{"id": 0, "name": "AstrMessageEvent"}],
            "pool": [],
            "links": [],
        }
        with sqlite3.connect(history.path) as conn:
            assert conn.execute("select count(*) from span_pages").fetchone()[0] > 0
            conn.execute(
                "insert into events values (?,?,?,?)",
                (
                    "legacy",
                    1,
                    json.dumps(legacy["info"]),
                    zlib.compress(json.dumps(legacy).encode()),
                ),
            )
        assert any(doc["snapshotRanges"] for doc in docs)
        await check_bookmarks(
            monitor, next(doc for doc in docs if doc["snapshotRanges"])
        )
        key = docs[0]["info"]["id"]
        history.bookmarks(key, (0, "start", 0, None, "开始"))
        history.bookmarks(key, (0, "start", 0, None, "改名"))
        assert len(history.bookmarks(key)) == 1
        assert not history.bookmarks("legacy")
        assert (await core.plugin_manager.reload(PLUGIN))[0]
        new = plugin(core)
        assert len(new.history.index) == len(docs) + 2
        assert new.history.read("legacy") == legacy
        assert new.history.bookmarks(key)[0]["name"] == "改名"
        assert new.history.bookmarks(key, (0, "start", 0, None, None)) == []
        new.history.bookmarks(key, (0, "start", 0, None, "随记录清理"))
        for doc in docs:
            assert new.history.read(doc["info"]["id"]) == doc
        await new.history.clear()
        admin = new.context.get_config()["dashboard"]["username"]
        with bind_request_context(NS(username=admin, query={})):
            prefs = json.loads((await new.state()).body)["preferences"]
            assert (
                prefs["listHidden"]
                and prefs["dock"] == "right"
                and prefs["treeWidth"] is None
            )
            print("VIEW_PREFERENCES_RELOAD_OK")
        with sqlite3.connect(history.path) as conn:
            for table in ("events", "span_pages", "bookmarks"):
                assert conn.execute(f"select count(*) from {table}").fetchone()[0] == 0
        print("CORE_OK", flush=True)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        await core.stop()


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(main(), timeout=115))
    except BaseException:
        traceback.print_exc()
        os._exit(1)
