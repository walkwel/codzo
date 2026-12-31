// The joining day's clock, dial and countdown.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { arcPath, arcPoint, clock, clockText, howLong, inOrder, longDate, minutes, moment, placeAt, places, skyAt, startOf, stripPath, stripPoint, untilText } from "../src/onboarding/day.js";
import { DAY_ICONS } from "../src/onboarding/icons.js";

const STOPS = [
  { start: "09:30", end: "11:30" },
  { start: "11:30", end: "12:30" },
  { start: "12:30", end: "14:30" },
  { start: "14:30", end: "17:00" },
  { start: "17:00", end: "18:30" },
  { start: "18:30", end: "" },
];
const starts = STOPS.map((s) => minutes(s.start));

test("times read as they are spoken", () => {
  assert.deepEqual(["09:30", "11:30", "12:00", "12:30", "14:30", "18:30", "00:05"].map(clockText), ["9:30 am", "11:30 am", "12:00 pm", "12:30 pm", "2:30 pm", "6:30 pm", "12:05 am"]);
  assert.deepEqual(["", "9:30", "24:00", "12:60", undefined].map(clockText), ["", "", "", "", ""]);
  assert.deepEqual(clock(1440 + 61), { time: "1:01", half: "am" });
});

test("how long a stop takes", () => {
  assert.deepEqual(
    [["09:30", "11:30"], ["11:30", "12:30"], ["14:30", "17:00"], ["17:00", "18:30"], ["09:00", "09:45"], ["09:00", "10:20"], ["18:30", ""], ["10:00", "09:00"]].map(([a, b]) => howLong(a, b)),
    ["2 hours", "1 hour", "2½ hours", "1½ hours", "45 minutes", "1 h 20 min", "", ""],
  );
});

test("dates in full", () => {
  assert.equal(longDate("2027-01-18"), "Monday, 18 January 2027");
  assert.equal(longDate("2028-02-29"), "Tuesday, 29 February 2028");
  assert.deepEqual(["", "2027-02-30", "18/01/2027", "0027-01-18", undefined].map(longDate), ["", "", "", "", ""]);
});

test("stops go by the clock, without the hidden and unfinished ones", () => {
  const stops = [{ id: "b", start: "11:00" }, { id: "x", start: "" }, { id: "a", start: "09:00" }, { id: "h", start: "10:00", hidden: true }];
  assert.deepEqual(inOrder(stops).map((s) => s.id), ["a", "b"]);
  assert.deepEqual(stops.map((s) => s.id), ["b", "x", "a", "h"]); // the list it was given stays as it was
  assert.deepEqual(inOrder(undefined), []);
});

test("the dial follows the clock, and spreads out when stops are close together", () => {
  const spots = places(starts);
  assert.deepEqual(spots.map((p) => Math.round(p * 540)), [0, 120, 180, 300, 450, 540]);
  assert.deepEqual(places([540, 545, 1080]), [0, 0.5, 1]);
  assert.deepEqual([places([]), places([600])], [[], [0.5]]);
  const twelve = places(Array.from({ length: 12 }, (_, i) => 540 + i * 5));
  assert.ok(twelve.every((p, i) => !i || p - twelve[i - 1] > 0.09));
  // The sun is exactly on a stop at its time, and between two of them in between.
  starts.forEach((start, i) => assert.equal(placeAt(start, starts, spots), spots[i]));
  assert.ok(Math.abs(placeAt(630, starts, spots) - 60 / 540) < 1e-9);
  assert.deepEqual([placeAt(0, starts, spots), placeAt(1400, starts, spots), placeAt(600, [600], [0.5])], [0, 1, 0.5]);
});

test("the arc rises in the middle and ends level", () => {
  const arc = { cx: 220, cy: 268, rx: 172, ry: 172, lift: 4 };
  const [left, top, right] = [0, 0.5, 1].map((p) => arcPoint(p, arc));
  assert.ok(Math.abs(left.y - right.y) < 1e-9 && left.x < top.x && top.x < right.x && Math.abs(top.y - 96) < 1e-9);
  assert.match(arcPath(0, 0.5, arc), /^M48\.\d+ 256\.\d+A172 172 0 0 1 220\.00 96\.00$/);
});

test("on phones the path is a low rise with the stops evenly apart", () => {
  const strip = { from: 28, to: 372, foot: 27, rise: 9 };
  assert.deepEqual([0, 0.25, 0.5, 0.75, 1].map((p) => stripPoint(p, strip)), [{ x: 28, y: 27 }, { x: 114, y: 20.25 }, { x: 200, y: 18 }, { x: 286, y: 20.25 }, { x: 372, y: 27 }]);
  assert.equal(stripPath(1, strip), "M28 27Q200 9 372 27");
  // The part walked so far ends exactly on the stop, and its curve lies on the whole one.
  const [, cx, cy, x, y] = /Q(\S+) (\S+) (\S+) (\S+)$/.exec(stripPath(0.5, strip)).map(Number);
  assert.deepEqual({ x, y }, stripPoint(0.5, strip));
  const middle = { x: (28 + 2 * cx + x) / 4, y: (27 + 2 * cy + y) / 4 };
  assert.deepEqual(middle, stripPoint(0.25, strip));
});

test("the page can draw every icon the server accepts for the day", () => {
  const server = readFileSync(new URL("../../codzo/platform/onboarding_content.py", import.meta.url), "utf8");
  const names = /^DAY_ICONS = \{([^}]*)\}/m.exec(server)[1].match(/[\w-]+/g);
  assert.deepEqual(Object.keys(DAY_ICONS).sort(), names.sort());
  assert.ok(Object.values(DAY_ICONS).every(Boolean));
});

test("the sky has a colour at every minute, dark at both ends", () => {
  for (let t = -10; t <= 1500; t += 1) {
    const sky = skyAt(t);
    for (const key of ["top", "middle", "low", "sun"]) assert.match(sky[key], /^rgb\(\d{1,3} \d{1,3} \d{1,3}\)$/, `${key} at ${t}`);
    for (const key of ["stars", "lights"]) assert.ok(sky[key] >= 0 && sky[key] <= 1, `${key} at ${t}`);
  }
  assert.equal(skyAt(570).stars, 0);
  assert.equal(skyAt(750).lights, 0);
  assert.equal(skyAt(1110).lights, 1);
  assert.equal(skyAt(1300).stars, 1);
});

test("the countdown, tomorrow, and what is on now", () => {
  const startsAt = startOf("2027-01-18", "09:30");
  const at = (date, time) => moment(STOPS, startsAt, startOf(date, time));
  assert.equal(new Date(startsAt * 1000).getHours(), 9);
  assert.deepEqual([at("2026-12-31", "12:00").days, at("2027-01-16", "23:59").days, at("2027-01-17", "00:00").days, at("2027-01-17", "23:59").days], [18, 2, 1, 1]);
  assert.equal(untilText(at("2026-12-31", "12:00")), "18 days to go");
  assert.equal(untilText(at("2027-01-17", "20:00")), "It's tomorrow!");
  assert.deepEqual(at("2027-01-18", "08:30"), { when: "today", left: 3600 });
  assert.deepEqual(at("2027-01-18", "09:30"), { when: "now", at: 0, next: false });
  assert.deepEqual(at("2027-01-18", "13:00"), { when: "now", at: 2, next: false });
  assert.deepEqual(at("2027-01-18", "19:00"), { when: "now", at: 5, next: false }); // no end given: an hour
  assert.equal(untilText(at("2027-01-18", "13:00")), "It's today!");
  assert.deepEqual([at("2027-01-18", "19:30").when, at("2027-01-19", "09:00").when, at("2027-06-01", "09:00").when], ["over", "over", "over"]);
  assert.equal(untilText(at("2027-06-01", "09:00")), "");
  // A break between two stops points at the next one.
  const gap = [{ start: "09:00", end: "10:00" }, { start: "11:00", end: "12:00" }];
  assert.deepEqual(moment(gap, startOf("2027-01-18", "09:00"), startOf("2027-01-18", "10:30")), { when: "now", at: 1, next: true });
  assert.deepEqual([moment(STOPS, null, 0).when, moment([], startsAt, 0).when, startOf("", "09:30"), startOf("2027-01-18", "")], ["none", "none", null, null]);
});
