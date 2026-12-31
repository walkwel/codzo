import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Archive,
  ArchiveRestore,
  ArrowDownToLine,
  ArrowRight,
  ArrowUpRight,
  BarChart3,
  Bell,
  BookOpen,
  CalendarClock,
  Brain,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  ClipboardList,
  Clock3,
  Code2,
  Copy,
  Download,
  FileCode2,
  FileDown,
  FileJson,
  FilePlus2,
  FileText,
  Flag,
  FolderOpen,
  GraduationCap,
  LayoutDashboard,
  Layers3,
  ListFilter,
  LockKeyhole,
  LogOut,
  Mail,
  Menu,
  MoreHorizontal,
  Plus,
  Radar,
  RefreshCw,
  RotateCcw,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Target,
  Terminal,
  Trash2,
  Trophy,
  Upload,
  UserRoundPlus,
  Users,
  X,
} from "lucide-react";
import { api, date, time, langNames, downloadFile, downloadJSON, localInput } from "./api";
import { LoadEmpty, STATUS_LABELS, SearchBox, markdownHtml, plural, statusLabel, useData } from "./admin/common";
import AssessmentEditor from "./admin/AssessmentEditor";
import DuplicateAssessment from "./admin/DuplicateAssessment";
import { InvitationsPanel, PublishAccess } from "./admin/Invitations";
import AptitudeBank from "./admin/AptitudeBank";
import EmailSettings from "./admin/EmailSettings";
import Monitor from "./admin/Monitor";
import {
  Alert,
  Badge,
  Brand,
  Button,
  Empty,
  Field,
  Loading,
  MiniAvatar,
  Modal,
  PageHeading,
  Progress,
  Stat,
  Table,
} from "./ui";

// The problem studio carries the code editor; it loads only when a problem is opened.
const ProblemStudio = lazy(() => import("./admin/ProblemStudio"));
const Onboarding = lazy(() => import("./admin/onboarding"));

const navItems = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "assessments", label: "Assessments", icon: ClipboardList },
  { id: "monitor", label: "Live monitor", icon: Radar },
  { id: "aptitude", label: "Aptitude and technical bank", icon: Brain },
  { id: "problems", label: "Coding test library", icon: Code2 },
  { id: "candidates", label: "Candidates", icon: Users },
  { id: "reports", label: "Reports & insights", icon: BarChart3 },
  { id: "onboarding", label: "Onboarding", icon: UserRoundPlus },
  { id: "email", label: "Email settings", icon: Mail },
];
export default function Admin({ session, logout }) {
  const [page, setPage] = useState("overview"),
    [mobile, setMobile] = useState(false),
    [create, setCreate] = useState(false),
    [refreshKey, setRefreshKey] = useState(0),
    [monitorTarget, setMonitorTarget] = useState(""),
    [logoutError, setLogoutError] = useState("");
  // Forms to review and questions waiting in onboarding.
  const { data: joiners, reload: reloadJoiners } = useData("/admin/onboarding/summary", 60000);
  const waiting = (joiners?.questions || 0) + (joiners?.submitted || 0);
  const navigate = (id, target = "") => {
    setPage(id);
    setMonitorTarget(target);
    setMobile(false);
  };
  return (
    <div className="admin-shell">
      <aside className={`sidebar ${mobile ? "sidebar-open" : ""}`}>
        <Brand dark />
        <div className="workspace-label">
          <span className="workspace-symbol">
            <Layers3 size={18} />
          </span>
          <span>
            Hiring workspace<small>Walkwel Technology</small>
          </span>
          <Badge tone="purple">Admin</Badge>
        </div>
        <span className="nav-section-label">WORKSPACE</span>
        <nav>
          {navItems.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              className={page === id ? "active" : ""}
              onClick={() => navigate(id)}
            >
              <Icon size={19} />
              <span>{label}</span>
              {id === "overview" && <span className="nav-active-dot" />}
              {id === "onboarding" && waiting > 0 && (
                <span className="nav-count" title={`${plural(joiners.submitted, "form")} to review, ${plural(joiners.questions, "question")} waiting`}>
                  {waiting}
                </span>
              )}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="sidebar-promo">
            <Sparkles size={21} />
            <h3>Potential, discovered.</h3>
            <p>
              Thoughtful assessments.
              <br />
              Extraordinary people.
            </p>
            <span>
              Made for what’s next <ArrowUpRight size={14} />
            </span>
          </div>
          <button
            className={page === "guide" ? "active" : ""}
            onClick={() => navigate("guide")}
          >
            <CircleHelp size={18} />
            Workspace guide
          </button>
          <div className="sidebar-user">
            <MiniAvatar name={session.user?.username || "Walkwel Admin"} />
            <div>
              <b>{session.user?.username || "Administrator"}</b>
              <small>Workspace administrator</small>
            </div>
            <button
              aria-label="Sign out"
              title="Sign out"
              onClick={() => logout().catch((e) => setLogoutError(e.message))}
            >
              <LogOut size={17} />
            </button>
          </div>
        </div>
      </aside>
      {mobile && (
        <div className="sidebar-scrim" onClick={() => setMobile(false)} />
      )}
      <div className="admin-main">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-btn mobile-toggle"
              aria-label="Open navigation"
              onClick={() => setMobile(true)}
            >
              <Menu size={21} />
            </button>
            <span>Workspace</span>
            <ChevronRight size={14} />
            <b>
              {navItems.find((x) => x.id === page)?.label || "Workspace guide"}
            </b>
          </div>
          <div className="topbar-right">
            <span className="today">
              {new Date().toLocaleDateString("en-IN", {
                weekday: "short",
                day: "numeric",
                month: "short",
                year: "numeric",
              })}
            </span>
            <span className="topbar-divider" />
            <span className="system-pill">
              <span className="live-dot" />
              Hiring workspace
            </span>
            <MiniAvatar name="Walkwel Admin" size="small" />
          </div>
        </header>
        <main className="admin-content">
          <Alert>{logoutError}</Alert>
          {page === "overview" ? (
            <Overview
              key={refreshKey}
              navigate={navigate}
              onCreate={() => setCreate({})}
            />
          ) : page === "assessments" ? (
            <Assessments
              key={refreshKey}
              onCreate={() => setCreate({})}
              onEdit={setCreate}
              onMonitor={(id) => navigate("monitor", id)}
              onEmailSettings={() => navigate("email")}
            />
          ) : page === "monitor" ? (
            <Monitor key={monitorTarget} initialAssessment={monitorTarget} />
          ) : page === "aptitude" ? (
            <AptitudeBank />
          ) : page === "problems" ? (
            <Problems />
          ) : page === "candidates" || page === "reports" ? (
            <Candidates key={page} reports={page === "reports"} />
          ) : page === "onboarding" ? (
            <Suspense fallback={<Loading />}>
              <Onboarding who={session.user?.username || ""} navigate={navigate} onChanged={reloadJoiners} />
            </Suspense>
          ) : page === "email" ? (
            <EmailSettings />
          ) : (
            <Guide />
          )}
        </main>
        <footer className="admin-footer">
          <span>
            Walkwel Technology <span> / </span> Build teams that build the
            future.
          </span>
          <span>
            Crafted for potential <Sparkles size={12} />
          </span>
        </footer>
      </div>
      {create && (
        <AssessmentEditor
          initial={create.id ? create : null}
          onClose={() => setCreate(false)}
          onSaved={() => {
            setCreate(false);
            setRefreshKey((x) => x + 1);
            setPage("assessments");
          }}
        />
      )}
    </div>
  );
}

function Overview({ navigate, onCreate }) {
  const { data, error, loading, reload } = useData("/admin/overview", 15000);
  if (loading) return <Loading />;
  if (!data)
    return (
      <section className="panel">
        <LoadEmpty icon={LayoutDashboard} error={error} reload={reload} title="Couldn't load your overview" />
      </section>
    );
  const s = data.stats;
  return (
    <>
      <PageHeading
        eyebrow="YOUR HIRING, AT A GLANCE"
        title="A good day to find great talent"
        description="Turn promising problem solvers into your next great team."
      >
        <Button variant="secondary" icon={RefreshCw} onClick={reload}>
          Refresh
        </Button>
        <Button icon={Plus} onClick={onCreate}>
          Create assessment
        </Button>
      </PageHeading>
      <Alert>{error}</Alert>
      <section className="overview-hero">
        <div>
          <span className="hero-overline">
            <span />
            THE NEXT GENERATION STARTS HERE
          </span>
          <h2>
            Less administration.
            <br />
            <em>More great discoveries.</em>
          </h2>
          <p>
            Create a fair challenge, give talent room to shine,{" "}
            <br />
            and let their code tell the story.
          </p>
          <button onClick={onCreate}>
            Build your next assessment <ArrowRight size={17} />
          </button>
        </div>
        <div className="hero-visual" aria-hidden="true">
          <div className="hero-ring ring-a" />
          <div className="hero-ring ring-b" />
          <div className="hero-grid" />
          <span className="hero-code-symbol">{"</>"}</span>
          <div className="hero-float float-a">
            <CheckCircle2 size={18} />
            <span>Potential found</span>
            <i>+1</i>
          </div>
          <div className="hero-float float-b">
            <div className="hero-avatars">
              <span>W</span>
              <span>T</span>
              <span>+</span>
            </div>
            <span>Your next great team</span>
          </div>
          <span className="hero-spark spark-a">✳</span>
          <span className="hero-spark spark-b">+</span>
        </div>
      </section>
      <div className="stats-grid">
        <Stat
          label="Total candidates"
          value={s.candidates}
          icon={Users}
          detail={`${s.in_progress} currently taking an assessment`}
          color="purple"
        />
        <Stat
          label="Live assessments"
          value={s.live_assessments}
          icon={Activity}
          detail={`${s.assessments} assessments in your workspace`}
          color="green"
        />
        <Stat
          label="Completed attempts"
          value={s.completed}
          icon={CheckCircle2}
          detail="Every submission, securely recorded"
          color="blue"
        />
        <Stat
          label="Average score"
          value={`${Number(s.average_score || 0).toFixed(1)}%`}
          icon={Target}
          detail={`${s.queued_jobs} evaluations in the queue`}
          color="amber"
        />
      </div>
      <div className="overview-columns">
        <section className="panel">
          <div className="panel-title">
            <div>
              <h2>Assessments</h2>
              <p>Your hiring pipeline, in motion.</p>
            </div>
            <button
              className="text-button"
              onClick={() => navigate("assessments")}
            >
              View all <ArrowUpRight size={15} />
            </button>
          </div>
          {data.assessments.length ? (
            <div className="assessment-rows">
              {data.assessments.slice(0, 4).map((a) => (
                <button
                  className="assessment-row"
                  key={a.id}
                  onClick={() => navigate("assessments")}
                >
                  <span className="assessment-icon">
                    <Terminal size={21} />
                  </span>
                  <div>
                    <strong>{a.title}</strong>
                    <small>
                      <Users size={12} />
                      {a.candidate_count || 0} candidates <span>·</span>{" "}
                      {a.duration_minutes} min <span>·</span> {a.sets.length}{" "}
                      sets
                    </small>
                  </div>
                  <Badge>{a.status}</Badge>
                  <ChevronRight size={16} />
                </button>
              ))}
            </div>
          ) : (
            <Empty
              icon={ClipboardList}
              title="Your first opportunity starts here"
              action={
                <Button variant="secondary" icon={Plus} onClick={onCreate}>
                  Create an assessment
                </Button>
              }
            >
              Set up a challenge and invite your next great hire.
            </Empty>
          )}
        </section>
        <section className="panel pipeline-panel">
          <div className="panel-title">
            <div>
              <h2>Candidate journey</h2>
              <p>A clear view from start to finish.</p>
            </div>
            <span className="subtle-icon">
              <BarChart3 size={18} />
            </span>
          </div>
          <div className="journey-chart">
            <div
              className="journey-ring"
              style={{
                "--completion": `${s.candidates ? (s.completed / s.candidates) * 100 : 0}%`,
              }}
            >
              <div>
                <strong>
                  {s.candidates
                    ? (s.completed / s.candidates) * 100 >= 99.5
                      ? "100"
                      : Math.round((s.completed / s.candidates) * 100)
                    : 0}
                  <span>%</span>
                </strong>
                <small>completion rate</small>
              </div>
            </div>
            <div className="journey-legend">
              <span>
                <i className="legend-dot purple-dot" />
                Completed<b>{s.completed}</b>
              </span>
              <span>
                <i className="legend-dot mint-dot" />
                In progress<b>{s.in_progress}</b>
              </span>
              <span>
                <i className="legend-dot gray-dot" />
                Other attempts
                <b>{Math.max(0, s.candidates - s.completed - s.in_progress)}</b>
              </span>
            </div>
          </div>
          <div className="journey-tip">
            <Sparkles size={16} />
            <span>Great teams begin with a fair opportunity.</span>
          </div>
        </section>
      </div>
      <section className="panel">
        <div className="panel-title">
          <div>
            <h2>Recent candidates</h2>
            <p>Meet the people behind the potential.</p>
          </div>
          <button
            className="text-button"
            onClick={() => navigate("candidates")}
          >
            All candidates <ArrowUpRight size={15} />
          </button>
        </div>
        {data.recent_candidates.length ? (
          <CandidateTable
            rows={data.recent_candidates}
            onSelect={() => navigate("candidates")}
          />
        ) : (
          <Empty icon={Users} title="There’s room for great minds">
            Candidates appear here once they join a published assessment.
          </Empty>
        )}
      </section>
    </>
  );
}

// Published, but not open yet: a scheduled opening time (for example a reopen set for later).
const opensLater = (a) => a.status === "published" && Boolean(a.starts_at) && a.starts_at * 1000 > Date.now();

function Assessments({ onCreate, onEdit, onMonitor, onEmailSettings }) {
  const { data, error, loading, reload } = useData("/admin/assessments");
  const [duplicateSource, setDuplicateSource] = useState(null);
  const [search, setSearch] = useState(""),
    [filter, setFilter] = useState("all"),
    [confirm, setConfirm] = useState(null),
    [actionError, setActionError] = useState(""),
    [busy, setBusy] = useState(false),
    [copied, setCopied] = useState(""),
    // Deleting an assessment that has candidates also deletes their results: it has to be ticked.
    [understood, setUnderstood] = useState(false),
    // Reopening: the opening and closing time fields (datetime-local), and what happened afterwards.
    [reopenStarts, setReopenStarts] = useState(""),
    [reopenEnds, setReopenEnds] = useState(""),
    [notice, setNotice] = useState(""),
    // Publishing: who can join, and how many students the invitation list has.
    [access, setAccess] = useState("open"),
    [invited, setInvited] = useState(0),
    // The assessment whose invitations panel is open.
    [panel, setPanel] = useState(null);
  const askToPublish = (a) => {
    setActionError("");
    setNotice("");
    setAccess(a.access || "open");
    setInvited(a.invited_count || 0);
    setConfirm({ a, action: "publish" });
  };
  const publishing = confirm?.action === "publish";
  const needsList = publishing && access === "invite_only" && !invited;
  const askToReopen = (a) => {
    setActionError("");
    setNotice("");
    // A closing time still ahead is kept (and shown); one that has passed must be replaced.
    const current = a.ends_at && a.ends_at * 1000 > Date.now() ? localInput(a.ends_at) : "";
    setReopenStarts(""); // empty: open again right away
    setReopenEnds(current);
    setConfirm({ a, action: "reopen", endsInitial: current });
  };
  const reopening = confirm?.action === "reopen";
  const closingTimePassed = reopening && Boolean(confirm.a.ends_at) && confirm.a.ends_at * 1000 <= Date.now();
  // A classic single-round assessment has no ready page, so it can only reopen right away.
  const classicReopen = reopening && !Object.keys(confirm.a.rounds || {}).length;
  // The closing time that will apply: the one in the field, or the current one if it was cleared.
  const reopenClose = reopenEnds ? new Date(reopenEnds).getTime() : reopening && !closingTimePassed && confirm.a.ends_at ? confirm.a.ends_at * 1000 : null;
  const reopenOpen = reopenStarts ? new Date(reopenStarts).getTime() : null;
  const reopenOpensLater = Boolean(reopenOpen && reopenOpen > Date.now());
  const reopenScheduleError =
    reopenOpen && reopenClose && reopenClose <= reopenOpen ? "The closing time must be after the opening time." : "";
  const askToDelete = (a) => {
    setActionError("");
    setUnderstood(false);
    setConfirm({ a, action: "delete" });
  };
  const deleting = confirm?.action === "delete";
  // A live assessment (published, including one that opens later) is closed before it can be deleted.
  const liveDelete = deleting && confirm.a.status === "published";
  const action = async () => {
    setBusy(true);
    try {
      const result = await api(
        deleting
          ? `/admin/assessments/${confirm.a.id}`
          : `/admin/assessments/${confirm.a.id}/${confirm.action}`,
        {
          method: deleting ? "DELETE" : "POST",
          // Reopen sends an opening time only when one was chosen, and a closing time only
          // when it was changed (or had to be).
          body: reopening
            ? {
                starts_at: reopenStarts ? new Date(reopenStarts).toISOString() : null,
                ends_at: reopenEnds && reopenEnds !== confirm.endsInitial ? new Date(reopenEnds).toISOString() : null,
              }
            : publishing
              ? { access }
              : undefined,
        },
      );
      // An invite-only assessment goes straight to its invitations, to send the emails.
      if (publishing && access === "invite_only") setPanel(confirm.a.id);
      // Closed on the way to deleting it: ask for the deletion itself next.
      if (confirm.action === "close" && confirm.thenDelete) {
        setUnderstood(false);
        setConfirm({ a: result, action: "delete" });
        await reload();
        return;
      }
      if (reopening) {
        const opens = result.starts_at && result.starts_at * 1000 > Date.now();
        setNotice(
          (opens
            ? `“${confirm.a.title}” opens again on ${date(result.starts_at)} at ${time(result.starts_at)} with access code ${confirm.a.join_code}.`
            : `“${confirm.a.title}” is open again with access code ${confirm.a.join_code}.`) +
            (result.ends_at ? ` It closes on ${date(result.ends_at)} at ${time(result.ends_at)}.` : "") +
            (result.resumed
              ? ` ${plural(result.resumed, "candidate")} who ${result.resumed === 1 ? "was" : "were"} in the middle of the test can continue ${opens ? "once it opens, " : ""}with the time left when it was closed.`
              : ""),
        );
      }
      setConfirm(null);
      await reload();
    } catch (e) {
      setActionError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const rows = (data || []).filter(
    (a) =>
      (filter === "all" || a.status === filter) &&
      a.title.toLowerCase().includes(search.toLowerCase()),
  );
  return (
    <>
      <PageHeading
        eyebrow="DESIGNED TO DISCOVER"
        title="Assessments"
        description="Create meaningful challenges. Give every candidate a fair start."
      >
        <Button icon={Plus} onClick={onCreate}>
          Create assessment
        </Button>
      </PageHeading>
      {data && <Alert>{error}</Alert>}
      <div className="toolbar">
        <div className="tabs">
          {["all", "published", "draft", "closed"].map((x) => (
            <button
              key={x}
              className={filter === x ? "active" : ""}
              onClick={() => setFilter(x)}
            >
              {x === "all"
                ? "All assessments"
                : x === "published"
                  ? "Live"
                  : x[0].toUpperCase() + x.slice(1)}
              {x === "all" && <span>{data?.length || 0}</span>}
            </button>
          ))}
        </div>
        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder="Find an assessment…"
        />
      </div>
      {loading ? (
        <Loading />
      ) : rows.length ? (
        <div className="assessment-grid">
          {rows.map((a, i) => (
            <article className="assessment-card" key={a.id}>
              <div className={`card-stripe stripe-${i % 3}`} />
              <div className="assessment-card-top">
                <span className="assessment-icon">
                  <Terminal size={24} />
                </span>
                <Badge>{a.status}</Badge>
              </div>
              <h2>{a.title}</h2>
              <p>
                {a.description ||
                  "A new opportunity to discover great problem solvers."}
              </p>
              {(a.round_plan?.length > 0 || a.access === "invite_only" || opensLater(a)) && (
                <div className="round-chips">
                  {opensLater(a) && (
                    <span className="round-chip scheduled">
                      <CalendarClock size={13} /> Opens {date(a.starts_at)}, {time(a.starts_at)}
                    </span>
                  )}
                  {(a.round_plan || []).map((r, index) => (
                    <span key={r.key} className={`round-chip ${r.key}`}>
                      {r.key === "aptitude" ? <Brain size={13} /> : <Code2 size={13} />}
                      {index + 1}. {r.title} · {r.duration_minutes}m
                    </span>
                  ))}
                  {a.proctoring?.lockdown && (
                    <span className="round-chip secure">
                      <ShieldCheck size={13} /> Secure window
                    </span>
                  )}
                  {a.access === "invite_only" && (
                    <span className="round-chip invite">
                      <LockKeyhole size={13} /> Invite only · {a.invited_count || 0} invited
                    </span>
                  )}
                </div>
              )}
              <div className="assessment-meta">
                <span>
                  <Clock3 size={15} />
                  {a.duration_minutes} minutes
                </span>
                <span>
                  <Layers3 size={15} />
                  {a.sets.length} question sets
                </span>
                <span>
                  <Users size={15} />
                  {a.candidate_count || 0} candidates
                </span>
                <span>
                  <Trophy size={15} />
                  {a.total_points || 0} points
                </span>
              </div>
              <div className="join-code">
                <span>ACCESS CODE</span>
                <b>{a.join_code}</b>
                <button
                  className="icon-btn"
                  aria-label={`Copy code ${a.join_code}`}
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(a.join_code);
                      setCopied(a.id);
                      setTimeout(() => setCopied(""), 2000);
                    } catch {
                      setActionError(
                        "Clipboard unavailable. Select and copy the access code.",
                      );
                    }
                  }}
                >
                  {copied === a.id ? <Check size={15} /> : <Copy size={15} />}
                </button>
              </div>
              <div className="assessment-card-bottom">
                <small>Created {date(a.created_at)}</small>
                <div>
                  {a.status === "draft" ? (
                    <>
                      <Button variant="ghost" onClick={() => onEdit(a)}>
                        Edit
                      </Button>
                      <Button variant="secondary" onClick={() => askToPublish(a)}>
                        Publish <ArrowUpRight size={14} />
                      </Button>
                    </>
                  ) : a.status === "published" ? (
                    <>
                      <Button variant="ghost" icon={Radar} onClick={() => onMonitor?.(a.id)}>
                        Live monitor
                      </Button>
                      <Button
                        variant="secondary"
                        onClick={() => {
                          setActionError("");
                          setConfirm({ a, action: "close" });
                        }}
                      >
                        Close assessment
                      </Button>
                    </>
                  ) : a.status !== "archived" ? (
                    <>
                      {a.status === "closed" && (
                        <Button variant="secondary" icon={RotateCcw} onClick={() => askToReopen(a)}>
                          Reopen
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        onClick={() => {
                          setActionError("");
                          setConfirm({ a, action: "archive" });
                        }}
                      >
                        Archive
                      </Button>
                    </>
                  ) : null}
                  <Button variant="ghost" icon={FilePlus2} onClick={() => setDuplicateSource(a)} aria-label={`Duplicate assessment ${a.title}`}>
                    Duplicate
                  </Button>
                  <button
                    className="icon-btn invitations-button"
                    aria-label={`Invitations for ${a.title}`}
                    title="Invitations"
                    onClick={() => {
                      setNotice("");
                      setPanel(a.id);
                    }}
                  >
                    <Mail size={16} />
                  </button>
                  <button
                    className="icon-btn delete-assessment"
                    aria-label={`Delete ${a.title}`}
                    title="Delete assessment"
                    onClick={() => askToDelete(a)}
                  >
                    <Trash2 size={16} />
                  </button>
                </div>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <section className="panel">
          <LoadEmpty
            icon={ClipboardList}
            error={error}
            reload={reload}
            title={
              search
                ? "No matching assessments"
                : "Make space for your next great hire"
            }
            action={
              !search && (
                <Button icon={Plus} onClick={onCreate}>
                  Create assessment
                </Button>
              )
            }
          >
            {search
              ? "Try another search or status filter."
              : "Create question sets, choose your scoring, and publish when you’re ready."}
          </LoadEmpty>
        </section>
      )}
      {!confirm && <Alert>{actionError}</Alert>}
      {!confirm && <Alert success>{notice}</Alert>}
      {confirm && (
        <Modal
          title={`${confirm.action[0].toUpperCase() + confirm.action.slice(1)} assessment`}
          onClose={() => setConfirm(null)}
          wide={publishing && access === "invite_only"}
        >
          <p className="modal-copy">
            {liveDelete
              ? `This assessment is live, so it can't be deleted yet. Close it first: candidates can no longer join or make changes${confirm.a.candidate_count ? ", and anyone still taking it is stopped" : ""}. Then you can delete it.`
              : deleting
              ? confirm.a.candidate_count
                ? `This permanently deletes the assessment and everything recorded under it: ${plural(confirm.a.candidate_count, "candidate")}, their answers, submissions, scores, session events and stored photos. It cannot be undone. Download the CSV report first if you want to keep the results.`
                : "This permanently deletes the assessment and its settings. It cannot be undone."
              : confirm.action === "publish"
                ? `Publishing freezes the problems, scoring, and sets. ${access === "invite_only" ? "Only students on the invitation list can join, using the access code or their invitation link." : "Candidates can join using the access code."}`
                : confirm.action === "close"
                  ? "This will stop candidates from making further changes. Submissions already in the queue will still be evaluated." +
                  (confirm.thenDelete ? " Next, you can confirm deleting it." : "")
                  : reopening
                    ? "Candidates can join and start again with the same access code. Anyone who was in the middle of the test when it was closed continues with the time they had left at that moment, after pressing Start again. Finished attempts stay finished; you can still reopen a single candidate from their report."
                    : "This moves the closed assessment out of your active workspace. Reports and submitted code are retained."}
          </p>
          {reopening && (
            <div className="reopen-closing-time reopen-schedule">
              <Field
                label="Opening time"
                hint={
                  classicReopen
                    ? "This classic single-round assessment reopens right away."
                    : reopenOpensLater
                      ? "Nobody can join or start before this time. Anyone who was mid-test waits too; their time left is kept."
                      : "Leave empty to open it right away, or choose a later time."
                }
              >
                <input
                  type="datetime-local"
                  aria-label="Opening time"
                  value={reopenStarts}
                  disabled={classicReopen}
                  onChange={(e) => setReopenStarts(e.target.value)}
                />
              </Field>
              <Field
                label={closingTimePassed ? "New closing time" : "Closing time"}
                required={closingTimePassed}
                error={reopenScheduleError}
                hint={
                  closingTimePassed
                    ? `The closing time (${date(confirm.a.ends_at)}, ${time(confirm.a.ends_at)}) has passed. Choose a new one to reopen.`
                    : confirm.a.ends_at
                      ? "Change it if candidates need more time."
                      : "Optional. Leave empty to keep it open until you close it."
                }
              >
                <input
                  type="datetime-local"
                  aria-label={closingTimePassed ? "New closing time" : "Closing time"}
                  aria-invalid={Boolean(reopenScheduleError)}
                  value={reopenEnds}
                  required={closingTimePassed}
                  onChange={(e) => setReopenEnds(e.target.value)}
                />
              </Field>
            </div>
          )}
          {publishing && (
            <PublishAccess
              assessmentId={confirm.a.id}
              access={access}
              onAccess={setAccess}
              invited={invited}
              onListSaved={(result) => {
                setInvited(result.list_size);
                reload();
              }}
            />
          )}
          {confirm.action === "publish" && confirm.a.allow_written && (
            <div className="info-note">
              <FileText size={18} />
              <span>
                Written responses are enabled. After each test ends, its
                selected written answers go to the configured external AI
                grader. The fixed rubric and private problem guidance are frozen
                on publish. AI scores require human review before becoming
                final.
              </span>
            </div>
          )}
          <h3 className="confirm-name">{confirm.a.title}</h3>
          {deleting && !liveDelete && confirm.a.candidate_count > 0 && (
            <label className="toggle-row">
              <input
                type="checkbox"
                checked={understood}
                onChange={(e) => setUnderstood(e.target.checked)}
              />
              <span>
                <b>I understand this permanently deletes the results</b>
                <small>
                  {plural(confirm.a.candidate_count, "candidate")} and everything they submitted will be removed.
                </small>
              </span>
            </label>
          )}
          <Alert>{actionError}</Alert>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setConfirm(null)}>
              Cancel
            </Button>
            {liveDelete ? (
              <Button
                onClick={() => {
                  setActionError("");
                  setConfirm({ a: confirm.a, action: "close", thenDelete: true });
                }}
              >
                Close assessment
              </Button>
            ) : deleting ? (
              <Button
                className="btn-danger"
                icon={Trash2}
                busy={busy}
                disabled={confirm.a.candidate_count > 0 && !understood}
                onClick={action}
              >
                Delete permanently
              </Button>
            ) : (
              <Button busy={busy} disabled={(closingTimePassed && !reopenEnds) || Boolean(reopenScheduleError) || needsList} onClick={action}>
                {confirm.action === "publish"
                  ? "Publish assessment"
                  : confirm.action === "close"
                    ? "Close assessment"
                    : reopening
                      ? "Reopen assessment"
                      : "Archive assessment"}
              </Button>
            )}
          </div>
        </Modal>
      )}
      {duplicateSource && (
        <DuplicateAssessment source={duplicateSource} onClose={() => setDuplicateSource(null)} onCreated={(draft) => {
          setDuplicateSource(null);
          setFilter("all");
          setSearch("");
          setNotice(`Created “${draft.title}” with access code ${draft.join_code}.`);
          reload();
          if (draft.status === "draft") onEdit(draft);
        }} />
      )}
      {panel && (
        <InvitationsPanel
          assessmentId={panel}
          onClose={() => setPanel(null)}
          onChanged={reload}
          onEmailSettings={() => {
            setPanel(null);
            onEmailSettings();
          }}
        />
      )}
    </>
  );
}

function Problems() {
  const [search, setSearch] = useState(""),
    [difficulty, setDifficulty] = useState("all"),
    [archived, setArchived] = useState(false),
    [importing, setImporting] = useState(false),
    [studio, setStudio] = useState(null),
    [actionError, setActionError] = useState(""),
    // An archived problem waiting for "Delete permanently" in the confirmation dialog.
    [deleting, setDeleting] = useState(null),
    [deleteBusy, setDeleteBusy] = useState(false),
    [deleteError, setDeleteError] = useState("");
  const { data, error, loading, reload } = useData("/admin/problems" + (archived ? "?archived=true" : ""));
  const rows = (data || []).filter(
    (p) =>
      p.title.toLowerCase().includes(search.toLowerCase()) &&
      (difficulty === "all" || p.difficulty === difficulty),
  );
  // Every problem opens in the studio: the candidate's view, and editing.
  const inspect = (p) => setStudio(p.id);
  const toggleArchive = async (p) => {
    setActionError("");
    try {
      await api(`/admin/problems/${encodeURIComponent(p.id)}/${p.archived ? "restore" : "archive"}`, { method: "POST" });
      await reload();
    } catch (e) {
      setActionError(e.message);
    }
  };
  const askToDelete = (p) => {
    setDeleteError("");
    setDeleting(p);
  };
  const remove = async () => {
    setDeleteBusy(true);
    setDeleteError("");
    try {
      await api(`/admin/problems/${encodeURIComponent(deleting.id)}`, { method: "DELETE" });
      setDeleting(null);
      await reload();
    } catch (e) {
      setDeleteError(e.message);
    } finally {
      setDeleteBusy(false);
    }
  };
  return (
    <>
      <PageHeading
        eyebrow="A LIBRARY OF POSSIBILITIES"
        title="Coding test library"
        description="Thoughtful problems. Meaningful signals. Built around your compiler."
      >
        <Button icon={Upload} onClick={() => setImporting(true)}>
          Import / author problem
        </Button>
      </PageHeading>
      {data && <Alert>{error}</Alert>}
      <Alert>{actionError}</Alert>
      <div className="library-banner">
        <span className="library-banner-icon">
          <FileJson size={29} />
        </span>
        <div>
          <h3>Less data entry. More great questions.</h3>
          <p>
            Import a JSON problem pack with examples, hidden tests, and a
            function signature. Preview everything before adding it.
          </p>
        </div>
        <Button
          variant="secondary"
          onClick={() => setImporting(true)}
          icon={ArrowUpRight}
        >
          Explore JSON import
        </Button>
      </div>
      <div className="toolbar">
        <div className="tabs">
          {["all", "Easy", "Medium", "Hard"].map((x) => (
            <button
              className={difficulty === x ? "active" : ""}
              key={x}
              onClick={() => setDifficulty(x)}
            >
              {x === "all" ? "All problems" : x}
            </button>
          ))}
          <button className={archived ? "active" : ""} onClick={() => setArchived((x) => !x)}>
            <Archive size={14} /> Archived
          </button>
        </div>
        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder="Search problems…"
        />
      </div>
      <section className="panel">
        {loading ? (
          <Loading />
        ) : rows.length ? (
          <Table
            headers={[
              "Problem",
              "Difficulty",
              "Languages",
              "Test coverage",
              "",
            ]}
          >
            {rows.map((p, i) => (
              <tr key={p.id}>
                <td>
                  <div className="table-problem">
                    <span className="problem-index">
                      {String(i + 1).padStart(2, "0")}
                    </span>
                    <div>
                      <button className="table-link" onClick={() => inspect(p)}>
                        {p.title}
                      </button>
                      <small>
                        {p.category}
                        {p.edited && (
                          <span className="problem-edited" title={p.edit_error || "Edited in the problem studio"}>
                            {p.edit_error ? "Edit needs attention" : "Edited"}
                          </span>
                        )}
                      </small>
                    </div>
                  </div>
                </td>
                <td>
                  <Badge>{p.difficulty}</Badge>
                </td>
                <td>
                  <div className="language-chips">
                    {p.languages.map((l) => (
                      <span key={l}>{langNames[l]}</span>
                    ))}
                  </div>
                </td>
                <td>
                  <span className="test-count">
                    {typeof p.examples === "number"
                      ? p.examples
                      : p.examples?.length || 0}{" "}
                    sample <span>·</span> {p.hidden_tests || 0} hidden
                  </span>
                </td>
                <td>
                  <div className="problem-actions">
                    <button
                      className="icon-btn"
                      aria-label={p.archived ? `Restore ${p.title}` : `Archive ${p.title}`}
                      title={p.archived ? "Restore" : "Archive"}
                      onClick={() => toggleArchive(p)}
                    >
                      {p.archived ? <ArchiveRestore size={17} /> : <Archive size={17} />}
                    </button>
                    {p.archived && (
                      <button
                        className="icon-btn delete-problem"
                        aria-label={`Delete ${p.title}`}
                        title="Delete permanently"
                        onClick={() => askToDelete(p)}
                      >
                        <Trash2 size={17} />
                      </button>
                    )}
                    <button
                      className="icon-btn"
                      aria-label={`Open ${p.title} in the problem studio`}
                      title="View as a candidate and edit"
                      onClick={() => inspect(p)}
                    >
                      <ArrowUpRight size={18} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </Table>
        ) : (
          <LoadEmpty
            error={error}
            reload={reload}
            title={data?.length ? "No matching problems" : archived ? "No archived problems" : "No problems yet"}
          >
            {data?.length
              ? "Try another difficulty or search term."
              : archived
                ? "Problems you archive appear here, where you can restore or delete them."
                : "Import a JSON problem pack to get started."}
          </LoadEmpty>
        )}
      </section>
      {deleting && (
        <Modal title="Delete problem permanently?" onClose={() => !deleteBusy && setDeleting(null)}>
          <p className="modal-copy">
            This removes the archived problem from the coding test library for good. Assessments that already used it keep
            their own copy, so candidates' code, results and scores are not affected. It cannot be undone.
          </p>
          <div className="delete-question-preview">
            <b>{deleting.title}</b>
            <small className="delete-problem-meta">
              {deleting.category} · {deleting.difficulty}
              {deleting.source === "library" ? " · built-in" : " · imported"}
            </small>
          </div>
          <Alert>{deleteError}</Alert>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setDeleting(null)} disabled={deleteBusy}>
              Cancel
            </Button>
            <Button className="btn-danger" icon={Trash2} busy={deleteBusy} onClick={remove}>
              Delete permanently
            </Button>
          </div>
        </Modal>
      )}
      {importing && (
        <ImportProblem
          onClose={() => setImporting(false)}
          onImported={() => {
            setImporting(false);
            reload();
          }}
        />
      )}
      {studio && (
        <Suspense
          fallback={
            <div className="studio-layer studio-booting">
              <Loading label="Opening the problem studio…" />
            </div>
          }
        >
          <ProblemStudio
            problemId={studio}
            onClose={() => setStudio(null)}
            onChanged={reload}
          />
        </Suspense>
      )}
    </>
  );
}

function ImportProblem({ onClose, onImported }) {
  const [text, setText] = useState(""),
    [preview, setPreview] = useState(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const template = async () => {
    try {
      const t = await api("/admin/problems/template");
      setText(JSON.stringify(t, null, 2));
      setPreview(null);
      setError("");
    } catch (e) {
      setError(e.message);
    }
  };
  const submit = async (importing) => {
    setBusy(true);
    setError("");
    try {
      try {
        JSON.parse(text);
      } catch {
        throw new Error(
          "This is not valid JSON. Check commas, brackets, and quoted property names.",
        );
      }
      if (new Blob([text]).size > 8 * 1024 * 1024)
        throw new Error("Choose a JSON problem pack no larger than 8 MiB.");
      // Send the original text so the server can reject duplicate JSON keys.
      const response = await fetch(
        "/api/platform/admin/problems/" + (importing ? "import" : "preview"),
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: text,
        },
      );
      const result = await response.json();
      if (!response.ok)
        throw new Error(
          typeof result.detail === "string"
            ? result.detail
            : "The problem could not be validated. Please check the JSON and retry.",
        );
      if (importing) onImported();
      else setPreview(result);
    } catch (e) {
      setError(e.message);
      if (!importing) setPreview(null);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      wide
      title="Great problems, without the busywork"
      description="Author a problem in JSON or import a pack generated with your preferred tools."
      onClose={onClose}
    >
      <div className="import-tools">
        <Button variant="secondary" icon={FileJson} onClick={template}>
          Load example template
        </Button>
        <label className="btn btn-secondary">
          <Upload size={16} />
          Open JSON file
          <input
            type="file"
            accept=".json,application/json"
            hidden
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (file) {
                try {
                  if (file.size > 8 * 1024 * 1024)
                    throw new Error("Choose a JSON file no larger than 8 MiB.");
                  setText(await file.text());
                  setPreview(null);
                  setError("");
                } catch (e) {
                  setError(e.message);
                }
              }
              e.target.value = "";
            }}
          />
        </label>
        <Button
          variant="ghost"
          icon={Download}
          disabled={!text}
          onClick={() => {
            try {
              downloadJSON(JSON.parse(text), "walkwel-problem.json");
            } catch {
              setError("Fix the JSON before downloading.");
            }
          }}
        >
          Download JSON
        </Button>
      </div>
      <div className="info-note">
        <ShieldCheck size={17} />
        Include named inputs and expected outputs for every test. Review
        generated answers before using them for hiring.
      </div>
      <Field label="Problem pack JSON">
        <textarea
          className="json-editor"
          spellCheck={false}
          rows={15}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setPreview(null);
          }}
          placeholder={
            '{\n  "id": "your-problem",\n  "title": "Your problem title",\n  "function": { ... },\n  "examples": [ ... ],\n  "hidden_tests": [ ... ]\n}'
          }
        />
      </Field>
      <Alert>{error}</Alert>
      {preview && (
        <>
          <div className="import-preview">
            <CheckCircle2 size={23} />
            <div>
              <b>{preview.problem?.title || "Problem validated"}</b>
              <p>
                {preview.problem?.examples} visible examples and{" "}
                {preview.problem?.hidden_tests} hidden tests validated.
                Available in{" "}
                {preview.problem?.languages
                  ?.map((l) => langNames[l])
                  .join(", ")}
                .
              </p>
            </div>
            <Badge tone="green">Ready to import</Badge>
          </div>
          {preview.warnings?.map((warning, i) => (
            <div className="info-note" key={i}>
              <CircleHelp size={17} />
              {warning}
            </div>
          ))}
        </>
      )}
      <div className="modal-actions">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button
          variant={preview ? "secondary" : "primary"}
          busy={busy}
          disabled={!text}
          onClick={() => submit(false)}
        >
          Validate & preview
        </Button>
        {preview && (
          <Button icon={Check} busy={busy} onClick={() => submit(true)}>
            Add to coding test library
          </Button>
        )}
      </div>
    </Modal>
  );
}

function Candidates({ reports = false }) {
  const { data: assessments } = useData("/admin/assessments");
  const [assessment, setAssessment] = useState(""),
    [search, setSearch] = useState(""),
    [status, setStatus] = useState("all"),
    [responseType, setResponseType] = useState("all"),
    [gradingState, setGradingState] = useState("all"),
    [sort, setSort] = useState(reports ? "score_desc" : "recent"),
    [minScore, setMinScore] = useState(""),
    [maxScore, setMaxScore] = useState(""),
    [selected, setSelected] = useState(null),
    [pdfBusy, setPdfBusy] = useState(false),
    [pdfError, setPdfError] = useState("");
  const params = new URLSearchParams({ sort });
  if (assessment) params.set("assessment_id", assessment);
  if (search.trim()) params.set("search", search.trim());
  if (status !== "all") params.set("status", status);
  if (responseType !== "all") params.set("response_type", responseType);
  if (gradingState !== "all") params.set("grading_state", gradingState);
  if (minScore !== "") params.set("min_score", minScore);
  if (maxScore !== "") params.set("max_score", maxScore);
  const query = "?" + params.toString();
  const { data, error, reload } = useData("/admin/candidates" + query, 15000);
  const rows = (data || []).filter(
    (c) =>
      (!search.trim() ||
        (`${c.name} ${c.roll_number} ${c.course} ${c.email || ""} ${c.phone || ""}`)
          .toLowerCase()
          .includes(search.trim().toLowerCase())) &&
      (status === "all" || c.status === status),
  );
  const inspect = async (c) => {
    try {
      setSelected(await api("/admin/candidates/" + c.id));
    } catch (e) {
      setSelected({ candidate: c, error: e.message });
    }
  };
  // Every candidate's code and written approach with contact details and marks, for one
  // assessment, filtered and sorted as on this page. The server can take a while for a big drive.
  useEffect(() => setPdfError(""), [query]);
  const downloadPdf = async () => {
    setPdfBusy(true);
    setPdfError("");
    try {
      await downloadFile("/admin/reports.pdf" + query, "walkwel-invigilation.pdf");
    } catch (e) {
      setPdfError(e.message);
    } finally {
      setPdfBusy(false);
    }
  };
  const completed = rows.filter((x) => x.status !== "in_progress").length,
    finalRows = rows.filter(
      (x) => x.status !== "in_progress" && !isProvisional(x),
    ),
    avg = finalRows.length
      ? finalRows.reduce((n, c) => n + Number(c.percentage || 0), 0) /
        finalRows.length
      : 0;
  return (
    <>
      <PageHeading
        eyebrow={
          reports ? "THE SIGNAL BEHIND THE SOLUTIONS" : "PEOPLE WITH POTENTIAL"
        }
        title={reports ? "Reports & insights" : "Candidates"}
        description={
          reports
            ? "Review code and written reasoning with clear scores, evidence, and human judgment."
            : "Follow progress, review solutions, and meet your next great hire."
        }
      >
        <Button variant="secondary" icon={RefreshCw} onClick={reload}>
          Refresh
        </Button>
        {reports && (
          // The wrapper carries the hint: a disabled button shows no tooltip of its own.
          <span
            className="tip-target"
            title={
              assessment
                ? "Every candidate's code and written approach, with contact details and marks, to review or print"
                : "Choose an assessment to download its PDF"
            }
          >
            <Button
              variant="secondary"
              icon={FileDown}
              busy={pdfBusy}
              disabled={!assessment}
              onClick={downloadPdf}
            >
              {pdfBusy ? "Preparing PDF…" : "Invigilation PDF"}
            </Button>
          </span>
        )}
        {/* Name, roll number, email and the marks of each part; every field is in the detailed file. */}
        <a
          className="btn btn-secondary"
          href={"/api/platform/admin/reports.csv" + query + "&layout=detailed"}
          download
          title="Every field: contact details, set, status, grading, integrity events and review"
        >
          <FileText size={16} />
          Detailed CSV
        </a>
        <a
          className="btn btn-primary"
          href={"/api/platform/admin/reports.csv" + query + "&layout=results"}
          download
        >
          <Download size={16} />
          Download results
        </a>
      </PageHeading>
      {data && <Alert>{error}</Alert>}
      <Alert>{pdfError}</Alert>
      {reports && (
        <div className="stats-grid">
          <Stat label="Candidates in view" value={rows.length} icon={Users} />
          <Stat
            label="Average final score"
            value={finalRows.length ? avg.toFixed(1) + "%" : "Pending"}
            icon={Target}
            detail="Finished attempts with grading and review complete"
          />
          <Stat
            label="Completed / closed"
            value={completed}
            icon={CheckCircle2}
          />
          <Stat
            label="Highest final score"
            value={
              finalRows.length
                ? Math.max(
                    ...finalRows.map((c) => Number(c.percentage || 0)),
                  ).toFixed(1) + "%"
                : "Pending"
            }
            icon={Trophy}
          />
        </div>
      )}
      <div className="toolbar candidate-filter-toolbar">
        <div className="filter-group">
          <select
            aria-label="Filter by assessment"
            value={assessment}
            onChange={(e) => setAssessment(e.target.value)}
          >
            <option value="">All assessments</option>
            {assessments?.map((a) => (
              <option key={a.id} value={a.id}>
                {a.title}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by status"
            value={status}
            onChange={(e) => setStatus(e.target.value)}
          >
            <option value="all">All statuses</option>
            {["ready", "in_progress", "completed", "expired", "auto_submitted", "connection_lost", "terminated", "closed"].map((x) => (
              <option key={x} value={x}>
                {STATUS_LABELS[x] || x.replace("_", " ")}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by response type"
            value={responseType}
            onChange={(e) => setResponseType(e.target.value)}
          >
            <option value="all">All response types</option>
            <option value="code">Has code responses</option>
            <option value="written">Has written responses</option>
            <option value="mixed">Mixed code & written</option>
            <option value="none">No submitted responses</option>
          </select>
          <select
            aria-label="Filter by grading state"
            value={gradingState}
            onChange={(e) => setGradingState(e.target.value)}
          >
            <option value="all">All grading states</option>
            <option value="pending">Grading pending</option>
            <option value="complete">Grading complete</option>
            <option value="needs_attention">Needs attention / review</option>
          </select>
          <select
            aria-label="Sort candidates"
            value={sort}
            onChange={(e) => setSort(e.target.value)}
          >
            <option value="recent">Recently started</option>
            <option value="score_desc">Highest score (%) first</option>
            <option value="score_asc">Lowest score (%) first</option>
          </select>
        </div>
        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder="Name, roll number, course, email or phone…"
        />
      </div>
      <div className="candidate-score-filters">
        <Field label="Minimum score (points)">
          <input
            type="number"
            min={0}
            step="any"
            placeholder="No minimum"
            value={minScore}
            onChange={(e) => setMinScore(e.target.value)}
          />
        </Field>
        <Field label="Maximum score (points)">
          <input
            type="number"
            min={0}
            step="any"
            placeholder="No maximum"
            value={maxScore}
            onChange={(e) => setMaxScore(e.target.value)}
          />
        </Field>
        <p className="form-note">
          Filters and sorting apply to the full candidate list and CSV export.
          Provisional totals can change after grading or review.
        </p>
      </div>
      {reports && assessment && <WrittenQueue assessmentId={assessment} onChanged={reload} />}
      {reports && assessment && <CodeQueue assessmentId={assessment} onChanged={reload} />}
      <section className="panel">
        <div className="panel-title">
          <div>
            <h2>
              {reports ? "Candidate performance" : "All candidates"}{" "}
              <span className="count-bubble">{rows.length}</span>
            </h2>
            <p>
              {reports
                ? "Each problem counts its latest code or its latest written approach, whichever scores higher. Written AI marks remain provisional until reviewed."
                : "Progress is refreshed every 15 seconds."}
            </p>
          </div>
          <span className="subtle-icon">
            <Users size={18} />
          </span>
        </div>
        {!data ? (
          error ? (
            <LoadEmpty icon={Users} error={error} reload={reload} title="Could not load this candidate view" />
          ) : (
            <Loading />
          )
        ) : rows.length ? (
          <CandidateTable rows={rows} onSelect={inspect} />
        ) : (
          <Empty icon={Users} title="No candidates in this view">
            Candidates appear after joining an assessment. Try adjusting your
            filters.
          </Empty>
        )}
      </section>
      {selected && (
        <CandidateDetail
          detail={selected}
          onClose={() => setSelected(null)}
          onUpdated={async () => {
            await inspect(selected.candidate);
            await reload();
          }}
        />
      )}
    </>
  );
}
function WrittenQueue({ assessmentId, onChanged }) {
  const { data, reload } = useData(`/admin/written/queue?assessment_id=${assessmentId}`, 15000);
  const [busy, setBusy] = useState(false),
    [message, setMessage] = useState(""),
    [error, setError] = useState("");
  if (!data || !Object.keys(data.counts || {}).length) return null;
  const failed = (data.counts.failed || 0) + (data.counts.blocked_config || 0);
  const graded = data.counts.completed || 0;
  const retry = async () => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api(`/admin/assessments/${assessmentId}/written/retry-failed`, { method: "POST" });
      setMessage(`${result.requeued} written ${result.requeued === 1 ? "answer was" : "answers were"} queued again.`);
      await reload();
      onChanged?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel grading-panel">
      <div className="panel-title">
        <div>
          <h2>Written-answer grading</h2>
          <p>
            {data.configured ? `${data.model} · ${data.concurrency} parallel graders` : "AI grader not configured"}
            {data.grade_during_test ? " · grading starts during the test" : " · grading starts after each test"}
          </p>
        </div>
        {failed > 0 && (
          <Button variant="secondary" icon={RefreshCw} busy={busy} onClick={retry} disabled={!data.configured}>
            Retry all failed
          </Button>
        )}
      </div>
      <div className="grading-stats">
        <span className="ok">
          <b>{graded}</b> graded
        </span>
        <span className={data.pending ? "pending" : ""}>
          <b>{data.pending}</b> pending{data.pending && data.oldest_pending_seconds ? ` · oldest ${Math.round(data.oldest_pending_seconds / 60)} min` : ""}
        </span>
        <span className={failed ? "bad" : ""}>
          <b>{failed}</b> need attention
        </span>
      </div>
      <GradingPace data={data} />
      <Alert>{error}</Alert>
      <Alert success>{message}</Alert>
      {data.failures.length > 0 && (
        <ul className="grading-failures">
          {data.failures.slice(0, 6).map((f) => (
            <li key={f.id}>
              <b>{f.name}</b>
              <small>
                {f.roll_number} · {f.problem_id} · {f.attempts} attempts
              </small>
              <code>{f.diagnostic || "No diagnostic recorded"}</code>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// How the written-answer queue is moving: the pace over the last ten minutes, the
// time left at that pace, the parallel calls the graders allow themselves (fewer
// while the provider pushes back) and any pause the provider asked for.
function GradingPace({ data }) {
  const pausedFor = data.provider_paused_until ? Math.max(1, Math.ceil(data.provider_paused_until - Date.now() / 1000)) : 0;
  const facts = [
    data.graded_last_10_minutes > 0 && `${plural(data.graded_last_10_minutes, "answer")} graded in the last 10 min`,
    data.eta_minutes && `about ${data.eta_minutes} min left at this pace`,
    data.pace && `${data.pace.allowed} of ${data.pace.max} parallel graders in use${data.pace.allowed < data.pace.max ? " (slowed for the provider's limits)" : ""}`,
    data.max_requests_per_minute && `at most ${data.max_requests_per_minute} requests a minute`,
  ].filter(Boolean);
  if (!pausedFor && !facts.length) return null;
  return (
    <div className={`grading-pace ${pausedFor ? "paused" : ""}`} role="status">
      {pausedFor > 0 ? (
        <p>
          <Clock3 size={15} />
          <span>
            <b>The AI provider asked us to slow down.</b> Grading resumes in {pausedFor} s on its own; every answer stays queued and none are lost.
          </span>
        </p>
      ) : null}
      {facts.length > 0 && (
        <p>
          <Activity size={15} />
          <span>{facts.join(" · ")}.</span>
        </p>
      )}
    </div>
  );
}

// Code evaluations still running, and any the sandbox could not finish (for
// example during an outage). Shown only while there is something to act on.
function CodeQueue({ assessmentId, onChanged }) {
  const { data, reload } = useData(`/admin/code/queue?assessment_id=${assessmentId}`, 15000);
  const [busy, setBusy] = useState(false),
    [message, setMessage] = useState(""),
    [error, setError] = useState("");
  if (!data || (!data.pending && !data.failed)) return null;
  const retry = async () => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api(`/admin/assessments/${assessmentId}/code/retry-failed`, { method: "POST" });
      setMessage(`${plural(result.requeued, "code evaluation")} queued again.`);
      await reload();
      onChanged?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel grading-panel code-queue-panel">
      <div className="panel-title">
        <div>
          <h2>Code evaluation</h2>
          <p>
            Each problem's latest code is evaluated.
            {data.pending && data.oldest_pending_seconds ? ` Oldest waiting ${Math.max(1, Math.round(data.oldest_pending_seconds / 60))} min.` : ""}
          </p>
        </div>
        {data.failed > 0 && (
          <Button variant="secondary" icon={RefreshCw} busy={busy} onClick={retry}>
            Run failed again
          </Button>
        )}
      </div>
      <div className="grading-stats">
        <span className={data.pending ? "pending" : ""}>
          <b>{data.pending}</b> evaluating
        </span>
        <span className={data.failed ? "bad" : ""}>
          <b>{data.failed}</b> could not be evaluated
        </span>
      </div>
      <Alert>{error}</Alert>
      <Alert success>{message}</Alert>
      {data.failures.length > 0 && (
        <ul className="grading-failures">
          {data.failures.slice(0, 6).map((f) => (
            <li key={f.id}>
              <b>{f.name}</b>
              <small>
                {f.roll_number} · {f.problem_id} · {plural(f.attempts, "attempt")}
              </small>
              <code>{f.diagnostic || "No diagnostic recorded"}</code>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function isProvisional(candidate) {
  return (
    candidate.score_provisional === true ||
    Number(candidate.written_pending || 0) > 0 ||
    Number(candidate.written_failed || 0) > 0 ||
    Number(candidate.written_review_pending || 0) > 0 ||
    ["pending", "needs_attention", "review_pending"].includes(
      candidate.grade_status,
    )
  );
}
function ResponseBadge({ kind }) {
  return (
    <Badge
      tone={kind === "written" ? "purple" : kind === "mixed" ? "blue" : "gray"}
    >
      {kind === "written"
        ? "Written approach"
        : kind === "mixed"
          ? "Code + written"
          : kind === "code"
            ? "Code"
            : "No response"}
    </Badge>
  );
}
function GradingBadge({ candidate }) {
  const failed = Number(candidate.written_failed || 0),
    pending = Number(candidate.written_pending || 0),
    review = Number(candidate.written_review_pending || 0);
  if (failed)
    return (
      <Badge tone="rose">
        {failed} grading issue{failed === 1 ? "" : "s"}
      </Badge>
    );
  if (pending) return <Badge tone="amber">{pending} awaiting grading</Badge>;
  if (review) return <Badge tone="amber">{review} awaiting review</Badge>;
  if (candidate.grade_status === "needs_attention")
    return <Badge tone="amber">Needs attention</Badge>;
  if (candidate.grade_status === "pending")
    return <Badge tone="amber">Grading pending</Badge>;
  return null;
}
function CandidateTable({ rows, onSelect }) {
  return (
    <Table
      headers={[
        "Candidate",
        "Assessment / set",
        "Status",
        "Response",
        "Score",
        "Started",
        "",
      ]}
    >
      {rows.map((c) => (
        <tr key={c.id}>
          <td>
            <div className="candidate-name">
              <MiniAvatar name={c.name} />
              <div>
                <button className="table-link" onClick={() => onSelect(c)}>
                  {c.name}
                </button>
                <small>
                  {c.roll_number} <span>·</span> {c.course}
                </small>
                {c.email && (
                  <small className="candidate-contact" title={c.email}>
                    {c.email}
                  </small>
                )}
                {c.phone && (
                  <small className="candidate-contact" title={c.phone}>
                    {c.phone}
                  </small>
                )}
              </div>
            </div>
          </td>
          <td>
            <div className="table-cell-stack">
              <b>{c.assessment_title}</b>
              <small>{c.set_name}</small>
            </div>
          </td>
          <td>
            <Badge tone={["auto_submitted", "connection_lost", "terminated"].includes(c.status) ? "rose" : undefined}>
              {statusLabel(c)}
            </Badge>
            {c.violations > 0 && <small className="table-meta flagged">{plural(c.violations, "secure-window exit")}</small>}
          </td>
          <td>
            <div className="table-cell-stack response-cell">
              <ResponseBadge kind={c.answer_mode || "none"} />
              <GradingBadge candidate={c} />
            </div>
          </td>
          <td>
            <div className="score-cell">
              <b>
                {Number(c.score || 0).toFixed(1)}
                <span> / {c.max_score || 0}</span>
              </b>
              <Progress value={c.percentage || 0} />
              {isProvisional(c) && (
                <small className="score-provisional">
                  Provisional subtotal
                </small>
              )}
              {c.aptitude_max ? (
                <small className="score-breakdown stacked">
                  <span>Aptitude {Number(c.aptitude_score || 0).toFixed(1)}/{c.aptitude_max}</span>
                  {c.coding_max ? <span>Coding {Number(c.coding_score || 0).toFixed(1)}/{c.coding_max}</span> : null}
                </small>
              ) : (c.code_score != null || c.written_score != null) && (
                <small className="score-breakdown">
                  Code {Number(c.code_score || 0).toFixed(1)} · Written{" "}
                  {Number(c.written_score || 0).toFixed(1)}
                </small>
              )}
            </div>
          </td>
          <td>
            <span className="date-cell">
              {date(c.started_at)}
              <small>{time(c.started_at)}</small>
            </span>
          </td>
          <td>
            <button
              className="icon-btn"
              aria-label={"View report for " + c.name}
              onClick={() => onSelect(c)}
            >
              <ArrowUpRight size={17} />
            </button>
          </td>
        </tr>
      ))}
    </Table>
  );
}
const SEVERITY_TONES = { high: "rose", medium: "amber", low: "blue", info: "gray" };
function CandidateDetail({ detail, onClose, onUpdated }) {
  const c = detail.candidate;
  const solutions = detail.solutions || [];
  const hasAptitude = Boolean(detail.aptitude);
  const hasCoding = !hasAptitude || Number(c.coding_max || 0) > 0 || (detail.submissions?.length || 0) > 0;
  const [tab, setTab] = useState(hasCoding ? "submissions" : "aptitude");
  const flow = detail.flow;
  const highEvents = (detail.events || []).filter((e) => e.severity === "high").length;
  return (
    <Modal
      wide
      title={c.name}
      description={c.roll_number + " · " + c.course + " · " + c.set_name}
      onClose={onClose}
    >
      <Alert>{detail.error}</Alert>
      <div className="candidate-report-summary">
        <MiniAvatar name={c.name} />
        <div>
          <b>{c.assessment_title}</b>
          <small>
            {date(c.started_at)} at {time(c.started_at)}
          </small>
          {(c.email || c.phone) && <small>{[c.email, c.phone].filter(Boolean).join(" · ")}</small>}
        </div>
        <Badge tone={["auto_submitted", "connection_lost", "terminated"].includes(c.status) ? "rose" : undefined}>
          {statusLabel(c)}
        </Badge>
        <strong>
          {Number(c.score || 0).toFixed(1)}
          <span> / {c.max_score}</span>
        </strong>
      </div>
      <RoundScores candidate={c} flow={flow} solutions={detail.solutions} />
      {flow && (
        <div className="round-summary-strip">
          {flow.rounds.map((r, i) => (
            <span key={r.key} className={`round-pill ${r.status}`}>
              <b>{i + 1}</b>
              {r.title}
              <small>
                {r.status === "completed"
                  ? r.end_reason === "round_submitted"
                    ? "submitted"
                    : r.end_reason === "time_up"
                      ? "time up"
                      : (r.ended_by || r.end_reason || "ended").replaceAll("_", " ")
                  : r.status === "paused"
                    ? "paused · resume approved"
                    : r.status}
              </small>
            </span>
          ))}
          {flow.violations > 0 && (
            <span className="round-pill alert">
              <ShieldCheck size={13} /> {flow.violations} secure-window {flow.violations === 1 ? "exit" : "exits"}
            </span>
          )}
        </div>
      )}
      <div className="candidate-response-summary">
        {hasAptitude && (
          <span>
            Aptitude: <b>{Number(c.aptitude_score || 0).toFixed(2)}</b> / {c.aptitude_max} ·{" "}
            {c.aptitude_correct} correct, {c.aptitude_wrong} wrong
          </span>
        )}
        {hasCoding && (
          <>
            <ResponseBadge kind={c.answer_mode || "none"} />
            <GradingBadge candidate={c} />
            <span>
              Code: <b>{Number(c.code_score ?? c.score ?? 0).toFixed(1)}</b> pts
            </span>
            <span>
              Written: <b>{Number(c.written_score || 0).toFixed(1)}</b> pts
            </span>
          </>
        )}
        {detail.ip_addresses?.length > 0 && (
          <span className="candidate-ips" title="Sign-in, Start, then any other address seen during the test">
            IP <b>{detail.ip_addresses.join(" → ")}</b>
          </span>
        )}
        <Button variant="secondary" icon={RefreshCw} onClick={onUpdated}>
          Refresh report
        </Button>
      </div>
      {isProvisional(c) && (
        <div className="info-note">
          <Clock3 size={18} />
          This is a provisional subtotal. Pending, failed, or unreviewed written
          answers are not a final zero. Review their grading status before
          comparing final results.
        </div>
      )}
      <CandidateOperations detail={detail} onUpdated={onUpdated} />
      <div className="tabs report-tabs">
        {hasAptitude && (
          <button className={tab === "aptitude" ? "active" : ""} onClick={() => setTab("aptitude")}>
            Aptitude answers <span>{detail.aptitude.answered}/{detail.aptitude.questions.length || c.aptitude_questions || 0}</span>
          </button>
        )}
        {hasCoding && (
          <button
            className={tab === "submissions" ? "active" : ""}
            onClick={() => setTab("submissions")}
          >
            {solutions.length ? (
              <>
                Latest solutions{" "}
                <span>
                  {solutions.filter((s) => s.submission).length}/{solutions.length}
                </span>
              </>
            ) : (
              <>
                Submitted solutions <span>{detail.submissions?.length || 0}</span>
              </>
            )}
          </button>
        )}
        <button
          className={tab === "events" ? "active" : ""}
          onClick={() => setTab("events")}
        >
          Integrity signals <span>{detail.events?.length || 0}</span>
        </button>
      </div>
      {tab === "aptitude" && hasAptitude ? (
        <AptitudeReview review={detail.aptitude} assessmentId={detail.assessment?.id} onUpdated={onUpdated} />
      ) : tab === "submissions" ? (
        <div className="submissions-list">
          {solutions.length ? (
            <>
              <p className="latest-solutions-note">
                <ShieldCheck size={15} />
                {detail.assessment?.allow_written
                  ? "One card per problem with the candidate's latest code and latest written approach. Both are evaluated and the problem counts the higher. A new submission replaced only the earlier one of the same kind."
                  : "One card per problem: the candidate's latest submission, the only one that counts. Submitting again replaced any earlier one."}
              </p>
              {solutions.map((solution, i) => (
                <LatestSolution
                  key={solution.problem_id}
                  index={i}
                  solution={solution}
                  allowWritten={Boolean(detail.assessment?.allow_written)}
                  candidate={c}
                  problem={detail.problems?.find((p) => p.id === solution.problem_id)}
                  onUpdated={onUpdated}
                />
              ))}
            </>
          ) : !detail.submissions?.length ? (
            <Empty icon={FileCode2} title="No submissions yet">
              Saved drafts do not count toward the score.
            </Empty>
          ) : (
            detail.submissions.map((s) => (
              <SubmissionDetail
                key={s.id}
                submission={s}
                candidate={c}
                problem={detail.problems?.find((p) => p.id === s.problem_id)}
                onUpdated={onUpdated}
              />
            ))
          )}
        </div>
      ) : (
        <div>
          <div className="info-note">
            <Flag size={17} />
            Integrity signals are contextual evidence, not proof of misconduct.
            {highEvents > 0 && ` ${highEvents} high-severity ${highEvents === 1 ? "signal" : "signals"} recorded.`}
          </div>
          {!detail.events?.length ? (
            <Empty icon={ShieldCheck} title="No integrity signals recorded">
              Only signals received from the candidate browser appear here.
            </Empty>
          ) : (
            detail.events.map((e, i) => (
              <div className={`event-row ${e.severity || ""}`} key={e.id || i}>
                <Flag size={15} />
                <b>{e.kind?.replaceAll("_", " ")}</b>
                {e.severity && e.severity !== "info" && <Badge tone={SEVERITY_TONES[e.severity]}>{e.severity}</Badge>}
                <span>
                  {typeof e.detail === "string"
                    ? e.detail
                    : JSON.stringify(e.detail)}
                </span>
                <small>{time(e.created_at)}</small>
              </div>
            ))
          )}
        </div>
      )}
    </Modal>
  );
}
const OPTION_LETTERS = ["A", "B", "C", "D"];
// 42 s, 1 m 05 s (question timer values).
const spent = (seconds) => {
  const s = Math.round(Number(seconds) || 0);
  return s >= 60 ? `${Math.floor(s / 60)} m ${String(s % 60).padStart(2, "0")} s` : `${s} s`;
};
const TIME_FLAGS = { fast: "Much faster than usual", away: "Away, then correct" };

function AptitudeReview({ review, assessmentId, onUpdated }) {
  const [editing, setEditing] = useState(null),
    [action, setAction] = useState("set_answer"),
    [answer, setAnswer] = useState(0),
    [reason, setReason] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [filter, setFilter] = useState("all");
  const sections = Object.entries(review.sections || {});
  const timing = review.timing?.recorded ? review.timing : null;
  const flagged = review.questions.filter((q) => q.flags?.length).length;
  const shown = review.questions.filter((q) =>
    filter === "wrong"
      ? q.chosen_index !== null && !q.is_correct
      : filter === "unanswered"
        ? q.chosen_index === null
        : filter === "flagged"
          ? q.flags?.length
          : true,
  );
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(`/admin/assessments/${assessmentId}/aptitude-key/${editing.id}`, {
        method: "PUT",
        body: { action, correct_index: action === "set_answer" ? Number(answer) : null, reason: reason.trim() },
      });
      setEditing(null);
      setReason("");
      await onUpdated?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="aptitude-review">
      <div className="aptitude-review-head">
        <div className="aptitude-score">
          <b>{Number(review.score || 0).toFixed(2)}</b>
          <span>/ {review.max}</span>
          <small>
            {review.correct} correct · {review.wrong} wrong · {review.unanswered} unanswered
            {review.negative_marking ? ` · −${review.negative_marking} × marks per wrong answer` : ""}
          </small>
        </div>
        <div className="section-bars">
          {sections.map(([name, s]) => (
            <div key={name}>
              <span>{name}</span>
              <Progress value={s.max ? (Math.max(0, s.score) / s.max) * 100 : 0} />
              <small>
                {s.correct}/{s.total} · {s.score}/{s.max}
              </small>
            </div>
          ))}
        </div>
      </div>
      {timing && (
        <div className={`aptitude-timing ${timing.mismatch ? "mismatch" : ""}`}>
          <Clock3 size={15} />
          <span>
            On questions <b>{spent(timing.seconds)}</b>
          </span>
          <span>
            Away from the test <b>{spent(timing.away_seconds)}</b>
          </span>
          {timing.round_seconds !== null && (
            <span>
              Round time <b>{spent(timing.round_seconds)}</b>
            </span>
          )}
          {flagged > 0 && (
            <span className="timing-flagged">
              <Flag size={13} /> {flagged} flagged {flagged === 1 ? "answer" : "answers"}
            </span>
          )}
          {timing.mismatch && (
            <em>
              <AlertTriangle size={13} /> These times exceed the round time on the server clock; treat them as unreliable.
            </em>
          )}
        </div>
      )}
      <div className="tabs compact-tabs">
        {[
          ["all", "All questions"],
          ["wrong", "Wrong"],
          ["unanswered", "Unanswered"],
          ...(flagged ? [["flagged", `Flagged (${flagged})`]] : []),
        ].map(([key, label]) => (
          <button key={key} className={filter === key ? "active" : ""} onClick={() => setFilter(key)}>
            {label}
          </button>
        ))}
      </div>
      {!review.questions.length && (
        <Empty icon={Brain} title="The aptitude round was not started">
          No paper was generated for this candidate.
        </Empty>
      )}
      {shown.map((q) => {
        const awarded =
          q.override?.action === "exclude"
            ? "Excluded"
            : q.override?.action === "bonus"
              ? `Bonus +${q.marks}`
              : q.chosen_index === null
                ? "Not answered"
                : q.is_correct
                  ? `+${q.marks}`
                  : review.negative_marking
                    ? `−${Math.round(review.negative_marking * q.marks * 100) / 100}`
                    : "0";
        const shownAs = q.chosen_index === null ? null : q.display_order.indexOf(q.chosen_index);
        return (
          <details className={`aptitude-item ${q.chosen_index === null ? "unanswered" : q.is_correct ? "right" : "wrong"}`} key={q.id}>
            <summary>
              <span className="aptitude-number">Q{q.number}</span>
              <b>{q.prompt.replace(/[*_`#>|]/g, "").slice(0, 120)}</b>
              <Badge tone={q.chosen_index === null ? "gray" : q.is_correct ? "green" : "rose"}>{awarded}</Badge>
              {q.override && <Badge tone="amber">key corrected</Badge>}
              {(q.flags || []).map((flag) => (
                <Badge tone="amber" key={flag}>
                  {TIME_FLAGS[flag] || flag}
                </Badge>
              ))}
              {timing && <span className="aptitude-time">{spent(q.seconds)}</span>}
              <small>{q.section}</small>
            </summary>
            <div className="aptitude-item-body">
              <div className="aptitude-prompt markdown" dangerouslySetInnerHTML={markdownHtml(q.prompt)} />
              {q.has_image && <p className="form-note">This question includes a figure (shown to the candidate).</p>}
              <ol className="review-options">
                {q.options.map((text, index) => (
                  <li key={index} className={`${index === q.correct_index ? "correct" : ""} ${index === q.chosen_index ? "chosen" : ""}`}>
                    <b>{OPTION_LETTERS[index]}</b>
                    <span>{text}</span>
                    {index === q.chosen_index && <em>Candidate’s answer</em>}
                    {index === q.correct_index && <em className="key">Answer key</em>}
                  </li>
                ))}
              </ol>
              <small className="form-note">
                {shownAs === null ? "Not answered" : `Shown to this candidate as option ${OPTION_LETTERS[shownAs]}`} · changed {q.changes}{" "}
                {q.changes === 1 ? "time" : "times"}
                {q.marked ? " · marked for review" : ""}
              </small>
              {timing && (
                <small className="form-note aptitude-time-note">
                  On screen {spent(q.seconds)} · away {spent(q.away_seconds)} · opened {q.visits} {q.visits === 1 ? "time" : "times"}
                  {q.median_seconds !== null && q.median_seconds !== undefined ? ` · everyone's median ${spent(q.median_seconds)}` : ""}
                </small>
              )}
              {q.explanation && <p className="aptitude-explanation">{q.explanation}</p>}
              {q.override && <p className="form-note">Correction: {q.override.reason}</p>}
              {editing?.id === q.id ? (
                <form className="key-form" onSubmit={save}>
                  <div className="form-grid">
                    <Field label="Correction (applies to every candidate)">
                      <select value={action} onChange={(e) => setAction(e.target.value)}>
                        <option value="set_answer">Change the correct option</option>
                        <option value="bonus">Award marks to everyone</option>
                        <option value="exclude">Exclude from scoring</option>
                        <option value="reset">Restore the original key</option>
                      </select>
                    </Field>
                    {action === "set_answer" && (
                      <Field label="Correct option">
                        <select value={answer} onChange={(e) => setAnswer(e.target.value)}>
                          {q.options.map((text, index) => (
                            <option key={index} value={index}>
                              {OPTION_LETTERS[index]} · {text.slice(0, 60)}
                            </option>
                          ))}
                        </select>
                      </Field>
                    )}
                  </div>
                  <Field label="Reason (audited)">
                    <input required minLength={5} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Two options are equally valid" />
                  </Field>
                  <Alert>{error}</Alert>
                  <div className="modal-actions">
                    <Button type="button" variant="secondary" onClick={() => setEditing(null)}>
                      Cancel
                    </Button>
                    <Button type="submit" icon={Check} busy={busy} disabled={reason.trim().length < 5}>
                      Apply correction
                    </Button>
                  </div>
                </form>
              ) : (
                <Button
                  variant="ghost"
                  onClick={() => {
                    setEditing(q);
                    setAction("set_answer");
                    setAnswer(q.correct_index);
                    setError("");
                  }}
                >
                  Correct the answer key…
                </Button>
              )}
            </div>
          </details>
        );
      })}
    </div>
  );
}
// What each round contributed to the total, for assessments with more than one round.
function RoundScores({ candidate: c, flow, solutions = [] }) {
  const rounds = (flow?.rounds || []).filter((r) => r.key === "aptitude" || r.key === "coding");
  if (rounds.length < 2) return null;
  const provisional = isProvisional(c);
  const submitted = solutions.filter((s) => s.submission).length;
  const cards = rounds.map((r, i) => {
    const aptitude = r.key === "aptitude";
    const score = Number((aptitude ? c.aptitude_score : c.coding_score) || 0);
    const max = Number((aptitude ? c.aptitude_max : c.coding_max) || 0);
    const unanswered = Math.max(0, Number(c.aptitude_questions || 0) - Number(c.aptitude_answered || 0));
    return {
      key: r.key,
      label: `Round ${i + 1} · ${r.title}`,
      value: score.toFixed(aptitude ? 2 : 1),
      score,
      max,
      detail: aptitude
        ? `${c.aptitude_correct || 0} correct · ${c.aptitude_wrong || 0} wrong · ${unanswered} not answered`
        : `${submitted} of ${solutions.length} problems submitted` +
          (Number(c.written_score || 0) > 0 ? ` · code ${Number(c.code_score || 0).toFixed(1)}, written ${Number(c.written_score || 0).toFixed(1)}` : "") +
          (provisional ? " · provisional" : ""),
    };
  });
  return (
    <div className="round-scores">
      {cards.map((card) => (
        <div className={`round-score ${card.key}`} key={card.key}>
          <small>{card.label}</small>
          <b>
            {card.value}
            <span> / {card.max}</span>
          </b>
          <Progress value={card.max ? (card.score / card.max) * 100 : 0} />
          <span>{card.detail}</span>
        </div>
      ))}
      <div className="round-score total">
        <small>Total</small>
        <b>
          {Number(c.score || 0).toFixed(1)}
          <span> / {c.max_score}</span>
        </b>
        <Progress value={c.percentage || 0} />
        <span>
          {Number(c.percentage || 0).toFixed(1)}%{provisional ? " · provisional" : ""}
        </span>
      </div>
    </div>
  );
}

// Where one evaluated answer stands: its badge tone and label.
const answerBadge = (state, s) => {
  const result = s?.result;
  return state === "scored"
    ? s?.kind === "written"
      ? ["green", "Human reviewed"]
      : [result?.verdict === "ACCEPTED" ? "green" : "amber", `${result?.passed ?? 0}/${result?.total ?? 0} tests passed`]
    : state === "review"
      ? ["amber", "AI graded · review needed"]
      : state === "pending"
        ? ["amber", s?.status === "awaiting_finish" ? "Graded after the test" : "Evaluating"]
        : state === "failed"
          ? ["rose", "Evaluation failed"]
          : ["gray", "Not submitted"];
};

// One assigned problem. When written approaches are allowed, its latest code and
// its latest written approach are both evaluated (one row each) and the problem
// counts the higher; otherwise the card shows its latest submission.
function LatestSolution({ index, solution, candidate, problem, onUpdated, allowWritten }) {
  const s = solution.submission;
  const written = s?.kind === "written";
  const split = Boolean(allowWritten) && ("code" in solution || "written" in solution);
  const both = Boolean(solution.code && solution.written);
  const states = [solution.code, solution.written].filter(Boolean).map((part) => part.state);
  const waiting = split ? states.length > 0 && states.every((state) => state === "pending") : solution.state === "pending";
  const provisional = split ? states.some((state) => state === "pending" || state === "review") : solution.state === "review";
  const [tone, label] = answerBadge(solution.state, s);
  const drafts = (solution.draft_languages || []).map((l) => (l === "written" ? "written" : langNames[l] || l));
  return (
    <section className={`latest-solution ${solution.state}`}>
      <header className="latest-solution-head">
        <span className="latest-solution-index">{String(index + 1).padStart(2, "0")}</span>
        <div className="latest-solution-title">
          <b>{problem?.title || solution.problem_id}</b>
          <small>
            {both
              ? "Latest code and latest written approach · both evaluated"
              : s
                ? `Latest submission · ${written ? "Written approach" : langNames[s.language] || s.language} · ${date(s.created_at)}, ${time(s.created_at)}`
                : drafts.length
                  ? `No submission · draft saved (${drafts.join(", ")}), not scored`
                  : "No submission"}
          </small>
        </div>
        {!split && <Badge tone={tone}>{label}</Badge>}
        <div className="latest-solution-score">
          <b>
            {waiting ? "—" : Number(solution.earned || 0).toFixed(1)}
            <span> / {solution.points}</span>
          </b>
          <small>
            {waiting
              ? "pts · pending"
              : solution.state === "none"
                ? "pts"
                : `pts · ${Number(solution.score || 0).toFixed(0)}%${both ? " · higher of code and written" : ""}${provisional ? " · provisional" : ""}`}
          </small>
        </div>
      </header>
      {split ? (
        ["code", "written"].map((kind) => (
          <SolutionAnswer
            key={kind}
            kind={kind}
            answer={solution[kind]}
            saved={solution.saved_work}
            points={solution.points}
            candidate={candidate}
            problem={problem}
            onUpdated={onUpdated}
          />
        ))
      ) : (
        <SolutionAnswer
          bare
          kind={written ? "written" : "code"}
          answer={s ? solution : null}
          saved={s ? null : solution.saved_work}
          points={solution.points}
          candidate={candidate}
          problem={problem}
          onUpdated={onUpdated}
        />
      )}
    </section>
  );
}

// One evaluated answer of a problem, its code or its written approach, with its
// own status, marks and actions. ``bare`` leaves out the row heading.
function SolutionAnswer({ kind, answer, saved, points, candidate, problem, onUpdated, bare = false }) {
  const s = answer?.submission;
  const state = answer?.state || "none";
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [success, setSuccess] = useState("");
  const [tone, label] = answerBadge(state, s);
  const rerun = async () => {
    setBusy(true);
    setError("");
    setSuccess("");
    try {
      await api(`/admin/submissions/${s.id}/retry`, { method: "POST" });
      setSuccess("Evaluation queued again. Refresh the report to see the result.");
      await onUpdated?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const body = (
    <>
      {state === "failed" && s && kind === "code" && (
        <div className="latest-solution-alert">
          <AlertTriangle size={17} />
          <span>
            The evaluation service could not finish this submission, so it is not a wrong answer. Run it again once the sandbox is healthy.
            {s.diagnostic && <code>{s.diagnostic}</code>}
          </span>
          <Button variant="secondary" icon={RefreshCw} busy={busy} onClick={rerun}>
            Run evaluation again
          </Button>
        </div>
      )}
      <Alert>{error}</Alert>
      <Alert success>{success}</Alert>
      {s && <SubmissionDetail submission={s} candidate={candidate} problem={problem} onUpdated={onUpdated} latest />}
      {!s && <SavedWork kind={kind} saved={saved} />}
    </>
  );
  if (bare) return body;
  return (
    <div className={`latest-solution-answer ${state}`}>
      <div className="latest-solution-answer-head">
        <span className="latest-solution-kind">
          {kind === "written" ? <FileText size={16} /> : <FileCode2 size={16} />}
          <b>{kind === "written" ? "Written approach" : "Code"}</b>
          <small>
            {s
              ? `${kind === "code" ? `${langNames[s.language] || s.language} · ` : ""}${date(s.created_at)}, ${time(s.created_at)}`
              : "Not submitted"}
          </small>
        </span>
        <Badge tone={tone}>{label}</Badge>
        <span className="latest-solution-answer-score">
          {state === "pending" ? "—" : Number(answer?.earned || 0).toFixed(1)}
          <small> / {points}</small>
        </span>
      </div>
      {body}
    </div>
  );
}

// A run's result as [badge tone, text]. A run checks the examples only and never counts.
const runResult = (run) => {
  if (["queued", "running"].includes(run.status)) return ["purple", "Run still evaluating"];
  if (run.status !== "completed" || run.verdict === "INTERNAL_ERROR") return ["rose", "Run could not be evaluated"];
  const examples = `examples ${run.passed ?? 0} / ${run.total ?? 0} passed`;
  if (!run.verdict || run.verdict === "ACCEPTED" || run.verdict === "WRONG_ANSWER")
    return [run.verdict === "ACCEPTED" ? "green" : "amber", examples[0].toUpperCase() + examples.slice(1)];
  const verdict = run.verdict.replaceAll("_", " ").toLowerCase();
  return ["rose", `${verdict[0].toUpperCase() + verdict.slice(1)} · ${examples}`];
};

// Work the candidate saved but never submitted (only where this kind of answer has no
// submission): each language's saved code with how it relates to the problem's last run,
// the code at that run when it differs, or a saved written approach. Never marked.
function SavedWork({ kind, saved }) {
  if (!saved) return null;
  const code = kind === "code" ? saved.code || [] : [];
  const run = kind === "code" ? saved.last_run : null;
  const written = kind === "written" ? saved.written : null;
  const runShown = run && !run.matches_saved;
  if (!code.length && !runShown && !written) return null;
  const at = (value) => `${date(value)}, ${time(value)}`;
  const lang = (value) => langNames[value] || value;
  const starter = (entry) => (entry.starter ? " It is still the problem's starter code." : "");
  return (
    <div className="saved-work">
      <p className="saved-work-note">
        <AlertTriangle size={15} />
        <span>
          <b>Not submitted · not marked.</b> {kind === "written" ? "The written approach" : "The code"} the candidate saved,
          shown for review only.
        </span>
      </p>
      {code.map((entry, i) => {
        const [tone, label] =
          entry.run === "not_run"
            ? ["gray", "Not run"]
            : entry.run === "ran"
              ? runResult(run)
              : entry.run === "edited"
                ? ["amber", "Edited after the last run"]
                : entry.run === "differs"
                  ? ["gray", "Differs from the last run"]
                  : ["gray", `Last run in ${lang(run.language)}`];
        const detail =
          entry.run === "not_run"
            ? "This problem's code was never run."
            : entry.run === "ran"
              ? `This exact code was last run on ${at(run.ran_at)}: ${runResult(run)[1].toLowerCase()} (example tests only).`
              : entry.run === "edited"
                ? `Changed after the last run on ${at(run.ran_at)}; the code at that run is shown below.`
                : entry.run === "differs"
                  ? `Different from the code at the last run on ${at(run.ran_at)}, shown below.`
                  : `The problem was last run in ${lang(run.language)} on ${at(run.ran_at)}.`;
        return (
          <details className="submission-detail saved-work-detail" key={entry.language}>
            <summary>
              <FileCode2 size={17} />
              <b>{i === 0 ? "Latest saved code" : "Saved code"}</b>
              <span>
                {lang(entry.language)} · saved {at(entry.saved_at)}
              </span>
              <Badge tone={tone}>{label}</Badge>
            </summary>
            <div>
              <p className="muted">
                {detail}
                {starter(entry)}
              </p>
              <pre>{entry.code}</pre>
            </div>
          </details>
        );
      })}
      {runShown && (
        <details className="submission-detail saved-work-detail">
          <summary>
            <FileCode2 size={17} />
            <b>Code at last run</b>
            <span>
              {lang(run.language)} · ran {at(run.ran_at)}
            </span>
            <Badge tone={runResult(run)[0]}>{runResult(run)[1]}</Badge>
          </summary>
          <div>
            <p className="muted">
              Run checks the example tests only; it never counts.{starter(run)}
            </p>
            <pre>{run.code}</pre>
          </div>
        </details>
      )}
      {written && (
        <details className="submission-detail saved-work-detail">
          <summary>
            <FileText size={17} />
            <b>Saved written approach</b>
            <span>saved {at(written.saved_at)}</span>
            <Badge tone="gray">Not submitted</Badge>
          </summary>
          <div>
            <pre className="written-response-text">{written.text}</pre>
          </div>
        </details>
      )}
    </div>
  );
}

function SubmissionDetail({ submission: s, candidate, problem, onUpdated, latest = false }) {
  const written = s.kind === "written";
  const selectedAnswer = candidate.answer_modes?.[s.problem_id];
  const selected = written
    ? (s.is_selected ??
      (selectedAnswer
        ? selectedAnswer.kind === "written" &&
          selectedAnswer.submission_id === s.id
        : null))
    : s.mode === "submit" &&
      (selectedAnswer && typeof selectedAnswer === "object" && "code" in selectedAnswer
        ? Boolean(s.is_selected)
        : !selectedAnswer || selectedAnswer.kind === "code");
  const grade = s.result;
  return (
    <details
      className={
        "submission-detail" + (written ? " written-submission-detail" : "")
      }
    >
      <summary>
        {written ? <FileText size={17} /> : <FileCode2 size={17} />}
        <b>
          {latest
            ? written
              ? "Written answer & grading"
              : "Submitted code & test results"
            : problem?.title || s.problem_id}
        </b>
        <span>
          {written
            ? "Written approach"
            : latest
              ? langNames[s.language] || s.language
              : (langNames[s.language] || s.language) + " · " + s.mode}
        </span>
        <Badge
          tone={
            written
              ? s.status === "failed" || s.status === "blocked_config"
                ? "rose"
                : grade?.manual_review
                  ? "green"
                  : "amber"
              : grade?.verdict === "ACCEPTED"
                ? "green"
                : s.status === "completed"
                  ? "amber"
                  : "purple"
          }
        >
          {written
            ? grade?.manual_review
              ? "Human reviewed"
              : s.status === "completed"
                ? "AI grade · review needed"
                : s.status?.replaceAll("_", " ")
            : grade?.verdict?.replaceAll("_", " ") || s.status}
        </Badge>
        {!latest && s.mode !== "run" && selected != null && (
          <Badge tone={selected ? "blue" : "gray"}>
            {selected
              ? written
                ? "Selected response"
                : "Active code mode"
              : "Superseded"}
          </Badge>
        )}
        {!latest && <small>{time(s.created_at)}</small>}
      </summary>
      <div>
        {problem && (
          <details className="frozen-problem-context">
            <summary>Published problem & evaluation context</summary>
            <div className="problem-detail">
              <h4>
                {problem.title} · {problem.points} points
              </h4>
              <pre>{problem.statement}</pre>
              {problem.examples?.map((example, i) => (
                <pre key={i}>
                  Input:{" "}
                  {typeof example.input === "string"
                    ? example.input
                    : JSON.stringify(example.input)}
                  {"\n"}Output: {JSON.stringify(example.output)}
                </pre>
              ))}
              {written && problem.written_guidance && (
                <>
                  <h4>Private written evaluation guidance</h4>
                  <pre>{problem.written_guidance}</pre>
                </>
              )}
            </div>
          </details>
        )}
        {written ? (
          <>
            <p className="muted">
              Written reasoning is assessed against the fixed rubric after the
              test ends; it is not executed against test cases.
            </p>
            <h4>Candidate's written solution</h4>
            <pre className="written-response-text">{s.code}</pre>
            <WrittenGrade submission={s} />
            <WrittenReview
              submission={s}
              candidate={candidate}
              selected={selected}
              onUpdated={onUpdated}
            />
          </>
        ) : (
          <>
            <p className="muted">
              {grade
                ? grade.passed +
                  " / " +
                  grade.total +
                  " tests passed · " +
                  grade.score +
                  "% · " +
                  Number(grade.time_ms || 0).toFixed(1) +
                  " ms"
                : s.error || "Evaluation pending."}
            </p>
            <pre>{s.code}</pre>
            {grade?.compile_output && <pre>{grade.compile_output}</pre>}
          </>
        )}
      </div>
    </details>
  );
}
function WrittenGrade({ submission }) {
  const result = submission.result;
  if (!result)
    return (
      <div className="info-note">
        <Clock3 size={17} />
        <span>
          {submission.error ||
            (submission.status === "awaiting_finish"
              ? "Saved for evaluation after this test ends."
              : "AI evaluation pending. No final score is available yet.")}
          {submission.diagnostic && (
            <small className="grading-diagnostic">
              Administrator detail: <code>{submission.diagnostic}</code>
            </small>
          )}
        </span>
      </div>
    );
  const review = result.manual_review;
  return (
    <section className="written-grade">
      <div className="written-grade-heading">
        <div>
          <h4>
            {result.score == null
              ? "Manual evaluation"
              : "AI evaluation · " + (review ? "reviewed" : "provisional")}
          </h4>
          {result.score != null && (
            <p className="form-note">
              {result.model || "Configured AI model"} · Rubric{" "}
              {result.rubric_version || "—"}
            </p>
          )}
        </div>
        <strong>
          {result.score == null ? (
            "No AI grade"
          ) : (
            <>
              {Number(result.score).toFixed(1)}
              <span> / 100</span>
            </>
          )}
        </strong>
      </div>
      <p>{result.summary || "No grading rationale was provided."}</p>
      {result.criteria?.length > 0 && (
        <Table headers={["Criterion", "AI points", "Reasoning & evidence"]}>
          {result.criteria.map((criterion) => (
            <tr key={criterion.id || criterion.label}>
              <td>
                <b>{criterion.label || criterion.id?.replaceAll("_", " ")}</b>
              </td>
              <td>
                {criterion.score} / {criterion.max_score}
              </td>
              <td>
                <p>{criterion.feedback}</p>
                <small className="rubric-evidence">{criterion.evidence}</small>
              </td>
            </tr>
          ))}
        </Table>
      )}
      {result.caps_applied?.length > 0 && (
        <div className="written-grade-flags">
          <h4>Strict scoring caps</h4>
          <p className="form-note">
            The final AI percentage can be lower than the criterion total when a
            mandatory cap applies.
          </p>
          <ul>
            {result.caps_applied.map((cap, i) => (
              <li key={cap.id || i}>
                {cap.reason} · Maximum {cap.cap}/100
              </li>
            ))}
          </ul>
        </div>
      )}
      {result.flags?.length > 0 && (
        <div className="written-grade-flags">
          <h4>Review flags</h4>
          <ul>
            {result.flags.map((flag, i) => (
              <li key={i}>{flag}</li>
            ))}
          </ul>
        </div>
      )}
      {review && (
        <div className="written-human-review">
          <Badge tone="green">Audited human grade</Badge>
          <strong>{Number(review.score).toFixed(1)} / 100</strong>
          <p>{review.reason}</p>
          <small>
            Reviewed {date(review.reviewed_at)} at {time(review.reviewed_at)}
            {review.reviewer_id ? " · Administrator " + review.reviewer_id : ""}
            .
            {result.score != null
              ? " Original AI marks and rationale are retained above."
              : " No AI grade was available; this response was graded manually."}
          </small>
        </div>
      )}
      {result.manual_reviews?.length > 1 && (
        <details className="written-review-history">
          <summary>
            Human grade history ({result.manual_reviews.length})
          </summary>
          {result.manual_reviews.map((item, i) => (
            <div key={i}>
              <b>{Number(item.score).toFixed(1)} / 100</b>
              <p>{item.reason}</p>
              <small>
                {date(item.reviewed_at)} at {time(item.reviewed_at)} ·
                Administrator {item.reviewer_id}
              </small>
            </div>
          ))}
        </details>
      )}
    </section>
  );
}
function WrittenReview({ submission: s, candidate, selected, onUpdated }) {
  const review = s.result?.manual_review;
  const [open, setOpen] = useState(false),
    [score, setScore] = useState(review?.score ?? s.result?.score ?? ""),
    [reason, setReason] = useState(""),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [success, setSuccess] = useState("");
  const terminal = candidate.status !== "in_progress";
  const failed = ["failed", "blocked_config"].includes(s.status);
  const actionable =
    terminal &&
    selected === true &&
    [
      "awaiting_finish",
      "queued",
      "running",
      "completed",
      "failed",
      "blocked_config",
    ].includes(s.status);
  const retry = async () => {
    setBusy("retry");
    setError("");
    setSuccess("");
    try {
      await api("/admin/submissions/" + s.id + "/retry", { method: "POST" });
      setSuccess(
        "Evaluation requeued. Refresh the report to see its progress.",
      );
      await onUpdated?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  const save = async (e) => {
    e.preventDefault();
    if (!reason.trim() || score === "" || !Number.isFinite(Number(score)))
      return;
    setBusy("review");
    setError("");
    setSuccess("");
    try {
      await api("/admin/submissions/" + s.id + "/written-review", {
        method: "PUT",
        body: { score: Number(score), reason: reason.trim() },
      });
      setSuccess(
        "Human grade saved with an audit record. The original AI evaluation is retained.",
      );
      setReason("");
      setOpen(false);
      await onUpdated?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  return (
    <div className="written-review-controls">
      <Alert>{error}</Alert>
      <Alert success>{success}</Alert>
      {actionable && (
        <div className="written-review-actions">
          <Button
            variant="secondary"
            icon={ShieldCheck}
            disabled={!!busy}
            onClick={() => setOpen((x) => !x)}
          >
            {open
              ? "Cancel grade review"
              : review
                ? "Update human grade"
                : failed
                  ? "Grade manually"
                  : "Review & approve grade"}
          </Button>
          {failed && !review && (
            <Button
              variant="secondary"
              icon={RefreshCw}
              busy={busy === "retry"}
              disabled={!!busy}
              onClick={retry}
            >
              Retry AI evaluation
            </Button>
          )}
        </div>
      )}
      {!terminal && (
        <p className="form-note">
          Grading and human review begin after this candidate's test ends.
        </p>
      )}
      {selected === false && (
        <p className="form-note">
          This response was superseded and does not count toward the current
          score.
        </p>
      )}
      {open && actionable && (
        <form onSubmit={save} className="written-review-form">
          <div className="info-note">
            <ShieldCheck size={18} />
            <span>
              Review the problem and response before approving or changing the
              grade. Enter a percentage from 0 to 100; the assessment's problem
              weight is applied automatically. This records a human grade and
              reason while preserving the original AI evaluation.
            </span>
          </div>
          <Field label="Final human grade (out of 100)">
            <input
              type="number"
              min={0}
              max={100}
              step="0.1"
              required
              value={score}
              onChange={(e) => setScore(e.target.value)}
            />
          </Field>
          <Field label="Required review reason">
            <textarea
              rows={3}
              required
              minLength={5}
              maxLength={4000}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Record the evidence supporting this grade, including any correction to the AI assessment."
            />
          </Field>
          <Button
            type="submit"
            icon={Check}
            busy={busy === "review"}
            disabled={!!busy || reason.trim().length < 5}
          >
            Save audited human grade
          </Button>
        </form>
      )}
    </div>
  );
}

function CandidateOperations({ detail, onUpdated }) {
  const c = detail.candidate;
  const [open, setOpen] = useState(false),
    [decision, setDecision] = useState(c.review_decision || "pending"),
    [note, setNote] = useState(c.review_note || ""),
    [pin, setPin] = useState(""),
    [minutes, setMinutes] = useState(15),
    [reason, setReason] = useState(""),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [success, setSuccess] = useState("");
  useEffect(() => {
    setDecision(c.review_decision || "pending");
    setNote(c.review_note || "");
  }, [c.id, c.review_decision, c.review_note]);
  const act = async (action, body, message, method = "POST") => {
    setBusy(action);
    setError("");
    setSuccess("");
    try {
      await api(`/admin/candidates/${c.id}/${action}`, { method, body });
      if (action === "reset-pin") setPin("");
      setSuccess(message);
      await onUpdated?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  const finished = ["completed", "expired", "auto_submitted", "connection_lost", "terminated"].includes(c.status);
  const multiRound = Boolean(detail.flow);
  const canExtend =
    detail.assessment?.status === "published" && c.status !== "completed" && !(multiRound && finished) && c.status !== "ready";
  const canReopen = detail.assessment?.status === "published" && finished;
  const [extra, setExtra] = useState(5),
    [reopenReason, setReopenReason] = useState(""),
    [resetViolations, setResetViolations] = useState(false);
  return (
    <div className="candidate-operations">
      <div className="panel-title">
        <div>
          <h3>Hiring review & candidate support</h3>
          <p>
            Review decision: {c.review_decision || "pending"} · Deadline{" "}
            {date(c.deadline)} at {time(c.deadline)}
          </p>
        </div>
        <Button variant="secondary" onClick={() => setOpen((x) => !x)}>
          {open ? "Hide controls" : "Manage candidate"}
        </Button>
      </div>
      {open && (
        <>
          <Alert>{error}</Alert>
          <Alert success>{success}</Alert>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              act("review", { decision, note }, "Hiring review saved.", "PUT");
            }}
          >
            <div className="form-grid">
              <Field label="Hiring decision">
                <select
                  value={decision}
                  onChange={(e) => setDecision(e.target.value)}
                >
                  <option value="pending">Pending review</option>
                  <option value="shortlisted">Shortlisted</option>
                  <option value="rejected">Rejected</option>
                </select>
              </Field>
              <Field label="Private review note">
                <textarea
                  rows={2}
                  maxLength={4000}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="Record your evaluation and interview follow-up."
                />
              </Field>
            </div>
            <Button
              type="submit"
              variant="secondary"
              disabled={!!busy}
              busy={busy === "review"}
              icon={Check}
            >
              Save hiring review
            </Button>
          </form>
          <div className="form-grid">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                act(
                  "extend",
                  { minutes: Number(minutes), reason },
                  "The candidate deadline was updated.",
                );
              }}
            >
              <h3>Extend assessment time</h3>
              <p className="form-note">
                Extensions are capped at the assessment closing time and add
                time to the current round. Use Reopen below for a candidate
                whose attempt has already ended.
              </p>
              <Field label="Additional minutes">
                <input
                  type="number"
                  min={1}
                  max={240}
                  required
                  value={minutes}
                  onChange={(e) => setMinutes(e.target.value)}
                  disabled={!canExtend}
                />
              </Field>
              <Field label="Reason for extension">
                <textarea
                  rows={2}
                  minLength={5}
                  maxLength={500}
                  required
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  disabled={!canExtend}
                  placeholder="e.g. Verified network interruption"
                />
              </Field>
              <Button
                type="submit"
                variant="secondary"
                icon={Clock3}
                disabled={!!busy || !canExtend}
                busy={busy === "extend"}
              >
                Grant time extension
              </Button>
            </form>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                act(
                  "reset-pin",
                  { pin },
                  "Access PIN reset. Existing candidate sessions were signed out; share the new PIN privately so the candidate can resume.",
                );
              }}
            >
              <h3>Recover candidate access</h3>
              <p className="form-note">
                Set a new private PIN after verifying the candidate’s identity.
                This signs out their active sessions and retains their set,
                deadline, code and scores.
              </p>
              <Field label="New access PIN">
                <input
                  type="password"
                  required
                  minLength={6}
                  maxLength={128}
                  autoComplete="new-password"
                  value={pin}
                  onChange={(e) => setPin(e.target.value)}
                  placeholder="At least 6 characters"
                />
              </Field>
              <Button
                type="submit"
                variant="secondary"
                icon={ShieldCheck}
                disabled={!!busy}
                busy={busy === "reset-pin"}
              >
                Reset access PIN
              </Button>
            </form>
          </div>
          {canReopen && (
            <form
              className="reopen-form"
              onSubmit={(e) => {
                e.preventDefault();
                act(
                  "reopen",
                  { minutes: Number(extra), reason: reopenReason, reset_violations: resetViolations },
                  multiRound
                    ? "Attempt reopened. The candidate signs in again and continues from the ready page with their remaining time."
                    : "Attempt reopened with the remaining time.",
                );
              }}
            >
              <h3>Reopen the attempt</h3>
              <p className="form-note">
                For a candidate who finished by mistake or was interrupted. They
                continue the same round, with the time they had left plus any
                extra minutes. Saved answers are kept.
              </p>
              <div className="form-grid">
                <Field label="Extra minutes">
                  <input type="number" min={0} max={240} value={extra} onChange={(e) => setExtra(e.target.value)} />
                </Field>
                <Field label="Reason (audited)">
                  <input required minLength={5} maxLength={500} value={reopenReason} onChange={(e) => setReopenReason(e.target.value)} placeholder="Verified laptop shutdown" />
                </Field>
              </div>
              {multiRound && (
                <label className="toggle-row">
                  <input type="checkbox" checked={resetViolations} onChange={(e) => setResetViolations(e.target.checked)} />
                  <span>
                    <b>Reset secure-window warnings</b>
                    <small>Use when the exits were caused by the interruption itself.</small>
                  </span>
                </label>
              )}
              <Button type="submit" variant="secondary" icon={RefreshCw} disabled={!!busy || reopenReason.trim().length < 5} busy={busy === "reopen"}>
                Reopen attempt
              </Button>
            </form>
          )}
          {multiRound && c.status === "in_progress" && (
            <form
              className="reopen-form danger-zone"
              onSubmit={(e) => {
                e.preventDefault();
                act("terminate", { reason: reopenReason }, "The attempt was ended and everything saved was submitted.");
              }}
            >
              <h3>End this attempt</h3>
              <p className="form-note">Submits everything saved so far, for example after confirmed impersonation.</p>
              <Field label="Reason (audited)">
                <input required minLength={5} maxLength={500} value={reopenReason} onChange={(e) => setReopenReason(e.target.value)} placeholder="Second person seen on camera" />
              </Field>
              <Button type="submit" variant="secondary" disabled={!!busy || reopenReason.trim().length < 5} busy={busy === "terminate"}>
                End attempt now
              </Button>
            </form>
          )}
        </>
      )}
    </div>
  );
}

function Guide() {
  return (
    <>
      <PageHeading
        eyebrow="A THOUGHTFUL WORKSPACE"
        title="Make your next round a great one"
        description="Everything you need to run a clear, consistent assessment: aptitude, reasoning and code."
      />
      <div className="guide-grid">
        {[
          {
            icon: Code2,
            title: "1. Build your banks",
            text: "Add aptitude, reasoning and technical questions in the Aptitude and technical bank (four options, one answer, optional figure, CSV/JSON import). Use the tested problems in the Coding test library or import JSON packs with examples and hidden tests. Open any problem in the problem studio to see it as candidates do, run a reference solution, and edit its statement, tests, signature or starter code.",
          },
          {
            icon: Layers3,
            title: "2. Design rounds and sets",
            text: "Choose an aptitude round, a coding round or both, each timed inside the overall limit. Build Set A, B and C with equal marks, using the same aptitude questions for every set or per-set questions; every candidate sees their own order. Set the secure window and the ready page. Optionally enable written approaches with private grading guidance.",
          },
          {
            icon: Users,
            title: "3. Invite your candidates",
            text: "Share the assessment code with your college coordinator. Candidates join with their name, roll number, course, phone number and email, then read the ready page, pass the system check and accept the rules before their timer starts.",
          },
          {
            icon: Activity,
            title: "4. Follow it live",
            text: "Live monitor shows each candidate's round, time left, secure-window state, snapshots and flags. Send a message, watch live, end an attempt, approve a request to continue, or let candidates without a working camera continue, one at a time or in bulk from Camera access (which also relaxes the camera rule after publishing). Clean up finished candidates' snapshots to free storage. Server deadlines keep attempts consistent.",
          },
          {
            icon: BarChart3,
            title: "5. Review the whole picture",
            text: "Aptitude is scored on the server by section and overall; correct a disputed question for everyone with an audited reason. Each coding problem evaluates the candidate's latest code and latest written approach and counts the higher: inspect each with its code, written reasoning and AI evidence, and review each provisional written grade. Filter, sort and export the same view. Hiring decisions stay with your team; integrity events are context.",
          },
          {
            icon: ShieldCheck,
            title: "6. Prepare for your real cohort",
            text: "Use HTTPS (cameras and the secure window need it), PostgreSQL, dedicated sandbox hosts, and worker capacity measured in a rehearsal. Keep the worker running during a drive; it also enforces the secure window. Operational steps are in docs/deployment.md.",
          },
        ].map(({ icon: Icon, title, text }) => (
          <section className="panel guide-card" key={title}>
            <span className="empty-icon">
              <Icon size={24} />
            </span>
            <h2>{title}</h2>
            <p>{text}</p>
          </section>
        ))}
      </div>
      <div className="info-note">
        <BookOpen size={18} />
        Monaco includes syntax highlighting, snippets, bracket completion and
        editor suggestions. Python, Java and C/C++ semantic IntelliSense
        requires language servers and is not included.
      </div>
    </>
  );
}
