import { strict as assert } from "node:assert";
import { buildTree, folded, intervals, lengthOf } from "../views/inspector/timeline.js";
const span = (id, parent, start, end, active, options = {}) => ({
  id,
  parent,
  task: 1,
  start,
  end,
  active,
  pauses: [],
  ...options,
});
const spans = [
  span(0, null, 0, 50, [], { task: null }),
  span(
    1,
    0,
    0,
    45,
    [
      [0, 5],
      [40, 45],
    ],
    { taskRoot: true },
  ),
  span(
    2,
    1,
    5,
    40,
    [
      [5, 6],
      [39, 40],
    ],
    { helper: true },
  ),
  span(
    3,
    2,
    6,
    39,
    [
      [6, 10],
      [35, 39],
    ],
    { pauses: [{ start: 10, end: 35 }] },
  ),
  span(
    4,
    3,
    10,
    24,
    [
      [10, 15],
      [21, 24],
    ],
    { waits: [[15, 21]] },
  ),
  span(5, 3, 24, 35, [[24, 35]]),
  span(
    6,
    0,
    12,
    37,
    [
      [12, 17],
      [33, 37],
    ],
    { task: 2, taskRoot: true, creator: 4, trigger: 4 },
  ),
];
const doc = {
  info: { duration: 50, schema: 2 },
  spans,
  links: [{ source: 4, target: 6, kind: "task" }],
};
for (const helpers of [false, true]) {
  for (const logical of [false, true]) {
    const nodes = buildTree(doc, helpers, logical);
    assert.deepEqual(
      nodes[0].children.map((n) => n.span.id),
      [1, 6],
    );
    assert.equal(nodes[3].parent.span.id, helpers ? 2 : 1);
    assert.deepEqual(
      nodes[1].active,
      helpers
        ? [
            [0, 5],
            [40, 45],
          ]
        : [
            [0, 6],
            [39, 45],
          ],
    );
    assert.equal(nodes[1].costs.self, 10);
    assert.deepEqual(intervals(nodes[4], false).wait, [[15, 21]]);
    assert.deepEqual(intervals(nodes[3], false).pause, [[10, 35]]);
    assert.deepEqual(intervals(nodes[3], true), {
      active: [
        [6, 15],
        [21, 39],
      ],
    });
    assert.deepEqual(folded(nodes[1]), [
      [0, 15],
      [21, 45],
    ]);
    assert.deepEqual(folded(nodes[0]), [
      [0, 17],
      [21, 45],
    ]);
    assert.equal(nodes[4].links[0].target, nodes[6]);
    assert.equal(nodes[6].links[0].source, nodes[4]);
  }
}
const inFlight = {
  info: { duration: 50 },
  spans: [
    span(0, null, 0, null, []),
    span(1, 0, 1, null, [
      [-5, 3],
      [2, 4],
      [7, null],
    ]),
  ],
};
assert.deepEqual(folded(buildTree(inFlight)[0]), [
  [1, 4],
  [7, 50],
]);
const legacy = {
  info: { duration: 50 },
  spans: [
    span(0, null, 0, 50, undefined),
    span(1, 0, 1, 49, undefined, { pauses: [{ start: 2, end: 10 }] }),
    span(2, 1, 6, 20, undefined),
    span(3, 1, 30, 40, undefined),
  ],
};
assert.equal(buildTree(legacy)[1].costs.self, 20);
const hiddenTask = {
  ...doc,
  spans: [
    span(0, null, 0, 50, [], { task: null }),
    span(1, 0, 1, 49, [[1, 49]]),
    span(
      2,
      0,
      5,
      45,
      [
        [5, 10],
        [40, 45],
      ],
      { task: 2, helper: true, taskRoot: true },
    ),
    span(3, 2, 10, 40, [[10, 40]], { task: 2 }),
  ],
  links: [{ source: 1, target: 2, kind: "task" }],
};
const promoted = buildTree(hiddenTask, false, false);
assert.equal(promoted[3].taskRoot.id, 2);
assert.equal(promoted[1].links[0].target.span.id, 3);
// Generate random overlapping ranges and compare folded event with per-us oracle.
for (let trial = 0; trial < 250; trial++) {
  const random = () => Math.floor(Math.random() * 100);
  const data = [span(0, null, 0, 100, [])];
  const expected = new Set();
  for (let i = 1; i < 50; i++) {
    const a = random(),
      b = random();
    const active = [[Math.min(a, b), Math.max(a, b)]];
    for (let t = active[0][0]; t < active[0][1]; t++) expected.add(t);
    data.push(
      span(i, Math.floor(Math.random() * i), 0, 100, active, { helper: Math.random() > 0.5 }),
    );
  }
  for (const show of [true, false]) {
    const actual = folded(buildTree({ info: { duration: 100 }, spans: data }, show, false)[0]);
    assert.equal(lengthOf(actual), expected.size);
  }
}
console.log("Timing assertions, 500 randomized hidden-helper and folding checks passed.");

// V3: causal nesting cannot fill the waiting gap of the spawning task.
const causal = {
  info: { schema: 3, duration: 90 },
  spans: [
    span(0, null, 0, 90, [], { task: null }),
    span(
      1,
      0,
      0,
      60,
      [
        [0, 10],
        [40, 60],
      ],
      { taskRoot: true, waits: [[10, 40]] },
    ),
    span(2, 1, 10, 80, [[10, 80]], { task: 2, taskRoot: true, creator: 1, internal: true }),
    span(3, 1, 80, 90, [[80, 90]], { task: undefined, callback: 1, kind: "callback" }),
    span(4, 3, 82, 84, [[82, 84]], { task: undefined, callback: 1, internal: true }),
  ],
  links: [
    { source: 1, target: 2, kind: "task" },
    { source: 2, target: 3, kind: "complete" },
  ],
};
for (const internal of [false, true]) {
  for (const grouped of [false, true]) {
    const tree = buildTree(causal, false, false, internal, grouped);
    assert.deepEqual(folded(tree[0]), []);
    assert.deepEqual(folded(tree[1]), [
      [0, 10],
      [40, 60],
    ]);
    assert.equal(tree[1].costs.calls, 0);
    assert.deepEqual(intervals(tree[1], false).child, []);
    assert.deepEqual(intervals(tree[1], false).wait, [[10, 40]]);
    assert.equal(tree[2].hidden, !internal);
    assert.equal(tree[3].parent.span.id, grouped ? 0 : 1);
    if (internal) {
      assert.equal(tree[2].parent.span.id, grouped ? 0 : 1);
      assert.equal(tree[2].taskRoot.id, 2);
    }
  }
}
console.log("Causal task nesting and callback isolation passed.");

// The body of a "with" runs while its context manager is suspended.
// Hiding that manager must not turn the entire pipeline into a yield.
const manager = {
  info: { schema: 3, duration: 100 },
  spans: [
    span(0, null, 0, 100, [], { task: null }),
    span(
      1,
      0,
      0,
      100,
      [
        [0, 5],
        [10, 90],
        [95, 100],
      ],
      { taskRoot: true },
    ),
    span(
      2,
      1,
      5,
      95,
      [
        [5, 10],
        [90, 95],
      ],
      {
        internal: true,
        pauses: [{ start: 10, end: 90 }],
      },
    ),
  ],
};
for (const internal of [true, false]) {
  const tree = buildTree(manager, false, false, internal);
  assert.deepEqual(intervals(tree[1], false).pause, []);
  assert.deepEqual(
    intervals(tree[1], false).child,
    internal
      ? [
          [5, 10],
          [90, 95],
        ]
      : [],
  );
  assert.equal(tree[1].costs.calls, 10);
  assert.deepEqual(folded(tree[1]), [[0, 100]]);
}
