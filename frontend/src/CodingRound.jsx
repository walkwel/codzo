import React, {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import Editor from "@monaco-editor/react";
import "./monacoSetup";
import { marked } from "marked";
import DOMPurify from "dompurify";
import {
  ArrowDownToLine,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  Clock3,
  Cloud,
  CloudUpload,
  Code2,
  Command,
  Compass,
  FileCode2,
  Flag,
  HelpCircle,
  Layers3,
  ListChecks,
  Loader2,
  LogOut,
  Maximize2,
  Moon,
  MoreHorizontal,
  NotebookPen,
  Play,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
  Sun,
  Terminal,
  Trophy,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { api, langNames, millis, time } from "./api";
import { CameraDock } from "./camera";
import { ViolationCounter } from "./violations";
import { useSecure } from "./secure";
import { GuidedTour } from "./tour";
import {
  Alert,
  Badge,
  Brand,
  Button,
  Empty,
  Loading,
  MiniAvatar,
  Modal,
  Progress,
} from "./ui";

const clock = (seconds) => {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${h ? String(h).padStart(2, "0") + ":" : ""}${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};

const WRITTEN_LIMIT = 20000;
const writtenSubmission = (submission) =>
  submission?.kind === "written" || submission?.language === "written";
const submissionKind = (submission) =>
  writtenSubmission(submission) ? "written" : "code";
const answerMode = (attempt, problemId) => {
  const current = attempt.answer_modes?.[problemId];
  if (current) return typeof current === "string" ? { kind: current } : current;
  const problem = attempt.set.problems.find((p) => p.id === problemId);
  if (problem?.answer_mode)
    return {
      kind: problem.answer_mode,
      submission_id: problem.selected_submission_id,
    };
  const latest = attempt.submissions
    .filter((s) => s.problem_id === problemId && s.mode === "submit")
    .sort((a, b) => millis(b.created_at) - millis(a.created_at))[0];
  return latest
    ? { kind: submissionKind(latest), submission_id: latest.id }
    : null;
};
// A problem's counted answers: its latest code and its latest written approach,
// each { submission_id, status } or null. An older server counted one answer.
const counted = (attempt, problemId) => {
  const mode = answerMode(attempt, problemId);
  if (!mode) return { code: null, written: null };
  if ("code" in mode || "written" in mode)
    return { code: mode.code || null, written: mode.written || null };
  return {
    code: mode.kind === "written" ? null : mode,
    written: mode.kind === "written" ? mode : null,
  };
};
const writtenStatus = (status) => {
  if (status === "awaiting_finish") return "Saved for review after finish";
  if (["queued", "running"].includes(status)) return "Evaluation pending";
  if (status === "blocked_config") return "Awaiting placement team review";
  if (status === "failed") return "Evaluation needs attention";
  if (status === "completed") return "Evaluation complete";
  if (status === "superseded") return "Previous answer";
  return "Answer recorded";
};
const preferredEditor = (attemptId, problemId, fallback) => {
  try {
    const stored = localStorage.getItem(
      `walkwel-editor-mode:${attemptId}:${problemId}`,
    );
    if (["code", "written"].includes(stored)) return stored;
  } catch {}
  return fallback || "code";
};

// The coding-round tour opens once per attempt (and again from Help). Without
// browser storage it still opens only once per page load.
const toursShown = new Set();
const tourKey = (attemptId) => `walkwel-coding-tour:${attemptId}`;
const tourSeen = (attemptId) => {
  if (toursShown.has(attemptId)) return true;
  try {
    return localStorage.getItem(tourKey(attemptId)) === "done";
  } catch {
    return false;
  }
};
const markTourSeen = (attemptId) => {
  toursShown.add(attemptId);
  try {
    localStorage.setItem(tourKey(attemptId), "done");
  } catch {}
};

// The "both approaches" banner pulses until the candidate presses Got it, once
// per attempt. Without browser storage it stays calm for the page load.
const bothNoted = new Set();
const bothKey = (attemptId) => `walkwel-both-approaches:${attemptId}`;
const bothSeen = (attemptId) => {
  if (bothNoted.has(attemptId)) return true;
  try {
    return localStorage.getItem(bothKey(attemptId)) === "seen";
  } catch {
    return false;
  }
};
const markBothSeen = (attemptId) => {
  bothNoted.add(attemptId);
  try {
    localStorage.setItem(bothKey(attemptId), "seen");
  } catch {}
};

// Confirms a submission and what it replaced. It sits above the desk (portal) so
// it never changes the layout.
function SubmitToast({ notice, onClose }) {
  const written = notice.kind === "written",
    mine = written ? "written approach" : "code";
  useEffect(() => {
    const timer = setTimeout(onClose, 9000);
    return () => clearTimeout(timer);
  }, [notice.at]);
  return createPortal(
    <div className="submit-toast" role="status" aria-live="polite">
      <span className="submit-toast-icon">
        <CheckCircle2 size={20} />
      </span>
      <div>
        <strong>
          {notice.withWritten
            ? `Your ${mine} is submitted`
            : "Your latest solution is submitted"}
        </strong>
        {notice.withWritten ? (
          <p>
            {notice.replaced
              ? `It replaces your earlier ${mine} for this problem. `
              : ""}
            {notice.other
              ? `Your ${written ? "code" : "written approach"} for this problem is kept and will be evaluated too.`
              : `You can also submit ${written ? "your code" : "a written approach"}; both will be evaluated.`}
          </p>
        ) : (
          <p>
            {notice.replaced
              ? "It replaces your earlier submission for this problem. "
              : ""}
            Only your latest submission for this problem counts.
          </p>
        )}
      </div>
      <button
        className="icon-btn"
        aria-label="Dismiss submission notice"
        onClick={onClose}
      >
        <X size={16} />
      </button>
    </div>,
    document.body,
  );
}

// The coding round. Attempt loading, routing, the completion page and (for
// multi-round assessments) the secure window live in Candidate.jsx.
export default function CodingRound({ attempt, setAttempt, refresh, logout, now, watermark }) {
  const [error, setError] = useState(""),
    [selected, setSelected] = useState(attempt.set.problems[0]?.id || ""),
    [problem, setProblem] = useState(null),
    [language, setLanguage] = useState("python"),
    [confirm, setConfirm] = useState(false),
    [help, setHelp] = useState(false),
    [finishing, setFinishing] = useState(false),
    [online, setOnline] = useState(navigator.onLine),
    [editorModes, setEditorModes] = useState({}),
    [submissionBusy, setSubmissionBusy] = useState(false),
    [activeTab, setActiveTab] = useState("description"),
    [tour, setTour] = useState(false),
    [bothCalm, setBothCalm] = useState(() => bothSeen(attempt.id));
  const desk = useRef(null);
  const modeRef = useRef("code");
  const tourMode = useRef("code");
  const view = useSecure();
  const flow = attempt.flow;
  useEffect(() => {
    if (!selected && attempt.set.problems[0]) setSelected(attempt.set.problems[0].id);
  }, [attempt.set.problems, selected]);
  useEffect(() => {
    let stale = false;
    if (!selected) return;
    setProblem(null);
    api(`/candidate/problems/${selected}`)
      .then((p) => {
        if (!stale) {
          setProblem(p);
          setLanguage((l) => (p.languages.includes(l) ? l : p.languages[0]));
        }
      })
      .catch((e) => !stale && setError(e.message));
    return () => {
      stale = true;
    };
  }, [selected]);
  useEffect(() => {
    // Multi-round attempts report through the secure window instead.
    const legacy = !flow;
    const record = (kind) =>
      legacy &&
      api("/candidate/events", {
        method: "POST",
        body: { kind, detail: "" },
      }).catch(() => {});
    const visibility = () =>
      record(document.hidden ? "visibility_hidden" : "visibility_visible");
    const network = () => {
      setOnline(navigator.onLine);
      if (navigator.onLine) {
        refresh();
        record("connection_restored");
      }
    };
    const fullscreen = () => {
      if (!document.fullscreenElement) record("fullscreen_exit");
    };
    document.addEventListener("visibilitychange", visibility);
    document.addEventListener("fullscreenchange", fullscreen);
    window.addEventListener("online", network);
    window.addEventListener("offline", network);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      document.removeEventListener("fullscreenchange", fullscreen);
      window.removeEventListener("online", network);
      window.removeEventListener("offline", network);
    };
  }, [refresh, flow]);
  const deadline = flow?.round_deadline ?? attempt.deadline;
  const remaining = Math.max(0, Math.ceil((millis(deadline) - now) / 1000));
  const overall = Math.max(0, Math.ceil((millis(attempt.deadline) - now) / 1000));
  // A required camera, or an optional one the candidate turned on.
  const cameraOn = ["required", "optional"].includes(attempt.proctoring?.camera);
  const cameraOptional = attempt.proctoring?.camera === "optional";
  const writable = attempt.status === "in_progress" && remaining > 0;
  const roundIndex = flow ? flow.rounds.findIndex((r) => r.key === "coding") : -1;
  const switchProblem = async (id) => {
    if (id === selected || submissionBusy) return;
    try {
      await desk.current?.saveNow();
      await refresh();
      setSelected(id);
      setActiveTab("description");
    } catch (e) {
      setError(
        "Your latest work could not be saved. Download it or retry saving before switching questions.",
      );
    }
  };
  const switchLanguage = async (lang) => {
    try {
      await desk.current?.saveNow();
      await refresh();
      setLanguage(lang);
    } catch (e) {
      setError(
        "Save your code before switching languages. Your current work remains in the editor.",
      );
    }
  };
  const switchEditor = async (mode) => {
    if (submissionBusy) return;
    setError("");
    try {
      await desk.current?.saveNow();
      await refresh();
      setEditorModes((modes) => ({ ...modes, [selected]: mode }));
      try {
        localStorage.setItem(
          `walkwel-editor-mode:${attempt.id}:${selected}`,
          mode,
        );
      } catch {}
    } catch (e) {
      setError(
        "Your latest work could not be saved. Download it or retry saving before switching editors.",
      );
    }
  };
  const finish = async () => {
    if (submissionBusy || finishing) return;
    setFinishing(true);
    setError("");
    try {
      if (writable) await desk.current?.saveNow();
      const a = await api("/candidate/finalize", { method: "POST" });
      setAttempt(a);
      setConfirm(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setFinishing(false);
    }
  };
  const submitted = new Set(
      attempt.set.problems
        .filter((p) => answerMode(attempt, p.id))
        .map((p) => p.id),
    ),
    chosenAnswer = answerMode(attempt, selected),
    chosen = counted(attempt, selected),
    allowWritten = Boolean(attempt.assessment.allow_written),
    editorMode = allowWritten
      ? editorModes[selected] ||
        preferredEditor(attempt.id, selected, chosenAnswer?.kind)
      : "code",
    selectedAnswers = attempt.set.problems.flatMap((p) => {
      const answers = counted(attempt, p.id);
      return [
        answers.code && { ...answers.code, kind: "code" },
        answers.written && { ...answers.written, kind: "written" },
      ].filter(Boolean);
    }),
    writtenCount = attempt.set.problems.filter(
      (p) => counted(attempt, p.id).written,
    ).length,
    codeCount = attempt.set.problems.filter(
      (p) => counted(attempt, p.id).code,
    ).length,
    writtenPending = selectedAnswers.some(
      (s) =>
        s.kind === "written" &&
        ["awaiting_finish", "queued", "running"].includes(s.status),
    ),
    evaluationNeedsAttention =
      Boolean(
        attempt.code_failed ||
          attempt.written_failed ||
          attempt.written_review_pending,
      ) ||
      selectedAnswers.some((s) =>
        ["failed", "blocked_config"].includes(s.status),
      );
  modeRef.current = editorMode;
  // The guided tour: what each part of the coding round does. It opens once per
  // attempt as the round starts and again from Help; the candidate's timer runs.
  useEffect(() => {
    if (problem && writable && !tourSeen(attempt.id)) {
      markTourSeen(attempt.id);
      tourMode.current = modeRef.current;
      setTour(true);
    }
  }, [problem?.id, writable]);
  const startTour = () => {
    tourMode.current = modeRef.current;
    setTour(true);
  };
  const closeTour = () => {
    setTour(false);
    if (allowWritten && modeRef.current !== tourMode.current)
      switchEditor(tourMode.current);
  };
  const showEditor = (mode) => async () => {
    if (allowWritten && modeRef.current !== mode) await switchEditor(mode);
  };
  const tourSteps = [
    {
      target: ".question-panel",
      title: "Read the problem",
      body: "Each problem shows its statement, examples and points here. Switch problems from the problem list; your work is saved as you go.",
    },
    {
      target: [".editor-toolbar", ".monaco-wrap"],
      title: "Write your code",
      body: "Pick any available programming language from the menu, then write your solution in the editor. It saves automatically as you type.",
      before: showEditor("code"),
    },
    {
      target: '[data-tour="run"]',
      title: "Run code",
      body: "Checks your code against the example test cases only. Run it as often as you like; runs never change your score.",
      before: showEditor("code"),
    },
    {
      target: '[data-tour="submit"]',
      title: "Submit solution",
      body: allowWritten
        ? "Evaluates your code against every test, including hidden ones, and records it as your code answer. You can submit again: your latest code replaces the earlier one."
        : "Evaluates your code against every test, including hidden ones, and records it as your answer. You can submit again: only your latest submission for this problem counts.",
      before: showEditor("code"),
    },
    {
      target: ".console",
      title: "See your results",
      body: "Run and submission results appear here: which tests passed, your output and any errors.",
      before: showEditor("code"),
    },
    ...(allowWritten
      ? [
          {
            target: ".solution-mode-switch",
            title: "Code or written approach",
            body: "Switch to Written approach to explain your solution in your own words or as pseudocode. You can submit code, a written approach, or both.",
          },
          {
            target: ".written-textarea-wrap",
            title: "Write your approach",
            body: "Explain the steps of your algorithm, why it works, its time and space complexity and its edge cases. Insert outline gives you a ready structure.",
            before: showEditor("written"),
          },
          {
            target: '[data-tour="submit-written"]',
            title: "Submit written answer",
            body: "Records your written approach for this problem. It is evaluated after you finish, together with your latest code: submitting one doesn't replace the other.",
            before: showEditor("written"),
          },
        ]
      : []),
    {
      target: [".candidate-header .timer", ".header-submit"],
      title: "Watch the time, then finish",
      body: "The timer shows the time left in this round. When you are done with every problem, press Finish test. Replay this tour any time from the help (?) button.",
      before: () => showEditor(tourMode.current)(),
    },
  ];
  return (
    <div className="candidate-shell">
      <header className="candidate-header">
        <Brand />
        <span className="candidate-header-divider" />
        <div className="candidate-assessment">
          <strong>{attempt.assessment.title}</strong>
          <span>
            <span className="live-dot" />
            {flow ? (
              <>
                Round {roundIndex + 1} of {flow.rounds.length} · Coding
              </>
            ) : (
              "Coding assessment"
            )}{" "}
            <i>·</i>
            {attempt.set.name}
          </span>
        </div>
        <div className="candidate-header-right">
          <CameraDock required={cameraOn} variant="chip" />
          <ViolationCounter policy={attempt.proctoring} />
          <span className={`connection ${online ? "" : "offline"}`}>
            {online ? <Wifi size={15} /> : <WifiOff size={15} />}
            <span>{online ? "Connected" : "Offline"}</span>
          </span>
          <button
            className="icon-btn"
            aria-label="Assessment help"
            onClick={() => setHelp(true)}
          >
            <HelpCircle size={19} />
          </button>
          {flow && (
            <div className="overall-timer" title="Overall time remaining">
              <small>OVERALL</small>
              <b>{clock(overall)}</b>
            </div>
          )}
          <div className={`timer ${remaining < 300 ? "timer-urgent" : ""}`}>
            <Clock3 size={18} />
            <div>
              <small>{flow ? "CODING ROUND" : "TIME REMAINING"}</small>
              <b>
                {String(Math.floor(remaining / 3600)).padStart(2, "0")}:
                {String(Math.floor((remaining % 3600) / 60)).padStart(2, "0")}:
                {String(remaining % 60).padStart(2, "0")}
              </b>
            </div>
          </div>
          <Button
            variant="secondary"
            onClick={() => setConfirm(true)}
            icon={Send}
            disabled={submissionBusy}
            aria-label="Finish test"
            className="header-submit"
          >
            <span className="btn-label">Finish test</span>
          </Button>
        </div>
      </header>
      {!online && (
        <div className="network-banner">
          <WifiOff size={16} />
          You’re offline. Keep coding; changes stay in this browser and will
          sync when the connection returns. Your assessment timer continues.
        </div>
      )}
      {!writable && (
        <div className="network-banner deadline-banner">
          <Clock3 size={16} />
          Time is up. New submissions are disabled. Your latest submitted
          solutions remain recorded. Written answers are evaluated after the
          test ends.
          <Button variant="ghost" onClick={finish}>
            View completion
          </Button>
        </div>
      )}
      <div className="candidate-body">
        <aside className="question-sidebar">
          <div className="question-sidebar-head">
            <span className="eyebrow">YOUR CHALLENGE</span>
            <h2>Make your logic count.</h2>
            <span>
              {attempt.set.name}
              <i>·</i>
              {attempt.set.problems.length} {attempt.set.problems.length === 1 ? "problem" : "problems"}
            </span>
          </div>
          <div className="question-progress">
            <div>
              <span>Submission progress</span>
              <b>
                {submitted.size}/{attempt.set.problems.length}
              </b>
            </div>
            <Progress
              value={(submitted.size / attempt.set.problems.length) * 100}
            />
          </div>
          <nav className="question-list">
            {attempt.set.problems.map((p, i) => {
              const selectedMode = answerMode(attempt, p.id),
                answers = counted(attempt, p.id),
                kinds =
                  answers.code && answers.written
                    ? "Code + written"
                    : answers.written
                      ? "Written"
                      : "Code";
              const best =
                p.best_score ??
                attempt.submissions
                  .filter(
                    (s) =>
                      s.problem_id === p.id &&
                      s.mode === "submit" &&
                      !writtenSubmission(s) &&
                      s.result,
                  )
                  .reduce((n, s) => Math.max(n, s.result.score), 0);
              const solved = Boolean(answers.code) && best === 100;
              return (
                <button
                  className={selected === p.id ? "active" : ""}
                  key={p.id}
                  onClick={() => switchProblem(p.id)}
                  disabled={submissionBusy}
                >
                  <span className={`question-number ${solved ? "solved" : ""}`}>
                    {solved ? (
                      <Check size={14} />
                    ) : (
                      String(i + 1).padStart(2, "0")
                    )}
                  </span>
                  <div>
                    <b>{p.title}</b>
                    <span>
                      <span
                        className={`difficulty-text ${p.difficulty.toLowerCase()}`}
                      >
                        {p.difficulty}
                      </span>
                      <i>·</i>
                      {p.points} pts
                    </span>
                    {selectedMode && (
                      <small className="written-submission-badge">
                        {kinds === "Code + written" ? kinds : `${kinds} answer`}
                      </small>
                    )}
                  </div>
                  {submitted.has(p.id) && (
                    <span
                      className="submitted-dot"
                      title={`${kinds === "Code + written" ? "Code and written answers" : `${kinds} answer`} recorded`}
                    />
                  )}
                </button>
              );
            })}
          </nav>
          <div className="candidate-sidebar-bottom">
            {cameraOn && (view.cameraLive || view.cameraDropped) ? (
              <CameraDock required optional={cameraOptional} />
            ) : (
              <div className="focus-note">
                <Sparkles size={20} />
                <b>One problem at a time.</b>
                <p>
                  Think it through. Make it work.
                  <br />
                  Then make it better.
                </p>
              </div>
            )}
            <div className="candidate-identity">
              <MiniAvatar name={attempt.candidate.name} />
              <div>
                <strong>{attempt.candidate.name}</strong>
                <small>{attempt.candidate.roll_number}</small>
              </div>
              <button
                className="icon-btn"
                aria-label="Save and sign out"
                title="Save and sign out; your timer continues"
                disabled={submissionBusy}
                onClick={async () => {
                  try {
                    await desk.current?.saveNow();
                    await logout();
                  } catch (e) {
                    setError(e.message);
                  }
                }}
              >
                <LogOut size={16} />
              </button>
            </div>
          </div>
        </aside>
        <main className="coding-main">
          {allowWritten && writable && (
            <div
              className={`both-approaches ${bothCalm ? "calm" : "pulsing"}`}
              role="note"
              aria-label="Code, written approach, or both"
            >
              <span className="both-approaches-star" aria-hidden="true">
                ★
              </span>
              {bothCalm ? (
                <p>
                  <b>Code, written approach, or both:</b> submit whichever
                  suits you.
                </p>
              ) : (
                <>
                  <div>
                    <strong>Code, written approach, or both</strong>
                    <p>
                      For each problem, submit your code, your written
                      approach, or both, whichever suits you.
                    </p>
                  </div>
                  <Button
                    variant="secondary"
                    onClick={() => {
                      markBothSeen(attempt.id);
                      setBothCalm(true);
                    }}
                  >
                    Got it
                  </Button>
                </>
              )}
            </div>
          )}
          <Alert>{error}</Alert>
          <div className="coding-split">
            <section className="question-panel">
              <div className="question-panel-tabs">
                <button
                  className={activeTab === "description" ? "active" : ""}
                  onClick={() => setActiveTab("description")}
                >
                  <BookOpen size={15} />
                  Description
                </button>
                <button
                  className={activeTab === "submissions" ? "active" : ""}
                  onClick={() => setActiveTab("submissions")}
                >
                  <ListChecks size={15} />
                  Submissions
                </button>
              </div>
              {!problem ? (
                <Loading label="Opening your problem…" />
              ) : activeTab === "description" ? (
                <div className="question-content" style={watermark}>
                  <div className="question-kicker">
                    <span>
                      PROBLEM{" "}
                      {String(
                        attempt.set.problems.findIndex(
                          (p) => p.id === selected,
                        ) + 1,
                      ).padStart(2, "0")}
                    </span>
                    <span>
                      <Trophy size={13} />
                      {problem.points} points
                    </span>
                  </div>
                  <h1>{problem.title}</h1>
                  <div className="question-tags">
                    <Badge>{problem.difficulty}</Badge>
                    <span>{problem.category}</span>
                  </div>
                  <div
                    className="markdown"
                    dangerouslySetInnerHTML={{
                      __html: DOMPurify.sanitize(
                        marked.parse(problem.statement || ""),
                      ),
                    }}
                  />
                  <h3 className="example-heading">
                    Examples <span>{problem.examples.length}</span>
                  </h3>
                  {problem.examples.map((ex, i) => (
                    <div className="example" key={i}>
                      <strong>Example {i + 1}</strong>
                      <div>
                        <small>INPUT</small>
                        <pre>
                          {typeof ex.input === "string"
                            ? ex.input
                            : JSON.stringify(ex.input, null, 2)}
                        </pre>
                        <small>OUTPUT</small>
                        <pre>{JSON.stringify(ex.output)}</pre>
                      </div>
                      {ex.explanation && <p>{ex.explanation}</p>}
                    </div>
                  ))}
                  <div className="problem-footnote">
                    <ShieldCheck size={16} />
                    <span>
                      {allowWritten
                        ? "You can submit code, a written approach, or both. Your latest code is checked against every test, and your latest written approach is evaluated after you finish. Submitting one never replaces the other."
                        : "Run checks the examples. Submit evaluates all examples and hidden tests. Only your latest submission for this problem counts."}
                    </span>
                  </div>
                </div>
              ) : (
                <div className="question-content">
                  <h2>Your submissions</h2>
                  <p className="muted">
                    {allowWritten
                      ? "Your latest code and your latest written approach for this problem will both be evaluated. A new submission replaces only your earlier one of the same kind. Example runs are never evaluated as your answer."
                      : "For this problem. Each submission replaces the previous one: only your latest submission counts. Example runs never count."}
                  </p>
                  {attempt.submissions.filter((s) => s.problem_id === selected)
                    .length ? (
                    attempt.submissions
                      .filter((s) => s.problem_id === selected)
                      .map((s) => (
                        <div className="candidate-submission" key={s.id}>
                          <div>
                            <b>
                              {writtenSubmission(s)
                                ? "Written answer"
                                : s.mode === "run"
                                  ? "Example run"
                                  : "Code submission"}
                            </b>
                            <small>
                              {writtenSubmission(s)
                                ? "Written approach"
                                : langNames[s.language]}{" "}
                              · {time(s.created_at)}
                              {allowWritten
                                ? chosen.code?.submission_id === s.id
                                  ? " · Latest code · will be evaluated"
                                  : chosen.written?.submission_id === s.id
                                    ? " · Latest written approach · will be evaluated"
                                    : ""
                                : chosenAnswer?.submission_id === s.id &&
                                  " · Latest submission · counts"}
                              {s.mode === "run" && " · Does not count"}
                            </small>
                          </div>
                          <Badge
                            tone={
                              !writtenSubmission(s) &&
                              s.result?.verdict === "ACCEPTED"
                                ? "green"
                                : "purple"
                            }
                          >
                            {writtenSubmission(s)
                              ? writtenStatus(s.status)
                              : s.result
                                ? `${s.result.passed}/${s.result.total} passed`
                                : s.status}
                          </Badge>
                        </div>
                      ))
                  ) : (
                    <Empty
                      icon={FileCode2}
                      title="Your solutions will appear here"
                    >
                      Run the examples, then submit when you’re ready.
                    </Empty>
                  )}
                </div>
              )}
            </section>
            {problem ? (
              <div className="solution-workspace">
                {allowWritten && (
                  <div className="solution-mode-bar">
                    <div
                      className="solution-mode-switch"
                      role="group"
                      aria-label="Solution editor"
                    >
                      <button
                        className={editorMode === "code" ? "active" : ""}
                        aria-pressed={editorMode === "code"}
                        disabled={submissionBusy}
                        onClick={() =>
                          editorMode !== "code" && switchEditor("code")
                        }
                      >
                        <Code2 size={16} /> Code
                      </button>
                      <button
                        className={editorMode === "written" ? "active" : ""}
                        aria-pressed={editorMode === "written"}
                        disabled={submissionBusy}
                        onClick={() =>
                          editorMode !== "written" && switchEditor("written")
                        }
                      >
                        <NotebookPen size={16} /> Written approach
                      </button>
                    </div>
                    <p className="solution-mode-note">
                      Your code and written drafts are saved separately.
                    </p>
                    <div className="selected-answer-note" role="status">
                      <ShieldCheck size={14} />
                      {chosen.code && chosen.written
                        ? "Submitted: code and written approach. Both will be evaluated."
                        : chosen.code
                          ? "Submitted: code. You can also submit a written approach."
                          : chosen.written
                            ? "Submitted: written approach. You can also submit your code."
                            : "Nothing submitted for this problem yet."}
                    </div>
                  </div>
                )}
                {editorMode === "written" ? (
                  <WrittenDesk
                    key={`${problem.id}-written`}
                    ref={desk}
                    problem={problem}
                    attempt={attempt}
                    writable={writable}
                    refresh={refresh}
                    online={online}
                    onSubmissionBusy={setSubmissionBusy}
                  />
                ) : (
                  <CodeDesk
                    key={`${problem.id}-${language}`}
                    ref={desk}
                    problem={problem}
                    language={language}
                    onLanguage={switchLanguage}
                    attempt={attempt}
                    writable={writable}
                    refresh={refresh}
                    online={online}
                    onSubmissionBusy={setSubmissionBusy}
                  />
                )}
              </div>
            ) : (
              <section className="editor-panel">
                <Loading />
              </section>
            )}
          </div>
          <footer className="coding-footer">
            <span>
              <ShieldCheck size={13} />
              Secure assessment environment
            </span>
            <span>
              Think clearly. Code boldly.{" "}
              <span className="footer-mark">W.</span>
            </span>
          </footer>
        </main>
      </div>
      {confirm && (
        <Modal
          title="Ready to call it a test?"
          description="Take a moment to check your submission progress."
          onClose={() => !finishing && setConfirm(false)}
        >
          <div className="finish-summary">
            <span className="empty-icon">
              <Send size={25} />
            </span>
            <div>
              <strong>
                {submitted.size} of {attempt.set.problems.length} problems
                submitted
              </strong>
              <p>
                {attempt.set.problems.length - submitted.size
                  ? "You still have problems without a submitted solution. Saved drafts are not scored."
                  : "All your problems have a submitted solution."}
              </p>
            </div>
          </div>
          {allowWritten && (
            <div className="finish-answer-modes">
              <span>
                <Code2 size={15} /> {codeCount} code{" "}
                {codeCount === 1 ? "answer" : "answers"}
              </span>
              <span>
                <NotebookPen size={15} /> {writtenCount} written{" "}
                {writtenCount === 1 ? "answer" : "answers"}
              </span>
              <p>
                Your latest code and your latest written approach for each
                problem are both evaluated.
              </p>
            </div>
          )}
          <p className="modal-copy">
            Finishing locks your attempt. Code evaluations already in the queue
            will continue.
            {allowWritten &&
              " Submitted written answers will now enter evaluation; saved drafts are not submitted automatically."}{" "}
            You cannot submit more answers afterward.
          </p>
          <Alert>{error}</Alert>
          <div className="modal-actions">
            <Button
              variant="secondary"
              onClick={() => setConfirm(false)}
              disabled={finishing}
            >
              Keep working
            </Button>
            <Button busy={finishing} icon={Check} onClick={finish}>
              Finish assessment
            </Button>
          </div>
        </Modal>
      )}
      {help && (
        <Modal
          title="Your assessment, explained"
          onClose={() => setHelp(false)}
        >
          <div className="help-content">
            <div className="help-tour">
              <Compass size={19} />
              <span>
                New to this workspace? A quick tour shows what each part of the
                coding round does.
              </span>
              <Button
                variant="secondary"
                onClick={() => {
                  setHelp(false);
                  startTour();
                }}
              >
                Take the tour
              </Button>
            </div>
            <h3>Your instructions</h3>
            <p>
              {attempt.assessment.instructions ||
                "Work independently. Choose a problem and any supported programming language. Run examples to check your approach, then submit to evaluate all tests."}
            </p>
            <h3>Work with confidence</h3>
            <ul>
              <li>Your set and deadline stay the same when you reconnect.</li>
              <li>
                Your work autosaves after you stop typing. Check the save
                indicator.
              </li>
              <li>
                Run evaluates samples. Submit evaluates all tests and records
                your score.
              </li>
              <li>
                {allowWritten
                  ? "Your latest code and your latest written approach for each problem are both evaluated. Submitting again replaces only your earlier submission of the same kind; switching editors does not change it."
                  : "Each problem uses your latest submission. Submitting again replaces your earlier submission."}
              </li>
              {allowWritten && (
                <li>
                  Written answers are evaluated only after the test ends, using
                  a strict rubric for algorithm correctness, completeness,
                  complexity, edge cases, and clarity. Include explicit steps or
                  pseudocode and justify time and space complexity. No test
                  results or live grades are provided for written answers.
                </li>
              )}
              <li>
                Code accepted by the server before the deadline is evaluated
                even if it is queued.
              </li>
              <li>
                Tab visibility is recorded for the placement team. These signals
                are contextual.
              </li>
            </ul>
            <div className="info-note">
              <Command size={17} />
              Use Ctrl/Cmd + Enter to run examples. Monaco supports snippets and
              word suggestions; semantic language servers are not connected.
            </div>
          </div>
        </Modal>
      )}
      {tour && (
        <GuidedTour
          steps={tourSteps}
          onClose={closeTour}
          label="Coding round tour"
        />
      )}
    </div>
  );
}

const WrittenDesk = forwardRef(function WrittenDesk(
  { problem, attempt, writable, refresh, online, onSubmissionBusy },
  ref,
) {
  const draft = attempt.drafts.find(
      (d) => d.problem_id === problem.id && d.language === "written",
    ),
    storageKey = `walkwel-draft:${attempt.id}:${problem.id}:written`,
    requestKey = `walkwel-written-request:${attempt.id}:${problem.id}`;
  const initial = () => {
    let value = draft?.code ?? "";
    try {
      const local = JSON.parse(localStorage.getItem(storageKey));
      if (
        local &&
        typeof local.code === "string" &&
        local.updated_at > (draft?.updated_at ? millis(draft.updated_at) : 0)
      )
        value = local.code;
    } catch {}
    return value;
  };
  const [text, setText] = useState(initial),
    [saveStatus, setSaveStatus] = useState("saved"),
    [saveError, setSaveError] = useState(""),
    [recoveryWarning, setRecoveryWarning] = useState(""),
    [submitError, setSubmitError] = useState(""),
    [sending, setSending] = useState(false),
    [submitted, setSubmitted] = useState(null),
    [notice, setNotice] = useState(null),
    [replaceOutline, setReplaceOutline] = useState(false);
  const textRef = useRef(text),
    lastSaved = useRef(draft?.code ?? ""),
    revision = useRef(draft?.revision || 0),
    saveChain = useRef(Promise.resolve()),
    mounted = useRef(true),
    sendingRef = useRef(false),
    submittedText = useRef(null),
    retryRequest = useRef(null),
    textarea = useRef(null);
  const chosen = counted(attempt, problem.id).written,
    selectedSubmission = attempt.submissions.find(
      (s) => s.id === chosen?.submission_id,
    ),
    currentWritten = chosen
      ? selectedSubmission || submitted || { status: chosen.status }
      : null;
  const saveNow = useCallback(() => {
    const task = async () => {
      if (textRef.current === lastSaved.current || !writable) return;
      const current = textRef.current;
      if (mounted.current) {
        setSaveStatus("saving");
        setSaveError("");
      }
      try {
        const result = await api(`/candidate/problems/${problem.id}/draft`, {
          method: "PUT",
          body: {
            language: "written",
            code: current,
            revision: revision.current,
          },
        });
        revision.current = result.revision;
        lastSaved.current = current;
        try {
          const local = JSON.parse(localStorage.getItem(storageKey));
          if (local?.code === current) localStorage.removeItem(storageKey);
        } catch {}
        if (mounted.current)
          setSaveStatus(textRef.current === current ? "saved" : "unsaved");
      } catch (e) {
        if (mounted.current) {
          setSaveStatus("error");
          setSaveError(
            e.status === 409
              ? "This draft changed in another tab. Download your written answer, then refresh to load the latest version."
              : e.message,
          );
        }
        throw e;
      }
    };
    saveChain.current = saveChain.current.catch(() => {}).then(task);
    return saveChain.current;
  }, [problem.id, writable, storageKey]);
  useImperativeHandle(ref, () => ({ saveNow }), [saveNow]);
  useEffect(() => {
    mounted.current = true;
    try {
      const pending = JSON.parse(localStorage.getItem(requestKey));
      if (
        pending?.problem_id === problem.id &&
        typeof pending.text === "string" &&
        typeof pending.idempotency_key === "string"
      )
        retryRequest.current = pending;
    } catch {}
    return () => {
      mounted.current = false;
    };
  }, [requestKey, problem.id]);
  useEffect(() => {
    if (text === lastSaved.current) return;
    setSaveStatus("unsaved");
    const id = setTimeout(() => {
      if (online) saveNow().catch(() => {});
    }, 12_000);
    return () => clearTimeout(id);
  }, [text, online, saveNow]);
  useEffect(() => {
    const warn = (event) => {
      if (textRef.current !== lastSaved.current || sendingRef.current) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);
  const change = (next) => {
    setText(next);
    textRef.current = next;
    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify({ code: next, updated_at: Date.now() }),
      );
    } catch {
      setRecoveryWarning(
        "Browser recovery storage is unavailable. Check the server save indicator and download a copy of your work if needed.",
      );
    }
  };
  const download = () => {
    const url = URL.createObjectURL(
      new Blob([textRef.current], { type: "text/plain;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = `${problem.id}-written-approach.txt`;
    link.click();
    URL.revokeObjectURL(url);
  };
  const outline = () => {
    change(
      "Approach and algorithm\nDescribe the algorithm step by step.\n\nPseudocode\nWrite precise steps, including initialization, conditions, and return value.\n\nWhy this works\nExplain why the algorithm produces the required result.\n\nTime complexity\nState and justify the complexity using the input size.\n\nSpace complexity\nState and justify auxiliary space usage.\n\nEdge cases\nExplain how your solution handles boundary and exceptional inputs.\n",
    );
    setReplaceOutline(false);
    textarea.current?.focus();
  };
  const submit = async () => {
    const source = textRef.current;
    if (
      !writable ||
      sendingRef.current ||
      !source.trim() ||
      source.length > WRITTEN_LIMIT ||
      !online
    )
      return;
    sendingRef.current = true;
    setSending(true);
    onSubmissionBusy?.(true);
    setSubmitError("");
    const before = counted(attempt, problem.id),
      replaced = Boolean(before.written),
      other = Boolean(before.code);
    const old = retryRequest.current,
      request =
        old?.text === source
          ? old
          : {
              problem_id: problem.id,
              text: source,
              idempotency_key: crypto.randomUUID(),
            };
    retryRequest.current = request;
    try {
      localStorage.setItem(requestKey, JSON.stringify(request));
    } catch {}
    try {
      const answer = await api("/candidate/written-submissions", {
        method: "POST",
        body: request,
      });
      submittedText.current = source;
      retryRequest.current = null;
      try {
        localStorage.removeItem(requestKey);
      } catch {}
      if (mounted.current) {
        setSubmitted(answer);
        setNotice({
          kind: "written",
          at: Date.now(),
          replaced,
          other,
          withWritten: true,
        });
      }
      await saveNow().catch(() => {});
      await refresh();
    } catch (e) {
      if (e.status && e.status < 500) {
        retryRequest.current = null;
        try {
          localStorage.removeItem(requestKey);
        } catch {}
      }
      if (mounted.current)
        setSubmitError(
          `${e.message}${!e.status || e.status >= 500 ? " Retry with the same answer to safely confirm your submission." : ""}`,
        );
    } finally {
      sendingRef.current = false;
      onSubmissionBusy?.(false);
      if (mounted.current) setSending(false);
    }
  };
  const changedAfterSubmit =
    submittedText.current !== null && text !== submittedText.current;
  return (
    <section className="editor-panel written-editor-panel">
      <div className="editor-titlebar">
        <span>
          <NotebookPen size={16} /> Written solution
        </span>
        <div>
          <span className={`save-status save-${saveStatus}`} role="status">
            {saveStatus === "saving" ? (
              <Loader2 size={13} className="spin" />
            ) : saveStatus === "saved" ? (
              <Cloud size={14} />
            ) : (
              <CloudUpload size={14} />
            )}
            <span>
              {saveStatus === "saving"
                ? "Saving…"
                : saveStatus === "saved"
                  ? "All changes saved"
                  : saveStatus === "error"
                    ? "Save failed"
                    : "Unsaved changes"}
            </span>
          </span>
          <button
            className="icon-btn"
            title="Download your written answer"
            aria-label="Download your written answer"
            onClick={download}
          >
            <ArrowDownToLine size={16} />
          </button>
        </div>
      </div>
      <div className="written-guide" id="written-guidance">
        <strong>Show the reasoning behind your solution.</strong>
        <p>
          Include precise steps or pseudocode, correctness, time and space
          complexity, and edge cases. The same problem weight applies. A strict
          AI rubric assesses the substance of your approach after you finish.
          Your placement team reviews the evaluation.
        </p>
      </div>
      <div className="written-toolbar">
        <span>
          <NotebookPen size={14} /> approach.txt
        </span>
        <Button
          variant="ghost"
          icon={ListChecks}
          disabled={!writable || sending}
          onClick={() => (text.trim() ? setReplaceOutline(true) : outline())}
        >
          Insert outline
        </Button>
      </div>
      {(saveError || recoveryWarning) && (
        <div className="save-error">
          <Alert>{saveError || recoveryWarning}</Alert>
          {saveError && (
            <button
              className="text-button"
              onClick={() => saveNow().catch(() => {})}
            >
              Retry save
            </button>
          )}
        </div>
      )}
      <div className="written-textarea-wrap">
        <textarea
          ref={textarea}
          className="written-textarea"
          aria-label="Written approach editor"
          aria-describedby="written-guidance written-character-count"
          value={text}
          maxLength={WRITTEN_LIMIT}
          readOnly={!writable}
          spellCheck={false}
          placeholder={
            "Explain your algorithm here…\n\nYou can use plain language or pseudocode. Be specific about how your solution works and why it is correct."
          }
          onChange={(event) => change(event.target.value)}
          onPaste={() =>
            api("/candidate/events", {
              method: "POST",
              body: {
                kind: "paste",
                detail: "Pasted text into the written approach editor",
              },
            }).catch(() => {})
          }
        />
      </div>
      <div className="written-meta">
        <span>Plain text · Autosaved draft</span>
        <span id="written-character-count">
          {text.length.toLocaleString()} / {WRITTEN_LIMIT.toLocaleString()}{" "}
          characters
        </span>
      </div>
      <div className="editor-actionbar">
        <span>
          <ShieldCheck size={14} /> Drafts are not submitted automatically.
        </span>
        <Button
          icon={Send}
          busy={sending}
          disabled={
            !writable ||
            sending ||
            !online ||
            !text.trim() ||
            text.length > WRITTEN_LIMIT
          }
          onClick={submit}
          data-tour="submit-written"
        >
          Submit written answer
        </Button>
      </div>
      <Alert>{submitError}</Alert>
      {(currentWritten || submitted) && (
        <div className="written-status" role="status">
          <CheckCircle2 size={18} />
          <div>
            <strong>
              {writtenStatus((currentWritten || submitted).status)}
            </strong>
            <p>
              {changedAfterSubmit
                ? "You have changed your written approach since submitting. Submit again to have the new version evaluated. Until then, your earlier one is kept."
                : "This is your latest written approach. It will be evaluated after you finish. Submitting code doesn't change it; submit a new written approach to replace it."}
            </p>
          </div>
        </div>
      )}
      {notice && (
        <SubmitToast notice={notice} onClose={() => setNotice(null)} />
      )}
      {replaceOutline && (
        <Modal
          title="Replace your draft with an outline?"
          onClose={() => setReplaceOutline(false)}
        >
          <p className="modal-copy">
            This replaces the text in this draft. Download your current work
            first if you want to keep a copy. Your previously submitted answer
            stays recorded.
          </p>
          <div className="modal-actions">
            <Button
              variant="secondary"
              onClick={() => setReplaceOutline(false)}
            >
              Keep my draft
            </Button>
            <Button onClick={outline}>Insert outline</Button>
          </div>
        </Modal>
      )}
    </section>
  );
});

const CodeDesk = forwardRef(function CodeDesk(
  {
    problem,
    language,
    onLanguage,
    attempt,
    writable,
    refresh,
    online,
    onSubmissionBusy,
  },
  ref,
) {
  const withWritten = Boolean(attempt.assessment.allow_written);
  const draft = attempt.drafts.find(
      (d) => d.problem_id === problem.id && d.language === language,
    ),
    storageKey = `walkwel-draft:${attempt.id}:${problem.id}:${language}`;
  const initial = () => {
    let value = draft?.code ?? problem.starter_code[language];
    try {
      const local = JSON.parse(localStorage.getItem(storageKey));
      if (
        local &&
        local.updated_at > (draft?.updated_at ? millis(draft.updated_at) : 0) &&
        typeof local.code === "string"
      )
        value = local.code;
    } catch {}
    return value;
  };
  const [code, setCode] = useState(initial),
    [saveStatus, setSaveStatus] = useState("saved"),
    [saveError, setSaveError] = useState(""),
    [job, setJob] = useState(null),
    [jobBusy, setJobBusy] = useState(false),
    [executionError, setExecutionError] = useState(""),
    [theme, setTheme] = useState("light"),
    [fontSize, setFontSize] = useState(13),
    [consoleTab, setConsoleTab] = useState("results"),
    [reset, setReset] = useState(false),
    [notice, setNotice] = useState(null);
  const codeRef = useRef(code),
    lastSaved = useRef(draft?.code ?? problem.starter_code[language]),
    revision = useRef(draft?.revision || 0),
    saveChain = useRef(Promise.resolve()),
    mounted = useRef(true),
    editorRef = useRef(null),
    runRef = useRef(null),
    retryRequest = useRef(null);
  const saveNow = useCallback(() => {
    const task = async () => {
      if (codeRef.current === lastSaved.current || !writable) return;
      const current = codeRef.current;
      if (mounted.current) {
        setSaveStatus("saving");
        setSaveError("");
      }
      try {
        const result = await api(`/candidate/problems/${problem.id}/draft`, {
          method: "PUT",
          body: { language, code: current, revision: revision.current },
        });
        revision.current = result.revision;
        lastSaved.current = current;
        try {
          const local = JSON.parse(localStorage.getItem(storageKey));
          if (local?.code === current) localStorage.removeItem(storageKey);
        } catch {}
        if (mounted.current)
          setSaveStatus(codeRef.current === current ? "saved" : "unsaved");
      } catch (e) {
        if (mounted.current) {
          setSaveStatus("error");
          setSaveError(
            e.status === 409
              ? "This draft changed in another tab. Download your code, then refresh to load the latest version."
              : e.message,
          );
        }
        throw e;
      }
    };
    saveChain.current = saveChain.current.catch(() => {}).then(task);
    return saveChain.current;
  }, [problem.id, language, writable, storageKey]);
  useImperativeHandle(ref, () => ({ saveNow }), [saveNow]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    if (code === lastSaved.current) return;
    setSaveStatus("unsaved");
    const id = setTimeout(() => {
      if (online) saveNow().catch(() => {});
    }, 12_000);
    return () => clearTimeout(id);
  }, [code, saveNow, online]);
  useEffect(() => {
    const handler = (e) => {
      if (codeRef.current !== lastSaved.current) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, []);
  useEffect(() => {
    if (!job || !["queued", "running"].includes(job.status)) return;
    let stopped = false;
    let timer;
    const poll = async () => {
      try {
        const next = await api(`/candidate/submissions/${job.id}`);
        if (stopped) return;
        setJob(next);
        if (["queued", "running"].includes(next.status))
          timer = setTimeout(poll, 2000);
        else refresh();
      } catch (e) {
        if (!stopped) {
          setExecutionError(
            "Could not refresh evaluation status. Your submitted code is saved; reconnecting…",
          );
          timer = setTimeout(poll, 5000);
        }
      }
    };
    timer = setTimeout(poll, 1200);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [job?.id, job?.status, refresh]);
  const change = (value) => {
    const next = value ?? "";
    setCode(next);
    codeRef.current = next;
    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify({ code: next, updated_at: Date.now() }),
      );
    } catch {
      setSaveError(
        "Browser recovery storage is unavailable. Server autosave will still be attempted.",
      );
    }
  };
  const execute = async (mode) => {
    if (!writable || jobBusy) return;
    setJobBusy(true);
    onSubmissionBusy?.(true);
    setExecutionError("");
    setConsoleTab("results");
    const before = counted(attempt, problem.id),
      replaced = mode === "submit" && Boolean(before.code);
    const source = codeRef.current;
    const old = retryRequest.current;
    const request =
      old && old.code === source && old.mode === mode
        ? old
        : {
            problem_id: problem.id,
            language,
            code: source,
            mode,
            idempotency_key: crypto.randomUUID(),
          };
    retryRequest.current = request;
    try {
      const j = await api("/candidate/submissions", {
        method: "POST",
        body: request,
      });
      setJob(j);
      if (mode === "submit")
        setNotice({
          kind: "code",
          at: Date.now(),
          replaced,
          other: Boolean(before.written),
          withWritten,
        });
      retryRequest.current = null;
      saveNow().catch(() => {});
      refresh();
    } catch (e) {
      setExecutionError(
        `${e.message}${e.status ? "" : " Your request can be safely retried."}`,
      );
    } finally {
      setJobBusy(false);
      onSubmissionBusy?.(false);
    }
  };
  runRef.current = () => execute("run");
  const pending = jobBusy || ["queued", "running"].includes(job?.status),
    result = job?.result;
  const download = () => {
    const url = URL.createObjectURL(
      new Blob([codeRef.current], { type: "text/plain" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `${problem.id}.${{ python: "py", java: "java", cpp: "cpp", c: "c" }[language]}`;
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <section className="editor-panel">
      <div className="editor-titlebar">
        <span>
          <Code2 size={16} />
          Solution
        </span>
        <div>
          <span className={`save-status save-${saveStatus}`}>
            {saveStatus === "saving" ? (
              <Loader2 size={13} className="spin" />
            ) : saveStatus === "saved" ? (
              <Cloud size={14} />
            ) : (
              <CloudUpload size={14} />
            )}
            <span>
              {saveStatus === "saving"
                ? "Saving…"
                : saveStatus === "saved"
                  ? "All changes saved"
                  : saveStatus === "error"
                    ? "Save failed"
                    : "Unsaved changes"}
            </span>
          </span>
          <button
            className="icon-btn"
            title="Download your code"
            aria-label="Download your code"
            onClick={download}
          >
            <ArrowDownToLine size={16} />
          </button>
        </div>
      </div>
      <div className="editor-toolbar">
        <label>
          <FileCode2 size={14} />
          <select
            aria-label="Programming language"
            value={language}
            onChange={(e) => onLanguage(e.target.value)}
            disabled={pending}
          >
            {problem.languages.map((l) => (
              <option key={l} value={l}>
                {langNames[l]}
              </option>
            ))}
          </select>
        </label>
        <span className="editor-file">
          solution.
          {{ python: "py", java: "java", cpp: "cpp", c: "c" }[language]}
        </span>
        <div>
          <select
            aria-label="Editor font size"
            value={fontSize}
            onChange={(e) => setFontSize(Number(e.target.value))}
          >
            <option value={12}>12px</option>
            <option value={13}>13px</option>
            <option value={14}>14px</option>
            <option value={16}>16px</option>
            <option value={18}>18px</option>
          </select>
          <button
            className="icon-btn"
            title="Toggle editor theme"
            aria-label="Toggle editor theme"
            onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
          >
            {theme === "light" ? <Moon size={15} /> : <Sun size={15} />}
          </button>
          <button
            className="icon-btn"
            title="Reset starter code"
            aria-label="Reset starter code"
            disabled={!writable}
            onClick={() => setReset(true)}
          >
            <RotateCcw size={15} />
          </button>
        </div>
      </div>
      {saveError && (
        <div className="save-error">
          <Alert>{saveError}</Alert>
          <button
            className="text-button"
            onClick={() => saveNow().catch(() => {})}
          >
            Retry save
          </button>
        </div>
      )}
      <div className={`monaco-wrap ${theme === "dark" ? "dark-editor" : ""}`}>
        <Editor
          path={`attempt-${attempt.id}/${problem.id}/solution.${{ python: "py", java: "java", cpp: "cpp", c: "c" }[language]}`}
          language={language === "c" ? "cpp" : language}
          value={code}
          theme={theme === "dark" ? "walkwel-dark" : "walkwel-light"}
          onChange={change}
          loading={<Loading label="Starting your code editor…" />}
          onMount={(editor, m) => {
            editorRef.current = editor;
            editor.addCommand(m.KeyMod.CtrlCmd | m.KeyCode.Enter, () =>
              runRef.current?.(),
            );
            editor.onDidPaste(() =>
              api("/candidate/events", {
                method: "POST",
                body: {
                  kind: "paste",
                  detail: "Pasted text into the code editor",
                },
              }).catch(() => {}),
            );
          }}
          options={{
            fontSize,
            fontFamily:
              '"Cascadia Code", "SFMono-Regular", Consolas, monospace',
            fontLigatures: true,
            minimap: { enabled: false },
            scrollBeyondLastLine: false,
            padding: { top: 20 },
            lineNumbersMinChars: 3,
            tabSize: 4,
            automaticLayout: true,
            readOnly: !writable,
            wordWrap: "on",
            bracketPairColorization: { enabled: true },
            quickSuggestions: true,
            suggestOnTriggerCharacters: true,
            wordBasedSuggestions: "currentDocument",
            snippetSuggestions: "top",
            ariaLabel: `${langNames[language]} solution editor`,
            renderLineHighlight: "all",
            overviewRulerLanes: 0,
            hideCursorInOverviewRuler: true,
            glyphMargin: false,
            stickyScroll: { enabled: false },
          }}
        />
      </div>
      <div className="editor-actionbar">
        <span>
          <Terminal size={13} />
          Ctrl / ⌘ + Enter to run
        </span>
        <div>
          <Button
            variant="secondary"
            icon={Play}
            busy={jobBusy && retryRequest.current?.mode === "run"}
            disabled={!writable || pending || !online}
            onClick={() => execute("run")}
            data-tour="run"
          >
            Run code
          </Button>
          <Button
            icon={Send}
            busy={jobBusy && retryRequest.current?.mode === "submit"}
            disabled={!writable || pending || !online}
            onClick={() => execute("submit")}
            data-tour="submit"
          >
            Submit solution
          </Button>
        </div>
      </div>
      <div className="console">
        <div className="console-tabs">
          <button
            className={consoleTab === "results" ? "active" : ""}
            onClick={() => setConsoleTab("results")}
          >
            <Terminal size={14} />
            Test results
            {result && (
              <span>
                {result.passed}/{result.total}
              </span>
            )}
          </button>
          <button
            className={consoleTab === "limits" ? "active" : ""}
            onClick={() => setConsoleTab("limits")}
          >
            <Clock3 size={14} />
            Execution limits
          </button>
          {pending && (
            <span className="queue-label">
              <Loader2 size={13} className="spin" />
              {jobBusy
                ? "Sending…"
                : job.status === "queued"
                  ? "In evaluation queue"
                  : "Running your code"}
            </span>
          )}
        </div>
        <div className="console-content">
          <Alert>{executionError}</Alert>
          {consoleTab === "limits" ? (
            <div className="limits-display">
              <div>
                <Clock3 size={20} />
                <span>
                  CPU limit per test
                  <strong>{problem.limits[language].time_ms} ms</strong>
                </span>
              </div>
              <div>
                <Layers3 size={20} />
                <span>
                  Memory limit
                  <strong>{problem.limits[language].memory_mb} MB</strong>
                </span>
              </div>
              <p>
                Language allowances are applied by the compiler. Every test runs
                in an isolated environment.
              </p>
            </div>
          ) : pending ? (
            <div className="execution-pending">
              <span>
                <Loader2 className="spin" size={23} />
              </span>
              <div>
                <b>
                  {job?.mode === "submit" && !jobBusy
                    ? withWritten
                      ? "Your code is submitted."
                      : "Your latest solution is submitted."
                    : job?.status === "running"
                      ? "Putting your logic to the test…"
                      : "Your code is safely in line."}
                </b>
                <p>
                  {job?.mode === "submit" && !jobBusy
                    ? `${job.status === "running" ? "Running every test now." : "It is queued for evaluation."} ${withWritten ? "Your latest code for this problem is the one evaluated." : "Only your latest submission for this problem counts."}`
                    : "Evaluations continue if you move to another problem. Your deadline does not affect code already submitted."}
                </p>
              </div>
            </div>
          ) : result ? (
            <>
              <p className={`result-context ${job.mode === "submit" ? "counts" : ""}`}>
                {job.mode === "submit" ? (
                  <>
                    <ShieldCheck size={14} />{" "}
                    {withWritten
                      ? "Latest code · this is the code evaluated for this problem"
                      : "Latest submission · this is the one that counts for this problem"}
                  </>
                ) : (
                  <>
                    <Play size={13} /> Example run · checks the examples only,
                    never your score
                  </>
                )}
              </p>
              <div
                className={`result-summary ${result.verdict === "ACCEPTED" ? "result-pass" : "result-fail"}`}
              >
                <CheckCircle2 size={19} />
                <strong>
                  {result.verdict.replaceAll("_", " ").toLowerCase()}
                </strong>
                <span>
                  {result.passed} / {result.total} tests passed
                </span>
                <small>{Number(result.time_ms || 0).toFixed(1)} ms</small>
              </div>
              {result.compile_output && (
                <pre className="compile-output">{result.compile_output}</pre>
              )}
              {result.message && (
                <p className="result-message">{result.message}</p>
              )}
              <div className="test-results">
                {result.tests.map((t, i) => (
                  <details
                    className={`test-result ${t.verdict === "ACCEPTED" ? "passed" : "failed"}`}
                    key={i}
                  >
                    <summary>
                      {t.verdict === "ACCEPTED" ? (
                        <Check size={14} />
                      ) : (
                        <X size={14} />
                      )}
                      <span>
                        {t.hidden ? `Hidden test ${i + 1}` : `Example ${i + 1}`}
                      </span>
                      <small>
                        {t.verdict.replaceAll("_", " ").toLowerCase()}
                      </small>
                    </summary>
                    {t.hidden ? (
                      <p>Hidden test inputs and outputs are protected.</p>
                    ) : (
                      <div>
                        {[
                          ["Input", t.input],
                          ["Expected", t.expected],
                          ["Your output", t.actual],
                          ["Console output", t.stdout],
                          ["Error output", t.stderr],
                        ]
                          .filter(
                            ([, v]) =>
                              v !== null && v !== undefined && v !== "",
                          )
                          .map(([l, v]) => (
                            <div key={l}>
                              <small>{l}</small>
                              <pre>{v}</pre>
                            </div>
                          ))}
                      </div>
                    )}
                    {t.message && <p>{t.message}</p>}
                  </details>
                ))}
              </div>
            </>
          ) : job?.status === "failed" ? (
            <Alert>
              {job.error ||
                "The evaluation service could not finish this job. Your submitted code is retained."}
            </Alert>
          ) : (
            <div className="console-empty">
              <span>
                <Terminal size={23} />
              </span>
              <div>
                <b>Good code starts with a little testing.</b>
                <p>
                  Run your solution to check the examples.
                  <br />
                  Submit when you’re ready for the full challenge.
                </p>
              </div>
            </div>
          )}
        </div>
      </div>
      {notice && (
        <SubmitToast notice={notice} onClose={() => setNotice(null)} />
      )}
      {reset && (
        <Modal
          title="Start with a clean slate?"
          onClose={() => setReset(false)}
        >
          <p className="modal-copy">
            This replaces the current {langNames[language]} code with the
            starter template. Download your current code first if you want to
            keep a copy.
          </p>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setReset(false)}>
              Keep my code
            </Button>
            <Button
              onClick={() => {
                change(problem.starter_code[language]);
                setReset(false);
              }}
            >
              Reset starter code
            </Button>
          </div>
        </Modal>
      )}
    </section>
  );
});
