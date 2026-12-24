// Match a specific business task, even when a notification batches several results.
function taskKey(item) {
  const values = [item.runtime, item.session, item.agent, item.sequence];
  return values.every((v) => v != null) ? JSON.stringify(values) : null;
}
export function relatedRecords(info, records) {
  const index = new Map(records.map((r) => [r.id, r]));
  const links = new Map();
  for (const ref of info.related ?? []) {
    links.set(ref.trace, {
      id: ref.trace,
      target: index.get(ref.trace),
      kind: ref.kind,
      span: ref.targetSpan ?? 0,
      local: ref.span,
    });
  }
  const tasks = new Set((info.delegated ?? []).map(taskKey).filter(Boolean));
  for (const r of records) {
    if (r.id === info.id) continue;
    for (const job of r.delegated ?? []) {
      if (!tasks.has(taskKey(job))) continue;
      if (!links.has(r.id))
        links.set(r.id, { id: r.id, target: r, kind: r.record ?? job.kind, span: job.span });
      const link = links.get(r.id);
      (link.jobs ??= []).push(job);
      if (!link.span) link.span = job.span;
    }
  }
  return [...links.values()].sort(
    (a, b) => (a.target?.time ?? Infinity) - (b.target?.time ?? Infinity),
  );
}

export function capabilityTabs(doc) {
  const rows = doc.capabilities?.rows ?? [];
  const tabs = [];
  if (rows.some((r) => r.section === "skill" && r.kind !== "otherFile")) tabs.push("Skill");
  if (rows.some((r) => r.section === "mcp" || r.servers?.length)) tabs.push("MCP");
  if (doc.info.related?.length || doc.info.record || rows.some((r) => r.section === "delegation"))
    tabs.push("子代理");
  return tabs;
}

export function mcpOperations(rows) {
  const groups = new Map();
  for (const row of rows) {
    if (row.section !== "mcp") continue;
    const id = row.operation ?? row.span;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(row);
  }
  return [...groups.values()].map((parts) => {
    // The executor can finish normally after an MCP error response.
    const client = parts.find((r) => r.kind === "client");
    const call = parts.find((r) => r.kind === "call");
    const root = parts[0];
    const result = call?.result ?? client?.result ?? root.result;
    return {
      root,
      parts,
      client,
      attempts: parts.filter((r) => r.kind === "attempt"),
      result,
      response: call?.response ?? client?.response ?? root.response,
    };
  });
}
export function skillChanges(row) {
  if (row.kind !== "filter" || !row.before || !row.refs) return [];
  const kept = new Set(row.refs);
  return row.before.filter((k) => !kept.has(k));
}
export function scopeRows(rows, group) {
  if (!group) return rows;
  return rows.filter((r) =>
    r.runner != null ? r.runner === group.runner?.span : !!r.turn && r.turn === group.turn?.id,
  );
}
