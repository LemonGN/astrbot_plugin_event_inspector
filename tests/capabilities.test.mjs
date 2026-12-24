import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  capabilityTabs,
  scopeRows,
  relatedRecords,
  mcpOperations,
  skillChanges,
} from "../views/inspector/capability-data.js";
assert.deepEqual(capabilityTabs({ info: {} }), []);
const task = { session: "cc", agent: "a", runtime: "external", sequence: 1 };
const info = {
  id: "origin",
  delegated: [task],
  related: [{ trace: "expired", span: 2, kind: "worker" }],
};
const targets = [
  task,
  { ...task, sequence: 2 },
  { ...task, agent: "b" },
  { ...task, session: "other" },
  { ...task, runtime: "other" },
].map((job, i) => ({ id: String(i), time: i, delegated: [job] }));
const [match, gone] = relatedRecords(info, targets);
assert.equal(match.id, "0");
assert.equal(gone.id, "expired");
assert.equal(gone.target, undefined);
assert.deepEqual(
  skillChanges({
    kind: "filter",
    before: ["plugin/a/skills/weather", "skills/weather"],
    refs: ["skills/weather"],
  }),
  ["plugin/a/skills/weather"],
);
assert.deepEqual(skillChanges({ kind: "filter", before: ["x"], refs: null }), []);
assert.deepEqual(
  scopeRows([{ turn: "a" }, { runner: 1 }, { runner: 2 }, { turn: "b" }], {
    runner: { span: 1 },
    turn: { id: "a" },
  }),
  [{ turn: "a" }, { runner: 1 }],
);
const part = (span, kind, result, operation) => ({ section: "mcp", span, kind, result, operation });
const ops = mcpOperations([
  part(10, "dispatch", "ok"),
  part(20, "dispatch", "ok"),
  part(21, "call", "isError", 20),
  part(11, "call", "ok", 10),
  part(12, "attempt", "timeout", 10),
  part(13, "reconnect", "ok", 10),
  part(14, "attempt", "ok", 10),
]);
assert.deepEqual(
  ops.map((o) => [o.result, o.attempts.length]),
  [
    ["ok", 2],
    ["isError", 0],
  ],
);
if (process.env.INSPECTOR_TEST_DOCS) {
  const docs = JSON.parse(readFileSync(process.env.INSPECTOR_TEST_DOCS + ".features"));
  const records = docs.map((d) => d.info);
  const worker = docs.find((d) => d.info.worker?.name === "weather");
  const parent = records.find((r) => r.group === "251" && !r.record);
  const routes = relatedRecords(parent, records);
  assert.equal(routes.filter((r) => r.target.record === "worker").length, 2);
  assert.equal(routes.find((r) => r.target.record === "delivery").jobs.length, 2);
  assert.deepEqual(capabilityTabs(worker), ["Skill", "MCP", "子代理"]);
  const operations = mcpOperations(worker.capabilities.rows);
  assert.deepEqual(
    operations.map((o) => [o.root.server, o.result, o.attempts.length]),
    [
      ["north zone", "ok", 2],
      ["south_zone", "isError", 1],
    ],
  );
  const delivery = records.find((r) => r.record === "delivery" && r.group === "251");
  assert.equal(
    relatedRecords(delivery, records).filter((r) => r.target.record === "worker").length,
    2,
  );
  assert(relatedRecords(worker.info, records).some((r) => r.target.id === delivery.id));
}
console.log("Skill, MCP and delegation links passed.");
