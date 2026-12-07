import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  Code2,
  Loader2,
  X,
  CircleAlert,
} from "lucide-react";

export function Brand({ dark = false }) {
  return (
    <a className={`brand ${dark ? "brand-dark" : ""}`} href="#">
      <img src="/assets/walkwel-logo.png" alt="Walkwel Technology" />
      <span className="brand-divider" />
      <strong>
        talent<span>by Walkwel</span>
      </strong>
    </a>
  );
}
export function Button({
  children,
  variant = "primary",
  busy,
  icon: Icon,
  className,
  ...props
}) {
  return (
    <button
      className={`btn btn-${variant}${className ? ` ${className}` : ""}`}
      {...props}
      disabled={busy || props.disabled}
    >
      {busy ? (
        <Loader2 size={16} className="spin" />
      ) : Icon ? (
        <Icon size={16} />
      ) : null}
      {children}
    </button>
  );
}
export function Badge({ children, tone }) {
  const status = String(children || "").toLowerCase();
  return (
    <span
      className={`badge badge-${tone || { published: "green", active: "green", completed: "blue", submitted: "blue", expired: "amber", closed: "gray", archived: "gray", draft: "amber", easy: "green", medium: "amber", hard: "rose", queued: "amber", running: "blue", failed: "rose", accepted: "green" }[status] || "purple"}`}
    >
      <i />
      {children}
    </span>
  );
}
// ``error`` replaces the hint while it applies. It is hidden from the label (so the field's
// name stays its label) and read out through the input's aria-describedby={errorId}.
export function Field({ label, children, hint, required, error, errorId }) {
  const classes = ["field", required && "field-required", error && "field-invalid"].filter(Boolean).join(" ");
  return (
    <label className={classes}>
      <span>{label}</span>
      {children}
      {error ? (
        <small className="field-error" id={errorId} aria-hidden="true">
          <CircleAlert size={14} />
          <span>{error}</span>
        </small>
      ) : (
        hint && <small>{hint}</small>
      )}
    </label>
  );
}
export function Empty({ icon: Icon = Code2, title, children, action }) {
  return (
    <div className="empty">
      <span className="empty-icon">
        <Icon size={27} />
      </span>
      <h3>{title}</h3>
      <p>{children}</p>
      {action}
    </div>
  );
}
export function Loading({ label = "Getting everything ready…" }) {
  return (
    <div className="loading">
      <Loader2 size={24} className="spin" />
      <span>{label}</span>
    </div>
  );
}
export function Alert({ children, success }) {
  return children ? (
    <div className={`alert ${success ? "alert-success" : ""}`} role="alert">
      {success ? <Check size={17} /> : <CircleAlert size={17} />}
      <span>{children}</span>
    </div>
  ) : null;
}
// Open dialogs and overlays, innermost last. Only the top one answers Escape
// and traps Tab, and the page stays scroll-locked until the last one closes.
const layers = [];
let pageOverflow = "";
const FOCUSABLE =
  'button:not([disabled]), input:not([disabled]):not([type="hidden"]):not([hidden]), select:not([disabled]), textarea:not([disabled]), a[href]';

// Sets a dialog up once when it opens and undoes it when it closes. Parents
// usually pass a fresh onClose arrow on every render, and live pages re-render
// every few seconds; re-running this setup on each render pulled focus out of
// the field being typed in and scrolled the dialog back to the top.
export function useLayer(ref, onClose) {
  const close = useRef(onClose);
  useLayoutEffect(() => {
    close.current = onClose;
  });
  useEffect(() => {
    const layer = {};
    if (!layers.length) {
      pageOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
    }
    layers.push(layer);
    const previous = document.activeElement;
    const onKey = (e) => {
      if (layers[layers.length - 1] !== layer) return;
      if (e.key === "Escape") {
        e.preventDefault();
        close.current?.();
        return;
      }
      if (e.key !== "Tab") return;
      const items = ref.current?.querySelectorAll(FOCUSABLE);
      if (!items?.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    ref.current?.querySelector("input, button")?.focus({ preventScroll: true });
    return () => {
      document.removeEventListener("keydown", onKey);
      layers.splice(layers.indexOf(layer), 1);
      if (!layers.length) document.body.style.overflow = pageOverflow;
      if (previous?.isConnected) previous.focus({ preventScroll: true });
    };
  }, [ref]);
}

export function Modal({ title, description, children, onClose, wide = false }) {
  const ref = useRef();
  useLayer(ref, onClose);
  return (
    <div
      className="modal-backdrop"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <section
        className={`modal ${wide ? "modal-wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        ref={ref}
      >
        <header>
          <div>
            <span className="eyebrow">WALKWEL TALENT</span>
            <h2>{title}</h2>
            {description && <p>{description}</p>}
          </div>
          <button
            className="icon-btn"
            aria-label="Close dialog"
            onClick={onClose}
          >
            <X size={20} />
          </button>
        </header>
        {children}
      </section>
    </div>
  );
}
export function Stat({ label, value, icon: Icon, detail, color = "purple" }) {
  return (
    <div className="stat">
      <div className="stat-top">
        <span>{label}</span>
        <span className={`stat-icon ${color}`}>
          <Icon size={19} />
        </span>
      </div>
      <strong>{value ?? "—"}</strong>
      <small>{detail || "Across your assessments"}</small>
    </div>
  );
}
export function PageHeading({ eyebrow, title, description, children }) {
  return (
    <div className="page-heading">
      <div>
        {eyebrow && <span className="eyebrow">{eyebrow}</span>}
        <h1>
          {title}
          <span className="heading-dot">.</span>
        </h1>
        {description && <p>{description}</p>}
      </div>
      <div className="heading-actions">{children}</div>
    </div>
  );
}
export function Progress({ value = 0, color }) {
  return (
    <div className="progress">
      <span
        style={{
          width: `${Math.min(100, Math.max(0, value))}%`,
          background: color,
        }}
      />
    </div>
  );
}
export function Table({ headers, children }) {
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            {headers.map((x) => (
              <th key={x}>{x}</th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}
export function MiniAvatar({ name = "Candidate", size = "" }) {
  return (
    <span className={`avatar ${size}`}>
      {name
        .split(" ")
        .slice(0, 2)
        .map((x) => x[0])
        .join("")
        .toUpperCase()}
    </span>
  );
}
