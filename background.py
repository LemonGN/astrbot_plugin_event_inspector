"""Independent, bounded recordings for work owned by AstrBot background tasks."""

import asyncio
import uuid
from weakref import WeakKeyDictionary, WeakSet

from .delegation import identity
from .objects import raw
from .streams import label
from .trace import Trace

WORKERS = {
    "SubAgentService._drive": "worker",
    "SubAgentService._confirm_follow_up": "receipt",
    "AgentResultDelivery._notify": "delivery",
    "FunctionToolExecutor._execute_handoff_background.<locals>._run_handoff_in_background": "handoff",
}


def relate(trace, target, span, kind, **fields):
    refs = trace.info.setdefault("related", [])
    if len(refs) >= 128:
        trace.omit("跨记录链接")
        return
    refs.append({"trace": target, "span": span, "kind": kind, **fields})


class Background:
    def __init__(self, owner):
        self.owner = owner
        self.tasks = {}
        self.dropped = WeakSet()
        self.wakeups = WeakKeyDictionary()
        self.followups = WeakKeyDictionary()
        self.slices = {}

    def spawn(self, source, caller, task):
        if "delegation" not in source.opt or not source.monitored:
            return False
        coro = task.get_coro()
        code = getattr(coro, "cr_code", None)
        kind = WORKERS.get(code.co_qualname) if code else None
        if (
            not kind
            or not coro.cr_frame
            or not coro.cr_frame.f_globals.get("__name__", "").startswith(
                "astrbot.core.astr_agent_runtime."
            )
        ):
            return False
        if task in self.tasks:
            return True
        if len(self.owner.running) >= 24 or len(self.tasks) >= 12:
            source.omit("后台任务")
            self.owner.skipped += 1
            self.dropped.add(task)
            return True
        local = coro.cr_frame.f_locals
        child = Trace(source.event, source.policy, monitored=True)
        child.key = child.id
        child.execution.spawned(task, 0, 0)
        child.info["record"] = kind
        child.root["coverage"] = "background"
        if kind in {"worker", "receipt"}:
            meta = identity(local["agent"])
            child.info["worker"] = meta
            title = ("子代理 · " if kind == "worker" else "追加回执 · ") + (
                meta.get("name") or "worker"
            )
        elif kind == "handoff":
            title = "后台交接 · " + (
                label(raw(raw(local.get("tool")).get("agent")).get("name")) or "handoff"
            )
        else:
            title = "子代理结果投递"
        child.info["message"] = title
        child.root["name"] = title
        child.info["originOffset"] = (child.epoch - source.epoch) // 1000
        relate(source, child.id, caller, kind)
        relate(child, source.id, 0, "origin", targetSpan=caller)
        self.owner.running[child.id] = child
        self.tasks[task] = child
        child.timeout = asyncio.get_running_loop().call_later(600, self.expire, task)
        task.add_done_callback(self.done)
        return True

    def queued(self, trace, span, frame):
        # A worker can outlive the event that started it. Only grant a later
        # input its own recording if we observed that exact send.
        if "delegation" not in trace.opt:
            return
        if len(self.followups) >= 128:
            trace.omit("追加输入关联")
            return
        local = frame.f_locals
        turn = local.get("turn")
        if turn is None:
            return
        entries = self.followups.setdefault(trace.event, {})
        if len(entries) >= 64:
            trace.omit("追加输入关联")
            return
        entries[(local["agent_id"], turn.turn_id)] = (
            trace.id,
            trace.policy,
            trace.epoch,
            span["id"],
        )

    def transfer(self, task, source, frame):
        event = raw(frame.f_locals["caller"]).get("event")
        if event is source.event:
            return
        # _drive serializes work for multiple messages on the same Task.
        # Suppress the old scope even when the new message was filtered out.
        previous = source.execution.executing.get(task)
        source.execution.switch(task, None)
        token = self.owner.scope.set(None)
        self.slices[task] = (id(frame), token, previous, None)
        owner = frame.f_locals["agent"]
        turn = frame.f_locals["turn"]
        entries = self.followups.get(event, {}) if event is not None else {}
        auth = entries.pop((owner.agent_id, turn.turn_id), None)
        if not auth or len(self.owner.running) >= 24:
            source.omit("其他消息的追加输入未采集")
            return
        origin, policy, epoch, span = auth
        child = Trace(event, policy, monitored=True)
        child.key = child.id
        child.execution.spawned(task, 0, 0)
        meta = identity(frame.f_locals["agent"])
        title = "追加输入 · " + (meta.get("name") or "worker")
        child.info.update(
            record="worker",
            worker=meta,
            message=title,
            originOffset=(child.epoch - epoch) // 1000,
        )
        child.root.update(coverage="background", name=title)
        relate(child, origin, 0, "origin", targetSpan=span)
        self.owner.running[child.id] = child
        self.slices[task] = (id(frame), token, previous, child)
        self.owner.scope.set((child.key, 0, child.id))

    def release(self, frame, exc):
        task = asyncio.current_task()
        item = self.slices.get(task)
        if item is None or item[0] != id(frame):
            return
        _, token, previous, child = self.slices.pop(task)
        self.owner.scope.reset(token)
        source = self.tasks.get(task)
        if source:
            source.execution.switch(task, previous)
        if child:
            self.owner._finish(child, exc)

    def enter(self, task, frame):
        if task in self.slices:
            return
        if task is not None and task in self.dropped:
            self.owner.scope.set(None)
            self.dropped.discard(task)
            return
        child = self.tasks.get(task)
        if child:
            if frame.f_code.co_qualname == "SubAgentService._execute":
                self.transfer(task, child, frame)
                if task in self.slices:
                    return
            scope = self.owner.scope.get()
            if not scope or scope[0] != child.key:
                self.owner.scope.set((child.key, 0, child.id))

    def finish_slice(self, task, state, reason=None):
        item = self.slices.pop(task, None)
        if item and item[3]:
            if reason:
                item[3].interrupt(reason)
            self.owner._finish(item[3], state=state)

    def done(self, task):
        self.finish_slice(task, "closed")
        trace = self.tasks.pop(task, None)
        if not trace or trace.finished:
            return
        state = "cancelled" if task.cancelled() else "ok"
        for span in trace.spans:
            if span.get("taskRoot") and span["name"] in WORKERS:
                if span["state"] in ("cancelled", "error"):
                    state = span["state"]
                break
        self.owner._finish(trace, state=state)

    def expire(self, task):
        reason = "后台任务运行超过 10 分钟，已停止观测"
        self.finish_slice(task, "closed", reason)
        trace = self.tasks.pop(task, None)
        if trace and not trace.finished:
            task.remove_done_callback(self.done)
            trace.interrupt(reason)
            self.owner._finish(trace, state="closed")

    def submit(self, source, caller, event):
        if "delegation" not in source.opt or type(event).__name__ != "AgentWakeupEvent":
            return
        if len(self.wakeups) >= 128:
            source.omit("唤醒记录")
            return
        key = uuid.uuid4().hex
        relate(source, key, caller, "wakeup")
        batch = source.capabilities.delegation.wakeups.pop(event, [])
        self.wakeups[event] = (key, source.id, caller, batch)

    def receive(self, trace, event):
        if not self.wakeups or type(event).__name__ != "AgentWakeupEvent":
            return
        link = self.wakeups.pop(event, None)
        if link and "delegation" in trace.opt:
            trace.id, origin, span, batch = link
            if batch:
                trace.capabilities.delegation.received.append(
                    {
                        "kind": "wakeup",
                        "section": "delegation",
                        "span": 0,
                        "batch": batch,
                    }
                )
            trace.info.update(
                id=trace.id,
                record="wakeup",
                message="子代理结果唤醒" if batch else "后台任务唤醒",
            )
            relate(trace, origin, 0, "origin", targetSpan=span)

    def clear(self):
        for task in self.tasks:
            task.remove_done_callback(self.done)
        self.tasks.clear()
        self.dropped.clear()
        self.wakeups.clear()
        self.followups.clear()
        self.slices.clear()
