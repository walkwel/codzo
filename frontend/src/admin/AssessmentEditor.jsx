import React, { useLayoutEffect, useMemo, useRef, useState } from "react";
import { marked } from "marked";
import DOMPurify from "dompurify";
import {
  ArrowLeft,
  ArrowRight,
  Brain,
  Camera,
  Check,
  ChevronRight,
  ClipboardList,
  Code2,
  EyeOff,
  Layers3,
  LockKeyhole,
  MonitorUp,
  Plus,
  ShieldCheck,
  Shuffle,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api, localInput } from "../api";
import { Alert, Badge, Button, Field, Loading, Modal } from "../ui";
import { LoadEmpty, SearchBox, minutes, useData } from "./common";

const STEPS = ["Details", "Rounds", "Question sets", "Secure window", "Ready page"];
const RECOMMENDED = {
  lockdown: true,
  grace_seconds: 15,
  max_violations: 3,
  // Optional by default: candidates may use a camera, nobody needs one to start.
  // "Required" is the administrator's explicit choice.
  camera: "optional",
  screen: "off",
  snapshot_interval_seconds: 60,
  block_clipboard: true,
  single_monitor: true,
  chromium_only: false,
  reconnect_grace_seconds: 180,
  single_session: true,
  watermark: true,
  seb_config_key: "",
};
// How the assessment uses a camera: [value, title, tag, description]. A published
// assessment's rule can still be relaxed from the live monitor's Camera access.
const CAMERA_CHOICES = [
  ["off", "Not included", null, "No camera check and no photos. Candidates start without a camera."],
  [
    "optional",
    "Optional",
    "Default",
    "Candidates may turn on their camera for periodic photos, or start without it. The live monitor shows who started without one.",
  ],
  [
    "required",
    "Required",
    "Strict",
    "No camera, no start; a camera that stops counts as leaving the window. The live monitor can allow candidates without one, singly or in bulk.",
  ],
];
// The server's defaults: what an assessment without a policy (a classic one) runs with.
const POLICY_OFF = {
  lockdown: false,
  grace_seconds: 15,
  max_violations: 3,
  camera: "off",
  screen: "off",
  snapshot_interval_seconds: 60,
  block_clipboard: false,
  single_monitor: false,
  chromium_only: false,
  reconnect_grace_seconds: 180,
  single_session: false,
  watermark: false,
  seb_config_key: "",
};
const READY_DEFAULT = {
  headline: "Before you begin",
  intro: "Read these instructions carefully. Your timer starts only when you press **Start assessment**.",
  dos: [
    "Use a laptop or desktop with a stable internet connection and a charged battery.",
    "Keep this window in full screen until you finish the whole assessment.",
    "If your camera is on, keep your face clearly visible in a well-lit room.",
    "Answer every question yourself. Your work is saved automatically.",
  ],
  donts: [
    "Do not switch tabs, open other applications or exit full screen.",
    "Do not use another device, a calculator app, notes, AI tools or help from anyone.",
    "Do not copy, paste, take screenshots or record the questions.",
    "Do not refresh or close the browser. Leaving the secure window will auto-submit your test.",
  ],
  declaration:
    "I will complete this assessment on my own, follow these rules, and accept that leaving the secure window may submit my test automatically.",
};
const plain = (text) => (text || "").replace(/[*_`#>|]/g, "").replace(/\s+/g, " ").trim();
const render = (text) => ({ __html: DOMPurify.sanitize(marked.parse(text || "")) });

function initialForm(initial) {
  if (!initial)
    return {
      title: "",
      description: "",
      duration_minutes: 95,
      instructions: "Work independently. Answer the aptitude round first, then solve the coding problems. Only your latest submission for each problem counts.",
      starts_at: "",
      ends_at: "",
      join_code: "",
      allow_written: false,
      rounds: {
        aptitude: { enabled: true, title: "Aptitude & Technical questionnaire ", duration_minutes: 30, shuffle_questions: true, shuffle_options: true, negative_marking: 0, same_for_all_sets: true, questions: [] },
        coding: { enabled: true, title: "Coding", duration_minutes: 60 },
      },
      sets: ["Set A", "Set B", "Set C"].map((name) => ({ name, problems: [], aptitude: [] })),
      proctoring: { ...RECOMMENDED },
      ready_page: { ...READY_DEFAULT },
    };
  const rounds = initial.rounds && Object.keys(initial.rounds).length ? initial.rounds : null;
  return {
    // Classic assessments (single coding round, no ready page) stay classic unless
    // the administrator turns on the aptitude round or a secure-window protection.
    classic: !rounds,
    title: initial.title,
    description: initial.description,
    duration_minutes: initial.duration_minutes,
    instructions: initial.instructions,
    starts_at: localInput(initial.starts_at),
    ends_at: localInput(initial.ends_at),
    join_code: initial.join_code,
    allow_written: !!initial.allow_written,
    rounds: {
      aptitude: { enabled: false, title: "Aptitude & Technical questionnaire ", duration_minutes: 30, shuffle_questions: true, shuffle_options: true, negative_marking: 0, same_for_all_sets: true, questions: [], ...(rounds?.aptitude || {}) },
      coding: { enabled: true, title: "Coding", duration_minutes: Math.min(initial.duration_minutes, 60), ...(rounds?.coding || {}), ...(rounds ? {} : { duration_minutes: initial.duration_minutes }) },
    },
    sets: initial.sets.map((s) => ({ ...s, problems: s.problems || [], aptitude: s.aptitude || [] })),
    proctoring: { ...(rounds ? RECOMMENDED : POLICY_OFF), ...(initial.proctoring || {}) },
    ready_page: { ...READY_DEFAULT, ...Object.fromEntries(Object.entries(initial.ready_page || {}).filter(([, v]) => (Array.isArray(v) ? v.length : v))) },
  };
}

export default function AssessmentEditor({ initial, onClose, onSaved }) {
  const { data: bank, error: bankError, loading: bankLoading, reload: reloadBank } = useData("/admin/problems");
  const { data: questions, error: questionError, loading: questionsLoading, reload: reloadQuestions } = useData("/admin/aptitude/questions");
  const { data: grading } = useData("/admin/grading-config");
  const [form, setForm] = useState(() => initialForm(initial)),
    [step, setStep] = useState(0),
    [activeSet, setActiveSet] = useState(0),
    [setTab, setSetTab] = useState("aptitude"),
    [overallTouched, setOverallTouched] = useState(Boolean(initial)),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const update = (key, value) => setForm((f) => ({ ...f, [key]: value }));
  const round = (key, patch) =>
    setForm((f) => {
      const rounds = { ...f.rounds, [key]: { ...f.rounds[key], ...patch } };
      const sum = ["aptitude", "coding"].reduce((n, k) => n + (rounds[k].enabled ? Number(rounds[k].duration_minutes) || 0 : 0), 0);
      return { ...f, rounds, ...(!overallTouched && sum ? { duration_minutes: sum + 5 } : {}) };
    });
  const policy = (patch) => setForm((f) => ({ ...f, proctoring: { ...f.proctoring, ...patch } }));
  const ready = (patch) => setForm((f) => ({ ...f, ready_page: { ...f.ready_page, ...patch } }));
  const { aptitude, coding } = form.rounds;
  const enabledSum = (aptitude.enabled ? Number(aptitude.duration_minutes) : 0) + (coding.enabled ? Number(coding.duration_minutes) : 0);
  const current = form.sets[activeSet] || form.sets[0];
  const aptitudeList = aptitude.same_for_all_sets ? aptitude.questions : current.aptitude;
  const setAptitude = (fn) =>
    setForm((f) =>
      f.rounds.aptitude.same_for_all_sets
        ? { ...f, rounds: { ...f.rounds, aptitude: { ...f.rounds.aptitude, questions: fn(f.rounds.aptitude.questions) } } }
        : { ...f, sets: f.sets.map((s, i) => (i === activeSet ? { ...s, aptitude: fn(s.aptitude) } : s)) },
    );
  const setProblems = (fn) => setForm((f) => ({ ...f, sets: f.sets.map((s, i) => (i === activeSet ? { ...s, problems: fn(s.problems) } : s)) }));
  const totals = form.sets.map((s) => ({
    coding: coding.enabled ? s.problems.reduce((n, p) => n + Number(p.points || 0), 0) : 0,
    aptitude: aptitude.enabled ? (aptitude.same_for_all_sets ? aptitude.questions : s.aptitude).reduce((n, q) => n + Number(q.marks || 0), 0) : 0,
  }));
  // Each coding problem, and each aptitude question of a set's own list, belongs
  // to one set. taken: what the other sets hold (id -> their names), hidden from
  // this set's pickers. shared: how many items drafts saved before the rule still
  // keep in more than one set (the server refuses to save those).
  const { taken, shared } = useMemo(() => {
    const perSet = !aptitude.same_for_all_sets;
    const others = (kind, key) => {
      const held = new Map();
      form.sets.forEach((s, i) => {
        if (i === activeSet) return;
        (s[kind] || []).forEach((entry) => held.set(entry[key], [...(held.get(entry[key]) || []), s.name]));
      });
      return held;
    };
    const overlap = (kind, key) => {
      const count = new Map();
      form.sets.forEach((s) => new Set((s[kind] || []).map((entry) => entry[key])).forEach((id) => count.set(id, (count.get(id) || 0) + 1)));
      return [...count.values()].filter((n) => n > 1).length;
    };
    return {
      taken: { aptitude: perSet ? others("aptitude", "question_id") : new Map(), problems: others("problems", "problem_id") },
      shared: { aptitude: aptitude.enabled && perSet ? overlap("aptitude", "question_id") : 0, problems: coding.enabled ? overlap("problems", "problem_id") : 0 },
    };
  }, [form.sets, activeSet, aptitude.same_for_all_sets, aptitude.enabled, coding.enabled]);
  const warnings = [];
  if (shared.aptitude)
    warnings.push(`${shared.aptitude} aptitude ${shared.aptitude === 1 ? "question is" : "questions are"} in more than one set: keep each in one set only.`);
  if (shared.problems)
    warnings.push(`${shared.problems} coding ${shared.problems === 1 ? "problem is" : "problems are"} in more than one set: keep each in one set only.`);
  if (enabledSum > Number(form.duration_minutes))
    warnings.push(`Rounds add up to ${minutes(enabledSum)} but the overall time is ${minutes(Number(form.duration_minutes))}; later rounds will be shortened.`);
  if (coding.enabled && new Set(totals.map((t) => t.coding)).size > 1) warnings.push("Coding points differ between sets.");
  if (aptitude.enabled && new Set(totals.map((t) => t.aptitude)).size > 1) warnings.push("Aptitude marks differ between sets.");
  if (aptitude.enabled && !aptitude.same_for_all_sets && form.sets.some((s) => !s.aptitude.length)) warnings.push("Some sets have no aptitude questions.");
  if (aptitude.enabled && aptitude.same_for_all_sets && !aptitude.questions.length) warnings.push("Choose aptitude questions before publishing.");
  if (coding.enabled && form.sets.some((s) => !s.problems.length)) warnings.push("Some sets have no coding problems.");
  const shield = form.proctoring;
  const guarded = shield.lockdown || (shield.camera && shield.camera !== "off") || shield.screen === "required" || shield.block_clipboard || shield.single_monitor ||
    shield.chromium_only || shield.single_session || shield.watermark || Boolean((shield.seb_config_key || "").trim());
  const multiRound = !form.classic || aptitude.enabled || !coding.enabled || guarded;
  const save = async () => {
    if (!form.title.trim()) {
      setStep(0);
      setError("Give the assessment a title.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const body = {
        title: form.title,
        description: form.description,
        instructions: form.instructions,
        duration_minutes: Number(form.duration_minutes),
        allow_written: coding.enabled && form.allow_written,
        join_code: form.join_code?.trim() || null,
        starts_at: form.starts_at ? new Date(form.starts_at).toISOString() : null,
        ends_at: form.ends_at ? new Date(form.ends_at).toISOString() : null,
        rounds: multiRound
          ? {
              aptitude: { ...aptitude, duration_minutes: Number(aptitude.duration_minutes), negative_marking: Number(aptitude.negative_marking) || 0,
                          questions: aptitude.questions.map((q) => ({ question_id: q.question_id, marks: Number(q.marks) })) },
              coding: { ...coding, duration_minutes: Number(coding.duration_minutes) },
            }
          : null,
        sets: form.sets.map((s) => ({
          name: s.name,
          problems: coding.enabled
            ? s.problems.map((p) => ({ problem_id: p.problem_id, points: Number(p.points), written_guidance: p.written_guidance || "" }))
            : [],
          aptitude: aptitude.enabled && !aptitude.same_for_all_sets ? s.aptitude.map((q) => ({ question_id: q.question_id, marks: Number(q.marks) })) : [],
        })),
        proctoring: multiRound ? {
          ...form.proctoring,
          grace_seconds: Number(form.proctoring.grace_seconds),
          max_violations: Number(form.proctoring.max_violations),
          snapshot_interval_seconds: Number(form.proctoring.snapshot_interval_seconds),
          reconnect_grace_seconds: Number(form.proctoring.reconnect_grace_seconds),
          seb_config_key: (form.proctoring.seb_config_key || "").trim(),
        } : null,
        ready_page: multiRound ? {
          ...form.ready_page,
          dos: form.ready_page.dos.map((d) => d.trim()).filter(Boolean),
          donts: form.ready_page.donts.map((d) => d.trim()).filter(Boolean),
        } : null,
        ...(initial ? { revision: initial.revision } : {}),
      };
      await api(`/admin/assessments${initial ? "/" + initial.id : ""}`, { method: initial ? "PUT" : "POST", body });
      onSaved();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal wide title={initial ? "Edit your assessment" : "Create an opportunity"} description="Rounds, questions, the secure window and the ready page — all in one place." onClose={onClose}>
      <div className="wizard-steps wizard-five" role="tablist" aria-label="Assessment setup steps">
        {STEPS.map((label, i) => (
          <React.Fragment key={label}>
            <button type="button" role="tab" aria-selected={step === i} className={step === i ? "active" : i < step ? "done" : ""} onClick={() => (form.title.trim() || i === 0) && setStep(i)}>
              <span>{i < step ? <Check size={13} /> : i + 1}</span>
              {label}
            </button>
            {i < STEPS.length - 1 && <ChevronRight size={14} />}
          </React.Fragment>
        ))}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); step < STEPS.length - 1 ? setStep(step + 1) : save(); }}>
        <Alert>{error || bankError || questionError}</Alert>
        {step === 0 && (
          <div className="editor-form">
            <Field label="Assessment title">
              <input autoFocus required maxLength={160} value={form.title} onChange={(e) => update("title", e.target.value)} placeholder="e.g. Graduate Engineer · Campus Drive 2026" />
            </Field>
            <Field label="Description">
              <textarea maxLength={2000} rows={2} value={form.description} onChange={(e) => update("description", e.target.value)} placeholder="What opportunity are you hiring for?" />
            </Field>
            <div className="form-grid">
              <Field label="Overall duration (minutes)" hint={`Hard limit for the whole attempt. Rounds currently total ${minutes(enabledSum || 0)}.`}>
                <input type="number" required min={5} max={600} value={form.duration_minutes} onChange={(e) => { setOverallTouched(true); update("duration_minutes", e.target.value); }} />
              </Field>
              <Field label="Access code" hint="Leave blank to generate a unique code.">
                <input maxLength={32} pattern="(?:[A-Za-z0-9_]|-)+" value={form.join_code || ""} onChange={(e) => update("join_code", e.target.value)} placeholder="Auto-generated" />
              </Field>
            </div>
            <div className="form-grid">
              <Field label="Enrollment opens (optional)">
                <input type="datetime-local" value={form.starts_at ? form.starts_at.slice(0, 16) : ""} onChange={(e) => update("starts_at", e.target.value)} />
              </Field>
              <Field label="Hard closing time (optional)">
                <input type="datetime-local" value={form.ends_at ? form.ends_at.slice(0, 16) : ""} onChange={(e) => update("ends_at", e.target.value)} />
              </Field>
            </div>
            <Field label="Candidate instructions" hint="Shown on the ready page and in the in-test help.">
              <textarea rows={3} maxLength={10000} value={form.instructions} onChange={(e) => update("instructions", e.target.value)} />
            </Field>
          </div>
        )}
        {step === 1 && (
          <div className="rounds-editor">
            {form.classic && (
              <div className="info-note">
                <Sparkles size={17} />
                <span>
                  This assessment runs the classic single coding round. Turning on the aptitude round or any secure-window protection upgrades it to the
                  multi-round flow, where new candidates start from the ready page. Candidates who already joined keep their current flow.
                </span>
              </div>
            )}
            <RoundCard
              icon={Brain}
              title="Round 1 · Aptitude & Technical Questionnaire"
              text="Multiple-choice questions with four options and one answer. No feedback is shown; answers are scored on the server."
              config={aptitude}
              onToggle={(enabled) => round("aptitude", { enabled })}
              onDuration={(value) => round("aptitude", { duration_minutes: value })}
            >
              <label className="toggle-row">
                <input type="checkbox" checked={aptitude.same_for_all_sets} onChange={(e) => round("aptitude", { same_for_all_sets: e.target.checked })} />
                <span>
                  <b>Same questions for every set</b>
                  <small>Otherwise each set gets its own questions. Either way, every candidate sees their own order.</small>
                </span>
              </label>
              <label className="toggle-row">
                <input type="checkbox" checked={aptitude.shuffle_questions} onChange={(e) => round("aptitude", { shuffle_questions: e.target.checked })} />
                <span>
                  <b>Shuffle questions</b>
                  <small>Randomised within each section (category) for every candidate.</small>
                </span>
              </label>
              <label className="toggle-row">
                <input type="checkbox" checked={aptitude.shuffle_options} onChange={(e) => round("aptitude", { shuffle_options: e.target.checked })} />
                <span>
                  <b>Shuffle options</b>
                  <small>Questions marked “keep option order” are never shuffled.</small>
                </span>
              </label>
              <Field label="Negative marking (fraction of a question's marks)" hint="0 = none, 0.25 = a quarter mark deducted for a wrong answer. Unanswered questions score 0.">
                <input type="number" min={0} max={1} step={0.05} value={aptitude.negative_marking} onChange={(e) => round("aptitude", { negative_marking: e.target.value })} />
              </Field>
            </RoundCard>
            <RoundCard
              icon={Code2}
              title={`Round ${aptitude.enabled ? 2 : 1} · Coding`}
              text="Data structures and algorithms on the compiler, with examples, hidden tests and best-submission scoring."
              config={coding}
              onToggle={(enabled) => round("coding", { enabled })}
              onDuration={(value) => round("coding", { duration_minutes: value })}
            >
              <label className="toggle-row">
                <input type="checkbox" checked={form.allow_written} onChange={(e) => update("allow_written", e.target.checked)} />
                <span>
                  <b>Allow written approaches & pseudocode</b>
                  <small>
                    Graded by the AI rubric (during the test, results hidden until it ends).{" "}
                    <Badge tone={grading?.configured ? "green" : "amber"}>{grading?.configured ? `AI grader ready · ${grading.model}` : "AI grader setup required"}</Badge>
                  </small>
                </span>
              </label>
            </RoundCard>
            <div className={`duration-summary ${enabledSum > Number(form.duration_minutes) ? "warn" : ""}`}>
              <Sparkles size={17} />
              <span>
                Rounds: <b>{minutes(enabledSum)}</b> · Overall limit: <b>{minutes(Number(form.duration_minutes) || 0)}</b>. A finished round ends early; unused time does
                not carry over, and the next round opens after a 60-second break.
              </span>
            </div>
          </div>
        )}
        {step === 2 && (
          <div className="sets-editor">
            <div className="sets-nav">
              {form.sets.map((s, i) => (
                <button type="button" className={activeSet === i ? "active" : ""} key={i} onClick={() => setActiveSet(i)}>
                  <Layers3 size={16} />
                  {s.name}
                  <span>{(coding.enabled ? s.problems.length : 0) + (aptitude.enabled && !aptitude.same_for_all_sets ? s.aptitude.length : 0)}</span>
                </button>
              ))}
              {form.sets.length < 8 && (
                <button type="button" onClick={() => {
                  update("sets", [...form.sets, { name: `Set ${String.fromCharCode(65 + form.sets.length)}`, problems: [], aptitude: [] }]);
                  setActiveSet(form.sets.length);
                }}>
                  <Plus size={16} />
                  Add set
                </button>
              )}
            </div>
            <div className="set-tools">
              <Field label="Set name">
                <input maxLength={60} required value={current.name} onChange={(e) => update("sets", form.sets.map((s, i) => (i === activeSet ? { ...s, name: e.target.value } : s)))} />
              </Field>
              <div>
                <b>{totals[activeSet] ? totals[activeSet].coding + totals[activeSet].aptitude : 0}</b>
                <span>total marks</span>
              </div>
              {form.sets.length > 1 && (
                <button type="button" className="icon-btn" title="Remove this set" aria-label="Remove this set" onClick={() => {
                  update("sets", form.sets.filter((s, i) => i !== activeSet));
                  setActiveSet(0);
                }}>
                  <X size={17} />
                </button>
              )}
            </div>
            <div className="tabs set-round-tabs">
              {aptitude.enabled && (
                <button type="button" className={setTab === "aptitude" ? "active" : ""} onClick={() => setSetTab("aptitude")}>
                  <Brain size={14} /> Aptitude <span>{aptitudeList.length}</span>
                </button>
              )}
              {coding.enabled && (
                <button type="button" className={setTab === "coding" || !aptitude.enabled ? "active" : ""} onClick={() => setSetTab("coding")}>
                  <Code2 size={14} /> Coding <span>{current.problems.length}</span>
                </button>
              )}
            </div>
            {aptitude.enabled && (setTab === "aptitude" || !coding.enabled) ? (
              <AptitudePicker
                bank={questions}
                loading={questionsLoading}
                error={questionError}
                reload={reloadQuestions}
                selected={aptitudeList}
                onChange={setAptitude}
                shared={aptitude.same_for_all_sets}
                taken={taken.aptitude}
                setName={current.name}
              />
            ) : coding.enabled ? (
              <ProblemPicker bank={bank} loading={bankLoading} error={bankError} reload={reloadBank} selected={current.problems} onChange={setProblems} written={form.allow_written}
                             taken={taken.problems} />
            ) : null}
            {warnings.length > 0 && (
              <ul className="editor-warnings">
                {warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        {step === 3 && <SecurePolicy value={form.proctoring} onChange={policy} />}
        {step === 4 && !multiRound && (
          <div className="info-note">
            <Sparkles size={17} />
            <span>Classic assessments open straight into the coding round, without a ready page. Turn on a secure-window protection or the aptitude round to use this page.</span>
          </div>
        )}
        {step === 4 && <ReadyEditor value={form.ready_page} onChange={ready} instructions={form.instructions} rounds={form.rounds} />}
        <div className="modal-actions">
          <Button type="button" variant="secondary" icon={step ? ArrowLeft : undefined} onClick={step ? () => setStep(step - 1) : onClose}>
            {step ? "Back" : "Cancel"}
          </Button>
          {step < STEPS.length - 1 && (
            <Button type="button" variant="ghost" busy={busy} onClick={save}>
              Save draft
            </Button>
          )}
          <Button type="submit" busy={step === STEPS.length - 1 && busy} icon={step < STEPS.length - 1 ? ArrowRight : Check}>
            {step < STEPS.length - 1 ? `Next: ${STEPS[step + 1]}` : "Save draft assessment"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function RoundCard({ icon: Icon, title, text, config, onToggle, onDuration, children }) {
  return (
    <section className={`round-card ${config.enabled ? "on" : ""}`}>
      <header>
        <span className="round-icon">
          <Icon size={22} />
        </span>
        <div>
          <h3>{title}</h3>
          <p>{text}</p>
        </div>
        <label className="switch" aria-label={`Include ${title}`}>
          <input type="checkbox" checked={config.enabled} onChange={(e) => onToggle(e.target.checked)} />
          <span />
        </label>
      </header>
      {config.enabled && (
        <div className="round-body">
          <Field label="Round duration (minutes)">
            <input type="number" min={5} max={480} required value={config.duration_minutes} onChange={(e) => onDuration(e.target.value)} />
          </Field>
          {children}
        </div>
      )}
    </section>
  );
}

// What another set holds is hidden from this set's picker: "50 questions used in
// Set A are hidden."
function HiddenNote({ items, taken, noun }) {
  if (!items.length) return null;
  const names = [...new Set(items.flatMap((id) => taken.get(id)))];
  const where = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0];
  const one = items.length === 1;
  return (
    <p className="form-note picker-hidden-note">
      <EyeOff size={15} />
      <span>
        {items.length} {one ? noun : `${noun}s`} used in {where} {one ? "is" : "are"} hidden: each {noun} can be in only one set. Untick{" "}
        {one ? "it" : "them"} there to use {one ? "it" : "them"} here.
      </span>
    </p>
  );
}

// An item this set shares with another set (a draft saved before the rule).
const AlsoIn = ({ names }) => (names ? <Badge tone="rose">Also in {names.join(", ")}</Badge> : null);

function AptitudePicker({ bank, loading, error, reload, selected, onChange, shared, taken, setName }) {
  const [search, setSearch] = useState(""),
    [category, setCategory] = useState("");
  const categories = useMemo(() => [...new Set((bank || []).map((q) => q.category))], [bank]);
  if (loading) return <Loading />;
  if (!bank) return <LoadEmpty icon={Brain} error={error} reload={reload} title="Couldn't load the aptitude and technical bank" />;
  if (!bank.length)
    return (
      <div className="info-note">
        <Brain size={18} />
        <span>The aptitude and technical bank is empty. Add or import questions under <b>Aptitude and technical bank</b>, then come back to build this round.</span>
      </div>
    );
  const chosen = new Map(selected.map((q) => [q.question_id, q]));
  const hidden = bank.filter((q) => taken.has(q.id) && !chosen.has(q.id)).map((q) => q.id);
  const visible = bank.filter(
    (q) => !(taken.has(q.id) && !chosen.has(q.id)) && (!category || q.category === category) && (q.prompt + " " + q.options.join(" ")).toLowerCase().includes(search.toLowerCase()),
  );
  const total = selected.reduce((n, q) => n + Number(q.marks || 0), 0);
  return (
    <div className="aptitude-picker">
      <div className="picker-summary">
        <span>
          <b>{selected.length}</b> questions · <b>{total}</b> marks {shared ? "· shared by every set" : `· ${setName}`}
        </span>
        <div>
          <Button type="button" variant="ghost" icon={Check} onClick={() => onChange((list) => [...list, ...visible.filter((q) => !chosen.has(q.id)).map((q) => ({ question_id: q.id, marks: q.marks }))])}>
            Select all shown
          </Button>
          {selected.length > 0 && (
            <Button type="button" variant="ghost" icon={Trash2} onClick={() => onChange(() => [])}>
              Clear
            </Button>
          )}
        </div>
      </div>
      <div className="picker-filters">
        <select aria-label="Filter aptitude questions by category" value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">All categories</option>
          {categories.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <SearchBox value={search} onChange={setSearch} placeholder="Search the aptitude and technical bank…" />
      </div>
      <HiddenNote items={hidden} taken={taken} noun="question" />
      <div className="problem-picker">
        {visible.map((q) => {
          const entry = chosen.get(q.id);
          return (
            <div className={`pick-problem ${entry ? "picked" : ""}`} key={q.id}>
              <label>
                <input type="checkbox" checked={!!entry} onChange={() => onChange((list) => (entry ? list.filter((x) => x.question_id !== q.id) : [...list, { question_id: q.id, marks: q.marks }]))} />
                <span>
                  <b className="pick-prompt">{plain(q.prompt).slice(0, 140) || "Untitled question"}</b>
                  <small>
                    {q.category} · {q.options.length} options{q.has_image ? " · figure" : ""}
                  </small>
                </span>
              </label>
              <Badge tone={q.difficulty === "Easy" ? "green" : q.difficulty === "Hard" ? "rose" : "amber"}>{q.difficulty}</Badge>
              <AlsoIn names={taken.get(q.id)} />
              {entry && (
                <label className="points-input">
                  <input aria-label={`Marks for question ${plain(q.prompt).slice(0, 30)}`} type="number" min={0.25} max={100} step={0.25} required value={entry.marks}
                         onChange={(e) => onChange((list) => list.map((x) => (x.question_id === q.id ? { ...x, marks: e.target.value } : x)))} />
                  <span>marks</span>
                </label>
              )}
            </div>
          );
        })}
        {!visible.length && <p className="form-note">{hidden.length && !search && !category ? "Every question in the bank is used in another set." : "No questions match this filter."}</p>}
      </div>
    </div>
  );
}

function ProblemPicker({ bank, loading, error, reload, selected, onChange, written, taken }) {
  const [search, setSearch] = useState("");
  if (loading) return <Loading />;
  if (!bank) return <LoadEmpty icon={Code2} error={error} reload={reload} title="Couldn't load the coding test library" />;
  const mine = new Set(selected.map((x) => x.problem_id));
  const hidden = bank.filter((p) => taken.has(p.id) && !mine.has(p.id)).map((p) => p.id);
  return (
    <>
      <SearchBox value={search} onChange={setSearch} placeholder="Search the coding test library…" />
      <HiddenNote items={hidden} taken={taken} noun="problem" />
      <div className="problem-picker">
        {bank
          .filter((p) => !(taken.has(p.id) && !mine.has(p.id)) && p.title.toLowerCase().includes(search.toLowerCase()))
          .map((p) => {
            const entry = selected.find((x) => x.problem_id === p.id);
            return (
              <div className={`pick-problem ${entry ? "picked" : ""}`} key={p.id}>
                <label>
                  <input type="checkbox" checked={!!entry} onChange={() => onChange((list) => (entry ? list.filter((x) => x.problem_id !== p.id) : [...list, { problem_id: p.id, points: 100 }]))} />
                  <span>
                    <b>{p.title}</b>
                    <small>{p.category}</small>
                  </span>
                </label>
                <Badge>{p.difficulty}</Badge>
                <AlsoIn names={taken.get(p.id)} />
                {entry && (
                  <label className="points-input">
                    <input aria-label={`Points for ${p.title}`} type="number" min={1} max={1000} value={entry.points} required
                           onChange={(e) => onChange((list) => list.map((x) => (x.problem_id === p.id ? { ...x, points: Number(e.target.value) } : x)))} />
                    <span>pts</span>
                  </label>
                )}
                {entry && written && (
                  <div className="written-guidance-field">
                    <Field label={`Written evaluation guidance for ${p.title}`} hint="Private, trusted guidance for the grader: expected algorithm, acceptable alternatives and target complexity. Frozen on publish.">
                      <textarea rows={3} maxLength={4000} value={entry.written_guidance || ""}
                                onChange={(e) => onChange((list) => list.map((x) => (x.problem_id === p.id ? { ...x, written_guidance: e.target.value } : x)))}
                                placeholder="e.g. A hash-map approach in O(n) time and O(n) space; consider duplicate values and negative inputs." />
                    </Field>
                  </div>
                )}
              </div>
            );
          })}
        {/* Problems this draft still holds that are no longer in the library (archived or
            deleted): shown so they can be removed; publishing asks for that. */}
        {selected
          .filter((entry) => !bank.some((p) => p.id === entry.problem_id))
          .map((entry) => (
            <div className="pick-problem picked unavailable-problem" key={entry.problem_id}>
              <label>
                <input type="checkbox" checked onChange={() => onChange((list) => list.filter((x) => x.problem_id !== entry.problem_id))} />
                <span>
                  <b>{entry.problem_id}</b>
                  <small>Archived or removed from the coding test library. Untick to remove it, or restore it in the library.</small>
                </span>
              </label>
              <Badge>Archived</Badge>
              <AlsoIn names={taken.get(entry.problem_id)} />
            </div>
          ))}
      </div>
    </>
  );
}

// Defined outside SecurePolicy: a component created inside another one is a new
// type on every render, so its checkboxes would remount and lose focus.
function PolicyToggle({ value, onChange, name, title, text }) {
  return (
    <label className="toggle-row">
      <input type="checkbox" checked={Boolean(value[name])} onChange={(e) => onChange({ [name]: e.target.checked })} />
      <span>
        <b>{title}</b>
        <small>{text}</small>
      </span>
    </label>
  );
}

function SecurePolicy({ value, onChange }) {
  const [advanced, setAdvanced] = useState(Boolean(value.seb_config_key));
  return (
    <div className="secure-policy">
      <section className={`round-card ${value.lockdown ? "on" : ""}`}>
        <header>
          <span className="round-icon">
            <LockKeyhole size={22} />
          </span>
          <div>
            <h3>Secure window (lockdown)</h3>
            <p>Full screen with system keys locked on Chrome/Edge. Leaving it starts a countdown; the server auto-submits when it ends.</p>
          </div>
          <label className="switch" aria-label="Enable the secure window">
            <input type="checkbox" checked={value.lockdown}
                   onChange={(e) => onChange(e.target.checked ? { lockdown: true, single_monitor: true } : { lockdown: false, single_monitor: false, chromium_only: false })} />
            <span />
          </label>
        </header>
        {value.lockdown && (
          <div className="round-body">
            <div className="form-grid three">
              <Field label="Seconds to return" hint="Grace period after leaving.">
                <input type="number" min={5} max={120} value={value.grace_seconds} onChange={(e) => onChange({ grace_seconds: e.target.value })} />
              </Field>
              <Field label="Warnings before auto-submit" hint="0 = record only, never auto-submit on count.">
                <input type="number" min={0} max={50} value={value.max_violations} onChange={(e) => onChange({ max_violations: e.target.value })} />
              </Field>
              <Field label="Reconnect allowance (seconds)" hint="No heartbeat this long auto-submits.">
                <input type="number" min={30} max={3600} value={value.reconnect_grace_seconds} onChange={(e) => onChange({ reconnect_grace_seconds: e.target.value })} />
              </Field>
            </div>
            <PolicyToggle value={value} onChange={onChange} name="single_monitor" title="Single display only" text="Refuse to start, and count a violation, when a second display is connected (Chrome/Edge)." />
            <PolicyToggle value={value} onChange={onChange} name="chromium_only" title="Require Chrome or Edge" text="Only these browsers can lock Escape and system keys. Other browsers can only detect exits." />
          </div>
        )}
      </section>
      <section className={`round-card ${(value.camera && value.camera !== "off") || value.screen === "required" ? "on" : ""}`}>
        <header>
          <span className="round-icon">
            <Camera size={22} />
          </span>
          <div>
            <h3>Proctoring snapshots</h3>
            <p>Periodic photos, shared only with administrators, with consent captured on the ready page. Live view raises the rate for one candidate.</p>
          </div>
        </header>
        <div className="round-body">
          <div className="camera-choice">
            <b>Camera</b>
            <small>An identity photo at the start, then periodic photos. Choose whether this assessment uses a camera, and how strictly.</small>
          </div>
          <div className="camera-mode camera-mode-three" role="radiogroup" aria-label="Camera">
            {CAMERA_CHOICES.map(([key, label, tag, text]) => {
              const active = (value.camera || "off") === key;
              return (
                <label key={key} className={active ? "active" : ""}>
                  <input type="radio" name="camera-requirement" checked={active} onChange={() => onChange({ camera: key })} />
                  <span>
                    <b>
                      {label}
                      {tag && <> <em>{tag}</em></>}
                    </b>
                    <small>{text}</small>
                  </span>
                </label>
              );
            })}
          </div>
          <label className="toggle-row">
            <input type="checkbox" checked={value.screen === "required"} onChange={(e) => onChange({ screen: e.target.checked ? "required" : "off" })} />
            <span>
              <b>Entire-screen capture (required)</b>
              <small>Candidates must share the whole screen. Heavier on bandwidth and storage — enable when you need it.</small>
            </span>
          </label>
          <Field label="Snapshot interval (seconds)">
            <input type="number" min={15} max={600} value={value.snapshot_interval_seconds} onChange={(e) => onChange({ snapshot_interval_seconds: e.target.value })} />
          </Field>
        </div>
      </section>
      <section className="round-card on">
        <header>
          <span className="round-icon">
            <ShieldCheck size={22} />
          </span>
          <div>
            <h3>Integrity controls</h3>
            <p>Small, always-on protections that close common shortcuts.</p>
          </div>
        </header>
        <div className="round-body">
          <PolicyToggle value={value} onChange={onChange} name="block_clipboard" title="Block copy, paste and right-click" text="Copying question text and pasting from outside the test are blocked; copy-paste inside the code editor still works." />
          <PolicyToggle value={value} onChange={onChange} name="single_session" title="One device at a time" text="Signing in elsewhere ends the previous session and is recorded." />
          <PolicyToggle value={value} onChange={onChange} name="watermark" title="Roll-number watermark" text="A faint, tiled roll number and name over questions makes leaked photos traceable." />
          <button type="button" className="text-button" onClick={() => setAdvanced((x) => !x)}>
            {advanced ? "Hide" : "Show"} Safe Exam Browser setting
          </button>
          {advanced && (
            <Field label="Safe Exam Browser Config Key (optional)" hint="64 hexadecimal characters from the SEB Config Tool. When set, candidates must use Safe Exam Browser with that configuration — the strongest operating-system lock.">
              <input maxLength={64} pattern="[0-9a-fA-F]{64}" value={value.seb_config_key || ""} onChange={(e) => onChange({ seb_config_key: e.target.value.trim() })} placeholder="e.g. 3f8b…" />
            </Field>
          )}
        </div>
      </section>
      <div className="info-note">
        <MonitorUp size={17} />
        <span>
          A browser cannot stop a phone, another person, or software that hides from screen capture. Snapshots and the timeline give you evidence to review;
          use Safe Exam Browser and an invigilated room for high-stakes rounds.
        </span>
      </div>
    </div>
  );
}

// Grows with its text, so long instructions stay readable while editing.
function AutoTextarea({ value, singleLine = false, onChange, ...props }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 2}px`;
  }, [value]);
  return (
    <textarea
      ref={ref}
      rows={1}
      className="auto-textarea"
      value={value}
      onChange={(e) => onChange(singleLine ? e.target.value.replace(/\s*\n+\s*/g, " ") : e.target.value)}
      {...props}
    />
  );
}

function ListEditor({ label, items, onChange, placeholder }) {
  return (
    <div className="list-editor">
      <span className="field-label">{label}</span>
      {items.map((item, i) => (
        <div className="list-item" key={i}>
          <AutoTextarea singleLine value={item} maxLength={300} aria-label={`${label} ${i + 1}`} onChange={(text) => onChange(items.map((x, j) => (j === i ? text : x)))} />
          <button type="button" className="icon-btn" aria-label={`Remove ${label.toLowerCase()} ${i + 1}`} onClick={() => onChange(items.filter((_, j) => j !== i))}>
            <X size={15} />
          </button>
        </div>
      ))}
      {items.length < 20 && (
        <button type="button" className="text-button" onClick={() => onChange([...items, ""])}>
          <Plus size={14} /> {placeholder}
        </button>
      )}
    </div>
  );
}

function ReadyEditor({ value, onChange, instructions, rounds }) {
  return (
    <div className="ready-editor">
      <div className="ready-editor-form">
        <Field label="Headline">
          <input maxLength={140} value={value.headline} onChange={(e) => onChange({ headline: e.target.value })} />
        </Field>
        <Field label="Introduction" hint="Markdown supported.">
          <textarea rows={3} maxLength={6000} value={value.intro} onChange={(e) => onChange({ intro: e.target.value })} />
        </Field>
        <ListEditor label="Do this" items={value.dos} onChange={(dos) => onChange({ dos })} placeholder="Add an instruction" />
        <ListEditor label="Never do this" items={value.donts} onChange={(donts) => onChange({ donts })} placeholder="Add a rule" />
        <Field label="Declaration the candidate accepts">
          <AutoTextarea maxLength={1200} value={value.declaration} onChange={(declaration) => onChange({ declaration })} />
        </Field>
      </div>
      <aside className="ready-preview">
        <span className="eyebrow">PREVIEW</span>
        <div className="ready-preview-hero">
          <h3>
            {value.headline || "Before you begin"}. <em>Make it count.</em>
          </h3>
          <div dangerouslySetInnerHTML={render(value.intro)} />
          <div className="ready-preview-rounds">
            {["aptitude", "coding"].filter((k) => rounds[k].enabled).map((k, i) => (
              <span key={k}>
                <b>{i + 1}</b> {rounds[k].title} · {minutes(Number(rounds[k].duration_minutes) || 0)}
              </span>
            ))}
          </div>
        </div>
        <ul className="rule-list good">
          {value.dos.filter(Boolean).map((d, i) => (
            <li key={i}>
              <Check size={14} /> {d}
            </li>
          ))}
        </ul>
        <ul className="rule-list bad">
          {value.donts.filter(Boolean).map((d, i) => (
            <li key={i}>
              <X size={14} /> {d}
            </li>
          ))}
        </ul>
        {instructions && <p className="form-note">Plus your candidate instructions.</p>}
        <label className="preview-consent">
          <input type="checkbox" disabled /> {value.declaration}
        </label>
      </aside>
    </div>
  );
}
