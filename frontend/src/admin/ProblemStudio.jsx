// Problem studio: an administrator sees a bank problem exactly as candidates do and
// edits everything about it. Test data is edited as JSON *text* and never
// re-serialised here, so 64-bit integers and exact decimals reach the server as typed.
// Unchanged tests travel as references ({ keep }), so installed multi-megabyte
// stress tests never pass through the browser.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Editor from "@monaco-editor/react";
import "../monacoSetup";
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  BookOpen,
  Check,
  CheckCircle2,
  Clock3,
  Code2,
  Cpu,
  Eye,
  FileCode2,
  FlaskConical,
  Layers3,
  Loader2,
  Lock,
  Moon,
  PencilLine,
  Play,
  Plus,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  Sun,
  Terminal,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { api, langNames } from "../api";
import { Alert, Badge, Button, Field, Loading, Modal, useLayer } from "../ui";
import { formatBytes, markdownHtml, plural } from "./common";

const LANGUAGES = ["python", "cpp", "java", "c"];
const EXT = { python: "py", java: "java", cpp: "cpp", c: "c" };
const MONACO_LANGUAGE = { python: "python", java: "java", cpp: "cpp", c: "cpp" };
const DIFFICULTIES = ["Easy", "Medium", "Hard"];
const COMPARATORS = [
  ["exact", "Exact match"],
  ["unordered", "Any order (flat list)"],
  ["unordered_deep", "Any order (nested lists)"],
  ["float", "Numbers within a tolerance"],
];
const SECTIONS = [
  ["details", "Statement & details", BookOpen],
  ["code", "Function & driver", Code2],
  ["examples", "Examples", Eye],
  ["hidden", "Hidden tests", Lock],
  ["judging", "Checking & limits", ShieldCheck],
];
let uidCounter = 0;
const uid = () => `case-${++uidCounter}`;

// ---------------------------------------------------------------- draft model

function toDraft(doc) {
  const pack = doc.pack;
  return {
    revision: doc.revision,
    pack: {
      title: pack.title,
      statement: pack.statement,
      difficulty: pack.difficulty,
      category: pack.category,
      tags: (pack.tags || []).join(", "),
      function: {
        name: pack.function.name,
        // `original`: the saved name, so a rename reaches tests the browser never loaded.
        params: pack.function.params.map((p) => ({ ...p, uid: uid(), original: p.name })),
        returns: pack.function.returns,
        output_param: pack.function.output_param || "",
      },
      structs: Object.entries(pack.structs || {}).map(([name, fields]) => ({ uid: uid(), name, fields: fields.map((f) => ({ ...f, uid: uid() })) })),
      comparator: { type: pack.comparator?.type || "exact", tolerance: pack.comparator?.tolerance ?? "" },
      limits: {
        time_ms: pack.limits?.time_ms ?? 1000,
        memory_mb: pack.limits?.memory_mb ?? 256,
        per_language: Object.fromEntries(
          LANGUAGES.map((lang) => [lang, { time_ms: pack.limits?.per_language?.[lang]?.time_ms ?? "", memory_mb: pack.limits?.per_language?.[lang]?.memory_mb ?? "" }]),
        ),
      },
      languages: [...(pack.languages || [])],
      starter_code: { ...(pack.starter_code || {}) },
    },
    examples: doc.examples.map((e) => ({ uid: uid(), key: e.key, name: e.name, input: e.input, output: e.output, explanation: e.explanation || "" })),
    hidden_tests: doc.hidden_tests.map((t) => ({ ...t, uid: uid(), edited: false })),
  };
}

const number = (value) => (value === "" || value === null || value === undefined ? undefined : Number(value));

// What the server receives: unchanged hidden tests as { keep } references.
function toRequest(draft) {
  const pack = draft.pack;
  const per_language = {};
  for (const lang of LANGUAGES) {
    const entry = pack.limits.per_language[lang] || {};
    const limits = {};
    if (number(entry.time_ms) !== undefined) limits.time_ms = number(entry.time_ms);
    if (number(entry.memory_mb) !== undefined) limits.memory_mb = number(entry.memory_mb);
    if (Object.keys(limits).length) per_language[lang] = limits;
  }
  const returnsVoid = pack.function.returns.trim() === "void";
  const renames = Object.fromEntries(
    pack.function.params.filter((p) => p.original && p.original !== p.name.trim()).map((p) => [p.original, p.name.trim()]),
  );
  return {
    revision: draft.revision,
    ...(Object.keys(renames).length ? { renames } : {}),
    pack: {
      title: pack.title,
      statement: pack.statement,
      difficulty: pack.difficulty,
      category: pack.category,
      tags: [...new Set(pack.tags.split(",").map((t) => t.trim()).filter(Boolean))],
      function: {
        name: pack.function.name.trim(),
        params: pack.function.params.map(({ name, type }) => ({ name: name.trim(), type: type.trim() })),
        returns: pack.function.returns.trim(),
        ...(returnsVoid && pack.function.output_param ? { output_param: pack.function.output_param } : {}),
      },
      structs: Object.fromEntries(pack.structs.map((s) => [s.name.trim(), s.fields.map(({ name, type }) => ({ name: name.trim(), type: type.trim() }))])),
      comparator: pack.comparator.type === "float" && number(pack.comparator.tolerance) !== undefined
        ? { type: "float", tolerance: number(pack.comparator.tolerance) }
        : { type: pack.comparator.type },
      limits: { time_ms: number(pack.limits.time_ms), memory_mb: number(pack.limits.memory_mb), per_language },
      languages: LANGUAGES.filter((lang) => pack.languages.includes(lang)),
      starter_code: Object.fromEntries(Object.entries(pack.starter_code).filter(([lang, code]) => pack.languages.includes(lang) && code?.trim())),
    },
    examples: draft.examples.map(({ name, input, output, explanation }) => ({ name, input, output, explanation })),
    hidden_tests: draft.hidden_tests.map((t) =>
      t.key && !t.edited ? { name: t.name, keep: t.key } : { name: t.name, input: t.input ?? "", output: t.output ?? "", explanation: t.explanation || "" },
    ),
  };
}

// Renames a top-level key of a JSON object written as text, without parsing (and
// so without rounding) any number in it: test inputs follow a renamed parameter.
function renameTopLevelKey(text, from, to) {
  if (!text || from === to) return text;
  let depth = 0;
  let out = "";
  for (let i = 0; i < text.length; ) {
    const ch = text[i];
    if (ch === '"') {
      let j = i + 1;
      while (j < text.length && text[j] !== '"') j += text[j] === "\\" ? 2 : 1;
      const token = text.slice(i, j + 1);
      let k = j + 1;
      while (k < text.length && /\s/.test(text[k])) k++;
      let value = null;
      try {
        value = JSON.parse(token);
      } catch {}
      out += depth === 1 && text[k] === ":" && value === from ? JSON.stringify(to) : token;
      i = j + 1;
      continue;
    }
    if (ch === "{" || ch === "[") depth += 1;
    else if (ch === "}" || ch === "]") depth -= 1;
    out += ch;
    i += 1;
  }
  return out;
}

function jsonProblem(text) {
  if (text === null || text === undefined) return "";
  if (!String(text).trim()) return "Write a JSON value.";
  try {
    JSON.parse(text);
    return "";
  } catch (e) {
    return `Not valid JSON: ${e.message.replace(/^JSON\.parse: /, "")}`;
  }
}

// A text field that commits on blur or Enter (renames apply once, not per keystroke).
function CommitInput({ value, onCommit, ...props }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const commit = () => text !== value && onCommit(text);
  return (
    <input
      {...props}
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          commit();
        }
      }}
    />
  );
}

// ---------------------------------------------------------------- studio

export default function ProblemStudio({ problemId, onClose, onChanged }) {
  const ref = useRef(null);
  const [doc, setDoc] = useState(null),
    [draft, setDraft] = useState(null),
    [loadError, setLoadError] = useState(""),
    [view, setView] = useState("preview"),
    [section, setSection] = useState("details"),
    [check, setCheck] = useState(null),
    [checking, setChecking] = useState(false),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [confirm, setConfirm] = useState(null);
  const saved = useRef("");
  const adopt = useCallback((next) => {
    const fresh = toDraft(next);
    setDoc(next);
    setDraft(fresh);
    saved.current = JSON.stringify(toRequest(fresh));
  }, []);
  const load = useCallback(async () => {
    setLoadError("");
    try {
      adopt(await api(`/admin/problems/${problemId}/studio`));
    } catch (e) {
      setLoadError(e.message);
    }
  }, [problemId, adopt]);
  useEffect(() => {
    load();
  }, [load]);
  const request = useMemo(() => (draft ? toRequest(draft) : null), [draft]);
  const requestJson = useMemo(() => (request ? JSON.stringify(request) : ""), [request]);
  const dirty = Boolean(draft) && requestJson !== saved.current;
  const requestClose = () => (dirty && !busy ? setConfirm("close") : !busy && onClose());
  useLayer(ref, requestClose);
  // Validate as the administrator types (debounced): starter code and drivers for the
  // signature, and the first problem in the tests, if any.
  useEffect(() => {
    if (!request) return;
    let stale = false;
    setChecking(true);
    const id = setTimeout(async () => {
      try {
        const result = await api(`/admin/problems/${problemId}/studio/check`, { method: "POST", body: request, signal: AbortSignal.timeout(60_000) });
        if (!stale) setCheck(result);
      } catch (e) {
        if (!stale) setCheck({ ok: false, error: e.message });
      } finally {
        if (!stale) setChecking(false);
      }
    }, 600);
    return () => {
      stale = true;
      clearTimeout(id);
    };
  }, [requestJson]);
  const save = async () => {
    setBusy("save");
    setError("");
    setNotice("");
    try {
      adopt(await api(`/admin/problems/${problemId}/studio`, { method: "PUT", body: request, signal: AbortSignal.timeout(120_000) }));
      setNotice("Saved. Draft and future assessments use this version when they are published; published assessments keep theirs.");
      onChanged?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  const restore = async () => {
    setBusy("restore");
    setError("");
    setNotice("");
    try {
      adopt(await api(`/admin/problems/${problemId}/studio?revision=${doc.revision}`, { method: "DELETE" }));
      setNotice("The original problem is restored. Your edits were discarded.");
      setConfirm(null);
      onChanged?.();
    } catch (e) {
      setError(e.message);
      setConfirm(null);
    } finally {
      setBusy("");
    }
  };
  const update = (fn) => setDraft((d) => fn(d));
  const updatePack = (patch) => update((d) => ({ ...d, pack: { ...d.pack, ...patch } }));
  const valid = check ? check.ok : true;
  const title = draft?.pack.title || doc?.pack?.title || problemId;
  return (
    <div className="studio-layer" role="dialog" aria-modal="true" aria-label={`Problem studio: ${title}`} ref={ref}>
      <header className="studio-header">
        <button type="button" className="studio-back" onClick={requestClose} aria-label="Back to the problem library">
          <ArrowLeft size={17} />
          <span>Library</span>
        </button>
        <span className="studio-divider" />
        <div className="studio-title">
          <span className="eyebrow">PROBLEM STUDIO</span>
          <strong>{title}</strong>
          {doc && (
            <span className="studio-badges">
              <Badge tone={doc.source === "library" ? "blue" : "purple"}>{doc.source === "library" ? "Library" : "Imported"}</Badge>
              {doc.edited && <Badge tone="amber">Edited · v{doc.revision}</Badge>}
              {dirty && <Badge tone="rose">Unsaved changes</Badge>}
            </span>
          )}
        </div>
        <div className="studio-views" role="tablist" aria-label="Studio view">
          <button type="button" role="tab" aria-selected={view === "preview"} className={view === "preview" ? "active" : ""} onClick={() => setView("preview")}>
            <Eye size={15} /> Candidate view
          </button>
          <button type="button" role="tab" aria-selected={view === "edit"} className={view === "edit" ? "active" : ""} onClick={() => setView("edit")}>
            <PencilLine size={15} /> Edit
          </button>
        </div>
        <div className="studio-actions">
          {doc?.edited && (
            <Button variant="ghost" icon={Undo2} disabled={Boolean(busy)} onClick={() => setConfirm("restore")}>
              Restore original
            </Button>
          )}
          <Button icon={Save} busy={busy === "save"} disabled={!dirty || !!busy || (check && !check.ok && !checking)} onClick={save}>
            Save changes
          </Button>
        </div>
      </header>
      {!doc || !draft ? (
        <div className="studio-loading">{loadError ? <Alert>{loadError}</Alert> : <Loading label="Opening the problem studio…" />}</div>
      ) : (
        <>
          <StudioStatus check={check} checking={checking} dirty={dirty} doc={doc} error={error} notice={notice} onNotice={setNotice} />
          {view === "preview" ? (
            <CandidatePreview problemId={problemId} draft={draft} request={request} check={check} doc={doc} dirty={dirty} />
          ) : (
            <div className="studio-edit">
              <nav className="studio-nav" aria-label="Edit sections">
                {SECTIONS.map(([key, label, Icon]) => (
                  <button type="button" key={key} className={section === key ? "active" : ""} onClick={() => setSection(key)} aria-current={section === key ? "true" : undefined}>
                    <Icon size={16} />
                    <span>{label}</span>
                    {key === "examples" && <small>{draft.examples.length}</small>}
                    {key === "hidden" && <small>{draft.hidden_tests.length}</small>}
                  </button>
                ))}
                <Usage usage={doc.usage} />
              </nav>
              <div className="studio-section">
                {section === "details" && <DetailsSection pack={draft.pack} updatePack={updatePack} />}
                {section === "code" && <CodeSection draft={draft} update={update} updatePack={updatePack} check={check} doc={doc} />}
                {section === "examples" && <ExamplesSection draft={draft} update={update} />}
                {section === "hidden" && <HiddenSection draft={draft} update={update} doc={doc} />}
                {section === "judging" && <JudgingSection pack={draft.pack} updatePack={updatePack} doc={doc} check={check} />}
              </div>
            </div>
          )}
        </>
      )}
      {confirm === "close" && (
        <Modal title="Leave without saving?" onClose={() => setConfirm(null)}>
          <p className="modal-copy">Your changes to this problem are not saved. Leaving the studio discards them; the problem stays as it was.</p>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setConfirm(null)}>
              Keep editing
            </Button>
            <Button className="btn-danger" icon={Trash2} onClick={onClose}>
              Discard changes
            </Button>
          </div>
        </Modal>
      )}
      {confirm === "restore" && (
        <Modal title="Restore the original problem?" onClose={() => !busy && setConfirm(null)}>
          <p className="modal-copy">
            Every edit of this problem is discarded and the original {doc.source === "library" ? "library problem" : "imported problem"} is used again by draft and
            future assessments. Published assessments keep the version they were published with.
          </p>
          <Alert>{error}</Alert>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setConfirm(null)} disabled={busy === "restore"}>
              Keep my edits
            </Button>
            <Button className="btn-danger" icon={RotateCcw} busy={busy === "restore"} onClick={restore}>
              Restore original
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function StudioStatus({ check, checking, dirty, doc, error, notice, onNotice }) {
  useEffect(() => {
    if (!notice) return;
    const id = setTimeout(() => onNotice(""), 8000);
    return () => clearTimeout(id);
  }, [notice]);
  return (
    <div className="studio-status">
      {error ? (
        <Alert>{error}</Alert>
      ) : notice ? (
        <Alert success>{notice}</Alert>
      ) : checking || !check ? (
        <p className="studio-check pending" role="status">
          <Loader2 size={15} className="spin" /> Checking the problem…
        </p>
      ) : check.ok ? (
        <p className="studio-check ok" role="status">
          <CheckCircle2 size={15} /> Ready: {plural(check.counts.examples, "example")} and {plural(check.counts.hidden_tests, "hidden test")} validated
          {dirty ? " · not saved yet" : doc.edited ? " · saved" : " · original"}
          {check.warnings?.length > 0 && <span className="studio-warning"> · {check.warnings[0]}</span>}
        </p>
      ) : (
        <p className="studio-check bad" role="alert">
          <AlertTriangle size={15} /> {check.error}
        </p>
      )}
    </div>
  );
}

function Usage({ usage }) {
  const drafts = usage?.draft || [];
  const published = usage?.published || [];
  return (
    <div className="studio-usage">
      <b>Where it is used</b>
      {!drafts.length && !published.length ? (
        <small>Not in any assessment yet.</small>
      ) : (
        <>
          {drafts.length > 0 && <small>{plural(drafts.length, "draft assessment")}: saved edits apply when published.</small>}
          {published.length > 0 && <small>{plural(published.length, "published assessment")}: keeps the version it was published with.</small>}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- candidate view

function CandidatePreview({ problemId, draft, request, check, doc, dirty }) {
  const pack = draft.pack;
  const languages = (check?.languages?.length ? check.languages : doc.languages).filter((l) => LANGUAGES.includes(l));
  const starters = check?.starter_code && Object.keys(check.starter_code).length ? check.starter_code : doc.starter_code;
  // Like the candidate desk: Python first when the problem offers it.
  const [language, setLanguage] = useState(languages.includes("python") ? "python" : languages[0] || "python");
  const [codes, setCodes] = useState({});
  const [theme, setTheme] = useState("light");
  const [fontSize, setFontSize] = useState(13);
  const [consoleTab, setConsoleTab] = useState("results");
  const [running, setRunning] = useState("");
  const [result, setResult] = useState(null);
  const [runError, setRunError] = useState("");
  useEffect(() => {
    if (!languages.includes(language) && languages[0]) setLanguage(languages[0]);
  }, [languages.join(",")]);
  const code = codes[language] ?? starters[language] ?? "";
  const run = async (mode) => {
    setRunning(mode);
    setRunError("");
    setConsoleTab("results");
    try {
      setResult(
        await api(`/admin/problems/${problemId}/studio/run`, {
          method: "POST",
          body: { language, code, mode, draft: request },
          signal: AbortSignal.timeout(250_000),
        }),
      );
    } catch (e) {
      setRunError(e.message);
      setResult(null);
    } finally {
      setRunning("");
    }
  };
  const limits = check?.limits_by_language?.[language] || doc.limits_by_language?.[language];
  return (
    <div className="studio-preview">
      <div className="coding-split">
        <section className="question-panel">
          <div className="question-panel-tabs">
            <button type="button" className="active">
              <BookOpen size={15} />
              Description
            </button>
          </div>
          <div className="question-content">
            <div className="question-kicker">
              <span>PROBLEM PREVIEW</span>
              <span>
                <Sparkles size={13} />
                As candidates see it
              </span>
            </div>
            <h1>{pack.title || "Untitled problem"}</h1>
            <div className="question-tags">
              <Badge>{pack.difficulty}</Badge>
              <span>{pack.category}</span>
            </div>
            <div className="markdown" dangerouslySetInnerHTML={markdownHtml(pack.statement)} />
            <h3 className="example-heading">
              Examples <span>{draft.examples.length}</span>
            </h3>
            {draft.examples.map((ex, i) => (
              <div className="example" key={ex.uid}>
                <strong>Example {i + 1}</strong>
                <div>
                  <small>INPUT</small>
                  <pre>{ex.input}</pre>
                  <small>OUTPUT</small>
                  <pre>{ex.output}</pre>
                </div>
                {ex.explanation && <p>{ex.explanation}</p>}
              </div>
            ))}
            <div className="problem-footnote">
              <ShieldCheck size={16} />
              <span>Run checks the examples. Submit evaluates all examples and hidden tests. Only your latest submission for this problem counts.</span>
            </div>
          </div>
        </section>
        <div className="solution-workspace">
          <section className="editor-panel">
            <div className="editor-titlebar">
              <span>
                <Code2 size={16} />
                Solution
              </span>
              <div>
                <span className={`studio-run-note ${dirty ? "dirty" : ""}`}>
                  {dirty ? "Runs against your unsaved changes" : "Nothing you run here is recorded"}
                </span>
              </div>
            </div>
            <div className="editor-toolbar">
              <label>
                <FileCode2 size={14} />
                <select aria-label="Programming language" value={language} onChange={(e) => setLanguage(e.target.value)} disabled={Boolean(running)}>
                  {languages.map((l) => (
                    <option key={l} value={l}>
                      {langNames[l]}
                    </option>
                  ))}
                </select>
              </label>
              <span className="editor-file">solution.{EXT[language]}</span>
              <div>
                <select aria-label="Editor font size" value={fontSize} onChange={(e) => setFontSize(Number(e.target.value))}>
                  {[12, 13, 14, 16, 18].map((size) => (
                    <option key={size} value={size}>
                      {size}px
                    </option>
                  ))}
                </select>
                <button type="button" className="icon-btn" title="Toggle editor theme" aria-label="Toggle editor theme" onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}>
                  {theme === "light" ? <Moon size={15} /> : <Sun size={15} />}
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  title="Reset starter code"
                  aria-label="Reset starter code"
                  onClick={() => setCodes((c) => ({ ...c, [language]: undefined }))}
                >
                  <RotateCcw size={15} />
                </button>
              </div>
            </div>
            <div className={`monaco-wrap ${theme === "dark" ? "dark-editor" : ""}`}>
              <Editor
                path={`studio-${problemId}/solution.${EXT[language]}`}
                language={MONACO_LANGUAGE[language]}
                value={code}
                theme={theme === "dark" ? "walkwel-dark" : "walkwel-light"}
                onChange={(value) => setCodes((c) => ({ ...c, [language]: value ?? "" }))}
                loading={<Loading label="Starting the code editor…" />}
                options={{
                  fontSize,
                  fontFamily: '"Cascadia Code", "SFMono-Regular", Consolas, monospace',
                  minimap: { enabled: false },
                  scrollBeyondLastLine: false,
                  padding: { top: 20 },
                  lineNumbersMinChars: 3,
                  tabSize: 4,
                  automaticLayout: true,
                  wordWrap: "on",
                  ariaLabel: `${langNames[language]} solution editor`,
                  renderLineHighlight: "all",
                  overviewRulerLanes: 0,
                  glyphMargin: false,
                  stickyScroll: { enabled: false },
                }}
              />
            </div>
            <div className="editor-actionbar">
              <span>
                <Terminal size={13} />
                Administrators see every test's details
              </span>
              <div>
                <Button variant="secondary" icon={Play} busy={running === "run"} disabled={Boolean(running) || !code.trim()} onClick={() => run("run")}>
                  Run code
                </Button>
                <Button icon={FlaskConical} busy={running === "submit"} disabled={Boolean(running) || !code.trim()} onClick={() => run("submit")}>
                  Run all tests
                </Button>
              </div>
            </div>
            <div className="console">
              <div className="console-tabs">
                <button type="button" className={consoleTab === "results" ? "active" : ""} onClick={() => setConsoleTab("results")}>
                  <Terminal size={14} />
                  Test results
                  {result && (
                    <span>
                      {result.passed}/{result.total}
                    </span>
                  )}
                </button>
                <button type="button" className={consoleTab === "limits" ? "active" : ""} onClick={() => setConsoleTab("limits")}>
                  <Clock3 size={14} />
                  Execution limits
                </button>
                {running && (
                  <span className="queue-label">
                    <Loader2 size={13} className="spin" />
                    {running === "run" ? "Running the examples…" : "Running every test…"}
                  </span>
                )}
              </div>
              <div className="console-content">
                <Alert>{runError}</Alert>
                {consoleTab === "limits" ? (
                  <div className="limits-display">
                    <div>
                      <Clock3 size={20} />
                      <span>
                        CPU limit per test
                        <strong>{limits?.time_ms ?? "—"} ms</strong>
                      </span>
                    </div>
                    <div>
                      <Layers3 size={20} />
                      <span>
                        Memory limit
                        <strong>{limits?.memory_mb ?? "—"} MB</strong>
                      </span>
                    </div>
                    <p>Language allowances are applied by the compiler. Every test runs in an isolated environment.</p>
                  </div>
                ) : result ? (
                  <RunResult result={result} />
                ) : !runError ? (
                  <div className="console-empty">
                    <span>
                      <Cpu size={23} />
                    </span>
                    <div>
                      <b>Try the problem the way a candidate would.</b>
                      <p>
                        Run code checks the examples; Run all tests adds the hidden tests.
                        <br />
                        Use a reference solution to confirm every expected output.
                      </p>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}

function RunResult({ result }) {
  return (
    <>
      <div className={`result-summary ${result.verdict === "ACCEPTED" ? "result-pass" : "result-fail"}`}>
        <CheckCircle2 size={19} />
        <strong>{result.verdict.replaceAll("_", " ").toLowerCase()}</strong>
        <span>
          {result.passed} / {result.total} tests passed
        </span>
        <small>{Number(result.time_ms || 0).toFixed(1)} ms</small>
      </div>
      {result.compile_output && <pre className="compile-output">{result.compile_output}</pre>}
      {result.message && <p className="result-message">{result.message}</p>}
      <div className="test-results">
        {result.tests.map((t, i) => (
          <details className={`test-result ${t.verdict === "ACCEPTED" ? "passed" : "failed"}`} key={i}>
            <summary>
              {t.verdict === "ACCEPTED" ? <Check size={14} /> : <X size={14} />}
              <span>{t.hidden ? `Hidden test ${i + 1} · ${t.name}` : `Example ${i + 1}`}</span>
              <small>{t.verdict.replaceAll("_", " ").toLowerCase()}</small>
            </summary>
            <div>
              {[
                ["Input", t.input],
                ["Expected", t.expected],
                ["Output", t.actual],
                ["Console output", t.stdout],
                ["Error output", t.stderr],
              ]
                .filter(([, v]) => v !== null && v !== undefined && v !== "")
                .map(([label, value]) => (
                  <div key={label}>
                    <small>{label}</small>
                    <pre>{value}</pre>
                  </div>
                ))}
            </div>
            {t.message && <p>{t.message}</p>}
          </details>
        ))}
      </div>
    </>
  );
}

// ---------------------------------------------------------------- edit sections

function SectionHead({ title, children }) {
  return (
    <div className="studio-section-head">
      <h2>{title}</h2>
      {children && <p>{children}</p>}
    </div>
  );
}

function DetailsSection({ pack, updatePack }) {
  return (
    <>
      <SectionHead title="Statement & details">What candidates read. The statement supports Markdown: **bold**, lists, tables and `code`.</SectionHead>
      <div className="studio-card">
        <Field label="Title">
          <input required maxLength={160} value={pack.title} onChange={(e) => updatePack({ title: e.target.value })} />
        </Field>
        <div className="form-grid three">
          <Field label="Difficulty">
            <select value={pack.difficulty} onChange={(e) => updatePack({ difficulty: e.target.value })}>
              {DIFFICULTIES.map((d) => (
                <option key={d}>{d}</option>
              ))}
            </select>
          </Field>
          <Field label="Category">
            <input maxLength={100} value={pack.category} onChange={(e) => updatePack({ category: e.target.value })} />
          </Field>
          <Field label="Tags" hint="Comma-separated.">
            <input maxLength={600} value={pack.tags} onChange={(e) => updatePack({ tags: e.target.value })} />
          </Field>
        </div>
      </div>
      <div className="studio-split">
        <Field label="Statement (Markdown)">
          <textarea className="studio-statement" spellCheck maxLength={100000} value={pack.statement} onChange={(e) => updatePack({ statement: e.target.value })} />
        </Field>
        <div className="studio-statement-preview">
          <span className="field-label">Preview</span>
          <div className="markdown" dangerouslySetInnerHTML={markdownHtml(pack.statement)} />
        </div>
      </div>
    </>
  );
}

function CodeSection({ draft, update, updatePack, check, doc }) {
  const pack = draft.pack;
  const fn = pack.function;
  const locked = doc.signature_locked;
  const languages = check?.languages?.length ? check.languages : doc.languages;
  const unsupported = check?.unsupported_languages || doc.unsupported_languages || {};
  const [codeLanguage, setCodeLanguage] = useState(languages.includes("python") ? "python" : languages[0] || "python");
  const [codeView, setCodeView] = useState("starter");
  useEffect(() => {
    if (!languages.includes(codeLanguage) && languages[0]) setCodeLanguage(languages[0]);
  }, [languages.join(",")]);
  const setFunction = (patch) => updatePack({ function: { ...fn, ...patch } });
  // Renaming a parameter renames its key in every example and hidden-test input shown
  // here. Unchanged hidden tests stay references: the server renames their stored
  // inputs (see toRequest's `renames`), and installed tests are positional anyway.
  const renameParam = (uidValue, name) =>
    update((d) => {
      const old = d.pack.function.params.find((p) => p.uid === uidValue)?.name;
      const rename = (text) => renameTopLevelKey(text, old, name);
      return {
        ...d,
        pack: { ...d.pack, function: { ...d.pack.function, params: d.pack.function.params.map((p) => (p.uid === uidValue ? { ...p, name } : p)) } },
        examples: d.examples.map((e) => ({ ...e, input: rename(e.input) })),
        hidden_tests: d.hidden_tests.map((t) => (t.input === null || t.input === undefined ? t : { ...t, input: rename(t.input) })),
      };
    });
  const setParam = (uidValue, patch) => setFunction({ params: fn.params.map((p) => (p.uid === uidValue ? { ...p, ...patch } : p)) });
  const generated = check?.generated_starter?.[codeLanguage] ?? doc.generated_starter?.[codeLanguage] ?? "";
  const custom = pack.starter_code[codeLanguage];
  const customized = typeof custom === "string";
  const driver = check?.drivers?.[codeLanguage] ?? doc.drivers?.[codeLanguage] ?? "";
  return (
    <>
      <SectionHead title="Function & driver">
        Candidates write this function. The judge's driver — reading each test's input, calling the function and writing its result — is generated
        from this signature for every language, so changing the signature changes the driver.
      </SectionHead>
      {check?.signature_error && (
        <div className="studio-inline-error" role="alert">
          <AlertTriangle size={15} /> {check.signature_error}
        </div>
      )}
      <div className={`studio-card ${locked ? "locked" : ""}`}>
        {locked && (
          <div className="info-note">
            <Lock size={17} />
            <span>This problem is checked by its installed custom checker, which reads these exact parameters, so its signature cannot change. Tests, statement and limits stay editable.</span>
          </div>
        )}
        <div className="form-grid">
          <Field label="Function name">
            <input className="studio-mono" aria-label="Function name" disabled={locked} maxLength={64} value={fn.name} onChange={(e) => setFunction({ name: e.target.value })} />
          </Field>
          <Field label="Returns" hint="For example int, int[], string, list<list<int>>, ListNode, TreeNode or void.">
            <input className="studio-mono" aria-label="Return type" list="studio-types" disabled={locked} maxLength={128} value={fn.returns} onChange={(e) => setFunction({ returns: e.target.value })} />
          </Field>
        </div>
        {fn.returns.trim() === "void" && (
          <Field label="Mutated parameter (the result is read from it)">
            <select disabled={locked} value={fn.output_param} onChange={(e) => setFunction({ output_param: e.target.value })}>
              <option value="">Choose a parameter…</option>
              {fn.params.map((p) => (
                <option key={p.uid} value={p.name}>
                  {p.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        <span className="field-label">Parameters</span>
        <div className="studio-params">
          {fn.params.map((p, i) => (
            <div className="studio-param" key={p.uid}>
              <span className="studio-param-index">{i + 1}</span>
              <CommitInput aria-label={`Parameter ${i + 1} name`} disabled={locked} maxLength={64} value={p.name} onCommit={(name) => renameParam(p.uid, name.trim())} />
              <input aria-label={`Parameter ${i + 1} type`} list="studio-types" disabled={locked} maxLength={128} value={p.type} onChange={(e) => setParam(p.uid, { type: e.target.value })} />
              <button
                type="button"
                className="icon-btn"
                aria-label={`Remove parameter ${i + 1}`}
                disabled={locked || fn.params.length === 1}
                onClick={() => setFunction({ params: fn.params.filter((x) => x.uid !== p.uid) })}
              >
                <Trash2 size={15} />
              </button>
            </div>
          ))}
          {!locked && fn.params.length < 16 && (
            <button type="button" className="text-button" onClick={() => setFunction({ params: [...fn.params, { uid: uid(), name: `arg${fn.params.length + 1}`, type: "int" }] })}>
              <Plus size={14} /> Add parameter
            </button>
          )}
        </div>
        <datalist id="studio-types">
          {["int", "long", "double", "bool", "char", "string", "int[]", "long[]", "double[]", "string[]", "char[]", "int[][]", "char[][]", "string[][]",
            "list<int>", "list<string>", "list<list<int>>", "map<string,int>", "map<int,int>", "ListNode", "TreeNode", "void"].map((t) => (
            <option key={t} value={t} />
          ))}
        </datalist>
        <StructsEditor structs={pack.structs} locked={locked} onChange={(structs) => updatePack({ structs })} />
      </div>
      <div className="studio-card">
        <span className="field-label">Languages offered to candidates</span>
        <div className="studio-languages">
          {LANGUAGES.map((lang) => (
            <label key={lang} className={`studio-language ${pack.languages.includes(lang) ? "on" : ""}`}>
              <input
                type="checkbox"
                checked={pack.languages.includes(lang)}
                onChange={(e) =>
                  updatePack({ languages: e.target.checked ? [...pack.languages, lang] : pack.languages.filter((l) => l !== lang) })
                }
              />
              <span>
                <b>{langNames[lang]}</b>
                {unsupported[lang] && <small>Not available for this signature: {unsupported[lang]}</small>}
              </span>
            </label>
          ))}
        </div>
      </div>
      <div className="studio-card studio-code-card">
        <div className="studio-code-head">
          <div className="tabs" role="tablist" aria-label="Code language">
            {languages.map((lang) => (
              <button type="button" key={lang} role="tab" aria-selected={codeLanguage === lang} className={codeLanguage === lang ? "active" : ""} onClick={() => setCodeLanguage(lang)}>
                {langNames[lang]}
                {typeof pack.starter_code[lang] === "string" && <i className="studio-dot" title="Custom starter" />}
              </button>
            ))}
          </div>
          <div className="tabs compact" role="tablist" aria-label="Code shown">
            <button type="button" role="tab" aria-selected={codeView === "starter"} className={codeView === "starter" ? "active" : ""} onClick={() => setCodeView("starter")}>
              Starter code
            </button>
            <button type="button" role="tab" aria-selected={codeView === "driver"} className={codeView === "driver" ? "active" : ""} onClick={() => setCodeView("driver")}>
              Driver (generated)
            </button>
          </div>
        </div>
        {codeView === "starter" ? (
          <>
            <div className="studio-starter-mode" role="radiogroup" aria-label={`${langNames[codeLanguage]} starter code`}>
              <label className={!customized ? "active" : ""}>
                <input type="radio" name="starter-mode" checked={!customized} onChange={() => updatePack({ starter_code: Object.fromEntries(Object.entries(pack.starter_code).filter(([l]) => l !== codeLanguage)) })} />
                <span>
                  <b>Generated from the signature</b>
                  <small>Always matches the function above.</small>
                </span>
              </label>
              <label className={customized ? "active" : ""}>
                <input type="radio" name="starter-mode" checked={customized} onChange={() => updatePack({ starter_code: { ...pack.starter_code, [codeLanguage]: custom ?? generated } })} />
                <span>
                  <b>Custom starter</b>
                  <small>Add hints or helpers. It must keep the function {fn.name || "…"}.</small>
                </span>
              </label>
            </div>
            <div className="studio-code-editor">
              <Editor
                path={`studio-starter/${codeLanguage}.${EXT[codeLanguage]}`}
                language={MONACO_LANGUAGE[codeLanguage]}
                value={customized ? custom : generated}
                theme="walkwel-light"
                onChange={(value) => customized && updatePack({ starter_code: { ...pack.starter_code, [codeLanguage]: value ?? "" } })}
                loading={<Loading label="Starting the code editor…" />}
                options={{
                  readOnly: !customized,
                  fontSize: 13,
                  fontFamily: '"Cascadia Code", "SFMono-Regular", Consolas, monospace',
                  minimap: { enabled: false },
                  scrollBeyondLastLine: false,
                  lineNumbersMinChars: 3,
                  tabSize: 4,
                  automaticLayout: true,
                  ariaLabel: `${langNames[codeLanguage]} starter code`,
                  stickyScroll: { enabled: false },
                }}
              />
            </div>
          </>
        ) : (
          <>
            <p className="form-note">
              <Lock size={14} /> Generated from the signature and read-only: this is the program the judge compiles around the candidate's code. Change the
              function, parameters or return type above to change it.
            </p>
            <pre className="studio-driver" aria-label={`${langNames[codeLanguage]} driver`}>
              {driver}
            </pre>
          </>
        )}
      </div>
    </>
  );
}

function StructsEditor({ structs, locked, onChange }) {
  const [open, setOpen] = useState(structs.length > 0);
  const set = (uidValue, patch) => onChange(structs.map((s) => (s.uid === uidValue ? { ...s, ...patch } : s)));
  return (
    <div className="studio-structs">
      <button type="button" className="text-button" onClick={() => setOpen((x) => !x)} aria-expanded={open}>
        <Layers3 size={14} /> Custom types{structs.length ? ` (${structs.length})` : ""}
      </button>
      {open && (
        <div className="studio-struct-list">
          {!structs.length && <p className="form-note">Define object types (for example Transaction with sender, receiver and amount) and use them as parameter types.</p>}
          {structs.map((s) => (
            <div className="studio-struct" key={s.uid}>
              <div className="studio-struct-head">
                <input aria-label="Type name" disabled={locked} maxLength={64} value={s.name} onChange={(e) => set(s.uid, { name: e.target.value })} placeholder="TypeName" />
                <button type="button" className="icon-btn" aria-label={`Remove type ${s.name}`} disabled={locked} onClick={() => onChange(structs.filter((x) => x.uid !== s.uid))}>
                  <Trash2 size={15} />
                </button>
              </div>
              {s.fields.map((f, i) => (
                <div className="studio-param" key={f.uid}>
                  <span className="studio-param-index">{i + 1}</span>
                  <input aria-label={`${s.name} field ${i + 1} name`} disabled={locked} maxLength={64} value={f.name} onChange={(e) => set(s.uid, { fields: s.fields.map((x) => (x.uid === f.uid ? { ...x, name: e.target.value } : x)) })} />
                  <input aria-label={`${s.name} field ${i + 1} type`} list="studio-types" disabled={locked} maxLength={128} value={f.type} onChange={(e) => set(s.uid, { fields: s.fields.map((x) => (x.uid === f.uid ? { ...x, type: e.target.value } : x)) })} />
                  <button type="button" className="icon-btn" aria-label={`Remove ${s.name} field ${i + 1}`} disabled={locked || s.fields.length === 1} onClick={() => set(s.uid, { fields: s.fields.filter((x) => x.uid !== f.uid) })}>
                    <Trash2 size={15} />
                  </button>
                </div>
              ))}
              {!locked && (
                <button type="button" className="text-button" onClick={() => set(s.uid, { fields: [...s.fields, { uid: uid(), name: `field${s.fields.length + 1}`, type: "int" }] })}>
                  <Plus size={14} /> Add field
                </button>
              )}
            </div>
          ))}
          {!locked && (
            <button type="button" className="text-button" onClick={() => onChange([...structs, { uid: uid(), name: `Type${structs.length + 1}`, fields: [{ uid: uid(), name: "value", type: "int" }] }])}>
              <Plus size={14} /> Add a custom type
            </button>
          )}
        </div>
      )}
    </div>
  );
}

const paramHint = (pack) => pack.function.params.map((p) => `${p.name} (${p.type})`).join(", ");

function JsonField({ label, value, onChange, rows = 3, hint }) {
  const problem = jsonProblem(value);
  return (
    <label className={`field studio-json-field ${problem ? "invalid" : ""}`}>
      <span>{label}</span>
      <textarea className="studio-json" spellCheck={false} rows={rows} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
      {problem ? <small className="studio-json-error">{problem}</small> : hint ? <small>{hint}</small> : null}
    </label>
  );
}

const move = (list, index, delta) => {
  const next = [...list];
  const [item] = next.splice(index, 1);
  next.splice(index + delta, 0, item);
  return next;
};

function ExamplesSection({ draft, update }) {
  const setExample = (uidValue, patch) => update((d) => ({ ...d, examples: d.examples.map((e) => (e.uid === uidValue ? { ...e, ...patch } : e)) }));
  const first = draft.examples[0];
  return (
    <>
      <SectionHead title="Examples">
        Shown to candidates with their explanation, and used by Run code. Write the input as a JSON object with one key per parameter:{" "}
        <code>{paramHint(draft.pack)}</code>.
      </SectionHead>
      {draft.examples.map((ex, i) => (
        <div className="studio-case" key={ex.uid}>
          <div className="studio-case-head">
            <b>Example {i + 1}</b>
            <div>
              <button type="button" className="icon-btn" aria-label={`Move example ${i + 1} up`} disabled={i === 0} onClick={() => update((d) => ({ ...d, examples: move(d.examples, i, -1) }))}>
                <ArrowUp size={15} />
              </button>
              <button type="button" className="icon-btn" aria-label={`Move example ${i + 1} down`} disabled={i === draft.examples.length - 1} onClick={() => update((d) => ({ ...d, examples: move(d.examples, i, 1) }))}>
                <ArrowDown size={15} />
              </button>
              <button type="button" className="icon-btn" aria-label={`Delete example ${i + 1}`} disabled={draft.examples.length === 1} onClick={() => update((d) => ({ ...d, examples: d.examples.filter((x) => x.uid !== ex.uid) }))}>
                <Trash2 size={15} />
              </button>
            </div>
          </div>
          <div className="form-grid">
            <JsonField label={`Example ${i + 1} input`} value={ex.input} onChange={(input) => setExample(ex.uid, { input })} />
            <JsonField label={`Example ${i + 1} expected output`} value={ex.output} onChange={(output) => setExample(ex.uid, { output })} />
          </div>
          <Field label="Explanation (shown to candidates)">
            <textarea rows={2} maxLength={4000} value={ex.explanation} onChange={(e) => setExample(ex.uid, { explanation: e.target.value })} />
          </Field>
        </div>
      ))}
      {draft.examples.length < 20 && (
        <Button
          variant="secondary"
          icon={Plus}
          onClick={() =>
            update((d) => ({ ...d, examples: [...d.examples, { uid: uid(), key: null, name: "", input: first?.input || "{}", output: first?.output || "", explanation: "" }] }))
          }
        >
          Add example
        </Button>
      )}
    </>
  );
}

function HiddenSection({ draft, update, doc }) {
  const [open, setOpen] = useState(null);
  const [filter, setFilter] = useState("");
  const tests = draft.hidden_tests;
  const setTest = (uidValue, patch) => update((d) => ({ ...d, hidden_tests: d.hidden_tests.map((t) => (t.uid === uidValue ? { ...t, ...patch } : t)) }));
  const add = () => {
    const created = { uid: uid(), key: null, name: `hidden-${tests.length + 1}`, input: draft.examples[0]?.input || "{}", output: "", explanation: "", edited: true, large: false, library: false, size: 0 };
    update((d) => ({ ...d, hidden_tests: [...d.hidden_tests, created] }));
    setOpen(created.uid);
  };
  const visible = tests.filter((t) => !filter.trim() || t.name.toLowerCase().includes(filter.trim().toLowerCase()));
  return (
    <>
      <SectionHead title="Hidden tests">
        Never shown to candidates; Submit evaluates them. Large tests ({formatBytes(doc.large_test_bytes)}+) are not loaded into the browser: they are kept as they are,
        and can be renamed, replaced or removed.
      </SectionHead>
      <div className="studio-hidden-tools">
        <span>
          {plural(tests.length, "hidden test")} · {tests.filter((t) => t.library && !t.edited).length} installed files · {tests.filter((t) => t.edited).length} changed
        </span>
        <input className="studio-filter" aria-label="Find a hidden test" placeholder="Find a test…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <Button variant="secondary" icon={Plus} onClick={add} disabled={tests.length >= 500}>
          Add hidden test
        </Button>
      </div>
      <div className="studio-hidden-list">
        {visible.map((t) => {
          const index = tests.indexOf(t);
          const expanded = open === t.uid;
          return (
            <div className={`studio-hidden ${expanded ? "open" : ""} ${t.edited ? "edited" : ""}`} key={t.uid}>
              <div className="studio-hidden-row">
                <span className="studio-param-index">{index + 1}</span>
                <input className="studio-hidden-name" aria-label={`Hidden test ${index + 1} name`} maxLength={100} value={t.name} onChange={(e) => setTest(t.uid, { name: e.target.value })} />
                <span className="studio-hidden-meta">
                  {t.edited ? <Badge tone="amber">{t.key ? "Changed" : "New"}</Badge> : t.library ? <Badge tone="blue">Installed file</Badge> : <Badge tone="gray">Saved</Badge>}
                  {t.size > 0 && !t.edited && <small>{formatBytes(t.size)}</small>}
                  {t.large && !t.edited && <small className="studio-large">Large</small>}
                </span>
                <button type="button" className="icon-btn" aria-label={`${expanded ? "Collapse" : "Open"} hidden test ${index + 1}`} onClick={() => setOpen(expanded ? null : t.uid)}>
                  {expanded ? <X size={15} /> : <PencilLine size={15} />}
                </button>
                <button type="button" className="icon-btn" aria-label={`Delete hidden test ${index + 1}`} disabled={tests.length === 1} onClick={() => update((d) => ({ ...d, hidden_tests: d.hidden_tests.filter((x) => x.uid !== t.uid) }))}>
                  <Trash2 size={15} />
                </button>
              </div>
              {expanded &&
                (t.large && !t.edited ? (
                  <div className="studio-large-preview">
                    <p className="form-note">
                      <Lock size={14} /> This test is {formatBytes(t.size)}, too large to edit in the browser. It is kept exactly as it is unless you replace it.
                    </p>
                    <div className="form-grid">
                      <div>
                        <span className="field-label">Input (first characters)</span>
                        <pre>{t.preview_input}…</pre>
                      </div>
                      <div>
                        <span className="field-label">Expected output (first characters)</span>
                        <pre>{t.preview_output}…</pre>
                      </div>
                    </div>
                    <Button variant="secondary" icon={PencilLine} onClick={() => setTest(t.uid, { edited: true, large: false, input: draft.examples[0]?.input || "{}", output: "" })}>
                      Replace with new data
                    </Button>
                  </div>
                ) : (
                  <div className="studio-hidden-editor">
                    <div className="form-grid">
                      <JsonField
                        label={`Hidden test ${index + 1} input`}
                        rows={4}
                        value={t.input}
                        hint={`Keys: ${paramHint(draft.pack)}`}
                        onChange={(input) => setTest(t.uid, { input, edited: true })}
                      />
                      <JsonField label={`Hidden test ${index + 1} expected output`} rows={4} value={t.output} onChange={(output) => setTest(t.uid, { output, edited: true })} />
                    </div>
                    {t.edited && t.key && (
                      <button type="button" className="text-button" onClick={() => setTest(t.uid, { ...doc.hidden_tests.find((x) => x.key === t.key), uid: t.uid, edited: false })}>
                        <Undo2 size={14} /> Undo changes to this test
                      </button>
                    )}
                  </div>
                ))}
            </div>
          );
        })}
        {!visible.length && <p className="cleanup-none">No hidden test matches “{filter.trim()}”.</p>}
      </div>
    </>
  );
}

function JudgingSection({ pack, updatePack, doc, check }) {
  const locked = doc.custom_checker;
  const setLimits = (patch) => updatePack({ limits: { ...pack.limits, ...patch } });
  const setLanguageLimit = (lang, patch) =>
    setLimits({ per_language: { ...pack.limits.per_language, [lang]: { ...pack.limits.per_language[lang], ...patch } } });
  const effective = check?.limits_by_language || doc.limits_by_language || {};
  return (
    <>
      <SectionHead title="Checking & limits">How a candidate's output is compared with the expected output, and the resources each test may use.</SectionHead>
      <div className="studio-card">
        {locked ? (
          <div className="info-note">
            <ShieldCheck size={17} />
            <span>A custom checker installed with this problem judges every output (for example, any valid order is accepted). It is kept as installed.</span>
          </div>
        ) : (
          <div className="form-grid">
            <Field label="Comparison">
              <select value={pack.comparator.type} onChange={(e) => updatePack({ comparator: { ...pack.comparator, type: e.target.value } })}>
                {COMPARATORS.map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            {pack.comparator.type === "float" && (
              <Field label="Tolerance" hint="Absolute or relative difference allowed, for example 0.00001.">
                <input type="number" min={0} max={1} step="any" value={pack.comparator.tolerance} onChange={(e) => updatePack({ comparator: { ...pack.comparator, tolerance: e.target.value } })} />
              </Field>
            )}
          </div>
        )}
      </div>
      <div className="studio-card">
        <div className="form-grid">
          <Field label="CPU time per test (ms)" hint="Applies to C and C++; Java and Python get scaled allowances.">
            <input type="number" min={100} max={10000} value={pack.limits.time_ms} onChange={(e) => setLimits({ time_ms: e.target.value })} />
          </Field>
          <Field label="Memory (MB)">
            <input type="number" min={32} max={1024} value={pack.limits.memory_mb} onChange={(e) => setLimits({ memory_mb: e.target.value })} />
          </Field>
        </div>
        <span className="field-label">Per-language overrides (optional)</span>
        <div className="studio-limits">
          {LANGUAGES.filter((lang) => pack.languages.includes(lang)).map((lang) => (
            <div key={lang} className="studio-limit-row">
              <b>{langNames[lang]}</b>
              <input type="number" aria-label={`${langNames[lang]} time limit override (ms)`} min={100} max={10000} placeholder="Time (ms)" value={pack.limits.per_language[lang]?.time_ms ?? ""} onChange={(e) => setLanguageLimit(lang, { time_ms: e.target.value })} />
              <input type="number" aria-label={`${langNames[lang]} memory limit override (MB)`} min={32} max={1024} placeholder="Memory (MB)" value={pack.limits.per_language[lang]?.memory_mb ?? ""} onChange={(e) => setLanguageLimit(lang, { memory_mb: e.target.value })} />
              <small>{effective[lang] ? `Effective: ${effective[lang].time_ms} ms · ${effective[lang].memory_mb} MB` : ""}</small>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
