// A selected candidate's onboarding page (/onboarding/<link>): verify, fill in the joining
// form (saved as they type), submit, then the ending page.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { BadgeCheck, ClipboardCheck, Clock3, CloudOff, FileLock2, HelpCircle, Laptop, Link2Off, Loader2, LogOut, MailWarning, RefreshCw, Rocket, X } from "lucide-react";
import { Button, Loading, useLayer } from "../ui";
import Chat from "./Chat";
import { documentUrl, request, uploadDocument } from "./client";
import CompanyBrief from "./CompanyBrief";
import FinishPage from "./FinishPage";
import FormFlow, { REVIEW, Welcome } from "./FormFlow";
import { headOver, slideTo } from "./motion";
import { fileProblem } from "./rules";
import Verify from "./Verify";

const linkToken = () => decodeURIComponent(location.pathname.replace(/^\/onboarding\/?/, "").replace(/\/+$/, ""));
const SAVE_AFTER = 1200; // ms of quiet before saving
const UNSURE = [0, 401, 502, 504]; // replies that leave open whether this save, or an earlier try of it, arrived

function Mark() {
  return (
    <span className="ob-mark">
      <img src="/assets/walkwel-logo.png" alt="Walkwel Technology" />
      <i />
      <b>Onboarding</b>
    </span>
  );
}

function Story() {
  const steps = [
    [FileLock2, "Confirm it's you", "Your registered email, your phone and a one-time code."],
    [ClipboardCheck, "Fill in your joining form", "Short steps, saved as you go."],
    [Rocket, "Get ready for day one", "What to bring, who we are, and answers to your questions."],
  ];
  return (
    <section className="ob-story">
      <span className="pill">
        <BadgeCheck size={15} /> For selected candidates only
      </span>
      <h1>
        Your first day <em>starts here.</em>
      </h1>
      <p>Congratulations on making it to Walkwel. A few details from you, and we'll have everything ready before you walk in.</p>
      <div className="ob-badge" aria-hidden="true">
        <span className="ob-badge-clip" />
        <b>WALKWEL</b>
        <span className="ob-badge-face" />
        <i />
        <i />
        <small>
          <Laptop size={12} /> New joiner
        </small>
      </div>
      <ol>
        {steps.map(([Icon, title, text], i) => (
          <li key={title} style={{ "--i": i }}>
            <span>
              <Icon size={18} />
            </span>
            <div>
              <b>{title}</b>
              <small>{text}</small>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Closed({ icon: Icon, title, children, contact, action }) {
  return (
    <div className="ob-verify ob-closed">
      <span className="ob-verify-icon">
        <Icon size={26} />
      </span>
      <h2>{title}</h2>
      <p>{children}</p>
      {action}
      {contact?.email && (
        <p className="ob-contact">
          Need a hand? Write to <a href={`mailto:${contact.email}`}>{contact.email}</a>
          {contact.phone && <> or call {contact.phone}</>}
        </p>
      )}
    </div>
  );
}

function Drawer({ title, onClose, children }) {
  const ref = useRef(null);
  useLayer(ref, onClose);
  return (
    <div className="ob-drawer-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="ob-drawer" role="dialog" aria-modal="true" aria-label={title} ref={ref}>
        <header>
          <h2>{title}</h2>
          <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
            <X size={20} />
          </button>
        </header>
        {children}
      </aside>
    </div>
  );
}

export default function Onboarding() {
  const token = useRef(linkToken()).current;
  const [phase, setPhase] = useState("loading"), // loading | verify | invalid | expired | closed | form | finished | failed
    [contact, setContact] = useState(null),
    [view, setView] = useState(null),
    [failure, setFailure] = useState("");
  const [answers, setAnswers] = useState({}),
    [files, setFiles] = useState({}),
    [uploads, setUploads] = useState({}),
    [messages, setMessages] = useState([]);
  const [step, setStep] = useState(""),
    [started, setStarted] = useState(false),
    [save, setSave] = useState({ state: "saved", at: null }), // saved | waiting | saving | offline | conflict
    [signedOut, setSignedOut] = useState(false),
    [submitting, setSubmitting] = useState(false),
    [submitError, setSubmitError] = useState(""),
    [serverProblems, setServerProblems] = useState({}),
    [justSubmitted, setJustSubmitted] = useState(false),
    [notice, setNotice] = useState(""),
    [help, setHelp] = useState(false),
    [company, setCompany] = useState(null),
    [opening, setOpening] = useState(false),
    [companyError, setCompanyError] = useState("");
  // What the saver works with, always current whatever render it was started from.
  const live = useRef({ answers: {}, revision: 0, version: 0, dirty: false, running: null, unanswered: null, timer: null, stopped: true, tries: 0 }).current;

  useEffect(() => {
    document.title = "Walkwel Onboarding";
    let robots = document.querySelector('meta[name="robots"]');
    if (!robots) {
      robots = document.createElement("meta");
      robots.name = "robots";
      document.head.appendChild(robots);
    }
    robots.content = "noindex, nofollow";
  }, []);

  const load = useCallback(
    async ({ keepStep = false } = {}) => {
      const me = await request("/me");
      setView(me);
      setContact(me.contact);
      setMessages(me.messages);
      if (me.state === "finished") {
        live.stopped = true;
        setPhase("finished");
        return me;
      }
      clearTimeout(live.timer);
      Object.assign(live, { answers: me.answers, revision: me.revision, version: me.form_version, dirty: false, unanswered: null, stopped: false, tries: 0 });
      setAnswers(me.answers);
      setFiles(me.files);
      setSave({ state: "saved", at: null });
      setServerProblems({});
      setSubmitError("");
      setStep((current) =>
        keepStep && (current === REVIEW || me.form.sections.some((s) => s.id === current)) ? current : me.form.sections[0].id,
      );
      setStarted((was) => was || me.status !== "invited");
      setPhase("form");
      return me;
    },
    [live],
  );

  const open = useCallback(async () => {
    setPhase("loading");
    try {
      if (!token) return setPhase("invalid");
      const answer = await request("/open", { method: "POST", body: { token } });
      setContact(answer.contact);
      if (answer.state !== "open") return setPhase(answer.state);
      if (answer.signed_in) return await load();
      return setPhase("verify");
    } catch (e) {
      if (e.status === 401) return setPhase("verify");
      setFailure(e.message);
      return setPhase("failed");
    }
  }, [token, load]);
  useEffect(() => {
    open();
  }, [open]);

  // ---------------------------------------------------------------- saving as they type

  const flush = useCallback(
    (options = {}) => {
      clearTimeout(live.timer);
      const rest = () => (live.dirty && !live.stopped ? flush(options) : undefined);
      if (live.running) return live.running.then(rest);
      if (!live.dirty || live.stopped) return Promise.resolve();
      live.dirty = false;
      setSave((s) => ({ ...s, state: "saving" }));
      // A save that got no reply may have arrived all the same. It is sent again just as it was, so
      // that the server can tell, and then what was typed since.
      const again = live.unanswered,
        sent = again || { answers: live.answers, revision: live.revision, form_version: live.version };
      live.unanswered = null;
      live.running = request("/answers", { method: "PUT", body: sent, keepalive: options.keepalive })
        .then((result) => {
          live.revision = result.revision;
          live.tries = 0;
          if (again && again.answers !== live.answers) live.dirty = true;
          setSave({ state: live.dirty ? "waiting" : "saved", at: result.saved_at });
          if (result.form_version !== live.version && !live.dirty) {
            setNotice("Our HR team has just updated this form. Your answers are safe; please look for anything new.");
            return load({ keepStep: true });
          }
          return undefined;
        })
        .catch((e) => {
          live.dirty = true;
          if (UNSURE.includes(e.status)) live.unanswered = sent;
          if (e.status === 401) {
            live.stopped = true;
            setSignedOut(true);
          } else if (e.status === 409) {
            live.stopped = true;
            setSave((s) => ({ ...s, state: "conflict", message: e.message }));
          } else if (e.status === 403) {
            live.stopped = true;
            open();
          } else {
            live.tries += 1;
            setSave((s) => ({ ...s, state: "offline" }));
            clearTimeout(live.timer);
            live.timer = setTimeout(() => flush().catch(() => {}), Math.min(30_000, 2000 * 2 ** live.tries));
          }
          throw e;
        })
        .finally(() => {
          live.running = null;
          if (live.dirty && !live.stopped && !live.tries) {
            clearTimeout(live.timer);
            live.timer = setTimeout(() => flush().catch(() => {}), SAVE_AFTER);
          }
        });
      return again ? live.running.then(rest) : live.running;
    },
    [live, load, open],
  );

  const change = useCallback(
    (id, value) => {
      const next = { ...live.answers, [id]: value };
      // A field kept "the same as" this one follows it.
      for (const section of view?.form?.sections || [])
        for (const field of section.fields)
          if (field.same_as === id && live.answers[id] && live.answers[field.id] === live.answers[id]) next[field.id] = value;
      live.answers = next;
      live.dirty = true;
      setAnswers(next);
      setServerProblems((p) => {
        const rest = Object.fromEntries(Object.entries(p).filter(([key]) => key.split(".")[0] !== id));
        return Object.keys(rest).length === Object.keys(p).length ? p : rest;
      });
      if (live.stopped) return;
      setSave((s) => (s.state === "offline" ? s : { ...s, state: "waiting" }));
      clearTimeout(live.timer);
      live.timer = setTimeout(() => flush().catch(() => {}), SAVE_AFTER);
    },
    [live, flush, view],
  );

  useEffect(() => {
    if (phase !== "form") return undefined;
    const hidden = () => document.visibilityState === "hidden" && flush({ keepalive: JSON.stringify(live.answers).length < 60_000 }).catch(() => {});
    const online = () => flush().catch(() => {});
    const leaving = (e) => {
      if (live.dirty || live.running) e.preventDefault();
    };
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("online", online);
    window.addEventListener("beforeunload", leaving);
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("online", online);
      window.removeEventListener("beforeunload", leaving);
    };
  }, [phase, flush, live]);

  // ---------------------------------------------------------------- documents

  const transfers = useRef({}).current;
  const setUpload = (field, key, changes) =>
    setUploads((all) => ({
      ...all,
      [field]: changes === null ? (all[field] || []).filter((u) => u.key !== key) : (all[field] || []).map((u) => (u.key === key ? { ...u, ...changes } : u)),
    }));
  const addFiles = (field, rows) =>
    setFiles((all) => {
      const known = all[field.id] || [];
      return { ...all, [field.id]: [...known, ...rows.filter((row) => !known.some((f) => f.id === row.id))] };
    });
  const upload = (field, list, cut) => {
    // Earlier refusals clear once someone tries again.
    setUploads((all) => ({ ...all, [field.id]: (all[field.id] || []).filter((u) => !u.error) }));
    if (cut) setNotice(`Only the first ${list.length === 1 ? "file was" : `${list.length} files were`} added: this question takes up to ${field.max_files}.`);
    for (const file of list) {
      const key = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      const problem = fileProblem(field, file);
      setUploads((all) => ({ ...all, [field.id]: [...(all[field.id] || []), { key, name: file.name, progress: 0, error: problem }] }));
      if (problem) continue;
      const transfer = uploadDocument(field.id, file, (progress) => setUpload(field.id, key, { progress }));
      transfers[key] = transfer;
      transfer.done
        .then((row) => {
          setUpload(field.id, key, null);
          addFiles(field, [row]);
        })
        .catch(async (e) => {
          if (e.status === -1) return;
          if (e.status === 401) {
            live.stopped = true;
            setSignedOut(true);
          }
          // A document may have arrived although the reply didn't: show what the server has.
          if ([0, 409].includes(e.status)) {
            const rows = await request("/me").then((me) => me.files?.[field.id] || [], () => []);
            addFiles(field, rows);
            if (!e.status && rows.some((row) => row.name === file.name && row.size === file.size)) return setUpload(field.id, key, null);
          }
          return setUpload(field.id, key, { error: e.message });
        })
        .finally(() => delete transfers[key]);
    }
  };
  const cancelUpload = (field, key) => {
    transfers[key]?.cancel();
    setUpload(field.id, key, null);
  };
  const removeFile = async (field, file) => {
    try {
      await request(`/files/${file.id}`, { method: "DELETE" });
    } catch (e) {
      if (e.status === 401) {
        live.stopped = true;
        setSignedOut(true);
      }
      if (e.status !== 404) return setNotice(e.message);
    }
    return setFiles((all) => ({ ...all, [field.id]: (all[field.id] || []).filter((f) => f.id !== file.id) }));
  };

  // ---------------------------------------------------------------- finishing

  const submit = async () => {
    setSubmitting(true);
    setSubmitError("");
    try {
      await flush();
      await request("/submit", { method: "POST", body: { answers: live.answers, revision: live.revision, form_version: live.version } });
      live.stopped = true;
      setJustSubmitted(true);
      await load();
      window.scrollTo(0, 0);
    } catch (e) {
      if (e.status === 401) {
        live.stopped = true;
        setSignedOut(true);
      } else if (e.status === 422 && e.detail?.problems) setServerProblems(e.detail.problems);
      else if (e.status === 409) {
        setNotice(e.message);
        await load({ keepStep: true }).catch(() => {});
      }
      setSubmitError(e.message);
    } finally {
      setSubmitting(false);
    }
  };

  // Signed out in the middle: verifying again carries on with exactly what's on screen.
  const backAgain = async () => {
    try {
      const me = await request("/me");
      setSignedOut(false);
      if (me.state === "finished") return load();
      if (me.revision !== live.revision && !live.unanswered) {
        setSave((s) => ({ ...s, state: "conflict", message: "This form was changed in another tab or on another device. Load the latest version to carry on." }));
        return undefined;
      }
      live.stopped = false;
      setFiles(me.files);
      return flush().catch(() => {});
    } catch (e) {
      setNotice(e.message);
      return undefined;
    }
  };

  const send = async (body) => {
    try {
      setMessages((await request("/messages", { method: "POST", body: { body } })).messages);
    } catch (e) {
      if (e.status === 401) setSignedOut(true);
      throw e;
    }
  };
  // New replies appear without reloading the page. One counts as read once it could be read: on the
  // ending page the questions come last, so not before they are on screen.
  const questions = useRef(null);
  const [asking, setAsking] = useState(false);
  useEffect(() => {
    if (phase !== "finished") return undefined;
    const watcher = new IntersectionObserver(([entry]) => setAsking(entry.isIntersecting), { rootMargin: "0px 0px -160px 0px" });
    watcher.observe(questions.current);
    return () => {
      watcher.disconnect();
      setAsking(false);
    };
  }, [phase]);
  const watching = phase === "finished" || help,
    reading = asking || help;
  useEffect(() => {
    if (!["form", "finished"].includes(phase) || signedOut) return undefined;
    const look = async () => {
      if (document.visibilityState === "hidden") return;
      try {
        setMessages((await request("/messages")).messages);
      } catch (e) {
        if (e.status === 401) setSignedOut(true);
      }
    };
    const timer = setInterval(look, watching ? 20_000 : 60_000);
    return () => clearInterval(timer);
  }, [phase, signedOut, watching]);
  const unread = messages.filter((m) => m.sender === "hr" && !m.read).length;
  useEffect(() => {
    if (!reading || !unread || signedOut) return;
    request("/messages/read", { method: "POST" })
      .then(() => setMessages((all) => all.map((m) => (m.sender === "hr" ? { ...m, read: true } : m))))
      .catch(() => {});
  }, [reading, unread, signedOut]);

  const openCompany = async () => {
    if (opening) return;
    setOpening(true);
    setCompanyError("");
    try {
      setCompany(await request("/company"));
    } catch (e) {
      if (e.status === 401) setSignedOut(true);
      else setCompanyError(e.message);
    } finally {
      setOpening(false);
    }
  };
  const leave = async () => {
    try {
      await flush();
    } catch {
      return; // the save message says why; never sign out with something unsaved
    }
    live.stopped = true;
    await request("/logout", { method: "POST" }).catch(() => {});
    setView(null);
    setStarted(false);
    setPhase("verify");
  };

  // ---------------------------------------------------------------- what's on screen

  if (["form", "finished"].includes(phase)) {
    const form = phase === "form";
    return (
      <div className={`ob ob-inside${form ? "" : " ob-done"}`}>
        <header className="ob-bar-top">
          <Mark />
          {form && started && <SaveState save={save} onRetry={() => flush().catch(() => {})} />}
          <div>
            <button type="button" className="ob-top-button" onClick={() => (form ? setHelp(true) : slideTo(questions.current, null, headOver(questions.current) + 20))}>
              <HelpCircle size={17} /> <span>Ask HR</span>
              {unread > 0 && <em aria-label={unread === 1 ? "1 new reply" : `${unread} new replies`}>{unread}</em>}
            </button>
            <button type="button" className="ob-top-button" onClick={leave}>
              <LogOut size={16} /> <span>Sign out</span>
            </button>
          </div>
        </header>
        {notice && (
          <div className="ob-notice" role="status">
            <span>{notice}</span>
            <button type="button" aria-label="Dismiss" onClick={() => setNotice("")}>
              <X size={16} />
            </button>
          </div>
        )}
        {save.state === "conflict" && form && (
          <div className="ob-notice amber" role="alert">
            <span>{save.message}</span>
            <Button variant="secondary" icon={RefreshCw} onClick={() => load({ keepStep: true }).catch((e) => setNotice(e.message))}>
              Load the latest
            </Button>
          </div>
        )}
        <div className="ob-box">
          {form ? (
          started ? (
            <FormFlow
              form={view.form}
              answers={answers}
              onAnswer={change}
              files={files}
              uploads={uploads}
              onUpload={upload}
              onCancelUpload={cancelUpload}
              onRemoveFile={removeFile}
              documentUrl={documentUrl}
              today={view.today}
              step={step}
              onStep={(id) => {
                setStep(id);
                flush().catch(() => {});
              }}
              onSubmit={submit}
              submitting={submitting}
              submitError={submitError}
              serverProblems={serverProblems}
              deadlineText={view.deadline_text}
              changesNote={view.changes_note}
            />
          ) : (
            <Welcome
              firstName={view.first_name}
              form={view.form}
              deadlineText={view.deadline_text}
              onStart={() => {
                setStarted(true);
                window.scrollTo(0, 0);
              }}
            />
          )
        ) : (
          <FinishPage
            finish={view.finish}
            day={view.day}
            questions={questions}
            submittedAt={view.submitted_at}
            justSubmitted={justSubmitted}
            messages={messages}
            onSend={send}
            onOpenCompany={openCompany}
            opening={opening}
            companyError={companyError}
            contact={contact}
          />
          )}
        </div>
        {help && (
          <Drawer title="Ask our HR team" onClose={() => setHelp(false)}>
            <Chat
              messages={messages}
              mine="candidate"
              themName="Walkwel HR"
              onSend={send}
              placeholder="Type your question…"
              sendLabel="Ask HR"
              emptyTitle="Stuck on something?"
              emptyText="Ask here. We'll reply on this page and by email."
            />
          </Drawer>
        )}
        {company && <CompanyBrief company={company} reader={`${view.person.name} · ${view.person.email}`} onClose={() => setCompany(null)} />}
        {signedOut && (
          <div className="ob-again" role="dialog" aria-modal="true" aria-label="Verify your email again">
            <Verify token={token} onVerified={backAgain} notice="You've been signed out for your security. Everything on this page is still here: verify again to carry on." />
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="ob ob-outside">
      <header className="ob-bar-top">
        <Mark />
        <span className="ob-safe">
          <FileLock2 size={15} /> Private and encrypted
        </span>
      </header>
      <div className="ob-front">
        <Story />
        <section className="ob-front-card">
          {phase === "loading" && <Loading label="Opening your invitation…" />}
          {phase === "verify" && <Verify token={token} onVerified={() => load().catch((e) => (setFailure(e.message), setPhase("failed")))} />}
          {phase === "invalid" && (
            <Closed icon={Link2Off} title="This link isn't valid" contact={contact}>
              Open the latest link in your onboarding email, exactly as you received it. If someone forwarded it to you, it won't work for you.
            </Closed>
          )}
          {phase === "expired" && (
            <Closed icon={Clock3} title="This link has expired" contact={contact}>
              Ask our HR team for more time. Anything you've already filled in is still saved.
            </Closed>
          )}
          {phase === "closed" && (
            <Closed icon={MailWarning} title="This link is switched off" contact={contact}>
              Our HR team has closed this link. Contact them if you think that's a mistake.
            </Closed>
          )}
          {phase === "failed" && (
            <Closed
              icon={CloudOff}
              title="We couldn't open this page"
              contact={contact}
              action={
                <Button icon={RefreshCw} onClick={open}>
                  Try again
                </Button>
              }
            >
              {failure}
            </Closed>
          )}
        </section>
      </div>
    </div>
  );
}

function SaveState({ save, onRetry }) {
  if (save.state === "conflict") return <span className="ob-save" />;
  if (save.state === "offline")
    return (
      <button type="button" className="ob-save offline" onClick={onRetry}>
        <CloudOff size={15} /> Not saved yet · Retry
      </button>
    );
  return (
    <span className={`ob-save ${save.state}`} role="status">
      {save.state === "saved" ? <BadgeCheck size={15} /> : <Loader2 size={15} className="spin" />}
      {save.state === "saved" ? "All changes saved" : "Saving…"}
    </span>
  );
}
