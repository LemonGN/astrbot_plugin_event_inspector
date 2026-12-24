"""Boundary samples for a single message. No interpreter frames are retained."""

import asyncio
import inspect
import re
import time
from enum import Enum
from functools import lru_cache
from itertools import islice

from .snapshots import SECRET, SKIP, clean

# Category and the safe fields to read straight from instance storage.
TYPES = {
    "AstrMessageEvent": (
        "event",
        "message_str message_obj platform_meta role is_wake is_at_or_wake_command _extras _force_stopped session _result created_at _has_send_oper call_llm plugins_name _execution_active",
    ),
    "AstrBotMessage": (
        "message",
        "type self_id group_id session_id message_id message message_str sender timestamp group",
    ),
    "MessageEventResult": (
        "result",
        "chain result_type content_type use_t2i_ use_markdown_ type",
    ),
    "MessageChain": ("chain", "chain use_t2i_ use_markdown_ type"),
    "ProviderRequest": (
        "request",
        "prompt session_id func_tool contexts system_prompt conversation tool_calls_result model _plugin_id extra_user_content_parts",
    ),
    "LLMResponse": (
        "response",
        "role result_chain tools_call_args tools_call_name tools_call_ids reasoning_content _completion_text is_chunk id usage context_token_usage",
    ),
    "AgentSession": ("session", "id umo runtime_name _closed"),
    "AgentTurn": ("turn", "id session _execution_started _cancel_requested"),
    "ToolLoopAgentRunner": (
        "runner",
        "_state streaming run_context req final_llm_resp _done_hook_called _context_initialized",
    ),
    "ContextWrapper": ("context", "messages tool_call_timeout run_end_reason tools"),
    "TurnResult": ("turnResult", "status reason usage metrics content"),
    "Conversation": (
        "conversation",
        "cid user_id platform_id created_at updated_at history title",
    ),
    "ToolSet": ("toolset", "tools"),
    "SkillInfo": ("skill", "name description active enabled source"),
}
FIELDS = {name: keys.split() for name, (_, keys) in TYPES.items()}
DENIED = SKIP | {
    "_client",
    "raw_completion",
    "config",
    "provider_config",
    "mcp_server_config",
    "_mcp_server_config",
    "env",
    "environment",
    "command",
    "stdio_command",
    "argv",
    "sample_b64",
    "raw_base64_data",
    "http_headers",
    "authorization",
    "headers",
    "environ",
    "environment",
    "image_urls",
    "audio_urls",
    "data_url",
    "file_content",
    "_sa_instance_state",
}
SENSITIVE = re.compile(
    r"private[_-]?key|(?:^|_)(?:auth|token|cookies?|headers?|secret|session_token|password|api_key|access_key)(?:$|_)",
    re.I,
)
MISSING = object()


@lru_cache(maxsize=512)
def classify(cls):
    for base in cls.__mro__:
        if base.__name__ in TYPES and base.__module__.startswith("astrbot."):
            return base.__name__
    return None


def raw(obj):
    try:
        return object.__getattribute__(obj, "__dict__")
    except (AttributeError, TypeError):
        return {}


def parameters(frame):
    code = frame.f_code
    count = code.co_argcount + code.co_kwonlyargcount
    count += bool(code.co_flags & inspect.CO_VARARGS)
    count += bool(code.co_flags & inspect.CO_VARKEYWORDS)
    values = frame.f_locals
    return {key: values[key] for key in code.co_varnames[:count] if key in values}


def hidden(reason, name=None):
    return {"$state": reason, **({"$type": name} if name else {})}


class Objects:
    """Keep short-lived identity references and immutable, interned versions."""

    def __init__(self, trace):
        self.trace = trace
        self.policy = trace.policy
        self.opt = self.policy.options
        self.by_id = {}
        self.instances = {}
        self.catalog = []
        self.scopes = {}
        self.seq = 0
        self.secrets = set()
        self.keys = {}
        self.texts = {}

    def clear(self):
        self.instances.clear()
        self.by_id.clear()
        self.scopes.clear()
        self.secrets.clear()
        self.keys.clear()
        self.texts.clear()

    def identify(self, obj, kind):
        oid = self.by_id.get(id(obj))
        if oid and self.instances[oid] is obj:
            return oid
        if len(self.instances) >= self.policy.objects:
            self.trace.omit("对象数量")
            return None
        oid = len(self.catalog) + 1
        self.by_id[id(obj)] = oid
        self.instances[oid] = obj
        self.catalog.append(
            {
                "id": oid,
                "type": type(obj).__name__,
                "kind": kind,
                "group": TYPES[kind][0],
            }
        )
        return oid

    def copy(self, value, *, inline=False, category=None):
        return Reader(self, inline).read(value, category=category)

    def frame(self, span, frame, edge, reader=None):
        """Capture only named bindings, including a wrapped function's real frame."""
        if frame is None:
            return {}
        opts = self.opt
        args = parameters(frame)
        module = frame.f_globals.get("__name__", "")
        if module == "astrbot.core.agent.mcp_client" and frame.f_code.co_name not in {
            "call",
            "call_tool_with_reconnect",
            "_call_with_retry",
        }:
            span["restricted"] = True
        if (
            module == "astrbot.core.astr_agent_runtime.computer.file_read_utils"
            or frame.f_code.co_qualname == "FileReadTool.call"
        ):
            span["restricted"] = True
            span["fileRead"] = True
        if frame.f_code.co_name == "_parse_frontmatter_description":
            # These arguments contain the complete contents of a SKILL.md file.
            span["restricted"] = True
        if (
            edge == "in"
            and "tools" not in opts
            and (
                span["kind"] == "tool"
                or frame.f_code.co_name
                in {
                    "on_tool_start",
                    "on_tool_end",
                    "call_local_llm_tool",
                    "prepare_tool_result",
                }
                or frame.f_code.co_qualname.startswith("FunctionToolExecutor.")
                or self.trace.agent
                and frame.f_code in self.trace.agent.handlers
                or span.get("hook") in {"OnUsingLLMToolEvent", "OnLLMToolRespondEvent"}
            )
        ):
            span["restricted"] = True
        if edge == "in":
            receiver = classify(type(args.get("self")))
            if receiver and TYPES[receiver][0] not in opts:
                span["restricted"] = True
        if type(args.get("key")) is str and (
            SECRET.search(args["key"]) or SENSITIVE.search(args["key"])
        ):
            span["sensitive"] = True
        if "arguments" in opts and (edge == "in" or "bound" in span):
            if span.get("restricted") or span.get("sensitive"):
                captured = hidden("已脱敏" if span.get("sensitive") else "未采集")
            else:
                captured = (reader or Reader(self)).read(args)
            span["bound" if edge == "in" else "boundAfter"] = self.trace.save(captured)
        if self.policy.locals:
            for func, key in self.policy.locals:
                if func in (span["name"], frame.f_code.co_qualname):
                    local = frame.f_locals
                    val = local.get(key, MISSING)
                    if (
                        SECRET.search(key)
                        or SENSITIVE.search(key)
                        or span.get("sensitive")
                        or span.get("restricted")
                    ):
                        frozen = hidden("已脱敏")
                    else:
                        frozen = hidden("未绑定") if val is MISSING else self.copy(val)
                    span.setdefault("locals", {}).setdefault(key, {})[edge] = (
                        self.trace.save(frozen)
                    )
        return args

    def sample(self, span, edge, frame=None, result=MISSING, args=None):
        if not self.opt and not self.policy.locals:
            return
        if span.get("prior"):
            return
        clock = self.trace.execution
        task = asyncio.current_task()
        running = clock.executing.get(task)
        if running is not None:
            clock.switch(task, None)
        started = time.perf_counter_ns()
        try:
            self.seq += 1
            reader = Reader(self)
            parent = span.get("caller", span.get("parent"))
            scope = self.scopes.get(span["id"], self.scopes.get(parent, ()))
            seeds = list(scope)
            if "event" in self.opt:
                reader.read(self.trace.event)
            else:
                fields = raw(self.trace.event)
                for key in ("message_obj", "_result"):
                    reader.read(fields.get(key))
                for obj in islice(fields.get("_extras", {}).values(), 50):
                    if classify(type(obj)):
                        reader.read(obj)
            bound = self.frame(span, frame, edge, reader)
            if (
                span.get("restricted")
                or span.get("sensitive")
                or "returns" not in self.opt
            ):
                result = MISSING
            for oid in scope:
                reader.read(self.instances[oid])
            # Limit inheritance to this call and branches descended from it.
            for obj in (*bound.values(), args, result):
                if obj is not MISSING and classify(type(obj)):
                    reader.read(obj)
                    oid = self.by_id.get(id(obj))
                    if oid and oid not in seeds and obj is not self.trace.event:
                        seeds.append(oid)
            if edge == "in":
                self.scopes[span["id"]] = tuple(seeds[-12:])
            else:
                self.scopes.pop(span["id"], None)
                # The returned instance remains observable in its same-task caller.
                oid = self.by_id.get(id(result))
                if (
                    oid
                    and result is not self.trace.event
                    and parent in self.scopes
                    and span.get("relation") == "call"
                ):
                    prior = self.scopes[parent]
                    if oid not in prior:
                        self.scopes[parent] = (*prior, oid)[-12:]
            span[edge] = {"seq": self.seq, "versions": reader.versions}
            span["before" if edge == "in" else "after"] = reader.versions.get(
                self.by_id.get(id(self.trace.event))
            )
        except Exception:
            self.trace.omit("对象采样失败")
        finally:
            self.trace.snapshot_us += (time.perf_counter_ns() - started) // 1000
            if running is not None:
                clock.switch(task, running)


class Reader:
    def __init__(self, objects, inline=False):
        self.objects = objects
        self.trace = objects.trace
        self.opt = objects.opt
        self.inline = inline
        self.versions = {}
        self.seen = set()
        self.remaining = 1600
        self.keys = objects.keys
        self.texts = objects.texts

    def read(self, value, depth=0, category=None):
        if category and category not in self.opt:
            return hidden("正文未采集")
        self.remaining -= 1
        if self.remaining < 0 or depth > 12:
            self.trace.omit("快照深度或长度")
            return hidden("已截断")
        cls = type(value)
        if value is None or cls is bool:
            return value
        if cls is int:
            return value if abs(value) < 2**53 else str(value)
        if cls is float:
            return value if -float("inf") < value < float("inf") else str(value)
        if cls is str:
            if value in self.objects.secrets:
                return hidden("已脱敏")
            if not category and not self.objects.policy.unrestricted:
                return hidden("正文未采集")
            if value.startswith(("---\nname:", "---\r\nname:")):
                return hidden("文件内容未采集")
            if len(value) > 4096:
                self.trace.omit("长文本")
                return {"$state": "已截断", "preview": clean(value, 4096)}
            if len(value) > 512:
                return clean(value, 4096)
            if value in self.texts:
                return self.texts[value]
            text = clean(value, 4096)
            if len(self.texts) < 512:
                self.texts[value] = text
            return text
        if isinstance(value, Enum):
            return {"$enum": cls.__name__, "name": value.name}
        if id(value) in self.seen:
            return hidden("循环引用", cls.__name__)
        kind = classify(cls)
        if kind:
            group = TYPES[kind][0]
            if (
                group not in self.opt
                or kind == "AstrMessageEvent"
                and value is not self.trace.event
            ):
                return hidden("未采集", cls.__name__)
            if (
                kind == "AgentTurn"
                and raw(raw(value).get("input")).get("event") is not self.trace.event
            ):
                return hidden("其他消息", cls.__name__)
            oid = self.objects.identify(value, kind)
            if not oid:
                return hidden("已截断", cls.__name__)
            if oid not in self.versions:
                self.seen.add(id(value))
                try:
                    data = raw(value)
                    fields = {k: data[k] for k in FIELDS[kind] if k in data}
                    if kind == "AstrMessageEvent":
                        session = raw(data.get("session"))
                        fields["session_id"] = session.get(
                            "session_id", self.trace.info["session"]
                        )
                        transport = session.get("platform_id")
                        kind_value = raw(session.get("message_type")).get("_value_")
                        sid = fields["session_id"]
                        if (
                            type(transport) is str
                            and type(kind_value) is str
                            and type(sid) is str
                        ):
                            fields["unified_msg_origin"] = (
                                f"{transport}:{kind_value}:{sid}"
                            )
                        fields["is_stopped"] = bool(
                            data.get("_force_stopped")
                            or getattr(
                                raw(data.get("_result")).get("result_type"),
                                "name",
                                None,
                            )
                            == "STOP"
                        )
                    if kind == "AgentTurn":
                        fields["event_count"] = len(data.get("_events", ()))
                    if kind == "AgentSession":
                        fields["turn_count"] = len(data.get("_turns", ()))
                        turn = data.get("active_turn")
                        if raw(raw(turn).get("input")).get("event") is self.trace.event:
                            fields["active_turn_id"] = raw(turn).get("id")
                    frozen = self.mapping(fields, depth, category)
                    self.versions[oid] = self.trace.save(frozen)
                finally:
                    self.seen.discard(id(value))
            ref = self.versions[oid]
            if self.inline:
                return self.trace.pool[ref]
            return {"$id": oid, "$v": ref}
        if cls in (list, tuple, dict, set, frozenset):
            self.seen.add(id(value))
            try:
                if cls is dict:
                    return self.mapping(value, depth, category)
                result = [self.read(v, depth + 1, category) for v in islice(value, 128)]
                if len(value) > 128:
                    self.trace.omit("集合长度")
                    result.append(hidden("已截断"))
                return result
            finally:
                self.seen.discard(id(value))
        module = cls.__module__
        if module.startswith(
            ("astrbot.core.agent.events", "astrbot.core.agent.output")
        ):
            if "payloads" not in self.opt and (
                "type" in raw(value) or cls.__name__ == "RuntimeEvent"
            ):
                return hidden("载荷未采集", cls.__name__)
            if cls.__name__ == "RuntimeErrorInfo" and "errors" not in self.opt:
                return hidden("未采集", cls.__name__)
        if module == "mcp.types" and cls.__name__ in ("CallToolResult", "TextContent"):
            if "tools" not in self.opt:
                return hidden("未采集", cls.__name__)
            data = raw(value)
            return {
                "$type": cls.__name__,
                **self.mapping(
                    {
                        k: data[k]
                        for k in ("content", "text", "isError", "structuredContent")
                        if k in data
                    },
                    depth,
                    "tools",
                ),
            }
        if module == "astrbot.core.agent.output" and cls.__name__ in (
            "PlainOutput",
            "ReasoningOutput",
        ):
            return {
                "$type": cls.__name__,
                **self.mapping({"text": raw(value).get("text")}, depth, category),
            }

        if (
            module.startswith("astrbot.core.agent.events")
            and cls.__name__.startswith("Tool")
            and "tools" not in self.opt
        ):
            return hidden("正文未采集", cls.__name__)
        if module.startswith(
            (
                "astrbot.core.message.components",
                "astrbot.core.platform.astrbot_message",
                "astrbot.core.platform.message_session",
                "astrbot.core.platform.platform_metadata",
                "astrbot.core.agent.message",
                "astrbot.core.agent.events",
                "astrbot.core.provider.entities",
            )
        ):
            if (
                module.startswith("astrbot.core.agent.message")
                and "messages" not in self.opt
            ):
                return hidden("未采集", cls.__name__)
            self.seen.add(id(value))
            try:
                return {
                    "$type": cls.__name__,
                    **self.mapping(raw(value), depth, category),
                }
            finally:
                self.seen.discard(id(value))
        return {"$type": cls.__name__}

    def mapping(self, fields, depth, category):
        result = {}
        for key, value in islice(fields.items(), 128):
            if type(key) not in (str, int):
                continue
            entry = self.keys.get(key)
            if entry is None:
                name = clean(str(key), 160)
                if name.startswith("$"):
                    name = "$" + name
                denied = bool(
                    SECRET.search(name)
                    or SENSITIVE.search(name)
                    or name.lower() in DENIED
                )
                if len(self.keys) < 1024 and len(name) <= 160:
                    self.keys[key] = (name, denied)
            else:
                name, denied = entry
            if denied and not (
                name == "first_token_ms" and type(value) in (int, float, type(None))
            ):
                if type(value) is str and value and len(self.objects.secrets) < 128:
                    self.objects.secrets.add(value)
                result[name] = hidden("已脱敏")
                continue
            cat = category
            if (
                name in ("messages", "contexts", "history", "all_messages")
                or name == "message"
                and fields.get("type") == "message.appended"
            ):
                if "messages" not in self.opt:
                    result[name] = hidden("未采集")
                    continue
                cat = "body"
            if (
                name
                in (
                    "prompt",
                    "user_prompt",
                    "system_prompt",
                    "instructions",
                    "extra_user_content_parts",
                )
                or name == "content"
                and fields.get("role") == "system"
            ):
                cat = "prompts"
            elif (
                name
                in (
                    "tools_call_args",
                    "tool_calls_result",
                    "tool_calls",
                    "arguments",
                    "tool_result",
                    "tool_args",
                    "valid_params",
                    "func_tool_args",
                )
                or name == "content"
                and fields.get("role") == "tool"
            ):
                cat = "tools"
            elif name in (
                "content",
                "message",
                "message_str",
                "chain",
                "_completion_text",
                "text",
                "reasoning_content",
            ):
                cat = cat or "body"
            if cat and cat not in self.opt:
                result[name] = hidden("正文未采集")
            else:
                result[name] = self.read(value, depth + 1, cat)
            if self.remaining <= 0:
                result["$partial"] = True
                break
        if len(fields) > 128:
            self.trace.omit("集合长度")
            result["$partial"] = True
        return result
