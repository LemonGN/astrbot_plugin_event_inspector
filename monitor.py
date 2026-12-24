"""Function boundaries for AstrBot's event loop, without driving application code."""

import asyncio
import inspect
import sys
from functools import partial
from pathlib import Path

import astrbot
from astrbot.core.event_bus import EventBus

from .ingress import PLATFORM_CALLS
from .objects import MISSING

CORE = str(Path(astrbot.__file__).resolve().parent) + "/"
HERE = Path(__file__).resolve().parent
PLUGINS = str(HERE.parent) + "/"
SELF = str(HERE) + "/"


def callback_code(fn):
    while isinstance(fn, partial):
        fn = fn.func
    return getattr(fn, "__code__", None)


def annotate(span, code):
    path = code.co_filename
    span["file"] = (
        "astrbot/" + path[len(CORE) :]
        if path.startswith(CORE)
        else "plugins/" + path[len(PLUGINS) :]
    )
    span["line"] = code.co_firstlineno


class Monitor:
    """Install one interpreter tool while an inspector has active captures."""

    def __init__(self, owner):
        self.owner = owner
        self.api = getattr(sys, "monitoring", None)
        self.tool = None
        self.local = {}
        self.handlers = {}
        self.error = None

    def start(self):
        if self.tool is not None:
            return
        self.error = None
        if not self.api:
            self.error = "需要 Python 3.12 或更高版本"
            return
        m = self.api
        e = m.events
        for slot in (3, 4):
            try:
                m.use_tool_id(slot, "astrbot_event_inspector")
            except ValueError:
                continue
            self.tool = slot
            break
        if self.tool is None:
            self.error = "Python 监控编号已被使用"
            return
        try:
            self.loop = asyncio.get_running_loop()
            self.create = getattr(self.loop.create_task, "__code__", None)
            self.handlers = {
                e.PY_START: self.enter,
                e.PY_RETURN: self.leave,
                e.PY_UNWIND: self.unwind,
                e.PY_YIELD: self.suspend,
                e.PY_RESUME: self.resume,
                e.PY_THROW: self.resume,
                e.C_RETURN: self.registered,
            }
            for event, fn in self.handlers.items():
                m.register_callback(self.tool, event, fn)
            # The bus normally entered its infinite loop before tracing began.
            self.instrument(EventBus.dispatch.__code__, e.CALL)
            self.put = asyncio.Queue.put_nowait.__code__
            self.get = asyncio.Queue.get_nowait.__code__
            self.instrument(self.put, e.PY_RETURN)
            self.instrument(self.get, e.PY_RETURN)
            if self.create:
                self.instrument(self.create, e.PY_RETURN)
            m.set_events(self.tool, e.PY_START | e.PY_THROW | e.PY_UNWIND)
        except Exception as exc:
            self.error = "无法启用函数监控 · " + type(exc).__name__
            self.stop()

    def stop(self):
        if self.tool is None:
            return
        m, slot = self.api, self.tool
        self.tool = None
        m.set_events(slot, 0)
        for code in self.local.values():
            m.set_local_events(slot, code, 0)
        self.local.clear()
        for event in self.handlers:
            m.register_callback(slot, event, None)
        m.free_tool_id(slot)
        self.owner.ingress.preparing.clear()
        self.handlers.clear()

    def instrument(self, code, events):
        self.api.set_local_events(self.tool, code, events)
        self.local[id(code)] = code

    def enter(self, code, offset):
        """Only stable code-origin decisions may disable a location globally."""
        path = code.co_filename
        if (
            not path.startswith((CORE, PLUGINS))
            or path.startswith(SELF)
            or "/site-packages/" in path
            or "/.venv/" in path
        ):
            return self.api.DISABLE
        if self.tool is None:
            return
        try:
            if asyncio.get_running_loop() is not self.loop:
                return
        except RuntimeError:
            return
        try:
            if id(code) not in self.local:
                e = self.api.events
                events = e.PY_RETURN
                if code.co_flags & (
                    inspect.CO_GENERATOR
                    | inspect.CO_COROUTINE
                    | inspect.CO_ASYNC_GENERATOR
                ):
                    events |= e.PY_YIELD | e.PY_RESUME
                if (
                    "add_done_callback" in code.co_names
                    or code.co_qualname == "AgentEventStream.run"
                ):
                    events |= e.CALL
                self.instrument(code, events)
            frame = sys._getframe(1)
            task = asyncio.current_task()
            if (
                self.owner.enabled
                and self.owner.policy.monitor
                and "core" in self.owner.policy.options
                and code.co_name in PLATFORM_CALLS
                and "/platform/" in path
            ):
                self.owner.ingress.boundary(frame, "enter")
            if self.owner.background.tasks or self.owner.background.dropped:
                self.owner.background.enter(task, frame)
            current = self.owner._current()
            if not current:
                return
            trace, caller = current
            clock = trace.execution
            if not trace.monitored:
                return
            previous = clock.executing.get(task)
            if id(frame) in clock.wrapped or code in clock.wrapped:
                if previous is not None:
                    annotate(previous, code)
                return
            name = code.co_qualname
            plugin = (
                path[len(PLUGINS) :].split("/", 1)[0]
                if path.startswith(PLUGINS)
                else None
            )
            if not trace.policy.includes(
                code, plugin, "/builtin_stars/" in path, frame
            ):
                return
            if task is None and previous is None:
                # A callback inherits the context of its registration. Check the
                # actual completion handle before connecting it to that point.
                if not code.co_argcount:
                    return
                done = frame.f_locals.get(code.co_varnames[0])
                if not isinstance(done, asyncio.Future) and code.co_argcount > 1:
                    done = frame.f_locals.get(code.co_varnames[1])
                if not isinstance(done, asyncio.Future) or not done.done():
                    return
                # A single Future may have different closures sharing one code
                # object. Match the handle's callable, preserving its identity.
                handle = frame.f_back.f_locals.get("self") if frame.f_back else None
                if not isinstance(handle, asyncio.Handle):
                    return
                registration = clock.registrations.get(done, {}).get(
                    (id(handle._callback), id(code))
                )
                if not registration:
                    return
                parent, at = registration
                source = clock.roots.get(done)
                span = clock.callback(
                    parent,
                    name,
                    at,
                    trace.spans[source] if source else None,
                    frame=frame,
                )
            else:
                span = trace.begin(
                    caller,
                    "function",
                    name,
                    frame=frame,
                    internal=True,
                    generator=bool(
                        code.co_flags
                        & (inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR)
                    ),
                )
            if span is not None:
                annotate(span, code)
                clock.frames[id(frame)] = (span, previous, span)
                clock.switch(task, span)
        except Exception:
            self.failed()

    def registered(self, code, offset, fn, first):
        if code.co_qualname == "AgentEventStream.run":
            try:
                if (
                    fn is asyncio.Future.set_result
                    or getattr(fn, "__name__", None) == "set_result"
                ):
                    future = (
                        first
                        if isinstance(first, asyncio.Future)
                        else getattr(fn, "__self__", None)
                    )
                    current = self.owner._current()
                    if (
                        current
                        and current[0].agent
                        and isinstance(future, asyncio.Future)
                    ):
                        current[0].agent.streams.ack(future)
            except Exception:
                self.failed()
            return
        if (
            fn is not asyncio.Task.add_done_callback
            and fn is not asyncio.Future.add_done_callback
        ):
            return
        try:
            future = (
                first
                if isinstance(first, asyncio.Future)
                else getattr(fn, "__self__", None)
            )
            if (
                not isinstance(future, asyncio.Future)
                or future.done()
                or not future._callbacks
            ):
                return
            current = self.owner._current()
            if not current:
                return
            trace, caller = current
            handler = future._callbacks[-1][0]
            callback = callback_code(handler)
            if code is EventBus.dispatch.__code__ and caller == trace.bus["id"]:
                trace.bus["registered"] = trace.now()
                trace.mark("register", trace.bus, trace.bus["registered"])
            elif callback and callback.co_filename.startswith((CORE, PLUGINS)):
                trace.execution.registrations.setdefault(future, {})[
                    (id(handler), id(callback))
                ] = (
                    caller,
                    trace.now(),
                )
        except Exception:
            self.failed()

    def leave(self, code, offset, result):
        if self.tool is None:
            return
        try:
            frame = sys._getframe(1)
            if code.co_name in PLATFORM_CALLS and "/platform/" in code.co_filename:
                self.owner.ingress.boundary(frame, "exit", result)
            if code is self.put or code is self.get:
                current = self.owner._current()
                if current and current[0].agent:
                    local = frame.f_locals
                    current[0].agent.streams.transfer(
                        local["self"],
                        local["item"] if code is self.put else result,
                        code is self.put,
                        current[1],
                    )
                return
            if code is self.create:
                current = self.owner._current()
                if current and isinstance(result, asyncio.Task):
                    trace, caller = current
                    if self.owner.background.spawn(trace, caller, result):
                        return
                    trace.execution.spawned(result, caller, trace.now())
                    if trace.bus and caller == trace.bus["id"]:
                        trace.bus["created"] = trace.now()
                        trace.mark("spawn", trace.bus, trace.bus["created"])
                return
            self.exit(frame, None, result)
        except Exception:
            self.failed()

    def unwind(self, code, offset, exc):
        if id(code) in self.local:
            try:
                self.exit(sys._getframe(1), exc)
            except Exception:
                self.failed()

    def exit(self, frame, exc, result=MISSING):
        if (
            self.owner.background.slices
            and frame.f_code.co_qualname == "SubAgentService._execute"
        ):
            try:
                self.finish_frame(frame, exc, result)
            finally:
                self.owner.background.release(frame, exc)
            return
        self.finish_frame(frame, exc, result)

    def finish_frame(self, frame, exc, result=MISSING):
        current = self.owner._current()
        if not current:
            return
        trace, _ = current
        clock = trace.execution
        entry = clock.frames.pop(id(frame), None)
        if (
            not entry
            and (trace.policy.locals or "arguments" in trace.opt)
            and id(frame) in clock.wrapped
        ):
            wrapped = clock.executing.get(asyncio.current_task())
            if wrapped:
                trace.objects.frame(wrapped, frame, "out")
        if entry:
            span, previous, active = entry
            task = asyncio.current_task()
            if clock.executing.get(task) is active:
                clock.switch(task, previous)
            if active is not span:
                trace.end(active, exc)
            if isinstance(exc, (StopIteration, StopAsyncIteration)):
                trace.end(span, state="closed")
            else:
                trace.end(span, exc, frame=frame, result=result)
                if span["name"] == "SubAgentService.send" and not exc:
                    self.owner.background.queued(trace, span, frame)

    def suspend(self, code, offset, value):
        try:
            if code.co_name in PLATFORM_CALLS and "/platform/" in code.co_filename:
                self.owner.ingress.boundary(sys._getframe(1), "wait")
            current = self.owner._current()
            if not current:
                return
            trace, _ = current
            clock = trace.execution
            fid = id(sys._getframe(1))
            task = asyncio.current_task()
            entry = clock.frames.get(fid)
            if not entry and fid not in clock.wrapped:
                return
            # CPython distinguishes the value of an async generator yield
            # from a Future yielded by an await inside that generator.
            if (
                code.co_flags & inspect.CO_GENERATOR
                and not code.co_flags & inspect.CO_ITERABLE_COROUTINE
                or code.co_flags & inspect.CO_ASYNC_GENERATOR
                and type(value).__name__ == "async_generator_wrapped_value"
            ):
                if entry:
                    span, previous, active = entry
                    clock.switch(task, previous)
                    if active is not span:
                        trace.end(active)
                    if (
                        span["name"] == "SubAgentService._slot"
                        and trace.capabilities
                        and trace.capabilities.delegation
                    ):
                        trace.capabilities.delegation.acquired(span)
                    if trace.agent and span["name"] in (
                        "AgentEventStream.run",
                        "call_local_llm_tool",
                    ):
                        trace.observe_agent("yielded", span, sys._getframe(1).f_locals)
                    if code.co_flags & inspect.CO_GENERATOR:
                        trace.output(span, value, "yield")
                    if len(span["pauses"]) < 4096:
                        span["pauses"].append({"start": trace.now(), "end": None})
                        span["yields"] = len(span["pauses"])
                    else:
                        trace.limited = True
                return
            clock.park(task)
        except Exception:
            self.failed()

    def resume(self, code, offset, *ignored):
        if id(code) not in self.local:
            return
        try:
            if code.co_name in PLATFORM_CALLS and "/platform/" in code.co_filename:
                self.owner.ingress.boundary(sys._getframe(1), "resume")
            current = self.owner._current()
            if not current:
                return
            trace, _ = current
            clock = trace.execution
            task = asyncio.current_task()
            fid = id(sys._getframe(1))
            entry = clock.frames.get(fid)
            if not entry and fid not in clock.wrapped:
                return
            clock.unpark(task)
            if entry:
                span, _, _ = entry
                pauses = span["pauses"]
                if pauses and pauses[-1]["end"] is None:
                    pauses[-1]["end"] = trace.now()
                    active = clock.resume_span(span, task)
                    clock.frames[fid] = (span, clock.executing.get(task), active)
                    clock.switch(task, active)
        except Exception:
            self.failed()

    def failed(self):
        # A monitoring callback must never inject a probe exception into the app.
        try:
            current = self.owner._current()
            if current:
                current[0].failures += 1
        except Exception:
            pass
