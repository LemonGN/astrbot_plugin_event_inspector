import { axis } from "./axis.js";

export const gestures =
  "左侧滚轮上下滚动 · 右侧滚轮缩放时间轴 · Shift + 滚轮横移 · 中键拖动视图\n拖出左右边缘自动滚动 · ← → 跳到上一个或下一个起止点，含折叠行自身";

function boundary(row, edge) {
  return { id: row.id, edge, at: row[edge] };
}

// A fold replaces the label in the DOM. Keep it alive for the second click
// while selecting immediately. Keyboard activation doesn't need a delay.
export function bindSpanLabel(label, select, fold, focus) {
  let timer;
  label.onclick = (event) => {
    event.stopPropagation();
    clearTimeout(timer);
    if (event.detail > 1) return;
    select();
    if (!fold) return;
    if (!event.detail) return fold(true);
    timer = setTimeout(() => {
      if (label.isConnected && label.closest(".row.picked")) fold(false);
    }, 320);
  };
  label.ondblclick = () => {
    clearTimeout(timer);
    focus();
  };
}

// Points are in event time, independent of zoom or the CSS minimum bar width.
function nearestBoundary(points, time, direction = 0, preferred) {
  let best = null;
  let distance = Infinity;
  for (const point of points) {
    if (direction && (point.at - time) * direction <= 0) continue;
    const delta = Math.abs(point.at - time);
    if (
      delta < distance ||
      (delta === distance &&
        (point.at < best.at || (point.at === best.at && point.id === preferred)))
    ) {
      best = point;
      distance = delta;
    }
  }
  return best;
}

export function bindNavigation(view, zoomBy, panTo, onChange) {
  let chart, rows, total, ticks, readout, drag;
  let selected, treePoints;
  let maximized = false,
    revealOnRestore = false;
  let resetScroll = false;

  function mark(point) {
    const changed =
      point?.id !== selected?.id || point?.edge !== selected?.edge || point?.at !== selected?.at;
    selected = point;
    positionCursor();
    if (changed) onChange(point);
  }

  // The virtual time surface can be much wider than the visible waterfall.
  // During edge scrolling preview the time at the edge, without fabricating
  // a snapshot. Only a real span boundary is committed on release.
  function positionCursor() {
    if (!chart) return;
    const left = view.scrollLeft;
    const width = axis.viewport;
    const edge = drag?.edge;
    const x = edge
      ? left + (edge < 0 ? 0 : drag.width)
      : axis.fraction(selected?.at ?? 0) * axis.width;
    const visible = !!(edge || selected) && x >= left && x <= left + width;
    chart.classList.toggle("marked", visible);
    if (visible) {
      const center = edge ? x - edge : x;
      chart.style.setProperty("--at", (center / axis.width) * 100 + "%");
    }
    const at = edge ? Math.round(axis.time(x / axis.width)) : selected?.at;
    readout.hidden = at == null;
    if (at == null) return;
    const value = "+" + at / 1000 + " ms";
    if (readout.value !== value) {
      readout.value = value;
      readout.title = "距事件开始 " + at + " μs · ← → 切换时间点";
    }
  }

  function reveal(point, vertical = false) {
    if (!point || !view.clientWidth) return;
    const x = axis.fraction(point.at) * axis.width - view.scrollLeft;
    if (x < 0) panTo(point.at, 16);
    else if (x > axis.viewport) panTo(point.at, axis.viewport - 16);
    if (!vertical) return;
    const row = rows.find((r) => r.id === point.id);
    if (!row) return;
    const rect = row.bar.closest(".row").getBoundingClientRect();
    const top = (chart.querySelector(".watch-strip") ?? ticks).getBoundingClientRect().bottom;
    const bottom = view.getBoundingClientRect().top + view.clientHeight;
    if (rect.top < top) view.scrollTop -= top - rect.top;
    else if (rect.bottom > bottom) view.scrollTop += rect.bottom - bottom;
  }

  // Only collect on a new gesture. A running event can replace the entire
  // chart while dragging, so never reuse screen coordinates across redraws.
  function visiblePoints(ruler, includeOffscreen = false) {
    const box = view.getBoundingClientRect();
    const edgeY =
      chart.querySelector(".watch-strip")?.getBoundingClientRect().bottom ?? ruler.bottom;
    const bottom = box.top + view.clientHeight;
    const left = chart.querySelector(".names").getBoundingClientRect().right;
    const right = Math.min(
      box.left + view.clientWidth,
      view.parentElement.getBoundingClientRect().right,
    );
    const points = [];
    for (const row of rows) {
      if (!includeOffscreen && row.bar.hidden) continue;
      const rect = (includeOffscreen ? row.bar.parentElement : row.bar).getBoundingClientRect();
      if (rect.top >= bottom) break;
      if (rect.bottom <= edgeY) continue;
      for (const edge of ["start", "end"]) {
        const x = ruler.left + axis.fraction(row[edge]) * ruler.width;
        if (includeOffscreen || (left <= x && x <= right)) points.push(boundary(row, edge));
      }
    }
    return points;
  }

  function seek(clientX) {
    const ruler = ticks.getBoundingClientRect();
    if (!ruler.width) return;
    const points = drag ? (drag.points ??= visiblePoints(ruler)) : visiblePoints(ruler);
    const point = nearestBoundary(points, axis.time((clientX - ruler.left) / ruler.width));
    if (point && point.at !== selected?.at) mark(point);
  }

  function scrollEdge(now) {
    if (!drag?.edge) return;
    const elapsed = Math.max(0, Math.min(50, now - drag.last));
    drag.last = now;
    view.scrollLeft += drag.speed * elapsed;
    positionCursor();
    const atEnd =
      drag.edge < 0
        ? view.scrollLeft === 0 && axis.fraction(0) >= 0
        : view.scrollLeft + axis.viewport >= axis.width && axis.fraction(total) <= 1;
    if (atEnd) {
      drag.frame = null;
      return;
    }
    drag.frame = requestAnimationFrame(scrollEdge);
  }

  function moveCursor(clientX) {
    const left = chart.querySelector(".names").getBoundingClientRect().right;
    const right = Math.min(left + axis.viewport, view.parentElement.getBoundingClientRect().right);
    const outside = clientX - Math.max(left, Math.min(right, clientX));
    if (outside) {
      drag.edge = Math.sign(outside);
      drag.width = right - left;
      drag.speed = drag.edge * Math.min(1.2, 0.15 + Math.abs(outside) / 100);
      if (drag.frame == null) {
        drag.last = performance.now();
        drag.frame = requestAnimationFrame(scrollEdge);
      }
      positionCursor();
      return;
    }
    if (drag.edge) {
      cancelAnimationFrame(drag.frame);
      drag.frame = drag.edge = null;
      positionCursor();
    }
    seek(clientX);
  }

  function wheel(e) {
    if (!chart) return;
    if (e.ctrlKey) {
      e.preventDefault();
      return;
    }
    // Let the shared scroll container handle vertical scrolling over the tree.
    if (!e.shiftKey && (!e.deltaY || !onAxis(e))) return;
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? view.clientWidth : 1;
    if (e.shiftKey) {
      // Some browsers already map Shift + wheel to deltaX.
      view.scrollLeft += (e.deltaY || e.deltaX) * unit;
    } else {
      const left = chart.querySelector(".names").getBoundingClientRect().right;
      const delta = Math.max(-400, Math.min(400, e.deltaY * unit));
      zoomBy(2 ** (-delta / 400), Math.max(0, e.clientX - left));
    }
    if (drag) drag.points = null;
  }
  view.addEventListener("wheel", wheel, { passive: false });
  view.addEventListener("scroll", () => {
    if (drag) drag.points = null;
  });

  function onAxis(e) {
    return (
      e.target.closest(".chart") &&
      !e.target.closest(".names, .bookmark") &&
      e.clientX >= chart.querySelector(".names").getBoundingClientRect().right
    );
  }

  view.addEventListener("pointerdown", (e) => {
    if (drag || !chart || e.pointerType === "touch") return;
    const pan = e.button === 1;
    if (!pan && (e.button !== 0 || !onAxis(e))) return;
    drag = {
      id: e.pointerId,
      pan,
      x: e.clientX,
      y: e.clientY,
      start: axis.time(view.scrollLeft / axis.width),
      top: view.scrollTop,
    };
    if (pan) {
      e.preventDefault();
      view.classList.add("panning");
      view.setPointerCapture(e.pointerId);
    } else e.target.setPointerCapture(e.pointerId);
  });
  view.addEventListener("auxclick", (e) => {
    if (e.button === 1) e.preventDefault();
  });
  view.addEventListener("pointermove", (e) => {
    if (drag?.id !== e.pointerId) return;
    const dx = e.clientX - drag.x;
    const dy = e.clientY - drag.y;
    if (drag.pan) {
      view.scrollTo(axis.fraction(drag.start) * axis.width - dx, drag.top - dy);
      return;
    }
    // Leave ordinary clicks on the row (including yield snapshots). Once a
    // drag starts, capture on the stable viewport so no row receives a click.
    if (!drag.moved) {
      if (Math.abs(dx) < 3) return;
      drag.moved = true;
      view.setPointerCapture(e.pointerId);
      view.classList.add("seeking");
    }
    moveCursor(e.clientX);
  });
  function stop(commit = false) {
    if (!drag) return;
    const { edge, frame, width } = drag;
    if (frame != null) cancelAnimationFrame(frame);
    drag = null;
    view.classList.remove("panning", "seeking");
    if (!edge) return;
    if (commit) {
      const at = axis.time((view.scrollLeft + (edge < 0 ? 0 : width)) / axis.width);
      const point = nearestBoundary(visiblePoints(ticks.getBoundingClientRect(), true), at);
      if (point) {
        mark(point);
        reveal(point);
        return;
      }
    }
    positionCursor();
  }
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    view.addEventListener(type, (e) => {
      if (drag?.id !== e.pointerId) return;
      if (type === "lostpointercapture" && view.hasPointerCapture(e.pointerId)) return;
      stop(type === "pointerup");
    });
  }
  window.addEventListener("blur", () => stop());
  view.addEventListener("click", (e) => {
    if (e.button !== 0 || !onAxis(e)) return;
    const bar = e.target.closest(".bar");
    if (!bar) return seek(e.clientX);
    const row = rows.find((item) => item.bar === bar);
    if (!row) return;
    // An explicit click refers to that exact call, even with coincident
    // timestamps or when only part of a zoomed bar is in view.
    const point = boundary(row, "start");
    mark(point);
    reveal(point);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    if (
      e.defaultPrevented ||
      e.isComposing ||
      e.ctrlKey ||
      e.altKey ||
      e.metaKey ||
      e.shiftKey ||
      !chart ||
      view.closest("[hidden]") ||
      (!view.clientWidth && !maximized) ||
      drag ||
      e.target.isContentEditable ||
      e.target.closest("input:not([type=checkbox]), select, textarea, dialog, [role=textbox]")
    )
      return;
    e.preventDefault();
    const direction = e.key === "ArrowRight" ? 1 : -1;
    const at = selected?.at ?? (direction > 0 ? -1 : total + 1);
    // Rows already exclude filtered nodes and hidden descendants. Don't use
    // DOM visibility here: the next point can lie beyond the virtual surface.
    treePoints ??= rows.flatMap((row) => [boundary(row, "start"), boundary(row, "end")]);
    const point = nearestBoundary(
      treePoints,
      at,
      direction,
      Number(chart.querySelector(".row.picked")?.dataset.id),
    );
    if (point) {
      mark(point);
      if (maximized) revealOnRestore = true;
      else reveal(point, true);
    }
  });

  return {
    positionCursor,
    locate(point) {
      if (chart && rows.some((r) => r.id === point.id)) mark(point);
    },
    maximize(large) {
      maximized = large;
      if (!large && revealOnRestore) {
        revealOnRestore = false;
        requestAnimationFrame(() => reveal(selected, true));
      }
    },
    reset() {
      stop();
      selected = null;
      maximized = revealOnRestore = false;
      resetScroll = true;
    },
    update(element, boundaries, duration) {
      chart = element;
      rows = boundaries;
      treePoints = null;
      total = duration;
      ticks = chart.querySelector(".ticks");
      readout = chart.querySelector(".time-readout");
      if (resetScroll) view.scrollTo(0, 0);
      resetScroll = false;
      if (drag) drag.points = null;
      // Panning keeps the selected event time. Re-snap only if the endpoint
      // vanished after a fold, a layout change or a live refresh.
      const row = selected && rows.find((r) => r.id === selected.id);
      if (row) {
        mark(boundary(row, selected.edge));
      } else {
        mark(nearestBoundary(visiblePoints(ticks.getBoundingClientRect()), selected?.at ?? 0));
      }
    },
  };
}
