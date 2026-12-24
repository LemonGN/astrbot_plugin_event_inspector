"""Observe two independent delivery protocols without touching their iterators."""

from collections import Counter
from weakref import WeakKeyDictionary

from astrbot.core.agent.response import AgentResponse

from .objects import raw
from .snapshots import clean


def label(value):
    return clean(value, 200) if type(value) is str else None


class Streams:
    """Per-trace event journal. Only detached records are exported."""

    def __init__(self, trace):
        self.trace = trace
        self.rows = []
        self.counts = Counter()
        self.queues = {}
        self.tickets = WeakKeyDictionary()
        self.emitting = {}
        self.current = {}
        self.journal = {}
        self.readers = {}
        self.sinks = {}
        self.read_count = 0

    def close(self):
        for mapping in (
            self.queues,
            self.tickets,
            self.emitting,
            self.current,
            self.journal,
            self.sinks,
        ):
            mapping.clear()

    def row(self, lane, span, payload, **fields):
        if len(self.rows) >= 4096:
            self.trace.omit("Agent 事件")
            return
        key = lane, fields.get("runner") if lane != "E" else fields.get("turn")
        self.counts[key] += 1
        data = raw(payload)
        row = dict(
            id=len(self.rows),
            lane=lane,
            n=self.counts[key],
            span=span["id"],
            at=self.trace.now(),
            type=label(data.get("type")) or type(payload).__name__,
            **fields,
        )
        for field in (
            "request_id",
            "execution_id",
            "call_id",
            "message_id",
            "event_id",
        ):
            if type(data.get(field)) is str:
                row[field] = label(data[field])
        opt = self.trace.opt
        if "payloads" in opt:
            if lane == "D":
                if {"messages", "body", "tools", "prompts"} <= opt:
                    row["value"] = self.trace.save(
                        self.trace.objects.copy(data.get("data"), category="body")
                    )
            else:
                row["value"] = self.trace.save(self.trace.objects.copy(payload))
        self.rows.append(row)
        return row

    def start_step(self, runner, step):
        queue = runner._events._queue
        self.queues[id(queue)] = (
            queue,
            step,
            runner._conversation_event_sink is not None,
        )

    def emit(self, span, stream, response):
        binding = self.queues.get(id(stream._queue))
        if not binding:
            return
        _, step, sink = binding
        durable = isinstance(response, AgentResponse)
        row = self.row(
            "D" if durable else "R",
            span,
            response,
            runner=step["runner"],
            step=step["span"],
            route="queue",
        )
        if row:
            if durable and not sink:
                row["sinkState"] = "absent"
            self.emitting[span["id"]] = row

    def transfer(self, queue, item, put, caller):
        binding = self.queues.get(id(queue))
        if (
            not binding
            or binding[0] is not queue
            or not isinstance(item, tuple)
            or len(item) != 2
        ):
            return
        _, future = item
        if put:
            row = self.emitting.get(caller)
            if row:
                row["put"] = self.trace.now()
                self.tickets[future] = row
        elif row := self.tickets.get(future):
            row["take"] = self.trace.now()

    def deliver(self, response, future, span):
        if row := self.tickets.get(future):
            row.update(deliver=self.trace.now(), consumer=span["id"])
            self.current[row["step"]] = (response, row)

    def ack(self, future):
        if row := self.tickets.get(future):
            row["ack"] = self.trace.now()

    def emitted(self, span, future):
        row = self.emitting.pop(span["id"], None)
        if not row:
            return
        if (
            future is not None
            and future.cancelled()
            or span["state"] == "cancelled"
            and "ack" not in row
        ):
            row["cancel"] = span["end"]
        elif span["state"] == "ok" and future is not None and future.done():
            # Some Python implementations do not expose C_RETURN for set_result.
            row.setdefault("ack", span["end"])
        row["exit"] = span["end"]

    def output(self, step, response, outside):
        active = self.current.get(step["span"])
        if active and active[0] is response and "output" not in active[1]:
            row = active[1]
        else:
            row = self.row(
                "R",
                self.trace.spans[step["span"]],
                response,
                runner=step["runner"],
                step=step["span"],
                route="outside" if outside else "unknown",
            )
            if row:
                self.current[step["span"]] = (response, row)
        if row:
            row["output"] = self.trace.now()
        return row

    def sink(self, span, response, runner, step):
        active = self.current.get(step)
        if active and active[0] is response:
            row = active[1]
        else:
            row = self.row(
                "D", span, response, runner=runner, step=step, route="direct"
            )
        if row:
            row.update(sink=span["id"], sinkAt=self.trace.now(), sinkState="running")
            self.sinks[span["id"]] = row

    def end_sink(self, span, result):
        row = self.sinks.pop(span["id"], None)
        if row:
            state = span["state"]
            if state == "ok":
                state = (
                    "accepted"
                    if result is True
                    else "declined"
                    if result is False
                    else "returned"
                )
            row.update(sinkEnd=span["end"], sinkState=state)

    def publish(self, span, turn, payload):
        event = turn._events[-1]
        if event.event_id in self.journal:
            return
        row = self.row("E", span, event.payload, turn=turn.id, event_id=event.event_id)
        if not row:
            return
        if span["name"] == "AgentTurn.emit" and span["end"] is not None:
            row["at"] = span["end"]
        self.journal[event.event_id] = row
        row["n"] = len(turn._events)
        for response, source in self.current.values():
            if response is payload and "output" in source and source["lane"] == "R":
                row["from"] = source["id"]
                break
        return row

    def reader(self, span):
        self.readers[span["id"]] = {
            "span": span["id"],
            "turn": span["turnId"],
            "reads": [],
        }

    def read(self, span, event):
        reader = self.readers.get(span["id"])
        if reader is None:
            return
        if self.read_count >= 8192:
            self.trace.omit("Agent 读取")
            return
        self.read_count += 1
        row = self.journal.get(event.event_id)
        reader["reads"].append(
            {
                "at": self.trace.now(),
                "event_id": event.event_id,
                "n": row["n"] if row else None,
            }
        )
