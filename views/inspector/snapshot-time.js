import { union } from "./timeline.js";

// A single shared clock keeps concurrent tasks and the caller's wait aligned.
// Each union interval collapses to one instant. Endpoints still have their
// original span, edge and sample sequence, even when their times coincide.
export function snapshotClock(doc) {
  if (!doc.snapshotRanges?.length) return null;
  const ranges = union(
    doc.snapshotRanges
      .filter((r) => Number.isFinite(r.start) && Number.isFinite(r.end))
      .map((r) => [r.start, r.end]),
    0,
    doc.info.duration,
  );
  if (!ranges.length) return null;

  let cost = 0;
  const cuts = ranges.map(([start, end]) => {
    const at = start - cost;
    cost += end - start;
    return { start, at, cost };
  });
  function previous(t, key) {
    let lo = 0,
      hi = cuts.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (cuts[mid][key] <= t) lo = mid + 1;
      else hi = mid;
    }
    return cuts[lo - 1];
  }
  return {
    cost,
    at(t) {
      if (t == null) return t;
      const cut = previous(t, "start");
      return cut ? Math.max(cut.at, t - cut.cost) : t;
    },
    // For a viewport anchor, choose the right edge of a collapsed interval.
    original(t) {
      return t + (previous(t, "at")?.cost ?? 0);
    },
  };
}

const spanTimes = [
  "start",
  "end",
  "created",
  "registered",
  "queued",
  "dequeued",
  "routed",
  "dispatched",
  "dispatchEnd",
  "pipelineEnd",
  "requestAt",
];
const eventTimes = [
  "at",
  "put",
  "take",
  "deliver",
  "ack",
  "cancel",
  "exit",
  "output",
  "sinkAt",
  "sinkEnd",
];

// Project only documented trace offsets. In particular, runner step.start/end
// and context.at can be IDs. Never walk arbitrary payloads or the object pool.
export function withoutSnapshots(doc, clock = snapshotClock(doc)) {
  if (!clock) return doc;
  const { at } = clock;
  function project(row, fields) {
    const result = { ...row };
    for (const name of fields) {
      if (Number.isFinite(row[name])) result[name] = at(row[name]);
    }
    return result;
  }
  const points = (rows = []) => rows.map((row) => project(row, ["at"]));
  const ranges = (rows) => rows.map(([a, b]) => [at(a), at(b)]);
  const spans = doc.spans.map((s) => {
    const span = project(s, spanTimes);
    if (s.active) span.active = ranges(s.active);
    if (s.waits) span.waits = ranges(s.waits);
    if (s.pauses) span.pauses = s.pauses.map((p) => project(p, ["start", "end"]));
    if (s.outputs) span.outputs = points(s.outputs);
    if (s.checkpoints) span.checkpoints = points(s.checkpoints);
    if (s.operations)
      span.operations = s.operations.map((op) => ({
        ...project(op, ["start", "end"]),
        outputs: points(op.outputs),
      }));
    return span;
  });
  const view = {
    ...doc,
    spans,
    clock,
    snapshotRanges: [],
    info: { ...doc.info, duration: at(doc.info.duration) },
  };
  if (doc.links) view.links = doc.links.map((link) => project(link, ["at", "received"]));
  if (doc.markers) view.markers = points(doc.markers);
  if (doc.bookmarks) view.bookmarks = points(doc.bookmarks);
  if (doc.agent) {
    const agent = doc.agent;
    view.agent = {
      ...agent,
      turns: agent.turns.map((turn) =>
        project(turn, ["scheduled", "started", "finished", "completed"]),
      ),
      events: agent.events.map((event) => project(event, eventTimes)),
      readers: agent.readers.map((reader) => ({ ...reader, reads: points(reader.reads) })),
    };
  }
  if (doc.capabilities)
    view.capabilities = {
      ...doc.capabilities,
      rows: doc.capabilities.rows.map((row) => project(row, ["acquired", "observed"])),
    };
  return view;
}
