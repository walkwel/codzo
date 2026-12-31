// The Email settings page: which service sends invitation emails, who they come from,
// the pace, and the sign-in details. They are saved on the server and the next email
// uses them (no restart). A password or client secret is write-only: the page only
// knows whether one is saved, and an empty box keeps it.
import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Building2,
  CheckCircle2,
  Clock3,
  Eye,
  EyeOff,
  LockKeyhole,
  PlugZap,
  Power,
  RefreshCw,
  RotateCcw,
  Save,
  Send,
  Server,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { api, date, time } from "../api";
import { ago } from "./common";
import { Alert, Badge, Button, Field, Loading, PageHeading } from "../ui";

const TEST_ADDRESS_KEY = "walkwel-invite-test-to"; // shared with the invitation editor's test box
const FIELDS = [
  "provider",
  "sender",
  "sender_name",
  "reply_to",
  "per_minute",
  "smtp_host",
  "smtp_port",
  "smtp_security",
  "smtp_username",
  "tenant_id",
  "client_id",
];
const SECRETS = { smtp_password: "password", client_secret: "client secret" };
const PROVIDERS = [
  { key: "", icon: Power, title: "Off", text: "No emails go out. Invitation lists and the join check still work." },
  { key: "smtp", icon: Server, title: "SMTP", text: "Any mail service: Microsoft 365, Google Workspace, Brevo or your own." },
  { key: "microsoft365", icon: Building2, title: "Microsoft 365", text: "Microsoft Graph with an app registration, no mailbox password." },
];
const SECURITY = [
  ["starttls", "STARTTLS (port 587)"],
  ["ssl", "SSL/TLS (port 465)"],
  ["none", "None (own network only)"],
];
// Quick fills for common services, with what their sign-in needs.
const SERVICES = [
  {
    label: "Microsoft 365",
    host: "smtp.office365.com",
    tip: "Microsoft is retiring password sign-in for SMTP, so the Microsoft 365 option above is the lasting choice. For SMTP: the mailbox's address and password, with SMTP AUTH turned on for it in the Microsoft 365 admin center.",
  },
  {
    label: "Google Workspace / Gmail",
    host: "smtp.gmail.com",
    tip: "Use an app password (Google Account › Security › 2-Step Verification › App passwords), not the usual password.",
  },
  {
    label: "Brevo",
    host: "smtp-relay.brevo.com",
    tip: "Use the SMTP login and an SMTP key from Brevo's SMTP & API page. The sender address must be verified in Brevo.",
  },
];
const TEST_STATUS = {
  queued: ["Waiting to send", "amber"],
  sending: ["Sending", "amber"],
  sent: ["Accepted by the mail service", "green"],
  failed: ["Failed", "rose"],
  cancelled: ["Cancelled", "gray"],
};
const STALE_SENDER = 90; // seconds without a heartbeat before the sender counts as stopped

const when = (t) => (t ? `${date(t)}, ${time(t)}` : "");
// Every value is kept as the text in its box (numbers too), so an untouched form compares equal.
const formOf = (data) => ({
  ...Object.fromEntries(FIELDS.map((name) => [name, String(data.settings[name] ?? "")])),
  smtp_password: "",
  client_secret: "",
  remove: {},
});
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// What the server receives: an empty secret box keeps the saved secret (null); Remove sends "".
function bodyOf(form, version) {
  const body = { version };
  for (const name of FIELDS) body[name] = form[name];
  body.per_minute = Number(form.per_minute);
  body.smtp_port = Number(form.smtp_port);
  for (const name of Object.keys(SECRETS))
    body[name] = form.remove[name] ? "" : form[name] ? form[name] : null;
  return body;
}

export default function EmailSettings() {
  const [data, setData] = useState(null),
    [loadError, setLoadError] = useState(""),
    [form, setForm] = useState(null),
    [base, setBase] = useState(null), // the form as last loaded or saved
    [version, setVersion] = useState(0),
    [errors, setErrors] = useState({}),
    [problem, setProblem] = useState(""),
    [notice, setNotice] = useState(""),
    [check, setCheck] = useState(null),
    [conflict, setConflict] = useState(false),
    [busy, setBusy] = useState("");
  const dirty = Boolean(form && base && !same(form, base));

  const adopt = (result) => {
    const fresh = formOf(result);
    setData(result);
    setForm(fresh);
    setBase(fresh);
    setVersion(result.version);
    setConflict(false);
  };
  const load = async ({ replace = false } = {}) => {
    try {
      const result = await api("/admin/mail-settings");
      setLoadError("");
      if (replace) adopt(result);
      else setData(result);
      return result;
    } catch (e) {
      setLoadError(e.message);
    }
  };
  useEffect(() => {
    load({ replace: true });
  }, []);
  // The status (and any test email) is followed while the page is open; the form isn't
  // touched by these refreshes, so typing is never interrupted.
  const waiting = data?.tests?.some((t) => t.status === "queued" || t.status === "sending");
  useEffect(() => {
    const id = setInterval(load, waiting ? 3000 : 15000);
    return () => clearInterval(id);
  }, [waiting]);
  // Nobody is editing here: someone else's save simply shows.
  useEffect(() => {
    if (data && form && !dirty && data.version !== version) adopt(data);
  }, [data]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (event) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (!data || !form)
    return loadError ? <Alert>{loadError}</Alert> : <Loading label="Loading the email settings…" />;

  const set = (name, value) => {
    setForm((current) => ({ ...current, [name]: value }));
    setErrors((current) => ({ ...current, [name]: undefined }));
    setCheck(null);
    setNotice("");
  };
  const setPort = (value) => {
    set("smtp_port", value);
    // The usual pairs; "none" is left alone (a deliberate choice).
    if (form.smtp_security !== "none") {
      if (value === "465") set("smtp_security", "ssl");
      if (value === "587") set("smtp_security", "starttls");
    }
  };
  const toggleRemove = (name) =>
    setForm((current) => ({ ...current, [name]: "", remove: { ...current.remove, [name]: !current.remove[name] } }));
  const failed = (e) => {
    if (e.detail?.fields) {
      // Each reason shows beside its setting; this only says how many need a change.
      const count = Object.keys(e.detail.fields).length;
      setErrors(e.detail.fields);
      setProblem(count > 1 ? `Fix the ${count} highlighted settings, then try again.` : "Fix the highlighted setting, then try again.");
    } else {
      setProblem(e.message);
      if (e.status === 409) setConflict(true);
    }
  };
  const run = async (key, action) => {
    setBusy(key);
    setProblem("");
    setNotice("");
    try {
      await action();
    } catch (e) {
      failed(e);
    } finally {
      setBusy("");
    }
  };
  const save = () =>
    run("save", async () => {
      setErrors({});
      setCheck(null);
      const result = await api("/admin/mail-settings", { method: "PUT", body: bodyOf(form, version) });
      adopt(result);
      setNotice(
        result.settings.provider
          ? "Saved. The next email uses these settings."
          : "Saved. Email is off: nothing will be sent until a service is chosen.",
      );
    });
  const testConnection = () =>
    run("check", async () => {
      setErrors({});
      setCheck(await api("/admin/mail-settings/check", { method: "POST", body: bodyOf(form, version) }));
    });
  const discard = () => {
    setForm(base);
    setErrors({});
    setProblem("");
    setCheck(null);
  };
  const reloadTheirs = async () => {
    setProblem("");
    setErrors({});
    await load({ replace: true });
  };

  const provider = form.provider;
  const theirs = dirty && data.version !== version;
  return (
    <section className="email-settings">
      <PageHeading
        eyebrow="DELIVERY, HANDLED"
        title="Email settings"
        description="Choose how invitation emails are sent and who they come from. Saved changes apply to the next email: nothing needs restarting."
      >
        <StatusPill status={data.status} />
      </PageHeading>
      <div className="mail-settings-grid">
        <form
          className="mail-settings-form"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            save();
          }}
        >
          {(conflict || theirs) && (
            <div className="mail-banner bad" role="alert">
              <AlertTriangle size={18} />
              <span>
                <b>Someone else saved the email settings while you were editing.</b> Load their version, then make your
                changes again.
              </span>
              <Button type="button" variant="secondary" icon={RefreshCw} onClick={reloadTheirs}>
                Load their version
              </Button>
            </div>
          )}
          <div className="panel mail-card">
            <CardTitle number="1" title="Sending service" text="Where invitation emails are sent from." />
            <div className="mail-provider-choice" role="radiogroup" aria-label="Sending service">
              {PROVIDERS.map(({ key, icon: Icon, title, text }) => (
                <label key={key || "off"} className={`mail-provider${provider === key ? " selected" : ""}`}>
                  <input
                    type="radio"
                    name="mail-provider"
                    value={key}
                    checked={provider === key}
                    onChange={() => set("provider", key)}
                  />
                  <span className="mail-provider-icon">
                    <Icon size={18} />
                  </span>
                  <span>
                    <b>{title}</b>
                    <small>{text}</small>
                  </span>
                </label>
              ))}
            </div>
          </div>

          <div className="panel mail-card">
            <CardTitle number="2" title="Sender" text="What students see in their inbox." />
            <div className="mail-fields two">
              <Field label="Sender name" error={errors.sender_name} hint={`${provider === "microsoft365" ? "Used in the emails' wording. As the sender, Microsoft 365 shows the mailbox's own name." : "Shown as the sender."} Empty uses “${data.default_sender_name}”.`}>
                <input
                  value={form.sender_name}
                  maxLength={120}
                  placeholder={data.default_sender_name}
                  onChange={(e) => set("sender_name", e.target.value)}
                />
              </Field>
              <Field
                label="Sender address"
                required={Boolean(provider)}
                error={errors.sender}
                hint={provider === "microsoft365" ? "A mailbox in your Microsoft 365 organization." : "The mailbox emails are sent from."}
              >
                <input
                  type="email"
                  value={form.sender}
                  maxLength={254}
                  autoComplete="off"
                  placeholder="placements@college.edu"
                  onChange={(e) => set("sender", e.target.value)}
                />
              </Field>
              <Field label="Reply-to address" error={errors.reply_to} hint="Optional: where students' replies go, if not the sender.">
                <input
                  type="email"
                  value={form.reply_to}
                  maxLength={254}
                  autoComplete="off"
                  placeholder="Same as the sender"
                  onChange={(e) => set("reply_to", e.target.value)}
                />
              </Field>
              <Field
                label="Emails a minute"
                required
                error={errors.per_minute}
                hint={`Keep it within your service's limit (Microsoft 365 allows 30 a minute). At most ${data.per_minute_max}.`}
              >
                <input
                  type="number"
                  min="1"
                  max={data.per_minute_max}
                  step="1"
                  inputMode="numeric"
                  value={form.per_minute}
                  onChange={(e) => set("per_minute", e.target.value)}
                />
              </Field>
            </div>
          </div>

          {provider === "smtp" && (
            <div className="panel mail-card">
              <CardTitle number="3" title="SMTP server" text="From your mail service's SMTP settings." />
              <div className="mail-services" aria-label="Fill in a common service">
                <span>Fill in:</span>
                {SERVICES.map((service) => (
                  <button
                    key={service.host}
                    type="button"
                    className={form.smtp_host === service.host ? "selected" : ""}
                    onClick={() => {
                      set("smtp_host", service.host);
                      set("smtp_port", "587");
                      set("smtp_security", "starttls");
                    }}
                  >
                    {service.label}
                  </button>
                ))}
              </div>
              {SERVICES.find((s) => s.host === form.smtp_host.trim().toLowerCase()) && (
                <p className="mail-tip">{SERVICES.find((s) => s.host === form.smtp_host.trim().toLowerCase()).tip}</p>
              )}
              <div className="mail-fields smtp">
                <Field label="SMTP server" required error={errors.smtp_host} hint="Only the name, for example smtp.office365.com.">
                  <input
                    value={form.smtp_host}
                    maxLength={253}
                    autoComplete="off"
                    spellCheck={false}
                    placeholder="smtp.office365.com"
                    onChange={(e) => set("smtp_host", e.target.value)}
                  />
                </Field>
                <Field label="Port" required error={errors.smtp_port}>
                  <input
                    type="number"
                    min="1"
                    max="65535"
                    step="1"
                    inputMode="numeric"
                    value={form.smtp_port}
                    onChange={(e) => setPort(e.target.value)}
                  />
                </Field>
                <Field label="Security" required error={errors.smtp_security}>
                  <select value={form.smtp_security} onChange={(e) => set("smtp_security", e.target.value)}>
                    {SECURITY.map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </Field>
              </div>
              <div className="mail-fields two">
                <Field label="Username" error={errors.smtp_username} hint="Usually the full email address. Empty if the server needs no sign-in.">
                  <input
                    value={form.smtp_username}
                    maxLength={254}
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(e) => set("smtp_username", e.target.value)}
                  />
                </Field>
                <SecretField
                  name="smtp_password"
                  label="Password"
                  form={form}
                  secret={data.secrets.smtp_password}
                  error={errors.smtp_password}
                  onChange={set}
                  onRemove={toggleRemove}
                />
              </div>
            </div>
          )}

          {provider === "microsoft365" && (
            <div className="panel mail-card">
              <CardTitle number="3" title="Microsoft 365 app" text="From the app registration in Microsoft Entra." />
              <details className="mail-howto">
                <summary>How to set it up (once, by your Microsoft 365 administrator)</summary>
                <ol>
                  <li>In the Microsoft Entra admin center, open App registrations › New registration.</li>
                  <li>
                    Under API permissions, add Microsoft Graph › Application permissions › <b>Mail.Send</b>, then grant admin
                    consent.
                  </li>
                  <li>Under Certificates & secrets, create a client secret and copy its Value (it's shown only once).</li>
                  <li>From Overview, copy the Directory (tenant) ID and the Application (client) ID.</li>
                  <li>Optionally, limit the app to the sender's mailbox with an application access policy.</li>
                </ol>
              </details>
              <div className="mail-fields two">
                <Field label="Directory (tenant) ID" required error={errors.tenant_id} hint="Or your domain, such as college.onmicrosoft.com.">
                  <input
                    value={form.tenant_id}
                    maxLength={100}
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(e) => set("tenant_id", e.target.value)}
                  />
                </Field>
                <Field label="Application (client) ID" required error={errors.client_id}>
                  <input
                    value={form.client_id}
                    maxLength={100}
                    autoComplete="off"
                    spellCheck={false}
                    placeholder="1f2e3d4c-0000-1111-2222-333344445555"
                    onChange={(e) => set("client_id", e.target.value)}
                  />
                </Field>
                <SecretField
                  name="client_secret"
                  label="Client secret"
                  form={form}
                  secret={data.secrets.client_secret}
                  error={errors.client_secret}
                  onChange={set}
                  onRemove={toggleRemove}
                  hint="The secret's Value, not its ID. Secrets expire: put the new one here when it's renewed."
                />
              </div>
            </div>
          )}

          <div className="mail-settings-actions">
            <div role="status" className="mail-settings-state">
              {dirty ? (
                <>
                  <span className="unsaved-dot" /> Unsaved changes
                </>
              ) : data.updated_at ? (
                <span>
                  Last saved by <b>{data.updated_by}</b>, {when(data.updated_at)}
                </span>
              ) : (
                "Not saved yet"
              )}
            </div>
            {dirty && (
              <Button type="button" variant="ghost" icon={RotateCcw} onClick={discard} disabled={Boolean(busy)}>
                Discard
              </Button>
            )}
            {provider && (
              <Button type="button" variant="secondary" icon={PlugZap} busy={busy === "check"} disabled={Boolean(busy)} onClick={testConnection}>
                Test connection
              </Button>
            )}
            <Button type="submit" icon={Save} busy={busy === "save"} disabled={Boolean(busy) || !dirty}>
              Save settings
            </Button>
          </div>
          <Alert>{problem}</Alert>
          <Alert success>{notice}</Alert>
          {check && (
            <div className={`mail-check ${check.ok ? "good" : "bad"}`} role="status">
              {check.ok ? <CheckCircle2 size={18} /> : <XCircle size={18} />}
              <span>
                <b>{check.ok ? "Connection works." : "Connection failed."}</b> {check.message}
                {check.ok && dirty && " Save to use these settings."}
              </span>
            </div>
          )}
        </form>

        <aside className="mail-settings-side">
          <StatusCard data={data} onChanged={() => load()} />
          <TestEmail data={data} dirty={dirty} onSent={() => load()} />
        </aside>
      </div>
    </section>
  );
}

function CardTitle({ number, title, text }) {
  return (
    <div className="mail-card-title">
      <span className="mail-step">{number}</span>
      <div>
        <h2>{title}</h2>
        <p>{text}</p>
      </div>
    </div>
  );
}

// A write-only box: the saved secret is never shown, and an empty box keeps it.
function SecretField({ name, label, form, secret, error, onChange, onRemove, hint }) {
  const [shown, setShown] = useState(false);
  const removing = Boolean(form.remove[name]);
  const kept = secret.saved && !secret.unreadable && !removing && !form[name];
  const id = `mail-${name}`;
  return (
    <div className="secret-field">
      <Field label={label} required={!secret.saved || secret.unreadable} error={error} errorId={`${id}-error`} hint={hint}>
        <span className="secret-input">
          <input
            type={shown ? "text" : "password"}
            value={form[name]}
            maxLength={1024}
            autoComplete="new-password"
            spellCheck={false}
            disabled={removing}
            aria-describedby={error ? `${id}-error` : undefined}
            placeholder={removing ? "Removed when you save" : kept ? "Saved · type a new one to replace it" : ""}
            onChange={(e) => onChange(name, e.target.value)}
          />
          <button
            type="button"
            className="secret-toggle"
            aria-label={shown ? `Hide the ${label.toLowerCase()}` : `Show the ${label.toLowerCase()}`}
            onClick={() => setShown(!shown)}
            disabled={removing}
          >
            {shown ? <EyeOff size={16} /> : <Eye size={16} />}
          </button>
        </span>
      </Field>
      {secret.saved && (
        <div className="secret-state">
          {secret.unreadable ? (
            <Badge tone="rose">Saved, but can't be read on this server: enter it again</Badge>
          ) : removing ? (
            <Badge tone="gray">Will be removed</Badge>
          ) : form[name] ? (
            <Badge tone="blue">Replaced when you save</Badge>
          ) : (
            <Badge tone={secret.encrypted ? "green" : "amber"}>{secret.encrypted ? "Saved, encrypted" : "Saved, not encrypted"}</Badge>
          )}
          <button type="button" className="text-link" onClick={() => onRemove(name)}>
            {removing ? "Keep it" : `Remove the saved ${label.toLowerCase()}`}
          </button>
        </div>
      )}
    </div>
  );
}

function StatusPill({ status }) {
  const [label, tone] = status.halted
    ? ["Sending stopped", "rose"]
    : !status.configured
      ? [status.provider ? "Needs attention" : "Email is off", "amber"]
      : status.paused_until
        ? ["Paused", "amber"]
        : ["Ready to send", "green"];
  return <Badge tone={tone}>{label}</Badge>;
}

function StatusCard({ data, onChanged }) {
  const { status, queue, encryption } = data;
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const now = Date.now() / 1000;
  const seen = status.sender_seen_at;
  const running = seen && now - seen <= STALE_SENDER;
  const resume = async () => {
    setBusy(true);
    setError("");
    try {
      await api("/admin/mail/resume", { method: "POST" });
      onChanged();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  // The server's reasons point to this page; here they just say what to fix.
  const here = (text) => text.replace(/ (Fix it|Enter it again) on the Email settings page\./, "").replace(/ An administrator can set it up on the Email settings page\./, "");
  const [Icon, tone, title, text] = status.halted
    ? [ShieldAlert, "bad", "Sending stopped", status.halted_reason]
    : !status.configured
      ? status.provider
        ? [AlertTriangle, "warn", "Needs attention", here(status.problem)]
        : [Power, "warn", "Email is off", "Choose a sending service below and save it to send invitation emails."]
      : status.paused_until
        ? [Clock3, "warn", `Paused until ${time(status.paused_until)}`, `${status.pause_reason} It carries on by itself.`]
        : [CheckCircle2, "good", "Ready to send", "Invitation and test emails go out with the saved settings."];
  return (
    <div className={`panel mail-status ${tone}`}>
      <div className="mail-status-head">
        <span className="mail-status-icon">
          <Icon size={20} />
        </span>
        <div>
          <h2>{title}</h2>
          <p>{text}</p>
        </div>
      </div>
      {status.halted && (
        <div className="mail-status-actions">
          <Button variant="secondary" icon={RefreshCw} busy={busy} onClick={resume}>
            Try again
          </Button>
          <small>Fix the settings and save, or try again if the problem was temporary.</small>
        </div>
      )}
      <Alert>{error}</Alert>
      <dl className="mail-facts">
        {status.configured && (
          <>
            <div>
              <dt>Service</dt>
              <dd>
                {status.provider_label}
                {status.server && <small>{status.server}</small>}
              </dd>
            </div>
            <div>
              <dt>From</dt>
              <dd>
                {status.sender_name}
                <small>{status.sender}</small>
              </dd>
            </div>
            <div>
              <dt>Pace</dt>
              <dd>Up to {status.per_minute} a minute</dd>
            </div>
          </>
        )}
        <div>
          <dt>Email sender</dt>
          <dd className={running ? "" : "warn"}>
            {running ? `Running, last checked ${ago(seen, now)}` : seen ? `Not running: last seen ${ago(seen, now)}` : "Hasn't started"}
            {!running && <small>Make sure the worker service is running.</small>}
          </dd>
        </div>
        {queue.pending > 0 && (
          <div>
            <dt>Waiting</dt>
            <dd>{queue.pending} email{queue.pending === 1 ? "" : "s"} in the queue</dd>
          </div>
        )}
      </dl>
      <p className={`mail-lock ${encryption ? "" : "warn"}`}>
        {encryption ? <ShieldCheck size={16} /> : <LockKeyhole size={16} />}
        <span>
          {encryption
            ? "Passwords and secrets are stored encrypted, and are never shown again after saving."
            : "Passwords are stored without encryption on this server. Ask whoever runs the server to set CODZO_SECRET_KEY, then save once."}
        </span>
      </p>
      {status.link_problem && (
        <p className="mail-lock warn">
          <AlertTriangle size={16} />
          <span>{status.link_problem}</span>
        </p>
      )}
    </div>
  );
}

function TestEmail({ data, dirty, onSent }) {
  const [to, setTo] = useState(() => localStorage.getItem(TEST_ADDRESS_KEY) || ""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const ready = data.status.configured;
  const send = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await api("/admin/mail-settings/test", { method: "POST", body: { to } });
      localStorage.setItem(TEST_ADDRESS_KEY, result.to);
      setTo(result.to);
      onSent();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="panel mail-test" onSubmit={send} noValidate>
      <h2>
        <Send size={17} /> Send a test email
      </h2>
      <p>
        {!ready
          ? "Set up and save a sending service first."
          : dirty
            ? "Save your changes first: the test uses the saved settings."
            : "Checks the whole path, including the email sender. Use your own address."}
      </p>
      <div className="mail-test-row">
        <input
          type="email"
          aria-label="Send a test email to"
          placeholder="you@college.edu"
          value={to}
          maxLength={254}
          onChange={(e) => setTo(e.target.value)}
        />
        <Button type="submit" busy={busy} disabled={!ready || dirty || !to.trim()}>
          Send
        </Button>
      </div>
      <Alert>{error}</Alert>
      {data.tests.length > 0 && (
        <ul className="mail-tests">
          {data.tests.map((test) => {
            const [label, tone] = TEST_STATUS[test.status] || [test.status, "gray"];
            return (
              <li key={test.id}>
                <Badge tone={tone}>{label}</Badge>
                <span>
                  {test.to}
                  <small>{when(test.sent_at || test.created_at)}</small>
                  {test.error && <small className="mail-test-error">{test.error}</small>}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </form>
  );
}
