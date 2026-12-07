import React from "react";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { useSecure } from "./secure";

// The candidate's live count of secure-window violations ("2 / 3"), kept on screen for the
// whole test so they can see how close they are to an automatic submission. The server owns
// the count; it reaches the secure session with every heartbeat and every signal it answers.
export function ViolationCounter({ policy }) {
  const view = useSecure();
  if (!policy?.lockdown || !view.active) return null;
  const max = Number(view.lock?.max_violations ?? policy.max_violations) || 0;
  const used = Number(view.lock?.violations) || 0;
  // "final": the limit is reached, so the next break submits the test.
  const state = max > 0 && used >= max ? "final" : used > 0 ? "warn" : "ok";
  const Icon = state === "ok" ? ShieldCheck : ShieldAlert;
  const detail =
    max === 0
      ? `${used} secure-window ${used === 1 ? "violation" : "violations"} so far. Every time you leave the secure window is recorded for the placement team.`
      : state === "final"
        ? `Final warning: ${used} of ${max} violations used. The next time you leave the secure window, your test is submitted automatically.`
        : `${used} of ${max} violations used. Every time you leave the secure window counts as a violation; after ${max}, the next one submits your test automatically.`;
  return (
    <div className={`violation-chip ${state}`} role="status" title={detail}>
      <Icon size={16} aria-hidden="true" />
      <div>
        <small>Violations</small>
        <b>{max > 0 ? `${used} / ${max}` : used}</b>
      </div>
    </div>
  );
}
