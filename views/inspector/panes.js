import { $ } from "./ui.js";

const key = "astrbot.event-inspector.panes.v1";
const minChartWidth = 468,
  minPanelWidth = 320,
  minChartHeight = 97,
  minPanelHeight = 145,
  dividerSize = 7;
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

function preferences() {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? {};
  } catch {
    // Embedded plugin pages can run with browser storage disabled.
    return {};
  }
}

function setRange(handle, min, max, value) {
  const pixels = Math.round(clamp(value, min, max));
  handle.setAttribute("aria-valuemin", min);
  handle.setAttribute("aria-valuemax", max);
  handle.setAttribute("aria-valuenow", pixels);
  handle.setAttribute("aria-valuetext", pixels + " 像素");
  return pixels;
}

// The tree grows to the right, while the details pane grows left or up.
function bindDivider(handle, direction, onResize, save) {
  let drag;
  const vertical = () => handle.getAttribute("aria-orientation") === "vertical";
  const size = () => Number(handle.getAttribute("aria-valuenow"));
  function resize(value) {
    const min = Number(handle.getAttribute("aria-valuemin"));
    const max = Number(handle.getAttribute("aria-valuemax"));
    const requested = Math.round(clamp(value, min, max));
    if (requested !== size()) onResize(requested);
  }
  handle.onpointerdown = (e) => {
    if (e.button !== 0 || drag) return;
    const axis = vertical() ? "clientX" : "clientY";
    drag = { id: e.pointerId, axis, coordinate: e[axis], initial: size() };
    handle.setPointerCapture(e.pointerId);
  };
  handle.onpointermove = (e) => {
    if (drag?.id !== e.pointerId || !handle.hasPointerCapture(e.pointerId)) return;
    resize(drag.initial + direction * (e[drag.axis] - drag.coordinate));
  };
  handle.onlostpointercapture = () => {
    drag = null;
    save();
  };
  handle.onkeydown = (e) => {
    const keys = vertical() ? ["ArrowLeft", "ArrowRight"] : ["ArrowUp", "ArrowDown"];
    const index = keys.indexOf(e.key);
    if (index === -1) return;
    e.preventDefault();
    resize(size() + direction * (index === 0 ? -25 : 25));
    save();
  };
}

export function setupPanes(navigation, resizeTimeline) {
  const trace = $("trace"),
    list = $("event-list"),
    area = $("chart-area"),
    timeline = $("timeline"),
    treeDivider = $("tree-divider"),
    divider = $("divider");
  const toolbar = trace.querySelector(".toolbar");
  const summary = trace.querySelector(".summary");
  const bottom = $("dock-bottom"),
    right = $("dock-right"),
    toggle = $("toggle-details");
  const saved = preferences();
  const split = {
    bottom: Number.isFinite(saved.bottom) ? clamp(saved.bottom, 0, 1) : 0.37,
    right: Number.isFinite(saved.right) ? clamp(saved.right, 0, 1) : 0.38,
  };
  let dock = saved.dock === "right" ? "right" : "bottom";
  let hidden = saved.hidden === true;
  let full = false;
  let treeWidth = Number.isFinite(saved.treeWidth) ? saved.treeWidth : null;

  function save() {
    try {
      localStorage.setItem(
        key,
        JSON.stringify({ ...split, dock, hidden, treeWidth, listHidden: list.hidden }),
      );
    } catch {
      // The controls still work for the lifetime of this page.
    }
  }

  function showList(show) {
    list.hidden = !show;
    const button = $("toggle-list");
    button.setAttribute("aria-expanded", String(show));
    button.title = show ? "收起消息列表" : "展开消息列表";
    button.setAttribute("aria-label", button.title);
    if (show) list.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest" });
  }

  function limits(side) {
    const total = side ? trace.clientWidth : trace.clientHeight;
    // Leave room for the ruler and several rows even after the toolbar wraps.
    const max = side
      ? total - minChartWidth - dividerSize
      : Math.max(
          0,
          total - summary.offsetHeight - toolbar.offsetHeight - minChartHeight - dividerSize,
        );
    return { total, min: Math.min(side ? minPanelWidth : minPanelHeight, max), max };
  }

  function size(side, requested) {
    const { total, min, max } = limits(side);
    if (!total) return;
    const orientation = side ? "right" : "bottom";
    const pixels = setRange(divider, min, max, requested ?? split[orientation] * total);
    if (requested != null) split[orientation] = pixels / total;
    trace.style.setProperty("--detail-size", pixels + "px");
  }

  // On extremely deep trees, scroll the pair instead of merging branches.
  // Reserve space for the fold control, a short name, the axis and scrollbar.
  const minIndent = 5;
  let depth = 0,
    minTreeWidth = 158;
  function setTreeDepth(levels) {
    depth = levels;
    minTreeWidth = Math.max(158, 124 + depth * minIndent);
    timeline.style.minWidth = minTreeWidth + 112 + "px";
  }

  function sizeTree(chart, viewport) {
    // Use roomier guides unless that would take more than half the viewport.
    const min = Math.max(minTreeWidth, Math.min(Math.floor(viewport / 2), 144 + depth * 7));
    const max = Math.max(min, viewport - Math.min(180, Math.ceil(viewport / 3)));
    const preferred = treeWidth ?? Math.min(368, viewport * 0.45);
    const width = setRange(treeDivider, min, max, preferred);
    const indent = clamp((width - 144) / Math.max(1, depth), minIndent, 12);
    if (width >= area.clientWidth + area.scrollLeft) area.scrollLeft = area.scrollWidth;
    chart.style.setProperty("--tree", width + "px");
    chart.style.setProperty("--indent", indent + "px");
    treeDivider.style.left = width - dividerSize + "px";
    return width;
  }

  function layout() {
    if (trace.hidden) return;
    // A narrow window only overrides the current orientation, not the preference.
    const narrow = trace.clientWidth < minChartWidth + minPanelWidth + dividerSize;
    const side = dock === "right" && !narrow;
    const mode = full ? "full" : hidden ? "hidden" : side ? "right" : "bottom";
    trace.dataset.dock = mode;
    right.disabled = narrow;
    right.title = narrow ? "收起消息列表或加宽窗口后可左右排列" : "详情停靠在右侧 · 左右布局";
    bottom.setAttribute("aria-pressed", String(mode === "bottom"));
    right.setAttribute("aria-pressed", String(mode === "right"));
    toggle.setAttribute("aria-expanded", String(!hidden));
    toggle.classList.toggle("side", side && !full);
    toggle.title = hidden ? "展开详情" : "收起详情";
    toggle.setAttribute("aria-label", toggle.title);
    toggle.querySelector("span").textContent = toggle.title;
    divider.setAttribute("aria-orientation", side ? "vertical" : "horizontal");
    divider.setAttribute("aria-label", side ? "调整详情宽度" : "调整详情高度");
    if (!full && !hidden) size(side);
  }

  function maximize(value) {
    if (full === value) return;
    navigation.maximize(value);
    full = value;
    const anchor = full ? $("maximize") : $("out").parentElement;
    anchor.before($("pin").parentElement);
    $("maximize").textContent = full ? "还原面板" : "放大面板";
    layout();
  }

  function showDetails(show, position = dock) {
    maximize(false);
    dock = position;
    hidden = !show;
    layout();
    save();
  }

  $("toggle-list").onclick = () => {
    showList(list.hidden);
    layout();
    save();
  };
  bottom.onclick = () => showDetails(true, "bottom");
  right.onclick = () => showDetails(true, "right");
  toggle.onclick = () => showDetails(hidden);
  $("maximize").onclick = () => maximize(!full);

  bindDivider(divider, -1, (value) => size(trace.dataset.dock === "right", value), save);
  bindDivider(
    treeDivider,
    1,
    (value) => {
      treeWidth = value;
      resizeTimeline();
    },
    save,
  );
  treeDivider.ondblclick = () => {
    treeWidth = null;
    resizeTimeline();
    save();
  };

  showList(saved.listHidden !== true);
  const observer = new ResizeObserver(layout);
  for (const node of [trace, summary, toolbar]) observer.observe(node);
  return {
    layout,
    setTreeDepth,
    sizeTree,
    restore: () => maximize(false),
    reveal: () => {
      if (hidden) showDetails(true);
    },
  };
}
