import { $, el, duration } from "./ui.js";
import { axis, onProject, place } from "./axis.js";
import { intervals, lengthOf } from "./timeline.js";
import { snapshotClock, withoutSnapshots } from "./snapshot-time.js";

const intervalNames = {
  active: "自身执行",
  child: "下级函数调用",
  pause: "yield 暂停 · Task 运行中",
  wait: "Task 挂起",
  waitingChild: "Task 挂起 · 同任务传递",
  overhead: "追踪开销",
  overheadChild: "下级追踪开销",
  unrecorded: "未记录",
};

function intervalTitle(type, a, b) {
  return intervalNames[type] + " " + duration(b - a) + " · +" + duration(a) + " → +" + duration(b);
}

function segments(bar, start, end, blocks) {
  const parts = [];
  for (const [type, ranges] of Object.entries(blocks)) {
    // A streaming turn can yield thousands of short intervals. Paint a
    // single clipped layer in this case to keep zoom and polling cheap.
    if (ranges.length > 96) {
      const layer = el("i", "segment dense " + type);
      parts.push((relative) => {
        const points = [];
        for (const [a, b] of ranges) {
          const x = Math.max(0, relative(a)) * 100,
            y = Math.min(1, relative(b)) * 100;
          if (x < y) points.push(`${x}% 0,${x}% 100%,${y}% 100%,${y}% 0`);
        }
        layer.hidden = !points.length;
        if (points.length) layer.style.clipPath = "polygon(" + points.join(",") + ")";
      });
      layer.title =
        intervalNames[type] + " " + duration(lengthOf(ranges)) + " · " + ranges.length + " 段";
      if (type === "unrecorded") {
        const summary = layer.title;
        layer.onpointermove = (event) => {
          const rect = bar.parentElement.getBoundingClientRect();
          const time = axis.time((event.clientX - rect.left) / rect.width);
          const gap = intervalAt(ranges, time, 0, 1);
          layer.title = gap ? intervalTitle(type, ...gap) : summary;
        };
      }
      bar.append(layer);
      continue;
    }
    for (const [a, b] of ranges) {
      const part = el("i", "segment " + type);
      parts.push((relative) => place(part, relative(a), relative(b)));
      part.title = intervalTitle(type, a, b);
      bar.append(part);
    }
  }
  onProject(bar, () => {
    const a = axis.fraction(start),
      b = axis.fraction(end);
    if (!place(bar, a, b)) return;
    const left = Math.max(0, a);
    const width = Math.min(1, b) - left;
    const relative = (at) => (width ? (axis.fraction(at) - left) / width : 0);
    for (const update of parts) update(relative);
  });
}

function totalCost(doc) {
  return duration(
    doc.info.snapshotUs ?? doc.snapshotRanges.reduce((n, r) => n + r.end - r.start, 0),
  );
}

export function setupWaterfall(current, draw, retime, saved, save) {
  const toggle = $("exclude-snapshots");
  const costs = $("show-costs"),
    tasks = $("show-tasks");
  let exclude = saved.excludeSnapshots ?? true,
    separate = saved.showCosts ?? false,
    showTasks = saved.showTasks ?? true;
  function sync(clock) {
    const doc = current();
    if (!doc) return;
    toggle.disabled = !clock;
    toggle.checked = !!clock && exclude;
    costs.disabled = toggle.checked || !clock;
    costs.checked = !costs.disabled && separate;
    $("track-note").textContent = toggle.checked
      ? "已扣除采集时间。恢复实测时间后可显示此轨道。"
      : "在标尺下方汇总采集时间，保留各行原有的灰色斜纹。";
    $("cost-note").textContent = clock
      ? "实测 " +
        duration(doc.info.duration) +
        "，快照采集 " +
        duration(clock.cost) +
        "，扣除后约 " +
        duration(clock.at(doc.info.duration)) +
        "。"
      : doc.info.snapshotUs
        ? "旧记录只保存了采集总耗时（" +
          totalCost(doc) +
          "），无法定位扣除区间。请使用新采集的记录。"
        : "本条记录没有快照采集区间。";
  }
  costs.onchange = () => {
    separate = costs.checked;
    save({ showCosts: separate });
    draw();
  };
  tasks.onchange = () => {
    showTasks = tasks.checked;
    save({ showTasks });
    draw();
  };
  toggle.onchange = () => {
    exclude = toggle.checked;
    save({ excludeSnapshots: exclude });
    retime();
  };
  $("view-settings").onclick = () => {
    if (!current()) return;
    sync(snapshotClock(current()));
    $("view-dialog").showModal();
  };
  return () => {
    const open = $("view-dialog").open;
    const doc = current();
    tasks.disabled = !doc.spans.some(
      (s) => s.task != null && s.callback == null && s.active?.length,
    );
    tasks.checked = showTasks && !tasks.disabled;
    tasks.title = tasks.disabled ? "本条记录没有 Task 执行明细" : "";
    const clock = (exclude || open) && snapshotClock(doc);
    costs.checked = !!doc.snapshotRanges?.length && !exclude && separate;
    if (open) sync(clock);
    return exclude ? withoutSnapshots(doc, clock) : doc;
  };
}

// An ancestor or folded row can represent a wait recorded on a different
// function in the same Task. Only index the sources on the first hover.
const waitSources = new WeakMap();
function taskWaits(doc, task) {
  if (task == null) return [];
  if (!waitSources.has(doc)) {
    const tasks = new Map();
    for (const span of doc.spans) {
      if (span.task == null || span.callback != null || !span.waits?.length) continue;
      if (!tasks.has(span.task)) tasks.set(span.task, []);
      for (const [start, end] of span.waits)
        tasks.get(span.task).push({ start, end: end ?? doc.info.duration, span });
    }
    for (const list of tasks.values()) list.sort((a, b) => a.start - b.start);
    waitSources.set(doc, tasks);
  }
  return waitSources.get(doc).get(task) ?? [];
}

// Resolve the original interval even when thousands share one CSS layer.
function intervalAt(ranges, time, start = "start", end = "end") {
  let lo = 0,
    hi = ranges.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ranges[mid][end] <= time) lo = mid + 1;
    else hi = mid;
  }
  return ranges[lo]?.[start] <= time ? ranges[lo] : null;
}

function describe(doc, bar) {
  bar.onpointermove = (event) => {
    const part = event.target;
    if (!part.matches(".overhead, .overheadChild, .waitingChild, .wait")) return;
    const track = bar.parentElement.getBoundingClientRect();
    const time = axis.time((event.clientX - track.left) / track.width);
    if (part.matches(".waitingChild, .wait")) {
      const span = doc.spans[bar.closest(".row").dataset.id];
      const paused = span.pauses.some((p) => p.start <= time && time < (p.end ?? Infinity));
      const wait = span.callback == null && intervalAt(taskWaits(doc, span.task), time);
      const detail = wait
        ? "Task 挂起 " +
          duration(wait.end - wait.start) +
          " · +" +
          duration(wait.start) +
          " → +" +
          duration(wait.end)
        : part.dataset.detail;
      part.title = [
        detail,
        wait && wait.span.id !== span.id && "挂起位置 " + wait.span.name,
        wait ? wait.span.waitReason : span.waitReason,
        paused && "同时处于 yield 暂停",
      ]
        .filter(Boolean)
        .join(" · ");
      return;
    }
    const sample = intervalAt(doc.snapshotRanges, time);
    if (!sample) {
      part.title = part.dataset.detail;
      return;
    }
    const { start, end, span, edge, task, callback } = sample;
    part.title = [
      "快照采集 · " + doc.spans[span].name + (edge === "in" ? " 入口" : " 出口"),
      task != null ? "Task #" + task : callback ? "回调 #" + callback : "事件",
      "+" + duration(start) + " → +" + duration(end) + " · " + duration(end - start),
    ].join(" · ");
  };
  for (const part of bar.querySelectorAll(".overhead, .overheadChild, .waitingChild, .wait"))
    part.dataset.detail = part.title;
}

export function paint(doc, bar, node, closed) {
  const blocks = intervals(node, closed);
  segments(bar, node.span.start, node.end, blocks);
  if (
    blocks.overhead?.length ||
    blocks.overheadChild?.length ||
    blocks.wait?.length ||
    blocks.waitingChild?.length
  )
    describe(doc, bar);
  return lengthOf(blocks.active);
}

export function costTrack(doc, chart, total) {
  const samples = doc.snapshotRanges;
  $("cost-legend").hidden = !samples?.length;
  if (!$("show-costs").checked || !samples?.length) return;
  let strip = chart.querySelector(".watch-strip");
  if (!strip) {
    strip = el("div", "watch-strip");
    chart.append(strip);
  }
  const row = el("div", "watch-row cost-row");
  const bar = el("div", "cost-bar");
  const track = el("div", "track");
  segments(bar, 0, total, { overhead: samples.map((r) => [r.start, r.end]) });
  describe(doc, bar);
  track.append(bar);
  row.append(el("div", "names", "追踪开销 · " + totalCost(doc)), track);
  strip.prepend(row);
}
