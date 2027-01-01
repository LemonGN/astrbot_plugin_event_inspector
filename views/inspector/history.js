// Every comparison is local to a recording and its immutable version pool.
export const missing = Symbol("missing");
export const gap = Symbol("not sampled");
export const invalid = (v) => v === gap || v?.$state != null || v?.$v === 0;
export const reference = (v) => v?.$id != null && v?.$v != null;
export function unwrap(doc, value) {
  return reference(value) ? (doc.pool[value.$v] ?? gap) : value;
}
export function objectName(doc, id) {
  const item = doc.objects?.[id - 1];
  return item ? item.type + " #" + item.id : "对象 #" + id;
}
export function caption(doc, v) {
  if (v === gap || v === undefined) return "未观测";
  if (v === missing) return "字段缺失";
  if (v === null) return "None";
  if (v?.$state === "已截断" && typeof v.preview === "string") return JSON.stringify(v.preview);
  if (v?.$state)
    return [
      v.$type,
      v.$state,
      v.count && v.count + " 条",
      v.length != null && v.length + " " + v.unit,
      v.preview,
    ]
      .filter(Boolean)
      .join(" · ");
  if (reference(v)) return objectName(doc, v.$id) + (v.$v === 0 ? " · 已截断" : "");
  if (v?.$enum) return v.$enum + "." + v.name;
  if (Array.isArray(v)) return "list (" + v.length + ")";
  if (typeof v === "object") return v.$type ?? "dict (" + Object.keys(v).length + ")";
  return typeof v === "string" ? JSON.stringify(v) : String(v);
}
function child(doc, obj, k) {
  const value = unwrap(doc, obj);
  if (invalid(obj) || invalid(value)) return gap;
  if (value != null && Object.hasOwn(value, k)) return value[k];
  return value?.$partial || (Array.isArray(value) && value.at(-1)?.$state === "已截断")
    ? gap
    : missing;
}
export function pointOf(span, edge) {
  const sample = span[edge === "start" ? "in" : "out"];
  return { id: span.id, edge, at: span[edge], seq: sample?.seq };
}
export function boundaries(doc) {
  return doc.spans
    .flatMap((s) => ["start", "end"].map((edge) => pointOf(s, edge)))
    .filter((p) => p.at != null && p.seq != null)
    .sort((a, b) => a.seq - b.seq);
}
export function valueAt(doc, watch, p) {
  if (!p) return gap;
  const span = doc.spans[p.id],
    edge = p.edge === "start" ? "in" : "out",
    sample = span?.[edge];
  let value;
  if (watch.id != null) {
    const ref = sample?.versions?.[watch.id];
    if (ref == null) return gap;
    value = { $id: watch.id, $v: ref };
  } else {
    if (p.id !== watch.span) return gap;
    const ref =
      watch.kind === "local"
        ? span.locals?.[watch.key]?.[edge]
        : watch.kind === "return"
          ? edge === "out"
            ? span.outputs.find((o) => o.op === "return")?.value
            : null
          : edge === "in"
            ? (span.bound ?? span.args)
            : (span.boundAfter ?? (span.bound == null ? span.argsAfter : null));
    if (ref == null) return gap;
    value = ref === 0 ? { $state: "已截断" } : doc.pool[ref];
  }
  for (const key of watch.path ?? []) value = child(doc, value, key);
  if (watch.length) {
    const data = unwrap(doc, value);
    return Array.isArray(data) || typeof data === "string" ? data.length : gap;
  }
  return value;
}
function container(v) {
  return v != null && typeof v === "object" && !v.$enum && !invalid(v);
}
function same(a, b) {
  return (
    a === b ||
    (reference(a) && a.$id === b?.$id && a.$v === b.$v) ||
    (a?.$enum && a.$enum === b?.$enum && a.name === b.name)
  );
}

// Counts are leaf paths. Replacing an instance is one reference change,
// even if the new instance has the same field values as the previous one.
export function compare(doc, a, b, expand = false, compareValues = true, depth = 0) {
  const left = unwrap(doc, a),
    right = unwrap(doc, b);
  const node = { a, b, children: [], count: 0, change: "" };
  if (depth > 16) return { ...node, unknown: true };
  if (compareValues) {
    if (invalid(a) || invalid(b)) node.unknown = true;
    else if (same(a, b)) {
      if (!expand) return node;
      compareValues = false;
    } else if (a === missing) node.change = "added";
    else if (b === missing) node.change = "removed";
    else if (
      !container(left) ||
      !container(right) ||
      Array.isArray(left) !== Array.isArray(right) ||
      a?.$id !== b?.$id ||
      left?.$type !== right?.$type
    )
      node.change = "edited";
  }
  if (node.change) node.count = 1;
  if (!expand && (node.change || node.unknown)) return node;
  const keys = (v) =>
    container(v) ? Object.keys(v).filter((k) => !["$type", "$partial"].includes(k)) : [];
  const nested = compareValues && !node.change && !node.unknown;
  for (const key of new Set([...keys(right), ...keys(left)])) {
    const c = compare(doc, child(doc, a, key), child(doc, b, key), expand, nested, depth + 1);
    if (expand) node.children.push({ ...c, key });
    if (nested) {
      node.count += c.count;
      if (c.unknown) node.unknown = true;
    }
  }
  if (nested && (left?.$partial || right?.$partial)) node.unknown = true;
  return node;
}
export function deltas(doc, watch) {
  return doc.spans.map((s) => {
    const a = valueAt(doc, watch, pointOf(s, "start")),
      b = valueAt(doc, watch, pointOf(s, "end"));
    const diff = compare(doc, a, b);
    return diff.count || (diff.unknown ? null : 0);
  });
}
export function changes(doc, watch, points = boundaries(doc), includeGaps = false) {
  const result = [];
  let last,
    valid,
    afterGap = false;
  for (const p of points) {
    if (watch.span != null && watch.span !== p.id) continue;
    const value = valueAt(doc, watch, p);
    // A gap ends the bar in the track. In the history list it is not a
    // change, and the next observation cannot identify the writer.
    if (invalid(value)) {
      afterGap = result.length > 0;
      if (!includeGaps || !afterGap) continue;
    }
    if (
      result.length &&
      (same(last, value) ||
        (typeof value === "object" &&
          typeof last === "object" &&
          JSON.stringify(last) === JSON.stringify(value)))
    ) {
      if (!invalid(value)) afterGap = false;
      continue;
    }
    result.push({ ...p, value, previous: valid, afterGap });
    if (!invalid(value)) valid = value;
    last = value;
    afterGap = invalid(value);
  }
  return result;
}
export function pathName(doc, w) {
  const label =
    w.id != null
      ? objectName(doc, w.id)
      : doc.spans[w.span].name +
        " #" +
        w.span +
        " · " +
        (w.key ?? (w.kind === "return" ? "返回值" : "参数"));
  return (
    label +
    (w.path ?? [])
      .map((k) => (/^[\w\u4e00-\u9fff]+$/.test(k) ? "." + k : "[" + JSON.stringify(k) + "]"))
      .join("") +
    (w.length ? " · 长度" : "")
  );
}

// Resolve the shared DAG once. Each node only refers to earlier data. Keep
// instance references intact for the object explorer and field comparisons.
export function hydrate(doc) {
  if (doc.poolCodec !== 1) return doc;
  const pool = [];
  const child = (v) => (v?.$d != null ? pool[v.$d] : v);
  const mapping = (v) => Object.fromEntries(Object.entries(v).map(([k, x]) => [k, child(x)]));
  for (const node of doc.pool) {
    if (node == null || typeof node !== "object") pool.push(node);
    else if (Array.isArray(node)) pool.push(node.map(child));
    else if (node.$blocks) pool.push(node.$blocks.flatMap((r) => pool[r]));
    else if (node.$base != null) {
      const copy = { ...pool[node.$base], ...mapping(node.set) };
      for (const k of node.del ?? []) delete copy[k];
      pool.push(copy);
    } else pool.push(mapping(node));
  }
  const { poolCodec, ...result } = doc;
  return { ...result, pool };
}

export function omission(span) {
  return {
    helper: "辅助函数仅记录调用与耗时",
    excluded: "此函数不在自定义快照范围内",
    discarded: "入口与出口未发现需要保留的变化，临时快照已释放",
    off: "未开启函数或对象快照",
    candidate: "等待函数结束后判定是否保留快照",
    temporary: "临时快照预算不足",
    failed: "对象采样失败",
    incomplete: "追踪结束时函数仍在运行，未保留临时快照",
  }[span?.snapshot];
}
