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

export function setupPanes(navigation) {
  const trace = $("trace"),
    list = $("event-list"),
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
  let drag;

  function save() {
    try {
      localStorage.setItem(
        key,
        JSON.stringify({ ...split, dock, hidden, listHidden: list.hidden }),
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
    const pixels = Math.round(clamp(requested ?? split[orientation] * total, min, max));
    if (requested != null) split[orientation] = pixels / total;
    trace.style.setProperty("--detail-size", pixels + "px");
    divider.setAttribute("aria-valuemin", min);
    divider.setAttribute("aria-valuemax", max);
    divider.setAttribute("aria-valuenow", pixels);
    divider.setAttribute("aria-valuetext", pixels + " 像素");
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

  divider.onpointerdown = (e) => {
    if (e.button !== 0 || drag) return;
    const side = trace.dataset.dock === "right";
    const panel = $("details").getBoundingClientRect();
    drag = {
      id: e.pointerId,
      side,
      coordinate: side ? e.clientX : e.clientY,
      initial: side ? panel.width : panel.height,
    };
    divider.setPointerCapture(e.pointerId);
  };
  divider.onpointermove = (e) => {
    if (drag?.id !== e.pointerId || !divider.hasPointerCapture(e.pointerId)) return;
    const { side, initial, coordinate } = drag;
    size(side, initial + coordinate - (side ? e.clientX : e.clientY));
  };
  divider.onlostpointercapture = () => {
    drag = null;
    save();
  };
  divider.onkeydown = (e) => {
    const side = trace.dataset.dock === "right";
    const keys = side ? ["ArrowLeft", "ArrowRight"] : ["ArrowUp", "ArrowDown"];
    const index = keys.indexOf(e.key);
    if (index === -1) return;
    e.preventDefault();
    const current = side ? $("details").offsetWidth : $("details").offsetHeight;
    size(side, current + (index === 0 ? 25 : -25));
    save();
  };

  showList(saved.listHidden !== true);
  const observer = new ResizeObserver(layout);
  for (const node of [trace, summary, toolbar]) observer.observe(node);
  return {
    layout,
    restore: () => maximize(false),
    reveal: () => {
      if (hidden) showDetails(true);
    },
  };
}
