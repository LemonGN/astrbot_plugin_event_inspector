// Join by instance and event identity. Reader positions never remove journal entries.
export function groups(agent) {
  const out = [];
  for (const [i, turn] of agent.turns.entries()) {
    const runners = agent.runners.filter((r) => r.turn === turn.id);
    for (const runner of runners.length ? runners : [null]) {
      out.push({
        turn,
        runner,
        key: runner?.span ?? turn.id,
        title:
          `Session ${turn.session?.slice(0, 8) ?? "?"} · Turn ${i + 1}` +
          (runner ? ` · Runner #${runner.span}` : ""),
      });
    }
  }
  for (const runner of agent.runners.filter((r) => !r.turn))
    out.push({
      runner,
      key: runner.span,
      title: `直接调用 · ${runner.standalone ? "Step" : "Runner"} #${runner.span}`,
    });
  return out;
}

export const reached = (time, t) => time != null && time <= t;
export function delivery(row, t) {
  if (row.lane === "E") return "published";
  if (row.route !== "queue") return row.route;
  for (const [key, state] of [
    ["ack", "ack"],
    ["cancel", "cancel"],
    ["take", "pending"],
    ["put", "queued"],
  ])
    if (reached(row[key], t)) return state;
  return "emitting";
}
export function sinkStatus(row, t) {
  if (row.sinkState === "absent") return "absent";
  if (reached(row.sinkEnd, t)) return row.sinkState;
  return reached(row.sinkAt, t) ? "running" : "unknown";
}
export function asOf(doc, group, t) {
  const { turn, runner } = group;
  const events = doc.agent.events.filter(
    (r) =>
      reached(r.at, t) &&
      (r.lane === "E" ? !!turn && r.turn === turn.id : !!runner && r.runner === runner.span),
  );
  const rows = events.map((row) => ({ row, state: delivery(row, t), sink: sinkStatus(row, t) }));
  const published = events.filter((r) => r.lane === "E");
  const readers = doc.agent.readers
    .filter((r) => turn && r.turn === turn.id && reached(doc.spans[r.span].start, t))
    .map((reader) => {
      const span = doc.spans[reader.span];
      const reads = reader.reads.filter((r) => reached(r.at, t));
      const wait = span.waits.find(([a, b]) => reached(a, t) && !reached(b, t));
      const notices = wait ? published.filter((r) => r.at >= wait[0]) : [];
      const cursor = reads.at(-1)?.n ?? (reads.length ? null : 0);
      return {
        span,
        reads,
        cursor,
        wait,
        notices,
        ended: reached(span.end, t),
        cached: published.filter((r) => r.at < span.start).length,
      };
    });
  const count = (key) => events.filter((r) => reached(r[key], t)).length;
  return {
    rows,
    readers,
    put: count("put"),
    take: count("take"),
    ack: count("ack"),
    cancel: count("cancel"),
    pending: rows.filter((r) => r.state === "pending").length,
    queued: rows.filter((r) => r.state === "queued").length,
    published: published.length,
  };
}

// Snapshot IDs are content-addressed. LCS keeps repeated messages distinct
// and handles insertion or removal in the middle of a history.
export function alignMessages(pool, before, after) {
  const ids = (refs) => {
    const seen = new Set(),
      duplicates = new Set();
    const keys = refs.map((ref) => {
      const message = pool[ref];
      const id =
        message?.id ??
        message?.message_id ??
        (message?.role === "tool" ? message.tool_call_id : null);
      if (typeof id !== "string" || !id) return null;
      const key = JSON.stringify([message.role, id]);
      if (seen.has(key)) duplicates.add(key);
      seen.add(key);
      return key;
    });
    return keys.map((key) => (duplicates.has(key) ? null : key));
  };
  const a = ids(before),
    b = ids(after);
  const matches = (i, j) => before[i] === after[j] || (a[i] != null && a[i] === b[j]);
  const n = before.length,
    m = after.length;
  const matrix = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      matrix[i][j] = matches(i, j)
        ? matrix[i + 1][j + 1] + 1
        : Math.max(matrix[i + 1][j], matrix[i][j + 1]);
    }
  }
  const rows = [];
  let i = 0,
    j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && matches(i, j)) {
      rows.push([before[i] === after[j] ? "same" : "edited", after[j++], before[i]]);
      i++;
    } else if (j === m || (i < n && matrix[i + 1][j] >= matrix[i][j + 1])) {
      rows.push(["removed", before[i++]]);
    } else {
      rows.push(["new", after[j++]]);
    }
  }
  return rows;
}
