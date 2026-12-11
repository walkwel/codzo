import React, { useState } from "react";
import { api } from "../api";
import { Alert, Button, Field, Modal } from "../ui";

export default function DuplicateAssessment({ source, onClose, onCreated }) {
  const [assessment, setAssessment] = useState(source);
  const [title, setTitle] = useState(() => `Copy of ${source.title}`.slice(0, 160));
  const [choices, setChoices] = useState({ settings: true, questions: false, students: false });
  const [requestId] = useState(() => Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join(""));
  const [review, setReview] = useState(null);
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(false);
  const [error, setError] = useState("");
  const base = `/admin/assessments/${source.id}`;
  const duplicate = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (stale) {
        setAssessment(await api(base));
        setStale(false);
        setReview(null);
        return;
      }
      const draft = await api(`${base}/copy`, { method: "POST", body: {
        ...choices, title: title.trim(), source_revision: assessment.revision, request_id: requestId, reviewed: review?.reviewed || null,
        expected_access: assessment.access, expected_invited_count: assessment.invited_count,
      } });
      onCreated(draft);
    } catch (e) {
      setRetry(e.status === 0);
      if (e.detail?.kind === "question_review") {
        setReview(e.detail);
      } else {
        setError(e.detail?.message || e.message);
        setStale(e.detail?.kind === "stale_source");
      }
    } finally {
      setBusy(false);
    }
  };
  const option = (key, label, hint) => (
    <label className="toggle-row">
      <input type="checkbox" checked={choices[key]} disabled={busy || retry} onChange={e => {
        setChoices({ ...choices, [key]: e.target.checked });
        setReview(null);
      }} />
      <span><b>{label}</b><small>{hint}</small></span>
    </label>
  );
  return (
    <Modal title="Duplicate assessment" description={`Create a draft from “${assessment.title}” with a new access code.`} onClose={() => !busy && onClose()}>
      <form onSubmit={duplicate}>
        <Field label="New assessment title">
          <input autoFocus required minLength={3} maxLength={160} disabled={busy || retry} value={title} onChange={e => setTitle(e.target.value)} />
        </Field>
        {option("settings", "Settings", "Reuse timing rules, set names, instructions, proctoring, access and the invitation template. Choose new calendar dates in the draft.")}
        {option("questions", "Questions", "Reuse set assignments and marks with the current question-bank versions. You can replace questions before publishing.")}
        {option("students", `Invitation list (${assessment.invited_count} ${assessment.invited_count === 1 ? "student" : "students"})`, "Copy the current list of contacts. You can also upload a new CSV in the draft.")}
        <p className="form-note">{choices.settings && assessment.access === "invite_only" ? "Only invited students can join." : "Anyone with the code can join."} You can send invitation emails after publishing.</p>
        {review && <section aria-label="Questions to review">
          <h3>Questions to review</h3>
          <ul className="editor-warnings">{review.issues.map((issue, index) =>
            <li key={index}><b>{issue.set} · {issue.label}</b> — {issue.message}</li>
          )}</ul>
        </section>}
        <Alert>{error}</Alert>
        <div className="modal-actions">
          <Button type="button" variant="secondary" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button type="submit" busy={busy} disabled={title.trim().length < 3}>
            {stale ? "Refresh source" : retry ? "Retry copy" : review ? "Create reviewed draft" : "Create draft"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
