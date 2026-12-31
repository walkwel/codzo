// Edits to the form, emails, ending page, company brief, joining day and options, before they are saved.
// They live outside the page, so moving to another part of the admin site and back (or being
// signed out and in again) never loses work; closing the browser tab with unsaved edits asks first.
import { useSyncExternalStore } from "react";
import { api } from "../../api";

const HISTORY = 100;
const TYPING = 900; // ms: edits to the same thing within this time undo together
const drafts = {};
const listeners = new Set();
let owner = "";

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const emit = () => listeners.forEach((listener) => listener());
const put = (key, changes) => {
  drafts[key] = { ...drafts[key], ...changes };
  drafts[key].dirty = !same(drafts[key].value, drafts[key].saved);
  emit();
};

if (typeof window !== "undefined")
  window.addEventListener("beforeunload", (e) => {
    if (Object.values(drafts).some((d) => d.dirty)) e.preventDefault();
  });

// Another administrator signing in on this browser starts clean.
export function claimDrafts(who) {
  if (owner && owner !== who) for (const key of Object.keys(drafts)) delete drafts[key];
  owner = who;
}

// What the server has now. An unsaved draft is kept: saving it will say if someone else saved meanwhile.
export function seedDraft(key, part) {
  const current = drafts[key];
  if (current?.dirty || (current && current.version >= part.version)) return;
  drafts[key] = { ...part, saved: part.value, dirty: false, past: [], future: [], problems: {}, error: "", conflict: false, saving: false, tag: "", at: 0 };
  emit();
}

const actions = (key) => ({
  // `change` is the new value, or a function from the current one. Edits with the same tag, close together, undo as one.
  set(change, tag = "") {
    const d = drafts[key];
    const value = typeof change === "function" ? change(d.value) : change;
    if (same(value, d.value)) return;
    const now = Date.now();
    const together = tag && tag === d.tag && now - d.at < TYPING;
    put(key, { value, past: together ? d.past : [...d.past.slice(-HISTORY), d.value], future: [], tag, at: now, error: "" });
  },
  undo() {
    const d = drafts[key];
    if (d.past.length) put(key, { value: d.past.at(-1), past: d.past.slice(0, -1), future: [d.value, ...d.future], tag: "" });
  },
  redo() {
    const d = drafts[key];
    if (d.future.length) put(key, { value: d.future[0], past: [...d.past, d.value], future: d.future.slice(1), tag: "" });
  },
  discard() {
    const d = drafts[key];
    put(key, { value: d.saved, past: [...d.past, d.value], future: [], problems: {}, error: "", tag: "" });
  },
  clearProblem(...names) {
    const problems = { ...drafts[key].problems };
    names.forEach((name) => delete problems[name]);
    put(key, { problems });
  },
  setProblems(problems, error = "") {
    put(key, { problems, error });
  },
  async save() {
    const d = drafts[key];
    put(key, { saving: true, error: "", problems: {}, conflict: false });
    try {
      const part = await api(`/admin/onboarding/config/${key}`, { method: "PUT", body: { version: d.version, value: d.value } });
      const typed = !same(drafts[key].value, d.value); // edited while it was saving
      put(key, { ...part, value: typed ? drafts[key].value : part.value, saved: part.value, saving: false, tag: "" });
      return part;
    } catch (e) {
      put(key, { saving: false, error: e.message, problems: e.detail?.fields || {}, conflict: e.status === 409 });
      throw e;
    }
  },
  async takeTheirs() {
    const part = (await api("/admin/onboarding/config"))[key];
    put(key, { ...part, saved: part.value, past: [], future: [], problems: {}, error: "", conflict: false });
  },
});
const bound = {};

export function useDraft(key) {
  const draft = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => drafts[key],
  );
  bound[key] = bound[key] || actions(key);
  return draft && { ...draft, ...bound[key], canUndo: draft.past.length > 0, canRedo: draft.future.length > 0, custom: !same(draft.saved, draft.default) };
}
