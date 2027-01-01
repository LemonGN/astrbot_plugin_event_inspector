"""Validated capture policy. A running trace keeps its own immutable policy."""

from dataclasses import dataclass, replace

SOURCES = {
    "core",
    "builtin",
    "plugins",
    "properties",
    "dunder",
    "lambda",
    "expressions",
}
FUNCTION = {"arguments", "returns", "yields", "errors"}
CONTENT = {"body", "prompts", "tools", "messages"}
OBJECTS = {
    "event",
    "message",
    "result",
    "chain",
    "request",
    "response",
    "session",
    "turn",
    "runner",
    "context",
    "turnResult",
    "conversation",
    "toolset",
    "skill",
}
OPTIONS = (
    SOURCES
    | FUNCTION
    | CONTENT
    | OBJECTS
    | {"agent", "payloads", "skillFlow", "mcp", "delegation"}
)
DEBUG = {"plugins", "event", "message", "result", "chain", "body"} | FUNCTION
LEARN = DEBUG | {
    "agent",
    "builtin",
    "core",
    "request",
    "response",
    "session",
    "turn",
    "runner",
    "context",
    "turnResult",
    "prompts",
    "messages",
    "tools",
}
PRESETS = {
    "basic": set(),
    "standard": DEBUG,
    "learn": LEARN,
    "full": OPTIONS,
}


class CaptureError(ValueError):
    """Validation message safe to display in the settings dialog."""


@dataclass(frozen=True)
class Capture:
    preset: str
    options: frozenset[str]
    user: str = ""
    group: str = ""
    platform: str = ""
    plugin: str = ""
    once: bool = False
    locals: tuple = ()
    limit: int = 1500000
    objects: int = 96
    truncateText: bool = True
    textLimit: int = 4096
    scope: str = "key"
    includeKey: bool = False
    history: str = "turn"
    recent: int = 10

    @classmethod
    def parse(cls, preset, config=None):
        if not isinstance(preset, str) or preset not in (*PRESETS, "custom"):
            raise CaptureError("请选择有效的采集预设")
        if config is None:
            config = {}
        if not isinstance(config, dict) or config.keys() - {
            "options",
            "user",
            "group",
            "platform",
            "plugin",
            "once",
            "locals",
            "limit",
            "objects",
            "truncateText",
            "textLimit",
            "scope",
            "includeKey",
            "history",
            "recent",
        }:
            raise CaptureError("追踪设置包含不支持的字段，请刷新页面后重试")
        options = config.get("options", sorted(PRESETS.get(preset, ())))
        if not isinstance(options, list) or not all(
            isinstance(k, str) and k in OPTIONS for k in options
        ):
            raise CaptureError("存在不支持的采集选项，请刷新页面后重试")
        filters = {}
        for key in ("user", "group", "platform", "plugin"):
            val = config.get(key, "")
            if not isinstance(val, str) or len(val) > 160:
                raise CaptureError(
                    "用户、群组、平台和插件目录均应为不超过 160 个字符的文本"
                )
            filters[key] = val.strip()
        local = config.get("locals", [])
        if not isinstance(local, list) or len(local) > 16:
            raise CaptureError("指定局部变量最多可填 16 行")
        bindings = []
        for item in local:
            if not isinstance(item, str) or len(item) > 240:
                raise CaptureError("指定局部变量每行最多 240 个字符")
            name, _, var = item.strip().rpartition(":")
            if not name or not var.isidentifier():
                raise CaptureError("请按「函数名:变量名」填写指定局部变量")
            bindings.append((name, var))
        limit, count = config.get("limit", 1500000), config.get("objects", 96)
        if type(limit) is not int or not 65536 <= limit <= 6000000:
            raise CaptureError("快照池字节数应为 65,536 至 6,000,000 之间的整数")
        if type(count) is not int or not 1 <= count <= 256:
            raise CaptureError("对象数应为 1 至 256 之间的整数")
        truncate = config.get("truncateText", True)
        length = config.get("textLimit", 4096)
        if type(truncate) is not bool:
            raise CaptureError("「截断长文本」只能开启或关闭")
        if type(length) is not int or not 1 <= length <= 6000000:
            raise CaptureError("文本长度应为 1 至 6,000,000 之间的整数")
        if type(config.get("once", False)) is not bool:
            raise CaptureError("「仅下一条匹配消息」只能开启或关闭")
        default_scope = "custom" if preset in {"custom", "full", "standard"} else "key"
        scope = config.get("scope", default_scope)
        include = config.get("includeKey", False)
        history = config.get("history", "turn")
        recent = config.get("recent", 10)
        if scope not in ("key", "custom") or type(include) is not bool:
            raise CaptureError("请检查快照采集范围和关键函数选项")
        if history not in ("turn", "recent", "all"):
            raise CaptureError("请选择有效的上下文范围")
        if type(recent) is not int or not 1 <= recent <= 512:
            raise CaptureError("历史条数应为 1 至 512 之间的整数")
        if (
            set(options) != PRESETS.get(preset)
            or bindings
            or scope != default_scope
            or include
            or history != "turn"
        ):
            preset = "custom"
        return cls(
            preset,
            frozenset(options),
            **filters,
            once=config.get("once", False),
            locals=tuple(bindings),
            limit=limit,
            objects=count,
            truncateText=truncate,
            textLimit=length,
            scope=scope,
            includeKey=include,
            history=history,
            recent=recent,
        )

    @property
    def mode(self):
        if not self.options and not self.locals:
            return "basic"
        return "full" if "messages" in self.options else "standard"

    @property
    def unrestricted(self):
        return {"body", "prompts", "tools"} <= self.options

    def matches(self, event):
        return (
            (not self.platform or self.platform == str(event.get_platform_id()))
            and (not self.user or self.user == str(event.get_sender_id()))
            and (not self.group or self.group == str(event.get_group_id()))
        )

    def record(self):
        # Don't replicate filter identities or other users' settings in history.
        return replace(self, user="", group="", platform="").export()

    def export(self):
        return {
            **vars(self),
            "options": sorted(self.options),
            "locals": [f"{func}:{name}" for func, name in self.locals],
        }

    def includes(self, code, plugin, builtin, frame):
        name = code.co_name
        opt = self.options
        if plugin is not None:
            if "plugins" not in opt or self.plugin and self.plugin != plugin:
                return False
        elif ("builtin" if builtin else "core") not in opt:
            return False
        if name == "<lambda>":
            return "lambda" in opt
        if name.startswith("<"):
            return "expressions" in opt
        if name.startswith("__") and name.endswith("__") and "dunder" not in opt:
            return False
        if (
            "properties" not in opt
            and code.co_argcount
            and code.co_varnames[0] == "self"
        ):
            obj = frame.f_locals.get("self")
            if any(
                isinstance(vars(base).get(name), property) for base in type(obj).__mro__
            ):
                return False
        return True

    def sampling(self, span, frame, handler=False):
        """Choose at entry. A candidate is promoted only after observing evidence."""
        if handler or span["name"] in IMPORTANT:
            # This is evidence for the display filter even in timing-only
            # mode and when a custom scope excludes this function.
            span["keyCall"] = True
        if not (self.options & (FUNCTION | OBJECTS) or self.locals):
            return "off"
        name = span["name"]
        if frame is not None:
            code = frame.f_code
            if any(func in (name, code.co_qualname) for func, _ in self.locals):
                return "watch"
            path = code.co_filename
            plugin = (
                path.split("/plugins/", 1)[1].split("/", 1)[0]
                if "/plugins/" in path
                else None
            )
            builtin = "/builtin_stars/" in path
            module = frame.f_globals.get("__name__", "")
            if self.scope == "custom" and self.includes(code, plugin, builtin, frame):
                return "custom"
        elif self.scope == "custom" and "core" in self.options:
            return "custom"
        if self.scope == "custom" and not self.includeKey:
            return "excluded"
        if span["kind"] != "function" or span.get("keyCall"):
            return "key"
        if frame is not None and (
            (module, code.co_qualname) in STRUCTURAL
            or code.co_name in ("<genexpr>", "<listcomp>", "<setcomp>", "<dictcomp>")
        ):
            return "helper"
        return "candidate"


IMPORTANT = frozenset(
    {
        "AstrMessageEvent.set_result",
        "AstrMessageEvent.clear_result",
        "AstrMessageEvent.set_extra",
        "AstrMessageEvent.stop_event",
        "AstrMessageEvent.request_llm",
        "AstrMessageEvent.send",
        "ToolLoopAgentRunner.reset",
        "ToolLoopAgentRunner._step",
        "ToolLoopAgentRunner._append_context_messages",
        "ContextManager.process",
        "ProviderRequest.append_tool_calls_result",
        "AgentTurn.emit",
        "AgentEventStream.emit",
        "call_local_llm_tool",
        "save_agent_history",
        "FunctionToolExecutor.execute",
        "FunctionToolExecutor._execute_local",
        "FunctionToolExecutor._execute_mcp",
        "MCPTool.call",
        "MCPClient.call_tool_with_reconnect",
        "SubAgentService._execute",
        "SubAgentService.send",
        "AgentResultDelivery._notify",
    }
)
STRUCTURAL = {
    ("astrbot.core.agent.message", "ContentPart.model_dump_for_context"),
    ("astrbot.core.agent.message", "Message.serialize"),
    ("astrbot.core.agent.message", "Message.check_content_required"),
    (
        "astrbot.core.agent.message",
        "ContentPart.__get_pydantic_core_schema__.<locals>.validate_content_part",
    ),
    ("astrbot.core.db.conversation", "persistent_messages"),
    ("astrbot.core.provider.modalities", "_message_to_dict"),
    ("astrbot.core.platform.message_session", "MessageSession.__str__"),
    ("astrbot.core.utils.trace", "TraceSpan.record"),
    ("astrbot.core.agent.events", "RuntimeEvent.type"),
    ("astrbot.core.star.star", "StarMetadata.plugin_id"),
    ("astrbot.core.utils.event_id", "new_event_id"),
    ("astrbot.core.agent.runners.tool_loop_agent_runner", "ToolLoopAgentRunner.done"),
    (
        "astrbot.core.agent.runners.tool_loop_agent_runner",
        "ToolLoopAgentRunner._is_stop_requested",
    ),
    (
        "astrbot.core.agent.runners.tool_loop_agent_runner",
        "ToolLoopAgentRunner._simple_print_message_role",
    ),
    # Match exact framework readers. A plugin's get_* method can do real work.
    *(
        ("astrbot.core.platform.astr_message_event", f"AstrMessageEvent.{name}")
        for name in (
            "get_extra",
            "get_platform_id",
            "get_platform_name",
            "get_sender_id",
            "get_sender_name",
            "get_message_type",
            "get_messages",
            "get_message_str",
            "get_ui_interaction",
            "get_button_interaction",
            "is_button_interaction",
            "get_self_id",
            "get_group_id",
            "get_session_id",
            "is_stopped",
            "get_result",
        )
    ),
}
