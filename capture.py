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
    "tools",
}
PRESETS = {
    "basic": set(),
    "standard": DEBUG,
    "learn": LEARN,
    "full": OPTIONS,
}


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

    @classmethod
    def parse(cls, preset, config=None):
        if not isinstance(preset, str) or preset not in (*PRESETS, "custom"):
            raise ValueError("Unknown preset")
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
        }:
            raise ValueError("Unknown settings")
        options = config.get("options", sorted(PRESETS.get(preset, ())))
        if not isinstance(options, list) or not all(
            isinstance(k, str) and k in OPTIONS for k in options
        ):
            raise ValueError("Invalid options")
        filters = {}
        for key in ("user", "group", "platform", "plugin"):
            val = config.get(key, "")
            if not isinstance(val, str) or len(val) > 160:
                raise ValueError("Invalid filter")
            filters[key] = val.strip()
        local = config.get("locals", [])
        if not isinstance(local, list) or len(local) > 16:
            raise ValueError("Invalid locals")
        bindings = []
        for item in local:
            if not isinstance(item, str) or len(item) > 240:
                raise ValueError("Invalid binding")
            name, _, var = item.strip().rpartition(":")
            if not name or not var.isidentifier():
                raise ValueError("Expected function:variable")
            bindings.append((name, var))
        limit, count = config.get("limit", 1500000), config.get("objects", 96)
        if (
            type(limit) is not int
            or not 65536 <= limit <= 6000000
            or type(count) is not int
            or not 1 <= count <= 256
            or type(config.get("once", False)) is not bool
        ):
            raise ValueError("Invalid capture limits")
        if set(options) != PRESETS.get(preset) or bindings:
            preset = "custom"
        return cls(
            preset,
            frozenset(options),
            **filters,
            once=config.get("once", False),
            locals=tuple(bindings),
            limit=limit,
            objects=count,
        )

    @property
    def monitor(self):
        return bool(self.options & {"core", "plugins", "builtin"} or self.locals)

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
