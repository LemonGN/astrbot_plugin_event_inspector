"""Subagent identity, execution, handoff, and independently observed delivery."""

from weakref import WeakKeyDictionary

from .objects import raw
from .streams import label


def identity(agent, task=None):
    fields = raw(agent)
    parent = raw(fields.get("parent"))
    data = {
        "agent": label(fields.get("agent_id")),
        "name": label(fields.get("name")),
        "runtime": label(fields.get("runtime")),
        "session": label(fields.get("conversation_id")),
        "parentSession": label(parent.get("session_id")),
        "parentRuntime": label(parent.get("runtime")),
    }
    if task is not None:
        data.update(
            sequence=task.turn_id,
            sendToUser=task.send_to_user,
            state=task.state.value,
            delivery=task.delivery.value,
        )
    return data


def public(item):
    return {
        "agent": label(item.get("agent_id")),
        "sequence": item.get("turn_id"),
        "name": label(item.get("name")),
        "state": label(item.get("state")),
        "session": label(item.get("conversation_id")),
        "runtime": label(item.get("runtime")),
    }


class Delegation:
    def __init__(self, cap):
        self.cap = cap
        self.trace = cap.trace
        self.active = {}
        self.receipts = []
        self.wakeups = WeakKeyDictionary()
        self.received = []

    def jobs(self):
        """Index actual task observations, excluding unrelated list/history entries."""
        index = {}
        for row in [*self.cap.rows, *self.received]:
            kind = row["kind"]
            if row["section"] != "delegation":
                continue
            if kind in (
                "spawn",
                "send",
                "execute",
                "result",
                "cancel",
                "confirm_follow_up",
            ):
                items = [row]
            elif kind in ("steer", "wakeup"):
                items = row.get("batch", ())
            elif kind == "wait":
                items = row.get("results", ())
            else:
                continue
            for item in items:
                key = tuple(
                    item.get(k) for k in ("runtime", "session", "agent", "sequence")
                )
                if None in key or (key not in index and len(index) >= 64):
                    continue
                if key not in index:
                    index[key] = {
                        k: item.get(k)
                        for k in ("runtime", "session", "agent", "sequence", "name")
                    }
                    index[key].update(span=row["span"], kind=kind)
                index[key]["state"] = item.get("state")
        return list(index.values())

    def acquired(self, span):
        if row := self.parent(span, "execute"):
            row.update(acquired=self.trace.now(), slotSpan=span["id"])

    def close(self):
        self.active.clear()
        self.receipts.clear()
        self.wakeups.clear()

    def record(self, span, kind, **fields):
        row = self.cap.row(span, "delegation", kind, **fields)
        if row:
            self.active[span["id"]] = row
        return row

    def parent(self, span, kind):
        key = span["parent"]
        while key:
            row = self.active.get(key)
            if row and row["kind"] == kind:
                return row
            key = self.trace.spans[key]["parent"]

    def begin(self, span, frame):
        name = span["name"]
        method = frame.f_code.co_name
        if len(self.cap.rows) >= self.cap.max_rows and name.startswith(
            ("SubAgentService.", "AgentResultDelivery.")
        ):
            self.trace.omit("能力与委派")
            return
        if name.startswith("SubAgentService.") and method in {
            "spawn",
            "send",
            "result",
            "list",
            "wait",
            "cancel",
            "_schedule",
            "_drive",
            "_execute",
            "_confirm_follow_up",
        }:
            local = frame.f_locals
            if method.startswith("_"):
                agent = local["agent"]
                row = self.record(
                    span, method[1:], **identity(agent, local.get("turn"))
                )
                if method == "_execute":
                    row.update(limit=local["limit"])
                    context = raw(raw(local.get("caller")).get("agent_context"))
                    row.update(self.cap.toolset(context.get("delegable_tools")))
                    if "skillFlow" in self.trace.opt:
                        row["granted"] = self.cap.skills(context.get("plugin_skills"))
                elif method == "_confirm_follow_up":
                    self.receipts.append((row, local["receipt"]))
            else:
                context = raw(local.get("context"))
                owner = raw(context.get("agent_session"))
                row = self.record(
                    span,
                    method,
                    agent=label(local.get("agent_id")),
                    parentSession=label(owner.get("session_id")),
                    parentRuntime=label(owner.get("runtime")),
                )
                if method in ("send", "spawn"):
                    row["input"] = self.cap.save(
                        local.get("messages"), "arguments", "body", "tools"
                    )
                if method == "spawn":
                    row.update(
                        runtime=label(local.get("runtime")),
                        name=label(local.get("name")),
                        **self.cap.toolset(context.get("delegable_tools")),
                    )
                    if "skillFlow" in self.trace.opt:
                        row["granted"] = self.cap.skills(context.get("plugin_skills"))
                elif method == "wait":
                    ids = local.get("agent_ids")
                    row.update(
                        timeout=local.get("timeout_ms")
                        if type(local.get("timeout_ms")) is int
                        else None,
                        mode=label(local.get("mode")),
                        agents=[label(key) for key in ids[:64]]
                        if type(ids) is list
                        else [],
                    )
        elif name == "AgentSession.run_turn":
            if row := self.parent(span, "execute"):
                row["run"] = span["id"]
        elif name in (
            "FunctionToolExecutor._execute_handoff",
            "FunctionToolExecutor._execute_handoff_background",
            "FunctionToolExecutor._do_handoff_background",
        ):
            local = frame.f_locals
            agent = raw(raw(local.get("tool")).get("agent"))
            row = self.record(
                span,
                "handoff",
                name=label(agent.get("name")),
                background=method != "_execute_handoff",
                job=label(local.get("task_id")),
                input=self.cap.save(
                    local.get("tool_args"), "arguments", "tools", "body"
                ),
            )
        elif name == "Context.tool_loop_agent":
            if row := self.parent(span, "handoff"):
                row["loop"] = span["id"]
        elif name == "AgentResultDelivery._notify":
            owner = raw(frame.f_locals.get("parent"))
            self.record(
                span,
                "notify",
                parentSession=label(owner.get("session_id")),
                parentRuntime=label(owner.get("runtime")),
            )
        elif name in ("AgentTurn.steer", "AgentResultDelivery._wakeup_event"):
            parent = frame.f_back
            if parent and parent.f_code.co_qualname == "AgentResultDelivery._notify":
                local = parent.f_locals
                records = local.get("records", [])
                row = self.record(
                    span,
                    "steer" if method == "steer" else "wakeup",
                    batch=[identity(agent, turn) for agent, turn in records[:64]],
                )
                if method == "steer":
                    row["targetTurn"] = label(raw(frame.f_locals.get("self")).get("id"))
        elif name == "AgentResultDelivery.consume_wakeup":
            self.record(span, "consume")
        elif (
            name == "wake_main_agent"
            and frame.f_locals.get("source") == "background_task"
        ):
            self.record(
                span, "backgroundWakeup", job=label(frame.f_locals.get("source_id"))
            )

    def settle(self):
        remaining = []
        for row, receipt in self.receipts:
            future = raw(receipt).get("_future")
            if future is not None and future.done():
                if future.cancelled():
                    row["receipt"] = "cancelled"
                elif type(future._result) is bool:
                    row["receipt"] = future._result
                else:
                    row["receipt"] = "unknown"
                row["observed"] = self.trace.now()
            else:
                remaining.append((row, receipt))
        self.receipts = remaining

    def end(self, span, frame, result, exc):
        if self.receipts and span["name"].startswith(
            ("AgentResultDelivery.", "SubAgentStore.", "SubAgentService.")
        ):
            self.settle()
        row = self.active.pop(span["id"], None)
        if not row:
            if span["name"] == "AgentSession.run_turn":
                if item := self.parent(span, "execute"):
                    item["childTurn"] = span.get("turnId") or label(
                        raw(result).get("id")
                    )
            return
        kind = row["kind"]
        local = frame.f_locals
        if kind in ("spawn", "send", "result", "cancel", "wait", "list") and not exc:
            if type(result) is dict:
                if kind == "wait":
                    row["timedOut"] = result.get("timed_out")
                    row["results"] = [
                        public(item) for item in result.get("agents", [])[:64]
                    ]
                else:
                    row.update(public(result))
                    if kind == "send" and "turn" in local:
                        row["sequence"] = local["turn"].turn_id
            elif type(result) is list:
                row["results"] = [public(item) for item in result[:64]]
            row["response"] = self.cap.save(result, "tools", "returns", "body")
        elif kind == "drive":
            agent = local["agent"]
            executions = {
                r["sequence"]: r
                for r in self.cap.rows
                if r["kind"] == "execute" and r.get("agent") == row["agent"]
            }
            row["tasks"] = []
            for task in agent.turns[-64:]:
                if task.turn_id in executions:
                    data = identity(agent, task)
                    row["tasks"].append(data)
                    executions[task.turn_id]["state"] = data["state"]
        elif kind == "execute":
            row["output"] = self.cap.save(result, "returns", "tools", "body")
            if self.trace.root.get("coverage") == "background" and span.get("taskRoot"):
                row["state"] = (
                    "cancelled"
                    if span["state"] == "cancelled"
                    else "failed"
                    if exc
                    else "completed"
                )
            if exc and "errors" in self.trace.opt:
                row["error"] = type(exc).__name__
        elif kind == "handoff":
            row.update(self.cap.toolset(local.get("toolset")))
            row["job"] = label(local.get("task_id"))
        elif (
            kind == "wakeup" and not exc and type(result).__name__ == "AgentWakeupEvent"
        ):
            self.wakeups[result] = row["batch"]
        elif kind == "steer" and not exc:
            row["submitted"] = result is not None
            if result is not None:
                self.receipts.append((row, result))
                self.settle()
        elif kind == "consume" and type(result) is bool:
            row["accepted"] = result
