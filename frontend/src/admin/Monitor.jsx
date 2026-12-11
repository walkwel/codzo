import React, { memo, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Ban,
  Camera,
  CameraOff,
  Check,
  Clock3,
  Eye,
  EyeOff,
  Focus,
  HardDrive,
  Hourglass,
  LayoutGrid,
  List,
  Maximize2,
  MessageSquareWarning,
  Minimize2,
  MonitorUp,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  UserCheck,
  Users,
  WifiOff,
  X,
} from "lucide-react";
import { api, date, time } from "../api";
import { Alert, Badge, Button, Empty, Field, Loading, MiniAvatar, Modal, PageHeading, useLayer } from "../ui";
import { FINISH_LABELS, LoadEmpty, STATUS_LABELS, SearchBox, ago, countdown, formatBytes, plural, statusLabel, useData } from "./common";

const FILTERS = [
  ["all", "Everyone"],
  ["in_progress", "In progress"],
  ["ready", "Not started"],
  ["alerts", "Needs attention"],
  ["finished", "Finished"],
];
const FINISHED = new Set(["completed", "expired", "closed", "auto_submitted", "connection_lost", "terminated"]);
const ROUND_LABEL = { aptitude: "Aptitude", coding: "Coding" };
const SEVERITY_TONE = { high: "rose", medium: "amber", low: "blue", info: "gray" };
// The assessment's camera rule, least to most strict (the server enforces the order).
const CAMERA_RULES = [
  ["off", "Not included", "No camera check and no photos. Everyone starts without a camera."],
  ["optional", "Optional", "Candidates may turn on their camera for photos, or start without it; you see who started without one."],
  ["required", "Required", "A working camera is needed to start, unless you allow a candidate here. A camera that stops opens the countdown."],
];
const CAMERA_TITLE = Object.fromEntries(CAMERA_RULES.map(([key, title]) => [key, title]));
const STRICTNESS = { off: 0, optional: 1, required: 2 };
const CAMERA_PROBLEM = { missing: "No camera found", blocked: "Camera access blocked", failed: "Camera not working" };

// One shared one-second clock, on the server's time, for the live labels
// (countdowns, "seen 5s ago"). Only those small labels re-render each second —
// not the page, the candidate tiles or an open dialog.
const clock = { offset: 0, listeners: new Set(), timer: null };

function useNow() {
  const [, tick] = useState(0);
  useEffect(() => {
    const listener = () => tick((n) => n + 1);
    clock.listeners.add(listener);
    if (!clock.timer) clock.timer = setInterval(() => clock.listeners.forEach((l) => l()), 1000);
    return () => {
      clock.listeners.delete(listener);
      if (!clock.listeners.size) {
        clearInterval(clock.timer);
        clock.timer = null;
      }
    };
  }, []);
  return Date.now() / 1000 + clock.offset;
}

function Countdown({ until }) {
  const now = useNow();
  return countdown(until - now);
}

function SecondsLeft({ until }) {
  const now = useNow();
  return `${Math.ceil(Math.max(0, until - now))}s`;
}

function Ago({ at }) {
  const now = useNow();
  return ago(at, now);
}

// Polls return fresh objects even when nothing changed; compare the content so
// unchanged tiles and rows skip re-rendering.
const sameRow = (a, b) => a.onOpen === b.onOpen && JSON.stringify(a.row) === JSON.stringify(b.row);

const needsAttention = (row) =>
  Boolean(row.lock_open) || row.resume_pending > 0 || (row.status === "in_progress" && !row.connected) || row.high_events > 0 ||
  Boolean(row.camera_waiting);

export default function Monitor({ initialAssessment }) {
  const { data: assessments, error: listError, loading: assessmentsLoading, reload: reloadAssessments } = useData("/admin/assessments");
  const published = (assessments || []).filter((a) => a.status === "published");
  const [assessmentId, setAssessmentId] = useState(initialAssessment || "");
  useEffect(() => {
    if (!assessmentId && assessments?.length) setAssessmentId((published[0] || assessments[0]).id);
  }, [assessments, assessmentId]);
  const { data, error, loading, reload } = useData(assessmentId ? `/admin/monitor?assessment_id=${assessmentId}` : null, 4000);
  const { data: requests, reload: reloadRequests } = useData(assessmentId ? `/admin/resume-requests?assessment_id=${assessmentId}` : null, 8000);
  const [filter, setFilter] = useState("all"),
    [search, setSearch] = useState(""),
    [layout, setLayout] = useState("grid"),
    [selected, setSelected] = useState(null),
    [cleanup, setCleanup] = useState(false),
    [cameraTab, setCameraTab] = useState(null);
  useEffect(() => {
    if (data?.server_time) clock.offset = data.server_time - Date.now() / 1000;
  }, [data?.server_time]);
  const rows = (data?.candidates || []).filter((row) => {
    const text = `${row.name} ${row.roll_number} ${row.course} ${row.email || ""} ${row.phone || ""} ${row.set_name}`.toLowerCase();
    if (search.trim() && !text.includes(search.trim().toLowerCase())) return false;
    if (filter === "in_progress") return row.status === "in_progress";
    if (filter === "ready") return row.status === "ready";
    if (filter === "finished") return FINISHED.has(row.status);
    if (filter === "alerts") return needsAttention(row);
    return true;
  });
  rows.sort((a, b) => Number(needsAttention(b)) - Number(needsAttention(a)) || a.roll_number.localeCompare(b.roll_number));
  const counts = data?.counts;
  const pending = (requests || []).filter((r) => r.status === "pending");
  return (
    <>
      <PageHeading
        eyebrow="EVERY CANDIDATE, IN REAL TIME"
        title="Live monitor"
        description="Watch rounds, the secure window and snapshots as they happen. Signals are evidence for review, not verdicts."
      >
        {/* One stacked item, so the heading keeps its width with the extra button. */}
        <div className="monitor-heading-controls">
          <select className="monitor-select" aria-label="Choose assessment to monitor" value={assessmentId} onChange={(e) => setAssessmentId(e.target.value)}>
            {(assessments || []).map((a) => (
              <option key={a.id} value={a.id}>
                {a.status === "published" ? "● " : ""}
                {a.title}
              </option>
            ))}
          </select>
          <div className="monitor-heading-buttons">
            <Button variant="secondary" icon={HardDrive} onClick={() => setCleanup(true)} disabled={!assessmentId}>
              Clean up snapshots
            </Button>
            <Button variant="secondary" icon={RefreshCw} onClick={() => { reload(); reloadRequests(); }}>
              Refresh
            </Button>
          </div>
        </div>
      </PageHeading>
      {/* A refresh hiccup while a roster is already on screen is a brief, self-clearing
          note; a failed first load gets the calmer empty-state treatment below instead. */}
      {(assessments?.length || data) && <Alert>{listError || error}</Alert>}
      {assessmentsLoading ? (
        <Loading />
      ) : !assessments?.length ? (
        <section className="panel">
          <LoadEmpty icon={Activity} error={listError} reload={reloadAssessments} title="Nothing to monitor yet">
            Publish an assessment, share its access code and candidates appear here as they join.
          </LoadEmpty>
        </section>
      ) : loading ? (
        <Loading label="Connecting to the live roster…" />
      ) : !data ? (
        <section className="panel">
          <LoadEmpty icon={Activity} error={error} reload={reload} title="Couldn't connect to the live roster">
            Check your connection, then try again.
          </LoadEmpty>
        </section>
      ) : (
        <>
          <div className="monitor-stats">
            {[
              ["Joined", counts.total, Users, ""],
              ["Not started", counts.ready, Clock3, ""],
              ["In progress", counts.in_progress, Activity, "indigo"],
              ["Disconnected", counts.disconnected, WifiOff, counts.disconnected ? "rose" : ""],
              ["Countdown now", counts.lock_open, ShieldAlert, counts.lock_open ? "rose" : ""],
              ["Flagged", counts.flagged, AlertTriangle, counts.flagged ? "amber" : ""],
              ["Finished", counts.finished, Check, "green"],
            ].map(([label, value, Icon, tone]) => (
              <div className={`monitor-stat ${tone}`} key={label}>
                <Icon size={17} />
                <b>{value}</b>
                <small>{label}</small>
              </div>
            ))}
          </div>
          {data.assessment.round_plan.length > 0 && (
            <CameraBar policy={data.assessment.policy} counts={counts} candidates={data.candidates || []} onOpen={setCameraTab} />
          )}
          {pending.length > 0 && (
            <ResumeRequests requests={pending} onDone={() => { reload(); reloadRequests(); }} />
          )}
          <div className="toolbar monitor-toolbar">
            <div className="tabs">
              {FILTERS.map(([key, label]) => (
                <button key={key} className={filter === key ? "active" : ""} onClick={() => setFilter(key)}>
                  {label}
                  {key === "alerts" && (data.candidates || []).filter(needsAttention).length > 0 && (
                    <span>{(data.candidates || []).filter(needsAttention).length}</span>
                  )}
                </button>
              ))}
            </div>
            <div className="monitor-toolbar-right">
              <div className="tabs compact">
                <button aria-label="Grid view" className={layout === "grid" ? "active" : ""} onClick={() => setLayout("grid")}>
                  <LayoutGrid size={15} />
                </button>
                <button aria-label="List view" className={layout === "list" ? "active" : ""} onClick={() => setLayout("list")}>
                  <List size={15} />
                </button>
              </div>
              <SearchBox value={search} onChange={setSearch} placeholder="Find a candidate…" />
            </div>
          </div>
          {!rows.length ? (
            <section className="panel">
              <Empty icon={Users} title="No candidates in this view">
                Candidates appear as soon as they join with the access code.
              </Empty>
            </section>
          ) : layout === "grid" ? (
            <div className="monitor-grid">
              {rows.map((row) => (
                <MonitorTile key={row.id} row={row} onOpen={setSelected} />
              ))}
            </div>
          ) : (
            <MonitorTable rows={rows} onOpen={setSelected} />
          )}
          <p className="form-note monitor-footnote">
            Updated <Ago at={data.server_time} /> · Snapshots every {data.assessment.policy.snapshot_interval_seconds}s
            {data.assessment.policy.lockdown ? ` · ${data.assessment.policy.grace_seconds}s grace, ${data.assessment.policy.max_violations || "no"} violation limit` : " · Secure window off"}
          </p>
        </>
      )}
      {selected && (
        <CandidateMonitor
          candidateId={selected}
          onClose={() => setSelected(null)}
          onChanged={() => {
            reload();
            reloadRequests();
          }}
        />
      )}
      {cleanup && assessmentId && (
        <SnapshotCleanup
          assessmentId={assessmentId}
          title={(assessments || []).find((a) => a.id === assessmentId)?.title}
          onClose={() => setCleanup(false)}
          onChanged={reload}
        />
      )}
      {cameraTab && assessmentId && (
        <CameraAccess
          assessmentId={assessmentId}
          title={(assessments || []).find((a) => a.id === assessmentId)?.title}
          initialTab={cameraTab}
          onClose={() => setCameraTab(null)}
          onChanged={reload}
        />
      )}
    </>
  );
}

// The assessment's camera rule at a glance, and who is stuck without a camera.
function CameraBar({ policy, counts, candidates, onOpen }) {
  const rule = policy.camera || "off";
  const waiting = counts.camera_waiting || 0;
  const allowed = candidates.filter((r) => r.camera_exempt).length;
  const without = candidates.filter((r) => r.camera_missing).length;
  const early = counts.camera_pre_approved || 0;
  const facts =
    rule === "required"
      ? [
          waiting ? `${plural(waiting, "candidate")} can't start without a camera` : "Nobody is waiting for a camera",
          allowed > 0 && `${allowed} allowed without one`,
          early > 0 && `${plural(early, "roll number")} allowed before joining`,
        ]
      : rule === "optional"
        ? [without ? `${plural(without, "candidate")} started without a camera` : "Candidates may use a camera; nobody needs one to start"]
        : ["Candidates start without a camera; no photos are taken"];
  return (
    <section className={`camera-bar ${rule} ${waiting ? "alert" : ""}`}>
      <span className="camera-bar-icon">{rule === "off" ? <CameraOff size={18} /> : waiting ? <Hourglass size={18} /> : <Camera size={18} />}</span>
      <div>
        <b>Camera · {CAMERA_TITLE[rule]}</b>
        <small>{facts.filter(Boolean).join(" · ")}</small>
      </div>
      {waiting > 0 ? (
        <Button icon={UserCheck} onClick={() => onOpen("waiting")}>
          Review and allow ({waiting})
        </Button>
      ) : (
        <Button variant="secondary" icon={Camera} onClick={() => onOpen(rule === "required" ? "waiting" : "rule")}>
          Camera access
        </Button>
      )}
    </section>
  );
}

const roundEnd = (row) => row.round_deadline || row.deadline || null;

function SecureIcons({ secure, compact = false }) {
  const items = [
    ["fullscreen", Maximize2, "Full screen"],
    ["visible", Eye, "Tab visible"],
    ["focused", Focus, "Window focused"],
    ["camera", Camera, "Camera"],
    ["screen", MonitorUp, "Screen share"],
  ].filter(([key]) => secure[key] !== null && secure[key] !== undefined);
  if (!items.length) return compact ? null : <small className="muted">No secure-window data yet</small>;
  return (
    <span className="secure-icons">
      {items.map(([key, Icon, label]) => (
        <span key={key} className={secure[key] ? "on" : "off"} title={`${label}: ${secure[key] ? "on" : "off"}`}>
          <Icon size={13} />
        </span>
      ))}
    </span>
  );
}

const MonitorTile = memo(function MonitorTile({ row, onOpen }) {
  const end = roundEnd(row);
  const progress =
    row.round === "aptitude" && row.aptitude_total
      ? `${row.answered}/${row.aptitude_total} answered`
      : row.coding_total
        ? `${row.submitted}/${row.coding_total} submitted`
        : null;
  return (
    <button className={`monitor-tile ${row.status} ${row.lock_open ? "alarm" : ""} ${row.status === "in_progress" && !row.connected ? "offline" : ""}`} onClick={() => onOpen(row.id)}>
      <div className="monitor-media">
        {row.camera_url ? (
          <img src={`${row.camera_url}?v=${Math.round(row.camera_at || 0)}`} alt={`Latest camera snapshot of ${row.name}`} loading="lazy" />
        ) : (
          <span className="monitor-avatar">
            <MiniAvatar name={row.name} />
          </span>
        )}
        <span className={`monitor-status ${row.status}`}>{statusLabel(row)}</span>
        {row.live && <span className="monitor-live"><Eye size={11} /> LIVE</span>}
        {(row.camera_missing || row.camera_waiting) && (
          <span
            className={`monitor-nocam ${row.live ? "below-live" : ""} ${row.camera_waiting ? "waiting" : ""}`}
            title={
              row.camera_waiting
                ? `Can't start: ${row.camera_issue || "no working camera"}`
                : row.camera_exempt
                  ? "Allowed to continue without a camera"
                  : "Started without a working camera"
            }
          >
            <CameraOff size={11} /> No camera
          </span>
        )}
        {row.lock_open && (
          <span className="monitor-countdown">
            <ShieldAlert size={12} /> <SecondsLeft until={row.lock_open.deadline} />
          </span>
        )}
      </div>
      <div className="monitor-info">
        <b>{row.name}</b>
        <small>
          {row.roll_number} · {row.set_name}
        </small>
        {row.status === "in_progress" && (
          <span className="monitor-round">
            {row.round ? ROUND_LABEL[row.round] : row.next_round ? `Before ${ROUND_LABEL[row.next_round]}` : "Active"}
            {end && (
              <time>
                <Countdown until={end} />
              </time>
            )}
          </span>
        )}
        {progress && <span className="monitor-progress">{progress}{row.question ? ` · on ${row.question}` : ""}</span>}
        <div className="monitor-foot">
          <SecureIcons secure={row.secure} compact />
          {row.max_violations > 0 && (
            <span className="violation-dots" title={`${row.violations} of ${row.max_violations} violations`}>
              {Array.from({ length: row.max_violations }, (_, i) => (
                <i key={i} className={i < row.violations ? "used" : ""} />
              ))}
            </span>
          )}
        </div>
        <small className={`monitor-seen ${row.connected ? "" : "stale"}`}>
          {row.status === "in_progress" ? (
            <>
              {row.connected ? "Seen " : "Disconnected · "}
              <Ago at={row.last_seen} />
            </>
          ) : row.status === "ready" ? (
            row.camera_waiting ? (
              "Can't start · no working camera"
            ) : row.resuming ? (
              "Resume approved · on the ready page"
            ) : (
              "Waiting on the ready page"
            )
          ) : (
            STATUS_LABELS[row.status]
          )}
          {row.high_events > 0 && <em> · {plural(row.high_events, "flag")}</em>}
          {row.resume_pending > 0 && <em> · resume request</em>}
        </small>
      </div>
    </button>
  );
}, sameRow);

function MonitorTable({ rows, onOpen }) {
  return (
    <section className="panel">
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Candidate</th>
              <th>Status</th>
              <th>Round · time left</th>
              <th>Progress</th>
              <th>Secure window</th>
              <th>Violations</th>
              <th>Last seen</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <MonitorRow key={row.id} row={row} onOpen={onOpen} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const MonitorRow = memo(function MonitorRow({ row, onOpen }) {
  const end = roundEnd(row);
  return (
    <tr className={row.lock_open ? "row-alarm" : ""}>
      <td>
        <div className="candidate-name">
          <MiniAvatar name={row.name} />
          <div>
            <button className="table-link" onClick={() => onOpen(row.id)}>
              {row.name}
            </button>
            <small>
              {row.roll_number} <span>·</span> {row.set_name}
            </small>
          </div>
        </div>
      </td>
      <td>
        <Badge tone={row.status === "in_progress" ? "blue" : FINISHED.has(row.status) ? (row.status === "completed" ? "green" : "rose") : "gray"}>
          {statusLabel(row)}
        </Badge>
      </td>
      <td>
        {row.status === "in_progress" ? (
          <span className="date-cell">
            {row.round ? ROUND_LABEL[row.round] : "Between rounds"}
            <small>{end ? <Countdown until={end} /> : "—"}</small>
          </span>
        ) : (
          "—"
        )}
      </td>
      <td>
        {row.aptitude_total > 0 && <small className="table-meta">Aptitude {row.answered}/{row.aptitude_total}</small>}
        {row.coding_total > 0 && <small className="table-meta">Coding {row.submitted}/{row.coding_total}</small>}
      </td>
      <td>
        {row.lock_open ? (
          <Badge tone="rose">
            Countdown <SecondsLeft until={row.lock_open.deadline} />
          </Badge>
        ) : (
          <SecureIcons secure={row.secure} compact />
        )}
        {row.camera_missing && <small className="table-meta">No camera{row.camera_exempt ? " · allowed" : ""}</small>}
        {row.camera_waiting && <small className="table-meta flagged">No camera · can't start</small>}
      </td>
      <td>
        {row.violations}
        {row.max_violations ? ` / ${row.max_violations}` : ""}
        {row.high_events > 0 && <small className="table-meta flagged">{plural(row.high_events, "flag")}</small>}
      </td>
      <td>{row.last_seen ? <Ago at={row.last_seen} /> : "—"}</td>
      <td>
        <button className="icon-btn" aria-label={`Open live view for ${row.name}`} onClick={() => onOpen(row.id)}>
          <Eye size={16} />
        </button>
      </td>
    </tr>
  );
}, sameRow);

function ResumeRequests({ requests, onDone }) {
  const [busy, setBusy] = useState(""),
    [minutes, setMinutes] = useState({}),
    [error, setError] = useState("");
  const decide = async (request, decision) => {
    setBusy(request.id + decision);
    setError("");
    try {
      await api(`/admin/resume-requests/${request.id}/${decision}`, {
        method: "POST",
        body: { minutes: Number(minutes[request.id] || 0), note: decision === "approve" ? "Approved by the placement team" : "Declined by the placement team" },
      });
      onDone();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  return (
    <section className="panel resume-panel">
      <div className="panel-title">
        <div>
          <h2>
            Requests to continue <span className="count-bubble">{requests.length}</span>
          </h2>
          <p>Verify each situation, then let the candidate resume where they stopped with their remaining time.</p>
        </div>
        <span className="subtle-icon">
          <RotateCcw size={18} />
        </span>
      </div>
      <Alert>{error}</Alert>
      <div className="resume-list">
        {requests.map((r) => (
          <div className="resume-item" key={r.id}>
            <MiniAvatar name={r.name} />
            <div>
              <b>{r.name}</b>
              <small>
                {r.roll_number} · {FINISH_LABELS[r.finish_reason] || "finished"} · asked <Ago at={r.created_at} />
              </small>
              <p>“{r.reason}”</p>
            </div>
            <label className="extra-minutes" title="Extra minutes on top of the time the candidate had left">
              <span>Extra</span>
              <b>+</b>
              <input type="number" min={0} max={240} value={minutes[r.id] ?? 0} aria-label={`Extra minutes for ${r.name}`}
                     onChange={(e) => setMinutes((m) => ({ ...m, [r.id]: e.target.value }))} />
              <small>min</small>
            </label>
            <Button variant="secondary" icon={X} busy={busy === r.id + "deny"} onClick={() => decide(r, "deny")}>
              Decline
            </Button>
            <Button icon={Check} busy={busy === r.id + "approve"} onClick={() => decide(r, "approve")}>
              Approve
            </Button>
          </div>
        ))}
      </div>
    </section>
  );
}

function CandidateMonitor({ candidateId, onClose, onChanged }) {
  const [watching, setWatching] = useState(false);
  const { data, error, loading, reload } = useData(`/admin/monitor/${candidateId}`, watching ? 3000 : 8000);
  const [tab, setTab] = useState("live"),
    [message, setMessage] = useState(""),
    [kind, setKind] = useState("warning"),
    [minutes, setMinutes] = useState(10),
    [reason, setReason] = useState(""),
    [busy, setBusy] = useState(""),
    [notice, setNotice] = useState(""),
    [failure, setFailure] = useState(""),
    [zoom, setZoom] = useState(null),
    [cameraReason, setCameraReason] = useState(""),
    [endReason, setEndReason] = useState(""),
    [confirmEnd, setConfirmEnd] = useState(false),
    [confirmPurge, setConfirmPurge] = useState(false);
  const endConfirmRef = useRef(null);
  // The question appears below the button; on a short lab screen it would open out of sight.
  useEffect(() => {
    if (confirmEnd) endConfirmRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [confirmEnd]);
  const purge = async () => {
    setBusy("purge");
    setFailure("");
    setNotice("");
    try {
      const result = await api(`/admin/candidates/${candidateId}/media`, { method: "DELETE" });
      setNotice(`Deleted ${plural(result.deleted, "snapshot")} (${formatBytes(result.bytes)}). The report and timeline are kept.`);
      setConfirmPurge(false);
      setZoom(null);
      await reload();
      onChanged();
    } catch (e) {
      setFailure(e.message);
    } finally {
      setBusy("");
    }
  };
  const act = async (name, path, body, success) => {
    setBusy(name);
    setFailure("");
    setNotice("");
    try {
      await api(path, { method: "POST", body });
      setNotice(success);
      await reload();
      onChanged();
      return true;
    } catch (e) {
      setFailure(e.message);
      return false;
    } finally {
      setBusy("");
    }
  };
  const watch = async () => {
    const next = !watching;
    if (await act("watch", `/admin/candidates/${candidateId}/watch`, { seconds: next ? 600 : 0 }, next ? "Live view on: snapshots every few seconds for 10 minutes." : "Live view off."))
      setWatching(next);
  };
  useEffect(() => () => {
    if (watching) api(`/admin/candidates/${candidateId}/watch`, { method: "POST", body: { seconds: 0 } }).catch(() => {});
  }, [watching, candidateId]);
  if (!data)
    return (
      <Modal wide title="Live candidate view" onClose={onClose}>
        {loading ? (
          <Loading />
        ) : (
          <LoadEmpty icon={Eye} error={error} reload={reload} title="Couldn't load this candidate">
            They may have been removed, or the connection dropped.
          </LoadEmpty>
        )}
      </Modal>
    );
  const c = data.candidate;
  const latest = (kindName) => data.media.find((m) => m.kind === kindName);
  const camera = latest("camera") || latest("identity");
  const screen = latest("screen");
  const finished = FINISHED.has(c.status);
  const flow = data.flow;
  const round = flow?.rounds?.find((r) => r.key === flow.round);
  const client = data.consent?.client || {};
  const cam = data.camera || {};
  const stored = data.media_total || { count: data.media.length, bytes: 0 };
  // What the camera panel says when there is no photo to show.
  const noCameraPhoto =
    cam.mode === "off"
      ? "The camera is not included in this assessment"
      : cam.waiting
        ? "Can't start: no working camera"
        : cam.missing
          ? cam.exempt
            ? "Allowed to continue without a camera"
            : cam.mode === "optional"
              ? "Started without the camera (optional)"
              : "Started without a working camera"
          : "No camera snapshot yet";
  const cameraFact =
    cam.mode === "off"
      ? "Not included in this assessment"
      : cam.exempt
        ? `Not required for this candidate · ${cam.exempt.reason}`
        : cam.waiting
          ? `Required · can't start: ${cam.check?.issue || "no working camera"}`
          : cam.used === false
            ? `Optional · not used${cam.issue ? `: ${cam.issue}` : ""}`
            : cam.mode === "optional"
              ? cam.used
                ? "Optional · in use"
                : "Optional"
              : "Required";
  return (
    <Modal wide title={c.name} description={`${c.roll_number} · ${c.course} · ${c.set_name}`} onClose={onClose}>
      <div className="live-head">
        <Badge tone={c.status === "in_progress" ? "blue" : finished ? (c.status === "completed" ? "green" : "rose") : "gray"}>
          {statusLabel({ status: c.status, resuming: flow?.resuming })}
        </Badge>
        {round && (
          <span>
            {round.title} ·{" "}
            <b>
              <Countdown until={round.deadline} />
            </b>{" "}
            left
          </span>
        )}
        {flow && (
          <span>
            Violations <b>{flow.violations}</b>
            {data.policy.max_violations ? ` / ${data.policy.max_violations}` : ""}
          </span>
        )}
        {data.presence && (
          <span>
            Last seen <Ago at={data.presence.last_seen} />
          </span>
        )}
        {c.phone && (
          <span>
            Phone <b>{c.phone}</b>
          </span>
        )}
        {c.email && (
          <span>
            Email <b>{c.email}</b>
          </span>
        )}
        <Button variant={watching ? "primary" : "secondary"} icon={watching ? EyeOff : Eye} busy={busy === "watch"} onClick={watch} disabled={c.status !== "in_progress"}>
          {watching ? "Stop live view" : "Watch live"}
        </Button>
      </div>
      <Alert>{failure}</Alert>
      <Alert success>{notice}</Alert>
      <div className="tabs report-tabs">
        {[
          ["live", "Live view"],
          ["timeline", `Timeline (${data.events.length})`],
          ["gallery", `Snapshots (${stored.count})`],
          ["actions", "Actions"],
        ].map(([key, label]) => (
          <button key={key} className={tab === key ? "active" : ""} onClick={() => setTab(key)}>
            {label}
          </button>
        ))}
      </div>
      {tab === "live" && (
        <div className="live-grid">
          <figure className="live-frame">
            {camera ? (
              <img src={camera.url} alt="Latest camera snapshot" onClick={() => setZoom(camera)} />
            ) : (
              <span className="live-empty">
                {cam.missing ? <CameraOff size={24} /> : <Camera size={24} />}
                {noCameraPhoto}
                {cam.missing && !cam.exempt && cam.issue && <small className="live-empty-reason">{cam.issue}</small>}
              </span>
            )}
            <figcaption>
              <Camera size={13} /> Camera
              {camera && (
                <>
                  {" "}· {time(camera.created_at)} (<Ago at={camera.created_at} />)
                </>
              )}
            </figcaption>
          </figure>
          <figure className="live-frame">
            {screen ? <img src={screen.url} alt="Latest screen snapshot" onClick={() => setZoom(screen)} /> : <span className="live-empty"><MonitorUp size={24} />{data.policy.screen === "required" ? "No screen snapshot yet" : "Screen capture is off for this assessment"}</span>}
            <figcaption>
              <MonitorUp size={13} /> Screen
              {screen && (
                <>
                  {" "}· {time(screen.created_at)} (<Ago at={screen.created_at} />)
                </>
              )}
            </figcaption>
          </figure>
          <div className="live-facts">
            <h4>Secure window now</h4>
            <SecureIcons secure={data.presence?.state || {}} />
            <dl>
              <dt>Browser</dt>
              <dd>{client.browser || "—"} {client.platform ? `· ${client.platform}` : ""}</dd>
              <dt>System keys</dt>
              <dd>{client.keyboard_lock ? "Locked (Escape captured)" : "Not lockable in this browser"}</dd>
              <dt>Displays</dt>
              <dd>{client.displays_extended === true ? "Extended display reported" : client.displays_extended === false ? "Single display" : "Unknown"}</dd>
              <dt>Camera</dt>
              <dd>{cameraFact}</dd>
              <dt>IP address</dt>
              <dd>{data.presence?.ip || data.consent?.ip || "—"}</dd>
              <dt>Consent</dt>
              <dd>{data.consent?.at ? `${date(data.consent.at)} at ${time(data.consent.at)}` : "Not started"}</dd>
              <dt>Question</dt>
              <dd>{data.presence?.state?.question || "—"}</dd>
            </dl>
          </div>
        </div>
      )}
      {tab === "timeline" && (
        <div className="timeline">
          {!data.events.length ? (
            <Empty icon={ShieldCheck} title="No signals recorded">Signals appear here as the candidate works.</Empty>
          ) : (
            data.events.map((e) => (
              <div className={`timeline-row ${e.severity}`} key={e.id}>
                <span className="timeline-dot" />
                <div>
                  <b>{e.kind.replaceAll("_", " ")}</b>
                  {e.round && <Badge tone="gray">{ROUND_LABEL[e.round] || e.round}</Badge>}
                  {e.severity && e.severity !== "info" && <Badge tone={SEVERITY_TONE[e.severity] || "gray"}>{e.severity}</Badge>}
                  <p>{e.detail}</p>
                </div>
                <time>{time(e.created_at)}</time>
              </div>
            ))
          )}
        </div>
      )}
      {tab === "gallery" && (
        <>
          {stored.count > 0 && (
            <div className={`snapshot-tools ${confirmPurge ? "confirming" : ""}`}>
              <span className="snapshot-usage">
                <HardDrive size={16} />
                <span>
                  <b>{plural(stored.count, "snapshot")}</b> · {formatBytes(stored.bytes)} stored
                  {data.media.length < stored.count && <small> · newest {data.media.length} shown</small>}
                </span>
              </span>
              {!finished ? (
                <small className="snapshot-hint">Snapshots can be deleted once this attempt has finished.</small>
              ) : confirmPurge ? (
                <span className="snapshot-confirm">
                  <span>Delete all {plural(stored.count, "snapshot")} permanently? The report, scores and timeline stay.</span>
                  <Button variant="secondary" onClick={() => setConfirmPurge(false)} disabled={busy === "purge"}>
                    Keep them
                  </Button>
                  <Button className="btn-danger" icon={Trash2} busy={busy === "purge"} onClick={purge}>
                    Delete snapshots
                  </Button>
                </span>
              ) : (
                <Button variant="secondary" icon={Trash2} onClick={() => setConfirmPurge(true)}>
                  Delete all snapshots
                </Button>
              )}
            </div>
          )}
          <div className="snapshot-gallery">
            {!data.media.length ? (
              finished ? (
                <Empty icon={Camera} title="No snapshots stored">This candidate has no snapshots, or they were deleted to free storage.</Empty>
              ) : (
                <Empty icon={Camera} title="No snapshots yet">Snapshots arrive at the configured interval once the candidate starts.</Empty>
              )
            ) : (
              data.media.map((m) => (
                <button key={m.id} className="snapshot" onClick={() => setZoom(m)}>
                  <img src={m.url} alt={`${m.kind} snapshot at ${time(m.created_at)}`} loading="lazy" />
                  <span>
                    {m.kind} · {time(m.created_at)}
                  </span>
                </button>
              ))
            )}
          </div>
        </>
      )}
      {tab === "actions" && (
        <div className="monitor-actions">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              act("message", `/admin/candidates/${candidateId}/message`, { text: message.trim(), kind }, "Message delivered to the candidate's screen.").then((ok) => ok && setMessage(""));
            }}
          >
            <h3>
              <MessageSquareWarning size={17} /> Message the candidate
            </h3>
            <p className="form-note">Appears immediately over their test until acknowledged.</p>
            <div className="form-grid">
              <Field label="Type">
                <select value={kind} onChange={(e) => setKind(e.target.value)}>
                  <option value="warning">Warning</option>
                  <option value="info">Information</option>
                </select>
              </Field>
            </div>
            <Field label="Message">
              <textarea rows={2} minLength={2} maxLength={1000} required value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Please keep your face visible to the camera." />
            </Field>
            <Button type="submit" variant="secondary" icon={Send} busy={busy === "message"} disabled={message.trim().length < 2}>
              Send message
            </Button>
          </form>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const path = finished ? `/admin/candidates/${candidateId}/reopen` : `/admin/candidates/${candidateId}/extend`;
              act("time", path, { minutes: Number(minutes), reason: reason.trim() }, finished ? "Attempt reopened. The candidate returns to the ready page to continue." : "Time added to the current round and the overall deadline.");
            }}
          >
            <h3>
              <Clock3 size={17} /> {finished ? "Reopen the attempt" : "Add time"}
            </h3>
            <p className="form-note">
              {finished
                ? "The candidate continues the round they were in, with the time they had left plus these minutes."
                : "Adds minutes to the current round and the overall deadline (capped at the closing time)."}
            </p>
            <Field label={finished ? "Extra minutes" : "Minutes to add"}>
              <input type="number" min={finished ? 0 : 1} max={240} required value={minutes} onChange={(e) => setMinutes(e.target.value)} />
            </Field>
            <Field label="Reason (audited)">
              <textarea rows={2} minLength={5} maxLength={500} required value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Verified power cut in lab 3" />
            </Field>
            <Button type="submit" variant="secondary" icon={RotateCcw} busy={busy === "time"} disabled={reason.trim().length < 5 || c.status === "ready"}>
              {finished ? "Reopen attempt" : "Add time"}
            </Button>
          </form>
          {c.status === "in_progress" && (
            <form
              className="danger-zone"
              onSubmit={(e) => {
                e.preventDefault();
                if (!confirmEnd) return setConfirmEnd(true);
                act("end", `/admin/candidates/${candidateId}/terminate`, { reason: endReason.trim() }, "The attempt was ended and submitted.").then((ok) => {
                  if (ok) {
                    setEndReason("");
                    setConfirmEnd(false);
                  }
                });
              }}
            >
              <h3>
                <Ban size={17} /> End this attempt now
              </h3>
              <p className="form-note">For clear misconduct. Submits everything saved so far and ends the test for the candidate. They can request to continue later; you decide.</p>
              <Field label="Why end it (audited)">
                <textarea rows={2} minLength={5} maxLength={500} required value={endReason}
                          onChange={(e) => {
                            setEndReason(e.target.value);
                            setConfirmEnd(false);
                          }}
                          placeholder="Using a mobile phone after two warnings" />
              </Field>
              {confirmEnd ? (
                <div className="end-confirm" role="alert" ref={endConfirmRef}>
                  <span>End {c.name}'s attempt now? Their test ends and everything saved so far is submitted.</span>
                  <Button type="button" variant="secondary" onClick={() => setConfirmEnd(false)} disabled={busy === "end"}>
                    Keep going
                  </Button>
                  <Button type="submit" className="btn-danger" icon={Ban} busy={busy === "end"}>
                    Yes, end attempt
                  </Button>
                </div>
              ) : (
                <Button type="submit" variant="secondary" icon={Ban} disabled={endReason.trim().length < 5}>
                  End attempt
                </Button>
              )}
            </form>
          )}
          {data.policy.camera === "required" && !cam.exempt && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                act("camera", `/admin/candidates/${candidateId}/camera-exemption`, { reason: cameraReason.trim() },
                  "This candidate can now continue without a camera. Their camera is still used if it works.").then((ok) => ok && setCameraReason(""));
              }}
            >
              <h3>
                <CameraOff size={17} /> Continue without a camera
              </h3>
              <p className="form-note">
                For a computer with no working camera. The camera stops being required for this candidate only; an open camera countdown
                closes. Recorded in the timeline and audit log.
              </p>
              <Field label="Why no camera (audited)">
                <textarea rows={2} minLength={5} maxLength={500} required value={cameraReason} onChange={(e) => setCameraReason(e.target.value)}
                          placeholder="Lab desktop has no webcam; invigilator present" />
              </Field>
              <Button type="submit" variant="secondary" icon={CameraOff} busy={busy === "camera"} disabled={cameraReason.trim().length < 5}>
                Allow without camera
              </Button>
            </form>
          )}
          {data.resume_requests.length > 0 && (
            <div className="resume-history">
              <h3>Resume requests</h3>
              {data.resume_requests.map((r) => (
                <div key={r.id}>
                  <Badge tone={r.status === "approved" ? "green" : r.status === "denied" ? "rose" : "amber"}>{r.status}</Badge>
                  <span>“{r.reason}”</span>
                  <small>{time(r.created_at)}</small>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      {zoom && <SnapshotZoom media={zoom} onClose={() => setZoom(null)} />}
    </Modal>
  );
}

const statusTone = (status) =>
  status === "in_progress" ? "blue" : FINISHED.has(status) ? (status === "completed" ? "green" : "rose") : "gray";

const COMPACTION_TITLE = {
  running: "Compressing now",
  waiting: "On",
  halted: "Halted",
  paused: "Paused",
  off: "Off",
  unsupported: "Unavailable",
};

// Background compression of every assessment's snapshots: a separate low-priority
// process re-encodes them every few minutes. A failure halts it until resumed here.
function CompressionStatus({ onChanged }) {
  const { data, reload } = useData("/admin/snapshot-compaction", 10000);
  const [busy, setBusy] = useState(""),
    [failure, setFailure] = useState("");
  if (!data) return null;
  const act = async (action) => {
    setBusy(action);
    setFailure("");
    try {
      await api(`/admin/snapshot-compaction/${action}`, { method: "POST" });
      await reload();
      onChanged?.();
    } catch (e) {
      setFailure(e.message);
    } finally {
      setBusy("");
    }
  };
  const last = data.last_result || {};
  const description =
    data.status === "halted"
      ? `Stopped after a problem: ${data.halted_reason}. Snapshots stay exactly as they are; nothing is compressed until you resume.`
      : data.status === "paused"
        ? "Paused by an administrator. New snapshots are kept at full size until it is resumed."
        : data.status === "off"
          ? "Turned off on this server (CODZO_MEDIA_COMPACTION=off)."
          : data.status === "unsupported"
            ? "This server cannot compress images: the image library (Pillow) is not installed."
            : data.status === "running"
              ? "A separate low-priority process is compressing snapshots; it never slows down candidates."
              : last.status === "busy"
                ? `Postponed: ${last.reason}. It runs again once the server is quiet.`
                : `Every ${data.interval_minutes} minutes, a separate low-priority process re-encodes new snapshots. Originals are replaced only after verification.`;
  return (
    <section className={`compaction ${data.status} ${last.status === "busy" && data.status === "waiting" ? "deferred" : ""}`} aria-label="Background compression">
      <span className="compaction-icon">
        <Minimize2 size={18} />
      </span>
      <div className="compaction-copy">
        <b>Background compression · {COMPACTION_TITLE[data.status] || data.status}</b>
        <small>{description}</small>
        <span className="compaction-facts">
          <span>
            <b>{formatBytes(data.bytes_saved)}</b> saved
          </span>
          <span>
            <b>{data.compressed.toLocaleString()}</b> compressed
          </span>
          <span>
            <b>{data.pending.toLocaleString()}</b> waiting
          </span>
          {data.last_finished_at && <span>Last run <Ago at={data.last_finished_at} /></span>}
        </span>
        {failure && <Alert>{failure}</Alert>}
      </div>
      <div className="compaction-actions">
        {data.status === "halted" ? (
          <Button variant="secondary" icon={RotateCcw} busy={busy === "resume"} onClick={() => act("resume")}>
            Resume compression
          </Button>
        ) : data.status === "waiting" || data.status === "paused" ? (
          <>
            <Button variant="secondary" icon={Play} busy={busy === "run"} disabled={Boolean(busy)} onClick={() => act("run")}>
              {data.status === "paused" ? "Resume" : "Run now"}
            </Button>
            {data.status === "waiting" && (
              <Button variant="ghost" icon={Pause} busy={busy === "pause"} disabled={Boolean(busy)} onClick={() => act("pause")}>
                Pause
              </Button>
            )}
          </>
        ) : null}
      </div>
    </section>
  );
}

// Bulk clean-up for a large drive: delete the snapshots of candidates whose
// attempts have finished. Anyone still working keeps theirs; reports, scores and
// integrity timelines are never deleted.
function SnapshotCleanup({ assessmentId, title, onClose, onChanged }) {
  const { data, error, loading, reload } = useData(`/admin/assessments/${assessmentId}/media`);
  const [chosen, setChosen] = useState(null),
    [search, setSearch] = useState(""),
    [confirm, setConfirm] = useState(false),
    [busy, setBusy] = useState(false),
    [failure, setFailure] = useState(""),
    [notice, setNotice] = useState("");
  const rows = data?.candidates || [];
  const finished = rows.filter((r) => r.finished);
  useEffect(() => {
    // Every finished candidate starts selected; the confirmation step guards the delete.
    if (data && chosen === null) setChosen(new Set(data.candidates.filter((r) => r.finished).map((r) => r.id)));
  }, [data]);
  const picked = chosen || new Set();
  const selected = finished.filter((r) => picked.has(r.id));
  const selectedBytes = selected.reduce((n, r) => n + r.bytes, 0);
  const selectedCount = selected.reduce((n, r) => n + r.count, 0);
  const allChosen = finished.length > 0 && selected.length === finished.length;
  const text = search.trim().toLowerCase();
  const visible = rows.filter((r) => !text || `${r.name} ${r.roll_number} ${r.set_name}`.toLowerCase().includes(text));
  const toggle = (id) =>
    setChosen((current) => {
      const next = new Set(current || []);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const remove = async () => {
    setBusy(true);
    setFailure("");
    setNotice("");
    try {
      const result = await api(`/admin/assessments/${assessmentId}/media/purge`, {
        method: "POST",
        body: { candidate_ids: selected.map((r) => r.id) },
        signal: AbortSignal.timeout(120_000),
      });
      setNotice(
        `Deleted ${plural(result.deleted, "snapshot")} (${formatBytes(result.bytes)}) of ${plural(result.candidates, "finished candidate")}.` +
          (result.skipped ? ` ${plural(result.skipped, "candidate")} still working kept their snapshots.` : ""),
      );
      setConfirm(false);
      setChosen(new Set());
      await reload();
      onChanged?.();
    } catch (e) {
      setFailure(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      wide
      title="Clean up snapshots"
      description={`${title ? `${title} · ` : ""}Free storage by deleting the photos of candidates who have finished.`}
      onClose={() => !busy && onClose()}
    >
      {!data ? (
        loading ? (
          <Loading />
        ) : (
          <LoadEmpty icon={HardDrive} error={error} reload={reload} title="Couldn't load snapshot storage" />
        )
      ) : (
        <div className="cleanup">
          <CompressionStatus onChanged={reload} />
          <div className="cleanup-summary">
            <div>
              <small>Stored for this assessment</small>
              <b>{formatBytes(data.total.bytes)}</b>
              <span>{plural(data.total.count, "snapshot")}</span>
            </div>
            <div className="finished">
              <small>From finished candidates</small>
              <b>{formatBytes(data.finished.bytes)}</b>
              <span>
                {plural(data.finished.candidates, "candidate")} · {plural(data.finished.count, "snapshot")}
              </span>
            </div>
            <div className="chosen">
              <small>Selected to delete</small>
              <b>{formatBytes(selectedBytes)}</b>
              <span>
                {plural(selected.length, "candidate")} · {plural(selectedCount, "snapshot")}
              </span>
            </div>
          </div>
          <p className="form-note">
            Only finished attempts can be selected; candidates still working or about to resume keep their snapshots. Reports, scores and
            integrity timelines are never deleted.
          </p>
          <Alert>{failure}</Alert>
          <Alert success>{notice}</Alert>
          {!rows.length ? (
            <Empty icon={HardDrive} title="No snapshots stored">
              This assessment has no stored snapshots right now.
            </Empty>
          ) : (
            <>
              <div className="cleanup-toolbar">
                <label className="cleanup-all">
                  <input
                    type="checkbox"
                    checked={allChosen}
                    disabled={!finished.length || busy}
                    onChange={() => setChosen(allChosen ? new Set() : new Set(finished.map((r) => r.id)))}
                  />
                  <span>Select all finished ({finished.length})</span>
                </label>
                <SearchBox value={search} onChange={setSearch} placeholder="Find a candidate…" />
              </div>
              <div className="cleanup-list">
                {visible.map((r) => (
                  <label key={r.id} className={`cleanup-row ${r.finished ? "" : "locked"} ${picked.has(r.id) ? "picked" : ""}`}>
                    <input
                      type="checkbox"
                      checked={picked.has(r.id)}
                      disabled={!r.finished || busy}
                      onChange={() => toggle(r.id)}
                      aria-label={`Delete snapshots of ${r.name}`}
                    />
                    <MiniAvatar name={r.name} />
                    <span className="cleanup-who">
                      <b>{r.name}</b>
                      <small>
                        {r.roll_number} · {r.set_name}
                      </small>
                    </span>
                    <Badge tone={statusTone(r.status)}>{statusLabel(r)}</Badge>
                    <span className="cleanup-size">
                      <b>{formatBytes(r.bytes)}</b>
                      <small>{plural(r.count, "snapshot")}</small>
                    </span>
                  </label>
                ))}
                {!visible.length && <p className="cleanup-none">No candidate matches “{search.trim()}”.</p>}
              </div>
            </>
          )}
          <div className="modal-actions cleanup-actions">
            {confirm ? (
              <>
                <span className="cleanup-warning">
                  Permanently delete {plural(selectedCount, "snapshot")} ({formatBytes(selectedBytes)})? This cannot be undone.
                </span>
                <Button variant="secondary" onClick={() => setConfirm(false)} disabled={busy}>
                  Keep them
                </Button>
                <Button className="btn-danger" icon={Trash2} busy={busy} onClick={remove}>
                  Delete permanently
                </Button>
              </>
            ) : (
              <>
                <Button variant="secondary" onClick={onClose}>
                  Close
                </Button>
                <Button className="btn-danger" icon={Trash2} disabled={!selected.length} onClick={() => setConfirm(true)}>
                  Delete selected ({formatBytes(selectedBytes)})
                </Button>
              </>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}

const ruleEffect = (from, to) =>
  to === "off"
    ? "Everyone continues without a camera: candidates on the ready page start without one, and candidates already working stop sending photos."
    : to === "optional"
      ? from === "required"
        ? "Nobody needs a camera to start any more, and anyone in a camera countdown continues at once. Cameras already on keep taking photos."
        : "Candidates who have not started can turn on their camera for photos if they want to; nobody needs one to start."
      : "Every candidate will need a working camera to start. Nobody has started yet, so nobody is interrupted.";

// Roll numbers pasted from a spreadsheet or a message, each once, as joining stores them.
const parseRolls = (text) => [...new Set(text.split(/[\s,;]+/).map((roll) => roll.trim().toUpperCase()).filter(Boolean))];

// Camera access for one assessment: its camera rule (which can change after
// publishing) and, when a camera is required, who may start without one, many at a
// time: everyone waiting on the ready page, or pasted roll numbers (even before they join).
function CameraAccess({ assessmentId, title, initialTab, onClose, onChanged }) {
  const { data, error, loading, reload } = useData(`/admin/assessments/${assessmentId}/camera`, 5000);
  const [rule, setRule] = useState(null),
    [tab, setTab] = useState(initialTab === "rule" ? "waiting" : initialTab || "waiting"),
    [chosen, setChosen] = useState(null),
    [search, setSearch] = useState(""),
    [rolls, setRolls] = useState(""),
    [reason, setReason] = useState(""),
    [busy, setBusy] = useState(""),
    [failure, setFailure] = useState(""),
    [notice, setNotice] = useState("");
  const waiting = data?.waiting || [];
  // Everyone waiting stays selected until the selection is changed, including
  // candidates who reach the ready page while this is open.
  const picked = chosen || new Set(waiting.map((r) => r.id));
  const selected = waiting.filter((r) => picked.has(r.id));
  const allChosen = waiting.length > 0 && selected.length === waiting.length;
  const text = search.trim().toLowerCase();
  const visible = waiting.filter((r) => !text || `${r.name} ${r.roll_number} ${r.set_name}`.toLowerCase().includes(text));
  const parsed = parseRolls(rolls);
  const target = rule ?? data?.camera;
  const allowedCount = (data?.allowed.length || 0) + (data?.pre_approved.length || 0);
  const toggle = (id) =>
    setChosen(() => {
      const next = new Set(picked);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const run = async (name, work) => {
    setBusy(name);
    setFailure("");
    setNotice("");
    try {
      await work();
      await reload();
      onChanged?.();
    } catch (e) {
      setFailure(e.message);
    } finally {
      setBusy("");
    }
  };
  const saveRule = () =>
    run("rule", async () => {
      const result = await api(`/admin/assessments/${assessmentId}/camera`, { method: "PUT", body: { camera: target } });
      setRule(null);
      setNotice(
        `The camera rule is now “${CAMERA_TITLE[result.camera]}”.` +
          (result.countdowns_closed ? ` ${plural(result.countdowns_closed, "camera countdown")} closed.` : ""),
      );
    });
  const allow = (name, body) =>
    run(name, async () => {
      const result = await api(`/admin/assessments/${assessmentId}/camera/exemptions`, { method: "POST", body: { ...body, reason: reason.trim() } });
      const parts = [
        result.allowed > 0 && `${plural(result.allowed, "candidate")} can start without a camera now.`,
        result.pre_approved > 0 && `${plural(result.pre_approved, "roll number")} will be allowed on joining.`,
        result.already > 0 && `${result.already} already allowed.`,
        result.skipped > 0 && `${result.skipped} skipped (no secure window).`,
        result.not_found > 0 && `${result.not_found} no longer found.`,
      ].filter(Boolean);
      setNotice(parts.join(" ") || "Nothing needed changing.");
      setChosen(null);
      if (name === "rolls") setRolls("");
    });
  const withdraw = (roll) =>
    run(`withdraw-${roll}`, async () => {
      await api(`/admin/assessments/${assessmentId}/camera/exemptions/remove`, { method: "POST", body: { roll_numbers: [roll] } });
      setNotice(`${roll} is no longer allowed before joining.`);
    });
  const required = data?.camera === "required";
  return (
    <Modal
      wide
      title="Camera access"
      description={`${title ? `${title} · ` : ""}Choose how this assessment uses the camera and who may start without one.`}
      onClose={() => !busy && onClose()}
    >
      {!data ? (
        loading ? (
          <Loading />
        ) : (
          <LoadEmpty icon={Camera} error={error} reload={reload} title="Couldn't load camera access" />
        )
      ) : (
        <div className="camaccess">
          <h3 className="camaccess-heading">Camera rule</h3>
          <div className="camera-mode camaccess-rules" role="radiogroup" aria-label="Camera rule">
            {CAMERA_RULES.map(([key, label, description]) => {
              const locked = data.started && STRICTNESS[key] > STRICTNESS[data.camera];
              return (
                <label
                  key={key}
                  className={`${target === key ? "active" : ""} ${locked ? "locked" : ""}`}
                  title={locked ? "Candidates have started, so the rule can only be relaxed" : undefined}
                >
                  <input
                    type="radio"
                    name="camera-rule"
                    checked={target === key}
                    disabled={locked || Boolean(busy)}
                    onChange={() => setRule(key === data.camera ? null : key)}
                  />
                  <span>
                    <b>
                      {label}
                      {data.camera === key && <> <em>Current</em></>}
                    </b>
                    <small>{description}</small>
                  </span>
                </label>
              );
            })}
          </div>
          {target !== data.camera ? (
            <div className="camaccess-change">
              <span>{ruleEffect(data.camera, target)}</span>
              <Button variant="secondary" onClick={() => setRule(null)} disabled={busy === "rule"}>
                Keep current
              </Button>
              <Button icon={Check} busy={busy === "rule"} onClick={saveRule}>
                Switch to {CAMERA_TITLE[target]}
              </Button>
            </div>
          ) : (
            data.started &&
            data.camera !== "off" && <p className="form-note camaccess-hint">Candidates have started, so the camera rule can only be relaxed now.</p>
          )}
          <Alert>{failure}</Alert>
          <Alert success>{notice}</Alert>
          {required ? (
            <>
              <div className="tabs camaccess-tabs">
                {[
                  ["waiting", "Waiting", waiting.length],
                  ["rolls", "Roll numbers", 0],
                  ["allowed", "Allowed", allowedCount],
                ].map(([key, label, count]) => (
                  <button key={key} className={tab === key ? "active" : ""} onClick={() => setTab(key)}>
                    {label}
                    {count > 0 && <span>{count}</span>}
                  </button>
                ))}
              </div>
              {tab === "waiting" &&
                (waiting.length ? (
                  <>
                    <p className="form-note">
                      On the ready page with a camera that is missing, blocked or not working. Allowed candidates can start at once; their camera is
                      still used if it starts working.
                    </p>
                    <div className="cleanup-toolbar">
                      <label className="cleanup-all">
                        <input
                          type="checkbox"
                          checked={allChosen}
                          disabled={Boolean(busy)}
                          onChange={() => setChosen(allChosen ? new Set() : new Set(waiting.map((r) => r.id)))}
                        />
                        <span>Select everyone waiting ({waiting.length})</span>
                      </label>
                      <SearchBox value={search} onChange={setSearch} placeholder="Find a candidate…" />
                    </div>
                    <div className="camaccess-list">
                      {visible.map((r) => (
                        <label key={r.id} className={`camaccess-row ${picked.has(r.id) ? "picked" : ""}`}>
                          <input
                            type="checkbox"
                            checked={picked.has(r.id)}
                            disabled={Boolean(busy)}
                            onChange={() => toggle(r.id)}
                            aria-label={`Allow ${r.name} without a camera`}
                          />
                          <MiniAvatar name={r.name} />
                          <span className="camaccess-who">
                            <b>{r.name}</b>
                            <small>
                              {r.roll_number} · {r.set_name}
                            </small>
                          </span>
                          <span className="camaccess-issue" title={r.issue || undefined}>
                            <CameraOff size={13} />
                            {CAMERA_PROBLEM[r.status_check] || "No working camera"}
                          </span>
                          <small className="camaccess-when">
                            <Ago at={r.at} />
                          </small>
                        </label>
                      ))}
                      {!visible.length && <p className="cleanup-none">No candidate matches “{search.trim()}”.</p>}
                    </div>
                  </>
                ) : (
                  <Empty icon={UserCheck} title="Nobody is waiting">
                    Candidates whose camera is missing or not working appear here as soon as they reach the ready page.
                  </Empty>
                ))}
              {tab === "rolls" && (
                <>
                  <p className="form-note">
                    For lab rows or rooms without webcams. Roll numbers that have joined are allowed at once; the rest are allowed the moment they
                    join.
                  </p>
                  <Field label="Roll numbers" hint="Paste from a spreadsheet or a list; separate them with commas, spaces or new lines.">
                    <textarea
                      rows={4}
                      value={rolls}
                      spellCheck={false}
                      onChange={(e) => setRolls(e.target.value)}
                      placeholder={"23CSE001, 23CSE002\n23CSE017"}
                    />
                  </Field>
                  <p className={`camaccess-count ${parsed.length > 2000 ? "over" : ""}`}>
                    {parsed.length > 2000
                      ? `${plural(parsed.length, "roll number")}: allow at most 2,000 at a time.`
                      : parsed.length
                        ? `${plural(parsed.length, "roll number")}: ${parsed.slice(0, 6).join(", ")}${parsed.length > 6 ? ` and ${parsed.length - 6} more` : ""}`
                        : "No roll numbers entered yet."}
                  </p>
                </>
              )}
              {tab === "allowed" && (
                <>
                  {allowedCount ? (
                    <div className="camaccess-list">
                      {data.allowed.map((r) => (
                        <div key={r.id} className="camaccess-row done">
                          <MiniAvatar name={r.name} />
                          <span className="camaccess-who">
                            <b>{r.name}</b>
                            <small>
                              {r.roll_number} · {r.set_name}
                            </small>
                          </span>
                          <span className="camaccess-reason" title={r.reason}>
                            {r.reason}
                          </span>
                          <Badge tone={statusTone(r.status)}>{statusLabel(r)}</Badge>
                        </div>
                      ))}
                      {data.pre_approved.map((p) => (
                        <div key={p.roll_number} className="camaccess-row early">
                          <span className="camaccess-roll">
                            <Hourglass size={14} />
                          </span>
                          <span className="camaccess-who">
                            <b>{p.roll_number}</b>
                            <small>Not joined yet · allowed on joining</small>
                          </span>
                          <span className="camaccess-reason" title={p.reason}>
                            {p.reason}
                          </span>
                          <Button
                            variant="ghost"
                            icon={X}
                            busy={busy === `withdraw-${p.roll_number}`}
                            disabled={Boolean(busy)}
                            onClick={() => withdraw(p.roll_number)}
                          >
                            Withdraw
                          </Button>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <Empty icon={UserCheck} title="Nobody allowed yet">
                      Candidates you allow without a camera, and roll numbers allowed before joining, are listed here.
                    </Empty>
                  )}
                  <p className="form-note">An allowance lasts for the whole attempt and is recorded in the candidate's timeline and the audit log.</p>
                </>
              )}
              {(tab === "rolls" || (tab === "waiting" && waiting.length > 0)) && (
                <Field label="Reason (audited)">
                  <input
                    value={reason}
                    maxLength={500}
                    onChange={(e) => setReason(e.target.value)}
                    placeholder="Lab 3 desktops have no webcams; invigilator present"
                  />
                </Field>
              )}
            </>
          ) : (
            <div className="camaccess-note">
              {data.camera === "optional" ? <Camera size={18} /> : <CameraOff size={18} />}
              <span>
                {data.camera === "optional"
                  ? "With “Optional”, candidates decide on the ready page whether to turn on their camera and start by themselves, so nobody waits for you. The live monitor marks who started without one. Choose “Required” to make the camera strict."
                  : "The camera is not part of this assessment, so nobody needs to be allowed. Candidates start without a camera check."}
              </span>
            </div>
          )}
          <div className="modal-actions camaccess-actions">
            <Button variant="secondary" onClick={onClose} disabled={Boolean(busy)}>
              Close
            </Button>
            {required && tab === "waiting" && waiting.length > 0 && (
              <Button
                icon={UserCheck}
                busy={busy === "waiting"}
                disabled={!selected.length || reason.trim().length < 5}
                onClick={() => allow("waiting", { candidate_ids: selected.map((r) => r.id) })}
              >
                Allow {selected.length ? plural(selected.length, "candidate") : ""} without a camera
              </Button>
            )}
            {required && tab === "rolls" && (
              <Button
                icon={UserCheck}
                busy={busy === "rolls"}
                disabled={!parsed.length || parsed.length > 2000 || reason.trim().length < 5}
                onClick={() => allow("rolls", { roll_numbers: parsed })}
              >
                Allow {parsed.length ? plural(parsed.length, "roll number") : "roll numbers"}
              </Button>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}

// An enlarged snapshot over the candidate view. It is its own layer, so Escape
// closes just the snapshot and leaves the candidate view open.
function SnapshotZoom({ media, onClose }) {
  const ref = useRef(null);
  useLayer(ref, onClose);
  return (
    <div ref={ref} className="figure-zoom" role="dialog" aria-modal="true" aria-label="Snapshot" onClick={onClose}>
      <img src={media.url} alt={`${media.kind} snapshot`} />
      <button className="icon-btn" aria-label="Close snapshot">
        <X size={20} />
      </button>
    </div>
  );
}
