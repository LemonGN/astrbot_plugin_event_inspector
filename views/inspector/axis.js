// Keep native scrolling, but never ask the browser to lay out an event billions
// of pixels wide. At high zoom the same scroll surface covers a shorter interval.
const surfaceWidth = 2 ** 21;
const clamp = (n, max = 1) => Math.max(0, Math.min(max, n));

export class TimeAxis {
  total = 1;
  origin = 0;
  offset = 0;
  span = 1;
  width = 1;

  // Store the anchor itself to avoid subtracting two huge pixel positions.
  fraction(time) {
    return this.offset + (time - this.origin) / this.span;
  }

  time(fraction) {
    return this.origin + (fraction - this.offset) * this.span;
  }

  layout(total, viewport, zoom, anchor, x) {
    const pixels = Math.round(viewport * zoom);
    this.width = Math.min(surfaceWidth, pixels);
    this.total = total;
    this.viewport = viewport;
    if (pixels <= surfaceWidth) {
      this.origin = this.offset = 0;
      this.span = total;
    } else {
      this.span = (total / zoom) * (this.width / viewport);
      this.origin = anchor;
      // Pick an integer scroll origin even when the viewport has odd width.
      this.offset = (Math.round((this.width - viewport) / 2) + x) / this.width;
      if (this.fraction(0) >= 0) {
        this.origin = this.offset = 0;
      } else if (this.fraction(total) <= 1) {
        this.origin = total;
        this.offset = 1;
      }
    }
    return clamp(this.fraction(anchor) * this.width - x, this.width - viewport);
  }

  needsShift(left) {
    if (this.span === this.total) return false;
    return (
      (left < this.width / 8 && this.fraction(0) < 0) ||
      (left + this.viewport > (this.width * 7) / 8 && this.fraction(this.total) > 1)
    );
  }
}

// The waterfall, field watches and agent events all use the same projection.
// Reposition only when its time bounds change, never on ordinary scrolling.
export const axis = new TimeAxis();
const positions = new WeakMap();
export function onProject(element, update) {
  positions.set(element, update);
  element.classList.add("timed");
  update();
}

export function project(chart) {
  for (const element of chart.querySelectorAll(".timed")) positions.get(element)();
}

// Clip both ends before converting to CSS. This also works for segments
// inside a bar whose true start or end lies outside the rendered interval.
export function place(element, start, end, sample = false) {
  const hidden = start > 1 || (end ?? start) < 0;
  if (element.hidden !== hidden) element.hidden = hidden;
  if (hidden) return false;
  const left = clamp(start) * 100 + "%";
  element.style.left = sample ? "min(calc(100% - 5px)," + left + ")" : left;
  if (end != null) element.style.width = (clamp(end) - clamp(start)) * 100 + "%";
  return true;
}
