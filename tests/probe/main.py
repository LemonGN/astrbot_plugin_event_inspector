"""Fixture plugin. Uses only the test adapter and runner."""

import asyncio

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Star
from astrbot.core.agent.tool import FunctionTool, ToolSet
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.pipeline.context_utils import call_event_hook
from astrbot.core.star.star_handler import EventType


class Probe(Star):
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
