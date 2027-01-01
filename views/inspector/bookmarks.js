import { $, button, el, select, duration } from "./ui.js";
import { pointOf } from "./history.js";
import { eventSnapshot } from "./comparison.js";
import { axis, place } from "./axis.js";

// Keep the source endpoint even for timing-only recordings. A missing sample
// can be annotated but must never be replaced by an adjacent version.
export function snapshotFor(doc, point) {
  const snapshot = eventSnapshot(doc, point);
  if (point) snapshot.point = pointOf(doc.spans[point.id], point.edge);
  return snapshot;
}

const key = (m) => (m ? m.span + ":" + m.edge : "");
const time = (at) => "+" + at / 1000 + " ms";
const label = (m) => m.name + " · " + time(m.at);
const edgeName = (edge) => (edge === "start" ? "开头" : "结尾");

export function setupBookmarks(api, comparison, current, locate, render, notify) {
  const add = $("add-bookmark"),
    rename = $("rename-bookmark"),
    remove = $("delete-bookmark");
  const dialog = $("bookmark-dialog"),
    input = $("bookmark-name"),
    chooser = $("bookmark-chooser");
  let marks = [],
    selected = "",
    base = "",
    editing,
    busy = false,
    revision = 0;
  let lastLayer, lastProjection;
  const byKey = (value) => marks.find((m) => key(m) === value);
  const point = (m) => pointOf(current().spans[m.span], m.edge);

  function describe(m) {
    const s = current().spans[m.span];
    return [
      s.name,
      edgeName(m.edge),
      s.task && "T" + s.task,
      time(m.at),
      m.seq != null && "采样 #" + m.seq,
    ]
      .filter(Boolean)
      .join(" · ");
  }

  function refresh() {
    const chosen = byKey(selected);
    if (!chosen) selected = "";
    rename.hidden = remove.hidden = !chosen;
    rename.disabled = remove.disabled = busy;
    updateAddButton();
    const reference = byKey(base);
    if (!reference) base = "";
    comparison.base = reference ? snapshotFor(current(), point(reference)) : null;
    lastLayer = null;
    project();
  }

  function load(doc, first, requestedAt) {
    if (first) {
      base = selected = "";
      dialog.close();
      chooser.close();
    }
    // A poll started before a successful edit can still resolve afterwards.
    if (first || requestedAt === revision) marks = doc.bookmarks || [];
    reproject();
  }

  // Persisted marks retain wall-clock timestamps. Resolve the same endpoints
  // again after a clock change or an edit returned by the server.
  function reproject() {
    marks = marks.map((m) => ({ ...m, at: point(m).at }));
    refresh();
  }

  function deselect() {
    if (!selected) return;
    selected = "";
    refresh();
  }

  function updateAddButton() {
    const p = comparison.current?.point;
    add.disabled = busy || p?.at == null;
    add.title = add.disabled ? "请先定位到已确定的调用边界" : "在蓝线处添加标记 · " + time(p.at);
  }

  function move() {
    if (selected) deselect();
    else updateAddButton();
  }

  function choose(m) {
    chooser.close();
    if (!byKey(key(m))) return;
    locate(point(m));
    selected = key(m);
    refresh();
    render();
  }

  function edit(m) {
    const existing = byKey(key(m));
    editing = { event: current().info.id, span: m.span, edge: m.edge };
    const s = current().spans[m.span];
    const calls = current().spans.filter((row) => row.name === s.name);
    const number = calls.length > 1 ? " #" + (calls.indexOf(s) + 1) : "";
    $("bookmark-heading").textContent = existing ? "重命名时间标记" : "新建时间标记";
    $("bookmark-source").textContent = describe(m);
    $("bookmark-error").textContent = "";
    input.value = existing?.name ?? s.name + number + " 的" + edgeName(m.edge);
    dialog.showModal();
    input.select();
  }

  async function update(change) {
    if (busy || change.event !== current()?.info.id) return;
    busy = true;
    refresh();
    const submit = $("bookmark-form").querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      const result = await api.apiPost("bookmark", change);
      if (!Array.isArray(result?.bookmarks)) throw new Error("请重新加载插件后再试");
      if (change.event !== current()?.info.id) return;
      revision++;
      marks = result.bookmarks;
      dialog.close();
      selected = change.action === "save" ? key(change) : "";
    } catch (err) {
      const message = "标记未保存 · " + err.message;
      if (dialog.open) $("bookmark-error").textContent = message;
      else notify(message);
    } finally {
      busy = submit.disabled = false;
      if (current()) {
        reproject();
        comparison.alignLinks();
        render();
      }
    }
  }

  add.onclick = () => {
    const p = comparison.current.point;
    edit({ ...p, span: p.id });
  };
  rename.onclick = () => edit(byKey(selected));
  remove.onclick = () => {
    const m = byKey(selected);
    if (m) update({ action: "delete", event: current().info.id, span: m.span, edge: m.edge });
  };
  document.addEventListener("keydown", (e) => {
    if (
      e.key !== "Delete" ||
      !selected ||
      !current() ||
      busy ||
      e.defaultPrevented ||
      e.repeat ||
      e.isComposing ||
      e.ctrlKey ||
      e.metaKey ||
      e.altKey ||
      e.shiftKey ||
      e.target.isContentEditable ||
      document.querySelector("dialog[open]") ||
      e.target.closest("input, select, textarea, [role=textbox]")
    )
      return;
    e.preventDefault();
    remove.click();
  });
  $("bookmark-cancel").onclick = () => dialog.close();
  $("bookmark-form").onsubmit = (e) => {
    e.preventDefault();
    const name = input.value.trim();
    if (!name) {
      $("bookmark-error").textContent = "请输入标记名称";
      return;
    }
    update({ ...editing, action: "save", name });
  };

  function selector(panel) {
    const line = el("div", "object-actions bookmark-select");
    const menu = select(
      [["", "不使用基准"], ...marks.map((m) => [key(m), label(m)])],
      base,
      "比较基准",
      (value) => {
        base = value;
        comparison.objects.cursor();
        refresh();
        render();
      },
    );
    menu.id = "bookmark-base";
    menu.disabled = !marks.length;
    menu.title = base ? describe(byKey(base)) : "先在时间轴上添加标记";
    line.append(el("span", "", "比较基准"), menu);
    const p = comparison.current?.point;
    if (base) {
      const m = byKey(base);
      line.append(button("定位", "link", () => choose(m)));
      if (p?.at != null) {
        const dt = p.at - m.at;
        line.append(
          el("span", "delta-time", "Δt " + (dt < 0 ? "−" : "+") + duration(Math.abs(dt))),
        );
      }
    }
    panel.append(line);
  }

  function list(box, items) {
    for (const m of items) {
      const entry = button("", "bookmark-entry", () => choose(m));
      entry.classList.toggle("chosen", key(m) === selected);
      entry.append(el("strong", "", m.name), el("small", "", describe(m)));
      if (key(m) === base) entry.append(el("span", "base-tag", "基准"));
      box.append(entry);
    }
  }

  function panel(box) {
    if (!marks.length) box.append(el("p", "muted", "移动蓝线，点击「＋标记」保存当前调用边界。"));
    else list(box, marks);
  }

  function project() {
    const layer = $("timeline").querySelector(".bookmark-layer");
    if (!layer) return;
    const projection = [axis.origin, axis.offset, axis.span, axis.width].join("/");
    if (lastLayer === layer && lastProjection === projection) return;
    lastLayer = layer;
    lastProjection = projection;
    const chart = layer.closest(".chart");
    chart.classList.toggle("has-bookmarks", !!marks.length);
    const line = chart.querySelector(".base-line");
    const hover = chart.querySelector(".hover-line");
    hover.hidden = true;
    line.hidden = !base;
    const f = base ? axis.fraction(byKey(base).at) : -1;
    if (base) place(line, f);
    chart.classList.toggle("has-base", !line.hidden);
    if (!line.hidden) chart.style.setProperty("--base-at", f * 100 + "%");
    const groups = [];
    for (const m of marks) {
      const f = axis.fraction(m.at);
      if (f < 0 || f > 1) continue;
      const x = Math.max(10, Math.min(axis.width - 10, f * axis.width));
      const prev = groups.at(-1);
      if (prev && x - prev.x < 22) prev.items.push(m);
      else groups.push({ x, items: [m] });
    }
    layer.replaceChildren();
    for (const { x, items } of groups) {
      const single = items.length === 1;
      const mark = button(single ? "" : String(items.length), "bookmark", (e) => {
        e.stopPropagation();
        if (single) return choose(items[0]);
        $("bookmark-options").replaceChildren();
        list($("bookmark-options"), items);
        chooser.showModal();
      });
      mark.style.left = x + "px";
      mark.classList.toggle("group", !single);
      mark.classList.toggle(
        "baseline",
        items.some((m) => key(m) === base),
      );
      mark.classList.toggle(
        "chosen",
        items.some((m) => key(m) === selected),
      );
      mark.title = single
        ? label(items[0]) + "\n" + describe(items[0])
        : items.length + " 个时间标记";
      mark.setAttribute("aria-label", mark.title);
      mark.onpointerenter = () => place(hover, axis.fraction(items[0].at));
      mark.onpointerleave = () => {
        hover.hidden = true;
      };
      layer.append(mark);
    }
  }
  return { load, move, deselect, selector, panel, project, reproject, revision: () => revision };
}
