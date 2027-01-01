// Time ranges use offsets in μs. Open ranges stop at this refresh's timestamp.
export function union(ranges, start, end) {
  const merged = [];
  for (const [a, b] of [...ranges].sort(([a], [b]) => a - b)) {
    const left = Math.max(start, a);
    const right = Math.min(end, b ?? end);
    if (left >= right) continue;
    const last = merged.at(-1);
    if (last && left <= last[1]) last[1] = Math.max(last[1], right);
    else merged.push([left, right]);
  }
  return merged;
}

function invert(ranges, start, end) {
  const gaps = [];
  let cursor = start;
  for (const [a, b] of union(ranges, start, end)) {
    if (cursor < a) gaps.push([cursor, a]);
    cursor = b;
  }
  if (cursor < end) gaps.push([cursor, end]);
  return gaps;
}

export const lengthOf = (ranges) => ranges.reduce((sum, [a, b]) => sum + b - a, 0);

// Timing always follows execution, independently of how rows are grouped.
// Only pre-v2 records need to infer self time by subtracting children.
export function buildTree(
  doc,
  helpers,
  logical,
  functions = false,
  tasks = false,
  included = null,
) {
  const graph = doc.info.schema >= 3;
  const roots = new Map();
  const nodes = doc.spans.map((span) => ({
    span,
    end: span.end ?? doc.info.duration,
    hidden: included
      ? !included.has(span.id)
      : Boolean((span.helper && !helpers) || (span.internal && !functions)),
    graph,
    descendants: 0,
    children: [],
    calls: [],
    active: [],
    waits: [],
    pauses: [],
    links: [],
    overhead: [],
    elsewhere: [],
  }));
  // Keep the real task entry above any visible business calls. Pure
  // implementation tasks remain available in the full call view.
  if (graph) {
    for (let i = nodes.length - 1; i > 0; i--) {
      const node = nodes[i];
      const { span: s } = node;
      if (s.taskRoot && node.hasVisible) node.hidden = false;
      if (!node.hidden || node.hasVisible) nodes[s.parent].hasVisible = true;
    }
  }
  for (const node of nodes) {
    const s = node.span;
    if (s.taskRoot) roots.set(s.task, s);
    const parent = nodes[s.parent];
    // A context manager or generator expression may stay suspended for
    // nearly the entire caller. During that yield it has returned control.
    node.occupied =
      graph && s.internal && s.pauses.length
        ? invert(
            s.pauses.map((p) => [p.start, p.end]),
            s.start,
            node.end,
          )
        : [[s.start, node.end]];
    if (parent && sameContext(parent, node)) parent.calls.push(...node.occupied);
    node.owner = node.hidden ? parent.owner : node;
    // A hidden dispatcher may be displayed under a paused generator.
    // Charge it to its actual caller so the generator stays paused.
    const caller = graph && s.caller != null ? nodes[s.caller] : parent;
    node.timingOwner = node.hidden ? (caller?.timingOwner ?? node.owner) : node;
    const trigger = nodes[s.trigger];
    let display = logical && trigger && trigger.span.task === s.task ? trigger : parent;
    if (graph && tasks && (s.taskRoot || s.kind === "callback")) display = nodes[0];
    if (!node.hidden && display) {
      node.parent = display.owner;
      node.parent.children.push(node);
    }
  }
  for (const node of nodes) {
    const { span: s, owner, timingOwner, end, calls } = node;
    const pauses = union(
      s.pauses.map((p) => [p.start, p.end]),
      s.start,
      end,
    );
    const waits = union(s.waits || [], s.start, end);
    const active = s.active
      ? union(s.active, s.start, end)
      : invert([...calls, ...pauses], s.start, end);
    node.costs = {
      total: end - s.start,
      self: lengthOf(active),
      paused: lengthOf(pauses),
      waiting: lengthOf(waits),
      calls: lengthOf(union(calls, s.start, end)),
    };
    // Helpers disappear only from the display. Their own time is charged to
    // the visible caller once, with raw per-function costs left untouched.
    if (sameContext(timingOwner, node)) {
      timingOwner.active.push(...active);
      if (timingOwner === node || !graph) timingOwner.pauses.push(...pauses);
      timingOwner.waits.push(...waits);
    }
    if (s.taskRoot && node.hidden && owner === nodes[0]) {
      const promoted = owner.children.find((n) => n.span.task === s.task);
      if (promoted) node.owner = promoted;
    }
  }
  for (const node of nodes) {
    if (node.hidden) continue;
    const { span: s, end, parent } = node;
    for (const field of ["active", "waits", "pauses"]) {
      node[field] = union(node[field], s.start, end);
    }
    if (s.taskRoot || (parent === nodes[0] && s.task != null))
      node.taskRoot = s.taskRoot ? s : roots.get(s.task) || s;
    node.children.sort((a, b) => a.span.start - b.span.start || a.span.id - b.span.id);
  }
  if (graph) {
    for (let i = nodes.length - 1; i > 0; i--) {
      const n = nodes[i];
      if (n.parent) n.parent.descendants += n.descendants + Number(Boolean(n.span.taskRoot));
    }
  }
  if (graph) {
    // All frames on this Task, including suspended generators outside the
    // current call chain, see the same event-loop suspensions.
    const tasks = new Map();
    for (const { span: s } of nodes) {
      if (s.continuation != null)
        nodes[s.continuation].elsewhere.push([s.start, s.end ?? doc.info.duration]);
      if (s.task == null || s.callback != null || !s.waits?.length) continue;
      if (!tasks.has(s.task)) tasks.set(s.task, []);
      tasks.get(s.task).push(...s.waits);
    }
    for (const [task, ranges] of tasks) tasks.set(task, union(ranges, 0, doc.info.duration));
    for (const node of nodes) {
      const s = node.span;
      node.taskWaits = s.callback == null && s.id ? tasks.get(s.task) || [] : [];
    }
    for (const sample of doc.snapshotRanges || []) {
      const source = nodes[sample.owner];
      const row = source && sameContext(source.timingOwner, source) ? source.timingOwner : nodes[0];
      row.overhead.push([sample.start, sample.end]);
    }
  }
  for (const link of doc.links || []) {
    if (graph && link.kind === "task" && nodes[link.target]?.hidden) continue;
    const source = nodes[link.source]?.owner;
    const target = nodes[link.target]?.owner;
    if (!source || !target || source === target) continue;
    const edge = { link, source, target };
    source.links.push(edge);
    target.links.push(edge);
  }
  return nodes;
}

// V2 placed all tasks at the event root and folded them together.
// V3 carries causal edges across contexts. They never contribute time.
function sameContext(parent, child) {
  if (!parent.graph || parent === child) return true;
  const a = parent.span,
    b = child.span;
  return (
    a.id !== 0 &&
    !b.taskRoot &&
    b.kind !== "callback" &&
    a.task === b.task &&
    a.callback === b.callback
  );
}

// Compute from all descendants, including grandchildren hidden by other
// folds. Never depend on the DOM or the descendant rows' open/closed state.
export function folded(node) {
  const ranges = [];
  function visit(row) {
    ranges.push(...row.active);
    for (const child of row.children) if (sameContext(row, child)) visit(child);
  }
  visit(node);
  return union(ranges, node.span.start, node.end);
}

// Subtract sorted, non-overlapping masks without re-scanning all waits
// for each little call in a large streaming trace.
function subtract(ranges, masks) {
  const result = [];
  let i = 0;
  for (let [a, b] of ranges) {
    while (i < masks.length && masks[i][1] <= a) i++;
    for (let j = i; j < masks.length && masks[j][0] < b; j++) {
      const [left, right] = masks[j];
      if (a < left) result.push([a, left]);
      a = Math.max(a, right);
    }
    if (a < b) result.push([a, b]);
  }
  return result;
}

// Use measured self time from every row, including hidden and folded calls.
// A task's lifetime (or a generator's yield) is not evidence of execution.
export function taskRuns(doc) {
  const total = doc.info.duration;
  const tasks = new Map();
  for (const s of doc.spans) {
    if (!s.id || s.task == null || s.callback != null) continue;
    if (!tasks.has(s.task)) tasks.set(s.task, { work: [], waits: [], roots: [] });
    const group = tasks.get(s.task);
    if (s.taskRoot || s.parent === 0) group.roots.push(s);
    for (const [a, b] of s.active || []) {
      group.work.push([Math.max(a, s.start), Math.min(b ?? total, s.end ?? total)]);
    }
    for (const wait of s.waits || []) group.waits.push(wait);
  }
  // Sampling may start before the entry span or finish after its exit.
  for (const r of doc.snapshotRanges || []) {
    if (r.callback == null) tasks.get(r.task)?.work.push([r.start, r.end]);
  }
  const edges = [];
  for (const [task, { work, waits, roots }] of tasks) {
    if (!roots.length) continue;
    roots.sort((a, b) => a.start - b.start);
    for (const [start, end] of subtract(union(work, 0, total), union(waits, 0, total))) {
      edges.push({ at: start, task, enter: true }, { at: end, task, enter: false });
    }
  }
  // Incomplete traces can leave overlapping open intervals. Only attribute
  // a time slice when exactly one task is known to be executing.
  edges.sort((a, b) => a.at - b.at);
  const active = new Set(),
    runs = [];
  let start = 0;
  for (const { at, task, enter } of edges) {
    if (at > start && active.size === 1) {
      const id = active.values().next().value;
      runs.push({ start, end: at, task: id, roots: tasks.get(id).roots });
    }
    if (enter) active.add(task);
    else active.delete(task);
    start = at;
  }
  return runs;
}

function slice(ranges, start, end) {
  let lo = 0,
    hi = ranges.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ranges[mid][1] <= start) lo = mid + 1;
    else hi = mid;
  }
  const result = [];
  for (let i = lo; i < ranges.length && ranges[i][0] < end; i++)
    result.push([Math.max(start, ranges[i][0]), Math.min(end, ranges[i][1])]);
  return result;
}

export function intervals(node, closed) {
  const { span, end, waits, pauses, children } = node;
  const merge = (ranges) => union(ranges, span.start, end);
  if (!node.graph) {
    const child = merge(children.flatMap((n) => n.occupied));
    const blocks = closed
      ? { active: folded(node) }
      : { child, wait: waits, pause: pauses, active: node.active };
    // Legacy folds hide known waits and yields. They are not recording gaps.
    if (span.id) {
      const gaps = invert([...node.active, ...child, ...waits, ...pauses], span.start, end);
      if (gaps.length) blocks.unrecorded = gaps;
    }
    return blocks;
  }

  // Display ancestry may contain a yield/consumer relation. Paint only
  // measured work, never the entire lifetime of an unfinished descendant.
  const work = [],
    costs = [],
    suspended = [],
    yielded = [];
  function collect(row) {
    for (const child of row.children) {
      if (!sameContext(row, child)) continue;
      work.push(...child.active);
      costs.push(...child.overhead);
      if (closed) {
        suspended.push(...child.waits);
        yielded.push(...child.pauses);
      }
      collect(child);
    }
  }
  collect(node);
  const wait = closed ? merge([...waits, ...suspended]) : waits;
  const task = slice(node.taskWaits, span.start, end);
  const elsewhere = merge(node.elsewhere);
  const waitingChild = subtract(task, merge([...wait, ...elsewhere]));
  const blocked = merge([...task, ...wait, ...elsewhere]);
  const overhead = subtract(merge(closed ? [...node.overhead, ...costs] : node.overhead), blocked);
  const unavailable = merge([...blocked, ...overhead]);
  const active = closed
    ? subtract(merge([...node.active, ...work]), unavailable)
    : subtract(node.active, merge([...unavailable, ...pauses]));
  const pause = subtract(
    closed ? merge([...pauses, ...yielded]) : pauses,
    merge([...unavailable, ...active]),
  );
  const mask = merge([...unavailable, ...active, ...pause]);
  const overheadChild = closed ? [] : subtract(merge(costs), mask);
  const child = closed ? [] : subtract(merge(work), merge([...mask, ...overheadChild]));
  // The event root is a time envelope. On function rows, exclude all known
  // states, including continuations recorded on another Task (in mask).
  const unrecorded = span.id ? invert([...mask, ...overheadChild, ...child], span.start, end) : [];
  return { child, overheadChild, pause, waitingChild, wait, active, overhead, unrecorded };
}
