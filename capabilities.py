"""Bounded observations of AstrBot resource selection and tool dispatch."""

import asyncio
import posixpath
from itertools import islice

from astrbot.core.agent.mcp_client import MCPTool
from astrbot.core.resource_settings import ResourceRef
from astrbot.core.skills.skill_manager import SkillInfo

from .delegation import Delegation
from .objects import MISSING, raw
from .streams import label

SKILL = {
    "SkillManager.list_skills": "discover",
    "SkillManager.list_workspace_skills": "workspace",
    "collect_plugin_capabilities": "authorize",
    "filter_skills": "filter",
    "apply_skills": "apply",
    "build_skills_prompt": "catalog",
    "FileReadTool.call": "read",
    "RunBrowserSkillTool.call": "browser",
}
MCP = {
    "FunctionToolExecutor._execute_mcp": "dispatch",
    "MCPTool.call": "call",
    "MCPClient.call_tool_with_reconnect": "client",
    "MCPClient.call_tool_with_reconnect.<locals>._call_with_retry": "attempt",
    "MCPClient._reconnect": "reconnect",
    "MCPClient.list_tools_and_save": "discover",
}
MAX_ROWS = 768
OPTIONS = {"skillFlow", "mcp", "delegation"}


def safe_name(value):
    """Keep logical identifiers only, excluding addresses and credentials."""
    name = label(value)
    if name and ("://" in name or "@" in name or "?" in name):
        return "（已隐藏）"
    return name


def descriptor(tool):
    fields = raw(tool)
    return {
        "alias": safe_name(fields.get("name")),
        "server": safe_name(fields.get("mcp_server_name")),
        "remote": safe_name(raw(fields.get("mcp_tool")).get("name")),
        "connected": raw(fields.get("mcp_client")).get("session") is not None,
    }


def outcome(result, exc, connected):
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, TimeoutError) or raw(raw(exc).get("error")).get("code") == 408:
        return "timeout"
    if exc is not None:
        if connected is False:
            return "unavailable"
        if isinstance(exc, ConnectionError) or type(exc).__name__ in {
            "ClosedResourceError",
            "EndOfStream",
            "BrokenResourceError",
        }:
            return "disconnected"
        if type(exc).__name__ == "McpError":
            return "protocol"
        return "error"
    if raw(result).get("isError") is True:
        return "isError"
    return "ok"


class Capabilities:
    max_rows = MAX_ROWS

    def __init__(self, trace):
        self.trace = trace
        self.opt = trace.opt
        self.resources = {}
        self.inventory_remaining = 4096
        self.paths = {}
        self.prompts = {}
        self.rows = []
        self.active = {}
        self.delegation = Delegation(self) if "delegation" in self.opt else None

    def close(self):
        self.active.clear()
        self.paths.clear()
        self.prompts.clear()
        if self.delegation:
            self.delegation.close()

    def export(self):
        return {"version": 1, "resources": self.resources, "rows": self.rows}

    def names(self):
        terms = [r["name"] for r in self.resources.values()]
        for row in self.rows:
            for key in ("name", "server", "alias", "remote", "agent", "skillKey"):
                if row.get(key):
                    terms.append(row[key])
            for item in row.get("servers", ()):
                terms.extend([item["server"], item["alias"], item["remote"]])
        return list(dict.fromkeys(t for t in terms if type(t) is str))[:96]

    def save(self, value, *options):
        if any(opt not in self.opt for opt in options) or value is MISSING:
            return None
        return self.trace.save(
            self.trace.objects.copy(
                value, category="tools" if "tools" in options else None
            )
        )

    def row(self, span, section, kind, **fields):
        if len(self.rows) >= self.max_rows:
            self.trace.omit("能力与委派")
            return {}
        item = {"span": span["id"], "section": section, "kind": kind, **fields}
        agent = self.trace.agent
        if agent:
            turn = agent.ancestor(span, agent.bindings)
            runner = agent.ancestor(span, agent.runners)
            call = agent.ancestor(span, agent.calls)
            if turn:
                item["turn"] = turn["id"]
            if runner:
                item["runner"] = runner["span"]
            if call:
                item["toolSpan"] = call["span"]
                item["call_id"] = call["call_id"]
                item["execution_id"] = call.get("execution_id")
        self.rows.append(item)
        return item

    def skills(self, skills):
        if type(skills) not in (list, tuple):
            return None
        keys = []
        if len(skills) > 256:
            self.trace.omit("Skill 清单")
        for skill in islice(skills, 256):
            if type(skill) is not SkillInfo:
                continue
            ref = skill.resource_ref
            key = label(ref.key)
            if not key:
                continue
            if len(self.resources) >= 512 and key not in self.resources:
                self.trace.omit("Skill 资源")
                break
            keys.append(key)
            self.resources[key] = {
                "name": label(ref.name),
                "source": label(ref.source),
                "owner": safe_name(ref.source_id),
                "active": bool(skill.active),
                "local": bool(skill.local_exists),
                "sandbox": bool(skill.sandbox_exists),
            }
            if type(skill.path) is str and skill.path:
                path = posixpath.normpath(skill.path.replace("\\", "/"))
                self.paths.setdefault(path, set()).add(key)
        return keys

    def toolset(self, ts):
        tools = raw(ts).get("tools", ts)
        if type(tools) not in (list, tuple):
            return {}
        length = min(len(tools), 256, self.inventory_remaining)
        if len(tools) > length:
            self.trace.omit("工具清单")
        self.inventory_remaining -= length
        tools = tools[:length]
        items = {}
        if "toolset" in self.opt:
            items["tools"] = [
                safe_name(raw(t).get("name") if type(t) is not str else t)
                for t in tools
            ]
        if "mcp" in self.opt:
            items["servers"] = []
            for tool in tools:
                if isinstance(tool, MCPTool):
                    entry = descriptor(tool)
                    entry["schema"] = self.save(
                        raw(tool).get("parameters"), "toolset", "tools"
                    )
                    items["servers"].append(entry)
        return items

    def begin(self, span, frame):
        if frame is None or not frame.f_globals.get("__name__", "").startswith(
            "astrbot.core."
        ):
            return
        name = span["name"]
        if name in SKILL and "skillFlow" in self.opt:
            self.skill_start(span, frame, SKILL[name])
        elif name in MCP and "mcp" in self.opt:
            self.mcp_start(span, frame, MCP[name])
        elif name == "ToolLoopAgentRunner._recorded_responses":
            local = frame.f_locals
            req = local["self"].req
            tools = self.toolset(local.get("payload", {}).get("func_tool"))
            if tools.get("servers") or "delegation" in self.opt and "tools" in tools:
                self.row(span, "tools", "available", **tools)
            if "skillFlow" in self.opt:
                for sid, (owner, prompt, refs) in self.prompts.items():
                    if req is owner:
                        text = raw(req).get("system_prompt")
                        self.row(
                            span,
                            "skill",
                            "request",
                            catalog=sid,
                            refs=refs,
                            present=type(text) is str and prompt in text,
                            prompt=self.save(text, "prompts", "request"),
                        )
        elif self.delegation:
            self.delegation.begin(span, frame)

    def skill_start(self, span, frame, kind):
        local = frame.f_locals
        row = self.row(span, "skill", kind)
        if not row:
            return
        self.active[span["id"]] = row
        if kind in ("filter", "catalog"):
            row["before"] = self.skills(local["skills"])
        if kind == "apply":
            row.update(
                runtime=label(local["cfg"].get("computer_use_runtime", "none")),
                granted=self.skills(local.get("plugin_skills")),
                beforePrompt=self.save(
                    raw(local["req"]).get("system_prompt"), "prompts", "request"
                ),
            )
            allowed = local.get("allowed_skills")
            if type(allowed) in (list, tuple):
                row["selection"] = [
                    label(x.key if type(x) is ResourceRef else x) for x in allowed[:256]
                ]
            row["all"] = allowed is None
        if kind == "discover":
            row.update(
                runtime=label(local.get("runtime")), activeOnly=local.get("active_only")
            )
        if kind == "read":
            for key in ("offset", "limit"):
                if type(local.get(key)) is int:
                    row[key] = local[key]
        if kind == "browser":
            row["skillKey"] = safe_name(local.get("skill_key"))

    def skill_end(self, row, span, frame, result, exc):
        local = frame.f_locals
        kind = row["kind"]
        if kind in ("discover", "workspace", "filter", "authorize"):
            if kind == "authorize" and type(result) is tuple:
                tools, result = result
                row.update(self.toolset(tools))
            row["refs"] = self.skills(result)
        elif kind == "catalog" and type(result) is str and result:
            parent = self.trace.spans[span["parent"]]
            if len(self.prompts) >= 64 or len(result) > 262144:
                self.trace.omit("Skill 目录核对")
            elif parent["name"] == "apply_skills" and frame.f_back:
                req = frame.f_back.f_locals.get("req")
                if req is not None:
                    self.prompts[span["id"]] = (req, result, row.get("before"))
                    row["apply"] = parent["id"]
        elif kind == "apply":
            prompt = raw(local["req"]).get("system_prompt")
            row["afterPrompt"] = self.save(prompt, "prompts", "request")
            for sid, (req, catalog, refs) in self.prompts.items():
                if req is local["req"]:
                    row.update(
                        catalog=sid,
                        refs=refs,
                        present=type(prompt) is str and catalog in prompt,
                    )
        elif kind == "read":
            path = local.get("normalized_path", local.get("path"))
            if (
                type(path) is not str
                or posixpath.basename(path.replace("\\", "/")).lower() != "skill.md"
            ):
                row["kind"] = "otherFile"
                return
            path = posixpath.normpath(path.replace("\\", "/"))
            row["refs"] = sorted(self.paths.get(path, ()))
            if local.get("permission_error") or isinstance(exc, PermissionError):
                row["result"] = "denied"
            elif (
                exc
                or type(result) is not str
                or result.startswith(("Error", "No content found"))
            ):
                row["result"] = "failed"
            else:
                row["result"] = (
                    "range"
                    if row.get("offset") or row.get("limit") is not None
                    else "read"
                )
        elif kind == "browser":
            row["result"] = (
                "denied"
                if local.get("err")
                else "returned"
                if "result" in local and not exc
                else "failed"
            )

    def mcp_start(self, span, frame, kind):
        local = frame.f_locals
        tool = local.get("tool") if kind == "dispatch" else local.get("self")
        if isinstance(tool, MCPTool):
            fields = descriptor(tool)
            client = raw(tool).get("mcp_client")
        else:
            client = local.get("self")
            fields = {
                "server": safe_name(raw(client).get("_server_name")),
                "connected": raw(client).get("session") is not None,
                "remote": safe_name(local.get("tool_name")),
            }
        if kind == "attempt":
            fields["dispatched"] = fields["connected"]
        if kind == "client":
            fields["arguments"] = self.save(
                local.get("arguments"), "tools", "arguments"
            )
        row = self.row(span, "mcp", kind, **fields)
        if row:
            self.active[span["id"]] = row
            parent = span.get("parent")
            while parent:
                other = self.active.get(parent)
                if other and other["section"] == "mcp":
                    row["operation"] = other.get("operation", parent)
                    break
                parent = self.trace.spans[parent]["parent"]

    def end(self, span, frame, result, exc):
        if not frame and span["name"] != "AgentSession.run_turn":
            return
        row = self.active.pop(span["id"], None)
        if row and row["section"] == "skill":
            self.skill_end(row, span, frame, result, exc)
        elif row and row["section"] == "mcp":
            row["result"] = outcome(
                result,
                exc,
                row.get("connected") if row["kind"] in ("attempt", "client") else None,
            )
            if row["kind"] in ("client", "attempt", "call") and result is not MISSING:
                row["response"] = self.save(result, "tools", "returns")
            if row["kind"] == "reconnect":
                row["available"] = (
                    raw(frame.f_locals.get("self")).get("session") is not None
                )
            if exc and "errors" in self.opt:
                row["error"] = type(exc).__name__
        elif self.delegation:
            self.delegation.end(span, frame, result, exc)
