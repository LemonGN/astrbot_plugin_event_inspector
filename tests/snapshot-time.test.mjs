import { strict as assert } from "node:assert";
import { snapshotClock, withoutSnapshots } from "../views/inspector/snapshot-time.js";
import { buildTree, intervals } from "../views/inspector/timeline.js";

// Overlapping and out-of-order cuts count once on the shared time axis.
// Some operations and agent references deliberately use time-like key names.
const record = {
  info: { duration: 100, schema: 3, time: 17000, snapshotUs: 30 },
  snapshotRanges: [
    { start: 60, end: 70 },
    { start: 20, end: 40 },
    { start: 30, end: 40 },
    { start: 70, end: 70 },
  ],
  spans: [
    {
      id: 0,
      parent: null,
      start: 0,
      end: 100,
      active: [],
      waits: [],
      pauses: [],
      dispatched: 40,
      pipelineEnd: 95,
    },
    {
      id: 1,
      parent: 0,
      task: 1,
      taskRoot: true,
      start: 0,
      end: 100,
      active: [
        [0, 20],
        [40, 50],
        [80, 100],
      ],
      waits: [[50, 80]],
      pauses: [],
      in: { seq: 9, versions: { 1: 42 } },
      outputs: [{ at: 90, value: 71 }],
      checkpoints: [{ at: 60 }],
      operations: [{ start: 10, end: 80, outputs: [{ at: 80 }] }],
    },
    {
      id: 2,
      parent: 1,
      task: 2,
      taskRoot: true,
      created: 50,
      start: 50,
      end: null,
      active: [
        [50, 60],
        [70, 73],
        [82, null],
      ],
      waits: [],
      pauses: [{ start: 73, end: 82 }],
    },
  ],
  pool: [{ at: 75, start: 91, end: 100, duration: 200 }],
  links: [{ at: 20, received: 40, source: 1, target: 2 }],
  markers: [{ at: 80, span: 1 }],
  agent: {
    turns: [{ scheduled: 10, started: 70, finished: 88, completed: 90, prepared: 45 }],
    readers: [{ reads: [{ at: 72, n: 15 }] }],
    events: [{ id: 88, at: 42, put: 43, take: 70, deliver: 71, ack: 80, sinkAt: 81, sinkEnd: 85 }],
    runners: [{ steps: [{ requests: [{ start: 80, end: 90 }], contexts: [{ at: 85 }] }] }],
  },
  capabilities: { rows: [{ acquired: 61, observed: 81, timeout: 75 }] },
};
const original = JSON.stringify(record);
const view = withoutSnapshots(record);
assert.equal(view.info.duration, 70);
assert.equal(view.clock.cost, 30);
assert.equal(view.info.time, 17000);
assert.deepEqual(view.snapshotRanges, []);
assert.deepEqual(view.links, [{ at: 20, received: 20, source: 1, target: 2 }]);
assert.equal(view.markers[0].at, 50);
assert.equal(view.spans[0].dispatched, 20);
assert.equal(view.spans[0].pipelineEnd, 65);
assert.deepEqual(view.spans[1].operations, [{ start: 10, end: 50, outputs: [{ at: 50 }] }]);
assert.deepEqual(view.spans[1].outputs, [{ at: 60, value: 71 }]);
assert.equal(view.spans[1].checkpoints[0].at, 40);
assert.equal(view.spans[1].in, record.spans[1].in);
assert.equal(view.spans[2].end, null);
assert.deepEqual(view.spans[2].active.at(-1), [52, null]);
assert.deepEqual(view.spans[2].pauses, [{ start: 43, end: 52 }]);
const projected = intervals(buildTree(view)[1], false);
assert.deepEqual(projected.active, [
  [0, 30],
  [50, 70],
]);
assert.deepEqual(projected.wait, [[30, 50]]);
assert.deepEqual(projected.unrecorded, []);
assert.equal(view.pool, record.pool);
assert.equal(view.agent.runners, record.agent.runners);
assert.deepEqual(view.agent.events[0], {
  id: 88,
  at: 22,
  put: 23,
  take: 40,
  deliver: 41,
  ack: 50,
  sinkAt: 51,
  sinkEnd: 55,
});
assert.equal(view.agent.readers[0].reads[0].at, 42);
assert.deepEqual(view.agent.turns[0], {
  scheduled: 10,
  started: 40,
  finished: 58,
  completed: 60,
  prepared: 45,
});
assert.deepEqual(view.capabilities.rows[0], { acquired: 40, observed: 51, timeout: 75 });
assert.equal(JSON.stringify(record), original);
const legacy = { ...record, snapshotRanges: undefined };
assert.equal(withoutSnapshots(legacy), legacy);
assert.equal(snapshotClock({ info: record.info, snapshotRanges: [] }), null);
for (let i = 0; i <= 70; i++) assert.equal(view.clock.at(view.clock.original(i)), i);
console.log("Shared snapshot time, open spans, agent events and immutable records passed.");
