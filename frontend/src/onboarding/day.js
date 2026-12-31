// The joining day's clock, sky and dial: small sums with no page in them (unit/joiningDay.test.js).

const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const DAY = 1440; // minutes

// ---------------------------------------------------------------- words

// "09:30" is 570 minutes into the day; anything else is NaN.
export function minutes(time) {
  const match = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(time || "");
  return match ? Number(match[1]) * 60 + Number(match[2]) : NaN;
}

export function clock(total) {
  const whole = ((Math.round(total) % DAY) + DAY) % DAY;
  const hour = Math.floor(whole / 60);
  return { time: `${hour % 12 || 12}:${String(whole % 60).padStart(2, "0")}`, half: hour < 12 ? "am" : "pm" };
}

// "09:30" is "9:30 am".
export function clockText(time) {
  const total = minutes(time);
  if (Number.isNaN(total)) return "";
  const { time: digits, half } = clock(total);
  return `${digits} ${half}`;
}

export function howLong(start, end) {
  const gap = minutes(end) - minutes(start);
  if (!(gap > 0)) return "";
  const hours = Math.floor(gap / 60),
    rest = gap % 60;
  if (!hours) return rest === 1 ? "1 minute" : `${rest} minutes`;
  if (!rest) return hours === 1 ? "1 hour" : `${hours} hours`;
  return rest === 30 ? `${hours}½ hours` : `${hours} h ${rest} min`;
}

// The words are ours, not the browser's: its own would put the commas elsewhere from one phone to the next.
function dateParts(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!match) return null;
  const [year, month, day] = match.slice(1).map(Number);
  const date = new Date(year, month - 1, day);
  if (date.getMonth() !== month - 1 || date.getDate() !== day || year < 2000) return null; // 0027 is a year half typed
  return { year, month: MONTHS[month - 1], day, weekday: WEEKDAYS[date.getDay()] };
}
// "Monday, 18 January 2027"
export function longDate(iso) {
  const d = dateParts(iso);
  return d ? `${d.weekday}, ${d.day} ${d.month} ${d.year}` : "";
}

// ---------------------------------------------------------------- the stops

// What candidates see: the stops that aren't hidden, in the order of the clock.
export const inOrder = (stops) =>
  (stops || []).filter((s) => !s.hidden && !Number.isNaN(minutes(s.start))).sort((a, b) => minutes(a.start) - minutes(b.start));

// Where each stop sits on the dial, from 0 (the first) to 1 (the last): by the clock, unless
// that puts two too close together to tap, and then evenly spread.
const ROOM = 0.11;
export function places(starts) {
  const last = starts.length - 1;
  if (last < 1) return starts.map(() => 0.5);
  const byClock = starts.map((start) => (start - starts[0]) / (starts[last] - starts[0]));
  return byClock.every((place, i) => !i || place - byClock[i - 1] >= ROOM) ? byClock : starts.map((_, i) => i / last);
}

// Where the sun is at `time`, between the places of the stops around it.
export function placeAt(time, starts, spots) {
  if (time <= starts[0]) return spots[0];
  for (let i = 1; i < starts.length; i += 1)
    if (time <= starts[i]) return spots[i - 1] + ((spots[i] - spots[i - 1]) * (time - starts[i - 1])) / (starts[i] - starts[i - 1]);
  return spots[spots.length - 1];
}

// A point on an arc: 0 is its left end and 1 its right end.
export function arcPoint(place, { cx, cy, rx, ry, lift }) {
  const angle = ((180 - lift - (180 - 2 * lift) * place) * Math.PI) / 180;
  return { x: cx + rx * Math.cos(angle), y: cy - ry * Math.sin(angle) };
}
export function arcPath(from, to, arc) {
  const a = arcPoint(from, arc),
    b = arcPoint(to, arc);
  const n = (value) => value.toFixed(2);
  return `M${n(a.x)} ${n(a.y)}A${arc.rx} ${arc.ry} 0 0 1 ${n(b.x)} ${n(b.y)}`;
}

// On phones the path is a low rise with the same distance between any two stops: a curve with one
// control point, cut at `place` for the part already walked.
export const stripPoint = (place, { from, to, foot, rise }) => ({ x: from + (to - from) * place, y: foot - 4 * rise * place * (1 - place) });
export function stripPath(place, strip) {
  const end = stripPoint(place, strip);
  return `M${strip.from} ${strip.foot}Q${(strip.from + end.x) / 2} ${strip.foot - 2 * strip.rise * place} ${end.x} ${end.y}`;
}

// ---------------------------------------------------------------- the sky

// The sky through a day: [minute, top, middle, horizon, the sun].
const SKY = [
  [0, "#070b26", "#141d58", "#2b2f7a", "#ff9a63"],
  [330, "#141d58", "#4a3fa8", "#b86a8f", "#ff9a63"],
  [420, "#2b3990", "#7a66cf", "#ffb98a", "#ffb066"],
  [570, "#2c5fce", "#6ba6f0", "#ffe3b4", "#ffd873"],
  [690, "#1f6ede", "#5caaf4", "#cfe9ff", "#ffe07e"],
  [750, "#1a72e2", "#56a9f6", "#d9f0ff", "#ffe58c"],
  [870, "#2a6cd4", "#7bb3ee", "#fbe6c2", "#ffdc78"],
  [1020, "#3a4cbd", "#a27fd4", "#ffc48d", "#ffbe63"],
  [1110, "#1d2270", "#6d40a2", "#f68f6d", "#ff9a63"],
  [1200, "#0a0f31", "#1e2879", "#5a3f96", "#ff9a63"],
  [1440, "#070b26", "#141d58", "#2b2f7a", "#ff9a63"],
];
const mix = (from, to, part) => {
  const channel = (at) => Math.round(parseInt(from.slice(at, at + 2), 16) * (1 - part) + parseInt(to.slice(at, at + 2), 16) * part);
  return `rgb(${channel(1)} ${channel(3)} ${channel(5)})`;
};
const between = (value, from, to) => Math.max(0, Math.min(1, (value - from) / (to - from)));

export function skyAt(time) {
  const t = Math.max(0, Math.min(DAY, time));
  const next = Math.max(1, SKY.findIndex(([at]) => at >= t));
  const [from, ...before] = SKY[next - 1],
    [to, ...after] = SKY[next];
  const [top, middle, low, sun] = before.map((colour, i) => mix(colour, after[i], (t - from) / (to - from)));
  return {
    top,
    middle,
    low,
    sun,
    stars: Math.max(between(t, 1050, 1170), 1 - between(t, 330, 430)), // from about half past five in the evening
    lights: Math.max(between(t, 960, 1110), 1 - between(t, 390, 480)), // windows, from about four
  };
}

// ---------------------------------------------------------------- today

const MINUTE = 60; // seconds
// `startsAt` (seconds) is when the first stop starts. The server sends it for the office's own time
// zone; HR's preview of an unsaved date uses this computer's.
export function startOf(date, time) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || "");
  const at = minutes(time);
  if (!match || Number.isNaN(at)) return null;
  const [year, month, day] = match.slice(1).map(Number);
  return new Date(year, month - 1, day, 0, at).getTime() / 1000;
}

// How the joining day relates to now:
//   none    no date
//   before  `days` from now (1 is tomorrow), `left` seconds to go
//   today   it's the day but it hasn't started, `left` seconds to go
//   now     stop `at` is on; with `next`, there is a break and stop `at` comes after it
//   over    the day has ended
export function moment(stops, startsAt, now) {
  if (!startsAt || !stops.length) return { when: "none" };
  const first = minutes(stops[0].start);
  const left = Math.max(0, Math.ceil(startsAt - now));
  const time = first + (now - startsAt) / MINUTE; // on the joining day's own clock
  if (time < 0) return { when: "before", days: Math.ceil(-time / DAY), left };
  if (time < first) return { when: "today", left };
  const last = stops[stops.length - 1];
  const end = Number.isNaN(minutes(last.end)) ? minutes(last.start) + 60 : minutes(last.end);
  if (time >= end) return { when: "over" };
  let at = 0;
  stops.forEach((stop, i) => {
    if (minutes(stop.start) <= time) at = i;
  });
  const done = minutes(stops[at].end) <= time && at < stops.length - 1;
  return { when: "now", at: done ? at + 1 : at, next: done };
}

// "18 days to go"
export function untilText(state) {
  if (state.when === "before") return state.days === 1 ? "It's tomorrow!" : `${state.days} days to go`;
  if (state.when === "today" || state.when === "now") return "It's today!";
  return "";
}
