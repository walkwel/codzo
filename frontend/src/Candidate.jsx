import React, {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { marked } from "marked";
import DOMPurify from "dompurify";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Bookmark,
  BookmarkCheck,
  CalendarClock,
  Brain,
  Camera,
  CheckCircle2,
  ChevronRight,
  CircleDot,
  Clock3,
  Code2,
  Eraser,
  Expand,
  Eye,
  HelpCircle,
  Hourglass,
  ImageOff,
  Keyboard,
  Layers3,
  ListChecks,
  Loader2,
  LockKeyhole,
  LogOut,
  Mail,
  Maximize2,
  MonitorSmartphone,
  MonitorUp,
  NotebookPen,
  RotateCcw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Timer,
  Wifi,
  WifiOff,
  X,
  XCircle,
} from "lucide-react";
import { api, date, insideSafeExamBrowser, millis, time } from "./api";
import { Alert, Badge, Brand, Button, Loading, MiniAvatar, Modal, Progress } from "./ui";
import { CAPTURE_HTTPS_MESSAGE, detectEnvironment, hasCameraDevice, secure, secureContext, useSecure, watermarkStyle } from "./secure";
import { CameraDock, useCameraDocked } from "./camera";
import { QuestionClock } from "./questionClock";
import { ViolationCounter } from "./violations";

const CodingRound = lazy(() => import("./CodingRound"));

const clock = (seconds) => {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${h ? String(h).padStart(2, "0") + ":" : ""}${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};
const minutesLabel = (minutes) =>
  minutes >= 60
    ? `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`
    : `${minutes} min`;
// Exact time left for resumed rounds: "24 min 59 s", never a rounded-up promise.
const leftLabel = (seconds) => {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s} s`;
  const rest = s % 60;
  return `${minutesLabel(Math.floor(s / 60))}${rest ? ` ${rest} s` : ""}`;
};
const markdown = (text) => ({ __html: DOMPurify.sanitize(marked.parse(text || "")) });
// "Permission denied by system": the operating system, not the site, blocks capture.
const blockedBySystem = (e) => e?.name === "NotAllowedError" && /system/i.test(e?.message || "");
// Plain-language fixes for the standard getUserMedia failures.
const cameraProblem = (e) =>
  e?.name === "SecureContextError" || e?.name === "MediaCaptureUnsupportedError"
    ? e.message
    : blockedBySystem(e)
      ? "Your computer is blocking the camera for this browser. Allow camera access in your system privacy settings, then try again."
      : e?.name === "NotAllowedError" || e?.name === "SecurityError"
        ? "Camera access is blocked. Allow the camera for this site (the camera icon in the address bar), then try again."
        : e?.name === "NotFoundError" || e?.name === "OverconstrainedError"
          ? "No camera was found. Connect a webcam, then try again."
          : e?.name === "NotReadableError" || e?.name === "AbortError"
            ? "Your camera is in use by another app or could not start. Close apps such as Zoom or Teams, then try again."
            : `Camera unavailable: ${e?.message || "it could not be started"}. Check the camera permission for this site, then try again.`;
// How a failed camera start is reported to the placement team.
const cameraFailureKind = (e) =>
  e?.name === "NotFoundError" || e?.name === "OverconstrainedError"
    ? "missing"
    : e?.name === "NotAllowedError" || e?.name === "SecurityError"
      ? "blocked"
      : "failed";
// And for getDisplayMedia, which also needs a fresh click for every request.
const screenProblem = (e) =>
  e?.name === "SecureContextError" || e?.name === "MediaCaptureUnsupportedError" || e?.message?.includes("entire screen")
    ? e.message
    : blockedBySystem(e)
      ? "Your computer is blocking screen recording for this browser. Allow it in your system privacy settings (on a Mac: Privacy & Security, Screen Recording), then try again."
      : e?.name === "InvalidStateError"
        ? "Click once more to choose your entire screen; the browser needs a fresh click to share it."
        : "Screen sharing was not started. Choose “Entire screen” in the browser dialog.";
const FINISH_COPY = {
  auto_submitted: "Your test was submitted automatically because the secure window was left for too long or too many times.",
  connection_lost: "Your test was submitted automatically because the secure window lost its connection for too long.",
  terminated: "Your test was ended by the placement team.",
  expired: "The time for this assessment is over. Everything you saved before the deadline is recorded.",
  closed: "This assessment has been closed by the placement team.",
};

export default function Candidate({ logout }) {
  const [attempt, setAttempt] = useState(null),
    [error, setError] = useState(""),
    [now, setNow] = useState(Date.now());
  const offset = useRef(0);
  const view = useSecure();
  const refresh = useCallback(async () => {
    try {
      const a = await api("/candidate/attempt");
      offset.current = millis(a.server_time) - Date.now();
      setAttempt(a);
      setError("");
      return a;
    } catch (e) {
      setError(e.message);
    }
  }, []);
  const update = useCallback((a) => {
    if (a?.server_time) offset.current = millis(a.server_time) - Date.now();
    setAttempt(a);
  }, []);
  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 60_000);
    return () => clearInterval(id);
  }, [refresh]);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() + offset.current), 1000);
    return () => clearInterval(id);
  }, []);
  useEffect(() => {
    // The secure window ends with the attempt (completion, auto-submit, closure).
    if (attempt && attempt.status !== "in_progress" && secure.active) secure.stop();
  }, [attempt?.status]);
  useEffect(() => {
    secureContext.round = attempt?.flow?.round || null;
  }, [attempt?.flow?.round]);
  const policyKey = JSON.stringify(attempt?.proctoring || null);
  useEffect(() => {
    // A policy change mid-test (the placement team allowed this candidate to continue
    // without a camera) reaches the running secure window with the next refresh.
    if (attempt?.proctoring && secure.active) secure.setPolicy(attempt.proctoring);
  }, [policyKey]);
  useEffect(() => {
    // Without full screen or capture there is no gesture to wait for: after a reload,
    // reconnect heartbeats, clipboard rules and messages straight away.
    if (!attempt?.flow || attempt.status !== "in_progress" || secure.active) return;
    const policy = attempt.proctoring || {};
    // A camera is turned on by the candidate, so its policies return through the ready page.
    if (policy.lockdown || policy.camera === "required" || policy.camera === "optional" || policy.screen === "required") return;
    let cancelled = false;
    secure.claimTab(attempt.id).then((claimed) => {
      if (!claimed || cancelled || secure.active) return;
      secure.start(policy, {
        onStatus: () => refresh(),
        context: () => secureContext,
        initialLock: { violations: attempt.flow.violations || 0, max_violations: policy.max_violations, grace_seconds: policy.grace_seconds, open: attempt.flow.lock_open || null },
        serverTime: attempt.server_time,
      });
    });
    return () => {
      cancelled = true;
    };
  }, [attempt?.id, attempt?.status, refresh]);
  if (!attempt)
    return (
      <>
        <Alert>{error}</Alert>
        <Loading label="Preparing your assessment workspace…" />
      </>
    );
  const flow = attempt.flow;
  const watermark = attempt.proctoring?.watermark
    ? watermarkStyle(`${attempt.candidate.roll_number} · ${attempt.candidate.name}`)
    : undefined;
  if (!flow) {
    if (attempt.status !== "in_progress")
      return <Completion attempt={attempt} logout={logout} refresh={refresh} />;
    return (
      <Suspense fallback={<Loading label="Opening your coding workspace…" />}>
        <CodingRound attempt={attempt} setAttempt={update} refresh={refresh} logout={logout} now={now} />
      </Suspense>
    );
  }
  if (attempt.status === "ready")
    return <ReadyPage attempt={attempt} setAttempt={update} refresh={refresh} logout={logout} now={now} />;
  if (attempt.status !== "in_progress")
    return <Completion attempt={attempt} logout={logout} refresh={refresh} />;
  const policy = attempt.proctoring || {};
  const guarded = policy.lockdown || policy.camera === "required" || policy.camera === "optional" || policy.screen === "required";
  if (guarded && !view.active)
    return <ReadyPage attempt={attempt} setAttempt={update} refresh={refresh} logout={logout} now={now} rearm />;
  let content;
  if (flow.phase === "between")
    content = <RoundTransition attempt={attempt} setAttempt={update} refresh={refresh} now={now} />;
  else if (flow.round === "aptitude")
    content = <AptitudeRound attempt={attempt} setAttempt={update} refresh={refresh} now={now} watermark={watermark} />;
  else if (flow.round === "coding")
    content = (
      <Suspense fallback={<Loading label="Opening your coding workspace…" />}>
        <CodingRound attempt={attempt} setAttempt={update} refresh={refresh} logout={logout} now={now} watermark={watermark} />
      </Suspense>
    );
  else content = <Loading label="Preparing your next round…" />;
  return (
    <SecureLayer attempt={attempt} refresh={refresh} now={now}>
      {content}
    </SecureLayer>
  );
}

// ---------------------------------------------------------------- ready page

function CheckRow({ ok, warn, icon: Icon, title, children, action }) {
  return (
    <div className={`check-row ${ok ? "ok" : warn ? "warn" : "todo"}`}>
      <span className="check-icon">
        <Icon size={18} />
      </span>
      <div>
        <b>{title}</b>
        <small>{children}</small>
      </div>
      <span className="check-state">
        {action ||
          (ok ? (
            <CheckCircle2 size={18} />
          ) : warn ? (
            <AlertTriangle size={18} />
          ) : (
            <XCircle size={18} />
          ))}
      </span>
    </div>
  );
}

function ReadyPage({ attempt, setAttempt, refresh, logout, now, rearm = false }) {
  const policy = attempt.proctoring || {};
  const flow = attempt.flow;
  const resume = flow.resume;
  const env = useMemo(detectEnvironment, []);
  const view = useSecure();
  const [consents, setConsents] = useState({ rules: rearm, lockdown: rearm, camera: rearm, screen: rearm }),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [displays, setDisplays] = useState(env.displaysExtended),
    [cameraIssue, setCameraIssue] = useState(""),
    [cameraDevice, setCameraDevice] = useState(null),
    [cameraFailure, setCameraFailure] = useState(null);
  const preview = useRef(null);
  const reported = useRef("");
  useEffect(() => {
    const update = () => setDisplays(typeof window.screen?.isExtended === "boolean" ? window.screen.isExtended : null);
    window.screen?.addEventListener?.("change", update);
    return () => window.screen?.removeEventListener?.("change", update);
  }, []);
  useEffect(() => {
    if (preview.current && view.camera) {
      preview.current.srcObject = view.camera;
      preview.current.play?.().catch(() => {});
    }
  }, [view.camera, view.cameraLive]);
  const needCamera = policy.camera === "required";
  // "Optional" (the default): the candidate may turn the camera on for photos, or
  // simply start without it. Only "Required" (the administrator's choice) blocks.
  const optionalCamera = policy.camera === "optional";
  const cameraExempt = Boolean(policy.camera_exempt);
  useEffect(() => {
    if (!optionalCamera && !needCamera) return;
    // Re-checked when a webcam is plugged in or removed while this page is open.
    const check = () => hasCameraDevice().then(setCameraDevice);
    check();
    navigator.mediaDevices?.addEventListener?.("devicechange", check);
    return () => navigator.mediaDevices?.removeEventListener?.("devicechange", check);
  }, [optionalCamera, needCamera]);
  useEffect(() => {
    // The placement team took the camera out of this assessment: release it.
    if (policy.camera === "off" && !rearm) secure.disableCamera();
  }, [policy.camera]);
  // A required camera that cannot start is reported, so the placement team sees who is
  // stuck here and can let them continue without one (this page then updates itself).
  const cameraReport =
    rearm || !needCamera
      ? null
      : view.cameraLive
        ? { status: "ok", issue: "" }
        : !env.secureContext
          ? { status: "failed", issue: "The assessment link is not HTTPS, so the browser hides the camera" }
          : !env.camera
            ? { status: "failed", issue: "Camera capture is unavailable in this browser" }
            : cameraFailure || (cameraDevice === false ? { status: "missing", issue: "No camera is connected to this computer" } : null);
  const reportKey = cameraReport ? `${cameraReport.status}|${cameraReport.issue}` : "";
  useEffect(() => {
    if (!reportKey || reported.current === reportKey) return;
    // A working camera is worth reporting only to clear a problem on record.
    const problemOnRecord = attempt.camera_check || (reported.current && !reported.current.startsWith("ok|"));
    if (cameraReport.status === "ok" && !problemOnRecord) return;
    reported.current = reportKey;
    api("/candidate/camera-check", { method: "POST", body: { status: cameraReport.status, issue: cameraReport.issue.slice(0, 200) } }).catch(() => {
      reported.current = ""; // tried again with the next refresh
    });
  }, [reportKey, attempt]);
  const cameraWaiting = Boolean(cameraReport && cameraReport.status !== "ok");
  // Known not to work here: no capture support, no camera listed, or a failed start.
  const cameraUnavailable =
    optionalCamera && !view.cameraLive && (!env.secureContext || !env.camera || cameraDevice === false || Boolean(cameraIssue));
  const needScreen = policy.screen === "required";
  const captureNeedsHttps = (needCamera || needScreen) && !env.secureContext;
  const needSeb = policy.safe_exam_browser && !insideSafeExamBrowser();
  const blockedDevice = policy.lockdown && env.mobile;
  const browserOk = !policy.chromium_only || env.keyboardLock;
  const displaysOk = !policy.single_monitor || displays !== true;
  const missing = [
    captureNeedsHttps && "an HTTPS assessment link",
    needSeb && "Safe Exam Browser",
    blockedDevice && "a laptop or desktop computer",
    !browserOk && "Chrome or Edge",
    !displaysOk && "a single display",
    needCamera && !view.cameraLive && "camera",
    needScreen && !view.screenLive && "entire-screen sharing",
    policy.lockdown && !env.fullscreen && "full-screen support",
    !rearm && !consents.rules && "accepting the rules",
    !rearm && policy.lockdown && !consents.lockdown && "secure-window consent",
    // A camera turned on is used only with photo consent; an optional one can be turned off instead.
    !rearm && (needCamera || (optionalCamera && view.cameraLive)) && !consents.camera && (needCamera ? "camera consent" : "photo consent (or turn the camera off)"),
    !rearm && needScreen && !consents.screen && "screen-capture consent",
  ].filter(Boolean);
  const ready = missing.length === 0;
  // A reopen scheduled for later: the page waits, and Start unlocks by itself at the opening time.
  const opensAt = attempt.assessment?.starts_at;
  const waitingToOpen = !rearm && Boolean(opensAt) && millis(opensAt) > now;
  const lockOpen = flow.lock_open;
  const graceLeft = lockOpen ? Math.max(0, millis(lockOpen.deadline) - now) / 1000 : null;
  const enable = async (kind) => {
    setBusy(kind);
    setError("");
    try {
      if (kind === "camera") {
        await secure.enableCamera();
        setCameraIssue("");
        setCameraFailure(null);
      } else await secure.enableScreen();
    } catch (e) {
      if (kind === "camera") setCameraFailure({ status: cameraFailureKind(e), issue: cameraProblem(e) });
      if (kind === "camera" && optionalCamera) setCameraIssue(cameraProblem(e));
      else setError(kind === "camera" ? cameraProblem(e) : screenProblem(e));
    } finally {
      setBusy("");
    }
  };
  // Why this computer starts without a camera, for the placement team.
  const cameraReason = () =>
    (!env.secureContext
      ? "The assessment link is not HTTPS, so the browser hides the camera"
      : !env.camera
        ? "Camera capture is unavailable in this browser"
        : cameraIssue || (cameraDevice === false ? "No camera is connected to this computer" : "The camera was not turned on")
    ).slice(0, 160);
  const begin = async () => {
    setBusy("start");
    setError("");
    try {
      if (!(await secure.claimTab(attempt.id))) {
        setError("This assessment is already open in another tab or window. Close the other one and try again.");
        return;
      }
      if (policy.lockdown) await secure.enterFullscreen();
      let result = attempt;
      if (!rearm) {
        const cameraReady = view.cameraLive || secure.view().cameraLive;
        result = await api("/candidate/start", {
          method: "POST",
          body: {
            accept: true,
            // With an optional camera, starting without it is the candidate's choice. The
            // flag is still sent so a server running the previous release accepts it too.
            consents: optionalCamera ? { ...consents, no_camera: !cameraReady } : consents,
            client: {
              client_id: secure.clientId,
              browser: env.browser,
              platform: String(env.platform || "").slice(0, 80),
              fullscreen: Boolean(document.fullscreenElement) || !policy.lockdown,
              keyboard_lock: secure.keyboardLocked,
              displays_extended: displays,
              camera_ready: cameraReady,
              ...(optionalCamera ? { camera_issue: cameraReady ? null : cameraReason() } : {}),
              screen_surface: secure.screenSurface(),
              screen_width: window.screen?.width || null,
              screen_height: window.screen?.height || null,
            },
          },
        });
      }
      secure.start(result.proctoring || policy, {
        onStatus: () => refresh(),
        context: () => secureContext,
        initialLock: { violations: result.flow?.violations || 0, max_violations: policy.max_violations, grace_seconds: policy.grace_seconds, open: result.flow?.lock_open || null },
        serverTime: result.server_time,
      });
      if (rearm) secure.tryRestore();
      setAttempt(rearm ? await refresh() : result);
    } catch (e) {
      setError(e.message || "The secure window could not start. Try again.");
      if (!rearm && document.fullscreenElement) document.exitFullscreen().catch(() => {});
    } finally {
      setBusy("");
    }
  };
  const ready_page = attempt.ready_page || {};
  const totalMinutes = attempt.assessment.duration_minutes;
  return (
    <div className="ready-page">
      <nav className="entry-nav ready-nav">
        <Brand />
        <div className="ready-identity">
          <MiniAvatar name={attempt.candidate.name} />
          <span>
            <b>{attempt.candidate.name}</b>
            <small>
              {attempt.candidate.roll_number} · {attempt.set.name}
            </small>
          </span>
          <Button variant="ghost" icon={LogOut} onClick={() => logout().catch((e) => setError(e.message))}>
            Sign out
          </Button>
        </div>
      </nav>
      <main className="ready-main">
        <section className="ready-hero">
          <span className="pill">
            <Sparkles size={14} />
            {rearm
              ? "Return to your secure window"
              : resume
                ? resume.reason === "assessment_reopened"
                  ? "Assessment reopened"
                  : "Approved to continue"
                : attempt.assessment.title}
          </span>
          <h1>
            {rearm ? (
              <>
                Welcome back. <em>Pick up where you left off.</em>
              </>
            ) : resume ? (
              <>
                Ready to continue? <em>Your progress is safe.</em>
              </>
            ) : (
              <>
                {ready_page.headline || "Before you begin"}. <em>Make it count.</em>
              </>
            )}
          </h1>
          {rearm ? (
            <p>
              Your assessment is still running on the server clock. Restore the secure window to continue
              {graceLeft !== null && graceLeft > 0 ? ` within ${Math.ceil(graceLeft)} seconds to avoid automatic submission` : ""}.
            </p>
          ) : resume && resume.reason === "assessment_reopened" ? (
            <p>
              The placement team reopened this assessment. You will continue {flow.rounds[resume.round_index]?.title} with{" "}
              <b>{leftLabel(resume.round_remaining)}</b> remaining, the time you had left when it was closed. Your saved answers are kept.
            </p>
          ) : resume ? (
            <p>
              The placement team approved your request. You will continue {flow.rounds[resume.round_index]?.title} with{" "}
              <b>{leftLabel(resume.round_remaining)}</b> remaining. Your saved answers are kept.
            </p>
          ) : (
            <div className="ready-intro" dangerouslySetInnerHTML={markdown(ready_page.intro)} />
          )}
          <div className="ready-timeline">
            {attempt.round_plan.map((r, i) => {
              const state = flow.rounds[i];
              const resumed = resume && !rearm && resume.round_index === i;
              return (
                <div className={`ready-round ${state?.status || "upcoming"}`} key={r.key}>
                  <span className="ready-round-index">{state?.status === "completed" ? <CheckCircle2 size={18} /> : i + 1}</span>
                  <div>
                    <small>ROUND {i + 1}</small>
                    <b>{r.title}</b>
                    <span>
                      {resumed ? `${leftLabel(resume.round_remaining)} left` : minutesLabel(r.duration_minutes)} ·{" "}
                      {r.key === "aptitude" ? `${r.items} questions` : `${r.items} ${r.items === 1 ? "problem" : "problems"}`}
                    </span>
                  </div>
                  {r.key === "aptitude" ? <Brain size={22} /> : <Code2 size={22} />}
                </div>
              );
            })}
            <div className="ready-total">
              <Clock3 size={17} />
              {rearm ? (
                <span>
                  Time left <b>{clock(Math.max(0, (millis(attempt.deadline) - now) / 1000))}</b>
                  <small>The timer is running</small>
                </span>
              ) : resume ? (
                <span>
                  Time left <b>{leftLabel(resume.overall_remaining)}</b>
                  <small>Resumes when you press Resume</small>
                </span>
              ) : (
                <span>
                  Overall time <b>{minutesLabel(totalMinutes)}</b>
                  <small>Starts when you press Start</small>
                </span>
              )}
            </div>
          </div>
        </section>
        <section className="ready-grid">
          {!rearm && (
            <div className="ready-card rules-card">
              <h2>Do this</h2>
              <ul className="rule-list good">
                {(ready_page.dos || []).map((item) => (
                  <li key={item}>
                    <CheckCircle2 size={16} />
                    {item}
                  </li>
                ))}
              </ul>
              <h2>Never do this</h2>
              <ul className="rule-list bad">
                {(ready_page.donts || []).map((item) => (
                  <li key={item}>
                    <XCircle size={16} />
                    {item}
                  </li>
                ))}
              </ul>
              {attempt.assessment.instructions && (
                <div className="ready-instructions">
                  <h3>From your placement team</h3>
                  <p>{attempt.assessment.instructions}</p>
                </div>
              )}
            </div>
          )}
          <div className="ready-card system-card">
            <h2>{rearm ? "Restore the secure window" : "System check"}</h2>
            <Alert>{captureNeedsHttps ? CAPTURE_HTTPS_MESSAGE : ""}</Alert>
            {policy.lockdown && (
              <div className="secure-explainer">
                <LockKeyhole size={18} />
                <span>
                  The test runs in a locked full-screen window. Leaving it starts a <b>{policy.grace_seconds}-second</b> countdown;
                  {policy.max_violations
                    ? ` after ${policy.max_violations} ${policy.max_violations === 1 ? "warning" : "warnings"}, the next exit submits your test automatically.`
                    : " every exit is recorded for the placement team."}
                </span>
              </div>
            )}
            <div className="check-list">
              {needSeb && (
                <CheckRow icon={ShieldAlert} title="Safe Exam Browser required">
                  Open this assessment in Safe Exam Browser using the configuration from your placement team.
                </CheckRow>
              )}
              <CheckRow
                ok={!blockedDevice && (env.chromium || !policy.chromium_only)}
                warn={!env.chromium && !policy.chromium_only}
                icon={MonitorSmartphone}
                title={env.browser}
              >
                {blockedDevice
                  ? "Use a laptop or desktop computer. Phones and tablets cannot run the secure window."
                  : env.chromium
                    ? "Supported browser"
                    : policy.chromium_only
                      ? "This assessment requires Google Chrome or Microsoft Edge."
                      : "Chrome or Edge is recommended for the strictest secure window."}
              </CheckRow>
              {policy.lockdown && (
                <CheckRow ok={env.fullscreen} warn={env.fullscreen && !env.keyboardLock} icon={Maximize2} title="Secure full screen">
                  {!env.fullscreen
                    ? "This browser cannot open a full-screen window."
                    : env.keyboardLock
                      ? "Full screen with system keys locked (hold Escape to leave)"
                      : "Full screen available; system keys cannot be locked in this browser"}
                </CheckRow>
              )}
              {policy.single_monitor && (
                <CheckRow ok={displays !== true} warn={displays === null} icon={MonitorUp} title="Single display">
                  {displays === true
                    ? "A second display is connected. Disconnect it to continue."
                    : displays === null
                      ? "Use only one display during the assessment."
                      : "One display detected"}
                </CheckRow>
              )}
              {needCamera && (
                <CheckRow
                  ok={view.cameraLive}
                  icon={Camera}
                  title="Camera"
                  action={
                    view.cameraLive ? (
                      <video ref={preview} className="camera-preview" muted playsInline aria-label="Your camera preview" />
                    ) : (
                      <Button variant="secondary" busy={busy === "camera"} disabled={!env.secureContext || !env.camera} onClick={() => enable("camera")}>
                        {view.cameraDropped ? "Turn camera on again" : "Enable camera"}
                      </Button>
                    )
                  }
                >
                  {!env.secureContext
                    ? "Camera access requires an HTTPS assessment link."
                    : !env.camera
                      ? "Camera capture is unavailable in this browser. Use a supported desktop version of Chrome or Edge."
                      : view.cameraLive
                        ? "Your camera is on. Keep your face visible."
                        : view.cameraDropped
                          ? "Your camera stopped. Check that no other app is using it, then turn it on again."
                          : cameraDevice === false
                            ? "No camera is connected to this computer. Connect a webcam, then enable it."
                            : "Periodic photos confirm that you are taking the test."}
                </CheckRow>
              )}
              {optionalCamera && (
                <CheckRow
                  ok={view.cameraLive || cameraExempt}
                  warn={cameraUnavailable}
                  icon={Camera}
                  title="Camera · optional"
                  action={
                    view.cameraLive ? (
                      <span className="camera-optional-on">
                        <video ref={preview} className="camera-preview" muted playsInline aria-label="Your camera preview" />
                        {!rearm && (
                          <button
                            type="button"
                            className="camera-off-button"
                            onClick={() => {
                              secure.disableCamera();
                              setConsents((c) => ({ ...c, camera: false }));
                            }}
                          >
                            Turn off
                          </button>
                        )}
                      </span>
                    ) : cameraExempt || !env.secureContext || !env.camera ? undefined : (
                      <Button variant="secondary" busy={busy === "camera"} onClick={() => enable("camera")}>
                        {cameraIssue ? "Try again" : view.cameraDropped ? "Turn camera on again" : "Enable camera"}
                      </Button>
                    )
                  }
                >
                  {view.cameraLive
                    ? "Your camera is on. Keep your face visible."
                    : cameraExempt
                      ? "The placement team allowed you to take this assessment without a camera."
                      : !env.secureContext
                        ? "This link is not HTTPS, so the camera cannot be used here. You can continue without it."
                        : !env.camera
                          ? "This browser cannot use a camera. You can continue without it."
                          : cameraIssue
                            ? `${cameraIssue} If it still does not work, you can continue without a camera.`
                            : cameraDevice === false
                              ? "No camera is connected to this computer. You can continue without it."
                              : view.cameraDropped
                                ? "Your camera stopped. Turn it on again, or continue without it."
                                : "Optional for this assessment: turn it on for periodic photos, or start without it."}
                </CheckRow>
              )}
              {needScreen && (
                <CheckRow
                  ok={view.screenLive}
                  icon={MonitorUp}
                  title="Entire screen"
                  action={
                    view.screenLive ? undefined : (
                      <Button variant="secondary" busy={busy === "screen"} disabled={!env.secureContext || !env.screenShare} onClick={() => enable("screen")}>
                        Share screen
                      </Button>
                    )
                  }
                >
                  {!env.secureContext
                    ? "Screen sharing requires an HTTPS assessment link."
                    : !env.screenShare
                      ? "Screen sharing is unavailable in this browser. Use a supported desktop version of Chrome or Edge."
                      : view.screenLive ? "Your entire screen is shared." : "Choose “Entire screen” in the dialog."}
                </CheckRow>
              )}
              <CheckRow ok={navigator.onLine} icon={navigator.onLine ? Wifi : WifiOff} title="Connection">
                {navigator.onLine ? "Connected to the assessment server" : "Reconnect to the internet to start"}
              </CheckRow>
            </div>
            {cameraWaiting && (
              <div className="camera-waiting" role="status">
                <Hourglass size={18} />
                <span>
                  <b>Waiting for the placement team</b>
                  This assessment needs a camera, and yours is not working. The placement team can see this and can let you continue without
                  one. Keep this page open; it updates by itself.
                </span>
              </div>
            )}
            {!rearm && (
              <div className="consents">
                <label>
                  <input type="checkbox" checked={consents.rules} onChange={(e) => setConsents((c) => ({ ...c, rules: e.target.checked }))} />
                  <span>{ready_page.declaration || "I will follow the assessment rules."}</span>
                </label>
                {policy.lockdown && (
                  <label>
                    <input type="checkbox" checked={consents.lockdown} onChange={(e) => setConsents((c) => ({ ...c, lockdown: e.target.checked }))} />
                    <span>
                      I allow the secure window to lock my browser in full screen and block shortcuts until I finish every round.
                    </span>
                  </label>
                )}
                {(needCamera || (optionalCamera && view.cameraLive)) && (
                  <label>
                    <input type="checkbox" checked={consents.camera} onChange={(e) => setConsents((c) => ({ ...c, camera: e.target.checked }))} />
                    <span>I consent to periodic camera photos being shared with the placement team for this assessment.</span>
                  </label>
                )}
                {needScreen && (
                  <label>
                    <input type="checkbox" checked={consents.screen} onChange={(e) => setConsents((c) => ({ ...c, screen: e.target.checked }))} />
                    <span>I consent to periodic screenshots of my entire screen being shared with the placement team.</span>
                  </label>
                )}
              </div>
            )}
            {waitingToOpen && (
              <div className="camera-waiting opens-later" role="status">
                <CalendarClock size={18} />
                <span>
                  <b>
                    Opens on {date(opensAt)} at {time(opensAt)}
                  </b>
                  {resume ? "You can resume" : "You can start"} then; this page unlocks by itself. Your time does not run while you wait.
                </span>
              </div>
            )}
            <Alert>{error}</Alert>
            <Button
              className="start-button"
              icon={rearm ? Maximize2 : ArrowRight}
              busy={busy === "start"}
              disabled={!ready || waitingToOpen || !!busy}
              onClick={begin}
            >
              {rearm ? "Return to secure window" : resume ? "Resume assessment" : "Start assessment"}
            </Button>
            {!ready && (
              <p className="start-missing" role="status">
                Still needed: {missing.join(", ")}.
              </p>
            )}
            <p className="start-note">
              <ShieldCheck size={14} />
              {rearm
                ? "Your answers are saved. The server timer kept running."
                : "Your answers save automatically. Do not refresh or close this window during the test."}
            </p>
          </div>
        </section>
      </main>
    </div>
  );
}

// ---------------------------------------------------------------- secure layer

const BREAK_COPY = {
  fullscreen_exit: "Full screen was closed",
  tab_hidden: "You switched to another tab, window or app",
  window_blur: "Focus moved outside the assessment",
  screen_share_ended: "Screen sharing stopped",
  camera_ended: "Your camera stopped",
  multiple_displays: "A second display was detected",
  page_unload: "The test page was closed or reloaded",
};

function SecureLayer({ attempt, refresh, now, children }) {
  const view = useSecure();
  const policy = attempt.proctoring || {};
  const [restoring, setRestoring] = useState(false),
    [error, setError] = useState(""),
    [mini, setMini] = useState(false);
  const bubble = useRef(null);
  const docked = useCameraDocked();
  const open = view.lock?.open;
  const left = open ? Math.max(0, millis(open.deadline) - now) / 1000 : 0;
  useEffect(() => {
    if (open && left <= 0) {
      const id = setTimeout(refresh, 1500);
      return () => clearTimeout(id);
    }
  }, [open, left <= 0, refresh]);
  useEffect(() => {
    if (bubble.current && view.camera) {
      bubble.current.srcObject = view.camera;
      bubble.current.play?.().catch(() => {});
    }
  }, [view.camera, mini, docked]);
  const restore = async () => {
    setRestoring(true);
    setError("");
    try {
      if (policy.lockdown && !document.fullscreenElement) await secure.enterFullscreen();
      if (policy.camera === "required" && !view.cameraLive) {
        try {
          await secure.enableCamera();
        } catch (e) {
          throw new Error(cameraProblem(e));
        }
      }
      if (policy.screen === "required" && !view.screenLive) {
        try {
          await secure.enableScreen();
        } catch (e) {
          // Re-entering full screen used up this click; the next one opens the screen picker.
          throw new Error(screenProblem(e));
        }
      }
      await secure.tryRestore();
    } catch (e) {
      setError(e.message || "Could not restore the secure window. Try again.");
    } finally {
      setRestoring(false);
    }
  };
  const max = view.lock?.max_violations || policy.max_violations || 0;
  const violations = view.lock?.violations || 0;
  const message = view.messages?.[0];
  return (
    <div className={`secure-root ${policy.block_clipboard ? "no-select" : ""}`}>
      {children}
      {(policy.camera === "required" || policy.camera === "optional") && view.cameraLive && !docked && (
        <button className={`camera-bubble ${mini ? "mini" : ""}`} onClick={() => setMini((m) => !m)} aria-label={mini ? "Show camera preview" : "Minimise camera preview"}>
          {!mini && <video ref={bubble} muted playsInline />}
          <span className="rec-dot" />
          {mini && <Camera size={15} />}
        </button>
      )}
      {view.live && <div className="live-banner"><Eye size={14} /> The placement team is viewing your session</div>}
      {view.toast && (
        <div className="secure-toast" role="status">
          <ShieldAlert size={16} />
          {view.toast.text}
        </div>
      )}
      {open && (
        <div className="lock-overlay" role="alertdialog" aria-modal="true" aria-labelledby="lock-title">
          <div className="lock-card">
            <div className={`lock-ring ${left <= 5 ? "urgent" : ""}`} style={{ "--progress": `${Math.min(100, (left / (policy.grace_seconds || 15)) * 100)}%` }}>
              <b>{Math.ceil(left)}</b>
              <small>seconds</small>
            </div>
            <span className="eyebrow">SECURE WINDOW INTERRUPTED</span>
            <h2 id="lock-title">{BREAK_COPY[open.kind] || "You left the secure window"}</h2>
            <p>
              {left > 0
                ? "Return to the secure window now. If you do not, your test will be submitted automatically when the countdown ends."
                : "Time is up. Your test is being submitted automatically…"}
            </p>
            {max > 0 && (
              <div className={`violation-meter ${violations >= max ? "final" : ""}`}>
                {Array.from({ length: max }, (_, i) => (
                  <span key={i} className={i < violations ? "used" : ""} />
                ))}
                <small>
                  {violations >= max
                    ? "Final warning: the next exit submits your test immediately."
                    : `Warning ${violations} of ${max}`}
                </small>
              </div>
            )}
            <Alert>{error}</Alert>
            {left > 0 ? (
              <Button icon={Maximize2} busy={restoring} onClick={restore}>
                Return to secure window
              </Button>
            ) : (
              <Loading label="Submitting your test…" />
            )}
          </div>
        </div>
      )}
      {message && !open && (
        <Modal title={message.kind === "warning" ? "From your invigilator" : "From the placement team"} onClose={() => secure.acknowledge(message.id)}>
          <div className={`invigilator-message ${message.kind}`}>
            <Mail size={20} />
            <p>{message.text}</p>
          </div>
          <div className="modal-actions">
            <Button icon={CheckCircle2} onClick={() => secure.acknowledge(message.id)}>
              I understand
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- aptitude round

const QUEUE_KEY = (id) => `walkwel-aptitude-queue:${id}`;

function QuestionFigure({ src, number, onZoom }) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <div className="question-figure failed" role="note">
        <ImageOff size={18} />
        <span>The figure for this question could not be shown. Tell your invigilator, then answer from the text.</span>
      </div>
    );
  }
  return (
    <button className="question-figure" onClick={onZoom} aria-label="Enlarge figure">
      <img src={src} alt={`Figure for question ${number}`} onError={() => setFailed(true)} />
      <span>
        <Expand size={14} /> Enlarge
      </span>
    </button>
  );
}

function AptitudeRound({ attempt, setAttempt, refresh, now, watermark }) {
  const flow = attempt.flow;
  const roundIndex = flow.rounds.findIndex((r) => r.key === "aptitude");
  const [paper, setPaper] = useState(null),
    [answers, setAnswers] = useState({}),
    [marked, setMarked] = useState({}),
    [visited, setVisited] = useState({}),
    [index, setIndex] = useState(0),
    [filter, setFilter] = useState("all"),
    [saving, setSaving] = useState({}),
    [error, setError] = useState(""),
    [confirm, setConfirm] = useState(false),
    [submitting, setSubmitting] = useState(false),
    [palette, setPalette] = useState(false),
    [zoom, setZoom] = useState(false),
    [online, setOnline] = useState(navigator.onLine),
    [pulse, setPulse] = useState("");
  const queue = useRef({});
  const questionTimer = useRef(null);
  if (!questionTimer.current) {
    let storage = null;
    try {
      storage = window.localStorage;
    } catch {}
    questionTimer.current = new QuestionClock({ storage, key: `walkwel-aptitude-times-${attempt.id}` });
  }
  // The timer's totals ride on the answer save as optional fields.
  const withTime = (id, body) => {
    const t = questionTimer.current.report(id);
    return t ? { ...body, seconds: t[0], away: t[1], visits: t[2] } : body;
  };
  const remaining = Math.max(0, (millis(flow.round_deadline) - now) / 1000);
  const overall = Math.max(0, (millis(attempt.deadline) - now) / 1000);
  const load = useCallback(async () => {
    try {
      const p = await api("/candidate/aptitude/paper");
      setPaper(p);
      questionTimer.current.seed(Object.fromEntries(p.questions.filter((q) => Array.isArray(q.time)).map((q) => [q.id, q.time])));
      setAnswers(Object.fromEntries(p.questions.map((q) => [q.id, q.answer])));
      setMarked(Object.fromEntries(p.questions.map((q) => [q.id, q.marked])));
      setVisited(Object.fromEntries(p.questions.map((q) => [q.id, q.visited || q.answer !== null])));
      try {
        const stored = JSON.parse(localStorage.getItem(QUEUE_KEY(attempt.id)) || "{}");
        queue.current = stored;
        for (const [id, item] of Object.entries(stored)) {
          if ("option" in item) setAnswers((a) => ({ ...a, [id]: item.option }));
          if ("marked" in item) setMarked((m) => ({ ...m, [id]: item.marked }));
        }
      } catch {}
    } catch (e) {
      setError(e.message);
      if (e.status === 409) refresh();
    }
  }, [attempt.id, refresh]);
  useEffect(() => {
    load();
  }, [load]);
  const persistQueue = () => {
    try {
      localStorage.setItem(QUEUE_KEY(attempt.id), JSON.stringify(queue.current));
    } catch {}
  };
  const flush = useCallback(async () => {
    const items = Object.entries(queue.current);
    if (!items.length || !navigator.onLine) return;
    try {
      const answers = items.map(([question_id, item]) => ({ question_id, ...withTime(question_id, item) }));
      try {
        await api("/candidate/aptitude/answers", { method: "POST", body: { answers } });
      } catch (e) {
        // A server from before the timer refuses the extra fields: replay the answers without them.
        if (e.status !== 422) throw e;
        await api("/candidate/aptitude/answers", { method: "POST", body: { answers: items.map(([question_id, item]) => ({ question_id, ...item })) } });
      }
      questionTimer.current.confirm(Object.fromEntries(answers.filter((a) => a.seconds !== undefined).map((a) => [a.question_id, [a.seconds, a.away, a.visits]])));
      items.forEach(([id]) => delete queue.current[id]);
      persistQueue();
      setError("");
    } catch (e) {
      if (e.status === 409) {
        queue.current = {};
        persistQueue();
        refresh();
      }
    }
  }, [refresh]);
  useEffect(() => {
    const network = () => {
      setOnline(navigator.onLine);
      if (navigator.onLine) flush();
    };
    window.addEventListener("online", network);
    window.addEventListener("offline", network);
    const id = setInterval(flush, 8000);
    return () => {
      window.removeEventListener("online", network);
      window.removeEventListener("offline", network);
      clearInterval(id);
    };
  }, [flush]);
  const questions = paper?.questions || [];
  const current = questions[index];
  const answeredCount = questions.filter((q) => answers[q.id]).length;
  const markedCount = questions.filter((q) => marked[q.id]).length;
  useEffect(() => {
    secureContext.question = current ? `Q${current.number}` : null;
    secureContext.answered = answeredCount;
  }, [current?.id, answeredCount]);
  // Question timer: which question is on screen, and whether the candidate is looking at it.
  useEffect(() => {
    questionTimer.current.show(current?.id || null);
  }, [current?.id]);
  useEffect(() => {
    questionTimer.current.set({ paused: confirm || remaining <= 0 });
  }, [confirm, remaining <= 0]);
  useEffect(() => {
    const c = questionTimer.current;
    const sync = () => c.set({ visible: document.visibilityState === "visible", focused: document.hasFocus() });
    const lock = (view) => c.set({ blocked: Boolean(view?.lock?.open) });
    sync();
    lock(secure.view());
    const unsubscribe = secure.subscribe(lock);
    document.addEventListener("visibilitychange", sync);
    window.addEventListener("focus", sync);
    window.addEventListener("blur", sync);
    const keep = () => c.save();
    window.addEventListener("pagehide", keep);
    const ticking = setInterval(() => c.tick(), 1000);
    const keeping = setInterval(keep, 5000);
    // Totals not yet sent with an answer save go with the next heartbeat. This stays in place after
    // the round ends, so the heartbeat that follows still brings the last seconds.
    secureContext.times = () => {
      const pending = c.pending();
      return Object.keys(pending).length ? pending : null;
    };
    secureContext.timesSent = (times) => c.confirm(times);
    return () => {
      unsubscribe();
      document.removeEventListener("visibilitychange", sync);
      window.removeEventListener("focus", sync);
      window.removeEventListener("blur", sync);
      window.removeEventListener("pagehide", keep);
      clearInterval(ticking);
      clearInterval(keeping);
      c.show(null);
      c.save();
    };
  }, []);
  const save = async (question, body) => {
    setSaving((s) => ({ ...s, [question.id]: "saving" }));
    const timed = withTime(question.id, body);
    try {
      try {
        await api(`/candidate/aptitude/answers/${question.id}`, { method: "PUT", body: timed });
      } catch (e) {
        // A server from before the timer refuses the extra fields: save the answer without them.
        if (e.status !== 422 || timed === body) throw e;
        await api(`/candidate/aptitude/answers/${question.id}`, { method: "PUT", body });
      }
      if (timed !== body) questionTimer.current.confirm({ [question.id]: [timed.seconds, timed.away, timed.visits] });
      if (queue.current[question.id]) {
        delete queue.current[question.id];
        persistQueue();
      }
      setSaving((s) => ({ ...s, [question.id]: "saved" }));
    } catch (e) {
      if (e.status === 409) {
        setError(e.message);
        refresh();
        return;
      }
      if (e.status && e.status < 500 && e.status !== 429) {
        setError(e.message);
        setSaving((s) => ({ ...s, [question.id]: "error" }));
        return;
      }
      // Offline or busy: keep it locally and replay it shortly.
      queue.current[question.id] = { ...(queue.current[question.id] || {}), ...body };
      persistQueue();
      setSaving((s) => ({ ...s, [question.id]: "queued" }));
    }
  };
  useEffect(() => {
    if (current && !visited[current.id]) {
      setVisited((v) => ({ ...v, [current.id]: true }));
      save(current, {});
    }
  }, [current?.id]);
  const choose = (question, option) => {
    if (remaining <= 0) return;
    const next = answers[question.id] === option.key ? answers[question.id] : option.key;
    setAnswers((a) => ({ ...a, [question.id]: next }));
    setPulse(option.key);
    setTimeout(() => setPulse(""), 450);
    save(question, { option: next });
  };
  const clear = (question) => {
    setAnswers((a) => ({ ...a, [question.id]: null }));
    save(question, { clear: true });
  };
  const toggleMark = (question) => {
    const value = !marked[question.id];
    setMarked((m) => ({ ...m, [question.id]: value }));
    save(question, { marked: value });
  };
  const go = (next) => {
    if (next >= 0 && next < questions.length) setIndex(next);
  };
  useEffect(() => {
    const keys = (event) => {
      if (!current || confirm || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.target?.closest?.("input, textarea, select")) return;
      const key = event.key.toLowerCase();
      const position = ["1", "2", "3", "4"].indexOf(key) >= 0 ? Number(key) - 1 : ["a", "b", "c", "d"].indexOf(key);
      if (position >= 0 && current.options[position]) {
        event.preventDefault();
        choose(current, current.options[position]);
      } else if (key === "arrowright" || key === "enter") {
        event.preventDefault();
        go(index + 1);
      } else if (key === "arrowleft") {
        event.preventDefault();
        go(index - 1);
      } else if (key === "m") {
        event.preventDefault();
        toggleMark(current);
      }
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  });
  useEffect(() => {
    if (paper && remaining <= 0) {
      const id = setTimeout(async () => {
        await flush();
        refresh();
      }, 1200);
      return () => clearTimeout(id);
    }
  }, [paper, remaining <= 0]);
  const submitRound = async () => {
    setSubmitting(true);
    setError("");
    try {
      await flush();
      setAttempt(await api("/candidate/rounds/aptitude/submit", { method: "POST", body: { times: questionTimer.current.all() } }));
      setConfirm(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setSubmitting(false);
    }
  };
  const status = (q) => (answers[q.id] ? (marked[q.id] ? "answered marked" : "answered") : marked[q.id] ? "marked" : visited[q.id] ? "skipped" : "fresh");
  const visible = questions.filter((q) =>
    filter === "unanswered" ? !answers[q.id] : filter === "marked" ? marked[q.id] : true,
  );
  const sections = paper?.sections || [];
  const negative = paper?.negative_marking || 0;
  const letters = ["A", "B", "C", "D"];
  const urgent = remaining < 300;
  return (
    <div className="aptitude-shell">
      <header className="candidate-header aptitude-header">
        <Brand />
        <span className="candidate-header-divider" />
        <div className="candidate-assessment">
          <strong>{attempt.assessment.title}</strong>
          <span>
            <span className="live-dot" />
            <span className="round-meta-line">
              Round {roundIndex + 1} of {flow.rounds.length} · {flow.rounds[roundIndex]?.title}
              <i>·</i>
              {attempt.set.name}
            </span>
          </span>
        </div>
        <div className="candidate-header-right">
          <CameraDock required={["required", "optional"].includes(attempt.proctoring?.camera)} variant="chip" />
          <ViolationCounter policy={attempt.proctoring} />
          <span className={`connection ${online ? "" : "offline"}`}>
            {online ? <Wifi size={15} /> : <WifiOff size={15} />}
            <span>{online ? "Saved live" : "Offline · saving locally"}</span>
          </span>
          <div className="overall-timer" title="Overall time remaining">
            <small>OVERALL</small>
            <b>{clock(overall)}</b>
          </div>
          <div className={`timer ${urgent ? "timer-urgent" : ""}`}>
            <Timer size={18} />
            <div>
              <small>APTITUDE ROUND</small>
              <b>{clock(remaining)}</b>
            </div>
          </div>
          <Button variant="secondary" icon={Send} onClick={() => setConfirm(true)} disabled={!paper} aria-label="Submit round" className="header-submit">
            <span className="btn-label">Submit round</span>
          </Button>
        </div>
      </header>
      {!online && (
        <div className="network-banner">
          <WifiOff size={16} />
          You’re offline. Keep answering; your choices are stored on this device and sync automatically. The timer keeps running.
        </div>
      )}
      <div className="aptitude-body">
        <aside className={`palette ${palette ? "open" : ""}`}>
          <div className="palette-head">
            <div className="palette-progress" style={{ "--progress": `${questions.length ? (answeredCount / questions.length) * 100 : 0}%` }}>
              <b>{answeredCount}</b>
              <small>of {questions.length}</small>
            </div>
            <div>
              <span className="eyebrow">YOUR PROGRESS</span>
              <h2>Question palette</h2>
              <small>
                {answeredCount} answered · {markedCount} marked
              </small>
            </div>
            <button className="icon-btn palette-close" aria-label="Close question palette" onClick={() => setPalette(false)}>
              <X size={18} />
            </button>
          </div>
          <div className="palette-filters" role="tablist" aria-label="Filter questions">
            {[
              ["all", "All"],
              ["unanswered", "Unanswered"],
              ["marked", "Marked"],
            ].map(([key, label]) => (
              <button key={key} role="tab" aria-selected={filter === key} className={filter === key ? "active" : ""} onClick={() => setFilter(key)}>
                {label}
              </button>
            ))}
          </div>
          <div className="palette-sections">
            {sections.map((section) => {
              const items = visible.filter((q) => q.section === section.name);
              if (!items.length) return null;
              return (
                <div className="palette-section" key={section.name}>
                  <small>{section.name}</small>
                  <div className="palette-grid">
                    {items.map((q) => (
                      <button
                        key={q.id}
                        className={`palette-tile ${status(q)} ${current?.id === q.id ? "current" : ""}`}
                        aria-label={`Question ${q.number}, ${status(q).replace(" ", " and ")}`}
                        aria-current={current?.id === q.id ? "true" : undefined}
                        onClick={() => {
                          setIndex(questions.indexOf(q));
                          setPalette(false);
                        }}
                      >
                        {q.number}
                      </button>
                    ))}
                  </div>
                </div>
              );
            })}
            {!visible.length && <p className="palette-empty">No questions in this view.</p>}
          </div>
          <CameraDock required={["required", "optional"].includes(attempt.proctoring?.camera)} optional={attempt.proctoring?.camera === "optional"} />
          <div className="palette-legend">
            <span><i className="answered" /> Answered</span>
            <span><i className="marked" /> Marked for review</span>
            <span><i className="skipped" /> Not answered</span>
            <span><i className="fresh" /> Not visited</span>
          </div>
        </aside>
        <main className="aptitude-main">
          <Alert>{error}</Alert>
          {!paper ? (
            <Loading label="Preparing your question paper…" />
          ) : current ? (
            <>
              {sections.length > 1 && (
                <div className="section-tabs" role="tablist" aria-label="Sections">
                  {sections.map((section) => {
                    const first = questions.find((q) => q.section === section.name);
                    const done = questions.filter((q) => q.section === section.name && answers[q.id]).length;
                    return (
                      <button
                        key={section.name}
                        role="tab"
                        aria-selected={current.section === section.name}
                        className={current.section === section.name ? "active" : ""}
                        onClick={() => setIndex(questions.indexOf(first))}
                      >
                        {section.name}
                        <span>
                          {done}/{section.count}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
              <article className="question-card" key={current.id} style={watermark}>
                <div className="question-card-top">
                  <span className="question-badge">Question {current.number}</span>
                  <span className="question-of">of {questions.length}</span>
                  <span className="question-section">{current.section}</span>
                  <span className="question-marks">
                    +{current.marks} {current.marks === 1 ? "mark" : "marks"}
                    {negative > 0 && <em> · −{Math.round(negative * current.marks * 100) / 100} if wrong</em>}
                  </span>
                  <span className={`save-pill ${saving[current.id] || ""}`} aria-live="polite">
                    {saving[current.id] === "saving" ? (
                      <><Loader2 size={13} className="spin" /> Saving</>
                    ) : saving[current.id] === "queued" ? (
                      <><WifiOff size={13} /> Saved on device</>
                    ) : saving[current.id] === "error" ? (
                      <><AlertTriangle size={13} /> Not saved</>
                    ) : answers[current.id] ? (
                      <><CheckCircle2 size={13} /> Saved</>
                    ) : (
                      <><CircleDot size={13} /> Not answered</>
                    )}
                  </span>
                </div>
                <div className="question-prompt markdown" dangerouslySetInnerHTML={markdown(current.prompt)} />
                {current.image && <QuestionFigure src={current.image} number={current.number} onZoom={() => setZoom(true)} />}
                <div className="options" role="radiogroup" aria-label={`Options for question ${current.number}`}>
                  {current.options.map((option, i) => {
                    const chosen = answers[current.id] === option.key;
                    return (
                      <button
                        key={option.key}
                        role="radio"
                        aria-checked={chosen}
                        className={`option ${chosen ? "chosen" : ""} ${pulse === option.key ? "pulse" : ""}`}
                        onClick={() => choose(current, option)}
                        disabled={remaining <= 0}
                      >
                        <span className="option-letter">{letters[i]}</span>
                        <span className="option-text">{option.text}</span>
                        <span className="option-check">
                          <CheckCircle2 size={20} />
                        </span>
                      </button>
                    );
                  })}
                </div>
                <div className="question-tools">
                  <Button variant="ghost" icon={Eraser} disabled={!answers[current.id] || remaining <= 0} onClick={() => clear(current)}>
                    Clear response
                  </Button>
                  <Button variant="ghost" icon={marked[current.id] ? BookmarkCheck : Bookmark} className={marked[current.id] ? "marked-on" : ""}
                          onClick={() => toggleMark(current)} disabled={remaining <= 0}>
                    {marked[current.id] ? "Marked for review" : "Mark for review"}
                  </Button>
                  <span className="keyboard-hint">
                    <Keyboard size={14} /> 1–4 to choose · ← → to move · M to mark
                  </span>
                </div>
              </article>
              <div className="question-nav">
                <Button variant="secondary" icon={ArrowLeft} disabled={index === 0} onClick={() => go(index - 1)} aria-label="Previous question" className="nav-previous">
                  <span className="btn-label">Previous</span>
                </Button>
                <button className="palette-toggle" onClick={() => setPalette(true)}>
                  <ListChecks size={16} /> {answeredCount}/{questions.length} answered
                </button>
                {index < questions.length - 1 ? (
                  <Button icon={ArrowRight} onClick={() => go(index + 1)} className="next-button">
                    {answers[current.id] ? "Save & next" : "Next"}
                  </Button>
                ) : (
                  <Button icon={Send} onClick={() => setConfirm(true)}>
                    Review & submit
                  </Button>
                )}
              </div>
            </>
          ) : (
            <div className="panel empty-paper">
              <p>No questions are available in this round.</p>
            </div>
          )}
        </main>
      </div>
      {zoom && current?.image && (
        <div className="figure-zoom" role="dialog" aria-label="Figure" onClick={() => setZoom(false)}>
          <img src={current.image} alt={`Figure for question ${current.number}`} />
          <button className="icon-btn" aria-label="Close figure">
            <X size={20} />
          </button>
        </div>
      )}
      {remaining <= 0 && paper && (
        <div className="lock-overlay soft">
          <div className="lock-card">
            <span className="empty-icon">
              <Clock3 size={26} />
            </span>
            <h2>Time’s up for this round</h2>
            <p>Your answers were saved as you chose them. Moving you to the next step…</p>
            <Loading label="Saving your round…" />
          </div>
        </div>
      )}
      {confirm && (
        <Modal title="Submit the aptitude round?" description="You cannot return to these questions after submitting." onClose={() => !submitting && setConfirm(false)}>
          <div className="round-summary">
            <div>
              <b>{answeredCount}</b>
              <small>Answered</small>
            </div>
            <div className={questions.length - answeredCount ? "warn" : ""}>
              <b>{questions.length - answeredCount}</b>
              <small>Not answered</small>
            </div>
            <div className={markedCount ? "gold" : ""}>
              <b>{markedCount}</b>
              <small>Marked for review</small>
            </div>
          </div>
          {sections.length > 1 && (
            <div className="section-summary">
              {sections.map((section) => {
                const done = questions.filter((q) => q.section === section.name && answers[q.id]).length;
                return (
                  <div key={section.name}>
                    <span>{section.name}</span>
                    <Progress value={(done / section.count) * 100} />
                    <small>
                      {done}/{section.count}
                    </small>
                  </div>
                );
              })}
            </div>
          )}
          <p className="modal-copy">
            {attempt.flow.rounds.length > roundIndex + 1
              ? "After submitting, the next round begins. The overall timer keeps running."
              : "Submitting ends your assessment."}
            {Object.keys(queue.current).length ? " Answers saved on this device will be synced first." : ""}
          </p>
          <Alert>{error}</Alert>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setConfirm(false)} disabled={submitting}>
              Keep reviewing
            </Button>
            <Button icon={Send} busy={submitting} onClick={submitRound}>
              Submit round
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- transition

function RoundTransition({ attempt, setAttempt, refresh, now }) {
  const flow = attempt.flow;
  const next = flow.rounds.find((r) => r.key === flow.next_round);
  const done = flow.rounds.filter((r) => r.status === "completed");
  const nextPlan = attempt.round_plan.find((r) => r.key === flow.next_round);
  const left = flow.next_opens_at ? Math.max(0, (millis(flow.next_opens_at) - now) / 1000) : 0;
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    if (left <= 0) {
      const id = setTimeout(refresh, 800);
      return () => clearTimeout(id);
    }
  }, [left <= 0, refresh]);
  const begin = async () => {
    setBusy(true);
    setError("");
    try {
      setAttempt(await api(`/candidate/rounds/${flow.next_round}/begin`, { method: "POST" }));
    } catch (e) {
      setError(e.message);
      refresh();
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="transition-page">
      <div className="transition-card">
        <div className="transition-steps">
          {flow.rounds.map((r, i) => (
            <React.Fragment key={r.key}>
              <span className={`step ${r.status}`}>
                {r.status === "completed" ? <CheckCircle2 size={18} /> : i + 1}
                <small>{r.title}</small>
              </span>
              {i < flow.rounds.length - 1 && <i className={r.status === "completed" ? "done" : ""} />}
            </React.Fragment>
          ))}
        </div>
        <span className="eyebrow">{done.length} OF {flow.rounds.length} ROUNDS COMPLETE</span>
        <h1>
          Nicely done. <em>One more step.</em>
        </h1>
        <p>
          Your {done.map((r) => r.title.toLowerCase()).join(" and ")} answers are locked in. Take a breath — the next round is
          about to begin.
        </p>
        <ViolationCounter policy={attempt.proctoring} />
        <div className="next-round">
          <span className="next-icon">{next?.key === "coding" ? <Code2 size={26} /> : <Brain size={26} />}</span>
          <div>
            <small>UP NEXT</small>
            <b>{next?.title}</b>
            <span>
              {minutesLabel(nextPlan?.duration_minutes || next?.duration_minutes || 0)} ·{" "}
              {nextPlan?.key === "coding" ? `${nextPlan.items} ${nextPlan.items === 1 ? "problem" : "problems"}` : `${nextPlan?.items || 0} questions`}
            </span>
          </div>
          <div className="auto-start">
            <b>{clock(left)}</b>
            <small>starts automatically</small>
          </div>
        </div>
        <Alert>{error}</Alert>
        <Button icon={ArrowRight} busy={busy} onClick={begin}>
          Begin {next?.title?.toLowerCase()} round
        </Button>
        <p className="start-note">
          <ShieldCheck size={14} />
          Stay in this window. The secure window remains active between rounds.
        </p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- completion

function Completion({ attempt, logout, refresh }) {
  const [requests, setRequests] = useState(null),
    [reason, setReason] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [success, setSuccess] = useState(""),
    // Leaving is never one click away: both exits ask first (a stray click on the
    // finished page would otherwise sign the candidate out mid-request).
    [leaving, setLeaving] = useState(false),
    [leaveBusy, setLeaveBusy] = useState(false),
    [leaveError, setLeaveError] = useState("");
  const leave = async () => {
    setLeaveBusy(true);
    setLeaveError("");
    try {
      await logout();
    } catch (e) {
      setLeaveError(e.message);
      setLeaveBusy(false);
    }
  };
  const askToLeave = () => {
    setLeaveError("");
    setLeaving(true);
  };
  const load = useCallback(async () => {
    try {
      setRequests(await api("/candidate/resume-requests"));
    } catch {
      setRequests([]);
    }
  }, []);
  useEffect(() => {
    // The router refreshes the attempt itself; approval turns it back to "ready".
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, [load]);
  const latest = requests?.[0];
  const flow = attempt.flow;
  const problems = attempt.set.problems;
  const submitted = problems.filter((p) => p.answer_mode || attempt.answer_modes?.[p.id]).length;
  // A problem's latest written approach is evaluated even when code came later.
  const writtenCount = problems.filter((p) => {
    const mode = attempt.answer_modes?.[p.id];
    if (mode && typeof mode === "object" && "written" in mode) return Boolean(mode.written);
    return ((typeof mode === "string" ? mode : mode?.kind) || p.answer_mode) === "written";
  }).length;
  const send = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("/candidate/resume-requests", { method: "POST", body: { reason: reason.trim() } });
      setSuccess("Request sent. Keep this page open — it updates automatically when the placement team responds.");
      setReason("");
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const completed = attempt.status === "completed";
  const canRequest = (!latest || latest.status === "denied") && (requests?.length || 0) < 3 && attempt.status !== "closed";
  return (
    <div className="completion-page">
      <nav className="entry-nav">
        <Brand />
        <Button variant="ghost" icon={LogOut} onClick={askToLeave}>
          Sign out
        </Button>
      </nav>
      <main className="completion-card">
        <div className="completion-art">
          <div />
          <span>{completed ? <CheckCircle2 size={52} /> : <ShieldCheck size={50} />}</span>
          <i>✳</i>
        </div>
        <span className="eyebrow">ONE STEP CLOSER TO WHAT’S NEXT</span>
        <h1>{completed ? "You showed up. You solved." : "Your assessment has ended."}</h1>
        <p>
          {FINISH_COPY[attempt.status] ||
            `Thank you, ${attempt.candidate.name.split(" ")[0]}. Your submitted ${flow ? "answers" : "solutions"} are securely recorded. Your placement team will share the next steps.`}
        </p>
        <div className={`completion-details cols-${2 + (attempt.aptitude?.total > 0 ? 1 : 0) + (problems.length > 0 || !flow ? 1 : 0)}`}>
          <span>
            <Layers3 size={18} />
            <small>Question set</small>
            <b>{attempt.set.name}</b>
          </span>
          {attempt.aptitude?.total > 0 && (
            <span>
              <Brain size={18} />
              <small>Aptitude answered</small>
              <b>
                {attempt.aptitude.answered} / {attempt.aptitude.total}
              </b>
            </span>
          )}
          {(problems.length > 0 || !flow) && (
            <span>
              <Code2 size={18} />
              <small>Problems submitted</small>
              <b>
                {submitted} / {problems.length || attempt.set.problem_count || 0}
              </b>
            </span>
          )}
          <span>
            <Sparkles size={18} />
            <small>Evaluation status</small>
            <b>{attempt.code_pending || attempt.written_pending ? "In progress" : "Recorded"}</b>
          </span>
        </div>
        <div className="info-note">
          <ShieldCheck size={17} />
          Saved drafts are retained. Only submitted answers count toward your assessment. Scores are shared by your placement team.
        </div>
        {writtenCount > 0 && (
          <div className="written-status" role="status">
            <NotebookPen size={18} />
            <span>
              {writtenCount} written {writtenCount === 1 ? "answer" : "answers"} submitted. Your placement team reviews written answers
              after the test.
            </span>
          </div>
        )}
        {requests && (latest || !completed || canRequest) && (
          <div className="resume-request">
            {latest?.status === "pending" ? (
              <div className="resume-state pending">
                <Loader2 size={18} className="spin" />
                <span>
                  <b>Your request to continue is with the placement team.</b>
                  <small>Keep this page open. It refreshes automatically, and you will return to the ready page once approved.</small>
                </span>
              </div>
            ) : latest?.status === "approved" ? (
              <div className="resume-state approved">
                <CheckCircle2 size={18} />
                <span>
                  <b>Approved.</b>
                  <small>Loading your ready page…</small>
                </span>
              </div>
            ) : canRequest ? (
              <form onSubmit={send}>
                <h3>
                  <RotateCcw size={17} /> Finished by mistake or interrupted?
                </h3>
                <p>
                  Ask the placement team to let you continue from where you stopped. They will verify your situation before approving.
                </p>
                {latest?.status === "denied" && (
                  <p className="denied-note">Your last request was declined{latest.note ? `: ${latest.note}` : "."}</p>
                )}
                <textarea
                  rows={3}
                  minLength={10}
                  maxLength={1000}
                  required
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="Explain what happened (for example: my laptop shut down during the coding round)."
                  aria-label="Reason for your request"
                />
                <Alert>{error}</Alert>
                <Alert success>{success}</Alert>
                <Button type="submit" variant="secondary" icon={Send} busy={busy} disabled={reason.trim().length < 10}>
                  Request to continue
                </Button>
              </form>
            ) : null}
          </div>
        )}
        <p className="completion-signoff">
          Keep your curiosity. Keep building.<span>— Team Walkwel</span>
        </p>
        {/* Deliberately quiet and last: the page's work is done, leaving is optional. */}
        <div className="completion-leave">
          <button type="button" className="completion-leave-button" onClick={askToLeave}>
            <LogOut size={15} />
            Leave workspace
          </button>
        </div>
      </main>
      {leaving && (
        <Modal
          title="Leave the workspace?"
          description="You will be signed out of this assessment on this computer."
          onClose={() => !leaveBusy && setLeaving(false)}
        >
          <div className="leave-confirm">
            <span className="leave-confirm-icon">
              <ShieldCheck size={22} />
            </span>
            <div>
              <strong>Your submitted answers are safe.</strong>
              <p>
                {latest?.status === "pending"
                  ? "Your request to continue is still with the placement team. To see their answer later, sign in again with the same assessment code, roll number and PIN."
                  : "Everything you submitted is recorded. You can come back to this page later by signing in with the same assessment code, roll number and PIN."}
              </p>
            </div>
          </div>
          <Alert>{leaveError}</Alert>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setLeaving(false)} disabled={leaveBusy}>
              Stay on this page
            </Button>
            <Button icon={LogOut} busy={leaveBusy} onClick={leave}>
              Leave workspace
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
