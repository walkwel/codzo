// Contact details, alerts and how long links work.
import React from "react";
import { BellRing, MessageCircleQuestion } from "lucide-react";
import { useDraft } from "./drafts";
import { DraftBar, DraftProblems, Entry, Stepper, Switch } from "./parts";

export default function Options({ onSaved }) {
  const draft = useDraft("options");
  const { value, problems } = draft;
  const set = (key, next) => {
    draft.set((v) => ({ ...v, [key]: next }), key);
    if (problems[key]) draft.clearProblem(key);
  };
  return (
    <div className="oa-options-page">
      <DraftBar draft={draft} what="these options" onSaved={onSaved} />
      <DraftProblems draft={draft} />
      <fieldset>
        <legend>Who candidates can contact</legend>
        <p>Shown on their page, so nobody gets stuck.</p>
        <div className="oa-pair">
          <Entry label="Email" problem={problems.contact_email}>
            <input type="email" value={value.contact_email} onChange={(e) => set("contact_email", e.target.value)} />
          </Entry>
          <Entry label="Phone" hint="Leave empty to show only the email." problem={problems.contact_phone}>
            <input type="tel" value={value.contact_phone} onChange={(e) => set("contact_phone", e.target.value)} />
          </Entry>
        </div>
      </fieldset>
      <fieldset>
        <legend>Links</legend>
        <p>How long a new link works. You can give anyone more time later.</p>
        <Entry problem={problems.link_days}>
          <Stepper label="Days a link works" value={value.link_days} min={1} max={90} unit={value.link_days === 1 ? "day" : "days"} onChange={(n) => set("link_days", n)} />
        </Entry>
      </fieldset>
      <fieldset>
        <legend>Tell HR by email</legend>
        <p>An alert names the person and nothing else: no answers or documents ever travel by email.</p>
        <Entry label="Alerts go to" problem={problems.notify_email}>
          <input type="email" value={value.notify_email} onChange={(e) => set("notify_email", e.target.value)} />
        </Entry>
        <div className="oa-switches">
          <Switch icon={BellRing} label="When someone submits their form" checked={value.notify_submitted} onChange={(on) => set("notify_submitted", on)} />
          <Switch icon={MessageCircleQuestion} label="When someone asks a question" checked={value.notify_question} onChange={(on) => set("notify_question", on)} />
        </div>
      </fieldset>
    </div>
  );
}
