"""Per-event task timing and relationships. No global task factory or profiler."""

import asyncio
import types
from weakref import WeakKeyDictionary

from astrbot.core.agent.events import MessageCompleted, TextDelta, TurnFinished


class Execution:
    def __init__(self, trace):
        self.trace = trace
        self.tasks = WeakKeyDictionary()
        self.created = WeakKeyDictionary()
        self.next_task = 0
        self.next_callback = 0
        self.roots = WeakKeyDictionary()
        self.registrations = WeakKeyDictionary()
        self.frames = {}
        self.wrapped = set()
        self.parked = {}
        self.notifications = {}
        self.executing = {}
        self.suspended = {}
        self.links = []
        self.published = {}
        self.latest_message = {}
        self.delivering = {}

    def clear(self):
        self.frames.clear()
        self.wrapped.clear()
        self.parked.clear()
        self.notifications.clear()
        self.suspended.clear()
        self.created.clear()
        self.registrations.clear()

    def number(self, task):
        if task not in self.tasks:
            self.next_task += 1
            self.tasks[task] = self.next_task
        return self.tasks[task]

    def spawned(self, task, caller, at=None):
        if task not in self.created:
            self.created[task] = (caller, at)
            if caller is not None and caller < len(self.trace.spans):
                self.trace.spans[caller]["createdTask"] = True

    def callback(self, parent, name, registered, source=None, frame=None):
        span = self.trace.begin(parent, "callback", name, detached=True, frame=frame)
        if span is not None:
            self.next_callback += 1
            span.update(
                callback=self.next_callback, relation="callback", registered=registered
            )
            self.trace.mark("callback", span, span["start"])
            if registered is not None:
                self.link(self.trace.spans[parent], span, "register", registered)
            if source:
                self.link(source, span, "complete", source["end"] or span["start"])
        return span

    def attach(self, span, caller):
        """Attach an entered function to its task or the event root.

        Args:
            span: Newly allocated function span.
            caller: Inherited context, possibly from the creating task.
        """
        task = asyncio.current_task()
        previous = self.executing.get(task)
        if task is None:
            if previous is not None:
                span["callback"] = previous.get("callback")
            return
        span["task"] = self.number(task)
        if previous is None:
            creator, created = self.created.get(task, (0, None))
            span.update(
                parent=creator,
                taskRoot=True,
                relation="spawn" if creator else "unresolved",
            )
            if (
                creator == 0
                and created == 0
                and self.trace.root.get("coverage") == "background"
            ):
                span.update(relation="background", created=0)
            self.roots[task] = span["id"]
            if creator:
                span.update(creator=creator, created=created)
                if created is not None:
                    self.link(self.trace.spans[creator], span, "task", created)
            return
        span["caller"] = previous["id"]
        span["relation"] = "call"

        # While iterating a generator, only a downstream dispatch inherits
        # the paused yield chain. Ordinary calls keep their actual caller.
        if span["name"] in (
            "PipelineScheduler._process_stages",
            "AgentRequestSubStage.process",
        ):
            while caller in self.suspended:
                caller = self.suspended[caller]
                owner = self.trace.spans[caller]
                if owner["kind"] == "handler" or owner["name"] in (
                    "ProcessStage.process",
                    "StarRequestSubStage.process",
                    "InternalAgentSubStage.process",
                    "ThirdPartyAgentSubStage.process",
                ):
                    span["yieldIndex"] = owner.get("yields")
                    span["yieldOwner"] = owner["id"]
            span["parent"] = caller
            if caller != span["caller"]:
                span["relation"] = "yield"
        if span["name"] in ("ResultDecorateStage.process", "RespondStage.process"):
            parent = self.trace.spans[span["parent"]]
            if parent.get("yieldIndex"):
                span["yieldIndex"] = parent["yieldIndex"]
                span["yieldOwner"] = parent["yieldOwner"]
            if not self.trace.event.get_result():
                span["empty"] = True
            if span["name"] == "RespondStage.process":
                while parent["id"]:
                    if output := self.delivering.get(parent["id"]):
                        source, at, label = output
                        self.link(source, span, "output", at, label)
                        break
                    parent = self.trace.spans[parent["parent"]]

    def link(self, source, target, kind, at=None, label=None, received=None):
        if len(self.links) >= 1200:
            self.trace.omit("调用关联数量")
            return
        self.links.append(
            {
                "source": source["id"],
                "target": target["id"],
                "kind": kind,
                "at": at if at is not None else source["end"] or target["start"],
                "received": received or max(target["start"], at or 0),
                **({"label": label} if label else {}),
            }
        )

    def publish(self, source, turn, payload):
        """Follow a runner output through the per-turn replay journal.

        Args:
            source: Function which published the event.
            turn: Current AgentTurn.
            payload: The payload before the journal's defensive copy.
        """
        # One notification can wake multiple readers. Further events can
        # accumulate before those readers actually get a chance to resume.
        for task, (waiting, _) in self.parked.items():
            if (
                waiting["name"] == "AgentTurn.events"
                and waiting.get("turnId") == turn.id
                and task not in self.notifications
            ):
                self.notifications[task] = (source, self.trace.now())
        if not isinstance(payload, (MessageCompleted, TextDelta, TurnFinished)):
            return
        if len(self.published) >= 4096:
            self.trace.omit("待关联的消息产出数量")
            return
        if isinstance(payload, TurnFinished):
            # Buffered presentation releases the accumulated text at TurnFinished.
            # Its publisher has already left execute_turn, so the inherited scope
            # would incorrectly point back to the task creator.
            if output := self.latest_message.pop(turn.id, None):
                self.published[turn._events[-1].event_id] = output
            return
        while source["id"] in self.suspended:
            source = self.trace.spans[self.suspended[source["id"]]]
        output = (source, self.trace.now(), type(payload).__name__)
        self.published[turn._events[-1].event_id] = output
        if isinstance(payload, MessageCompleted):
            self.latest_message[turn.id] = output

    def consume(self, span, event):
        output = self.published.get(event.event_id)
        if not output:
            return
        self.delivering[span["id"]] = output
        parent = self.trace.spans[span["parent"]]
        while parent["id"]:
            if parent["name"] == "RespondStage.process":
                # Streaming delivery starts before the first model token.
                source, at, label = output
                if not any(
                    link["kind"] == "output"
                    and link["source"] == source["id"]
                    and link["target"] == parent["id"]
                    for link in self.links
                ):
                    self.link(source, parent, "output", at, label, self.trace.now())
                break
            parent = self.trace.spans[parent["parent"]]

    def resume_span(self, span, task):
        """Keep a generator's identity but time a different consumer separately."""
        if task is None or span.get("task") == self.number(task):
            return span
        caller = self.executing.get(task)
        segment = self.trace.begin(
            caller["id"] if caller else 0,
            "slice",
            span["name"] + " · 恢复",
            continuation=span["id"],
            internal=span.get("internal", False),
            prior=True,
        )
        if segment:
            self.link(span, segment, "resume", segment["start"])
        return segment

    def switch(self, task, span, now=None):
        """Charge time only to the innermost executing function of this task.

        Args:
            task: Current asyncio task.
            span: Function being entered or resumed, or None on exit.
            now: Shared boundary with a wait or snapshot, in microseconds.
        """
        if now is None:
            now = self.trace.now()
        previous = self.executing.pop(task, None)
        if self.trace.finished:
            return
        if previous is not None:
            active = previous["active"]
            if active and active[-1][1] is None:
                active[-1][1] = now
        if span is not None:
            self.executing[task] = span
            span["active"].append([now, None])

    def park(self, task):
        """Start one wait for the innermost active call, not every await frame."""
        span = self.executing.get(task)
        if span is None or self.trace.finished:
            return
        point = [self.trace.now(), None]
        self.switch(task, None, point[0])
        span["waits"].append(point)
        self.parked[task] = (span, point)
        if span["name"] == "AgentTurn.events":
            span["waitReason"] = "等待 Turn 的新事件"
        elif span["name"] == "AgentTurn.result":
            span["waitReason"] = "等待 Turn 完成"

    def unpark(self, task):
        parked = self.parked.pop(task, None)
        if parked and not self.trace.finished:
            span, point = parked
            point[1] = self.trace.now()
            notification = self.notifications.pop(task, None)
            if notification and span["end"] is None:
                source, at = notification
                self.link(source, span, "wake", at, received=point[1])
            if span["end"] is None:
                self.switch(task, span, point[1])

    @types.coroutine
    def drive(self, awaitable, task):
        """Forward the outer await protocol, including cancellation, unchanged.

        Only the outermost observed frame in a task needs this adapter. A yield
        here is an actual suspension to the event loop, unlike a generator
        value delivered synchronously to its consumer.

        Args:
            awaitable: Root coroutine or next iteration of an async generator.
            task: Task driving the awaitable.

        Returns:
            Original return value.
        """
        iterator = awaitable.__await__()
        try:
            pending = next(iterator)
            while True:
                self.park(task)
                try:
                    try:
                        value = yield pending
                    finally:
                        self.unpark(task)
                except GeneratorExit:
                    iterator.close()
                    raise
                except BaseException as exc:
                    pending = iterator.throw(exc)
                else:
                    pending = iterator.send(value)
        except StopIteration as result:
            return result.value
