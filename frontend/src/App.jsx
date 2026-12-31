import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowRight,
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
import { CANDIDATE_FIELDS, FIELD_LABELS, fieldProblem, formProblems, problemSummary, serverProblems } from "./candidateForm";
import { Alert, Brand, Button, Field, Loading } from "./ui";
const Admin = lazy(() => import("./Admin"));
const Candidate = lazy(() => import("./Candidate"));
const Onboarding = lazy(() => import("./onboarding/Onboarding"));

// "/" is the candidate sign-in only; administrators sign in at "/admin".
const isAdminPath = () => location.pathname.replace(/\/+$/, "") === "/admin";

// "/onboarding/<link>" is a selected candidate's joining form. It has its own sign-in, so it
// never looks at (or ends) an assessment or administrator session in the same browser.
export default function App() {
  if (/^\/onboarding(\/|$)/.test(location.pathname))
    return (
      <Suspense fallback={<Loading />}>
        <Onboarding />
      </Suspense>
    );
  return <Platform />;
}

function Platform() {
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

// An invitation link (/?code=ABC123) fills in the assessment code. Only the
// characters a code can hold are kept, so a mangled link cannot inject anything.
function linkedCode() {
  const code = new URLSearchParams(location.search).get("code") || "";
  return code.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 32).toUpperCase();
}

function Entry({ onLogin, connectionError }) {
  const mode = isAdminPath() ? "admin" : "candidate";
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [form, setForm] = useState({
    join_code: mode === "candidate" ? linkedCode() : "",
    roll_number: "",
    name: "",
    course: "",
    phone: "",
    email: "",
    username: "",
    password: "",
  });
  // What to change in each candidate field ("" = fine); shown under the field.
  const [fieldErrors, setFieldErrors] = useState({});
  const formRef = useRef(null);
  const focusField = (name) => requestAnimationFrame(() => formRef.current?.elements.namedItem(name)?.focus());
  const update = (e) => {
    const { name, value } = e.target;
    setForm((p) => ({ ...p, [name]: value }));
    // A message already shown follows the typing, so it goes as soon as the value is right.
    if (fieldErrors[name]) setFieldErrors((p) => ({ ...p, [name]: fieldProblem(name, value) }));
  };
  // Leaving a field that has something in it checks it; empty fields wait for Join.
  const check = (e) => {
    const { name, value } = e.target;
    if (value.trim()) setFieldErrors((p) => ({ ...p, [name]: fieldProblem(name, value) }));
  };
  const fieldProps = (name) => ({
    name,
    value: form[name],
    onChange: update,
    onBlur: check,
    // The label element also holds the message while one shows: the name stays the label alone.
    "aria-label": FIELD_LABELS[name],
    "aria-invalid": fieldErrors[name] ? true : undefined,
    "aria-describedby": fieldErrors[name] ? `${name}-problem` : undefined,
  });
  const submit = async (e) => {
    e.preventDefault();
    setError("");
    if (mode === "candidate") {
      const problems = formProblems(form);
      setFieldErrors(problems);
      if (Object.keys(problems).length) {
        focusField(CANDIDATE_FIELDS.find((name) => problems[name]));
        return;
      }
    }
    setBusy(true);
    try {
      await api(mode === "admin" ? "/admin/login" : "/candidate/join", {
        method: "POST",
        body:
          mode === "admin"
            ? { username: form.username, password: form.password }
            : Object.fromEntries(CANDIDATE_FIELDS.map((k) => [k, form[k].trim()])),
      });
      await onLogin();
    } catch (e) {
      if (mode === "candidate") {
        const { fields, general } = serverProblems(e, form);
        setFieldErrors(fields);
        setError(general);
        const first = CANDIDATE_FIELDS.find((name) => fields[name]);
        if (first) focusField(first);
      } else {
        setError(e.message);
      }
    } finally {
      setBusy(false);
    }
  };
  const summary = mode === "candidate" ? problemSummary(fieldErrors) : "";
  return (
    <div className="entry">
      <nav className="entry-nav">
        <Brand />
        <div>
          <span className="nav-note">
            <span className="live-dot" />
            Built for your next big move
          </span>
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
            Assess your aptitude, technical knowledge, and coding skills to take
            the first step toward building something meaningful at Walkwel
            Technology.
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
                : "Enter your details to test your aptitude, technical knowledge, and coding skills, and take the first step toward becoming part of Walkwel Technology."}
            </p>
            {/* The candidate form checks itself, so every problem gets its own plain message. */}
            <form onSubmit={submit} ref={formRef} noValidate={mode === "candidate"}>
              <Alert>{error || summary || connectionError}</Alert>
              {mode === "candidate" ? (
                <>
                  <Field
                    label="Assessment code"
                    hint="Your placement coordinator will share this code."
                    required
                    error={fieldErrors.join_code}
                    errorId="join_code-problem"
                  >
                    <input
                      {...fieldProps("join_code")}
                      placeholder="e.g. WALKWEL-2026"
                      required
                      maxLength={64}
                      autoComplete="off"
                      className="uppercase"
                    />
                  </Field>
                  <div className="form-grid">
                    <Field label="Full name" required error={fieldErrors.name} errorId="name-problem">
                      <input
                        {...fieldProps("name")}
                        required
                        maxLength={120}
                        placeholder="Your full name"
                        autoComplete="name"
                      />
                    </Field>
                    <Field label="Roll / admission number" required error={fieldErrors.roll_number} errorId="roll_number-problem">
                      <input
                        {...fieldProps("roll_number")}
                        required
                        maxLength={80}
                        placeholder="e.g. 22CSE1042"
                        autoComplete="username"
                      />
                    </Field>
                  </div>
                  <Field label="Course / program" required error={fieldErrors.course} errorId="course-problem">
                    <input
                      {...fieldProps("course")}
                      required
                      maxLength={120}
                      placeholder="e.g. B.Tech — Computer Science"
                    />
                  </Field>
                  <Field
                    label="Phone number"
                    hint="Your mobile number. Spaces, dashes and +91 are fine."
                    required
                    error={fieldErrors.phone}
                    errorId="phone-problem"
                  >
                    <input
                      {...fieldProps("phone")}
                      type="tel"
                      inputMode="tel"
                      required
                      maxLength={20}
                      placeholder="e.g. 98765 43210"
                      autoComplete="tel"
                    />
                  </Field>
                  <Field label="Email address" required error={fieldErrors.email} errorId="email-problem">
                    <input
                      {...fieldProps("email")}
                      type="email"
                      required
                      maxLength={254}
                      placeholder="e.g. name@college.edu"
                      autoComplete="email"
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
