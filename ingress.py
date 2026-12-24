"""Correlate a bounded prefix of platform work with the dequeued event."""

import asyncio
import time
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field

PLATFORM_CALLS = ("convert_message", "handle_msg", "create_event", "commit_event")


@dataclass
class PlatformCall:
    frame_id: int
    name: str
    start: int = field(default_factory=time.perf_counter_ns)
    end: int = 0
    waits: list = field(default_factory=list)


@dataclass
class Submission:
    event: weakref.ReferenceType
    sender: weakref.ReferenceType | None
    at: int = field(default_factory=time.perf_counter_ns)
    calls: list[PlatformCall] = field(default_factory=list)

    @property
    def epoch(self):
        return (
            min(self.at, *(call.start for call in self.calls))
            if self.calls
            else self.at
        )

    def attach(self, trace):
        """Reconstruct only completed calls, before any Event snapshot existed."""

        def offset(ns):
            return (ns - trace.epoch) // 1000

        queued = offset(self.at)
        root = trace.root
        root.update(queued=queued, coverage="enqueue", before=None)
        if not self.calls:
            trace.mark("enqueue", root, queued)
            return None
        platform = trace.begin(
            0, "slice", "Platform", start=0, detached=True, prior=True, relation="slice"
        )
        task = self.sender() if self.sender else None
        if task:
            platform["task"] = trace.execution.number(task)
        root["coverage"] = "platform"
        platform.update(end=max(offset(call.end) for call in self.calls), state="ok")
        trace.mark("enqueue", platform, queued)
        # A handle_msg call normally wraps create_event and commit_event.
        stack = [platform]
        for call in sorted(self.calls, key=lambda call: (call.start, -call.end)):
            start, end = offset(call.start), offset(call.end)
            while len(stack) > 1 and start >= stack[-1]["end"]:
                stack.pop()
            parent = stack[-1]
            part = trace.begin(
                parent["id"],
                "function",
                call.name,
                start=start,
                task=platform.get("task"),
                detached=True,
                prior=True,
                relation="call",
            )
            part.update(
                end=end,
                state="ok",
                waits=[[offset(a), offset(b)] for a, b in call.waits if b],
            )
            if parent is not platform:
                parent.setdefault("children", []).append((start, end))
            stack.append(part)
        for span in trace.spans[platform["id"] + 1 :]:
            cursor = span["start"]
            for left, right in sorted(span.pop("children", []) + span["waits"]):
                if cursor < left:
                    span["active"].append([cursor, left])
                cursor = max(cursor, right)
            if cursor < span["end"]:
                span["active"].append([cursor, span["end"]])
        return platform


class Ingress:
    def __init__(self):
        self.pending = OrderedDict()
        self.preparing = weakref.WeakKeyDictionary()

    def clear(self):
        self.pending.clear()
        self.preparing.clear()

    def submit(self, event):
        old = self.pending.get(id(event))
        if old and old.event() is event:
            return
        task = asyncio.current_task()
        self.pending[id(event)] = Submission(
            weakref.ref(event), weakref.ref(task) if task else None
        )
        if len(self.pending) > 512:
            self.pending.popitem(last=False)

    def take(self, event):
        item = self.pending.pop(id(event), None)
        return item if item and item.event() is event else None

    def boundary(self, frame, action, result=None):
        """Only use same-task instance matches, never user IDs or message text."""
        task = asyncio.current_task()
        if task is None:
            return
        code = frame.f_code
        name = code.co_name
        data = self.preparing.setdefault(task, {})
        if action == "enter":
            data[name] = PlatformCall(id(frame), code.co_qualname)
            if name == "handle_msg":
                data.pop("submitted", None)
            return
        call = data.get(name)
        if not call or call.frame_id != id(frame):
            return
        if action == "wait":
            if len(call.waits) < 512:
                call.waits.append([time.perf_counter_ns(), None])
            return
        if action == "resume":
            if call.waits and call.waits[-1][1] is None:
                call.waits[-1][1] = time.perf_counter_ns()
            return
        data.pop(name)
        call.end = time.perf_counter_ns()
        if name == "commit_event":
            event = frame.f_locals.get("event")
            queued = self.pending.get(id(event))
            if queued and queued.event() is event:
                for key, obj in (("message", event.message_obj), ("event", event)):
                    item = data.pop(key, None)
                    if item and item[0]() is obj:
                        queued.calls.append(item[1])
                queued.calls.append(call)
                if "handle_msg" in data:
                    data["submitted"] = queued
        elif name == "handle_msg":
            queued = data.pop("submitted", None)
            if (
                queued
                and queued.event() is not None
                and self.pending.get(id(queued.event())) is queued
            ):
                queued.calls.append(call)
        elif result is not None:
            try:
                ref = weakref.ref(result)
            except TypeError:
                return
            data["message" if name == "convert_message" else "event"] = (ref, call)
