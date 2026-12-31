// Proving who you are: the registered email and phone number, then the code sent to that email.
import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, CircleAlert, KeyRound, LockKeyhole, MailCheck, RotateCcw, ShieldCheck } from "lucide-react";
import { emailProblem, phoneProblem } from "../candidateForm";
import { Button, Field } from "../ui";
import { request } from "./client";

const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

function CodeBoxes({ value, onChange, onDone, disabled, invalid }) {
  const boxes = useRef([]);
  const focus = (i) => boxes.current[Math.max(0, Math.min(5, i))]?.focus();
  useEffect(() => focus(0), []);
  useEffect(() => {
    if (invalid) focus(0);
  }, [invalid]);
  const put = (index, typed) => {
    const digits = typed.replace(/\D/g, "");
    if (!digits) return;
    // Typing replaces one box; pasting (or a phone filling in the code) fills from here on.
    const next = digits.length >= 6 ? digits.slice(0, 6) : (value.padEnd(index, " ").slice(0, index) + digits + value.slice(index + digits.length)).slice(0, 6);
    onChange(next);
    focus(digits.length >= 6 ? 5 : index + digits.length);
    if (/^\d{6}$/.test(next)) onDone(next);
  };
  return (
    <div className={`ob-code${invalid ? " bad" : ""}`} role="group" aria-label="6-digit code">
      {Array.from({ length: 6 }, (_, i) => (
        <input
          key={i}
          ref={(el) => (boxes.current[i] = el)}
          inputMode="numeric"
          autoComplete={i === 0 ? "one-time-code" : "off"}
          aria-label={`Digit ${i + 1}`}
          aria-invalid={invalid || undefined}
          disabled={disabled}
          value={(value[i] || "").trim()}
          onFocus={(e) => e.target.select()}
          onChange={(e) => put(i, e.target.value)}
          onPaste={(e) => {
            e.preventDefault();
            put(i, e.clipboardData.getData("text"));
          }}
          onKeyDown={(e) => {
            if (e.key === "Backspace") {
              e.preventDefault();
              const at = value[i]?.trim() ? i : i - 1;
              if (at >= 0) onChange((value.slice(0, at) + " " + value.slice(at + 1)).trimEnd());
              focus(at);
            } else if (e.key === "ArrowLeft") focus(i - 1);
            else if (e.key === "ArrowRight") focus(i + 1);
          }}
        />
      ))}
    </div>
  );
}

export default function Verify({ token, onVerified, notice = "" }) {
  const [form, setForm] = useState({ email: "", phone: "" }),
    [fields, setFields] = useState({}),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [sent, setSent] = useState(null), // { sent_to, until, again }
    [delivery, setDelivery] = useState("sending"),
    [code, setCode] = useState(""),
    [done, setDone] = useState(false),
    [now, setNow] = useState(Date.now());
  const checks = { email: emailProblem, phone: phoneProblem };
  useEffect(() => {
    if (!sent || done) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, [sent, done]);
  // Follow the email out of the door, so nobody waits for a code that could not be sent.
  useEffect(() => {
    if (!sent || done || delivery !== "sending") return undefined;
    const timer = setInterval(async () => {
      try {
        const { state } = await request("/code/status", { method: "POST", body: { token } });
        if (state === "sent" || state === "failed") setDelivery(state);
      } catch {
        // the next look will tell
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [sent, done, delivery, token]);

  const update = (e) => {
    const { name, value } = e.target;
    setForm((f) => ({ ...f, [name]: value }));
    if (fields[name]) setFields((p) => ({ ...p, [name]: checks[name](value) }));
  };
  const input = (name) => ({
    name,
    value: form[name],
    onChange: update,
    onBlur: (e) => e.target.value.trim() && setFields((p) => ({ ...p, [name]: checks[name](e.target.value) })),
    "aria-invalid": fields[name] ? true : undefined,
    "aria-describedby": fields[name] ? `ob-${name}-problem` : undefined,
  });
  const ask = async () => {
    const problems = { email: checks.email(form.email), phone: checks.phone(form.phone) };
    setFields(problems);
    setError("");
    if (problems.email || problems.phone) return;
    setBusy(true);
    try {
      const result = await request("/code", { method: "POST", body: { token, ...form } });
      const at = Date.now();
      setNow(at);
      setSent({ sent_to: result.sent_to, until: at + result.expires_in * 1000, again: at + result.resend_in * 1000 });
      setDelivery("sending");
      setCode("");
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const check = async (value) => {
    if (busy || done) return;
    setBusy(true);
    setError("");
    try {
      await request("/verify", { method: "POST", body: { token, code: value } });
      setDone(true);
      setTimeout(onVerified, 750); // long enough to see the lock open
    } catch (e) {
      setError(e.message);
      setCode("");
    } finally {
      setBusy(false);
    }
  };
  const left = sent ? Math.max(0, Math.ceil((sent.until - now) / 1000)) : 0;
  const wait = sent ? Math.max(0, Math.ceil((sent.again - now) / 1000)) : 0;

  if (!sent)
    return (
      <form
        className="ob-verify"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          ask();
        }}
      >
        <span className="ob-verify-icon">
          <KeyRound size={26} />
        </span>
        <h2>Let's confirm it's you</h2>
        <p>{notice || "Enter the details you registered with us. We'll email you a code to open your form."}</p>
        <div className="ob-registered">
          <LockKeyhole size={17} />
          <span>
            <b>Use only your registered email.</b> It's the address this invitation was sent to. No other email will open this form.
          </span>
        </div>
        {error && (
          <p className="ob-problem big" role="alert">
            <CircleAlert size={16} />
            <span>{error}</span>
          </p>
        )}
        <Field label="Registered email" required error={fields.email} errorId="ob-email-problem">
          <input {...input("email")} type="email" autoComplete="email" placeholder="name@college.edu" autoFocus />
        </Field>
        <Field label="Phone number" required error={fields.phone} errorId="ob-phone-problem" hint="The number you gave us when you registered.">
          <input {...input("phone")} type="tel" autoComplete="tel" placeholder="98765 43210" />
        </Field>
        <Button type="submit" busy={busy}>
          Email me a code <ArrowRight size={17} />
        </Button>
        <small className="ob-verify-foot">
          <ShieldCheck size={14} /> We'll never ask for a password or a payment.
        </small>
      </form>
    );

  return (
    <div className="ob-verify">
      <span className={`ob-verify-icon${done ? " done" : ""}`}>{done ? <Check size={28} strokeWidth={3} /> : <MailCheck size={26} />}</span>
      <h2>{done ? "You're in!" : "Check your inbox"}</h2>
      <p aria-live="polite">
        {done ? (
          "Opening your onboarding page…"
        ) : delivery === "failed" ? (
          "We couldn't send your code. Ask for a new one below, or contact our HR team."
        ) : (
          <>
            {delivery === "sent" ? "We've sent" : "We're sending"} a 6-digit code to <b>{sent.sent_to}</b>. It can take a minute; look in spam too.
          </>
        )}
      </p>
      <CodeBoxes
        value={code}
        invalid={Boolean(error)}
        disabled={busy || done}
        onDone={check}
        onChange={(value) => {
          setCode(value);
          if (error) setError("");
        }}
      />
      {error && (
        <p className="ob-problem big" role="alert">
          <CircleAlert size={16} />
          <span>{error}</span>
        </p>
      )}
      {!done && (
        <>
          <div className="ob-code-time">
            <span>{left ? `Code works for ${clock(left)}` : "This code has expired."}</span>
            <button type="button" className="ob-link" disabled={wait > 0 || busy} onClick={ask}>
              <RotateCcw size={14} /> {wait > 0 ? `New code in ${wait}s` : "Send a new code"}
            </button>
          </div>
          <Button busy={busy} disabled={!/^\d{6}$/.test(code)} onClick={() => check(code)}>
            Open my form <ArrowRight size={17} />
          </Button>
          <button
            type="button"
            className="ob-link quiet"
            onClick={() => {
              setSent(null);
              setError("");
              setCode("");
            }}
          >
            <ArrowLeft size={14} /> Use a different email or phone
          </button>
        </>
      )}
    </div>
  );
}
