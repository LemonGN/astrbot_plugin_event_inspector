"""Reversible, instance-scoped observation of the AstrBot 4.30 pipeline."""

import asyncio
import inspect
import sys
from contextvars import ContextVar
from dataclasses import replace
from functools import wraps

from astrbot import logger
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.runtime import AgentSession, AgentTurn
from astrbot.core.astr_agent_runtime import session as session_module
from astrbot.core.astr_agent_runtime.main_session import MainAgentSession
from astrbot.core.astr_agent_runtime.session import NativeAgentSession
from astrbot.core.event_bus import EventBus
from astrbot.core.pipeline import context_utils
from astrbot.core.pipeline.bootstrap import ensure_builtin_stages_registered
from astrbot.core.pipeline.process_stage.method import star_request
from astrbot.core.pipeline.process_stage.method.agent_request import (
    AgentRequestSubStage,
)
from astrbot.core.pipeline.process_stage.method.agent_sub_stages import internal
from astrbot.core.pipeline.process_stage.method.agent_sub_stages.internal import (
    InternalAgentSubStage,
)
from astrbot.core.pipeline.process_stage.method.agent_sub_stages.third_party import (
    ThirdPartyAgentSubStage,
)
from astrbot.core.pipeline.scheduler import PipelineScheduler
from astrbot.core.pipeline.stage import registered_stages
from astrbot.core.star.context import Context
from astrbot.core.star.star_handler import EventType, star_handlers_registry
from astrbot.core.utils.trace import TraceSpan

from .snapshots import clean, freeze
from .trace import Trace

MESSAGE_HOOKS = {
    EventType.OnWaitingLLMRequestEvent,
    EventType.OnLLMRequestEvent,
    EventType.OnAgentBeginEvent,
    EventType.OnAgentDoneEvent,
    EventType.OnLLMResponseEvent,
    EventType.OnUsingLLMToolEvent,
    EventType.OnLLMToolRespondEvent,
    EventType.OnDecoratingResultEvent,
    EventType.OnAfterMessageSentEvent,
    EventType.OnPluginErrorEvent,
}


def observe(fn, *args, **kwargs):
    """Keep probe failures outside the observed application's control flow."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        logger.warning(
            "Event inspector skipped %s (%s)", fn.__name__, type(exc).__name__
        )
        return None


class Inspector:
    def __init__(self, queue, store):
        self.queue = queue
        self.store = store
        self.enabled = False
        self.mode = "full"
        self.running = {}
        self.routing = {}
        self.patches = []
        self.scope = ContextVar("event_inspector", default=None)
        self.skipped = 0
        self.adapters = set()

    def _replace(self, owner, name, replacement):
        old = vars(owner).get(name)
        self.patches.append((owner, name, old, replacement))
        setattr(owner, name, replacement)

    def _restore(self):
        for owner, name, old, replacement in reversed(self.patches):
            if vars(owner).get(name) is replacement:
                if old is None:
                    delattr(owner, name)
                else:
                    setattr(owner, name, old)
        self.patches.clear()
        self.adapters.clear()

    def configure(self, enabled, mode):
        if enabled and not self.patches:
            try:
                self._install()
            except Exception:
                self._restore()
                raise
        self.enabled = enabled
        self.mode = mode
        if not enabled and not self.running:
            self._restore()

    def close(self, *, discard=False):
        self.enabled = False
        for trace in list(self.running.values()):
            if discard:
                trace.finished = True
                trace.event = None
            else:
                self._finish(trace, state="cancelled")
        self.running.clear()
        self.routing.clear()
        self._restore()

    def _start(self, event):
        if not self.enabled:
            return
        if len(self.running) >= 24:
            self.skipped += 1
            return
        trace = Trace(event, self.mode)
        self.running[id(event)] = trace
        self.routing[id(event.trace)] = trace
        cls = type(event)
        if cls not in self.adapters:
            self.adapters.add(cls)
            for method in ("send", "send_streaming"):
                if inspect.iscoroutinefunction(getattr(cls, method, None)):
                    self._method(cls, method, "send")

    def _finish(self, trace, exc=None, state="ok"):
        if trace.finished:
            return
        self.routing.pop(id(trace.event.trace), None)
        self.running.pop(id(trace.event), None)
        observe(trace.finish, exc, state)
        observe(self.store.enqueue, trace)
        if not self.enabled and not self.running:
            self._restore()

    def _install(self):
        # Queue.get delegates to get_nowait even when get was already pending
        # at activation. Exclude stop_platform's drain/requeue operation.
        pop = self.queue.get_nowait

        @wraps(pop)
        def dequeue():
            event = pop()
            if self.enabled and sys._getframe(1).f_code is asyncio.Queue.get.__code__:
                observe(self._start, event)
            return event

        self._replace(self.queue, "get_nowait", dequeue)
        record = TraceSpan.record

        @wraps(record)
        def on_record(span, action, **fields):
            trace = self.routing.get(id(span))
            if trace and action == "pipeline_end":
                if fields.get("error"):
                    trace.root["error"] = clean(str(fields["error"]))
                observe(self._finish, trace, state=fields.get("status", "error"))
            if trace and action == "config_routed":
                trace.root["profile"] = clean(str(fields.get("config_name", "")))
                trace.root["routed"] = trace.now()
            return record(span, action, **fields)

        self._replace(TraceSpan, "record", on_record)
        done = EventBus._on_task_done

        @wraps(done)
        def on_done(bus, task):
            event = bus._pending_tasks.get(task)
            if trace := self.running.get(id(event)):
                observe(
                    self._finish,
                    trace,
                    state="cancelled" if task.cancelled() else "error",
                )
            return done(bus, task)

        self._replace(EventBus, "_on_task_done", on_done)
        execute = PipelineScheduler.execute

        @wraps(execute)
        async def pipeline(scheduler, event):
            trace = self.running.get(id(event))
            if not trace or not self.routing.pop(id(event.trace), None):
                return await execute(scheduler, event)
            trace.root["dispatched"] = trace.now()
            span = observe(trace.begin, 0, "pipeline", "PipelineScheduler.execute")
            error = None
            try:
                return await self._timed(execute(scheduler, event), trace, span)
            except BaseException as exc:
                error = exc
                raise
            finally:
                observe(trace.end, span, error)
                observe(self._finish, trace, error)

        self._replace(PipelineScheduler, "execute", pipeline)
        ensure_builtin_stages_registered()
        for stage in [
            *registered_stages,
            star_request.StarRequestSubStage,
            AgentRequestSubStage,
            InternalAgentSubStage,
            ThirdPartyAgentSubStage,
        ]:
            self._method(stage, "process", "stage")
        self._method(PipelineScheduler, "_process_stages", "helper")
        self._method(AgentSession, "run_turn", "turn")
        self._method(NativeAgentSession, "execute_turn", "turn")
        self._method(MainAgentSession, "_prepare_turn", "turn")
        self._method(NativeAgentSession, "_finish_turn", "turn")
        self._method(AgentTurn, "events", "helper")
        self._method(AgentTurn, "result", "helper")
        self._method(Context, "tool_loop_agent", "turn")
        self._method(Context, "llm_generate", "llm")
        self._method(ToolLoopAgentRunner, "step_until_done", "runner")
        self._method(ToolLoopAgentRunner, "step", "step")
        self._method(ToolLoopAgentRunner, "_native_step", "producer")
        self._method(ToolLoopAgentRunner, "_recorded_responses", "llm")
        self._method(ToolLoopAgentRunner, "_recorded_tool_results", "tool")
        for module, name in [
            (internal, "present_turn"),
            (session_module, "execute_native_loop"),
        ]:
            self._method(module, name, "helper")
        self._handlers()
        self._hook_handlers()
        emit = AgentTurn.emit

        @wraps(emit)
        def publish(turn, payload):
            result = emit(turn, payload)
            current = self._current()
            if current and current[0].event is turn.input.event:
                trace, parent = current
                observe(trace.execution.publish, trace.spans[parent], turn, payload)
            return result

        self._replace(AgentTurn, "emit", publish)

    def _current(self):
        scope = self.scope.get()
        if scope is not None:
            trace = self.running.get(scope[0])
            if trace and trace.id == scope[2] and scope[1] < len(trace.spans):
                return trace, scope[1]
        return None

    async def _timed(self, awaited, trace, span):
        if span is None or trace.finished or span["end"] is not None:
            return await awaited
        token = self.scope.set((id(trace.event), span["id"], trace.id))
        clock = trace.execution
        task = asyncio.current_task()
        previous = clock.executing.get(task)
        try:
            clock.switch(task, span)
            if previous is None:
                return await clock.drive(awaited, task)
            return await awaited
        finally:
            clock.switch(task, previous)
            self.scope.reset(token)

    def _method(self, owner, method, kind):
        original = getattr(owner, method)
        name = method if inspect.ismodule(owner) else f"{owner.__name__}.{method}"

        first_arg = next(iter(inspect.signature(original).parameters))

        @wraps(original)
        def wrapped(*positional, **kwargs):
            result = original(*positional, **kwargs)
            current = self._current()
            if not current:
                return result
            trace, _ = current
            instance = positional[0] if positional else kwargs[first_arg]
            args = positional[1:]
            params = None
            if kind == "stage" or method == "_process_stages":
                event = args[0] if args else kwargs.get("event")
                if event is not trace.event:
                    return result
                if len(args) > 1 or kwargs:
                    params = {
                        "args": args[1:],
                        "kwargs": {k: v for k, v in kwargs.items() if k != "event"},
                    }
            elif kind == "send":
                if instance is not trace.event or type(instance) is not owner:
                    return result
                params = {"args": args, "kwargs": kwargs}
            elif owner is ToolLoopAgentRunner:
                context = getattr(
                    getattr(instance, "run_context", None), "context", None
                )
                if getattr(context, "event", None) is not trace.event:
                    return result
                if kind == "runner":
                    params = {"max_step": args[0] if args else kwargs.get("max_step")}
                elif kind == "tool":
                    params = {
                        "name": getattr(args[0], "name", None) if args else None,
                        "arguments": args[2]
                        if len(args) > 2
                        else kwargs.get("arguments"),
                    }
            elif owner is AgentTurn:
                if instance.input.event is not trace.event:
                    return result
                params = {"turn_id": instance.id}
            elif kind == "turn" and owner is not Context:
                turn = args[0] if args else kwargs.get("turn", kwargs.get("input"))
                if (
                    getattr(getattr(turn, "input", turn), "event", None)
                    is not trace.event
                ):
                    return result
                params = {"turn_id": getattr(turn, "id", None)}
            elif owner is Context:
                if kwargs.get("event", trace.event) is not trace.event:
                    return result
                params = {
                    k: v
                    for k, v in kwargs.items()
                    if k not in ("event", "agent_context", "run_context")
                }
            return self._wrap(
                result,
                kind,
                name,
                instance=instance,
                args=params,
                helper=kind == "helper",
            )

        if inspect.iscoroutinefunction(original):
            inspect.markcoroutinefunction(wrapped)
        self._replace(owner, method, wrapped)

    def _handlers(self):
        call = star_request.call_handler

        @wraps(call)
        def handler_call(event, handler, *args, **kwargs):
            current = self._current()
            if not current or current[0].event is not event:
                return call(event, handler, *args, **kwargs)
            func = getattr(handler, "func", handler)
            name = getattr(func, "__qualname__", type(func).__name__)
            module = getattr(func, "__module__", "")
            plugin_name = module
            for meta in event.get_extra("activated_handlers") or ():
                if meta.handler is handler:
                    plugin = star_request.star_map.get(meta.handler_module_path)
                    plugin_name = (
                        getattr(plugin, "name", None) or meta.handler_module_path
                    )
                    break

            @wraps(func)
            def invoke(message, *values, **options):
                params = {"module": module, "args": values, "kwargs": options}
                result = handler(message, *values, **options)
                return self._wrap(
                    result, "handler", name, plugin=plugin_name, args=params
                )

            invoke.func = func
            return self._wrap(
                call(event, invoke, *args, **kwargs),
                "helper",
                "call_handler",
                helper=True,
                args={"handler": name},
            )

        self._replace(star_request, "call_handler", handler_call)

    def _hook_handlers(self):
        call = context_utils.call_event_hook

        @wraps(call)
        async def dispatch(event, hook_type, *args, **kwargs):
            result = call(event, hook_type, *args, **kwargs)
            current = self._current()
            if not current or current[0].event is not event:
                return await result
            return await self._wrap(
                result,
                "helper",
                "call_event_hook",
                helper=True,
                args={"hook": hook_type.name},
            )

        # Core imports this function by value, including lazy imports in agent_input.
        for key, module in list(sys.modules.items()):
            if (
                key.startswith(("astrbot.", "data.plugins."))
                and inspect.ismodule(module)
                and vars(module).get("call_event_hook") is call
            ):
                self._replace(module, "call_event_hook", dispatch)

        # ResultDecorateStage dispatches directly through the handler registry.
        lookup = star_handlers_registry.get_handlers_by_event_type

        @wraps(lookup)
        def get_handlers(event_type, *args, **kwargs):
            handlers = lookup(event_type, *args, **kwargs)
            if not handlers or event_type not in MESSAGE_HOOKS or not self._current():
                return handlers

            def wrap(meta):
                original = meta.handler
                if not inspect.iscoroutinefunction(original):
                    return meta
                plugin = star_request.star_map.get(meta.handler_module_path)
                plugin_name = getattr(plugin, "name", None) or meta.handler_module_path
                func = getattr(original, "func", original)
                name = getattr(func, "__qualname__", meta.handler_name)

                @wraps(original)
                async def invoke(event, *values, **options):
                    result = original(event, *values, **options)
                    current = self._current()
                    if not current or current[0].event is not event:
                        return await result
                    return await self._wrap(
                        result,
                        "handler",
                        name,
                        args={"args": values, "kwargs": options},
                        plugin=plugin_name,
                        hook=event_type.name,
                        priority=freeze(meta.extras_configs.get("priority", 0)),
                    )

                return replace(meta, handler=invoke)

            return [wrap(meta) for meta in handlers]

        self._replace(
            star_handlers_registry, "get_handlers_by_event_type", get_handlers
        )

    def _wrap(self, result, kind, name, instance=None, **fields):
        # Defer allocation until the first await/anext, especially for streams
        # constructed in one stage and consumed in a different task.
        if inspect.isasyncgen(result):
            return self._generate(result, kind, name, instance, fields)
        if inspect.iscoroutine(result):
            return self._await(result, kind, name, fields)
        return result

    async def _await(self, coroutine, kind, name, fields):
        current = self._current()
        if current is None:
            return await coroutine
        trace, caller = current
        span = observe(trace.begin, caller, kind, name, **fields)
        if span is None:
            return await coroutine
        error = None
        try:
            result = await self._timed(coroutine, trace, span)
            if trace.finished:
                return result
            if name == "AgentSession.run_turn":
                task = getattr(result, "_task", None)
                if task is not None:
                    trace.execution.created[task] = trace.now()
                span["turnId"] = result.id
            if name == "NativeAgentSession.execute_turn":
                status = getattr(getattr(result, "status", None), "value", None)
                if status in ("failed", "cancelled"):
                    if result.error:
                        span["error"] = clean(result.error.message)
                    observe(
                        trace.end,
                        span,
                        state="error" if status == "failed" else "cancelled",
                    )
            observe(trace.end, span)
            if kind == "handler" or result is not None:
                observe(trace.output, span, result, "return")
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            observe(trace.end, span, error)
            if kind == "handler" and not trace.finished and trace.mode != "basic":
                span["argsAfter"] = observe(trace.save, freeze(fields["args"]))

    async def _generate(self, generator, kind, name, instance, fields):
        current = self._current()
        span = None
        if current:
            trace, caller = current
            span = observe(trace.begin, caller, kind, name, **fields)
        if span is None:
            try:
                async for value in generator:
                    yield value
            finally:
                await generator.aclose()
            return
        clock = trace.execution
        if kind == "runner":
            observe(trace.checkpoint, span, instance, "初始")
        if kind == "step":
            parent = span["parent"]
            trace.steps[parent] = trace.steps.get(parent, 0) + 1
            span["round"] = trace.steps[parent]
        error = None
        try:
            while True:
                try:
                    value = await self._timed(anext(generator), trace, span)
                except StopAsyncIteration:
                    break
                if kind == "step":
                    observe(trace.payload, span, value)
                if name == "AgentTurn.events":
                    observe(clock.consume, span, value)
                point = observe(trace.pause, span, value)
                # Keep the logical edge separate from the context token. The
                # consuming scheduler runs outside the generator's active frame.
                if span["task"] == trace.spans[caller].get("task"):
                    clock.suspended[caller] = span["id"]
                try:
                    yield value
                finally:
                    if clock.suspended.get(caller) == span["id"]:
                        clock.suspended.pop(caller)
                    clock.delivering.pop(span["id"], None)
                    observe(trace.resume, point)
        except BaseException as exc:
            error = exc
            try:
                await self._timed(generator.aclose(), trace, span)
            except BaseException as close_exc:
                error = close_exc
                raise
            raise
        finally:
            observe(trace.end, span, error)
            if not trace.finished and kind == "step":
                parent = trace.spans[span["parent"]]
                if parent["kind"] == "runner":
                    observe(trace.checkpoint, parent, instance, f"Step {span['round']}")
            elif not trace.finished and kind == "runner":
                observe(trace.checkpoint, span, instance, "结束")
                span["reason"] = getattr(instance.run_context, "run_end_reason", None)
            elif not trace.finished and kind == "handler" and trace.mode != "basic":
                span["argsAfter"] = observe(trace.save, freeze(fields["args"]))
