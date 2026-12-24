"""Fixture plugin. Uses only the test adapter and runner."""

import asyncio
from types import SimpleNamespace

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Star
from astrbot.core.agent.events import TextDelta, TurnResult
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.response import AgentResponse
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.runtime import AgentInput, AgentPermissions, AgentSession
from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.astr_agent_runtime.history import save_agent_history
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.pipeline.context_utils import call_event_hook
from astrbot.core.provider.entities import LLMResponse
from astrbot.core.star.star_handler import EventType


class HistorySession(AgentSession):
    async def history(self):
        return []

    async def execute_turn(self, turn):
        async def commit(messages, usage):
            await asyncio.sleep(0.002)
            if turn.id == self.broken:
                raise RuntimeError("offline history failure")

        req = turn.input.event.request_llm(prompt="offline")
        req.conversation = SimpleNamespace(cid="local")
        await save_agent_history(
            req=req,
            llm_response=LLMResponse(role="assistant", completion_text="done"),
            all_messages=[],
            runner_stats=None,
            commit=commit,
        )
        return TurnResult()


class TestHooks(BaseAgentRunHooks):
    async def on_tool_start(self, run_context, tool, tool_args):
        if tool_args.get("city") == "上海":
            tool_args["city"] = "杭州"


class StreamRunner(ToolLoopAgentRunner):
    async def _native_step(self):
        yield AgentResponse("context.updated", {"messages": []})
        yield AgentResponse("context.appended", {"messages": []})
        yield TextDelta(message_id="sample", part_index=0, text="unacknowledged")


class Probe(Star):
    @filter.command("capabilities")
    async def capabilities(self, event: AstrMessageEvent):
        await event.run_fixture(self.context)
        yield event.plain_result("fixture complete")

    @filter.llm_tool(name="inspector_weather")
    async def weather(self, event: AstrMessageEvent, city: str):
        """Look up test weather.

        Args:
            city(string): City to check.
        """
        if city == "fail":
            raise ValueError("offline failure")
        if city == "send":
            return event.plain_result("weather direct")
        return city + "晴"

    @filter.llm_tool(name="inspector_yield")
    async def weather_parts(self, event: AstrMessageEvent, city: str):
        """Return one tool result as a generator.

        Args:
            city(string): City to check.
        """
        yield city + "多云"

    @filter.command("sessionmix")
    async def sessionmix(self, event: AstrMessageEvent):
        session = HistorySession("shared", event.unified_msg_origin)
        turns = [
            await session.run_turn(
                AgentInput(event, AgentPermissions.from_event(event))
            )
            for _ in range(3)
        ]
        session.broken = turns[1].id
        turns[2].request_stop()
        await session.wait_for_idle()
        yield event.plain_result("settled")

    async def fail_sink(self, response):
        raise ValueError("offline sink failure")

    async def consume(self, response):
        return response.type == "context.updated"

    @filter.command("streamstop")
    async def streamstop(self, event: AstrMessageEvent):
        runner = StreamRunner()
        await runner.reset(**event.runner_config, conversation_event_sink=self.consume)
        runner._context_initialized = True
        stream = runner.step()
        await anext(stream)
        await stream.aclose()
        for sink in (None, self.fail_sink):
            runner = StreamRunner()
            await runner.reset(**event.runner_config, conversation_event_sink=sink)
            runner._context_initialized = True
            stream = runner.step()
            try:
                await anext(stream)
            except ValueError:
                pass
            finally:
                await stream.aclose()
        yield event.plain_result("closed")

    @filter.command("agentlab")
    async def lab(self, event: AstrMessageEvent):
        event.lab_tool = self.context.get_llm_tool_manager().get_func(
            "inspector_weather"
        )
        event.lab_parts = self.context.get_llm_tool_manager().get_func(
            "inspector_yield"
        )
        event.lab_hooks = TestHooks()
        yield event.request_llm(prompt="lab")

    @filter.command("twice")
    async def twice(self, event: AstrMessageEvent):
        event.set_extra("n", 1)
        yield event.plain_result("first")
        await asyncio.sleep(0.015)
        event.set_extra("n", 2)
        yield event.plain_result("second")

    @filter.command("twosends")
    async def direct(self, event: AstrMessageEvent):
        await event.send(MessageChain().message("first"))
        await event.send(MessageChain().message("second"))

    @filter.command("byreturn")
    async def byreturn(self, event: AstrMessageEvent):
        return event.request_llm(prompt=event.message_str)

    @filter.command("byyield")
    async def byyield(self, event: AstrMessageEvent):
        yield event.request_llm(prompt=event.message_str)
        event.set_extra("resumed", True)

    @filter.command("inline")
    async def inline(self, event: AstrMessageEvent):
        llm = await self.context.tool_loop_agent(
            event=event,
            chat_provider_id="fake",
            prompt="天气",
            system_prompt="test",
            tools=ToolSet(
                [
                    FunctionTool(
                        name="get_weather", description="get weather", parameters={}
                    )
                ]
            ),
        )
        yield event.plain_result(llm.completion_text)

    @filter.command("natural")
    async def natural(self, event: AstrMessageEvent):
        pass

    @filter.command("mixed")
    async def mixed(self, event: AstrMessageEvent):
        yield event.plain_result("first")
        yield event.request_llm(prompt="hi")
        yield event.plain_result("last")

    @filter.command("stream")
    async def stream(self, event: AstrMessageEvent):
        event.set_extra("enable_streaming", True)
        yield event.request_llm(prompt=event.message_str)

    @filter.command("testhooks")
    async def probe(self, event: AstrMessageEvent):
        req = event.request_llm(prompt="before")
        await call_event_hook(event, EventType.OnLLMRequestEvent, req)
        await asyncio.create_task(
            call_event_hook(event, EventType.OnLLMToolRespondEvent, None, {}, None)
        )
        assert req.prompt == "changed" and event.get_extra("tool_handled")
        return event.plain_result("OK")

    @filter.command("stalled")
    async def stalled(self, event: AstrMessageEvent):
        event.entered.set()
        await asyncio.sleep(500)

    @filter.command("breakhere")
    async def broken(self, event: AstrMessageEvent):
        raise ValueError("expected failure")

    @filter.on_decorating_result(priority=8)
    async def decorate_first(self, event: AstrMessageEvent):
        await asyncio.sleep(0.002)
        event.set_extra("pre", "first")
        return "observed"

    @filter.on_decorating_result(priority=1)
    async def decorate_last(self, event: AstrMessageEvent):
        event.set_extra("pre", "last")

    @filter.after_message_sent()
    async def after(self, event: AstrMessageEvent):
        event.set_extra("sent", True)

    @filter.on_waiting_llm_request()
    async def waiting(self, event: AstrMessageEvent):
        event.set_extra("before_llm", True)

    @filter.on_llm_request()
    async def request(self, event, req):
        req.prompt = "changed"

    @filter.on_llm_tool_respond()
    async def tool(self, event, tool, args, result):
        event.set_extra("tool_handled", True)

    @filter.command("versions")
    async def versions(self, event: AstrMessageEvent):
        def update(value):
            local_number = value + 1
            event.set_extra("counter", local_number)
            event.set_extra("nullable", None)
            event.get_extra().pop("temporary", None)
            return None

        event.set_extra("temporary", True)
        first = event.request_llm(prompt="PROMPT_301_SENSITIVE")
        second = event.request_llm(prompt="PROMPT_301_SENSITIVE")
        event.set_extra("selected", first)
        update(4)
        event.set_extra("selected", second)
        event.set_extra("api_key", "SECRET_301_SENSITIVE")
        assert event.get_extra("api_key") == "SECRET_301_SENSITIVE"
        return event.plain_result("BODY_301_SENSITIVE")

    @filter.command("overlap")
    async def overlap(self, event: AstrMessageEvent):
        async def background():
            await event.release.wait()
            event.set_extra("completed", event.message_obj.message_id)
            return event.message_obj.message_id

        event.child = asyncio.create_task(background())
        event.entered.set()
        await event.finish.wait()
        return event.plain_result(event.message_obj.message_id)

    @filter.command("tasks")
    async def tasks(self, event: AstrMessageEvent):
        def recurse(depth):
            return 1 + recurse(depth - 1) if depth else 0

        async def child():
            await asyncio.sleep(0.003)
            return recurse(3)

        async def parts():
            yield "a"
            await asyncio.sleep(0.001)
            yield "b"

        def complete(future):
            event.set_extra("answer", future.result())

        def register(key):
            def report(future):
                event.set_extra(key, future.result())

            task.add_done_callback(report)

        async def shared():
            yield 1
            await asyncio.sleep(0.001)
            yield 2

        async def next_part():
            return await anext(iterator)

        task = asyncio.create_task(child())
        register("first_result")
        register("second_result")
        task.add_done_callback(complete)
        values = [value async for value in parts()]
        await task
        assert event.get_extra("first_result") == event.get_extra("second_result") == 3
        iterator = shared()
        assert await anext(iterator) == 1
        assert await asyncio.create_task(next_part()) == 2
        await iterator.aclose()
        return event.plain_result("".join(values) + str(event.get_extra("answer")))
