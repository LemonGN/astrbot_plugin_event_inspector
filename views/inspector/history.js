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
  if (v?.$state) return [v.$type, v.$state, v.preview].filter(Boolean).join(" · ");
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
export function changes(doc, watch, points = boundaries(doc)) {
  const result = [];
  let last, valid;
  for (const p of points) {
    if (watch.span != null && watch.span !== p.id) continue;
    const value = valueAt(doc, watch, p);
    if (!result.length && value === gap) continue;
    if (
      result.length &&
      (same(last, value) ||
        (typeof value === "object" &&
          typeof last === "object" &&
          JSON.stringify(last) === JSON.stringify(value)))
    )
      continue;
    result.push({ ...p, value, previous: valid });
    if (!invalid(value)) valid = value;
    last = value;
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
