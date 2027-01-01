"""One event's immutable snapshots and monotonic, relative execution intervals."""

import asyncio
import time
import uuid

from astrbot.core.agent.events import (
    RequestFinished,
    RequestStarted,
    ToolFinished,
    ToolRejected,
    ToolStarted,
)
from astrbot.core.provider.entities import ProviderRequest

from .agent import Agent
from .capabilities import OPTIONS as FEATURE_OPTIONS
from .capabilities import Capabilities
from .execution import Execution
from .objects import MISSING, Objects
from .snapshots import clean
from .storage import Pool, expand_pool


class Trace:
    def __init__(self, event, policy, *, epoch=None, monitored=False):
        self.epoch = epoch if epoch is not None else time.perf_counter_ns()
        self.started = time.time() - self.now() / 1_000_000
        self.monitored = monitored
        self.markers = []
        self.failures = 0
        self.id = uuid.uuid4().hex
        self.event = event
        self.key = id(event)
        self.policy = policy
        self.mode = mode = policy.mode
        self.opt = policy.options
        self.objects = Objects(self)
        self.omissions = {}
        self.omitted_contents = {}
        sender = getattr(event.message_obj, "sender", None)
        self.info = {
            "schema": 3,
            "monitoring": monitored,
            "id": self.id,
            "time": self.started,
            "mode": mode,
            "trace": event.trace.trace_id,
            "user": clean(str(getattr(sender, "user_id", "") or ""), 160),
            "nickname": clean(event.get_sender_name() or "", 80),
            "group": clean(str(event.get_group_id() or ""), 160),
            "platform": clean(str(event.get_platform_id()), 128),
            "session": clean(str(event.get_session_id()), 160),
            "message": clean(
                event.message_str or event.get_message_outline() or "", 300
            )
            if "body" in self.opt
            else "（正文未采集）",
            "capture": policy.preset,
            "objectSchema": 1,
        }
        if type(event).__name__ == "AgentWakeupEvent" and not policy.unrestricted:
            self.info["message"] = "（唤醒内容未采集）"
            if type(event.message_str) is str and event.message_str:
                self.objects.secrets.add(event.message_str)
        self.spans = []
        self.data = Pool(policy.limit)
        self.finished = False
        self.snapshot_us = 0
        self.snapshot_ranges = []
        self.requests = {}
        self.steps = {}
        self.operations = {}
        self.execution = Execution(self)
        self.agent = Agent(self) if "agent" in self.opt else None
        self.capabilities = Capabilities(self) if self.opt & FEATURE_OPTIONS else None
        self.counts = {"tool": 0, "llm": 0}
        self.root = self.begin(None, "event", "AstrMessageEvent", start=0, prior=True)
        self.bus = None
        self.pipeline = None
        self.closing = None
        self.timeout = None

    def observe_agent(self, method, *args):
        if self.agent and not self.finished:
            try:
                getattr(self.agent, method)(*args)
            except Exception:
                self.failures += 1

        if self.capabilities and not self.finished and method in ("begin", "end"):
            try:
                getattr(self.capabilities, method)(*args)
            except Exception:
                self.failures += 1

    def mark(self, kind, span, at=None):
        if len(self.markers) < 2048:
            self.markers.append(
                {
                    "kind": kind,
                    "span": span["id"],
                    "at": self.now() if at is None else at,
                }
            )
        else:
            self.omit("事件标记数量")

    def now(self):
        return (time.perf_counter_ns() - self.epoch) // 1000

    def omit(self, reason, fingerprint=None):
        self.omissions[reason] = self.omissions.get(reason, 0) + 1
        if fingerprint is not None:
            self.omitted_contents.setdefault(reason, set()).add(fingerprint)

    def interrupt(self, reason):
        self.info["earlyStop"] = self.root["reason"] = reason

    def save(self, value, *, oid=None, priority=False):
        if self.mode == "basic":
            return None
        return self.data.put(value, oid, priority, on_overflow=self.omit)

    def begin(
        self,
        parent,
        kind,
        name,
        *,
        start=None,
        args=None,
        detached=False,
        frame=None,
        **attrs,
    ):
        if self.finished:
            return None
        span = {
            "id": len(self.spans),
            "parent": parent,
            "name": clean(name, 200),
            "kind": kind,
            "start": start,
            "end": None,
            "state": "running",
            **attrs,
            "active": [],
            "waits": [],
            "pauses": [],
            "outputs": [],
            "before": None,
            "after": None,
        }
        span["snapshot"] = self.policy.sampling(
            span,
            frame,
            bool(frame and self.agent and frame.f_code in self.agent.handlers),
        )
        self.objects.sample(span, "in", frame, args=args)
        if (
            args
            and self.objects.captures(span)
            and "arguments" in self.opt
            and not span.get("restricted")
            and not span.get("sensitive")
        ):
            span["args"] = self.save(self.objects.copy(args))
        if start is None:
            span["start"] = self.now()
        if parent is not None and not detached:
            self.execution.attach(span, parent)
        if name == "Context.llm_generate":
            self.counts["llm"] += 1
        if name == "AgentRequestSubStage.process":
            request = self.event.get_extra("provider_request")
            trigger = self.requests.pop(id(request), None)
            if trigger is not None:
                span["trigger"] = trigger
                self.execution.link(
                    self.spans[trigger],
                    span,
                    "request",
                    self.spans[trigger].get("requestAt"),
                )
            span["route"] = "Handler" if trigger is not None else "默认请求"
        self.spans.append(span)
        self.observe_agent("begin", span, frame)
        return span

    def output(self, span, value, kind):
        if self.finished:
            return
        if (
            isinstance(value, ProviderRequest)
            and span["kind"] == "handler"
            and not span.get("hook")
        ):
            self.requests[id(value)] = span["id"]
            span["requestAt"] = span["end"] or self.now()
        option = "yields" if kind == "yield" else "returns"
        if option not in self.opt or not self.objects.captures(span):
            return
        if span.get("snapshot") == "candidate":
            self.objects.promote(span, "yield")
        if len(span["outputs"]) >= 100:
            self.omit("单次调用产出数量")
            return
        span["outputs"].append(
            {
                "at": span["end"] if kind == "return" else self.now(),
                "op": kind,
                "type": type(value).__name__,
                "value": self.save(
                    {"$state": "已脱敏"}
                    if span.get("sensitive")
                    else {"$state": "未采集"}
                    if span.get("restricted")
                    else self.objects.copy(
                        value,
                        category="tools" if span.get("kind") == "tool" else None,
                        field="base64"
                        if span.get("name", "").split(".")[-1] == "to_base64"
                        else None,
                    )
                ),
            }
        )

    def pause(self, span, value):
        if self.finished:
            return
        span["yields"] = span.get("yields", 0) + 1
        self.output(span, value, "yield")
        point = {"start": self.now(), "end": None}
        span["pauses"].append(point)
        return point

    def resume(self, point):
        if point and point["end"] is None and not self.finished:
            point.update(end=self.now())

    def checkpoint(self, runner_span, runner, label):
        if self.mode != "full" or self.finished:
            return
        self.objects.select_turn(runner_span)
        runner_span.setdefault("checkpoints", []).append(
            dict(
                label=label,
                at=self.now(),
                **self.message_snapshot(runner.run_context.messages),
            )
        )

    def message_snapshot(self, messages):
        self.objects.history.prefix.pop(id(messages), None)
        visible, count = self.objects.history.filter(messages)
        if len(visible) > 512:
            self.omit("本轮消息数量")
        return {
            "messages": [
                self.save(self.objects.copy(m, category="body", current=True))
                for m in visible[-512:]
            ],
            "omitted": max(0, len(visible) - 512),
            "historyOmitted": count,
        }

    def payload(self, step, value):
        """Correlate runtime events by invocation ID, including retries."""
        if self.finished:
            return
        if isinstance(value, (RequestStarted, RequestFinished)):
            key = (step["id"], value.request_id)
            kind = "llm"
        elif isinstance(value, (ToolStarted, ToolFinished, ToolRejected)):
            key = (
                (step["id"], value.execution_id)
                if not isinstance(value, ToolRejected)
                else None
            )
            kind = "tool"
        else:
            return
        if isinstance(value, (RequestStarted, ToolStarted, ToolRejected)):
            label = value.model if kind == "llm" else value.name
            if sum(self.counts.values()) >= 600:
                self.omit("模型与工具操作数量")
                return
            self.counts[kind] += 1
            at = self.now()
            rejected = isinstance(value, ToolRejected)
            operation = {
                "name": clean(str(label), 200),
                "kind": kind,
                "start": at,
                "args": self.save(
                    self.objects.copy(
                        value, category="tools" if kind == "tool" else None
                    )
                )
                if "arguments" in self.opt
                else None,
                "outputs": [],
                "end": at if rejected else None,
                "state": "rejected" if rejected else "running",
            }
            step.setdefault("operations", []).append(operation)
            if not rejected:
                self.operations[key] = operation
        elif operation := self.operations.pop(key, None):
            self.output(operation, value, "result")
            status = getattr(value.status, "value", value.status)
            operation.update(
                end=self.now(),
                state={"failed": "error", "cancelled": "cancelled"}.get(status, "ok"),
            )

    def end(self, span, exc=None, state="ok", *, frame=None, result=MISSING):
        if self.finished or span is None or span["end"] is not None:
            return
        # An async-for consumer can return without another anext (notably
        # present_turn on TurnFinished). End observation at that boundary.
        # The application still owns aclose and cleanup of the real iterator.
        suspended = self.execution.suspended.pop(span["id"], None)
        if suspended is not None:
            self.spans[suspended]["cutoff"] = True
            self.end(self.spans[suspended], state="closed")
        span["end"] = self.now()
        for intervals in (span["active"], span["waits"]):
            if intervals and intervals[-1][1] is None:
                intervals[-1][1] = span["end"]
        if span["pauses"] and span["pauses"][-1]["end"] is None:
            span["pauses"][-1]["end"] = span["end"]
        for operation in span.get("operations", ()):
            if operation["end"] is None:
                operation.update(end=span["end"], state="closed")
        if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
            state = "cancelled" if isinstance(exc, asyncio.CancelledError) else "closed"
        elif exc is not None:
            state = "error"
            if "errors" not in self.opt or not self.objects.captures(span):
                pass
            elif span["kind"] == "function" or not self.policy.unrestricted:
                span["error"] = type(exc).__name__
            else:
                # Do not serialize source lines, frame locals or arbitrary reprs.
                detail = exc.args[0] if exc.args and type(exc.args[0]) is str else ""
                if detail in self.objects.secrets:
                    detail = "已脱敏"
                span["error"] = clean(type(exc).__name__ + " · " + detail, 1200)
        elif (
            state == "ok"
            and span["kind"] in ("stage", "pipeline", "event")
            and self.event.is_stopped()
        ):
            state = "stopped"
        span["state"] = state
        if (
            span.get("fileRead")
            and type(result) is str
            and result
            and len(self.objects.secrets) < 128
        ):
            self.objects.secrets.add(result)
        self.objects.select_turn(span, frame)
        if span.get("cutoff"):
            self.objects.drop(span)
            if span["snapshot"] == "candidate":
                span["snapshot"] = "incomplete"
        else:
            self.observe_agent("end", span, frame, result, exc)
            self.objects.sample(span, "out", frame, result)
        if result is not MISSING and exc is None and not span.get("generator"):
            self.output(span, result, "return")
        if span["kind"] == "stage" and span["name"] == "ProcessStage.process":
            span["decision"] = {
                "is_at_or_wake_command": self.event.is_at_or_wake_command,
                "_has_send_oper": self.event._has_send_oper,
                "call_llm": self.event.call_llm,
                "is_stopped": self.event.is_stopped(),
            }

    def finish(self, exc=None, state="ok"):
        for span in reversed(self.spans[1:]):
            if span["end"] is None:
                span["cutoff"] = True
                span["reason"] = "消息观测截止，未看到此调用退出"
                self.end(span, state="closed" if state == "ok" else state)
        self.root.pop("prior", None)
        self.end(self.root, exc, state)
        if self.snapshot_ranges:
            self.root["end"] = max(self.root["end"], self.snapshot_ranges[-1]["end"])
        if self.agent:
            self.agent.close()
        if self.capabilities:
            self.capabilities.close()
        self.objects.clear()
        self.finished = True
        self.event = None
        self.data.close()
        if self.timeout:
            self.timeout.cancel()
            self.timeout = None
        self.execution.clear()
        self.execution.published.clear()
        self.execution.latest_message.clear()
        self.execution.executing.clear()
        self.execution.delivering.clear()

    def summary(self):
        state = self.root["state"]
        if self.finished and any(
            s["state"] == "error" and s["kind"] != "function" for s in self.spans
        ):
            state = "error"
        handlers = list(
            dict.fromkeys(s["name"] for s in self.spans if s["kind"] == "handler")
        )
        return {
            **self.info,
            "duration": self.root["end"] if self.finished else self.now(),
            "state": state,
            "limited": bool(self.omissions or self.info.get("earlyStop")),
            "omissions": dict(self.omissions),
            "distinctOmissions": {
                reason: len(values) for reason, values in self.omitted_contents.items()
            },
            "snapshotBytes": self.data.size,
            "objectCount": len(self.objects.catalog),
            "snapshotUs": self.snapshot_us,
            "sampledEdges": self.objects.measured,
            "retainedEdges": self.objects.retained,
            "phase": "finishing" if self.closing and not self.finished else None,
            "probeErrors": self.failures,
            "spanCount": len(self.spans) - 1,
            "handlers": handlers[:30],
            "plugins": list(
                dict.fromkeys(s["plugin"] for s in self.spans if s.get("plugin"))
            )[:30],
            "hooks": list(
                dict.fromkeys(
                    s["hook"]
                    for s in self.spans
                    if s.get("hook") and s["kind"] == "handler"
                )
            ),
            **({"agentNames": self.agent.names()} if self.agent else {}),
            **({"resources": self.capabilities.names()} if self.capabilities else {}),
            **(
                {"delegated": self.capabilities.delegation.jobs()}
                if self.capabilities and self.capabilities.delegation
                else {}
            ),
            "llm": self.counts["llm"],
            "tools": self.counts["tool"],
        }

    def export(self, packed=False):
        return {
            "info": self.summary(),
            "snapshotRanges": self.snapshot_ranges,
            **({"agent": self.agent.export()} if self.agent else {}),
            **(
                {"capabilities": self.capabilities.export()}
                if self.capabilities
                else {}
            ),
            "policy": self.policy.record(),
            "objects": self.objects.catalog,
            "spans": self.spans,
            "pool": self.data.records if packed else expand_pool(self.data.records),
            **({"poolCodec": 1} if packed else {}),
            "links": self.execution.links,
            "markers": self.markers,
        }
