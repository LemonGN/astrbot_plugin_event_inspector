import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  boundaries,
  changes,
  compare,
  deltas,
  gap,
  missing,
  pointOf,
  valueAt,
} from "../views/inspector/history.js";

const ref = (id, v) => ({ $id: id, $v: v });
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
}
console.log("Typed object differences, partial data and boundary history passed.");
