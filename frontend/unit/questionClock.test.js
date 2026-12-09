// Exact checks of the aptitude question timer with a fake clock (node --test, no dependencies).
import assert from "node:assert/strict";
import { test } from "node:test";
import { MAX_STEP_MS, QuestionClock } from "../src/questionClock.js";

function setup(storage = null) {
  let t = 1_000;
  const clock = new QuestionClock({ now: () => t, storage, key: storage ? "times" : null });
  return { clock, wait: (seconds) => (t += seconds * 1000) };
}

function memoryStorage() {
  const data = {};
  return { getItem: (k) => data[k] ?? null, setItem: (k, v) => (data[k] = String(v)) };
}

test("time on screen goes to the question shown; revisits add up and count as visits", () => {
  const { clock, wait } = setup();
  clock.show("q1");
  wait(4);
  clock.show("q2");
  wait(2.5);
  clock.show("q1");
  wait(1);
  assert.deepEqual(clock.all(), { q1: [5, 0, 2], q2: [2.5, 0, 1] });
});

test("a hidden tab or another window counts as away, not on screen", () => {
  const { clock, wait } = setup();
  clock.show("q1");
  wait(3);
  clock.set({ visible: false });
  wait(7);
  clock.set({ visible: true });
  wait(1);
  clock.set({ focused: false });
  wait(2);
  clock.set({ focused: true });
  assert.deepEqual(clock.report("q1"), [4, 9, 1]);
});

test("the lock screen counts as away; the submit dialog and time up count as neither", () => {
  const { clock, wait } = setup();
  clock.show("q1");
  wait(2);
  clock.set({ blocked: true });
  wait(5);
  clock.set({ blocked: false, paused: true });
  wait(30);
  clock.set({ paused: false });
  wait(1);
  assert.deepEqual(clock.report("q1"), [3, 5, 1]);
});

test("no question on screen counts nothing", () => {
  const { clock, wait } = setup();
  wait(10);
  clock.show("q1");
  wait(2);
  clock.show(null);
  wait(10);
  assert.deepEqual(clock.all(), { q1: [2, 0, 1] });
});

test("a long gap while on screen (sleep, frozen page) adds at most MAX_STEP_MS", () => {
  const { clock, wait } = setup();
  clock.show("q1");
  wait(2 * 3600);
  assert.equal(clock.report("q1")[0], MAX_STEP_MS / 1000);
  // Ticking every second in the foreground never hits the cap.
  for (let i = 0; i < 30; i += 1) {
    wait(1);
    clock.tick();
  }
  assert.equal(clock.report("q1")[0], MAX_STEP_MS / 1000 + 30);
});

test("pending sends only what moved since the server confirmed it", () => {
  const { clock, wait } = setup();
  clock.show("q1");
  wait(3);
  const first = clock.pending();
  assert.deepEqual(first, { q1: [3, 0, 1] });
  clock.confirm(first);
  wait(0.5);
  assert.deepEqual(clock.pending(), {}); // under a second: not worth a report
  wait(0.5);
  assert.deepEqual(clock.pending(), { q1: [4, 0, 1] });
  clock.show("q2");
  assert.deepEqual(clock.pending(), { q1: [4, 0, 1], q2: [0, 0, 1] });
});

test("a reload continues from the stored totals and from the server's, whichever is larger", () => {
  const storage = memoryStorage();
  const one = setup(storage);
  one.clock.show("q1");
  one.wait(6);
  one.clock.show("q2");
  one.wait(2);
  one.clock.save();

  const two = setup(storage);
  two.clock.seed({ q1: [4, 0, 1], q2: [9, 1, 2], q3: ["x", null, 1] });
  assert.deepEqual(two.clock.all(), { q1: [6, 0, 1], q2: [9, 1, 2], q3: [0, 0, 1] });
  assert.deepEqual(two.clock.pending(), { q1: [6, 0, 1] }); // the server already has q2 and q3
  two.clock.show("q2");
  two.wait(1);
  assert.deepEqual(two.clock.report("q2"), [10, 1, 3]);
});

test("broken storage or a broken stored value never throws", () => {
  const broken = { getItem: () => "{not json", setItem: () => { throw new Error("full"); } };
  const { clock, wait } = setup(broken);
  clock.show("q1");
  wait(1);
  clock.save();
  assert.deepEqual(clock.all(), { q1: [1, 0, 1] });
});
