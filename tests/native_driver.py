"""Exercise AstrBot core in a fresh offline container with the local probe plugin.

The model provider, tool, setup and outgoing platform use offline fixtures.
"""

import asyncio
import json
import os
import traceback
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from mcp.types import CallToolResult, TextContent

from astrbot.core import LogBroker, db_helper
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.astr_agent_runtime.main_session import MainAgentSession
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.message.components import Plain
from astrbot.core.pipeline.scheduler import PipelineScheduler
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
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
    provider = fake_provider()
    req.func_tool = ToolSet(
        [FunctionTool(name="get_weather", description="get weather", parameters={})]
    )
    runner = ToolLoopAgentRunner()
    await runner.reset(
        provider=provider,
        request=req,
        agent_hooks=BaseAgentRunHooks(),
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


def fake_provider():
    provider = Mock(spec=Provider, provider_config={"id": "fake"})
    provider.get_model.return_value = "offline"
    provider.meta.return_value = NS(type="demo")
    calls = 0

    async def text_chat(**payload):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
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
    FunctionToolExecutor.execute = fake_tool
    monitor = plugin(core)
    tracer, history = monitor.inspector, monitor.history
    worker = asyncio.create_task(core.event_bus.dispatch(), name="event_bus")
    await asyncio.sleep(0)
    original = PipelineScheduler.execute
    tracer.configure(True, "full")
    try:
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
        ]
        recorded = asyncio.Event()
        enqueue = history.enqueue

        def signal(trace):
            enqueue(trace)
            if len(history.index) >= len(msgs):
                recorded.set()

        history.enqueue = signal
        events = [event(msg, i) for i, msg in enumerate(msgs)]
        for e in events:
            core.event_queue.put_nowait(e)
        await asyncio.wait_for(recorded.wait(), 8)
        assert not tracer.running
        await history.queue.join()
        for e in events:
            print("SENT", e.message_str, e.outputs, flush=True)

        tracer.configure(False, "full")
        assert original is PipelineScheduler.execute
        assert "get_nowait" not in vars(core.event_queue)
        tracer.configure(True, "basic")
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
        docs = [history.read(key) for key in history.index]
        assert len(docs) == len(msgs) + 1
        assert not history.failures
        for doc in docs:
            print(
                "EVENT",
                doc["info"]["message"],
                doc["info"]["state"],
                [
                    (s["id"], s["parent"], s.get("task"), s["name"])
                    for s in doc["spans"]
                ],
                doc.get("links"),
                flush=True,
            )
        assert "DO_NOT_WRITE" not in str(docs)
        Path("/lab/native_examples.json").write_text(
            json.dumps(docs, ensure_ascii=False)
        )
        assert events[0].outputs == events[1].outputs == ["first", "second"]
        assert events[3].get_extra("resumed")
        for i in (2, 3, 6, 7, 8, 9):
            assert "上海今天晴" in "".join(events[i].outputs)
        assert events[8].outputs == ["first", "上海今天晴，气温 25°C。", "last"]
        assert (await core.plugin_manager.reload(PLUGIN))[0]
        assert len(plugin(core).history.index) == len(docs)
        print("CORE_OK", flush=True)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        await core.stop()


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(main(), timeout=45))
    except BaseException:
        traceback.print_exc()
        os._exit(1)
