import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  alignMessages,
  groups,
  asOf,
  delivery,
  sinkStatus,
} from "../views/inspector/agent-data.js";

const row = { lane: "R", route: "queue", at: 1, put: 2, take: 4, deliver: 6, ack: 10 };
assert.deepEqual(
  [1, 2, 4, 6, 9, 10].map((t) => delivery(row, t)),
  ["emitting", "queued", "pending", "pending", "pending", "ack"],
);
assert.equal(delivery({ ...row, ack: undefined, cancel: 7 }, 7), "cancel");
const sink = { lane: "D", sinkAt: 6, sinkEnd: 9, sinkState: "declined" };
assert.deepEqual(
  [5, 6, 9].map((t) => sinkStatus(sink, t)),
  ["unknown", "running", "declined"],
);
const sample = {
  spans: [
    { start: 0, waits: [[0, 7]], end: 11 },
    { start: 9, waits: [], end: 12 },
  ],
  agent: {
    runners: [{ span: 10, turn: "a" }, { span: 12, turn: "b" }, { span: 13 }],
    turns: [
      { id: "a", session: "same" },
      { id: "b", session: "same" },
    ],
    events: [
      { ...row, runner: 10 },
      { ...row, runner: 12 },
      { ...row, runner: 13 },
      { lane: "E", n: 1, turn: "a", at: 5 },
      { lane: "E", n: 2, turn: "a", at: 6 },
      { lane: "E", n: 1, turn: "b", at: 6 },
    ],
    readers: [
      {
        turn: "a",
        span: 0,
        reads: [
          { at: 7, n: 1 },
          { at: 8, n: 2 },
        ],
      },
      { turn: "a", span: 1, reads: [{ at: 10, n: 1 }] },
    ],
  },
};
const g = groups(sample.agent);
assert.equal(g.length, 3);
assert.equal(g[2].turn, undefined);
const during = asOf(sample, g[0], 6);
assert.equal(during.queued, 0);
assert.equal(during.pending, 1);
assert.equal(during.published, 2);
assert.equal(during.readers.length, 1);
assert.equal(during.readers[0].cursor, 0);
assert.equal(during.readers[0].notices.length, 2);
assert.deepEqual(
  asOf(sample, g[0], 10).readers.map((r) => [r.cursor, r.cached]),
  [
    [2, 0],
    [1, 2],
  ],
);
assert.equal(asOf(sample, g[2], 20).rows.length, 1);

if (process.env.INSPECTOR_TEST_DOCS) {
  const cases = JSON.parse(readFileSync(process.env.INSPECTOR_TEST_DOCS + ".agents"));
  const d = cases.find((x) => x.info.message === "/agentlab");
  const group = groups(d.agent)[0];
  const e = d.agent.events.find((e) => e.from != null);
  const r = d.agent.events[e.from];
  const before = asOf(d, group, e.at);
  assert.equal(before.pending, 1);
  assert.equal(before.ack, 0);
  assert.equal(before.readers.length, 1);
  assert.ok(before.readers[0].cursor < e.n);
  assert.equal(asOf(d, group, r.ack).ack, 1);
  const after = asOf(d, group, d.info.duration);
  assert.equal(after.readers.length, 2);
  assert.ok(after.readers.every((rr) => rr.cursor === after.published));
  assert.equal(after.readers[1].cached, after.published);
  const stop = cases.find((x) => x.info.message === "/streamstop");
  const end = asOf(stop, groups(stop.agent)[0], stop.info.duration);
  assert.equal(groups(stop.agent).length, 3);
  const mixed = cases.find((x) => x.info.message === "/sessionmix");
  const turns = groups(mixed.agent);
  assert.equal(turns.length, 3);
  assert.deepEqual(
    turns.map((g) => asOf(mixed, g, mixed.info.duration).published),
    [2, 2, 1],
  );
  assert.equal(end.cancel, 1);
  assert.equal(end.ack, 2);
  assert.equal(end.pending, 0);
}
console.log("Agent group isolation, queue states and independent reader cursors passed.");

const history = [
  null,
  { role: "tool", tool_call_id: "1", content: "old" },
  { role: "tool", tool_call_id: "1", content: "new" },
  { role: "user", content: "same" },
];
assert.deepEqual(
  alignMessages(history, [1, 3], [2, 3, 3]).map(([kind]) => kind),
  ["edited", "same", "new"],
);
assert.deepEqual(
  alignMessages(history, [1, 1], [2]).map(([kind]) => kind),
  ["removed", "removed", "new"],
);
