import assert from "node:assert/strict";
import { bindSpanLabel } from "../views/inspector/navigation.js";
import { setupWaterfall } from "../views/inspector/waterfall.js";

const controls = {};
globalThis.document = { getElementById: (id) => (controls[id] ??= {}) };
const preferences = {};
const trace = {
  info: { duration: 100 },
  snapshotRanges: [{ start: 20, end: 40 }],
  spans: [{ id: 0, task: 1, active: [[0, 20]] }],
};
let doc = trace;
function load() {
  const display = setupWaterfall(
    () => doc,
    () => {},
    () => display(),
    { ...preferences },
    (patch) => Object.assign(preferences, patch),
  );
  const view = display();
  controls["view-dialog"].showModal = () => {};
  controls["view-settings"].onclick();
  return view;
}

assert.equal(load().info.duration, 80);
const tasks = controls["show-tasks"];
const exclude = controls["exclude-snapshots"];
assert.ok(tasks.checked && exclude.checked && controls["show-costs"].disabled);
tasks.checked = false;
tasks.onchange();
assert.equal(load().info.duration, 80);
assert.equal(tasks.checked, false);
exclude.checked = false;
exclude.onchange();
assert.equal(load(), trace);
assert.ok(!exclude.checked && !tasks.checked);

// A fresh account gets defaults even without browser storage.
assert.deepEqual(preferences, { showTasks: false, excludeSnapshots: false });
for (const key of Object.keys(preferences)) delete preferences[key];
assert.equal(load().info.duration, 80);
assert.ok(tasks.checked && exclude.checked);
doc = { info: { duration: 100 }, spans: [] };
assert.equal(load(), doc);
assert.ok(!tasks.checked && tasks.disabled && !exclude.checked && exclude.disabled);

function label(branch = true) {
  const actions = [];
  const button = { isConnected: true, closest: () => true, actions };
  bindSpanLabel(
    button,
    () => actions.push("select"),
    branch ? () => actions.push("fold") : null,
    () => actions.push("focus"),
  );
  return button;
}
function click(button, detail = 1) {
  button.onclick({ detail, stopPropagation() {} });
}
const single = label();
click(single);
assert.deepEqual(single.actions, ["select"]);
const keyboard = label();
click(keyboard, 0);
assert.deepEqual(keyboard.actions, ["select", "fold"]);
const stale = label();
click(stale);
stale.isConnected = false;
const doubles = [label(), label(false)];
for (const button of doubles) {
  click(button);
  click(button, 2);
  button.ondblclick();
}
await new Promise((resolve) => setTimeout(resolve, 400));
assert.deepEqual(single.actions, ["select", "fold"]);
assert.deepEqual(stale.actions, ["select"]);
for (const button of doubles) assert.deepEqual(button.actions, ["select", "focus"]);
console.log("View defaults, saved preferences and span label gestures passed.");
