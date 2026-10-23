import React, { Suspense, lazy, useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock3,
  Code2,
  Fingerprint,
  GraduationCap,
  Layers3,
  LockKeyhole,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trophy,
  Users,
  Zap,
} from "lucide-react";
import { api } from "./api";
import { Alert, Brand, Button, Field, Loading } from "./ui";
const Admin = lazy(() => import("./Admin"));
const Candidate = lazy(() => import("./Candidate"));

export default function App() {
  const [session, setSession] = useState(undefined),
    [error, setError] = useState("");
  const refresh = useCallback(async () => {
    try {
      setSession(await api("/session"));
      setError("");
    } catch (e) {
      setError(e.message);
      setSession({ role: null });
    }
  }, []);
  useEffect(() => {
    refresh();
  }, [refresh]);
  useEffect(() => {
    const expired = () => {
      setSession({ role: null });
      setError(
        "Your session has ended. Sign in with the same details to resume your assessment.",
      );
    };
    window.addEventListener("walkwel-session-expired", expired);
    return () => window.removeEventListener("walkwel-session-expired", expired);
  }, []);
  const logout = async () => {
    await api("/logout", { method: "POST" });
    setSession({ role: null });
    location.hash = "";
  };
  if (!session) return <Loading />;
  if (session.role === "admin")
    return (
      <Suspense fallback={<Loading />}>
        <Admin session={session} logout={logout} />
      </Suspense>
    );
  if (session.role === "candidate")
    return (
      <Suspense fallback={<Loading />}>
        <Candidate session={session} logout={logout} />
      </Suspense>
    );
  return <Entry onLogin={refresh} connectionError={error} />;
}

function Entry({ onLogin, connectionError }) {
  const [mode, setMode] = useState(
    location.hash.includes("admin") ? "admin" : "candidate",
  );
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [form, setForm] = useState({
    join_code: "",
    roll_number: "",
    name: "",
    course: "",
    pin: "",
    username: "",
    password: "",
  });
  const update = (e) =>
    setForm((p) => ({ ...p, [e.target.name]: e.target.value }));
  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await api(mode === "admin" ? "/admin/login" : "/candidate/join", {
        method: "POST",
        body:
          mode === "admin"
            ? { username: form.username, password: form.password }
            : Object.fromEntries(
                ["join_code", "roll_number", "name", "course", "pin"].map(
                  (k) => [k, form[k].trim()],
                ),
              ),
      });
      await onLogin();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const changeMode = (value) => {
    setMode(value);
    setError("");
    location.hash = value === "admin" ? "admin" : "";
  };
  return (
    <div className="entry">
      <nav className="entry-nav">
        <Brand />
        <div>
          <span className="nav-note">
            <span className="live-dot" />
            Built for your next big move
          </span>
          <button
            className="text-button"
            onClick={() => changeMode(mode === "admin" ? "candidate" : "admin")}
          >
            {mode === "admin" ? "Candidate access" : "Admin access"}
            <ArrowUpRight size={15} />
          </button>
        </div>
      </nav>
      <main className="entry-main">
        <section className="entry-story">
          <span className="pill">
            <Sparkles size={14} />A little code. A world of possibilities.
          </span>
          <h1>
            Great careers
            <br />
            start with
            <br /> <em>great potential.</em>
          </h1>
          <p>
            Bring your ideas. Write your best code. Take the first step toward
            building something meaningful at Walkwel Technology.
          </p>
          <div className="language-line">
            <span>YOUR LOGIC. YOUR LANGUAGE.</span>
            <b>Python</b>
            <i />
            <b>C++</b>
            <i />
            <b>Java</b>
            <i />
            <b>C</b>
          </div>
          <div className="code-art" aria-hidden="true">
            <div className="art-orbit orbit-one" />
            <div className="art-orbit orbit-two" />
            <div className="art-dots" />
            <div className="code-float">
              <span className="float-icon">
                <Code2 size={23} />
              </span>
              <div>
                <b>Built for problem solvers</b>
                <span>One solution can change everything.</span>
              </div>
              <span className="float-check">
                <Check size={15} />
              </span>
            </div>
            <div className="mini-terminal">
              <div className="terminal-top">
                <span />
                <span />
                <span />
                <small>your_next_chapter.py</small>
              </div>
              <div className="terminal-code">
                <p>
                  <i>01</i>
                  <span className="syntax-purple">def</span>{" "}
                  <span className="syntax-blue">build_your_future</span>():
                </p>
                <p>
                  <i>02</i>&nbsp;&nbsp; curiosity ={" "}
                  <span className="syntax-orange">True</span>
                </p>
                <p>
                  <i>03</i>&nbsp;&nbsp;{" "}
                  <span className="syntax-purple">while</span> curiosity:
                </p>
                <p>
                  <i>04</i>&nbsp;&nbsp;&nbsp;&nbsp; learn.{" "}
                  <span className="syntax-blue">create</span>().{" "}
                  <span className="syntax-blue">grow</span>()
                </p>
                <p>
                  <i>05</i>&nbsp;&nbsp;{" "}
                  <span className="syntax-purple">return</span>{" "}
                  <span className="syntax-green">
                    "something extraordinary"
                  </span>
                </p>
              </div>
              <div className="terminal-bottom">
                <span>
                  <CheckCircle2 size={13} />
                  Potential detected
                </span>
                <span>
                  Ready to begin <Zap size={13} />
                </span>
              </div>
            </div>
            <span className="art-square square-one">{"{ }"}</span>
            <span className="art-square square-two">
              <Terminal size={23} />
            </span>
          </div>
          <div className="entry-trust">
            <ShieldCheck size={20} />
            <span>
              A fair assessment. A real opportunity.
              <small>
                Your work stays yours. Every candidate gets an equal start.
              </small>
            </span>
          </div>
        </section>
        <section className="entry-form-panel">
          <div className="entry-card">
            <div className="entry-card-icon">
              {mode === "admin" ? (
                <ShieldCheck size={25} />
              ) : (
                <GraduationCap size={27} />
              )}
            </div>
            <span className="eyebrow">
              {mode === "admin" ? "THE CONTROL CENTER" : "YOUR NEXT CHAPTER"}
            </span>
            <h2>
              {mode === "admin"
                ? "Welcome back, admin."
                : "Let’s see what you can do."}
            </h2>
            <p>
              {mode === "admin"
                ? "Sign in to create opportunities and discover talent."
                : "Enter your details to join your coding assessment."}
            </p>
            <div className="segmented">
              <button
                className={mode === "candidate" ? "selected" : ""}
                onClick={() => changeMode("candidate")}
              >
                <Code2 size={15} />
                Candidate
              </button>
              <button
                className={mode === "admin" ? "selected" : ""}
                onClick={() => changeMode("admin")}
              >
                <ShieldCheck size={15} />
                Administrator
              </button>
            </div>
            <form onSubmit={submit}>
              <Alert>{error || connectionError}</Alert>
              {mode === "candidate" ? (
                <>
                  <Field
                    label="Assessment code"
                    hint="Your placement coordinator will share this code."
                  >
                    <input
                      name="join_code"
                      placeholder="e.g. WALKWEL-2026"
                      required
                      maxLength={64}
                      value={form.join_code}
                      onChange={update}
                      autoComplete="off"
                      className="uppercase"
                    />
                  </Field>
                  <div className="form-grid">
                    <Field label="Full name">
                      <input
                        name="name"
                        required
                        maxLength={120}
                        placeholder="Your full name"
                        value={form.name}
                        onChange={update}
                        autoComplete="name"
                      />
                    </Field>
                    <Field label="Roll / admission number">
                      <input
                        name="roll_number"
                        required
                        maxLength={80}
                        placeholder="e.g. 22CSE1042"
                        value={form.roll_number}
                        onChange={update}
                        autoComplete="username"
                      />
                    </Field>
                  </div>
                  <Field label="Course / program">
                    <input
                      name="course"
                      required
                      maxLength={120}
                      placeholder="e.g. B.Tech — Computer Science"
                      value={form.course}
                      onChange={update}
                    />
                  </Field>
                  <Field
                    label="Your access PIN"
                    hint="Choose a PIN of 6 or more characters. Use the same details and PIN to resume."
                  >
                    <input
                      name="pin"
                      type="password"
                      required
                      minLength={6}
                      maxLength={128}
                      placeholder="Create or enter your PIN"
                      value={form.pin}
                      onChange={update}
                      autoComplete="current-password"
                    />
                  </Field>
                  <p className="form-note">
                    <Fingerprint size={15} />
                    Your set is assigned fairly when you join. The timer starts
                    immediately.
                  </p>
                </>
              ) : (
                <>
                  <Field label="Username">
                    <input
                      name="username"
                      required
                      placeholder="Your administrator username"
                      value={form.username}
                      onChange={update}
                      autoComplete="username"
                    />
                  </Field>
                  <Field label="Password">
                    <input
                      name="password"
                      type="password"
                      required
                      placeholder="Enter your password"
                      value={form.password}
                      onChange={update}
                      autoComplete="current-password"
                    />
                  </Field>
                  <div className="admin-login-note">
                    <LockKeyhole size={17} />
                    <p>
                      Restricted to authorized Walkwel administrators.
                      <br />
                      <small>
                        Administrator credentials are configured by your
                        deployment owner.
                      </small>
                    </p>
                  </div>
                </>
              )}
              <Button busy={busy} type="submit" icon={ArrowRight}>
                {mode === "admin" ? "Enter your workspace" : "Join assessment"}
              </Button>
            </form>
            <div className="secure-note">
              <LockKeyhole size={12} />
              Secure access · Your progress is saved automatically
            </div>
          </div>
          <div className="entry-bottom-note">
            <span className="tiny-star">✳</span>
            <p>
              More than an assessment.
              <br />
              <b>The beginning of what’s next.</b>
            </p>
          </div>
        </section>
      </main>
      <footer className="entry-footer">
        <span>
          © {new Date().getFullYear()} Walkwel Technology. Built for
          possibility.
        </span>
        <span>
          Think clearly. Code boldly.<span className="footer-mark">W.</span>
        </span>
      </footer>
    </div>
  );
}
