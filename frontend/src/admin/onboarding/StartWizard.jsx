// Start onboarding: choose the selected candidates, check the email, send.
import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, ClipboardPaste, Mail, PencilLine, Send, Star, UserPlus, UsersRound, X } from "lucide-react";
import { api } from "../../api";
import { emailProblem, phoneProblem } from "../../candidateForm";
import { Badge, Button, Loading, MiniAvatar } from "../../ui";
import { longDate } from "../../onboarding/day";
import { SearchBox, plural, useData } from "../common";
import { useDraft } from "./drafts";
import EmailPreview from "./EmailPreview";
import { Confirm, Entry, FullScreen, Problem, STATUS, Stepper, Switch, Tick } from "./parts";
import { joiningDate } from "./preview";

const EMAILS = /[^\s,;<>()"']+@[^\s,;<>()"']+/g;
const nameProblem = (name) => (name.trim().length < 2 ? "Enter the person's full name." : "");
const problemsOf = (p) => ({ name: nameProblem(p.name), email: emailProblem(p.email), phone: phoneProblem(p.phone) });
const ok = (p) => !Object.values(problemsOf(p)).some(Boolean);
const DECISIONS = { shortlisted: "green", rejected: "rose" };

export default function StartWizard({ data, today, onClose, onDone, onEditEmail, onEditDay }) {
  // Everyone is shown the same joining day, so a new group is the moment to check its date.
  const joining = joiningDate(useDraft("day").saved);
  const { data: assessments, error: listError } = useData("/admin/assessments");
  const [step, setStep] = useState("choose"), // choose | send | done
    [assessment, setAssessment] = useState(null), // null until the list arrives; "" is every assessment
    [search, setSearch] = useState(""),
    [shortlisted, setShortlisted] = useState(false),
    [found, setFound] = useState(null),
    [loading, setLoading] = useState(false),
    [error, setError] = useState(""),
    [picked, setPicked] = useState([]), // { key, candidate_id, name, email, phone, … }
    [pasting, setPasting] = useState(false),
    [pasted, setPasted] = useState(""),
    [pasteNote, setPasteNote] = useState(null),
    [showPicked, setShowPicked] = useState(false), // on a phone the list opens on demand
    [leaving, setLeaving] = useState(false),
    [adding, setAdding] = useState(null), // someone who took no assessment here
    [days, setDays] = useState(data.options.link_days),
    [email, setEmail] = useState(true),
    [busy, setBusy] = useState(false),
    [result, setResult] = useState(null);
  const already = useMemo(() => new Map(data.people.map((p) => [p.email, p])), [data.people]);
  const request = useRef(0);
  const mailReady = data.mail.ready;

  useEffect(() => {
    if (assessment !== null || !assessments) return;
    setAssessment(assessments.find((a) => a.candidate_count > 0)?.id || "");
  }, [assessments, assessment]);
  useEffect(() => {
    if (assessment === null) return undefined;
    const words = assessment ? "" : search.trim();
    if (!assessment && words.length < 2) {
      setFound({ candidates: [], limited: false });
      return undefined;
    }
    const id = ++request.current;
    setLoading(true);
    const timer = setTimeout(
      async () => {
        try {
          const answer = await api(`/admin/onboarding/eligible?assessment_id=${assessment}&search=${encodeURIComponent(words)}`);
          if (id === request.current) {
            setFound(answer);
            setError("");
          }
        } catch (e) {
          if (id === request.current) setError(e.message);
        } finally {
          if (id === request.current) setLoading(false);
        }
      },
      assessment ? 0 : 300,
    );
    return () => clearTimeout(timer);
  }, [assessment, assessment ? "" : search]); // eslint-disable-line react-hooks/exhaustive-deps

  const words = search.trim().toLowerCase();
  const listed = (found?.candidates || []).filter((c) => c.review_decision === "shortlisted").length;
  const rows = (found?.candidates || []).filter((c) => !(shortlisted && listed) || c.review_decision === "shortlisted").filter((c) => !assessment || !words || [c.name, c.email, c.roll_number, c.phone].some((x) => (x || "").toLowerCase().includes(words)));
  const isPicked = (c) => picked.some((p) => p.email.trim().toLowerCase() === c.email.trim().toLowerCase());
  const asPicked = (c) => ({ key: c.id, candidate_id: c.id, name: c.name, email: c.email.trim().toLowerCase(), phone: c.phone || "", from: c.assessment_title, bad: Boolean(c.email_problem || c.phone_problem) });
  const add = (list) => setPicked((all) => [...all, ...list.filter((c) => !already.has(c.email.trim().toLowerCase()) && !all.some((p) => p.email === c.email.trim().toLowerCase())).map(asPicked)]);
  const drop = (c) => setPicked((all) => all.filter((p) => p.email.trim().toLowerCase() !== c.email.trim().toLowerCase()));
  const change = (key, changes) => setPicked((all) => all.map((p) => (p.key === key ? { ...p, ...changes } : p)));
  const free = rows.filter((c) => !already.has(c.email.trim().toLowerCase()));
  const allShown = free.length > 0 && free.every(isPicked);
  const twice = picked.length !== new Set(picked.map((p) => p.email.trim().toLowerCase())).size;
  const known = picked.filter((p) => already.has(p.email.trim().toLowerCase()));
  const ready = picked.length > 0 && picked.every(ok) && !twice && !known.length;

  const matchPasted = async () => {
    const wanted = [...new Set((pasted.match(EMAILS) || []).map((x) => x.toLowerCase().replace(/[.,]+$/, "")))];
    if (!wanted.length) return setPasteNote({ tone: "rose", text: "There are no email addresses in this text." });
    if (wanted.length > 60) return setPasteNote({ tone: "rose", text: "Paste up to 60 addresses at a time." });
    setBusy(true);
    try {
      const matches = [];
      const missing = [];
      for (const address of wanted) {
        let one = (found?.candidates || []).find((c) => c.email.trim().toLowerCase() === address);
        if (!one) one = (await api(`/admin/onboarding/eligible?search=${encodeURIComponent(address)}`)).candidates.find((c) => c.email.trim().toLowerCase() === address);
        if (one) matches.push(one);
        else missing.push(address);
      }
      const old = matches.filter((c) => already.has(c.email.trim().toLowerCase()));
      add(matches);
      const parts = [`${plural(matches.length - old.length, "person", "people")} added.`];
      if (old.length) parts.push(`${old.map((c) => c.name).join(", ")} ${old.length === 1 ? "is" : "are"} already in onboarding.`);
      if (missing.length) parts.push(`Not found: ${missing.join(", ")}.`);
      setPasteNote({ tone: missing.length ? "amber" : "", text: parts.join(" ") });
      if (!missing.length) setPasted("");
    } catch (e) {
      setPasteNote({ tone: "rose", text: e.message });
    } finally {
      setBusy(false);
    }
    return undefined;
  };
  const saveAdded = () => {
    const problems = problemsOf(adding);
    const address = adding.email.trim().toLowerCase();
    if (!problems.email && already.has(address)) problems.email = "This person is already in onboarding.";
    if (!problems.email && picked.some((p) => p.email === address)) problems.email = "This person is already on your list.";
    if (Object.values(problems).some(Boolean)) return setAdding({ ...adding, problems });
    setPicked((all) => [...all, { key: address, candidate_id: null, name: adding.name.trim(), email: address, phone: adding.phone.trim(), from: "Added by you" }]);
    return setAdding(null);
  };
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      const answer = await api("/admin/onboarding", {
        method: "POST",
        body: { people: picked.map(({ candidate_id, name, email: address, phone }) => ({ candidate_id, name, email: address, phone })), link_days: days, send: email && mailReady },
      });
      setResult(answer);
      setStep("done");
      onDone();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  // Escape or the cross: first the small window, then a question if people would be lost.
  const close = () => {
    if (adding) setAdding(null);
    else if (picked.length && step !== "done") setLeaving(true);
    else onClose();
  };

  return (
    <FullScreen label="Start onboarding" onClose={close} className="oa-wizard">
      <header className="oa-fullbar">
        <div>
          <h2>Start onboarding</h2>
          <ol aria-label="Steps">
            {[
              ["choose", "Choose people"],
              ["send", "Check and send"],
            ].map(([key, label], i) => (
              <li key={key} className={step === key ? "on" : (key === "choose" && step !== "choose") || step === "done" ? "done" : ""} aria-current={step === key ? "step" : undefined}>
                <i>{(key === "choose" && step !== "choose") || step === "done" ? <CheckCircle2 size={15} /> : i + 1}</i>
                {label}
              </li>
            ))}
          </ol>
        </div>
        <button type="button" className="icon-btn" aria-label="Close" onClick={close}>
          <X size={21} />
        </button>
      </header>

      {step === "choose" && (
        <div className="oa-pick">
          <section>
            <div className="oa-tools">
              <select aria-label="Assessment" value={assessment ?? ""} onChange={(e) => setAssessment(e.target.value)}>
                <option value="">Search every assessment</option>
                {(assessments || []).map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.title}
                  </option>
                ))}
              </select>
              <SearchBox value={search} onChange={setSearch} placeholder="Search name, email, roll or phone" />
              {listed > 0 && (
                <button type="button" className={`oa-filter${shortlisted ? " on" : ""}`} aria-pressed={shortlisted} onClick={() => setShortlisted((s) => !s)}>
                  <Star size={14} /> Shortlisted <b>{listed}</b>
                </button>
              )}
              <Button
                variant="secondary"
                icon={ClipboardPaste}
                aria-expanded={pasting}
                onClick={() => {
                  setPasting((p) => !p);
                  setPasteNote(null);
                }}
              >
                Paste emails
              </Button>
              <Button variant="secondary" icon={UserPlus} onClick={() => setAdding({ name: "", email: "", phone: "" })}>
                Add by hand
              </Button>
            </div>
            {pasting && (
              <div className="oa-paste">
                <Entry label="Paste the selected students' email addresses" hint="In any format: one per line, with commas, or a column copied from a spreadsheet.">
                  <textarea rows={4} autoFocus value={pasted} onChange={(e) => setPasted(e.target.value)} placeholder={"asha.verma@college.edu\nravi.kumar@college.edu"} />
                </Entry>
                {pasteNote && (
                  <p className={`oa-note ${pasteNote.tone}`} role="status">
                    {pasteNote.text}
                  </p>
                )}
                <Button busy={busy} disabled={!pasted.trim()} onClick={matchPasted}>
                  Find and select them
                </Button>
              </div>
            )}
            {(error || listError) && <Problem>{error || listError}</Problem>}
            <div className="oa-candidates">
              {rows.length > 0 && (
                <div className="oa-candidate head">
                  <Tick on={allShown} some={free.some(isPicked)} disabled={!free.length} label="Select everyone shown" onChange={(on) => (on ? add(free) : setPicked((all) => all.filter((p) => !free.some((c) => c.email.trim().toLowerCase() === p.email))))} />
                  <span>{plural(rows.length, "candidate")}, highest score first</span>
                </div>
              )}
              {rows.map((c) => {
                const old = already.get(c.email.trim().toLowerCase());
                const on = isPicked(c);
                return (
                  <label key={c.id} className={`oa-candidate${on ? " on" : ""}${old ? " old" : ""}`}>
                    <Tick on={on} disabled={Boolean(old)} label={`Select ${c.name}`} onChange={() => (on ? drop(c) : add([c]))} />
                    <MiniAvatar name={c.name} />
                    <span className="oa-candidate-name">
                      <b>{c.name}</b>
                      <small>
                        {c.email}
                        {c.roll_number && ` · ${c.roll_number}`}
                      </small>
                    </span>
                    {old ? (
                      <Badge tone={STATUS[old.status].tone}>In onboarding</Badge>
                    ) : (
                      c.review_decision && c.review_decision !== "pending" && <Badge tone={DECISIONS[c.review_decision]}>{c.review_decision}</Badge>
                    )}
                    <span className="oa-score">
                      <b>{Math.round(c.percentage)}%</b>
                      <small>
                        {Math.round(c.score * 100) / 100} / {c.max_score}
                      </small>
                    </span>
                  </label>
                );
              })}
              {loading && !rows.length && <Loading label="Finding candidates…" />}
              {!loading && !rows.length && found && (
                <div className="oa-none">
                  <UsersRound size={28} />
                  <b>{!assessment && words.length < 2 ? "Search for the people you selected" : "No candidates found"}</b>
                  <span>{!assessment && words.length < 2 ? "Type a name, email, roll number or phone number, or choose an assessment." : "Check the spelling, or choose another assessment."}</span>
                </div>
              )}
              {found?.limited && <p className="oa-note">Showing the first 200. Type more of the name or email to narrow it down.</p>}
            </div>
          </section>
          <aside className={`oa-chosen${showPicked ? " open" : ""}`}>
            <h3>
              Selected <span>{picked.length}</span>
              {picked.length > 0 && (
                <button type="button" className="ob-link" aria-expanded={showPicked} onClick={() => setShowPicked((x) => !x)}>
                  {showPicked ? "Hide" : "Show"}
                </button>
              )}
            </h3>
            {picked.length ? (
              <ul>
                {picked.map((p) => {
                  const problems = problemsOf(p);
                  const fix = p.bad || Object.values(problems).some(Boolean) || p.editing;
                  return (
                    <li key={p.key} className={ok(p) ? "" : "bad"}>
                      <div>
                        <MiniAvatar name={p.name || "?"} size="small" />
                        <span>
                          <b>{p.name || "No name"}</b>
                          <small>{p.email}</small>
                        </span>
                        {!fix && (
                          <button type="button" className="icon-btn" aria-label={`Edit ${p.name}`} onClick={() => change(p.key, { editing: true })}>
                            <PencilLine size={15} />
                          </button>
                        )}
                        <button type="button" className="icon-btn" aria-label={`Remove ${p.name}`} onClick={() => setPicked((all) => all.filter((x) => x.key !== p.key))}>
                          <X size={16} />
                        </button>
                      </div>
                      {fix && (
                        <div className="oa-fix">
                          {(p.editing || problems.name) && (
                            <Entry label="Name" problem={problems.name}>
                              <input value={p.name} onChange={(e) => change(p.key, { name: e.target.value, editing: true })} />
                            </Entry>
                          )}
                          {(p.editing || problems.email || p.bad) && (
                            <Entry label="Email" problem={problems.email}>
                              <input value={p.email} onChange={(e) => change(p.key, { email: e.target.value, editing: true })} />
                            </Entry>
                          )}
                          <Entry label="Phone" problem={problems.phone}>
                            <input value={p.phone} onChange={(e) => change(p.key, { phone: e.target.value, editing: true })} placeholder="98765 43210" />
                          </Entry>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="oa-chosen-empty">Tick the people you selected. They'll wait here until you send.</p>
            )}
            <footer>
              {twice && <Problem>Two people have the same email address.</Problem>}
              {known.length > 0 && <Problem>{known.map((p) => p.name).join(", ")}: already in onboarding.</Problem>}
              {picked.length > 0 && !picked.every(ok) && <Problem>Fix the details marked in red. Candidates verify with exactly these.</Problem>}
              <Button disabled={!ready} onClick={() => setStep("send")}>
                Continue {picked.length > 0 && `with ${picked.length}`} <ArrowRight size={16} />
              </Button>
            </footer>
          </aside>
        </div>
      )}

      {step === "send" && (
        <div className="oa-send">
          <section>
            <h3>Going to {plural(picked.length, "person", "people")}</h3>
            <ul className="oa-faces">
              {picked.map((p) => (
                <li key={p.key} title={`${p.name}, ${p.email}`}>
                  <MiniAvatar name={p.name} size="small" /> {p.name}
                </li>
              ))}
            </ul>
            <Entry label="How long should their links work?" hint="You can give anyone more time later.">
              <Stepper value={days} onChange={setDays} min={1} max={90} unit={days === 1 ? "day" : "days"} label="Days" />
            </Entry>
            <Switch
              icon={Mail}
              checked={email && mailReady}
              disabled={!mailReady}
              onChange={setEmail}
              label="Email everyone their link now"
              hint={mailReady ? "Turn this off to create the links only, and send them later." : "Email isn't ready, so this will create the links only. You can copy each link, or send them later."}
            />
            {!mailReady && (
              <div className="oa-banner amber">
                <AlertTriangle size={18} />
                <div>
                  <p>{data.mail.reason}</p>
                </div>
              </div>
            )}
            <p className="oa-note">
              They'll fill in {plural(data.form.sections, "section")} with {plural(data.form.fields, "question")}, including {plural(data.form.documents, "document")}. Each link works only with that person's own email, phone and a code.
            </p>
            {joining && joining < today && (
              <div className="oa-banner amber" role="status">
                <AlertTriangle size={18} />
                <div>
                  <b>The joining day has passed</b>
                  <p>Their page will still say {longDate(joining)}.</p>
                </div>
                <Button variant="secondary" onClick={onEditDay}>
                  Change the date
                </Button>
              </div>
            )}
            {joining && joining >= today && (
              <p className="oa-note">
                Once their form is in, they see the plan of their joining day, {longDate(joining)}.{" "}
                <button type="button" className="ob-link" onClick={onEditDay}>
                  Change it
                </button>
              </p>
            )}
            {error && <Problem>{error}</Problem>}
            <footer>
              <Button variant="ghost" icon={ArrowLeft} onClick={() => setStep("choose")}>
                Back
              </Button>
              <Button icon={Send} busy={busy} onClick={send}>
                {email && mailReady ? `Send to ${plural(picked.length, "person", "people")}` : `Create ${plural(picked.length, "link")}`}
              </Button>
            </footer>
          </section>
          <section className="oa-send-email">
            <header>
              <h3>The email they'll get</h3>
              <button type="button" className="ob-link" onClick={onEditEmail}>
                <PencilLine size={14} /> Edit the email
              </button>
            </header>
            <EmailPreview mail={data.mail} />
          </section>
        </div>
      )}

      {step === "done" && result && (
        <div className="oa-sent">
          <span className="ob-seal">
            <Send size={32} />
          </span>
          <h2>{!result.created.length ? "Nobody was added" : result.queued ? `${plural(result.queued, "email is", "emails are")} on the way` : `${plural(result.created.length, "link is", "links are")} ready`}</h2>
          <p>
            {result.queued
              ? "You'll see on the Onboarding page when each person opens the link, fills in the form and submits."
              : result.created.length
                ? "Open a person to copy their link, or select people and choose Send link."
                : "See why below."}
          </p>
          {result.skipped.length > 0 && (
            <ul>
              {result.skipped.map((s, i) => (
                <li key={i}>
                  <AlertTriangle size={15} /> <b>{s.name}</b> {s.reason}
                </li>
              ))}
            </ul>
          )}
          <Button onClick={onClose}>See everyone</Button>
        </div>
      )}

      {adding && (
        <div className="ob-again oa-by-hand" role="dialog" aria-modal="true" aria-label="Add someone by hand">
          <form
            className="ob-verify"
            noValidate
            onSubmit={(e) => {
              e.preventDefault();
              saveAdded();
            }}
          >
            <h2>Add someone by hand</h2>
            <p>For a joiner who didn't take an assessment here.</p>
            {[
              ["name", "Full name", "Asha Verma"],
              ["email", "Email", "asha.verma@example.com"],
              ["phone", "Phone number", "98765 43210"],
            ].map(([key, label, example]) => (
              <Entry key={key} label={label} problem={adding.problems?.[key]}>
                <input autoFocus={key === "name"} value={adding[key]} placeholder={example} onChange={(e) => setAdding({ ...adding, [key]: e.target.value, problems: { ...adding.problems, [key]: "" } })} />
              </Entry>
            ))}
            <div className="modal-actions">
              <Button type="button" variant="secondary" onClick={() => setAdding(null)}>
                Cancel
              </Button>
              <Button type="submit" icon={UserPlus}>
                Add to the list
              </Button>
            </div>
          </form>
        </div>
      )}
      {leaving && (
        <Confirm title="Leave without sending?" action="Leave" icon={X} onClose={() => setLeaving(false)} onConfirm={onClose}>
          {plural(picked.length, "person is", "people are")} selected and nothing has been sent. Leaving clears your selection.
        </Confirm>
      )}
    </FullScreen>
  );
}
