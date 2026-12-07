import React, { useEffect, useMemo, useRef, useState } from "react";
import { marked } from "marked";
import DOMPurify from "dompurify";
import {
  Archive,
  ArchiveRestore,
  Brain,
  Check,
  CheckCircle2,
  FileJson,
  FileSpreadsheet,
  ImagePlus,
  Lock,
  Pencil,
  Plus,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api } from "../api";
import { Alert, Badge, Button, Empty, Field, Loading, Modal, PageHeading } from "../ui";
import { LoadEmpty, SearchBox, useData } from "./common";

const LETTERS = ["A", "B", "C", "D"];
const DIFFICULTIES = ["Easy", "Medium", "Hard"];
// The server's built-in sections (aptitude.CATEGORIES), listed even before the
// categories request answers, so the dropdown is never empty.
const BUILT_IN_CATEGORIES = ["Quantitative aptitude", "Logical reasoning", "Verbal ability", "Data interpretation", "Technical aptitude", "General"];
const NEW_CATEGORY = "__new_category__";
const render = (text) => ({ __html: DOMPurify.sanitize(marked.parse(text || "")) });

export default function AptitudeBank() {
  const [search, setSearch] = useState(""),
    [category, setCategory] = useState(""),
    [difficulty, setDifficulty] = useState(""),
    [archived, setArchived] = useState(false),
    [editing, setEditing] = useState(null),
    [importing, setImporting] = useState(false),
    [error, setError] = useState(""),
    // An archived question waiting for "Delete permanently" in the confirmation dialog.
    [deleting, setDeleting] = useState(null),
    [deleteBusy, setDeleteBusy] = useState(false),
    [deleteError, setDeleteError] = useState("");
  const params = new URLSearchParams();
  if (category) params.set("category", category);
  if (difficulty) params.set("difficulty", difficulty);
  if (archived) params.set("archived", "true");
  const { data, error: loadError, loading, reload } = useData("/admin/aptitude/questions?" + params.toString());
  const { data: categories, reload: reloadCategories } = useData("/admin/aptitude/categories");
  const rows = (data || []).filter((q) =>
    (q.prompt + " " + q.options.join(" ") + " " + q.tags.join(" ")).toLowerCase().includes(search.trim().toLowerCase()),
  );
  const toggleArchive = async (q) => {
    setError("");
    try {
      await api(`/admin/aptitude/questions/${q.id}/${q.archived ? "restore" : "archive"}`, { method: "POST" });
      await reload();
      await reloadCategories();
    } catch (e) {
      setError(e.message);
    }
  };
  const open = async (q) => {
    try {
      setEditing(q ? await api(`/admin/aptitude/questions/${q.id}`) : {});
    } catch (e) {
      setError(e.message);
    }
  };
  const askToDelete = (q) => {
    setDeleteError("");
    setDeleting(q);
  };
  const remove = async () => {
    setDeleteBusy(true);
    setDeleteError("");
    try {
      await api(`/admin/aptitude/questions/${deleting.id}`, { method: "DELETE" });
      setDeleting(null);
      await reload();
      await reloadCategories();
    } catch (e) {
      setDeleteError(e.message);
    } finally {
      setDeleteBusy(false);
    }
  };
  return (
    <>
      <PageHeading
        eyebrow="REASONING, MEASURED"
        title="Aptitude and technical bank"
        description="Four options, one right answer. Build reusable aptitude and reasoning questions for every round."
      >
        <Button variant="secondary" icon={Upload} onClick={() => setImporting(true)}>
          Import CSV / JSON
        </Button>
        <Button icon={Plus} onClick={() => open(null)}>
          New question
        </Button>
      </PageHeading>
      <Alert>{error}</Alert>
      <div className="bank-categories">
        <button className={!category ? "active" : ""} onClick={() => setCategory("")}>
          All categories
          <span>{(categories || []).reduce((n, c) => n + c.count, 0)}</span>
        </button>
        {(categories || []).map((c) => (
          <button key={c.name} className={category === c.name ? "active" : ""} onClick={() => setCategory(c.name)}>
            {c.name}
            <span>{c.count}</span>
          </button>
        ))}
      </div>
      <div className="toolbar">
        <div className="tabs">
          {["", ...DIFFICULTIES].map((d) => (
            <button key={d || "all"} className={difficulty === d ? "active" : ""} onClick={() => setDifficulty(d)}>
              {d || "All levels"}
            </button>
          ))}
          <button className={archived ? "active" : ""} onClick={() => setArchived((x) => !x)}>
            <Archive size={14} /> Archived
          </button>
        </div>
        <SearchBox value={search} onChange={setSearch} placeholder="Search questions or options…" />
      </div>
      {loading ? (
        <Loading />
      ) : rows.length ? (
        <div className="bank-grid">
          {rows.map((q) => (
            <article className={`bank-card ${q.archived ? "archived" : ""}`} key={q.id}>
              <div className="bank-card-top">
                <Badge tone={q.difficulty === "Easy" ? "green" : q.difficulty === "Hard" ? "rose" : "amber"}>{q.difficulty}</Badge>
                <span className="bank-category">{q.category}</span>
                <span className="bank-marks">{q.marks} {q.marks === 1 ? "mark" : "marks"}</span>
              </div>
              <div className="bank-prompt markdown" dangerouslySetInnerHTML={render(q.prompt)} />
              {q.has_image && (
                <span className="bank-image-chip">
                  <ImagePlus size={13} /> Includes a figure
                </span>
              )}
              <ol className="bank-options">
                {q.options.map((option, i) => (
                  <li key={i} className={i === q.correct_index ? "correct" : ""}>
                    <b>{LETTERS[i]}</b>
                    <span>{option}</span>
                    {i === q.correct_index && <CheckCircle2 size={15} />}
                  </li>
                ))}
              </ol>
              <div className="bank-card-bottom">
                <span className="bank-tags">
                  {q.lock_options && (
                    <span title="Options keep their order">
                      <Lock size={12} /> fixed order
                    </span>
                  )}
                  {q.tags.slice(0, 3).map((t) => (
                    <span key={t}>#{t}</span>
                  ))}
                </span>
                <div>
                  <button className="icon-btn" aria-label={q.archived ? "Restore question" : "Archive question"} title={q.archived ? "Restore" : "Archive"} onClick={() => toggleArchive(q)}>
                    {q.archived ? <ArchiveRestore size={16} /> : <Archive size={16} />}
                  </button>
                  {q.archived && (
                    <button className="icon-btn delete-question" aria-label="Delete question" title="Delete permanently" onClick={() => askToDelete(q)}>
                      <Trash2 size={16} />
                    </button>
                  )}
                  <Button variant="ghost" icon={Pencil} onClick={() => open(q)}>
                    Edit
                  </Button>
                </div>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <section className="panel">
          <LoadEmpty
            icon={Brain}
            error={loadError}
            reload={reload}
            title={search || category || difficulty ? "No matching questions" : "Start your aptitude and technical bank"}
            action={!search && (
              <Button icon={Plus} onClick={() => open(null)}>
                Write the first question
              </Button>
            )}
          >
            {search || category || difficulty
              ? "Try another search, category or level."
              : "Add quantitative, logical, verbal and data-interpretation questions, or import a spreadsheet."}
          </LoadEmpty>
        </section>
      )}
      {deleting && (
        <Modal title="Delete question permanently?" onClose={() => !deleteBusy && setDeleting(null)}>
          <p className="modal-copy">
            This removes the archived question from the bank for good. Assessments that already used it keep their own copy,
            so candidates' answers and scores are not affected. It cannot be undone.
          </p>
          <div className="bank-prompt markdown delete-question-preview" dangerouslySetInnerHTML={render(deleting.prompt)} />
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
      {editing && (
        <QuestionEditor
          question={editing}
          categories={(categories || []).map((c) => c.name)}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await reload();
            await reloadCategories();
          }}
        />
      )}
      {importing && (
        <ImportQuestions
          onClose={() => setImporting(false)}
          onImported={async () => {
            setImporting(false);
            await reload();
            await reloadCategories();
          }}
        />
      )}
    </>
  );
}

function QuestionEditor({ question, categories, onClose, onSaved }) {
  const [form, setForm] = useState(() => ({
    category: question.category || "Quantitative aptitude",
    difficulty: question.difficulty || "Medium",
    prompt: question.prompt || "",
    image: question.image || null,
    options: question.options ? [...question.options] : ["", "", "", ""],
    correct_index: question.correct_index ?? 0,
    explanation: question.explanation || "",
    tags: (question.tags || []).join(", "),
    marks: question.marks ?? 1,
    lock_options: Boolean(question.lock_options),
  }));
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    // A category typed by the administrator instead of one picked from the list.
    [newCategory, setNewCategory] = useState(false);
  const file = useRef(null);
  const set = (key, value) => setForm((f) => ({ ...f, [key]: value }));
  // Every known category once: built-in sections, the bank's own, and this question's.
  const choices = [...new Set([...BUILT_IN_CATEGORIES, ...categories, ...(question.category ? [question.category] : [])])];
  // "logical reasoning" typed by hand joins the existing "Logical reasoning" section.
  const knownCategory = (name) => choices.find((c) => c.toLowerCase() === name.trim().toLowerCase());
  const pickCategory = (value) => {
    if (value === NEW_CATEGORY) {
      setNewCategory(true);
      set("category", "");
    } else {
      setNewCategory(false);
      set("category", value);
    }
  };
  const pickImage = (event) => {
    const chosen = event.target.files?.[0];
    event.target.value = "";
    if (!chosen) return;
    if (!/^image\/(png|jpeg|webp|gif)$/.test(chosen.type)) return setError("Choose a PNG, JPEG, WebP or GIF image.");
    if (chosen.size > 450_000) return setError("Images must be at most 450 KB. Compress or crop the figure.");
    const reader = new FileReader();
    reader.onload = () => set("image", reader.result);
    reader.readAsDataURL(chosen);
  };
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = {
        ...form,
        category: knownCategory(form.category) || form.category.trim(),
        marks: Number(form.marks),
        tags: form.tags.split(",").map((t) => t.trim()).filter(Boolean),
        ...(question.id ? { revision: question.revision } : {}),
      };
      await api(`/admin/aptitude/questions${question.id ? "/" + question.id : ""}`, {
        method: question.id ? "PUT" : "POST",
        body,
      });
      onSaved();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal wide title={question.id ? "Edit question" : "New aptitude question"} description="Exactly one option is correct. Candidates never see the answer or explanation." onClose={onClose}>
      <form className="question-editor" onSubmit={save}>
        <div className="question-editor-form">
          <div className="form-grid three question-meta">
            <Field label="Category">
              <select value={newCategory ? NEW_CATEGORY : form.category} onChange={(e) => pickCategory(e.target.value)}>
                {choices.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
                <option value={NEW_CATEGORY}>+ New category…</option>
              </select>
              {newCategory && (
                <input
                  className="new-category-input"
                  aria-label="New category name"
                  autoFocus
                  required
                  maxLength={60}
                  value={form.category}
                  onChange={(e) => set("category", e.target.value)}
                  placeholder="Name the new category"
                />
              )}
            </Field>
            <Field label="Difficulty">
              <select value={form.difficulty} onChange={(e) => set("difficulty", e.target.value)}>
                {DIFFICULTIES.map((d) => (
                  <option key={d}>{d}</option>
                ))}
              </select>
            </Field>
            <Field label="Default marks">
              <input type="number" min={0.25} max={100} step={0.25} required value={form.marks} onChange={(e) => set("marks", e.target.value)} />
            </Field>
          </div>
          <Field label="Question" hint="Markdown supported: **bold**, tables, lists and `code`.">
            <textarea rows={5} required minLength={3} maxLength={8000} value={form.prompt} onChange={(e) => set("prompt", e.target.value)}
                      placeholder="A shopkeeper marks a product 40% above cost and gives a 25% discount. What is the profit percentage?" />
          </Field>
          <div className="figure-field">
            {form.image ? (
              <div className="figure-preview">
                <img src={form.image} alt="Question figure" />
                <button type="button" className="icon-btn" aria-label="Remove figure" onClick={() => set("image", null)}>
                  <Trash2 size={15} />
                </button>
              </div>
            ) : (
              <button type="button" className="figure-drop" onClick={() => file.current?.click()}>
                <ImagePlus size={18} />
                <span>
                  <b>Add a figure (optional)</b>
                  <small>PNG, JPEG, WebP or GIF up to 450 KB — series, diagrams, charts.</small>
                </span>
              </button>
            )}
            <input ref={file} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden onChange={pickImage} />
          </div>
          <fieldset className="option-editor">
            <legend>Options — select the correct answer</legend>
            {form.options.map((option, i) => (
              <label key={i} className={`option-row ${form.correct_index === i ? "correct" : ""}`}>
                <input type="radio" name="correct" aria-label={`Option ${LETTERS[i]} is correct`} checked={form.correct_index === i} onChange={() => set("correct_index", i)} />
                <b>{LETTERS[i]}</b>
                <input
                  required
                  maxLength={1000}
                  value={option}
                  aria-label={`Option ${LETTERS[i]}`}
                  placeholder={`Option ${LETTERS[i]}`}
                  onChange={(e) => set("options", form.options.map((o, j) => (j === i ? e.target.value : o)))}
                />
                {form.correct_index === i && <span className="correct-tag"><Check size={13} /> Correct</span>}
              </label>
            ))}
            <label className="lock-order">
              <input type="checkbox" checked={form.lock_options} onChange={(e) => set("lock_options", e.target.checked)} />
              <span>Keep this option order (for “All of the above” / “None of these”). Otherwise options are shuffled for every candidate.</span>
            </label>
          </fieldset>
          <div className="form-grid">
            <Field label="Explanation (administrators only)">
              <textarea rows={3} maxLength={8000} value={form.explanation} onChange={(e) => set("explanation", e.target.value)} placeholder="How to reach the answer — shown in reports, never to candidates." />
            </Field>
            <Field label="Tags" hint="Comma-separated, e.g. percentages, profit-loss">
              <input value={form.tags} maxLength={400} onChange={(e) => set("tags", e.target.value)} />
            </Field>
          </div>
        </div>
        <aside className="question-preview">
          <span className="eyebrow">CANDIDATE PREVIEW</span>
          <div className="preview-card">
            <div className="question-card-top">
              <span className="question-badge">Question 1</span>
              <span className="question-section">{form.category || "Category"}</span>
              <span className="question-marks">+{form.marks || 1}</span>
            </div>
            <div className="question-prompt markdown" dangerouslySetInnerHTML={render(form.prompt || "_Your question appears here._")} />
            {form.image && <img className="preview-figure" src={form.image} alt="" />}
            <div className="options">
              {form.options.map((o, i) => (
                <div key={i} className={`option ${form.correct_index === i ? "chosen" : ""}`}>
                  <span className="option-letter">{LETTERS[i]}</span>
                  <span className="option-text">{o || <i>Option {LETTERS[i]}</i>}</span>
                </div>
              ))}
            </div>
            <small className="preview-note">The highlighted option is the answer key; candidates see no highlight or feedback.</small>
          </div>
        </aside>
        <Alert>{error}</Alert>
        <div className="modal-actions">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" icon={Check} busy={busy}>
            {question.id ? "Save changes" : "Add to bank"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// Shown before the admin's own template request resolves (or if it fails) —
// close enough to the real thing that the format is still clear.
const FALLBACK_COLUMNS = ["category", "difficulty", "question", "option_a", "option_b", "option_c", "option_d",
                          "answer", "explanation", "marks", "tags", "lock_options"];
const FALLBACK_JSON_EXAMPLE = {
  questions: [
    { category: "Verbal ability", difficulty: "Easy", prompt: "Choose the synonym of **candid**.",
      options: ["Frank", "Secretive", "Careless", "Proud"], correct_index: 0,
      explanation: "Candid means frank or honest.", marks: 1, tags: ["synonyms"], lock_options: false },
  ],
};

function ImportQuestions({ onClose, onImported }) {
  const [text, setText] = useState(""),
    [preview, setPreview] = useState(null),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [format, setFormat] = useState(null);
  const file = useRef(null);
  useEffect(() => {
    api("/admin/aptitude/template").then(setFormat).catch(() => {});
  }, []);
  const send = async (path) => {
    const response = await fetch("/api/platform" + path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": text.trim().startsWith("{") || text.trim().startsWith("[") ? "application/json" : "text/csv" },
      body: text,
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "The import could not be processed.");
    return body;
  };
  const check = async () => {
    setBusy("preview");
    setError("");
    try {
      setPreview(await send("/admin/aptitude/import/preview"));
    } catch (e) {
      setError(e.message);
      setPreview(null);
    } finally {
      setBusy("");
    }
  };
  const commit = async () => {
    setBusy("import");
    setError("");
    try {
      await send("/admin/aptitude/import");
      onImported();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  const loadTemplate = async (kind) => {
    setError("");
    try {
      const value = format || (await api("/admin/aptitude/template"));
      if (!format) setFormat(value);
      setText(kind === "json" ? JSON.stringify(value.json, null, 2) : value.csv);
      setPreview(null);
    } catch (e) {
      setError(e.message);
    }
  };
  const load = (event) => {
    const chosen = event.target.files?.[0];
    event.target.value = "";
    if (!chosen) return;
    const reader = new FileReader();
    reader.onload = () => {
      setText(String(reader.result || ""));
      setPreview(null);
    };
    reader.readAsText(chosen);
  };
  const invalid = preview?.rows.filter((r) => r.errors.length) || [];
  return (
    <Modal wide title="Import aptitude questions" description="Paste or open a CSV (Excel → Save as CSV) or JSON file. Every row is validated before anything is added." onClose={onClose}>
      <div className="import-actions">
        <Button variant="secondary" icon={FileSpreadsheet} onClick={() => loadTemplate("csv")}>
          Load CSV template
        </Button>
        <Button variant="secondary" icon={FileJson} onClick={() => loadTemplate("json")}>
          Load JSON template
        </Button>
        <Button variant="secondary" icon={Upload} onClick={() => file.current?.click()}>
          Open file
        </Button>
        <input ref={file} type="file" accept=".csv,.json,text/csv,application/json" hidden onChange={load} />
      </div>
      <details className="import-format" open>
        <summary>
          <Lock size={14} /> Expected format (CSV or JSON)
        </summary>
        <div className="import-format-body">
          <p>
            <b>CSV columns:</b> {(format?.columns || FALLBACK_COLUMNS).join(", ")}
          </p>
          <ul>
            {(format?.notes || ["answer may be A-D, 1-4 or the exact option text",
                                "lock_options=yes keeps the option order (use it for “All/None of the above”)",
                                "Images can be added after import in the question editor"]).map((note) => (
              <li key={note}>{note}</li>
            ))}
            <li>JSON accepts a bare list of questions, or {"{ \"questions\": [...] }"}.</li>
            <li>Duplicates of existing questions (same prompt and options) are skipped automatically.</li>
          </ul>
          <p className="import-format-label">JSON example — use <code>correct_index</code> (0-3) or <code>answer</code> (A-D):</p>
          <pre>{JSON.stringify(format?.json || FALLBACK_JSON_EXAMPLE, null, 2)}</pre>
        </div>
      </details>
      <Field label="CSV or JSON">
        <textarea className="json-editor" rows={10} value={text} spellCheck={false} onChange={(e) => {
          setText(e.target.value);
          setPreview(null);
        }} placeholder={"category,difficulty,question,option_a,option_b,option_c,option_d,answer,explanation,marks,tags,lock_options"} />
      </Field>
      {preview && (
        <div className="import-preview-summary">
          <span className="ok"><CheckCircle2 size={15} /> {preview.valid} ready</span>
          <span className={preview.invalid ? "bad" : ""}><X size={15} /> {preview.invalid} with errors</span>
          <span>{preview.duplicates} duplicates skipped</span>
        </div>
      )}
      {invalid.length > 0 && (
        <ul className="import-errors">
          {invalid.slice(0, 8).map((row) => (
            <li key={row.row}>
              <b>Row {row.row}</b> {row.errors.join("; ")}
            </li>
          ))}
          {invalid.length > 8 && <li>…and {invalid.length - 8} more rows</li>}
        </ul>
      )}
      <Alert>{error}</Alert>
      <div className="modal-actions">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        {preview && !invalid.length && preview.valid > 0 ? (
          <Button icon={Check} busy={busy === "import"} onClick={commit}>
            Import {preview.valid} {preview.valid === 1 ? "question" : "questions"}
          </Button>
        ) : (
          <Button icon={CheckCircle2} busy={busy === "preview"} disabled={!text.trim()} onClick={check}>
            Validate & preview
          </Button>
        )}
      </div>
    </Modal>
  );
}
