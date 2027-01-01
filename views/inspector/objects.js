import { $, el, button, select, duration } from "./ui.js";
import { objectGroups } from "./settings.js";
import { axis, onProject, place } from "./axis.js";
import {
  gap,
  omission,
  missing,
  reference,
  invalid,
  unwrap,
  valueAt,
  objectName,
  caption,
  pathName,
  pointOf,
  boundaries,
  changes,
  compare,
  deltas,
} from "./history.js";

function textValue(doc, value) {
  const title = caption(doc, value);
  const type =
    value?.$state === "已截断" && typeof value.preview === "string"
      ? "string"
      : invalid(value) || value == null || value === missing
        ? "none"
        : reference(value) || value?.$type
          ? "instance"
          : value?.$enum
            ? "enum"
            : typeof value;
  if (title.length < 130) return el("span", "value " + type, title);
  const box = el("details", "value " + type);
  box.append(el("summary", "", title.slice(0, 110) + "…"));
  box.ontoggle = () => {
    if (box.open && box.childElementCount === 1) box.append(el("pre", "", title));
  };
  return box;
}
function where(doc, p) {
  return p
    ? "+" + duration(p.at) + " · " + doc.spans[p.id].name + (p.edge === "start" ? " 入口" : " 出口")
    : "未采样";
}
export function explorer(redraw, go) {
  let doc,
    points = [],
    target,
    watches = [],
    delta = [],
    expanded = new Map(),
    view = "cursor",
    only = false,
    empty = false,
    folded = false;
  const refresh = () => {
    delta = target ? deltas(doc, target) : [];
    redraw();
  };
  function focus(w) {
    target = w;
    expanded.clear();
    syncTarget();
    refresh();
  }
  function syncTarget() {
    $("target").value = String(target?.id || "");
    $("path").hidden = !target?.path?.length;
    $("path").textContent = target?.path?.length ? target.path.join(".") + " ×" : "";
    $("changed").disabled = !target;
  }
  $("target").onchange = () => focus({ id: +$("target").value, path: [] });
  $("path").onclick = () => focus({ id: target.id, path: [] });
  $("watch-count").onclick = () => {
    folded = !folded;
    redraw();
  };
  function watch(w) {
    const key = JSON.stringify(w);
    if (!watches.some((item) => JSON.stringify(item) === key)) watches.push(w);
    folded = false;
    if (w.id != null) focus(w);
    else redraw();
  }
  function jump(w, p) {
    if (w.id != null) {
      view = "cursor";
      expanded.clear();
      target = w;
      syncTarget();
      delta = deltas(doc, target);
    }
    go(p, w);
  }
  function load(record, first) {
    doc = record;
    $("level").hidden = !doc.policy;
    $("focus").hidden = !doc.policy;
    if (first) {
      watches = [];
      expanded.clear();
      target = null;
      view = "cursor";
      folded = false;
      only = empty = false;
      $("changed").checked = $("errors").checked = false;
      $("find").value = "";
      $("hits").textContent = "";
    }
    if (!doc.policy) return;
    points = boundaries(doc);
    const options = new Map();
    const labels = new Map(),
      observed = new Set();
    for (const p of points) {
      const edge = doc.spans[p.id][p.edge === "start" ? "in" : "out"];
      for (const [id, ref] of Object.entries(edge?.versions ?? {})) {
        observed.add(+id);
        if (labels.has(id) || doc.objects[+id - 1]?.group !== "skill") continue;
        const name = doc.pool[ref]?.name;
        if (typeof name === "string") labels.set(id, name);
      }
    }
    for (const [title] of [...objectGroups, ["其他对象"]]) {
      const group = el("optgroup");
      group.label = title;
      options.set(title, group);
    }
    // A discarded temporary snapshot can discover an instance without
    // ever publishing a selectable version.
    const selectable = doc.objects.filter((o) => observed.has(o.id));
    for (const o of selectable) {
      const title = objectGroups.find(([, g]) => Object.hasOwn(g, o.group))?.[0] || "其他对象";
      const name = labels.get(String(o.id));
      options
        .get(title)
        .append(new Option(objectName(doc, o.id) + (name ? " · " + name : ""), o.id));
    }
    $("target").replaceChildren(...[...options.values()].filter((g) => g.childElementCount));
    if (!target && selectable.length)
      target = {
        id: selectable.find((o) => o.group === "event")?.id ?? selectable[0].id,
        path: [],
      };
    $("target-label").hidden = $("target").hidden = !target;
    syncTarget();
    delta = target ? deltas(doc, target) : [];
  }
  function visible(measured = doc) {
    if (!doc?.policy) return null;
    const filter = $("changed").checked,
      errors = $("errors").checked,
      level = $("level").value;
    const selected = new Set([0]);
    const evidence = new Set(
      (doc.capabilities?.rows ?? []).filter((r) => r.kind !== "otherFile").map((r) => r.span),
    );
    const creators = new Set(
      (doc.links || []).filter((l) => l.kind === "task").map((l) => l.source),
    );
    // Keep the key-function filter stable when a wait overlaps sampling.
    for (const s of measured.spans) {
      const changed = delta[s.id] > 0,
        failed = ["error", "cancelled", "rejected"].includes(s.state);
      if ((filter && !changed) || (errors && !failed)) continue;
      const key =
        s.keyCall ||
        ["key", "watch", "change", "task", "wait", "yield"].includes(s.snapshot) ||
        changed ||
        failed ||
        creators.has(s.id) ||
        evidence.has(s.id) ||
        s.taskRoot ||
        s.waitReason ||
        s.waits.some(([a, b]) => (b ?? measured.info.duration) - a > 1000);
      if (!filter && !errors && level !== "all" && s.internal && !(level === "key" && key))
        continue;
      if (s.helper && !$("helpers").checked) continue;
      selected.add(s.id);
      if (filter || errors || (level === "key" && key)) {
        let id = s.parent;
        while (id != null && !selected.has(id)) {
          const parent = doc.spans[id];
          if (!parent.helper || $("helpers").checked) selected.add(id);
          id = parent.parent;
        }
      }
    }
    return selected;
  }
  function decorate(row, name, s) {
    if (!doc.policy || !target || s.id === 0) return;
    const count = delta[s.id];
    row.dataset.delta = count == null ? "unknown" : count ? "changed" : "same";
    if (count === 0) return;
    const truncated = [s.in, s.out].some((e) => e?.versions?.[target.id] === 0);
    const reason = omission(s);
    const badge = el(
      "span",
      "delta",
      count == null ? (truncated ? "!" : reason ? "—" : "?") : "Δ " + count,
    );
    badge.title =
      pathName(doc, target) +
      " · " +
      (truncated
        ? "快照预算不足"
        : reason || (count == null ? "缺少可比较的边界" : "入口与出口发生变化"));
    name.append(badge);
  }
  function watchButton(w) {
    const b = button("＋时间轴", "link add-watch", () => watch(w));
    b.title = "添加到时间轴 · " + pathName(doc, w);
    return b;
  }
  function rowTree(box, node, path, depth, filter) {
    if (filter && !node.count) return;
    const data = node.b === missing ? node.a : node.b;
    if (empty && data === null && !node.count) return;
    const item = el("div", "property");
    item.style.paddingLeft = 8 + depth * 17 + "px";
    const key = JSON.stringify(path);
    const chosen = target.path?.length && path.every((k, i) => target.path[i] === k);
    const open = expanded.get(key) ?? (chosen || node.count > 0);
    const name = el("div", "field-name");
    const label = button(node.key, "key", () => focus({ id: target.id, path }));
    const state = { added: "新增", removed: "删除", edited: "修改" }[node.change];
    label.title = (state ? state + " · " : "") + "关注此字段 · 按每次调用的入口和出口高亮";
    if (state) label.setAttribute("aria-label", node.key + " · " + state);
    if (chosen && path.length === target.path.length) item.classList.add("focused");
    if (node.change) item.dataset.change = node.change;
    name.append(label);
    item.append(name);
    const curr = textValue(doc, data);
    if (reference(data)) {
      const ref = button(curr.textContent, "link instance", () =>
        focus({ id: data.$id, path: [] }),
      );
      ref.title = "切换关注对象";
      item.append(ref);
    } else item.append(curr);
    if (node.change === "edited") item.append(el("span", "old", "←"), textValue(doc, node.a));
    if (node.count && !node.change) item.append(el("small", "delta", "Δ " + node.count));
    const w = { id: target.id, path };
    item.append(watchButton(w));
    if (Array.isArray(unwrap(doc, data)))
      item.append(button("＋长度", "link add-watch", () => watch({ ...w, length: true })));
    box.append(item);
    if (!node.children.length) return;
    const children = el("div");
    const toggle = button(open ? "▾" : "▸", "link branch", () => {
      expanded.set(key, children.hidden);
      children.hidden = !children.hidden;
      toggle.textContent = children.hidden ? "▸" : "▾";
      toggle.setAttribute("aria-expanded", String(!children.hidden));
      if (!children.hidden && !children.childNodes.length) fill();
    });
    toggle.setAttribute("aria-label", "展开或折叠 " + node.key);
    toggle.setAttribute("aria-expanded", String(!!open));
    name.prepend(toggle);
    function fill() {
      for (const c of node.children) rowTree(children, c, [...path, c.key], depth + 1, filter);
    }
    children.hidden = !open;
    if (open) fill();
    box.append(children);
  }
  function panel(root, span, comparison, render) {
    if (!target) {
      root.append(el("p", "muted", "本条记录没有采集对象。"));
      return;
    }
    comparison.bookmarks.selector(root);
    const head = el("div", "object-actions");
    const first = points.find((p) => valueAt(doc, target, p) !== gap);
    const cursor = comparison.current?.point;
    const a =
      view === "span" ? pointOf(span, "start") : view === "first" ? first : comparison.base?.point;
    const b = view === "span" ? pointOf(span, "end") : cursor;
    const choices = [
      ["cursor", comparison.base ? "基准 → 当前" : "指针原值"],
      ["span", "本次调用入口 → 出口"],
      ["first", "首次快照 → 当前"],
    ];
    head.append(
      select(choices, view, "对比方式", (v) => {
        view = v;
        expanded.clear();
        render();
      }),
    );
    const co = points.filter((p) => p.at === b?.at);
    if (view !== "span" && co.length > 1)
      head.append(
        select(
          co.map((p) => [p.seq, where(doc, p)]),
          b.seq,
          "同刻边界",
          (seq) =>
            jump(
              target,
              co.find((p) => p.seq === +seq),
            ),
        ),
      );
    if (first) head.append(button("首次可见", "link", () => jump(target, first)));
    if (only && a == null) only = false;
    for (const [text, on, change] of [
      ["仅变化字段", only, (v) => (only = v)],
      ["隐藏空值", empty, (v) => (empty = v)],
    ]) {
      const label = el("label"),
        c = el("input");
      c.type = "checkbox";
      c.checked = on;
      c.disabled = text === "仅变化字段" && !a;
      c.onchange = () => {
        change(c.checked);
        render();
      };
      label.append(c, document.createTextNode(text));
      head.append(label);
    }
    head.append(watchButton(target));
    root.append(head);
    const origin = { id: target.id, path: [] };
    const left = valueAt(doc, origin, a),
      right = valueAt(doc, origin, b);
    const comparing = Boolean(a) && !invalid(left) && !invalid(right);
    const line = el("div", "sources");
    if (a) line.append(el("span", "", "基准 · " + where(doc, a)));
    line.append(el("span", "", "当前 · " + where(doc, b)));
    root.append(line);
    if (invalid(right) || (a && invalid(left))) {
      const why = (p) =>
        !p || p.at == null
          ? "调用尚未结束"
          : valueAt(doc, origin, p)?.$v === 0
            ? "快照池剩余空间不足，未保存该版本"
            : omission(doc.spans[p.id]) ||
              (p.seq == null
                ? "该边界没有采样"
                : first && p.seq < first.seq
                  ? "此时尚未发现该对象"
                  : "此时未观测到该对象");
      root.append(el("p", "muted", invalid(right) ? why(b) : "基准不可比较 · " + why(a)));
      if (invalid(right)) return;
    }
    const diff = compare(doc, comparing ? left : right, right, true, comparing);
    root.append(
      el(
        "div",
        "object-caption",
        objectName(doc, target.id) + " · " + (comparing ? diff.count + " 条路径有变化" : "当前值"),
      ),
    );
    const box = el("div", "single-tree");
    for (const child of diff.children) rowTree(box, child, [child.key], 0, comparing && only);
    if (!box.childNodes.length) box.append(el("p", "muted", "没有符合条件的字段"));
    root.append(box);
  }
  function history(root) {
    const list = [...watches];
    if (target && !list.some((w) => JSON.stringify(w) === JSON.stringify(target)))
      list.push(target);
    if (!list.length) root.append(el("p", "muted", "在参数或局部变量旁点「＋时间轴」开始监视。"));
    for (const w of list) {
      const rows = changes(doc, w, points);
      const title = el("div", "object-actions");
      title.append(el("strong", "", pathName(doc, w)), el("small", "", rows.length + " 个观测点"));
      if (w.id != null)
        title.append(
          button("关注变化行", "link", () => {
            $("changed").checked = true;
            focus(w);
          }),
        );
      root.append(title);
      for (const p of rows) {
        const line = el("div", "observation");
        line.append(
          button(where(doc, p), "link", () => jump(w, p)),
          textValue(doc, p.value),
        );
        if (p.afterGap) line.append(el("small", "muted", "采样间隔后首次观测到变化"));
        if (p.previous !== undefined)
          line.append(el("span", "old", "←"), textValue(doc, p.previous));
        root.append(line);
      }
    }
  }
  function tracks(chart, total) {
    $("watch-count").hidden = !watches.length;
    $("watch-count").textContent = (folded ? "展开" : "收起") + "监视 (" + watches.length + ")";
    if (!watches.length || folded) return;
    const strip = el("div", "watch-strip");
    for (const w of watches) {
      const series = changes(doc, w, points, true);
      const row = el("div", "watch-row"),
        name = el("div", "names"),
        track = el("div", "track");
      const title = button(pathName(doc, w), "link watch-label", () => {
        if (w.id) focus(w);
        else if (series.length) jump(w, series[0]);
      });
      title.title = title.textContent;
      name.append(
        title,
        button("×", "link", () => {
          watches = watches.filter((x) => x !== w);
          redraw();
        }),
      );
      const numbers = series
        .map((p) => p.value)
        .filter((v) => typeof v === "number" || typeof v === "boolean")
        .map(Number);
      const lo = Math.min(...numbers),
        hi = Math.max(...numbers);
      series.forEach((p, i) => {
        if (invalid(p.value)) {
          return;
        }
        const end =
          series[i + 1]?.at ?? (w.span != null ? (doc.spans[w.span].end ?? total) : total);
        const text = caption(doc, p.value);
        const bar = button(text, "sample", (e) => {
          e.stopPropagation();
          jump(w, p);
        });
        bar.title = where(doc, p) + " · " + text;
        onProject(bar, () => place(bar, axis.fraction(p.at), axis.fraction(end), true));
        if (typeof p.value === "number" || typeof p.value === "boolean") {
          const y = typeof p.value === "boolean" ? +p.value : (p.value - lo) / (hi - lo || 1);
          bar.style.bottom = 2 + 8 * y + "px";
        }
        track.append(bar);
      });
      row.append(name, track);
      strip.append(row);
    }
    chart.append(strip);
  }
  return {
    load,
    visible,
    decorate,
    panel,
    history,
    tracks,
    watchButton,
    inspect(id, span, edge) {
      const origin = pointOf(span, edge);
      const w = { id, path: [] };
      const p =
        valueAt(doc, w, origin) !== gap ? origin : points.find((p) => valueAt(doc, w, p) !== gap);
      if (p) jump(w, p);
      else focus(w);
    },
    cursor: () => {
      view = "cursor";
    },
  };
}
