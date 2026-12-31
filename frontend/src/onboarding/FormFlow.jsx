// The joining form as a short journey: one section at a time, progress that moves, and a
// last look before submitting. Used by the candidate's page and, as is, by HR's preview.
import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock3,
  FileText,
  ListChecks,
  PencilLine,
  Send,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Button } from "../ui";
import FormField from "./FormField";
import { sectionIcon } from "./icons";
import { checkForm, isNa, settle, showAnswer, totals } from "./rules";

export const REVIEW = "review";
const CHEERS = ["Nice work!", "Looking good!", "Great, keep going!", "You're on a roll!", "Lovely, that's done!"];
const things = (count) => `${count} ${count === 1 ? "answer" : "answers"}`;

export function ProgressRing({ percent, size = 76 }) {
  const radius = (size - 9) / 2;
  const round = 2 * Math.PI * radius;
  return (
    <span className="ob-ring" style={{ width: size, height: size }} role="img" aria-label={`${percent}% complete`}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
        <defs>
          <linearGradient id="ob-ring-fill" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#eacb86" />
            <stop offset="1" stopColor="#c79635" />
          </linearGradient>
        </defs>
        <circle cx={size / 2} cy={size / 2} r={radius} className="track" />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          className="fill"
          stroke="url(#ob-ring-fill)"
          strokeDasharray={round}
          strokeDashoffset={round * (1 - percent / 100)}
        />
      </svg>
      <b>
        {percent}
        <small>%</small>
      </b>
    </span>
  );
}

function StepList({ steps, current, onGo }) {
  return (
    <ol className="ob-steps">
      {steps.map((step, index) => {
        const Icon = step.icon;
        const done = step.total > 0 && step.done === step.total;
        const active = step.id === current;
        return (
          <li key={step.id}>
            <button
              type="button"
              className={`${active ? "active" : ""}${done ? " done" : ""}`}
              aria-current={active ? "step" : undefined}
              onClick={() => onGo(step.id)}
            >
              <span className="ob-step-icon">{done ? <Check size={16} strokeWidth={3} /> : <Icon size={16} />}</span>
              <span>
                <b>{step.title}</b>
                <small>{step.id === REVIEW ? step.note : done ? "Complete" : `${step.done} of ${step.total} done`}</small>
              </span>
              <i className="ob-step-index" aria-hidden="true">
                {index + 1}
              </i>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

// ---------------------------------------------------------------- the last look

function ReviewStep({ form, answers, files, sections, onGo }) {
  return (
    <div className="ob-review">
      {form.sections.map((section) => {
        const state = sections[section.id];
        const missing = new Set(Object.keys(state.problems).map((k) => k.split(".")[0]));
        const Icon = sectionIcon(section.icon);
        return (
          <section key={section.id} className={missing.size ? "attention" : ""}>
            <header>
              <span className="ob-review-icon">
                <Icon size={17} />
              </span>
              <h3>{section.title}</h3>
              {missing.size > 0 ? (
                <span className="ob-chip amber">
                  <AlertTriangle size={13} /> {things(missing.size)} to fix
                </span>
              ) : (
                <span className="ob-chip green">
                  <Check size={13} strokeWidth={3} /> Ready
                </span>
              )}
              <button type="button" className="ob-link" onClick={() => onGo(section.id, missing.size > 0)} aria-label={`Edit ${section.title}`}>
                <PencilLine size={14} /> {missing.size ? "Fix" : "Edit"}
              </button>
            </header>
            <dl>
              {section.fields
                .filter((f) => f.type !== "note")
                .map((field) => {
                  const value = answers[field.id];
                  const uploaded = files[field.id] || [];
                  const rows = field.type === "list" && !isNa(value) ? settle(field, value) : null;
                  const text = field.type === "file" ? uploaded.map((f) => f.name).join(", ") || showNa(field, value) : rows ? "" : showAnswer(field, value);
                  return (
                    <div key={field.id} className={`${missing.has(field.id) ? "missing" : ""}${rows ? " wide" : ""}`}>
                      <dt>{field.label}</dt>
                      <dd>
                        {rows ? (
                          rows.filter((r) => field.fields.some((c) => showAnswer(c, r[c.id]))).length ? (
                            <ul>
                              {rows.map((row, i) => {
                                const parts = field.fields.map((c) => showAnswer(c, row[c.id])).filter(Boolean);
                                return parts.length ? <li key={i}>{parts.join(" · ")}</li> : null;
                              })}
                              {missing.has(field.id) && (
                                <li className="ob-more-needed">
                                  <em>More details needed</em>
                                </li>
                              )}
                            </ul>
                          ) : (
                            <em>{missing.has(field.id) ? "Still needed" : "Left empty"}</em>
                          )
                        ) : text ? (
                          text
                        ) : (
                          <em>{missing.has(field.id) ? "Still needed" : "Left empty"}</em>
                        )}
                      </dd>
                    </div>
                  );
                })}
            </dl>
          </section>
        );
      })}
    </div>
  );
}
const showNa = (field, value) => (isNa(value) ? field.na_label || "Not applicable" : "");

// ---------------------------------------------------------------- before the first answer

export function Welcome({ firstName, form, deadlineText, onStart }) {
  const fields = form.sections.flatMap((s) => s.fields);
  const documents = fields.filter((f) => f.type === "file");
  const minutes = Math.max(5, Math.round((fields.length * 0.45) / 5) * 5);
  return (
    <div className="ob-welcome">
      <span className="ob-chip gold">
        <Sparkles size={14} /> You're verified
      </span>
      <h1>
        Hi {firstName}, <em>welcome aboard.</em>
      </h1>
      <p className="ob-welcome-intro">{form.intro}</p>
      <div className="ob-welcome-facts">
        <div>
          <ListChecks size={20} />
          <b>{form.sections.length} short steps</b>
          <small>One small part at a time</small>
        </div>
        <div>
          <Clock3 size={20} />
          <b>About {minutes} minutes</b>
          <small>Stop and come back whenever you like</small>
        </div>
        <div>
          <ShieldCheck size={20} />
          <b>Private to you and HR</b>
          <small>Encrypted, and saved as you type</small>
        </div>
      </div>
      {documents.length > 0 && (
        <div className="ob-welcome-docs">
          <h2>Keep these handy</h2>
          <p>PDFs or clear phone photos both work.</p>
          <ul>
            {documents.map((d) => (
              <li key={d.id}>
                <FileText size={14} /> {d.label}
                {d.required === false || d.allow_na ? <small>if you have it</small> : null}
              </li>
            ))}
          </ul>
        </div>
      )}
      {form.privacy && (
        <p className="ob-privacy">
          <ShieldCheck size={16} /> {form.privacy}
        </p>
      )}
      <div className="ob-welcome-go">
        <Button onClick={onStart}>
          Let's begin <ArrowRight size={17} />
        </Button>
        {deadlineText && <small>Please finish by {deadlineText}</small>}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- the journey

export default function FormFlow({
  form,
  answers,
  onAnswer,
  files,
  uploads = {},
  onUpload,
  onCancelUpload,
  onRemoveFile,
  documentUrl,
  today,
  step,
  onStep,
  onSubmit,
  submitting = false,
  submitError = "",
  serverProblems = {},
  deadlineText = "",
  changesNote = "",
  preview = false,
  renderTools,
}) {
  const [showAll, setShowAll] = useState({}); // sections whose problems are all shown
  const [menu, setMenu] = useState(false);
  const [cheer, setCheer] = useState("");
  const top = useRef(null);
  const sections = useMemo(() => checkForm(form, answers, files, today), [form, answers, files, today]);
  const overall = totals(sections);
  const steps = [
    ...form.sections.map((s) => ({ id: s.id, title: s.title, icon: sectionIcon(s.icon), done: sections[s.id].done, total: sections[s.id].total })),
    { id: REVIEW, title: "Review & submit", icon: ListChecks, done: 0, total: 0, note: overall.done === overall.total ? "Ready to send" : `${things(overall.total - overall.done)} left` },
  ];
  const index = Math.max(0, steps.findIndex((s) => s.id === step));
  const section = form.sections[index];
  const state = section ? sections[section.id] : null;
  const missing = state ? new Set(Object.keys(state.problems).map((k) => k.split(".")[0])).size : 0;
  const labels = useMemo(() => Object.fromEntries(form.sections.flatMap((s) => s.fields.map((f) => [f.id, f.label]))), [form]);
  const uploading = Object.values(uploads).some((list) => list.some((u) => !u.error));

  // A small well-done when a section becomes complete while someone is on it.
  const complete = Boolean(state && state.total > 0 && state.done === state.total);
  const before = useRef({ id: "", complete: false });
  useEffect(() => {
    const was = before.current;
    before.current = { id: section?.id || "", complete };
    if (!section || was.id !== section.id || was.complete || !complete) return;
    setCheer(CHEERS[index % CHEERS.length]);
    const timer = setTimeout(() => setCheer(""), 3200);
    return () => clearTimeout(timer);
  }, [section, complete, index]);

  const focusProblem = () =>
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        const bad = top.current?.querySelector(".ob-field.bad");
        bad?.scrollIntoView({ block: "center", behavior: "smooth" });
        bad?.querySelector("input:not([disabled]), select:not([disabled]), textarea:not([disabled])")?.focus({ preventScroll: true });
      }),
    );
  const go = (id, reveal = false) => {
    setMenu(false);
    setCheer("");
    if (reveal) setShowAll((s) => ({ ...s, [id]: true }));
    onStep(id);
    if (reveal) return focusProblem();
    requestAnimationFrame(() => top.current?.scrollIntoView({ block: "start", behavior: "auto" }));
    return undefined;
  };
  const next = () => {
    if (missing && !showAll[section.id]) {
      setShowAll((s) => ({ ...s, [section.id]: true }));
      return focusProblem();
    }
    return go(steps[index + 1].id);
  };
  const submit = () => {
    const first = form.sections.find((s) => Object.keys(sections[s.id].problems).length);
    if (first) {
      setShowAll(Object.fromEntries(form.sections.map((s) => [s.id, true])));
      return go(first.id, true);
    }
    return onSubmit();
  };

  // Problems only the server found (a rule that changed meanwhile, say) take the person straight there.
  useEffect(() => {
    const firstKey = Object.keys(serverProblems)[0]?.split(".")[0];
    const place = firstKey && form.sections.find((s) => s.fields.some((f) => f.id === firstKey));
    if (place) go(place.id, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serverProblems]);

  const problemsOf = (field) => {
    const own = {};
    for (const [key, message] of Object.entries(serverProblems)) {
      const [id, ...rest] = key.split(".");
      if (id === field.id) own[rest.join(".")] = message;
    }
    return Object.keys(own).length ? own : undefined;
  };
  const Icon = section ? sectionIcon(section.icon) : ListChecks;
  const ready = overall.done === overall.total;
  return (
    <div className={`ob-flow${preview ? " in-preview" : ""}${renderTools ? " in-edit" : ""}`} ref={top}>
      <aside className="ob-rail">
        <div className="ob-rail-top">
          <ProgressRing percent={overall.percent} />
          <div>
            <b>{ready ? "Everything's in" : overall.percent > 60 ? "Almost there" : overall.percent > 20 ? "Good going" : "Let's get started"}</b>
            <small>
              {overall.done} of {overall.total} complete
            </small>
          </div>
        </div>
        <nav aria-label="Form steps">
          <StepList steps={steps} current={steps[index].id} onGo={go} />
        </nav>
        {deadlineText && (
          <p className="ob-deadline">
            <Clock3 size={14} /> Please finish by <b>{deadlineText}</b>
          </p>
        )}
      </aside>

      <div className="ob-compact">
        <button type="button" onClick={() => setMenu((m) => !m)} aria-expanded={menu}>
          <ProgressRing percent={overall.percent} size={50} />
          <span>
            <small>
              Step {index + 1} of {steps.length}
            </small>
            <b>{steps[index].title}</b>
          </span>
          <ChevronDown size={18} className={menu ? "up" : ""} />
        </button>
        {menu && <StepList steps={steps} current={steps[index].id} onGo={go} />}
      </div>

      <main className="ob-stage" key={steps[index].id}>
        {changesNote && (
          <div className="ob-changes" role="note">
            <PencilLine size={18} />
            <div>
              <b>Our HR team asked for a small change</b>
              <p>{changesNote}</p>
            </div>
          </div>
        )}
        <header className="ob-stage-head">
          <span className="ob-stage-icon">
            <Icon size={24} />
          </span>
          <div>
            <small>
              Step {index + 1} of {steps.length}
            </small>
            <h2>{section ? section.title : "One last look"}</h2>
            <p>{section ? section.description : "Check your answers before you send them. You can still change anything."}</p>
          </div>
          {renderTools?.({ section })}
        </header>
        {section ? (
          <div className="ob-grid">
            {section.fields.map((field) => {
              const shownField = (
                <FormField
                  key={field.id}
                  field={field}
                  value={answers[field.id]}
                  answers={answers}
                  sourceLabel={labels[field.same_as]}
                  onChange={(value) => onAnswer(field.id, value)}
                  files={files[field.id]}
                  uploads={uploads[field.id]}
                  onUpload={(list, cut) => onUpload(field, list, cut)}
                  onCancel={(key) => onCancelUpload(field, key)}
                  onRemove={(file) => onRemoveFile(field, file)}
                  documentUrl={documentUrl}
                  today={today}
                  showAll={Boolean(showAll[section.id])}
                  extraProblems={problemsOf(field)}
                />
              );
              return renderTools ? (
                <div key={field.id} className={`ob-tooled w-${["list", "consent", "note"].includes(field.type) ? "full" : field.width || "full"}${field.hidden ? " is-hidden" : ""}`}>
                  {renderTools({ section, field })}
                  {shownField}
                </div>
              ) : (
                shownField
              );
            })}
          </div>
        ) : (
          <>
            <div className={`ob-ready${ready ? " yes" : ""}`} role="status">
              {ready ? <CheckCircle2 size={22} /> : <AlertTriangle size={22} />}
              <div>
                <b>{ready ? "Everything's filled in" : `${things(overall.total - overall.done)} still needed`}</b>
                <p>{ready ? "Read it through once. After you submit, only our HR team can reopen it." : "The sections marked below show what's missing."}</p>
              </div>
            </div>
            <ReviewStep form={form} answers={answers} files={files} sections={sections} onGo={go} />
          </>
        )}
        {submitError && !section && (
          <p className="ob-problem big" role="alert">
            <AlertTriangle size={16} /> <span>{submitError}</span>
          </p>
        )}
        <footer className="ob-nav">
          {index > 0 ? (
            <Button variant="ghost" icon={ArrowLeft} onClick={() => go(steps[index - 1].id)}>
              Back
            </Button>
          ) : (
            <span />
          )}
          <span className="ob-nav-note" aria-live="polite">
            {cheer ? (
              <em className="ob-cheer">
                <Sparkles size={15} /> {cheer}
              </em>
            ) : section && missing > 0 && showAll[section.id] ? (
              `${things(missing)} still needed here`
            ) : (
              ""
            )}
          </span>
          {section ? (
            missing > 0 && showAll[section.id] ? (
              <Button variant="secondary" onClick={() => go(steps[index + 1].id)}>
                Finish this later <ArrowRight size={16} />
              </Button>
            ) : (
              <Button onClick={next}>
                {index === steps.length - 2 ? "Review my answers" : "Continue"} <ArrowRight size={16} />
              </Button>
            )
          ) : (
            <Button className="ob-submit" icon={ready ? Send : ListChecks} busy={submitting} disabled={uploading} onClick={submit}>
              {uploading ? "Waiting for uploads…" : ready ? "Submit my form" : "Show what's missing"}
            </Button>
          )}
        </footer>
      </main>
    </div>
  );
}
