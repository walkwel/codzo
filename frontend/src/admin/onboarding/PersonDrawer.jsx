// One person: everything they filled in and uploaded, their questions, what happened when,
// and every action HR can take.
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BadgeCheck,
  BellRing,
  CalendarPlus,
  Copy,
  Download,
  Eye,
  FileArchive,
  FileText,
  FolderOpen,
  KeyRound,
  Link2,
  Link2Off,
  LockKeyholeOpen,
  MessageCircleQuestion,
  MoreHorizontal,
  PencilLine,
  RotateCcw,
  Send,
  StickyNote,
  Trash2,
  X,
} from "lucide-react";
import { api, downloadFile } from "../../api";
import { emailProblem, phoneProblem } from "../../candidateForm";
import { Badge, Button, Loading, MiniAvatar, useLayer } from "../../ui";
import { formatBytes, plural } from "../common";
import Chat from "../../onboarding/Chat";
import { sectionIcon } from "../../onboarding/icons";
import { Confirm, Entry, Over, Problem, STATUS, Stepper, relative, when } from "./parts";

const EVENTS = {
  added: "Added to onboarding",
  email: "Emailed",
  opened: "Opened their link",
  code_sent: "Asked for a code",
  verified: "Verified their email",
  wrong_details: "Tried an email or phone that doesn't match",
  wrong_code: "Entered a wrong code",
  locked: "Sign-in paused for 30 minutes",
  unlocked: "Sign-in allowed again",
  started: "Started the form",
  uploaded: "Uploaded a document",
  removed_file: "Removed a document",
  submitted: "Submitted the form",
  resubmitted: "Submitted again, with changes",
  read_company: "Read the company brief",
  asked: "Asked a question",
  replied: "Answered a question",
  question_closed: "Marked the conversation as settled",
  question_reopened: "Reopened the conversation",
  approved: "Approved the form",
  changes: "Asked for changes",
  edited: "Edited their details",
  extended: "Gave more time",
  closed: "Switched the link off",
  reopened_link: "Switched the link on",
  new_link: "Made a new link",
  link_copied: "Copied the link",
  downloaded: "Downloaded",
  viewed: "Viewed a document",
};
const ALARMING = new Set(["wrong_details", "wrong_code", "locked"]);
const fileUrl = (id, download) => `/api/platform/admin/onboarding/files/${id}${download ? "?download=true" : ""}`;

function Document({ file, onLook }) {
  const image = ["jpg", "png"].includes(file.kind);
  const seen = image || file.kind === "pdf";
  return (
    <div className="oa-doc">
      {image ? (
        <button type="button" className="oa-doc-face" aria-label={`Look at ${file.name}`} onClick={() => onLook(file)}>
          <img src={fileUrl(file.id)} alt="" loading="lazy" />
        </button>
      ) : (
        <span className="oa-doc-face">
          <FileText size={22} />
        </span>
      )}
      <span>
        <b title={file.name}>{file.name}</b>
        <small>
          {file.kind.toUpperCase()} · {formatBytes(file.size)}
        </small>
      </span>
      {seen && !image && (
        <a className="icon-btn" href={fileUrl(file.id)} target="_blank" rel="noreferrer" aria-label={`View ${file.name}`}>
          <Eye size={17} />
        </a>
      )}
      <a className="icon-btn" href={fileUrl(file.id, true)} aria-label={`Download ${file.name}`}>
        <Download size={17} />
      </a>
    </div>
  );
}

function Answer({ item, onLook }) {
  if (item.files?.length)
    return (
      <div className="oa-docs">
        {item.files.map((f) => (
          <Document key={f.id} file={f} onLook={onLook} />
        ))}
      </div>
    );
  if (item.rows?.length)
    return (
      <ul className="oa-rows">
        {item.rows.map((row, i) => (
          <li key={i}>
            {item.columns
              .filter((c) => row[c.id])
              .map((c) => (
                <span key={c.id}>
                  <small>{c.label}</small>
                  {row[c.id]}
                </span>
              ))}
          </li>
        ))}
      </ul>
    );
  return item.value ? <span className={item.na ? "oa-na" : ""}>{item.value}</span> : <em>{item.required ? "Not filled in yet" : "Left empty"}</em>;
}

export default function PersonDrawer({ id, mail, linkDays, onClose, onChanged, onDeleted, onToast }) {
  const ref = useRef(null);
  const [person, setPerson] = useState(null),
    [error, setError] = useState(""),
    [tab, setTab] = useState("details"),
    [menu, setMenu] = useState(false),
    [dialog, setDialog] = useState(""),
    [text, setText] = useState(""),
    [days, setDays] = useState(linkDays),
    [edit, setEdit] = useState(null),
    [busy, setBusy] = useState(""),
    [problem, setProblem] = useState(""),
    [look, setLook] = useState(null),
    [note, setNote] = useState("");
  useLayer(ref, () => (look ? setLook(null) : menu ? setMenu(false) : onClose()));
  const base = `/admin/onboarding/people/${id}`;
  const load = useCallback(async () => {
    try {
      const answer = await api(base);
      setPerson((old) => {
        if (!old) setNote(answer.note || "");
        return answer;
      });
      setError("");
      return answer;
    } catch (e) {
      setError(e.message);
      return null;
    }
  }, [base]);
  useEffect(() => {
    load().then((answer) => {
      if (!answer) return;
      if (answer.unread) setTab("questions");
      onChanged(); // opening a new form marks it as seen
    });
    const timer = setInterval(load, 20_000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load]);
  const unread = person?.unread || 0;
  useEffect(() => {
    if (tab !== "questions" || !unread) return;
    api(`${base}/messages/read`, { method: "POST" })
      .then(() => {
        setPerson((p) => ({ ...p, unread: 0 }));
        onChanged();
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, unread, base]);

  // Runs one action, then shows the result everywhere.
  const run = async (name, work, done) => {
    setBusy(name);
    setProblem("");
    try {
      const answer = await work();
      setDialog("");
      setMenu(false);
      await load();
      onChanged();
      const said = typeof done === "function" ? done(answer) : done;
      if (said) onToast(typeof said === "string" ? { text: said } : said);
    } catch (e) {
      if (dialog) setProblem(e.message);
      else onToast({ tone: "rose", text: e.message });
      if (e.detail?.fields) setEdit((x) => x && { ...x, problems: e.detail.fields });
    } finally {
      setBusy("");
    }
  };
  const post = (path, body) => api(base + path, { method: "POST", body });
  const openDialog = (name) => {
    setMenu(false);
    setProblem("");
    setText("");
    if (name === "edit") setEdit({ name: person.name, email: person.email, phone: person.phone, problems: {} });
    setDialog(name);
  };
  const mailTo = (reminder) =>
    run(reminder ? "remind" : "send", () => api("/admin/onboarding/send", { method: "POST", body: { ids: [id], reminder } }), (r) => (r.queued ? `${reminder ? "Reminder" : "Email"} on its way to ${person.email}.` : { tone: "rose", text: r.skipped[0]?.reason || "Nothing was sent." }));
  const copy = () =>
    run(
      "copy",
      async () => {
        const { link } = await post("/link");
        try {
          await navigator.clipboard.writeText(link);
          return "";
        } catch {
          return link; // no clipboard on a plain http address, or the browser said no
        }
      },
      (link) => {
        if (!link) return "Link copied. It still needs their own email, phone and a code.";
        setText(link);
        setDialog("link");
        return "";
      },
    );
  const saveNote = async () => {
    if (note === (person.note || "")) return;
    try {
      const saved = await api(`${base}/note`, { method: "PUT", body: { note } });
      setPerson((p) => ({ ...p, note: saved.note }));
      onToast({ text: "Note saved." });
    } catch (e) {
      onToast({ tone: "rose", text: e.message });
    }
  };
  const remove = async () => {
    setBusy("delete");
    try {
      await api(base, { method: "DELETE" });
      onToast({ text: `Everything ${person.name} gave us has been deleted.` });
      onDeleted(id);
    } catch (e) {
      setProblem(e.message);
      setBusy("");
    }
  };

  const finished = person && ["submitted", "approved"].includes(person.status);
  const { done = 0, total = 0 } = person?.progress || {};
  const percent = finished ? 100 : total ? Math.round((done / total) * 100) : 0;
  return (
    <Over>
      <div className="ob-drawer-back oa-drawer-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <aside className="ob-drawer oa-person" role="dialog" aria-modal="true" aria-label={person ? person.name : "Loading"} ref={ref}>
          <button type="button" className="icon-btn oa-person-close" aria-label="Close" onClick={onClose}>
            <X size={21} />
          </button>
          {error && !person && <Problem>{error}</Problem>}
          {!person && !error && <Loading label="Opening…" />}
          {person && (
            <>
              <header className="oa-person-head">
                <MiniAvatar name={person.name} />
                <div>
                  <h2>{person.name}</h2>
                  <p>
                    <a href={`mailto:${person.email}`}>{person.email}</a> · <a href={`tel:${person.phone}`}>{person.phone}</a>
                  </p>
                  <p>{[person.roll_number, person.course, person.assessment_title].filter(Boolean).join(" · ")}</p>
                </div>
                <Badge tone={STATUS[person.status].tone}>{STATUS[person.status].label}</Badge>
              </header>
              <div className="oa-person-actions">
                {person.status === "submitted" && (
                  <Button icon={BadgeCheck} busy={busy === "approve"} onClick={() => run("approve", () => post("/approve"), `${person.name}'s form is approved.`)}>
                    Approve
                  </Button>
                )}
                {finished ? (
                  <Button variant="secondary" icon={PencilLine} onClick={() => openDialog("changes")}>
                    Ask for changes
                  </Button>
                ) : (
                  <Button icon={BellRing} disabled={!mail.ready} title={mail.ready ? undefined : mail.reason} busy={busy === "remind" || busy === "send"} onClick={() => mailTo(person.emails_sent > 0)}>
                    {person.emails_sent > 0 ? "Send a reminder" : "Send the link"}
                  </Button>
                )}
                <Button variant="secondary" icon={FileText} busy={busy === "pdf"} onClick={() => run("pdf", () => downloadFile(`${base}/form.pdf`, "joining-form.pdf"))}>
                  Form PDF
                </Button>
                <Button variant="secondary" icon={FileArchive} busy={busy === "zip"} onClick={() => run("zip", () => downloadFile(`/admin/onboarding/export.zip?ids=${id}`, "onboarding.zip", 600_000))}>
                  Everything (ZIP)
                </Button>
                <div className="oa-more">
                  <button type="button" className="icon-btn" aria-label="More actions" aria-expanded={menu} onClick={() => setMenu((m) => !m)}>
                    <MoreHorizontal size={20} />
                  </button>
                  {menu && (
                    <div role="menu">
                      <button type="button" role="menuitem" onClick={copy}>
                        <Copy size={16} /> Copy their link
                      </button>
                      <button type="button" role="menuitem" disabled={!mail.ready} onClick={() => mailTo(false)}>
                        <Send size={16} /> Send the link again
                      </button>
                      <button type="button" role="menuitem" onClick={() => openDialog("extend")}>
                        <CalendarPlus size={16} /> Give more time
                      </button>
                      {person.locked && (
                        <button type="button" role="menuitem" onClick={() => run("unlock", () => post("/access/unlock"), `${person.name} can try again now.`)}>
                          <LockKeyholeOpen size={16} /> Allow sign-in now
                        </button>
                      )}
                      <button type="button" role="menuitem" onClick={() => openDialog("new-link")}>
                        <KeyRound size={16} /> Replace the link
                      </button>
                      {person.link === "closed" ? (
                        <button type="button" role="menuitem" onClick={() => run("open", () => post("/access/open"), "The link works again.")}>
                          <Link2 size={16} /> Switch the link on
                        </button>
                      ) : (
                        <button type="button" role="menuitem" onClick={() => openDialog("close")}>
                          <Link2Off size={16} /> Switch the link off
                        </button>
                      )}
                      <button type="button" role="menuitem" onClick={() => openDialog("edit")}>
                        <PencilLine size={16} /> Edit name, email or phone
                      </button>
                      <button type="button" role="menuitem" className="danger" onClick={() => openDialog("delete")}>
                        <Trash2 size={16} /> Delete this person
                      </button>
                    </div>
                  )}
                </div>
              </div>
              {(person.locked || person.link !== "open" || person.email_status === "failed") && !(finished && person.link === "expired") && (
                <div className={`oa-banner ${person.locked || person.email_status === "failed" ? "rose" : "amber"}`}>
                  <AlertTriangle size={18} />
                  <div>
                    <p>
                      {person.locked
                        ? "Sign-in is paused after too many wrong tries. It opens again within 30 minutes, or you can allow it now from the menu."
                        : person.link === "closed"
                          ? "This link is switched off, so this person can't open their page."
                          : person.link === "expired"
                            ? `This link stopped working ${relative(person.expires_at)}. Give more time to open it again.`
                            : `The last email couldn't be sent. ${person.email_error}`}
                    </p>
                  </div>
                </div>
              )}
              <div className="oa-tabs" role="tablist">
                {[
                  ["details", "Details & documents"],
                  ["questions", "Questions"],
                  ["activity", "Activity"],
                ].map(([key, label]) => (
                  <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? "on" : ""} onClick={() => setTab(key)}>
                    {label}
                    {key === "questions" && person.messages.length > 0 && <span className={person.unread ? "hot" : ""}>{person.unread || person.messages.length}</span>}
                  </button>
                ))}
              </div>
              <div className="oa-person-body">
                {tab === "details" && (
                  <>
                    <dl className="oa-facts">
                      <div>
                        <dt>Form</dt>
                        <dd>{finished ? `Submitted ${when(person.submitted_at)}` : total ? `${percent}% filled in (${done} of ${total})` : "Not started"}</dd>
                      </div>
                      <div>
                        <dt>{person.status === "approved" ? "Approved" : "Link works until"}</dt>
                        <dd>{person.status === "approved" ? `${when(person.approved_at)}${person.approved_by ? ` by ${person.approved_by}` : ""}` : when(person.expires_at)}</dd>
                      </div>
                      <div>
                        <dt>Last seen</dt>
                        <dd>{person.last_active_at ? relative(person.last_active_at) : "Not yet"}</dd>
                      </div>
                    </dl>
                    <div className="oa-hr-note">
                      <label htmlFor="oa-note">
                        <StickyNote size={15} /> Private note <small>Only HR sees this</small>
                      </label>
                      <textarea id="oa-note" rows={2} maxLength={4000} value={note} placeholder="Add a note for your team…" onChange={(e) => setNote(e.target.value)} onBlur={saveNote} />
                    </div>
                    {person.status === "changes" && person.changes_note && (
                      <div className="oa-banner gold">
                        <PencilLine size={18} />
                        <div>
                          <b>You asked for these changes</b>
                          <p>{person.changes_note}</p>
                        </div>
                      </div>
                    )}
                    {person.unreadable && <Problem>{person.unreadable}</Problem>}
                    {person.sections.map((section) => {
                      const Icon = sectionIcon(section.icon);
                      return (
                        <section className="oa-section" key={section.id}>
                          <h3>
                            <Icon size={17} /> {section.title}
                          </h3>
                          <dl>
                            {section.items.map((item) => (
                              <div key={item.id} className={item.rows?.length || item.files?.length > 1 ? "wide" : ""}>
                                <dt>{item.label}</dt>
                                <dd>
                                  <Answer item={item} onLook={setLook} />
                                </dd>
                              </div>
                            ))}
                          </dl>
                        </section>
                      );
                    })}
                    {person.other_files.length > 0 && (
                      <section className="oa-section">
                        <h3>
                          <FolderOpen size={17} /> Documents for questions you've since removed
                        </h3>
                        <div className="oa-docs">
                          {person.other_files.map((f) => (
                            <Document key={f.id} file={f} onLook={setLook} />
                          ))}
                        </div>
                      </section>
                    )}
                    {!person.sections.length && !person.unreadable && (
                      <div className="oa-none">
                        <FileText size={28} />
                        <b>Nothing filled in yet</b>
                        <span>Their answers and documents will appear here as they go.</span>
                      </div>
                    )}
                  </>
                )}
                {tab === "questions" && (
                  <Chat
                    messages={person.messages}
                    mine="hr"
                    themName={person.name}
                    onSend={async (body) => {
                      const answer = await post("/messages", { body });
                      setPerson((p) => ({ ...p, messages: answer.messages, question_status: "answered", unread: 0 }));
                      onChanged();
                      onToast({ text: answer.emailed ? "Reply sent. They'll get it by email too." : "Reply saved. They'll see it on their page." });
                    }}
                    placeholder={`Reply to ${person.name.split(" ")[0]}…`}
                    sendLabel="Send reply"
                    emptyTitle="No questions from them"
                    emptyText="You can still write to them here. They'll see it on their page and by email."
                  />
                )}
                {tab === "activity" && (
                  <ol className="oa-events">
                    {person.events.map((event) => (
                      <li key={event.id} className={ALARMING.has(event.kind) ? "alarm" : event.actor ? "hr" : ""}>
                        <b>{EVENTS[event.kind] || event.kind}</b>
                        {event.detail && <span>{event.detail}</span>}
                        <small>
                          {when(event.created_at)}
                          {event.actor ? ` · ${event.actor}` : event.ip ? ` · from ${event.ip}` : ""}
                        </small>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            </>
          )}
        </aside>
      </div>
      {look && (
        <div className="oa-look" role="dialog" aria-modal="true" aria-label={look.name} onClick={() => setLook(null)}>
          <img src={fileUrl(look.id)} alt={look.name} />
          <span>
            {look.name}
            <button type="button" aria-label="Close picture" onClick={() => setLook(null)}>
              <X size={18} />
            </button>
          </span>
        </div>
      )}
      {dialog === "changes" && (
        <Confirm title="Ask for changes" action="Reopen and send" icon={RotateCcw} busy={busy === "changes"} error={problem} onClose={() => setDialog("")} onConfirm={() => run("changes", () => post("/reopen", { note: text }), (r) => (r.emailed ? `${person.name} has been asked to make the change.` : { tone: "amber", text: "The form is open again, but no email was sent. Tell them another way." }))}>
          <Entry label="What should they correct?" hint={`Their form opens again with every answer kept. ${person.name.split(" ")[0]} gets this by email and sees it on the form.`}>
            <textarea rows={4} autoFocus maxLength={2000} value={text} placeholder="Your Aadhaar photo is blurred. Please upload a clearer one." onChange={(e) => setText(e.target.value)} />
          </Entry>
        </Confirm>
      )}
      {dialog === "extend" && (
        <Confirm title="Give more time" action="Extend the link" icon={CalendarPlus} busy={busy === "extend"} error={problem} onClose={() => setDialog("")} onConfirm={() => run("extend", () => api("/admin/onboarding/extend", { method: "POST", body: { ids: [id], days } }), `The link works for ${plural(days, "more day", "more days")}.`)}>
          <Entry label="Counting from now">
            <Stepper value={days} onChange={setDays} min={1} max={90} unit={days === 1 ? "day" : "days"} label="Days" />
          </Entry>
        </Confirm>
      )}
      {dialog === "link" && (
        <Confirm title={`${person.name.split(" ")[0]}'s link`} action="Done" icon={Link2} onClose={() => setDialog("")} onConfirm={() => setDialog("")}>
          <Entry label="Select the link and copy it" hint="Your browser didn't let us copy it for you. The link still needs their own email, phone and a code.">
            <input readOnly value={text} onFocus={(e) => e.target.select()} onClick={(e) => e.target.select()} />
          </Entry>
        </Confirm>
      )}
      {dialog === "new-link" && (
        <Confirm title="Replace the link?" action="Make a new link" icon={KeyRound} busy={busy === "new-link"} error={problem} onClose={() => setDialog("")} onConfirm={() => run("new-link", () => post("/new-link"), "The old link has stopped working. Send the new one when you're ready.")}>
          Use this if the link reached the wrong person. The old link stops working at once and anyone using it is signed out. Their answers are kept.
        </Confirm>
      )}
      {dialog === "close" && (
        <Confirm title="Switch the link off?" action="Switch off" icon={Link2Off} busy={busy === "close"} error={problem} onClose={() => setDialog("")} onConfirm={() => run("close", () => post("/access/close"), "The link is switched off.")}>
          {person.name} is signed out and can't open their page until you switch it on again. Nothing is deleted.
        </Confirm>
      )}
      {dialog === "delete" && (
        <Confirm title={`Delete ${person.name}?`} action="Delete everything" danger icon={Trash2} busy={busy === "delete"} error={problem} onClose={() => setDialog("")} onConfirm={remove}>
          This permanently deletes their answers, documents, questions and history from onboarding. Their assessment results are not affected. Download what you need first: this can't be undone.
        </Confirm>
      )}
      {dialog === "edit" && edit && (
        <Confirm
          title="Edit their details"
          action="Save details"
          icon={PencilLine}
          busy={busy === "edit"}
          error={Object.keys(edit.problems).length ? "" : problem}
          onClose={() => setDialog("")}
          onConfirm={() => {
            const problems = { email: emailProblem(edit.email), phone: phoneProblem(edit.phone), name: edit.name.trim().length < 2 ? "Enter the person's full name." : "" };
            if (Object.values(problems).some(Boolean)) return setEdit({ ...edit, problems });
            return run("edit", () => api(base, { method: "PUT", body: { name: edit.name, email: edit.email, phone: edit.phone } }), (r) => (r.new_link ? "Saved. Their old link stopped working: send the new one now." : "Details saved."));
          }}
        >
          <Entry label="Full name" problem={edit.problems.name}>
            <input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value, problems: {} })} />
          </Entry>
          <Entry label="Email" problem={edit.problems.email} hint="Changing the email makes a new link and stops the old one.">
            <input value={edit.email} onChange={(e) => setEdit({ ...edit, email: e.target.value, problems: {} })} />
          </Entry>
          <Entry label="Phone" problem={edit.problems.phone}>
            <input value={edit.phone} onChange={(e) => setEdit({ ...edit, phone: e.target.value, problems: {} })} />
          </Entry>
        </Confirm>
      )}
    </Over>
  );
}
