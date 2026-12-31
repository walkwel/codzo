// Everyone in onboarding: where each person stands, what needs HR, and actions on several at once.
import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  BellRing,
  CalendarPlus,
  CheckCheck,
  ChevronRight,
  Download,
  FileArchive,
  FileSpreadsheet,
  Hourglass,
  Link2Off,
  LockKeyhole,
  Mail,
  MailWarning,
  MessageCircleQuestion,
  PencilLine,
  Rocket,
  Send,
  SearchX,
  UserPlus,
  X,
} from "lucide-react";
import { api, downloadFile } from "../../api";
import { Badge, Button, MiniAvatar } from "../../ui";
import { SearchBox, plural } from "../common";
import { Confirm, Entry, STATUS, Stepper, Tick, relative, when } from "./parts";

const STAGES = [
  ["all", "Everyone", UserPlus],
  ["invited", "Not started", Hourglass],
  ["in_progress", "Filling in", PencilLine],
  ["submitted", "To review", BellRing],
  ["changes", "Changes asked", MessageCircleQuestion],
  ["approved", "Approved", CheckCheck],
];
const unfinished = (p) => ["invited", "in_progress", "changes"].includes(p.status);

// What to know about someone's link or email, most important first.
export function concern(p) {
  if (p.link === "closed") return { icon: Link2Off, text: "Link switched off", tone: "gray" };
  if (p.locked) return { icon: LockKeyhole, text: "Sign-in paused", tone: "rose" };
  if (p.email_status === "failed") return { icon: MailWarning, text: "Email failed", tone: "rose" };
  if (p.link === "expired" && unfinished(p)) return { icon: Hourglass, text: "Link expired", tone: "amber" };
  if (p.email_status === "not_sent" && unfinished(p) && !p.verified_at) return { icon: Mail, text: "Not emailed yet", tone: "amber" };
  if (p.email_status === "queued") return { icon: Mail, text: "Sending email…", tone: "blue" };
  return null;
}

export function StartPanel({ onStart, form }) {
  const steps = [
    [UserPlus, "Choose who's selected", "Pick them from an assessment, or paste their emails."],
    [Mail, "Check the email", "It's ready to send. Change any word you like."],
    [Rocket, "Send, and follow along", "Each person gets a private link, and you see every step."],
  ];
  return (
    <section className="oa-hello">
      <div>
        <h2>
          Bring your new joiners <em>on board.</em>
        </h2>
        <p>
          The joining form is ready: {plural(form.sections, "section")}, {plural(form.fields, "question")} and {plural(form.documents, "document")}. Choose people to begin.
        </p>
        <Button icon={UserPlus} onClick={onStart}>
          Start onboarding
        </Button>
      </div>
      <ol>
        {steps.map(([Icon, title, text]) => (
          <li key={title}>
            <span>
              <Icon size={20} />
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

export default function People({ data, reload, onOpen, onStart, onToast }) {
  const [stage, setStage] = useState("all"),
    [search, setSearch] = useState(""),
    [assessment, setAssessment] = useState(""),
    [picked, setPicked] = useState(() => new Set()),
    [dialog, setDialog] = useState(""), // remind | send | extend
    [days, setDays] = useState(7),
    [busy, setBusy] = useState(""),
    [error, setError] = useState("");
  const { people } = data;
  const counts = useMemo(() => {
    const result = { all: people.length };
    for (const p of people) result[p.status] = (result[p.status] || 0) + 1;
    return result;
  }, [people]);
  const assessments = useMemo(() => [...new Set(people.map((p) => p.assessment_title).filter(Boolean))].sort(), [people]);
  const words = search.trim().toLowerCase();
  const rows = people.filter(
    (p) =>
      (stage === "all" || p.status === stage) &&
      (!assessment || p.assessment_title === assessment) &&
      (!words || [p.name, p.email, p.phone, p.roll_number, p.course].some((x) => (x || "").toLowerCase().includes(words))),
  );
  const chosen = people.filter((p) => picked.has(p.id));
  const allShown = rows.length > 0 && rows.every((p) => picked.has(p.id));
  const toggle = (id) =>
    setPicked((s) => {
      const next = new Set(s);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const close = () => {
    setDialog("");
    setError("");
  };
  const download = async (kind, ids) => {
    setBusy(kind);
    try {
      await downloadFile(`/admin/onboarding/export.${kind}${ids.length ? `?ids=${ids.join(",")}` : ""}`, `walkwel-onboarding.${kind}`, 600_000);
      reload();
    } catch (e) {
      onToast({ tone: "rose", text: e.message });
    } finally {
      setBusy("");
    }
  };
  const act = async () => {
    setBusy(dialog);
    setError("");
    try {
      const ids = chosen.map((p) => p.id);
      if (dialog === "extend") {
        const result = await api("/admin/onboarding/extend", { method: "POST", body: { ids, days } });
        onToast({ text: `${plural(result.updated, "person", "people")} can use their link for ${plural(days, "more day", "more days")}.` });
      } else {
        const result = await api("/admin/onboarding/send", { method: "POST", body: { ids, reminder: dialog === "remind" } });
        const missed = result.skipped.length ? ` Not sent to ${result.skipped.map((s) => `${s.name} (${s.reason.replace(/\.$/, "").toLowerCase()})`).join(", ")}.` : "";
        onToast({ tone: result.queued ? "" : "rose", text: `${result.queued ? `${plural(result.queued, "email")} on the way.` : "No emails were sent."}${missed}` });
      }
      setPicked(new Set());
      close();
      reload();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="oa-people">
      <div className="oa-stages" role="group" aria-label="Show">
        {STAGES.map(([key, label, Icon]) => (
          <button key={key} type="button" className={`oa-stage ${key}${stage === key ? " on" : ""}`} aria-pressed={stage === key} onClick={() => setStage(key)}>
            <span>
              <Icon size={17} />
            </span>
            <b>{counts[key] || 0}</b>
            <small>{label}</small>
          </button>
        ))}
      </div>

      <div className="oa-tools">
        <SearchBox value={search} onChange={setSearch} placeholder="Search name, email, phone or roll number" />
        {assessments.length > 1 && (
          <select aria-label="Assessment" value={assessment} onChange={(e) => setAssessment(e.target.value)}>
            <option value="">All assessments</option>
            {assessments.map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
        )}
        <span className="oa-spring" />
        <Button variant="secondary" icon={FileSpreadsheet} busy={busy === "csv"} onClick={() => download("csv", stage === "all" && !words && !assessment ? [] : rows.map((p) => p.id))} disabled={!rows.length}>
          Spreadsheet
        </Button>
        <Button
          variant="secondary"
          icon={FileArchive}
          busy={busy === "zip"}
          disabled={!people.some((p) => ["submitted", "approved"].includes(p.status))}
          onClick={() => download("zip", [])}
        >
          All forms &amp; documents
        </Button>
      </div>

      {rows.length ? (
        <div className="oa-list" role="table" aria-label="People in onboarding">
          <div className="oa-row head" role="row">
            <Tick on={allShown} some={rows.some((p) => picked.has(p.id))} label="Select everyone shown" onChange={(on) => setPicked(on ? new Set(rows.map((p) => p.id)) : new Set())} />
            <span role="columnheader">Person</span>
            <span role="columnheader">Status</span>
            <span role="columnheader">Form</span>
            <span role="columnheader">Last seen</span>
            <span role="columnheader">Link</span>
            <span />
          </div>
          {rows.map((p) => {
            const note = concern(p);
            const { done = 0, total = 0 } = p.progress;
            const percent = ["submitted", "approved"].includes(p.status) ? 100 : total ? Math.round((done / total) * 100) : 0;
            return (
              <div key={p.id} className={`oa-row${picked.has(p.id) ? " picked" : ""}${p.is_new ? " fresh" : ""}`} role="row" onClick={(e) => !e.target.closest("label, button, a") && onOpen(p.id)}>
                <Tick on={picked.has(p.id)} label={`Select ${p.name}`} onChange={() => toggle(p.id)} />
                <span className="oa-who" role="cell">
                  <MiniAvatar name={p.name} />
                  <span>
                    <b>{p.name}</b>
                    <small>{p.email}</small>
                  </span>
                </span>
                <span role="cell" className="oa-status">
                  <Badge tone={STATUS[p.status].tone}>{STATUS[p.status].label}</Badge>
                  {p.unread > 0 && (
                    <em className="oa-asked">
                      <MessageCircleQuestion size={13} /> {plural(p.unread, "question")}
                    </em>
                  )}
                </span>
                <span role="cell" className="oa-progress">
                  <span aria-hidden="true">
                    <i style={{ width: `${percent}%` }} className={percent === 100 ? "full" : ""} />
                  </span>
                  <small>{p.submitted_at && percent === 100 ? `Submitted ${relative(p.submitted_at)}` : total ? `${percent}% filled in` : "Nothing yet"}</small>
                </span>
                <span role="cell" className="oa-seen">
                  <small title={when(p.last_active_at || p.opened_at)}>
                    {p.last_active_at || p.verified_at ? relative(p.last_active_at || p.verified_at) : p.opened_at ? `Opened the link ${relative(p.opened_at)}` : "Not opened yet"}
                  </small>
                </span>
                <span role="cell" className="oa-link-state">
                  {note ? (
                    <em className={note.tone} title={p.email_status === "failed" ? p.email_error : undefined}>
                      <note.icon size={14} /> {note.text}
                    </em>
                  ) : unfinished(p) ? (
                    <small title={when(p.expires_at)}>Until {when(p.expires_at).split(",")[0]}</small>
                  ) : (
                    <small>Done</small>
                  )}
                </span>
                <button type="button" className="oa-open" aria-label={`Open ${p.name}`} onClick={() => onOpen(p.id)}>
                  {p.is_new ? "Review" : "Open"} <ChevronRight size={16} />
                </button>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="oa-none">
          <SearchX size={28} />
          <b>{people.length ? "Nobody matches" : "Nobody here yet"}</b>
          <span>{stage !== "all" && !words && !assessment ? `No one is at “${STAGES.find(([k]) => k === stage)[1]}” right now.` : "Try another name, email or phone number."}</span>
          <Button
            variant="secondary"
            onClick={() => {
              setStage("all");
              setSearch("");
              setAssessment("");
            }}
          >
            Show everyone
          </Button>
        </div>
      )}

      {chosen.length > 0 && (
        <div className="oa-bulk" role="region" aria-label="Selected people">
          <b>{chosen.length} selected</b>
          <button type="button" onClick={() => setDialog("remind")}>
            <BellRing size={16} /> Remind
          </button>
          <button type="button" onClick={() => setDialog("send")}>
            <Send size={16} /> Send link
          </button>
          <button type="button" onClick={() => setDialog("extend")}>
            <CalendarPlus size={16} /> More time
          </button>
          <button type="button" disabled={busy === "zip"} onClick={() => download("zip", chosen.map((p) => p.id))}>
            <Download size={16} /> {busy === "zip" ? "Preparing…" : "Download"}
          </button>
          <button type="button" className="oa-bulk-close" aria-label="Clear selection" onClick={() => setPicked(new Set())}>
            <X size={17} />
          </button>
        </div>
      )}

      {(dialog === "remind" || dialog === "send") && (
        <Confirm
          title={dialog === "remind" ? "Send a reminder?" : "Send the onboarding email again?"}
          action={dialog === "remind" ? "Send reminder" : "Send email"}
          icon={Send}
          busy={busy === dialog}
          error={error}
          onConfirm={act}
          onClose={close}
        >
          {dialog === "remind"
            ? `${plural(chosen.filter(unfinished).length, "person", "people")} who still ${chosen.filter(unfinished).length === 1 ? "has" : "have"} something to fill in will get the reminder email with their link.`
            : `${plural(chosen.length, "person", "people")} will get the onboarding email with their link.`}
          {!data.mail.ready && (
            <span className="oa-inline-warning">
              <AlertTriangle size={15} /> {data.mail.reason}
            </span>
          )}
        </Confirm>
      )}
      {dialog === "extend" && (
        <Confirm title="Give more time" action="Extend the link" icon={CalendarPlus} busy={busy === "extend"} error={error} onConfirm={act} onClose={close}>
          <Entry label={`Counting from now, for ${plural(chosen.length, "person", "people")}`} hint="This also reopens a link that has expired. No email is sent.">
            <Stepper value={days} onChange={setDays} min={1} max={90} unit={days === 1 ? "day" : "days"} label="Days" />
          </Entry>
        </Confirm>
      )}
    </div>
  );
}
