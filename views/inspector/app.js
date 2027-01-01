import { paint, setupWaterfall, costTrack } from "./waterfall.js";
import { setupTaskTrack } from "./task-track.js";
import { eventTracks } from "./agent.js";
import { explorer } from "./objects.js";
import { setupPanes } from "./panes.js";
import { setupSettings } from "./settings.js";
import { pointOf, hydrate } from "./history.js";
import { $, el, button, labels, stamp, duration, relations } from "./ui.js";
import { showDetails, resetDetails, comparing, openTab, viewingDelegation } from "./details.js";
import { setupBookmarks, snapshotFor } from "./bookmarks.js";
import { buildTree, intervals, lengthOf } from "./timeline.js";
import { bindNavigation, bindSpanLabel, gestures } from "./navigation.js";
import { axis, onProject, place, project } from "./axis.js";

const api = window.AstrBotPluginView;
let recording,
  current,
  version,
  selected,
  active,
  mode,
  pending = false,
  requesting = null;
let saved = [],
  running = [],
  loading = 0,
  refreshId = 0,
  pageSize = 60;
let zoom = 1;
const collapsed = new Set();
const timeline = $("timeline");
const comparison = { base: null, current: null, expanded: new Map() };
const objects = explorer(
  () => {
    redrawTree();
  },
  (p, w) => {
    jump(p.id, p.at);
    navigation.locate(p);
    openTab(w.id != null ? "关键对象" : "参数与返回值");
    renderDetails();
    $("panel").querySelector(".property.focused")?.scrollIntoView({ block: "nearest" });
  },
);
comparison.objects = objects;
comparison.alignLinks = () => drawLinks(nodes[nodeId]);
const navigation = bindNavigation(
  timeline,
  (factor, x) => scale(zoom * factor, undefined, x),
  (at, x) => scale(zoom, at, x),
  (point) => {
    const prior = comparison.current?.point;
    comparison.current = snapshotFor(current, point);
    // A change of clock can move the same endpoint without a user gesture.
    if (point && point.id === prior?.id && point.edge === prior.edge) return;
    bookmarks.move();
    comparison.markAgent(null);
    if (comparison.agent) {
      comparison.agent.focus = null;
      if (comparison.agent.follow) comparison.agent.page = null;
    }
    if (comparing(comparison)) renderDetails();
  },
);

// The Dashboard iframe has an opaque origin and cannot use localStorage.
// Apply edits immediately, then send only changed fields in interaction order.
let panes, displayRecord;
const preferences = {};
let writes = Promise.resolve();
function savePreferences(patch) {
  const changed = Object.fromEntries(
    Object.entries(patch).filter(([key, value]) => preferences[key] !== value),
  );
  if (!Object.keys(changed).length) return;
  Object.assign(preferences, changed);
  writes = writes
    .then(() => api.apiPost("preferences", changed))
    .catch((error) => notify("界面偏好保存失败 · " + error.message));
}

function initializeView(saved) {
  Object.assign(preferences, saved);
  panes = setupPanes(navigation, resizeTimeline, preferences, savePreferences);
  displayRecord = setupWaterfall(() => recording, draw, changeClock, preferences, savePreferences);
  $("sort").value = preferences.sort ?? "time";
}

const taskTrack = setupTaskTrack((id, at) => jump(id, at, true));

function showDuration() {
  const { info, clock } = current;
  $("total").textContent = (clock ? "约 " : "") + duration(info.duration);
  $("time-adjustment")?.remove();
  if (clock) {
    const note = el(
      "span",
      "",
      "已扣除快照 " + duration(clock.cost) + " · 实测 " + duration(recording.info.duration),
    );
    note.id = "time-adjustment";
    $("meta").append(note);
  }
}

function changeClock() {
  if (!current) return;
  const previous = current;
  const cursor = comparison.current?.point;
  const px = cursor?.at == null ? -1 : axis.fraction(cursor.at) * axis.width - timeline.scrollLeft;
  const x = px >= 0 && px <= axis.viewport ? px : axis.viewport / 2;
  const center = axis.time((timeline.scrollLeft + x) / axis.width);
  const anchor =
    x === px
      ? recording.spans[cursor.id][cursor.edge]
      : (previous.clock?.original(center) ?? center);
  current = displayRecord();
  if (comparison.marker) {
    const marker = comparison.marker;
    const raw = marker.rawAt ?? previous.clock?.original(marker.at) ?? marker.at;
    comparison.marker = { ...marker, rawAt: raw, at: current.clock?.at(raw) ?? raw };
  }
  showDuration();
  objects.load(current, false);
  bookmarks.reproject();
  redrawTree();
  if (zoom > 1) scale(zoom, current.clock?.at(anchor) ?? anchor, x);
}

function eventMark() {
  const cursor = timeline.querySelector(".time-cursor");
  cursor?.querySelector(".agent-pin")?.remove();
  const selected = comparison.marker;
  if (!cursor || !selected) return;
  const pin = el("i", "agent-pin");
  onProject(pin, () => place(pin, axis.fraction(selected.at)));
  pin.dataset.tag = selected.label + " · +" + duration(selected.at);
  cursor.append(pin);
}
comparison.markAgent = (marker) => {
  comparison.marker = marker;
  eventMark();
};
comparison.agentJump = (id, marker, tab) => {
  jump(id, marker?.at);
  navigation.locate(pointOf(current.spans[id], "start"));
  comparison.markAgent(marker);
  if (marker) comparison.agent.focus = marker.id;
  if (tab) openTab(tab);
  renderDetails();
};

function renderDetails() {
  showDetails(current, nodes[nodeId], jump, comparison);
}

const bookmarks = setupBookmarks(
  api,
  comparison,
  () => current,
  (p) => {
    collapsed.delete(p.id);
    jump(p.id, p.at);
    navigation.locate(p);
  },
  renderDetails,
  notify,
);
comparison.bookmarks = bookmarks;

function notify(message) {
  $("warning").hidden = !message;
  $("warning").textContent = message;
}

function options(id, rows, heading) {
  const box = $(id),
    previous = box.value,
    counts = new Map();
  for (const row of rows) {
    const v = row[id] || "";
    counts.set(v, (counts.get(v) || 0) + 1);
  }
  const choices = [[heading, ""]];
  for (const [key, n] of [...counts].sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]))) {
    const name = key || (id === "group" ? "私聊" : "未知");
    choices.push([name + " (" + n + ")", "=" + key]);
  }
  const signature = JSON.stringify(choices);
  if (box.dataset.signature !== signature) {
    box.replaceChildren(...choices.map(([name, value]) => new Option(name, value)));
    box.dataset.signature = signature;
    box.value = previous;
    if (box.selectedIndex < 0) box.value = "";
  }
  box.title = box.selectedOptions[0].text;
}

function renderList() {
  const events = [...running, ...saved];
  $("count").textContent = events.length;
  options("user", events, "全部用户 ID");
  options("group", events, "全部群组 ID");
  options("platform", events, "全部平台");
  const needle = $("search").value.trim().toLowerCase();
  const flag = $("filter").value;
  const results = events.filter((row) => {
    if (["user", "group", "platform"].some((k) => $(k).value && $(k).value !== "=" + row[k]))
      return false;
    if (flag === "hooks" && !row.hooks?.length) return false;
    if (
      flag &&
      flag !== "hooks" &&
      (["llm", "tools"].includes(flag) ? !row[flag] : row.state !== flag)
    )
      return false;
    return (
      !needle ||
      [
        row.message,
        row.user,
        row.group,
        row.nickname,
        row.session,
        row.trace,
        ...row.handlers,
        ...(row.plugins || []),
        ...(row.hooks || []),
        ...(row.agentNames || []),
        ...(row.resources || []),
      ].some((t) => t.toLowerCase().includes(needle))
    );
  });
  const sort = $("sort").value;
  results.sort((a, b) => b[sort] - a[sort] || b.time - a.time);
  $("matches").textContent = results.length + " 条记录";
  const list = $("events");
  const oldScroll = list.scrollTop;
  const fragment = document.createDocumentFragment();
  for (const row of results.slice(0, pageSize)) {
    const card = button("", "event-card", () => choose(row.id));
    card.dataset.id = row.id;
    const top = el("div", "line");
    top.append(
      el("span", "state " + row.state, labels[row.state]),
      el("time", "", stamp(row.time)),
      el("span", "spacer"),
      el("span", "elapsed", duration(row.duration)),
    );
    if (row.record)
      top.insertBefore(
        el(
          "span",
          "agent-chip",
          {
            worker: "子代理",
            receipt: "追加回执",
            delivery: "投递",
            wakeup: "唤醒",
            handoff: "交接",
          }[row.record],
        ),
        top.children[1],
      );
    const msg = el("strong", "", row.message || "（空消息）");
    const ids = el(
      "div",
      "ids",
      (row.nickname || "用户") +
        " · " +
        (row.user || "未知") +
        (row.group ? "  /  群 " + row.group : "  /  私聊"),
    );
    card.title = msg.textContent + "\n" + ids.textContent;
    card.append(top, msg, ids);
    fragment.append(card);
  }
  if (results.length > pageSize)
    fragment.append(
      button("加载更多", "more", () => {
        pageSize += 60;
        renderList();
      }),
    );
  if (!results.length)
    fragment.append(el("p", "muted", events.length ? "没有符合条件的事件" : "还没有追踪记录"));
  list.replaceChildren(fragment);
  list.scrollTop = oldScroll;
  if (!results.length) {
    loading++;
    recording = current = selected = null;
    $("trace").hidden = true;
    $("empty").hidden = false;
    $("empty-title").textContent = events.length
      ? "没有匹配的事件"
      : active
        ? "正在等待消息"
        : "开始记录消息事件";
    $("empty-hint").textContent = events.length
      ? "试试其他关键词或重置筛选条件。"
      : active
        ? "下一条出队的消息将显示在这里。"
        : "点击右上角「开始追踪」，在这里查看每条消息经过的阶段和耗时。";
  } else if (!results.some((r) => r.id === selected)) {
    choose(results[0].id);
  } else {
    highlight();
    if ((!current || current.info.state === "running") && requesting !== selected)
      loadDetail(selected);
  }
}

function highlight() {
  for (const card of $("events").querySelectorAll(".event-card")) {
    card.setAttribute("aria-current", String(card.dataset.id === selected));
  }
}

let destination;
comparison.records = () => [...running, ...saved];
comparison.openRecord = (key, span) => {
  if (!comparison.records().some((r) => r.id === key)) return notify("关联记录已清理");
  for (const k of filters) $(k).value = "";
  pageSize = Math.max(pageSize, running.length + saved.length);
  choose(key, span);
  renderList();
  $("events").querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest" });
};
function choose(key, span) {
  destination = span;
  if (selected === key && current) return;
  panes.restore();
  selected = key;
  recording = current = null;
  collapsed.clear();
  zoom = 1;
  leftFraction = 0;
  resetDetails();
  $("trace").hidden = true;
  $("empty").hidden = false;
  $("empty-title").textContent = "正在读取事件…";
  $("empty-hint").textContent = "";
  highlight();
  loadDetail(key);
}

async function loadDetail(key) {
  const token = ++loading;
  requesting = key;
  try {
    const revision = bookmarks.revision();
    const raw = await api.apiGet("event/" + key);
    if (token !== loading || selected !== key) return;
    const first = !current;
    recording = hydrate(raw);
    const doc = displayRecord();
    current = doc;
    if (first) {
      nodeId = 0;
      taskTrack.select(null);
      comparison.current = null;
      comparison.agent = null;
      comparison.capabilities = null;
      comparison.showTracks = false;
      comparison.marker = null;
      comparison.expanded.clear();
      navigation.reset();
    }
    bookmarks.load(doc, first, revision);
    const { info } = doc;
    $("trace").hidden = false;
    $("empty").hidden = true;
    $("subject").textContent = info.message || "（空消息）";
    $("subject").title = info.message;
    $("meta").replaceChildren(
      el("span", "state " + info.state, labels[info.state]),
      el("span", "", stamp(info.time)),
      el("span", "", info.platform),
    );
    for (const [key, title] of [
      ["user", "用户 "],
      ["group", "群组 "],
    ]) {
      const filter = button(
        info[key] ? title + info[key] : key === "group" ? "私聊" : "未知用户",
        "link",
        () => {
          $(key).value = "=" + info[key];
          renderList();
        },
      );
      filter.title = "仅查看该" + title.trim();
      $("meta").append(filter);
    }
    if (first) {
      // Automatic jumps and narrow/older records may temporarily override
      // controls. Only explicit user changes update the saved preference.
      $("layout").value = preferences.layout ?? "execution";
      $("level").value = preferences.level ?? "key";
      $("helpers").checked = preferences.helpers ?? false;
      $("functions").checked = preferences.functions ?? false;
    }
    objects.load(doc, first);
    $("functions-toggle").hidden = !info.monitoring || !!doc.policy;
    $("layout").querySelector('[value="tasks"]').disabled = !(info.schema >= 3);
    if (!(info.schema >= 3) && $("layout").value === "tasks") $("layout").value = "execution";
    if (info.schema >= 3) {
      $("meta").append(el("span", "", (info.spanCount ?? doc.spans.length - 1) + " 个区间"));
      if (
        (doc.policy?.scope ||
          (doc.policy?.options.some((k) => ["plugins", "core", "builtin"].includes(k)) ??
            info.mode === "full")) &&
        !info.monitoring
      )
        $("meta").append(el("span", "", "未启用内部函数监控"));
      if (info.phase === "finishing") $("meta").append(el("span", "", "收尾中"));
      if (info.probeErrors) $("meta").append(el("span", "error", "部分监控数据缺失"));
    }
    $("helpers").disabled = !doc.spans.some((s) => s.helper);
    $("legend").classList.toggle("legacy", !(info.schema >= 2));
    $("hint").textContent =
      info.schema >= 3
        ? "折叠后显示同任务执行并集"
        : info.schema === 2
          ? "旧记录 · 任务独立分组"
          : "旧记录 · 执行区间按耗时推算";
    showDuration();
    if (first) panes.layout();
    if (first && destination != null) openTab("子代理");
    redrawTree();
    if (first && destination != null) {
      const target = destination;
      destination = null;
      if (doc.spans[target]) comparison.agentJump(target);
    }
  } catch (e) {
    if (token === loading) {
      $("empty-title").textContent = "读取失败";
      $("empty-hint").textContent = e.message;
      notify(e.message);
    }
  } finally {
    if (token === loading) requesting = null;
  }
}

let nodeId = 0,
  nodes;

function redrawTree(target = nodeId, reveal = false) {
  if (!current) return;
  const layout = $("layout").value;
  nodes = buildTree(
    current,
    $("helpers").checked,
    layout === "logical",
    $("functions").checked,
    layout === "tasks",
    objects.visible(recording),
  );
  const selected = nodes[target].owner;
  if (reveal) {
    for (let n = selected.parent; n; n = n.parent) collapsed.delete(n.span.id);
  }
  if (nodeId !== selected.span.id) resetDetails(null, comparison);
  if (reveal || nodeId !== selected.span.id) taskTrack.select(selected);
  nodeId = selected.span.id;
  draw();
  renderDetails();
}

function jump(id, at, centerTask = false) {
  bookmarks.deselect();
  if (current.policy && nodes[id].hidden) {
    $("level").value = "all";
    $("changed").checked = false;
    $("errors").checked = false;
  }
  if (nodes[id].hidden) {
    if (nodes[id].span.internal) $("functions").checked = true;
    if (nodes[id].span.helper) $("helpers").checked = true;
  }
  panes.restore();
  redrawTree(id, true);
  const row = nodes[id].row;
  if (!row) return;
  const viewport = timeline.clientWidth - row.querySelector(".names").offsetWidth;
  const pinned = timeline.querySelector(".watch-strip") ?? timeline.querySelector(".ruler");
  const top = pinned.getBoundingClientRect().bottom - timeline.getBoundingClientRect().top;
  const offset = row.offsetTop - (timeline.clientHeight + top - row.offsetHeight) / 2;
  // Let the first and last tasks reach the same center as any other task.
  // Add only the missing space, and only for this jump's chart.
  if (centerTask && offset < 0) {
    timeline.querySelector(".row").style.marginTop = -offset + "px";
    drawLinks(nodes[id]);
  } else if (centerTask && offset + timeline.clientHeight > timeline.scrollHeight) {
    timeline.querySelector(".chart").style.minHeight =
      Math.ceil(offset + timeline.clientHeight) + "px";
  }
  timeline.scrollTop = offset;
  const time = at ?? nodes[id].span.start;
  const x = axis.fraction(time) * axis.width;
  if (x < timeline.scrollLeft || x > timeline.scrollLeft + viewport) scale(zoom, time);
  row.querySelector(".label").focus({ preventScroll: true });
}

function pick(id, pause) {
  bookmarks.deselect();
  nodeId = id;
  taskTrack.select(nodes[id]);
  if (comparison.agent && current.agent) {
    const runner = current.agent.runners.find(
      (r) => r.span === id || r.steps.some((s) => s.span === id),
    );
    if (runner) {
      comparison.agent.key = String(runner.span);
      comparison.agent.step = runner.span === id ? null : id;
    }
  }
  for (const row of timeline.querySelectorAll(".row"))
    row.classList.toggle("picked", +row.dataset.id === id);
  resetDetails(pause, comparison);
  renderDetails();
  drawLinks(nodes[id]);
}

function svg(tag, attributes) {
  const elem = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) elem.setAttribute(name, value);
  return elem;
}

function visible(node) {
  while (node && !node.row) node = node.parent;
  return node;
}

// Keep arrows inside the shared time scale. Only show relations for the
// hovered or selected row, pointing to the nearest visible folded ancestor.
function drawLinks(node) {
  const overlay = timeline.querySelector(".relations");
  if (!overlay) return;
  overlay.replaceChildren();
  if (!node?.links.length) return;
  const width = overlay.clientWidth;
  const x = (at) => Math.max(4, Math.min(width - 4, width * axis.fraction(at)));
  const y = (n) => n.row.offsetTop + n.row.offsetHeight / 2;
  for (const { source, target, link } of node.links) {
    const a = visible(source);
    const b = visible(target);
    if (!a || !b || a === b) continue;
    const sx = x(link.at ?? source.end);
    const tx = x(link.received ?? target.span.start);
    const from = y(a),
      to = y(b),
      mid = (from + to) / 2;
    const arrow = from < to ? -6 : 6;
    overlay.append(
      svg("path", { d: `M${sx} ${from} C${sx} ${mid} ${tx} ${mid} ${tx} ${to}` }),
      svg("circle", { cx: sx, cy: from, r: 2.8 }),
      svg("polygon", {
        points: `${tx},${to} ${tx - 4},${to + arrow} ${tx + 4},${to + arrow}`,
      }),
    );
  }
}

let redrawOnRestore = false;
function draw() {
  if (!current || !nodes) return;
  redrawOnRestore = !timeline.clientWidth;
  if (redrawOnRestore) return;
  const scrollTop = timeline.scrollTop;
  const total = Math.max(1, current.info.duration);
  const chart = el("div", "chart");
  const boundaries = [];
  let treeDepth = 0;
  const ruler = el("div", "ruler");
  const col = el("div", "names");
  col.title = gestures;
  const readout = el("output", "time-readout");
  readout.setAttribute("aria-label", "选定时间");
  col.append(el("span", "", "调用"), readout);
  const ticks = el("div", "ticks");
  ticks.title = gestures;
  ruler.append(col, ticks, el("div", "bookmark-layer"));
  chart.append(ruler);
  objects.tracks(chart, total);
  costTrack(current, chart, total);
  taskTrack.render(current, chart);
  const numbers = new Map();
  const counts = new Map();
  for (const node of nodes) {
    node.row = null;
    if (node.hidden && !(current.info.schema >= 3)) continue;
    const s = node.span;
    const number = (counts.get(s.name) || 0) + 1;
    numbers.set(s.id, number);
    counts.set(s.name, number);
  }
  function add(node, prefix, last) {
    const { span: s, children, end } = node;
    const closed = children.length && collapsed.has(s.id);
    const n = numbers.get(s.id);
    const row = el("div", "row" + (s.id === nodeId ? " picked" : ""));
    node.row = row;
    row.dataset.id = s.id;
    row.dataset.kind = s.kind;
    row.dataset.state = s.state;
    if (s.task) row.dataset.task = s.task;
    if (s.helper) row.classList.add("framework");
    if (node.taskRoot) row.classList.add("task-root");
    row.onclick = (e) => {
      // A yield may include a Task suspension. Both refer to the same pause.
      const bar = e.target.closest(".bar");
      if (!bar || closed || !s.pauses.length) return pick(s.id);
      const rect = track.getBoundingClientRect();
      const time = axis.time((e.clientX - rect.left) / rect.width);
      const point = s.pauses.find((p) => p.start <= time && time <= (p.end ?? end));
      pick(s.id, point);
    };
    row.onpointerenter = () => {
      drawLinks(node.links.length ? node : nodes[nodeId]);
      if (node.taskRoot) taskTrack.hover(node.taskRoot.task);
    };
    if (node.taskRoot) row.onpointerleave = () => taskTrack.hover(null);
    const cell = el("div", "names");
    if (s.id) {
      treeDepth = Math.max(treeDepth, prefix.length / 2 + 1);
      cell.append(el("span", "guide", prefix + (last ? "└" : "├")));
    }
    function toggleFold(restoreFocus) {
      if (closed) collapsed.delete(s.id);
      else collapsed.add(s.id);
      draw();
      if (restoreFocus) node.row.querySelector(restoreFocus).focus({ preventScroll: true });
    }
    if (children.length) {
      const toggle = button(closed ? "▸" : "▾", "fold", (event) => {
        event.stopPropagation();
        toggleFold(event.detail === 0 && ".fold");
      });
      toggle.setAttribute("aria-label", (closed ? "展开 " : "收起 ") + s.name);
      toggle.setAttribute("aria-expanded", String(!closed));
      cell.append(toggle);
    } else cell.append(el("span", "leaf"));
    const name = el("div", "call-info");
    cell.append(name);
    if (s.kind === "callback") {
      name.append(el("span", "task", "↪ CB" + s.callback));
    } else if (s.kind === "slice") {
      name.append(el("span", "task", s.task ? "切片 T" + s.task : "切片"));
    } else if (node.taskRoot) {
      const task = el("span", "task", (s.creator ? "↳ T" : "T") + s.task);
      task.title = "Task #" + s.task;
      name.append(task);
    }
    const suffix =
      s.round != null ? " · 第 " + s.round + " 轮" : counts.get(s.name) > 1 ? " #" + n : "";
    const title = (s.kind === "hook" ? "钩子 · " : "") + s.name + suffix;
    const label = el("button", "label", title);
    function focusSpan() {
      navigation.locate(pointOf(s, "start"));
      scale((0.78 * total) / Math.max(1, end - s.start), (s.start + end) / 2);
    }
    bindSpanLabel(
      label,
      () => pick(s.id),
      children.length ? (keyboard) => toggleFold(keyboard && ".label") : null,
      focusSpan,
    );
    if (children.length) label.setAttribute("aria-expanded", String(!closed));
    label.title = [
      title,
      (current.clock ? "扣除后约 " : "总耗时 ") + duration(end - s.start),
      s.task ? "Task #" + s.task : null,
      s.file ? s.file + ":" + s.line : null,
      s.plugin,
      s.hook,
      s.route,
      current.spans[s.yieldOwner]?.name,
      s.yieldIndex != null ? "yield #" + s.yieldIndex : null,
      s.empty ? "无结果" : null,
      children.length ? (closed ? "单击选中并展开" : "单击选中并收起") : null,
      "双击聚焦该段",
    ]
      .filter(Boolean)
      .join(" · ");
    name.append(label);
    objects.decorate(row, name, s);
    if (s.relation === "unresolved") name.append(el("span", "tag", "来源未确定"));
    if (closed && node.descendants)
      name.append(el("span", "tag", "↳ " + node.descendants + " 个任务"));
    if (s.empty || s.hook || s.yieldIndex != null) {
      const tag = el("span", "tag", s.empty ? "空" : s.hook ? "Hook" : "Y" + s.yieldIndex);
      tag.title = label.title;
      name.append(tag);
    }
    if (node.links.length) {
      const badge = button("↗", "link relation-link", (e) => {
        e.stopPropagation();
        panes.reveal();
        pick(s.id);
        $("tabs").firstElementChild.click();
      });
      badge.title =
        "查看关联 · " +
        [...new Set(node.links.map((e) => e.link.label || relations[e.link.kind]))].join(" / ");
      badge.setAttribute("aria-label", badge.title);
      name.append(badge);
    }
    const track = el("div", "track");
    const bar = el("div", "bar");
    // Folding skips the recursion below, not this row's own endpoints.
    boundaries.push({ bar, id: s.id, start: s.start, end });
    const work = paint(current, bar, node, closed);
    track.title =
      title +
      " · " +
      labels[s.state] +
      "\n" +
      duration(s.start) +
      " → " +
      duration(end) +
      (closed ? " · 子树执行 " : " · 本行执行 ") +
      duration(work) +
      "\n双击放大该段 · " +
      gestures;
    if (node.elsewhere.length) bar.title = "该时段在其他 Task 的恢复切片中记录\n" + track.title;
    track.ondblclick = focusSpan;
    track.append(bar);
    if (s.id === 0 && current.info.schema >= 3) {
      bar.classList.add("trace-range");
      for (const [key, title] of [
        ["queued", "入队"],
        ["dequeued", "出队"],
        ["dispatchEnd", "派发结束"],
        ["dispatched", "Pipeline 开始"],
        ["pipelineEnd", "Pipeline 结束"],
      ]) {
        if (s[key] == null) continue;
        const mark = el("i", "trace-mark");
        onProject(mark, () => place(mark, axis.fraction(s[key])));
        mark.title = title + " · +" + duration(s[key]);
        bar.append(mark);
      }
    }
    row.append(cell, track);
    chart.append(row);
    if (!closed)
      children.forEach((c, i) =>
        add(c, prefix + (!s.id ? "" : last ? "  " : "│ "), i === children.length - 1),
      );
  }
  add(nodes[0], "", true);
  chart.append(svg("svg", { class: "relations", "aria-hidden": "true" }));
  const cursor = el("div", "time-cursor");
  cursor.append(el("i", "base-line"), el("i", "hover-line"));
  chart.append(cursor);
  chart.onpointerleave = () => drawLinks(nodes[nodeId]);
  panes.setTreeDepth(treeDepth);
  timeline.replaceChildren(chart);
  if (comparison.showTracks && current.agent) eventTracks(current, comparison, true);
  const left = sizeAxis(chart);
  timeline.scrollTo(left, scrollTop);
  bookmarks.project();
  navigation.update(chart, boundaries, total);
  eventMark();
  drawTicks();
  drawLinks(nodes[nodeId]);
}

// Expanding the viewport can clamp scrollLeft before ResizeObserver runs.
// Keep the left edge in event time, independent of the current pixel width.
let axisViewport = 0,
  leftFraction = 0;
function sizeAxis(chart, base, anchor, x = 0) {
  axisViewport = timeline.clientWidth;
  base ??= panes.sizeTree(chart, axisViewport);
  const total = Math.max(1, current.info.duration);
  anchor ??= axis.time(leftFraction) * (total / axis.total);
  const { origin, offset, span } = axis;
  const left = axis.layout(total, Math.max(100, axisViewport - base), zoom, anchor, x);
  leftFraction = left / axis.width;
  chart.style.width = base + axis.width + "px";
  if (origin !== axis.origin || offset !== axis.offset || span !== axis.span) {
    project(chart);
    chart.querySelector(".ticks").removeAttribute("data-range");
  }
  $("fit").textContent = zoom < 1e9 ? Math.round(zoom * 100) + "%" : zoom.toExponential(3) + "×";
  return left;
}

function drawTicks() {
  const ticks = timeline.querySelector(".ticks");
  if (!current || !ticks || !ticks.clientWidth) return;
  ticks.closest(".chart").style.setProperty("--watch-scroll", timeline.scrollLeft + "px");
  navigation.positionCursor();
  bookmarks.project();
  const width = ticks.clientWidth;
  if (
    timeline.clientWidth === axisViewport &&
    Math.abs(timeline.scrollLeft - leftFraction * width) > 0.5
  )
    leftFraction = timeline.scrollLeft / width;
  const total = axis.total;
  // Only generate visible ticks, even when a microsecond spans many screens.
  const spacing = zoom >= 1e10 ? 170 : zoom >= 1e6 ? 130 : 100;
  const divisions = Math.max(1, Math.floor(width / spacing));
  const step = width / divisions;
  const [unit, suffix] = total >= 1e6 ? [1e6, " s"] : total >= 1000 ? [1000, " ms"] : [1, " μs"];
  // Beyond floating-point precision adjacent tick labels would be identical.
  // Show a single approximate time at the center of the visible window.
  if (axis.span / divisions < Number.EPSILON * total * 4) {
    const center = timeline.scrollLeft + axis.viewport / 2;
    const time = axis.time(center / width) / unit;
    const tick = el("span", "", "≈ " + +time.toPrecision(15) + suffix);
    tick.style.left = center + "px";
    ticks.replaceChildren(tick);
    ticks.closest(".chart").style.setProperty("--grid", 100 / divisions + "%");
    return;
  }
  const first = Math.max(0, Math.floor(timeline.scrollLeft / step) - 1);
  const last = Math.min(divisions, Math.ceil((timeline.scrollLeft + timeline.clientWidth) / step));
  const range = [divisions, first, last].join("-");
  if (ticks.dataset.range === range) return;
  ticks.dataset.range = range;
  ticks.closest(".chart").style.setProperty("--grid", 100 / divisions + "%");
  const precision = Math.max(
    unit === 1 ? 0 : 2,
    Math.ceil(Math.log10((unit * divisions) / axis.span)),
  );
  const fragment = document.createDocumentFragment();
  let previous;
  for (let i = first; i <= last; i++) {
    const time = axis.time(i / divisions);
    const label = time === 0 ? "0" : +(time / unit).toFixed(precision) + suffix;
    if (label === previous) continue;
    previous = label;
    const tick = el("span", "", label);
    tick.style.left = (i * 100) / divisions + "%";
    if (i === 0) tick.className = "start";
    if (i === divisions) tick.className = "end";
    fragment.append(tick);
  }
  ticks.replaceChildren(fragment);
}

function scale(value, center, pointerX) {
  const chart = timeline.querySelector(".chart");
  if (!chart || !current || !Number.isFinite(value)) return;
  const base = chart.querySelector(".names").offsetWidth;
  const x = pointerX ?? (timeline.clientWidth - base) / 2;
  const anchor = center ?? axis.time((timeline.scrollLeft + x) / axis.width);
  zoom = Math.max(1, value);
  timeline.scrollLeft = sizeAxis(chart, base, anchor, x);
  drawTicks();
  drawLinks(nodes[nodeId]);
}

timeline.addEventListener("scroll", () => {
  if (timeline.clientWidth === axisViewport && axis.needsShift(timeline.scrollLeft)) scale(zoom);
  else drawTicks();
});

function sync(result) {
  if (!panes) initializeView(result.preferences);
  const needsRender =
    result.events || running.length || result.running.length || active !== result.enabled;
  active = result.enabled;
  mode = result.mode;
  version = result.version;
  saved = result.events ?? saved;
  running = result.running;
  settings.sync(result);
  $("status").textContent = active
    ? "追踪中"
    : running.length
      ? "已停止 · 等待在途事件结束"
      : "已停止";
  $("status").classList.toggle("live", active);
  $("capture").textContent = active ? "停止追踪" : "开始追踪";
  $("capture").classList.toggle("stop", active);
  $("capture").disabled = $("clear").disabled = false;
  notify(
    [
      result.skipped ? "有 " + result.skipped + " 条事件因容量或存储错误未能保存。" : "",
      result.monitorWarning ? result.monitorWarning + "，已保留业务入口追踪。" : "",
    ]
      .filter(Boolean)
      .join(" "),
  );
  if (needsRender || (selected && !current && !requesting)) renderList();
  if (needsRender && current && current.info.state !== "running" && viewingDelegation())
    renderDetails();
}

async function refresh(action, body) {
  if (pending) return;
  const id = ++refreshId;
  if (action) {
    pending = true;
    $("capture").disabled = $("clear").disabled = $("configure").disabled = true;
  }
  try {
    const result = action
      ? await api.apiPost(action, body)
      : await api.apiGet("state", version ? { version } : {});
    if (id === refreshId) sync(result);
  } catch (e) {
    if (action === "capture" && body.config) throw e;
    if (id === refreshId) {
      const reason =
        action === "capture"
          ? body.enabled
            ? "开始追踪失败"
            : "停止追踪失败"
          : action === "clear"
            ? "清空失败"
            : "读取追踪状态失败";
      notify(reason + " · " + e.message);
    }
  } finally {
    if (action) {
      pending = false;
      $("capture").disabled = $("clear").disabled = $("configure").disabled = false;
    }
  }
}

const settings = setupSettings((preset, config) =>
  refresh("capture", { enabled: active, mode: preset, config }),
);
// Omitting config reuses the saved policy, including custom options and filters.
$("capture").onclick = () => refresh("capture", { enabled: !active, mode });
$("configure").onclick = () => settings.open();
for (const id of ["level", "layout", "helpers", "functions", "sort"]) {
  $(id).addEventListener("change", (event) => {
    const input = event.target;
    savePreferences({ [id]: input.type === "checkbox" ? input.checked : input.value });
  });
}
for (const id of ["level", "changed", "errors"]) $(id).onchange = () => redrawTree();
function findCall(dir) {
  const q = $("find").value.trim().toLowerCase();
  const results = q
    ? current.spans.filter((s) =>
        [s.name, s.plugin, s.hook, s.file].some((v) => v?.toLowerCase().includes(q)),
      )
    : [];
  $("hits").textContent = q ? results.length + " 处" : "";
  if (!dir || !results.length) return;
  const item =
    dir > 0
      ? (results.find((s) => s.id > nodeId) ?? results[0])
      : (results.findLast((s) => s.id < nodeId) ?? results.at(-1));
  jump(item.id, item.start);
  navigation.locate(pointOf(item, "start"));
}
$("find").oninput = () => findCall(0);
$("find").onkeydown = (e) => {
  if (e.key === "Enter") {
    findCall(e.shiftKey ? -1 : 1);
    $("find").focus();
  }
};
$("prev-call").onclick = () => findCall(-1);
$("next-call").onclick = () => findCall(1);
$("clear").onclick = () => $("confirm").showModal();
$("confirm").onclose = () => {
  if ($("confirm").returnValue === "clear") refresh("clear", { confirm: true });
  $("confirm").returnValue = "";
};
const filters = ["user", "group", "platform", "filter", "search"];
for (const k of [...filters, "sort"])
  $(k).oninput = () => {
    pageSize = 60;
    $("events").scrollTop = 0;
    renderList();
  };
$("reset").onclick = () => {
  for (const k of filters) $(k).value = "";
  renderList();
};
$("layout").onchange = () => {
  collapsed.clear();
  redrawTree();
};
$("helpers").onchange = $("functions").onchange = () => redrawTree();
$("expand").onclick = () => {
  collapsed.clear();
  if (current?.policy && $("level").value === "all") {
    $("helpers").checked = true;
    redrawTree();
  } else draw();
};
$("collapse").onclick = () => {
  for (const node of nodes) {
    if (node.span.id && node.children.length) collapsed.add(node.span.id);
  }
  pick(0);
  draw();
};
$("fit").onclick = () => scale(1, 0, 0);
$("in").onclick = () => scale(zoom * 2);
$("out").onclick = () => scale(zoom / 2);
// Resizing a pane changes the scale in pixels, not the rows or the selected
// boundary. Keep the same time window without rebuilding thousands of spans.
function resizeTimeline() {
  if (!current || !nodes || !timeline.clientWidth) return;
  if (redrawOnRestore) return draw();
  const chart = timeline.querySelector(".chart");
  if (!chart) return draw();
  // Avoid accumulating fractional scroll truncation over successive drag events.
  timeline.scrollLeft = Math.round(sizeAxis(chart));
  drawTicks();
  drawLinks(nodes[nodeId]);
}
const timelineObserver = new ResizeObserver(resizeTimeline);
timelineObserver.observe(timeline);
timelineObserver.observe($("chart-area"));
async function poll() {
  if (!document.hidden) await refresh();
  setTimeout(poll, active || running.length ? 1200 : 4000);
}
try {
  await api.ready();
  poll();
} catch (e) {
  notify("请从 AstrBot WebUI 的插件页面打开事件追踪。");
}
