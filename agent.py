"""Project real AstrBot calls onto Session, Turn, Runner and Step groups."""

from functools import partial
from itertools import islice
from types import FunctionType, MethodType

from astrbot.core.agent.response import AgentResponse

from .objects import MISSING, parameters, raw
from .streams import Streams, label


def scalar(value):
    if type(value).__name__ == "AgentState":
        return label(raw(value).get("_name_"))
    value = raw(value).get("_value_", value)
    return value if type(value) in (int, bool) else label(value)


def call_ids(messages):
    if type(messages) in (list, tuple):
        for message in islice(messages, 512):
            data = message if type(message) is dict else raw(message)
            if data.get("role") == "tool" and (key := label(data.get("tool_call_id"))):
                yield key


class Agent:
    """Keep groups separate from execution ancestry and defer no business work."""

    def __init__(self, trace):
        self.trace = trace
        self.opt = trace.opt
        self.turns = {}
        self.runners = {}
        self.steps = {}
        self.streams = Streams(trace)
        self.bindings = {}
        self.contexts = {}
        self.sink_codes = set()
        self.handlers = set()
        self.links = {}
        self.calls = {}
        self.models = {}

    def names(self):
        terms = {}
        for step in self.steps.values():
            for item in (*step["tools"], *step["requests"]):
                for field in ("name", "provider", "model"):
                    value = item.get(field)
                    if type(value) is str and len(terms) < 32:
                        terms[value] = None
        return list(terms)

    def export(self):
        return {
            "version": 1,
            "turns": list(self.turns.values()),
            "runners": list(self.runners.values()),
            "events": self.streams.rows,
            "readers": list(self.streams.readers.values()),
        }

    def close(self):
        self.streams.close()
        self.contexts.clear()
        self.bindings.clear()
        self.sink_codes.clear()
        self.models.clear()
        self.calls.clear()
        self.links.clear()
        self.handlers.clear()

    def save(self, value, option=None, category=None):
        if option and option not in self.opt or category and category not in self.opt:
            return None
        return self.trace.save(self.trace.objects.copy(value, category=category))

    def ancestor(self, span, mapping):
        i = span["parent"]
        while i:
            if i in mapping:
                return mapping[i]
            i = self.trace.spans[i]["parent"]

    def turn(self, turn):
        if turn is None or turn.input.event is not self.trace.event:
            return
        if turn.id not in self.turns:
            self.turns[turn.id] = {
                "id": turn.id,
                "session": label(turn.session.id),
                "runtime": label(turn.session.runtime_name),
            }
        return self.turns[turn.id]

    def scheduled(self, span, turn):
        entry = self.turn(turn)
        if not entry:
            return
        session = turn.session
        entry.update(
            span=span["id"],
            scheduled=span["end"],
            pending=session.pending_turn_count,
            active=getattr(session.active_turn, "id", None),
        )
        if turn._task:
            entry["task"] = self.trace.execution.number(turn._task)
        self.bindings[span["id"]] = entry

    def publish(self, span, turn, payload):
        info = self.turn(turn)
        if not info or not (row := self.streams.publish(span, turn, payload)):
            return
        data = raw(payload)
        if row["type"] == "turn.started":
            info.update(started=row["at"], startSpan=row["span"])
        elif row["type"] == "turn.prepared":
            info.update(
                prepared=row["span"],
                model=label(data.get("model")),
                provider=label(data.get("provider_id")),
                persona=label(data.get("persona_id")),
                streaming=data.get("streaming"),
            )
            if "toolset" in self.opt:
                info["tools"] = self.save(data.get("tool_names"))
        elif row["type"] == "turn.finished":
            result = payload.result
            info.update(
                finished=row["at"],
                finishSpan=row["span"],
                status=scalar(result.status),
                reason=label(result.reason),
                usage=self.save(result.usage),
                metrics=self.save(result.metrics),
                result=self.save(result, "turnResult"),
            )
            if result.error:
                info["error"] = self.save(result.error, "errors")

    def runner(self, span, local):
        runner = local["self"]
        data = {
            "span": span["id"],
            "budget": local.get("max_step"),
            "steps": [],
            "streaming": runner.streaming,
            "state": scalar(runner._state),
            "request": self.save(runner.req, "request"),
        }
        self.runners[span["id"]] = data
        output = raw(runner.run_context.context).get("_output_turn")
        if output is not None and getattr(output, "id", None) in self.turns:
            data["turn"] = output.id
        elif (entry := self.ancestor(span, self.bindings)) and not self.ancestor(
            span, self.runners
        ):
            data["turn"] = entry["id"]
        sink = runner._conversation_event_sink
        if isinstance(sink, (MethodType, FunctionType)):
            self.sink_codes.add(sink.__code__)

    def step(self, span, runner):
        loop = self.ancestor(span, self.runners)
        if not loop:
            self.runner(span, {"self": runner})
            loop = self.runners[span["id"]]
            loop["standalone"] = True
        step = {
            "span": span["id"],
            "runner": loop["span"],
            "round": len(loop["steps"]) + 1,
            "requests": [],
            "tools": [],
            "contexts": [],
            "state": scalar(runner._state),
        }
        loop["steps"].append(step)
        self.steps[span["id"]] = step
        self.streams.start_step(runner, step)

    def begin(self, span, frame):
        if frame is None:
            return
        name = span["name"]
        sid = span["id"]
        if name == "AgentTurn.events":
            self.streams.reader(span)
        elif name == "AgentEventStream.emit":
            local = frame.f_locals
            self.streams.emit(span, local["self"], local["response"])
            parent = frame.f_back
            if (
                parent
                and parent.f_code.co_name == "_recorded_responses"
                and raw(local["response"]).get("type") == "request.started"
                and (model := self.ancestor(span, self.models))
            ):
                model["providerArgs"] = self.save(
                    parent.f_locals.get("payload"), "arguments"
                )
        elif name == "AgentSession.run_turn.<locals>.completed":
            if entry := self.ancestor(span, self.bindings):
                entry.update(callback=sid, completed=span["start"])
        elif name in (
            "NativeAgentSession.execute_turn",
            "MainAgentSession._prepare_turn",
            "DelegatedAgentSession._prepare_turn",
            "NativeAgentSession._finish_turn",
        ):
            if entry := self.turn(frame.f_locals.get("turn")):
                self.bindings[sid] = entry
                entry[
                    {
                        "execute_turn": "execute",
                        "_prepare_turn": "prepare",
                        "_finish_turn": "cleanup",
                    }[frame.f_code.co_name]
                ] = sid
        elif frame.f_code.co_name in ("text_chat", "text_chat_stream"):
            if model := self.ancestor(span, self.models):
                model.setdefault("providerSpan", sid)
        elif name == "save_agent_history":
            if entry := self.ancestor(span, self.bindings):
                entry["history"] = sid
                entry["historyInput"] = self.messages(
                    frame.f_locals.get("all_messages")
                )
        elif span["kind"] == "runner":
            self.runner(span, frame.f_locals)
        elif span["kind"] == "step":
            self.step(span, frame.f_locals["self"])
        elif frame.f_code in self.sink_codes:
            record = next(
                (v for v in parameters(frame).values() if isinstance(v, AgentResponse)),
                None,
            )
            loop = self.ancestor(span, self.runners)
            if record is not None and loop:
                step = self.ancestor(span, self.steps)
                self.streams.sink(span, record, loop["span"], step and step["span"])
        elif name in (
            "ToolLoopAgentRunner._step",
            "ToolLoopAgentRunner._native_step",
            "ToolLoopAgentRunner._recorded_responses",
            "ToolLoopAgentRunner._recorded_tool_results",
            "ContextManager.process",
            "ProviderRequest.append_tool_calls_result",
            "ToolLoopAgentRunner._append_context_messages",
        ) or frame.f_code.co_name in {"on_tool_start", "on_tool_end"}:
            if step := self.ancestor(span, self.steps):
                self.step_call(step, span, frame)
        elif (
            span["kind"] == "send"
            or name.startswith("FunctionToolExecutor.")
            or name == "call_local_llm_tool"
            or frame.f_code in self.handlers
        ):
            call = self.ancestor(span, self.calls)
            if call:
                if span["kind"] == "send":
                    call.setdefault("sends", []).append(sid)
                elif name == "call_local_llm_tool":
                    call["local"] = sid
                    handler = frame.f_locals.get("handler")
                    while isinstance(handler, partial):
                        handler = handler.func
                    if isinstance(handler, (MethodType, FunctionType)):
                        self.handlers.add(handler.__code__)
                elif name.startswith("FunctionToolExecutor."):
                    call.setdefault("executor", []).append(sid)
                    if name.endswith("_run_in_background"):
                        call["background"] = sid
                elif (
                    frame.f_code in self.handlers
                    and call.get("local")
                    and "handler" not in call
                ):
                    call["handler"] = sid

    def step_call(self, step, span, frame):
        name = frame.f_code.co_name
        local = frame.f_locals
        sid = span["id"]
        if name == "_native_step":
            step["native"] = sid
        elif name == "_step":
            step["implementation"] = sid
        elif name == "process":
            data = {"span": sid, "before": self.messages(local["messages"])}
            step["contexts"].append(data)
            self.contexts[sid] = (local["messages"], None, data)
        elif name == "_recorded_responses":
            runner = local["self"]
            current = runner.run_context.messages
            if step["contexts"]:
                key = step["contexts"][-1]["span"]
                if key in self.contexts:
                    _, result, data = self.contexts.pop(key)
                    data.update(
                        adopted=self.messages(current),
                        sameReturned=current is result,
                        at=sid,
                    )
            model = {
                "span": sid,
                "streaming": local.get("streaming"),
                "request": self.save(runner.req, "request"),
                "messages": self.messages(local["contexts"]),
            }
            step["requests"].append(model)
            self.models[sid] = model
            self.relate(step, local["contexts"], "next", sid)
        elif name == "on_tool_end":
            parent = frame.f_back
            if parent and parent.f_code.co_name == "_handle_function_tools":
                key = label(parent.f_locals.get("func_tool_id"))
                for call in reversed(step["tools"]):
                    if key and call["call_id"] == key:
                        call["hookEnd"] = sid
                        break
        elif name == "on_tool_start":
            parent = frame.f_back
            if parent and parent.f_code.co_name == "_handle_function_tools":
                values = parent.f_locals
                call = self.tool(step, label(values.get("func_tool_id")))
                if call:
                    call.update(
                        hook=sid,
                        before=self.save(values["valid_params"], "arguments", "tools"),
                    )
                    self.links[sid] = call
                    if "toolset" in self.opt:
                        tool = raw(values.get("func_tool"))
                        call["schema"] = self.save(
                            {
                                k: tool.get(k)
                                for k in ("name", "description", "parameters")
                            },
                            "toolset",
                            "tools",
                        )
        elif name == "_recorded_tool_results":
            call = self.tool(step, label(local.get("call_id")))
            if call:
                call.update(
                    span=sid, after=self.save(local["arguments"], "arguments", "tools")
                )
                self.calls[sid] = call
        elif name == "_append_context_messages":
            self.relate(step, local["messages"], "append", sid)
        elif name == "append_tool_calls_result":
            results = raw(local.get("tool_calls_result")).get("tool_calls_result")
            self.relate(step, results, "requestAppend", sid)

    def messages(self, values):
        if "messages" in self.opt and type(values) is list:
            return self.trace.message_snapshot(values)

    def relate(self, step, messages, field, sid):
        ids = set(call_ids(messages))
        if not ids:
            return
        loop = self.runners[step["runner"]]
        for previous in reversed(loop["steps"]):
            if field == "next" and previous is step:
                continue
            for tool in previous["tools"]:
                key = tool.get("call_id")
                if key in ids:
                    tool.setdefault(field, sid)
                    ids.discard(key)
            if not ids or field != "next":
                break

    def tool(self, step, key):
        if not key:
            return
        return next(
            (
                t
                for t in reversed(step["tools"])
                if t["call_id"] == key and "status" not in t
            ),
            None,
        )

    def proposal(self, span, response):
        data = raw(response)
        if data.get("is_chunk") or not data.get("tools_call_ids"):
            return
        step = self.ancestor(span, self.steps)
        if not step:
            return
        for key, name, args in zip(
            data["tools_call_ids"], data["tools_call_name"], data["tools_call_args"]
        ):
            if len(step["tools"]) >= 256:
                self.trace.omit("工具提议")
                return
            step["tools"].append(
                {
                    "call_id": label(key),
                    "name": label(name),
                    "model": span["id"],
                    "proposed": self.save(args, "arguments", "tools"),
                }
            )

    def output(self, span, response, frame):
        step = self.steps.get(span["id"])
        if not step:
            return
        outside = frame and frame.f_locals.get("completed") is response
        row = self.streams.output(step, response, outside)
        if not row:
            return
        data = raw(response)
        kind = row["type"]
        source = self.trace.spans[row["span"]]
        if kind.startswith("request."):
            request = self.ancestor(source, self.models)
            if not request:
                return
            if kind == "request.started":
                request.update(
                    request_id=row["request_id"],
                    provider=label(data.get("provider_id")),
                    model=label(data.get("model")),
                    start=row["id"],
                )
            elif request.get("request_id") == row["request_id"]:
                request.update(
                    status=scalar(data.get("status")),
                    duration=data.get("duration_ms"),
                    usage=self.save(data.get("usage")),
                    end=row["id"],
                )
                if data.get("error"):
                    request["error"] = self.save(data["error"], "errors")
        elif kind.startswith("tool."):
            call = self.ancestor(source, self.calls)
            if kind == "tool.rejected" or call is None:
                call = self.tool(step, row.get("call_id"))
            if call is None:
                return
            if kind in ("tool.started", "tool.rejected"):
                call.update(
                    execution_id=row.get("execution_id"),
                    start=row["id"],
                    actual=self.save(data.get("arguments"), "arguments", "tools"),
                )
            elif call.get("execution_id") != row.get("execution_id"):
                return
            if kind == "tool.progress":
                call.setdefault("progress", []).append(row["id"])
            elif kind in ("tool.finished", "tool.rejected"):
                call.update(
                    status="rejected"
                    if kind == "tool.rejected"
                    else scalar(data.get("status")),
                    end=row["id"],
                    result=self.save(data.get("content"), "returns", "tools"),
                )
                if data.get("error"):
                    call["error"] = self.save(data["error"], "errors", "tools")

    def yielded(self, span, local):
        if span["name"] == "AgentEventStream.run":
            self.streams.deliver(local["response"], local["acknowledged"], span)
        elif span["name"] == "call_local_llm_tool" and "ret" in local:
            call = self.ancestor(span, self.calls)
            if call and "tools" in self.opt:
                value = local["ret"]
                if (
                    "yields" in self.opt
                    and "_has_yielded" in local
                    and len(call.get("raw", ())) < 100
                ):
                    call.setdefault("raw", []).append(
                        self.save(value, "yields", "tools")
                    )

    def end(self, span, frame, result, exc):
        name = span["name"]
        sid = span["id"]
        if name == "FunctionToolExecutor._execute_local" and exc is not None:
            if isinstance(exc, TimeoutError) or isinstance(
                exc.__context__, TimeoutError
            ):
                if call := self.ancestor(span, self.calls):
                    call["timeout"] = sid
        if name == "AgentSession.run_turn" and result is not MISSING:
            self.scheduled(span, result)
        elif name == "AgentTurn.emit" and frame and span["state"] == "ok":
            local = frame.f_locals
            self.publish(span, local["self"], local["payload"])
        elif name == "AgentEventStream.emit" and frame:
            self.streams.emitted(span, frame.f_locals.get("acknowledged"))
        elif sid in self.streams.sinks:
            self.streams.end_sink(span, result)
        elif sid in self.contexts:
            values, _, data = self.contexts[sid]
            data.update(returned=self.messages(result), sameInput=result is values)
            self.contexts[sid] = (values, result, data)
        elif sid in self.links and frame:
            parent = frame.f_back
            if parent and parent.f_code.co_name == "_handle_function_tools":
                self.links[sid]["hookAfter"] = self.save(
                    parent.f_locals.get("valid_params"), "arguments", "tools"
                )
        elif name == "save_agent_history":
            entry = self.ancestor(span, self.bindings)
            if entry:
                entry["saved"] = result if type(result) is bool else span["state"]

    def complete(self, span, runner):
        sid = span["id"]
        if sid in self.steps:
            step = self.steps[sid]
            step.update(
                final=scalar(runner._state),
                reason=scalar(runner.run_context.run_end_reason),
                used=getattr(runner, "_step_budget_used", None),
            )
            self.streams.current.pop(sid, None)
            self.streams.queues.pop(id(runner._events._queue), None)
        if sid in self.runners:
            self.runners[sid].update(
                final=scalar(runner._state),
                reason=scalar(runner.run_context.run_end_reason),
            )
