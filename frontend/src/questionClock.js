// Times each aptitude question in the candidate's browser: seconds on screen, seconds spent
// outside the exam window while it was open, and how many times it was opened.
//
// - "On" counts only while the question is shown, the page is visible, the window has focus,
//   the secure-window lock screen is closed and the round is not paused (submit dialog, time up).
//   "Away" counts while the question is open but the page is hidden, unfocused or locked.
// - Time comes from a monotonic clock (performance.now), measured between events rather than by
//   counting timer ticks, so a changed system clock or a throttled background tab cannot skew it.
//   A gap longer than MAX_STEP_MS while counting "on" (the computer slept or froze) adds only MAX_STEP_MS.
// - Totals are running totals: the server keeps the larger value, so resending is harmless.
//   They persist in localStorage and start from the larger of the stored and the server's values.
// Pure logic (no React, no DOM): the clock and the storage are injected, which keeps it testable.

export const MAX_STEP_MS = 10_000;
const SECOND = 1000;

const round1 = (ms) => Math.round(ms / 100) / 10;

export class QuestionClock {
  constructor({ now = () => performance.now(), storage = null, key = null } = {}) {
    this.now = now;
    this.storage = storage;
    this.key = key;
    this.totals = {}; // id -> { on: ms, away: ms, visits }
    this.sent = {}; // id -> [on s, away s, visits] the server has confirmed
    this.current = null;
    this.state = { visible: true, focused: true, blocked: false, paused: false };
    this.mode = "idle"; // "on" | "away" | "idle"
    this.last = this.now();
    this.restore();
  }

  entry(id) {
    if (!this.totals[id]) this.totals[id] = { on: 0, away: 0, visits: 0 };
    return this.totals[id];
  }

  modeNow() {
    if (!this.current || this.state.paused) return "idle";
    return this.state.visible && this.state.focused && !this.state.blocked ? "on" : "away";
  }

  // Adds the time since the last event to the current question, in the mode it was in.
  tick() {
    const t = this.now();
    const elapsed = Math.max(0, t - this.last);
    this.last = t;
    if (this.current && this.mode === "on") this.entry(this.current).on += Math.min(elapsed, MAX_STEP_MS);
    else if (this.current && this.mode === "away") this.entry(this.current).away += elapsed;
    this.mode = this.modeNow();
  }

  // The question now on screen (null when none is).
  show(id) {
    this.tick();
    if (id !== this.current) {
      this.current = id || null;
      if (this.current) this.entry(this.current).visits += 1;
    }
    this.mode = this.modeNow();
  }

  // Visibility, focus, lock screen or pause changed.
  set(changes) {
    this.tick();
    Object.assign(this.state, changes);
    this.mode = this.modeNow();
  }

  // Totals the server already holds ({id: [on s, away s, visits]}): continue from the larger values.
  seed(server) {
    for (const [id, value] of Object.entries(server || {})) {
      if (!Array.isArray(value)) continue;
      const [on, away, visits] = value.map((v) => Number(v) || 0);
      const e = this.entry(id);
      e.on = Math.max(e.on, on * SECOND);
      e.away = Math.max(e.away, away * SECOND);
      e.visits = Math.max(e.visits, visits);
      this.sent[id] = [on, away, visits];
    }
  }

  value(id) {
    const e = this.totals[id];
    return e ? [round1(e.on), round1(e.away), e.visits] : null;
  }

  // One question's totals, for the answer save that is about to be sent.
  report(id) {
    this.tick();
    return this.value(id);
  }

  // Totals that moved by a second or more (or gained a visit) since the server last confirmed them.
  pending() {
    this.tick();
    const out = {};
    for (const id of Object.keys(this.totals)) {
      const v = this.value(id);
      const s = this.sent[id] || [0, 0, 0];
      if (v[0] - s[0] >= 1 || v[1] - s[1] >= 1 || v[2] !== s[2]) out[id] = v;
    }
    return out;
  }

  // Every question's totals (the round submit sends them all once more).
  all() {
    this.tick();
    const out = {};
    for (const id of Object.keys(this.totals)) out[id] = this.value(id);
    return out;
  }

  // The server stored these values.
  confirm(times) {
    for (const [id, v] of Object.entries(times || {})) {
      const s = this.sent[id] || [0, 0, 0];
      this.sent[id] = [Math.max(s[0], v[0]), Math.max(s[1], v[1]), Math.max(s[2], v[2])];
    }
  }

  save() {
    if (!this.storage || !this.key) return;
    try {
      this.tick();
      this.storage.setItem(this.key, JSON.stringify(this.totals));
    } catch {}
  }

  restore() {
    if (!this.storage || !this.key) return;
    try {
      const stored = JSON.parse(this.storage.getItem(this.key) || "{}");
      for (const [id, e] of Object.entries(stored)) {
        const mine = this.entry(id);
        mine.on = Math.max(mine.on, Number(e?.on) || 0);
        mine.away = Math.max(mine.away, Number(e?.away) || 0);
        mine.visits = Math.max(mine.visits, Number(e?.visits) || 0);
      }
    } catch {}
  }
}
