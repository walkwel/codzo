import React, { useCallback, useEffect, useRef, useState } from "react";
import { marked } from "marked";
import DOMPurify from "dompurify";
import { RefreshCw, Search, X } from "lucide-react";
import { api } from "../api";
import { Button, Empty } from "../ui";

export const markdownHtml = (text) => ({ __html: DOMPurify.sanitize(marked.parse(text || "")) });

// Shared administrator data hook: loads `path`, optionally polls, and ignores
// responses that arrive after a newer request (no flicker between filters).
// `loading` is true only for the very first fetch of the current `path`, so a
// failed background refresh never gets stuck looking like it's still loading —
// callers can tell "still loading" apart from "tried and failed" (see `LoadEmpty`).
export function useData(path, interval = 0) {
  const [data, setData] = useState(null),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(Boolean(path));
  const requestId = useRef(0);
  const reload = useCallback(async () => {
    if (!path) return;
    const id = ++requestId.current;
    try {
      const result = await api(path);
      if (id !== requestId.current) return;
      setData(result);
      setError("");
    } catch (e) {
      if (id === requestId.current) setError(e.message);
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [path]);
  useEffect(() => {
    setData(null);
    setError("");
    setLoading(Boolean(path));
    reload();
    return () => {
      requestId.current += 1;
    };
  }, [reload, path]);
  // Polling is separate so changing only the interval (say, turning on a faster
  // live view) keeps what is on screen instead of blanking it to a spinner.
  useEffect(() => {
    if (!interval || !path) return;
    const id = setInterval(reload, interval);
    return () => clearInterval(id);
  }, [reload, interval, path]);
  return { data, error, loading, reload, setData };
}

// A list fetch that fails (expired session aside, which redirects on its own)
// reads the same to an administrator as "nothing here yet" — the distinction is
// not worth a scary banner. Pass this where a page would otherwise render an
// empty-bank message, and it quietly offers a retry instead when the cause was
// a failed load rather than a genuinely empty list.
export function LoadEmpty({ icon, error, reload, title, children, action }) {
  if (error)
    return (
      <Empty
        icon={icon}
        title="Couldn't load this"
        action={
          reload && (
            <Button variant="secondary" icon={RefreshCw} onClick={reload}>
              Try again
            </Button>
          )
        }
      >
        Check your connection, then try again.
      </Empty>
    );
  return (
    <Empty icon={icon} title={title} action={action}>
      {children}
    </Empty>
  );
}

export function SearchBox({ value, onChange, placeholder }) {
  return (
    <label className="search-box">
      <Search size={16} />
      <input
        aria-label={placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      {value && (
        <button type="button" aria-label="Clear search" onClick={() => onChange("")}>
          <X size={14} />
        </button>
      )}
    </label>
  );
}

export const minutes = (value) =>
  value >= 60 ? `${Math.floor(value / 60)} h${value % 60 ? ` ${value % 60} min` : ""}` : `${value} min`;

export const ago = (timestamp, now = Date.now() / 1000) => {
  if (!timestamp) return "never";
  const seconds = Math.max(0, Math.round(now - timestamp));
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  return `${Math.floor(seconds / 3600)}h ago`;
};

export const countdown = (seconds) => {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${h ? h + ":" : ""}${String(m).padStart(h ? 2 : 1, "0")}:${String(s % 60).padStart(2, "0")}`;
};

export const STATUS_LABELS = {
  ready: "Not started",
  in_progress: "In progress",
  completed: "Completed",
  expired: "Expired",
  closed: "Closed",
  auto_submitted: "Auto-submitted",
  connection_lost: "Connection lost",
  terminated: "Ended by admin",
};

// An approved resume sends the candidate back to the ready page: not "not started".
export const statusLabel = (row) =>
  row?.status === "ready" && row?.resuming ? "Ready to resume" : STATUS_LABELS[row?.status] || String(row?.status || "").replaceAll("_", " ");

export const FINISH_LABELS = {
  submitted: "finished by the candidate",
  expired: "time ran out",
  closed: "assessment closed",
  auto_submitted: "auto-submitted",
  connection_lost: "connection lost",
  terminated: "ended by an admin",
};

export const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

export const formatBytes = (bytes) => {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${Math.round(value / 1024)} KB`;
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(value < 10 * 1024 ** 2 ? 1 : 0)} MB`;
  return `${(value / 1024 ** 3).toFixed(2)} GB`;
};
