// The emails HR can change: the one that carries the link, and the reminder.
import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, BellRing, CheckCircle2, Mail, Send, Settings } from "lucide-react";
import { api } from "../../api";
import { emailProblem } from "../../candidateForm";
import { Button } from "../../ui";
import { useDraft } from "./drafts";
import EmailPreview from "./EmailPreview";
import { Choice, DraftBar, DraftProblems, Entry } from "./parts";

const TEST_KEY = "walkwel-onboarding-test-to";

function TestEmail({ value, reminder, mail }) {
  const [to, setTo] = useState(() => localStorage.getItem(TEST_KEY) || ""),
    [state, setState] = useState(null), // { id, to, status, error }
    [problem, setProblem] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!state?.id || !["queued", "sending"].includes(state.status)) return undefined;
    const timer = setInterval(async () => {
      try {
        const answer = await api(`/admin/onboarding/email/test/${state.id}`);
        setState((s) => ({ ...s, ...answer }));
      } catch {
        // the next look will tell
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [state?.id, state?.status]);
  const send = async () => {
    const wrong = emailProblem(to);
    setProblem(wrong);
    if (wrong) return;
    setBusy(true);
    setState(null);
    try {
      const { id } = await api("/admin/onboarding/email/test", { method: "POST", body: { value, reminder, to } });
      localStorage.setItem(TEST_KEY, to.trim());
      setState({ id, to: to.trim(), status: "queued", error: "" });
    } catch (e) {
      setProblem(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className="oa-test"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        send();
      }}
    >
      <Entry label="Send yourself a test" hint="It goes out as it looks on screen, saved or not. The link inside is only an example." problem={problem}>
        <input type="email" value={to} placeholder="you@walkweltech.com" onChange={(e) => { setTo(e.target.value); setProblem(""); }} />
      </Entry>
      <Button type="submit" variant="secondary" icon={Send} busy={busy || ["queued", "sending"].includes(state?.status)} disabled={!mail.configured}>
        Send test
      </Button>
      {state && (
        <p className={`oa-note ${state.status === "sent" ? "green" : state.status === "failed" ? "rose" : ""}`} role="status">
          {state.status === "sent" ? `Sent to ${state.to}. Check the inbox, and spam too.` : state.status === "failed" ? `Not sent. ${state.error}` : `Sending to ${state.to}…`}
        </p>
      )}
    </form>
  );
}

export default function EmailEditor({ mail, placeholders, onSaved, onSettings }) {
  const draft = useDraft("email");
  const [kind, setKind] = useState("invite");
  const last = useRef(null); // the box the cursor was in, for the fill-in buttons
  const { value, problems } = draft;
  const prefix = kind === "reminder" ? "reminder_" : "";
  const set = (key, next) => {
    draft.set((v) => ({ ...v, [key]: next }), key);
    if (problems[key]) draft.clearProblem(key);
  };
  const box = (key) => ({
    value: value[key],
    onFocus: (e) => (last.current = { key, element: e.target }),
    onChange: (e) => set(key, e.target.value),
  });
  const insert = (name) => {
    const token = `{${name}}`;
    const target = last.current?.element.isConnected && [`${prefix}subject`, `${prefix}body`].includes(last.current.key) ? last.current : null;
    const key = target?.key || `${prefix}body`;
    const text = value[key];
    const at = target ? target.element.selectionStart : text.length;
    const end = target ? target.element.selectionEnd : text.length;
    set(key, text.slice(0, at) + token + text.slice(end));
    if (target)
      requestAnimationFrame(() => {
        target.element.focus();
        target.element.setSelectionRange(at + token.length, at + token.length);
      });
  };
  return (
    <div className="oa-editor">
      <section className="oa-edit">
        <DraftBar draft={draft} what="both emails" onSaved={onSaved} onFailed={(e) => {
          const first = Object.keys(e.detail?.fields || {})[0];
          if (first) setKind(first.startsWith("reminder_") ? "reminder" : "invite");
        }}>
          <Choice
            label="Which email"
            value={kind}
            onChange={setKind}
            options={[
              { key: "invite", text: "Onboarding email", icon: Mail },
              { key: "reminder", text: "Reminder", icon: BellRing },
            ]}
          />
        </DraftBar>
        <DraftProblems draft={draft} />
        <div className={`oa-sender ${mail.ready ? "good" : "bad"}`}>
          {mail.ready ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}
          <span>
            {mail.ready ? (
              <>
                Emails go out from <b>{mail.sender}</b>
              </>
            ) : (
              <>
                <b>Emails can't be sent yet.</b> {mail.reason}
              </>
            )}
          </span>
          <button type="button" className="ob-link" onClick={onSettings}>
            <Settings size={14} /> Email settings
          </button>
        </div>
        <Entry label="Subject" problem={problems[`${prefix}subject`]}>
          <input {...box(`${prefix}subject`)} maxLength={200} />
        </Entry>
        <Entry label="Message" problem={problems[`${prefix}body`]}>
          <textarea className="oa-message" rows={15} {...box(`${prefix}body`)} />
        </Entry>
        <div className="oa-fillins">
          <span className="oa-group-label">Add a detail that changes for each person</span>
          <div>
            {Object.entries(placeholders).map(([name, meaning]) => (
              <button key={name} type="button" title={meaning} onMouseDown={(e) => e.preventDefault()} onClick={() => insert(name)}>
                {`{${name}}`}
              </button>
            ))}
          </div>
          <small>{"{link}"} becomes a button. Every message needs it, so people can open their form.</small>
        </div>
        <div className="oa-pair">
          <Entry label="Words on the button" problem={problems.button}>
            <input {...box("button")} maxLength={60} />
          </Entry>
          <Entry label="Sender's name" hint={mail.provider === "microsoft365" ? "Signs the automatic emails. As the sender, Microsoft 365 shows the mailbox's own name." : ""} problem={problems.sender_name}>
            <input {...box("sender_name")} maxLength={120} />
          </Entry>
        </div>
        <Entry label="Replies go to" hint="When someone presses Reply, their answer goes to this address." problem={problems.reply_to}>
          <input type="email" {...box("reply_to")} />
        </Entry>
        <TestEmail value={value} reminder={kind === "reminder"} mail={mail} />
      </section>
      <section className="oa-live" aria-label="Preview">
        <EmailPreview reminder={kind === "reminder"} saved={false} mail={mail} />
      </section>
    </div>
  );
}
