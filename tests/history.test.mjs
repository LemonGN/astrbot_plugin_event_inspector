import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  boundaries,
  caption,
  changes,
  compare,
  deltas,
  gap,
  hydrate,
  missing,
  pointOf,
  valueAt,
} from "../views/inspector/history.js";

const ref = (id, v) => ({ $id: id, $v: v });
assert.equal(caption({}, { $state: "已截断", preview: "你好…", length: 6 }), '"你好…"');
assert.equal(
  caption({}, { $state: "媒体已省略", $type: "image/png", length: 100, unit: "字符" }),
  "image/png · 媒体已省略 · 100 字符",
);
const synthetic = {
  pool: [null, { n: 1, empty: null }, { n: 2, flag: false }, { n: 1, empty: null }],
};
const diff = compare(synthetic, ref(1, 1), ref(1, 2), true);
assert.equal(diff.count, 3);
assert.deepEqual(
  diff.children.map((x) => x.change),
  ["edited", "added", "removed"],
);
assert.equal(compare(synthetic, ref(1, 1), ref(2, 1)).count, 1);
assert.equal(compare(synthetic, ref(1, 1), ref(1, 3)).count, 0);
assert.equal(compare(synthetic, missing, null).change, "added");
for (const value of [gap, ref(1, 0), { $state: "已脱敏" }]) {
  assert.equal(compare(synthetic, value, missing).count, 0);
  assert.ok(compare(synthetic, value, missing).unknown);
}
assert.equal(compare(synthetic, { x: 1 }, { $partial: true }).count, 0);
if (process.env.INSPECTOR_TEST_DOCS) {
  const file = process.env.INSPECTOR_TEST_DOCS;
  const docs = JSON.parse(readFileSync(file));
  const doc = docs.find((d) => d.info.message === "/twice");
  const id = doc.objects.find((o) => o.group === "event").id;
  const w = { id, path: ["_extras", "n"] };
  const values = changes(doc, w);
  assert.deepEqual(
    values.map((p) => p.value),
    [missing, 1, 2],
  );
  const highlights = deltas(doc, w);
  for (const p of values.slice(1)) {
    assert.equal(doc.spans[p.id].name, "AstrMessageEvent.set_extra");
    assert.equal(p.edge, "end");
    assert.equal(highlights[p.id], 1);
  }
  assert.equal(highlights[doc.spans.find((s) => s.name === "Probe.twice").id], 1);
  assert.equal(highlights[0], null);
  assert.equal(valueAt(doc, w, pointOf(doc.spans[0], "start")), gap);
  const points = boundaries(doc);
  assert.ok(points.every((p, i) => !i || p.seq > points[i - 1].seq));
  const version = JSON.parse(readFileSync(file + ".versions"));
  const update = version.spans.find((s) => s.name.endsWith(".<locals>.update"));
  const variable = { span: update.id, kind: "local", key: "local_number" };
  assert.equal(changes(version, variable).at(-1).value, 5);
  assert.equal(valueAt(version, { span: update.id, kind: "return" }, pointOf(update, "end")), null);
  const selected = changes(version, {
    id: version.objects.find((o) => o.group === "event").id,
    path: ["_extras", "selected"],
  });
  assert.equal(selected.length, 3);
  assert.notEqual(selected[1].value.$id, selected[2].value.$id);

  // Read the actual compressed-pool API representation of an offline Turn.
  const learned = hydrate(JSON.parse(readFileSync(file + ".packed")));
  const event = learned.objects.find((o) => o.group === "event").id;
  const response = learned.spans.find((s) => s.name === "RespondStage.process" && !s.empty);
  assert.equal(
    valueAt(
      learned,
      { id: event, path: ["_result", "chain", 0, "text"] },
      pointOf(response, "start"),
    ),
    "上海今天晴，气温 25°C。",
  );
  const helper = learned.spans.find((s) => s.name === "Message.serialize");
  assert.equal(valueAt(learned, { id: event }, pointOf(helper, "start")), gap);
}
console.log("Typed object differences, partial data and boundary history passed.");

// Shared descendants, bounded deltas and structural-only edges are independent.
{
  const { hydrate, omission, pointOf, valueAt, gap } = await import(
    "../views/inspector/history.js"
  );
  const packed = {
    poolCodec: 1,
    pool: [
      "cut",
      "long text",
      { text: { $d: 1 } },
      [{ $d: 2 }],
      { $blocks: [3, 3] },
      { a: 1, b: true, nested: { $d: 4 } },
      { $base: 5, set: { a: 2 }, del: ["b"] },
      { link: { $id: 9, $v: 6 } },
    ],
    spans: [{ id: 0, snapshot: "helper", start: 0, end: 8, in: { seq: 1 }, out: { seq: 2 } }],
  };
  const record = hydrate(packed);
  assert.equal(record.pool[5].b, true);
  assert.deepEqual(record.pool[6], {
    a: 2,
    nested: [{ text: "long text" }, { text: "long text" }],
  });
  assert.equal(record.pool[5].nested, record.pool[6].nested);
  assert.equal(record.pool[4][0], record.pool[4][1]);
  assert.deepEqual(record.pool[7].link, { $id: 9, $v: 6 });
  assert.equal(hydrate(record), record);
  assert.match(omission(record.spans[0]), /调用/);
  const point = pointOf(record.spans[0], "end");
  assert.equal(point.seq, 2);
  assert.equal(valueAt(record, { id: 1 }, point), gap);
}

// Missing observations interrupt a timeline without adding fictitious changes.
{
  const doc = {
    pool: [null, { x: 1 }, { x: 2 }],
    spans: [1, null, 1, null, 2].map((v, id) => ({
      id,
      start: id,
      in: { seq: id + 1, versions: v ? { 1: v } : {} },
    })),
  };
  const watch = { id: 1, path: ["x"] };
  const history = changes(doc, watch);
  assert.deepEqual(
    history.map((p) => p.value),
    [1, 2],
  );
  assert.equal(history[1].afterGap, true);
  assert.deepEqual(
    changes(doc, watch, boundaries(doc), true).map((p) => p.value),
    [1, gap, 1, gap, 2],
  );
}
