// Pieces shared by the onboarding admin pages.
import React, { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, CheckCircle2, CircleAlert, Minus, Plus, Redo2, RotateCcw, Save, Undo2, X } from "lucide-react";
import { Button, Modal, useLayer } from "../../ui";
import { date, time } from "../../api";

export const when = (t) => (t ? `${date(t)}, ${time(t)}` : "");
export const STATUS = {
  invited: { label: "Not started", tone: "gray" },
  in_progress: { label: "Filling in", tone: "blue" },
  submitted: { label: "To review", tone: "amber" },
  changes: { label: "Changes asked", tone: "purple" },
  approved: { label: "Approved", tone: "green" },
};
// "in 5 hours", "2 days ago"
export function relative(t, now = Date.now() / 1000) {
  const gap = t - now;
  const size = Math.abs(gap);
  if (size < 60) return gap < 0 ? "just now" : "in a minute";
  const [value, unit] = size < 3600 ? [size / 60, "minute"] : size < 86400 ? [size / 3600, "hour"] : [size / 86400, "day"];
  return new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(Math.sign(gap) * Math.round(value), unit);
}

// Overlays are drawn at the end of the page, above the side menu and free of any animated parent.
export const Over = ({ children }) => createPortal(children, document.body);

export function FullScreen({ label, onClose, className = "", children }) {
  const ref = useRef(null);
  useLayer(ref, onClose);
  return (
    <Over>
      <div className={`studio-layer oa-full ${className}`} role="dialog" aria-modal="true" aria-label={label} ref={ref}>
        {children}
      </div>
    </Over>
  );
}

export function Confirm({ title, children, action, danger = false, busy = false, error = "", onConfirm, onClose, icon }) {
  return (
    <Over>
      <Modal title={title} onClose={onClose}>
        <div className="modal-copy oa-confirm">{children}</div>
        {error && <Problem>{error}</Problem>}
        <div className="modal-actions">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button className={danger ? "oa-danger" : ""} icon={icon} busy={busy} onClick={onConfirm}>
            {action}
          </Button>
        </div>
      </Modal>
    </Over>
  );
}

export function Toast({ toast, onClose }) {
  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(onClose, toast.tone === "rose" ? 9000 : 4500);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toast]);
  return toast ? (
    <Over>
      <div className={`oa-toast ${toast.tone || ""}`} role="status">
        {toast.tone === "rose" ? <CircleAlert size={18} /> : <CheckCircle2 size={18} />}
        <span>{toast.text}</span>
        <button type="button" aria-label="Dismiss" onClick={onClose}>
          <X size={16} />
        </button>
      </div>
    </Over>
  ) : null;
}

export const Problem = ({ children, id }) =>
  children ? (
    <p className="ob-problem" role="alert" id={id}>
      <CircleAlert size={14} />
      <span>{children}</span>
    </p>
  ) : null;

// A labelled input. `problem` replaces the hint while it applies.
export function Entry({ label, hint, problem, children, action, className = "" }) {
  const id = useId();
  return (
    <div className={`oa-entry${problem ? " bad" : ""} ${className}`}>
      {label && (
        <div className="oa-entry-label">
          <label htmlFor={id}>{label}</label>
          {action}
        </div>
      )}
      {React.isValidElement(children) ? React.cloneElement(children, { id, "aria-invalid": problem ? true : undefined, "aria-describedby": problem || hint ? `${id}-note` : undefined }) : children}
      {problem ? <Problem id={`${id}-note`}>{problem}</Problem> : hint ? <small id={`${id}-note`}>{hint}</small> : null}
    </div>
  );
}

export function Switch({ checked, onChange, label, hint, disabled = false, icon: Icon }) {
  return (
    <label className={`oa-switch${checked ? " on" : ""}${disabled ? " off" : ""}`}>
      <span>
        <b>
          {Icon && <Icon size={15} />} {label}
        </b>
        {hint && <small>{hint}</small>}
      </span>
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <i aria-hidden="true" />
    </label>
  );
}

export function Choice({ value, onChange, options, label, small = false }) {
  return (
    <div className={`oa-choice${small ? " small" : ""}`} role="radiogroup" aria-label={label}>
      {options.map(({ key, text, icon: Icon, title }) => (
        <button key={String(key)} type="button" role="radio" aria-checked={value === key} className={value === key ? "on" : ""} title={title || undefined} aria-label={title || undefined} onClick={() => onChange(key)}>
          {Icon && <Icon size={15} />}
          {text}
        </button>
      ))}
    </div>
  );
}

export function Stepper({ value, onChange, min, max, unit = "", label, id }) {
  const set = (next) => onChange(Math.max(min, Math.min(max, next)));
  return (
    <div className="oa-stepper" role="group" aria-label={label}>
      <button type="button" aria-label={`Less: ${label}`} disabled={value <= min} onClick={() => set(value - 1)}>
        <Minus size={15} />
      </button>
      <output id={id} aria-live="polite">
        <b>{value}</b> {unit}
      </output>
      <button type="button" aria-label={`More: ${label}`} disabled={value >= max} onClick={() => set(value + 1)}>
        <Plus size={15} />
      </button>
    </div>
  );
}

// Undo, redo, defaults and Save, the same on every editor.
export function DraftBar({ draft, onSaved, onFailed, children, what }) {
  const [resetting, setResetting] = useState(false);
  const save = async () => {
    try {
      onSaved(await draft.save());
    } catch (e) {
      onFailed?.(e);
    }
  };
  useEffect(() => {
    const keys = (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const key = e.key.toLowerCase();
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && !["checkbox", "radio"].includes(e.target.type);
      if (key === "s") {
        e.preventDefault();
        if (draft.dirty && !draft.saving) save();
      } else if (typing) return; // the browser's own undo, inside a text box
      else if (key === "z" && !e.shiftKey) {
        e.preventDefault();
        draft.undo();
      } else if (key === "y" || (key === "z" && e.shiftKey)) {
        e.preventDefault();
        draft.redo();
      }
    };
    document.addEventListener("keydown", keys);
    return () => document.removeEventListener("keydown", keys);
  });
  return (
    <>
      <div className="oa-draftbar">
        {children}
        <span className={`oa-draft-state${draft.dirty ? " dirty" : ""}`} role="status">
          {draft.saving ? "Saving…" : draft.dirty ? "Unsaved changes" : draft.updated_at ? `Saved ${relative(draft.updated_at)}${draft.updated_by ? ` by ${draft.updated_by}` : ""}` : "Walkwel default"}
        </span>
        <div className="oa-icons">
          <button type="button" className="icon-btn" aria-label="Undo" title="Undo (Ctrl+Z)" disabled={!draft.canUndo} onClick={draft.undo}>
            <Undo2 size={18} />
          </button>
          <button type="button" className="icon-btn" aria-label="Redo" title="Redo (Ctrl+Y)" disabled={!draft.canRedo} onClick={draft.redo}>
            <Redo2 size={18} />
          </button>
          <button type="button" className="icon-btn" aria-label="Go back to the Walkwel default" title="Go back to the Walkwel default" onClick={() => setResetting(true)}>
            <RotateCcw size={17} />
          </button>
        </div>
        <Button icon={Save} busy={draft.saving} disabled={!draft.dirty} onClick={save}>
          Save
        </Button>
      </div>
      {resetting && (
        <Confirm
          title="Go back to the default?"
          action="Use the default"
          icon={RotateCcw}
          onClose={() => setResetting(false)}
          onConfirm={() => {
            draft.set(draft.default);
            setResetting(false);
          }}
        >
          This puts {what} back to the version Walkwel started with. Nothing changes for candidates until you press Save, and you can still undo it.
        </Confirm>
      )}
    </>
  );
}

export function DraftProblems({ draft }) {
  if (!draft.error) return null;
  return (
    <div className="oa-banner rose" role="alert">
      <CircleAlert size={19} />
      <div>
        <b>{draft.conflict ? "Someone else saved this first" : "Not saved yet"}</b>
        <p>{draft.error}</p>
      </div>
      {draft.conflict && (
        <Button variant="secondary" onClick={() => draft.takeTheirs()}>
          Load their version
        </Button>
      )}
    </div>
  );
}

export function Tick({ on, onChange, label, some = false, disabled = false }) {
  return (
    <label className={`oa-tick${on || some ? " on" : ""}`}>
      <input type="checkbox" checked={on} disabled={disabled} aria-label={label} onChange={() => onChange(!on)} />
      <i aria-hidden="true">{some && !on ? <Minus size={13} strokeWidth={3} /> : on ? <Check size={13} strokeWidth={3} /> : null}</i>
    </label>
  );
}

// ---------------------------------------------------------------- moving things about

export const move = (list, from, to) => {
  const next = [...list];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
};

// Dragging for a list of ids. `props(id)` goes on each item, `grip(id)` on what is dragged; the
// buttons beside each item do the same without a mouse. `kind` keeps separate lists apart.
let dragged = null;
export function useDrag(kind, onDrop) {
  const [over, setOver] = useState({ id: "", after: false });
  return {
    over,
    grip: (id) => ({
      draggable: true,
      onDragStart: (e) => {
        dragged = { kind, id };
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", id);
        e.stopPropagation();
      },
      onDragEnd: () => {
        dragged = null;
        setOver({ id: "", after: false });
      },
    }),
    props: (id) => ({
      onDragOver: (e) => {
        if (dragged?.kind !== kind) return;
        e.preventDefault();
        e.stopPropagation();
        const box = e.currentTarget.getBoundingClientRect();
        const after = e.clientY > box.top + box.height / 2;
        if (over.id !== id || over.after !== after) setOver({ id, after });
      },
      onDragLeave: (e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) setOver({ id: "", after: false });
      },
      onDrop: (e) => {
        if (dragged?.kind !== kind) return;
        e.preventDefault();
        e.stopPropagation();
        const from = dragged.id;
        const { after } = over;
        dragged = null;
        setOver({ id: "", after: false });
        if (from !== id) onDrop(from, id, after);
      },
      "data-drop": over.id === id ? (over.after ? "after" : "before") : undefined,
    }),
    // Dropping onto a whole container (a field onto a section in the outline).
    into: (id, onInto) => ({
      onDragOver: (e) => {
        if (dragged?.kind !== kind) return;
        e.preventDefault();
        if (over.id !== id) setOver({ id, after: false });
      },
      onDragLeave: () => setOver({ id: "", after: false }),
      onDrop: (e) => {
        if (dragged?.kind !== kind) return;
        e.preventDefault();
        const from = dragged.id;
        dragged = null;
        setOver({ id: "", after: false });
        onInto(from);
      },
      "data-into": over.id === id || undefined,
    }),
  };
}

// Put `from` before or after `to` in a list of { id }.
export function reorder(list, from, to, after) {
  const start = list.findIndex((x) => x.id === from);
  let end = list.findIndex((x) => x.id === to);
  if (start < 0 || end < 0) return list;
  if (start < end) end -= 1;
  return move(list, start, end + (after ? 1 : 0));
}

export const newId = (prefix) => `${prefix}_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
