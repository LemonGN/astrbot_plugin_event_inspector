"""Per-record shared data and the lossless on-disk representation of call pages."""

import hashlib
import json


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


class Pool:
    """Append-only, topologically sorted data nodes. Never references live values.

    Keys beginning with '$' in user mappings are escaped by Reader. $d points to
    shared data, whereas $id/$v always means an object instance at an observation.
    """

    def __init__(self, limit):
        self.records = ["<已达到单事件快照上限>"]
        self.limit = limit
        self.size = 0
        self.index = {}
        self.recent = {}
        self.bases = {}
        self.depths = [0]

    def close(self):
        self.index.clear()
        self.recent.clear()
        self.bases.clear()
        self.depths.clear()

    def put(self, value, oid=None, priority=False, *, on_overflow=None):
        # Compare detached content, never Python identity. Avoid traversing
        # every descendant when most boundaries repeat an existing version.
        signature = hashlib.sha256(encode(value)).digest()
        if signature in self.recent:
            return self.recent[signature]
        # One failed root must not charge for orphaned children.
        start, size = len(self.records), self.size
        added = []
        budget = self.limit if priority else self.limit - min(131072, self.limit // 8)

        def child(v):
            if (type(v) is str and len(v) >= 64) or (
                type(v) is list
                and v
                or type(v) is dict
                and v
                and "$v" not in v
                and ("$state" not in v or "preview" in v)
            ):
                return {"$d": store(v)}
            return v

        def store(v, owner=None):
            if type(v) is dict:
                full = {k: child(x) for k, x in v.items()}
            elif type(v) is list:
                # An append shares all complete blocks, including after a checkpoint.
                if len(v) > 16:
                    full = {
                        "$blocks": [store(v[i : i + 16]) for i in range(0, len(v), 16)]
                    }
                else:
                    full = [child(x) for x in v]
            else:
                full = v
            raw = encode(full)
            key = hashlib.sha256(raw).digest()
            ref = self.index.get(key)
            if ref is None:
                node, depth = full, 0
                if owner in self.bases and type(full) is dict:
                    base, prior = self.bases[owner]
                    if self.depths[base] < 15:
                        patch = {
                            "$base": base,
                            "set": {
                                k: x
                                for k, x in full.items()
                                if k not in prior
                                or type(prior[k]) is not type(x)
                                or prior[k] != x
                            },
                        }
                        removed = [k for k in prior if k not in full]
                        if removed:
                            patch["del"] = removed
                        delta = encode(patch)
                        if len(delta) < len(raw):
                            node, raw, depth = patch, delta, self.depths[base] + 1
                if self.size + len(raw) + 1 > budget:
                    raise OverflowError
                ref = len(self.records)
                self.records.append(node)
                self.depths.append(depth)
                self.size += len(raw) + 1
                self.index[key] = ref
                added.append(key)
            if owner is not None:
                self.bases[owner] = ref, full
            return ref

        try:
            ref = store(value, oid)
            if len(self.recent) >= 4096:
                self.recent.clear()
            self.recent[signature] = ref
            return ref
        except OverflowError:
            del self.records[start:]
            del self.depths[start:]
            self.size = size
            for key in added:
                del self.index[key]
            if on_overflow:
                on_overflow("快照字节", signature)
            return 0


def expand_node(node, get):
    def child(v):
        return get(v["$d"]) if type(v) is dict and "$d" in v else v

    if type(node) is list:
        return [child(v) for v in node]
    if type(node) is not dict:
        return node
    if "$blocks" in node:
        return [x for ref in node["$blocks"] for x in get(ref)]
    if "$base" in node:
        data = get(node["$base"]).copy()
        for k in node.get("del", ()):
            del data[k]
        data.update({k: child(v) for k, v in node["set"].items()})
        return data
    return {k: child(v) for k, v in node.items()}


def expand_pool(records):
    pool = []
    for node in records:
        pool.append(expand_node(node, pool.__getitem__))
    return pool


# Public Span IDs and the event detail API remain compatible with schema 3.
# A page shares equal observation maps. Omitted samples never inherit values.
COMMON = {
    "id",
    "name",
    "file",
    "line",
    "kind",
    "parent",
    "task",
    "start",
    "end",
    "state",
    "active",
    "waits",
    "pauses",
    "outputs",
    "in",
    "out",
}


def pack_page(spans, definitions):
    maps, rows = {}, []

    def sample(s):
        if s is None:
            return None
        if "versions" not in s:
            return s["seq"]
        versions = tuple(s["versions"].items())
        return [s["seq"], maps.setdefault(versions, len(maps))]

    for s in spans:
        fn = (s["name"], s.get("file"), s.get("line"), s["kind"])
        start = s["start"]
        rows.append(
            [
                definitions.setdefault(fn, len(definitions)),
                s["parent"],
                s.get("task"),
                start,
                s["end"] - start,
                s["state"],
                [n - start for pair in s["active"] for n in pair],
                sample(s.get("in")),
                sample(s.get("out")),
                {
                    **{k: v for k, v in s.items() if k not in COMMON},
                    **{k: s[k] for k in ("waits", "pauses", "outputs") if s[k]},
                },
            ]
        )
    return {"maps": list(maps), "rows": rows}


def unpack_page(page, definitions, offset):
    maps = [{str(k): v for k, v in pairs} for pairs in page["maps"]]

    def sample(val):
        return (
            {"seq": val}
            if type(val) is int
            else {"seq": val[0], "versions": maps[val[1]]}
        )

    for i, (
        fn,
        parent,
        task,
        start,
        elapsed,
        state,
        active,
        before,
        after,
        extra,
    ) in enumerate(page["rows"]):
        name, file, line, kind = definitions[fn]
        s = {
            "id": offset + i,
            "name": name,
            "kind": kind,
            "parent": parent,
            "start": start,
            "end": start + elapsed,
            "state": state,
            "active": [
                [start + a, start + b] for a, b in zip(active[::2], active[1::2])
            ],
            "waits": [],
            "pauses": [],
            "outputs": [],
        }
        if file is not None:
            s.update(file=file, line=line)
        if task is not None:
            s["task"] = task
        if before is not None:
            s["in"] = sample(before)
        if after is not None:
            s["out"] = sample(after)
        s.update(extra)
        yield s
