import { $, button, duration, el } from "./ui.js";
import { axis, onProject, place } from "./axis.js";
import { taskRuns } from "./timeline.js";

// A Task may re-enter through several roots. Resolve the root at the
// clicked time, including a snapshot immediately before or after a root.
function closestRoot(roots, time) {
  const distance = (s) => Math.max(s.start - time, time - (s.end ?? Infinity), 0);
  return roots.reduce((a, b) => (distance(b) < distance(a) ? b : a));
}

export function setupTaskTrack(jump) {
  const cache = new WeakMap();
  let selected = null,
    hovered = null,
    lit = null;
  let groups, summary;

  function highlight() {
    if (!groups) return;
    const task = hovered ?? selected;
    if (lit === task) return;
    for (const bar of groups.get(lit)?.bars ?? []) bar.classList.remove("highlight");
    lit = task;
    const group = groups.get(task);
    for (const bar of group?.bars ?? []) bar.classList.add("highlight");
    summary.textContent = group
      ? "T" + task + " · " + group.bars.length + " 段 · " + duration(group.time)
      : groups.size + " 个任务";
    summary.classList.toggle("focused-task", !!group);
  }
  function select(node) {
    selected = node?.taskRoot?.task ?? null;
    highlight();
  }
  function hover(task) {
    hovered = task;
    highlight();
  }
  // The details panel may stay on a span after the track loses focus.
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (e.button === 0 && groups && !e.target.closest(".task-root, .task-run")) select(null);
    },
    true,
  );

  function render(doc, chart) {
    groups = summary = hovered = lit = null;
    if (!$("show-tasks").checked) return;
    if (!cache.has(doc)) cache.set(doc, taskRuns(doc));
    const runs = cache.get(doc);
    let strip = chart.querySelector(".watch-strip");
    if (!strip) {
      strip = el("div", "watch-strip");
      chart.append(strip);
    }
    const row = el("div", "watch-row task-row");
    const name = el("div", "names", "事件循环");
    summary = el("span", "task-summary");
    name.append(summary);
    const track = el("div", "track");
    track.title = "留白表示未观测到本条记录中的任务执行，事件循环可能在处理其他工作";
    groups = new Map();
    let previous;
    for (const { start, end, task, roots } of runs) {
      const bar = button("", "task-run", (e) => {
        e.stopPropagation();
        const box = track.getBoundingClientRect();
        const time = e.detail
          ? Math.max(start, Math.min(end, axis.time((e.clientX - box.left) / box.width)))
          : (start + end) / 2;
        jump(closestRoot(roots, time).id, time);
      });
      bar.dataset.task = task;
      if (previous != null && previous !== task) bar.classList.add("task-switch");
      previous = task;
      bar.append(el("span", "", "T" + task));
      bar.title =
        "T" +
        task +
        " · " +
        closestRoot(roots, (start + end) / 2).name +
        " · +" +
        duration(start) +
        " → +" +
        duration(end) +
        " · " +
        duration(end - start);
      bar.setAttribute("aria-label", "定位 " + bar.title);
      bar.onpointerenter = () => hover(task);
      bar.onpointerleave = () => hover(null);
      bar.onfocus = () => hover(task);
      bar.onblur = () => hover(null);
      onProject(bar, () => place(bar, axis.fraction(start), axis.fraction(end)));
      if (!groups.has(task)) groups.set(task, { bars: [], time: 0 });
      const group = groups.get(task);
      group.bars.push(bar);
      group.time += end - start;
      track.append(bar);
    }
    summary.textContent = groups.size + " 个任务";
    row.append(name, track);
    strip.prepend(row);
    highlight();
  }
  return { render, select, hover };
}
