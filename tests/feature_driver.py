"""Offline integration lab using real AstrBot delegation, MCP retry and tool paths."""

import asyncio
import json
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import anyio
from mcp.types import CallToolResult, TextContent, Tool

from astrbot.core.agent.agent import Agent
from astrbot.core.agent.events import TurnResult
from astrbot.core.agent.handoff import HandoffTool
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.mcp_client import MCPClient, MCPTool
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.runtime import (
    AgentInput,
    AgentPermissions,
    AgentSession,
    AgentSessionRef,
    InputReceipt,
)
from astrbot.core.agent.tool import ToolSet
from astrbot.core.astr_agent_runtime.main_agent import persona
from astrbot.core.astr_agent_runtime.subagents.context import SubAgentContext
from astrbot.core.astr_agent_runtime.subagents.service import SubAgentService
from astrbot.core.astr_agent_runtime.subagents.store import AgentScope, SubAgentStore
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.astr_agent_runtime.tools.computer_tools import fs
from astrbot.core.provider.entities import LLMResponse
from astrbot.core.skills.skill_manager import SkillInfo
from astrbot.core.utils.astrbot_path import get_astrbot_skills_path


def remote(server, fail):
    client = MCPClient()
    client._server_name = server
    client._mcp_server_config = {
        "headers": {"Authorization": "MCP_PRIVATE_784"},
        "command": "PRIVATE_COMMAND_951",
    }
    final = CallToolResult(
        content=[TextContent(type="text", text="remote error" if fail else "sunny")],
        structuredContent={"city": "杭州", "secret": "MCP_PRIVATE_784"},
        isError=fail,
    )

    async def response(**kwargs):
        await asyncio.sleep(0.002)
        return final

    async def broken(**kwargs):
        raise anyio.ClosedResourceError()

    async def connect(config, name):
        client.session = NS(call_tool=response)

    client.session = NS(call_tool=response if fail else broken)
    client.connect_to_server = connect
    client.list_tools_and_save = AsyncMock()
    return MCPTool(
        Tool(
            name="weather.lookup",
            description="Test forecast",
            inputSchema={"type": "object", "properties": {"city": {"type": "string"}}},
        ),
        client,
        server,
    )


class TestSession(AgentSession):
    async def history(self):
        return getattr(self, "received", [])

    async def execute_turn(self, turn):
        await self.work(turn)
        return TurnResult()

    def steer_turn(self, turn, input):
        receipt = InputReceipt()
        asyncio.get_running_loop().call_soon(receipt.resolve, True)
        self.received = [input.content[0].text]
        self.arrived.set()
        return receipt


async def resource_flow(context, turn, provider, workspace, tools):
    e = turn.input.event
    req = e.request_llm(prompt="weather")
    req.system_prompt = "system"
    plugin = SkillInfo(
        "weather",
        "plugin forecast",
        "/test/plugin/weather/SKILL.md",
        True,
        source_type="plugin",
        plugin_name="probe",
        plugin_id="probe",
    )
    await persona.apply_skills(
        req,
        {"computer_use_runtime": "local", "plugin_set": []},
        context,
        e,
        plugin_skills=[plugin],
    )
    assert "workspace forecast" in req.system_prompt
    req.system_prompt = (
        req.system_prompt + "additional"
        if isinstance(turn.input, AgentInput)
        else "rewritten"
    )
    req.func_tool = ToolSet(tools)
    calls = 0

    async def text_chat(**payload):
        nonlocal calls
        calls += 1
        if calls == 1:
            return LLMResponse(
                role="assistant",
                tools_call_ids=["m1", "m2"],
                tools_call_name=[t.name for t in tools],
                tools_call_args=[{"city": "杭州"}] * 2,
            )
        return LLMResponse(role="assistant", completion_text="done")

    provider.text_chat = text_chat
    runner = ToolLoopAgentRunner()
    wrapper = ContextWrapper(
        context=NS(
            event=e,
            _output_turn=turn if isinstance(turn.input, AgentInput) else None,
            context=context,
        )
    )
    path = str(workspace / "skills/weather/SKILL.md")
    reader = fs.FileReadTool()
    with patch.object(fs, "check_local_file_permission", return_value="denied"):
        await reader.call(wrapper, path)
    with patch.object(fs, "check_local_file_permission", return_value=None):
        await reader.call(wrapper, path, limit=2)
        await reader.call(wrapper, path)
        await reader.call(wrapper, str(workspace / "absent/SKILL.md"))
    await runner.reset(
        provider=provider,
        request=req,
        agent_hooks=BaseAgentRunHooks(),
        run_context=wrapper,
        streaming=False,
        tool_executor=FunctionToolExecutor(),
    )
    async for payload in runner.step_until_done(3):
        turn.emit(payload)
    assert calls == 2


async def check_features(core, tracer, history, event, fake_provider):
    workspace = Path("/tmp/offline-workspace")
    for root, desc in [
        (workspace / "skills", "workspace"),
        (Path(get_astrbot_skills_path()), "local"),
    ]:
        path = root / "weather" / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "---\nname: weather\ndescription: "
            + desc
            + " forecast\n---\nSKILL_TEST_BODY_742"
        )
    tools = [remote("north zone", False), remote("south_zone", True)]
    e = event("/capabilities", 151)
    ctx = core.star_context
    runtime = NS(close=AsyncMock())
    saved = NS(insert_preference_or_update=AsyncMock())
    service = SubAgentService(SubAgentStore(saved), {"external": runtime})
    owner = AgentSessionRef("external", "parent")
    umo = e.unified_msg_origin
    caller = SubAgentContext(
        context=ctx,
        event=e,
        agent_session=owner,
        subagent_scope=AgentScope(umo, "parent"),
        delegable_tools=ToolSet(tools),
        plugin_skills=[],
    )
    parent = TestSession("parent", umo)
    session_map = {}
    release = asyncio.Event()
    delivered = asyncio.Event()
    parent.arrived = asyncio.Event()
    parent.work = AsyncMock(side_effect=lambda turn: None)

    async def wait_parent(turn):
        await asyncio.wait_for(parent.arrived.wait(), 4)

    async def open_session(umo, session_id=None, **kwargs):
        if session_id == "parent":
            await delivered.wait()
            return parent
        if session_id:
            return session_map[session_id]
        s = TestSession("worker-" + str(len(session_map)), umo)
        session_map[s.id] = s
        s.arrived = asyncio.Event()

        async def work(turn):
            await release.wait()
            if s.id == "worker-0":
                await resource_flow(ctx, turn, fake_provider(), workspace, tools)
            else:
                await asyncio.sleep(0.01)

        s.work = work
        return s

    runtime.open_session = open_session
    service.delivery.context = NS(
        get_platform_inst=lambda pid: NS(meta=lambda: e.platform_meta),
        get_config=lambda **kw: {},
        get_event_queue=lambda: core.event_queue,
    )
    blocked = asyncio.Event()

    def patch_workspace(stack):
        for module, key, value in [
            (persona, "resolve_workspace_path", AsyncMock(return_value=workspace)),
            (fs, "get_booter", AsyncMock(return_value=None)),
            (fs, "is_local_runtime", lambda c: True),
            (fs, "_is_restricted_env", lambda c: False),
            (fs, "workspace_root_for_context", AsyncMock(return_value=workspace)),
        ]:
            stack.enter_context(patch.object(module, key, value))

    async def serve(context):
        ids = []
        for name in ("weather", "helper"):
            item = await service.spawn(
                caller,
                [{"type": "plain", "text": "forecast"}],
                runtime="external",
                name=name,
            )
            ids.append(item["agent_id"])
        service.list(caller)
        result = await service.wait(caller, ids, timeout_ms=0, mode="all")
        assert result["timed_out"]
        blocked.set()

    e.run_fixture = serve

    async def dispatch(item):
        core.event_queue.put_nowait(item)
        await asyncio.sleep(0)
        await asyncio.gather(*core.event_bus._pending_tasks)

    async def drain():
        for _ in range(400):
            await asyncio.sleep(0.01)
            if not tracer.running and not core.event_bus._pending_tasks:
                await history.queue.join()
                return
        raise AssertionError("background recordings did not settle")

    with ExitStack() as stack:
        stack.enter_context(patch.dict(core.agent_runtimes, {"external": runtime}))
        patch_workspace(stack)
        await dispatch(e)
        assert blocked.is_set()
        assert len(service._workers) == 2
        release.set()
        await asyncio.wait_for(asyncio.gather(*service._workers.values()), 15)
        delivered.set()
        await drain()
    await service.close()
    docs = [history.read(k) for k in history.index]
    await history.clear()
    e = event("/capabilities", 152)
    caller = SubAgentContext(
        context=ctx,
        event=e,
        agent_session=owner,
        subagent_scope=AgentScope(e.unified_msg_origin, "parent"),
    )
    service = SubAgentService(SubAgentStore(saved), {"external": runtime})
    service.delivery.context = ctx
    parent = TestSession("parent", e.unified_msg_origin)
    parent.arrived = asyncio.Event()
    parent.work = wait_parent
    delivered.clear()

    async def inject(context):
        handle = await parent.run_turn(AgentInput(e, AgentPermissions.from_event(e)))
        await asyncio.sleep(0)
        await service.spawn(
            caller, [{"type": "plain", "text": "steer"}], runtime="external"
        )
        delivered.set()
        await handle.result()

    e.run_fixture = inject
    await dispatch(e)
    await drain()
    await service.close()
    docs.extend(history.read(k) for k in history.index)
    await history.clear()
    e = event("/capabilities", 153)
    service = SubAgentService(SubAgentStore(saved), {"external": runtime})
    service.delivery.schedule = Mock()
    release.clear()
    caller = SubAgentContext(
        context=ctx,
        event=e,
        agent_session=owner,
        subagent_scope=AgentScope(e.unified_msg_origin, "parent"),
    )

    async def stress(context):
        for _ in range(14):
            await service.spawn(
                caller,
                [{"type": "plain", "text": "parallel"}],
                runtime="external",
                name="parallel",
            )
        await asyncio.sleep(0)

    before = tracer.skipped
    e.run_fixture = stress
    await dispatch(e)
    assert len(service._workers) == 14 and len(tracer.background.tasks) == 12
    assert tracer.skipped - before == 2
    release.set()
    await asyncio.wait_for(asyncio.gather(*service._workers.values()), 15)
    await drain()
    assert not tracer.background.tasks
    await service.close()
    batch = [history.read(k) for k in history.index]
    workers = [d for d in batch if d["info"].get("record") == "worker"]
    assert (
        len(workers) == 12
        and len({d["info"]["worker"]["agent"] for d in workers}) == 12
    )
    assert all(d["info"]["probeErrors"] == 0 for d in batch)
    assert all(len(d["agent"]["turns"]) == 1 for d in workers)
    assert not any(
        s["name"] == "SubAgentService._drive"
        for d in batch
        if not d["info"].get("record")
        for s in d["spans"]
    )
    print("BACKGROUND_STRESS_OK", len(workers), tracer.skipped - before, flush=True)
    await history.clear()
    e = event("/capabilities", 154)

    async def handoff(context):
        tool = HandoffTool(Agent(name="forecast", tools=tools))
        tool.provider_id = "fake"
        wrapper = ContextWrapper(context=SubAgentContext(context=ctx, event=e))
        for run in (
            FunctionToolExecutor._execute_handoff,
            FunctionToolExecutor._execute_handoff_background,
        ):
            responses = [r async for r in run(tool, wrapper, input="handoff test")]
            assert len(responses) == 1

    e.run_fixture = handoff
    with patch.object(
        ctx, "get_platform_inst", return_value=NS(meta=lambda: e.platform_meta)
    ):
        await dispatch(e)
        await drain()
    docs.extend(history.read(k) for k in history.index)
    await history.clear()
    tracer.configure(
        True, "custom", {"options": ["core", "agent", "delegation", "skillFlow", "mcp"]}
    )
    e = event("/capabilities", 155)

    async def private(context):
        provider = fake_provider()
        fake = NS(input=NS(event=e), emit=lambda _: None)
        await resource_flow(
            ctx,
            fake,
            provider,
            workspace,
            [remote("north zone", True), remote("south_zone", True)],
        )

    e.run_fixture = private
    with ExitStack() as stack:
        patch_workspace(stack)
        await dispatch(e)
        await drain()
    docs.extend(history.read(k) for k in history.index)
    tracer.configure(True, "full")
    await history.clear()
    e = event("/capabilities", 156)
    service = SubAgentService(SubAgentStore(saved), {"external": runtime})
    service.delivery.schedule = Mock()
    caller = SubAgentContext(
        context=ctx,
        event=e,
        agent_session=owner,
        subagent_scope=AgentScope(e.unified_msg_origin, "parent"),
    )
    release.clear()

    async def follow(context):
        item = await service.spawn(
            caller, [{"type": "plain", "text": "start"}], runtime="external"
        )
        agent = item["agent_id"]
        for _ in range(100):
            await asyncio.sleep(0.002)
            if agent in service._turn_handles:
                break
        assert agent in service._turn_handles
        await service.send(caller, agent, [{"type": "plain", "text": "follow"}])
        await asyncio.gather(*service._deliveries[agent])
        await service.cancel(caller, agent)
        await service.result(caller, agent)

    e.run_fixture = follow
    await dispatch(e)
    await drain()
    await service.close()
    docs.extend(history.read(k) for k in history.index)
    await history.clear()
    e = event("/capabilities", 157)
    followup = event("/capabilities", 157)
    service = SubAgentService(SubAgentStore(saved), {"external": runtime})
    service.delivery.schedule = Mock()

    def make_owner(item):
        return SubAgentContext(
            context=ctx,
            event=item,
            agent_session=owner,
            subagent_scope=AgentScope(e.unified_msg_origin, "parent"),
            send_to_user=False,
        )

    async def start(context):
        item = await service.spawn(
            make_owner(e), [{"type": "plain", "text": "start"}], runtime="external"
        )
        e.worker_id = item["agent_id"]

    async def append(context):
        await service.send(
            make_owner(followup),
            e.worker_id,
            [{"type": "plain", "text": "LATER_INPUT_856"}],
        )

    e.run_fixture = start
    followup.run_fixture = append
    await dispatch(e)
    await dispatch(followup)
    release.set()
    await asyncio.wait_for(asyncio.gather(*service._workers.values()), 10)
    await drain()
    await service.close()
    later = [history.read(k) for k in history.index]
    assert len(later) == 4, [
        (d["info"]["message"], d["info"]["probeErrors"]) for d in later
    ]
    workers = [d for d in later if d["info"].get("record") == "worker"]
    assert len(workers) == 2
    for d in workers:
        assert len(d["agent"]["turns"]) == 1 and not d["info"]["probeErrors"]
        item = d["info"]["delegated"][0]
        if item["sequence"] == 1:
            assert "LATER_INPUT_856" not in str(d)
        else:
            assert item["sequence"] == 2 and item["state"] == "completed"
    print("CROSS_MESSAGE_OK", flush=True)
    await history.clear()
    release.clear()
    service = SubAgentService(SubAgentStore(saved), {"external": runtime})
    service.delivery.schedule = Mock()
    e = event("/capabilities", 158)
    e.run_fixture = start
    await dispatch(e)
    assert tracer.background.tasks
    tracer.close(discard=True)
    await history.clear()
    release.set()
    await asyncio.wait_for(asyncio.gather(*service._workers.values()), 10)
    await service.close()
    await history.queue.join()
    assert not history.index and not tracer.running and not tracer.background.tasks
    tracer.configure(True, "full")
    print("BACKGROUND_CLEAR_OK", flush=True)
    e = event("/capabilities", 159)

    async def client_errors(context):
        for expected in (ValueError, TimeoutError, asyncio.CancelledError):
            client = MCPClient()
            client._server_name = "offline"
            client._reconnect = AsyncMock()
            if expected is not ValueError:
                client.session = NS(call_tool=AsyncMock(side_effect=expected()))
            try:
                await client.call_tool_with_reconnect(
                    "offline", {}, timedelta(seconds=1)
                )
            except expected:
                continue
            raise AssertionError("expected client error")

    e.run_fixture = client_errors
    await dispatch(e)
    await drain()
    docs.extend(history.read(k) for k in history.index)
    for doc in docs:
        meta = doc["info"]
        print(
            "FEATURE_LAB",
            meta.get("record"),
            meta["group"],
            meta["state"],
            meta["probeErrors"],
            meta["omissions"],
            len(doc.get("capabilities", {}).get("rows", [])),
            flush=True,
        )
    Path("/lab/features.json").write_text(json.dumps(docs))
    await history.clear()
