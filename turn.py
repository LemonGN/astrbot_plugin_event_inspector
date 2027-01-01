"""Recognise pre-existing messages before freezing arguments or object fields.

Only native replay/committed history establishes a baseline. In particular an
explicit plugin-supplied ProviderRequest.contexts is not itself a baseline.
"""

import json
from collections import Counter


def fields(value):
    if type(value) is dict:
        return value
    try:
        return object.__getattribute__(value, "__dict__")
    except (TypeError, AttributeError):
        return {}


def message(item):
    data = fields(item)
    return data.get("message") if "message" in data and "id" in data else item


def token(value, depth=0):
    # Hash only builtins and instance storage, never user repr/hash/serializers.
    if depth >= 12:
        return None
    if type(value) in (str, bool, int, float, type(None)):
        return hash(value)
    if type(value) in (list, tuple):
        return hash(tuple(token(v, depth + 1) for v in value))
    return hash(
        tuple(
            sorted(
                (k, token(v, depth + 1))
                for k, v in fields(value).items()
                if type(k) is str and v is not None and not k.startswith("_")
            )
        )
    )


def fingerprint(item):
    d = fields(message(item))
    role = d.get("role")
    if type(role) is not str or role not in ("user", "assistant", "tool", "system"):
        return None
    content = d.get("content")
    if (
        type(content) is list
        and len(content) == 1
        and fields(content[0]).get("type") == "text"
    ):
        content = fields(content[0]).get("text")
    return (
        role,
        token(content),
        token(d.get("tool_calls")),
        token(d.get("tool_call_id")),
    )


class TurnHistory:
    def __init__(self, policy):
        self.keep = policy.recent if policy.history == "recent" else 0
        self.enabled = "messages" in policy.options
        self.all = self.enabled and policy.history == "all"
        self.old = Counter()
        self.ids = set()
        self.parts = set()
        self.text = set()
        self.serialized = {}
        self.serialized_keys = set()
        self.ready = False
        self.prefix = {}
        self.replay = set()

    def baseline(self, items):
        if self.all or self.ready or type(items) not in (list, tuple) or not items:
            return
        self.ready = True
        cut = max(0, len(items) - (self.keep if self.enabled else 0))
        for i, item in enumerate(items):
            if i >= cut:
                break
            data = fields(item)
            if "message" in data and type(data.get("id")) is str:
                self.ids.add(data["id"])
            msg = message(item)
            key = fingerprint(msg)
            if key is not None:
                self.old[key] += 1
                self.remember(fields(msg).get("content"))
                self.remember(fields(msg).get("tool_calls"))
        self.prefix.clear()

    def remember(self, value, depth=0):
        if depth > 10:
            return
        if type(value) is str:
            self.text.add(hash(value))
        elif type(value) in (list, tuple):
            for item in value:
                self.remember(item, depth + 1)
        elif value is not None:
            d = fields(value)
            if d:
                self.parts.add(token(d))
                for k, x in d.items():
                    if k not in ("role", "type", "id"):
                        self.remember(x, depth + 1)

    def legacy(self, value):
        if type(value) is not str:
            self.baseline(value)
            return self.filter(value) if type(value) in (list, tuple) else (None, 0)
        key = hash(value)
        self.serialized_keys.add(key)
        if key not in self.serialized:
            try:
                rows = json.loads(value)
            except (ValueError, RecursionError):
                rows = None
            if type(rows) is not list:
                return None, 0
            self.baseline(rows)
            # Retain only the allowed tail. A JSON string is not a safe way
            # to bypass prompt/tool/body permissions even in "all" mode.
            tail = self.filter(rows)
            if len(self.serialized) >= 2:
                self.serialized.clear()
            self.serialized[key] = tail
        return self.serialized[key]

    def observe(self, span, frame, edge, result):
        if self.all:
            return
        name = span["name"]
        sid = span["id"]
        if edge == "in":
            if name == "ConversationStore.project" or span.get("parent") in self.replay:
                self.replay.add(sid)
            if frame is None:
                return
            if name == "DelegatedAgentSession._prepare_turn":
                conversation = fields(frame.f_locals.get("self")).get("conversation")
                self.baseline(fields(conversation).get("messages"))
            if name in (
                "ConversationEventWriter.__init__",
                "ConversationManager.to_legacy_conversation",
            ):
                local = frame.f_locals
                self.baseline(fields(local.get("snapshot")).get("entries"))
                self.baseline(fields(local.get("record")).get("content"))
        else:
            if name == "ConversationStore.project":
                self.baseline(fields(result).get("entries"))
            elif name == "ConversationManager.to_legacy_conversation":
                legacy = fields(result).get("history")
                if type(legacy) is str:
                    self.legacy(legacy)
            elif (
                name == "ConversationStore.read_for_execution"
                and type(result) is tuple
                and len(result) == 2
            ):
                self.baseline(fields(result[1]).get("entries"))
                self.baseline(fields(result[0]).get("content"))
            self.replay.discard(sid)

    def hidden(self, value):
        if self.all:
            return False
        if type(value) is str:
            return hash(value) in self.serialized_keys or hash(value) in self.text
        if not self.old:
            return False
        data = fields(value)
        if "role" in data or "message" in data and "id" in data:
            return fingerprint(value) in self.old
        if "type" in data and ("text" in data or "think" in data):
            return token(data) in self.parts
        return False

    def filter(self, values):
        """Keep order and duplicates from this turn, even a second identical hello."""
        if not self.old or not values:
            return values, 0
        n = len(values)
        # The Runner usually prepends a system message. Both layouts are
        # frequent at every function boundary. Cache the historical run only,
        # never a mutable current-turn suffix. An exact projection is redone
        # at checkpoints so a rebase or middle edit is observed there.
        cache = self.prefix.get(id(values))
        if cache:
            start, stop, first, last = cache
            if n >= stop and values[start] is first and values[stop - 1] is last:
                return [*values[:start], *values[stop:]], stop - start
            self.prefix.pop(id(values), None)
        visible = []
        seen = Counter()
        omitted = 0
        first_old = None
        last_old = None
        for i, item in enumerate(values):
            data = fields(item)
            key = fingerprint(item)
            if key is None:
                visible.append(item)
                continue
            known_id = "message" in data and type(data.get("id")) is str
            old = (
                data["id"] in self.ids
                if known_id and self.ids
                else key in self.old and seen[key] < self.old[key]
            )
            if old:
                omitted += 1
                seen[key] += 1
                if first_old is None:
                    first_old = i
                last_old = i
            else:
                visible.append(item)
        if (
            omitted >= 64
            and len(self.prefix) < 12
            and last_old - first_old + 1 == omitted
            and seen == self.old
        ):
            self.prefix[id(values)] = (
                first_old,
                last_old + 1,
                values[first_old],
                values[last_old],
            )
        return visible, omitted
