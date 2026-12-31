// The form builder: the form exactly as candidates see it, with every part ready to change.
// Edit mode shows the outline and the settings beside it; Preview mode is the candidate's page.
import React, { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, CircleAlert, Copy, Eye, EyeOff, FileText, GripVertical, ListChecks, Monitor, PencilLine, Plus, Search, Settings2, Smartphone, Trash2, X } from "lucide-react";
import { Button } from "../../ui";
import { plural } from "../common";
import FormFlow, { Welcome } from "../../onboarding/FormFlow";
import { SECTION_ICONS, sectionIcon } from "../../onboarding/icons";
import { startAnswers } from "../../onboarding/rules";
import { useDraft } from "./drafts";
import FieldInspector from "./FieldInspector";
import { KINDS, READY_MADE, copyField, newField, newSection } from "./fields";
import { Choice, Confirm, DraftBar, DraftProblems, Entry, FullScreen, Problem, Switch, move, relative, reorder, useDrag } from "./parts";

const SAMPLE = { name: "Asha Verma", email: "asha.verma@example.com", phone: "98765 43210", course: "B.Tech Computer Science", roll_number: "22CS1045" };
const visible = (form) => ({
  ...form,
  sections: form.sections.filter((s) => !s.hidden).map((s) => ({ ...s, fields: s.fields.filter((f) => !f.hidden) })).filter((s) => s.fields.length),
});
export const formTotals = (form) => {
  const shown = visible(form);
  const fields = shown.sections.flatMap((s) => s.fields).filter((f) => f.type !== "note");
  return { sections: shown.sections.length, fields: fields.length, required: fields.filter((f) => f.required !== false).length, documents: fields.filter((f) => f.type === "file").length };
};

// ---------------------------------------------------------------- the landing page of the tab

export function FormOverview({ onOpen }) {
  const draft = useDraft("form");
  const form = draft.value;
  const count = formTotals(form);
  return (
    <div className="oa-form-home">
      <section className="oa-form-hero">
        <div>
          <h2>{form.title || "Joining form"}</h2>
          <p>
            {plural(count.sections, "section")}, {plural(count.fields, "question")} ({count.required} required), {plural(count.documents, "document")}
          </p>
          <small>{draft.dirty ? "You have unsaved changes." : draft.updated_at ? `Saved ${relative(draft.updated_at)}${draft.updated_by ? ` by ${draft.updated_by}` : ""}` : "This is the Walkwel joining form. It's ready to use as it is."}</small>
        </div>
        <Button icon={PencilLine} onClick={() => onOpen({ mode: "edit" })}>
          Customise the form
        </Button>
        <Button variant="secondary" icon={Eye} onClick={() => onOpen({ mode: "preview" })}>
          See it as a candidate
        </Button>
      </section>
      <ol className="oa-form-sections">
        {form.sections.map((section, i) => {
          const Icon = sectionIcon(section.icon);
          const fields = section.fields.filter((f) => !f.hidden);
          return (
            <li key={section.id}>
              <button type="button" className={section.hidden ? "is-hidden" : ""} onClick={() => onOpen({ mode: "edit", section: section.id })}>
                <span className="oa-form-icon">
                  <Icon size={20} />
                </span>
                <b>
                  {i + 1}. {section.title}
                </b>
                <small>{section.hidden ? "Hidden from candidates" : fields.map((f) => f.label).join(", ")}</small>
                <em>
                  {plural(fields.length, "question")} <PencilLine size={14} />
                </em>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

// ---------------------------------------------------------------- choosing what to add

function AddMenu({ onAdd, onClose, asked }) {
  const [search, setSearch] = useState("");
  const words = search.trim().toLowerCase();
  const fits = (...texts) => !words || texts.some((t) => t.toLowerCase().includes(words));
  const kinds = Object.entries(KINDS).filter(([, k]) => fits(k.label, k.hint));
  const ready = READY_MADE.filter(([label, type]) => fits(label, KINDS[type].label) && !asked.has(label.toLowerCase()));
  const box = useRef(null);
  useEffect(() => {
    box.current?.querySelector("input")?.focus();
  }, []);
  return (
    <div className="oa-add-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        className="oa-add-menu"
        role="dialog"
        aria-label="Add a question"
        ref={box}
        onKeyDown={(e) => {
          if (e.key !== "Escape") return;
          e.preventDefault();
          e.stopPropagation();
          e.nativeEvent.stopImmediatePropagation();
          onClose();
        }}
      >
        <header>
          <label>
            <Search size={17} />
            <input value={search} placeholder="What do you want to ask for?" aria-label="Search kinds of question" onChange={(e) => setSearch(e.target.value)} />
          </label>
          <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
            <X size={19} />
          </button>
        </header>
        <div className="oa-add-body">
          {kinds.length > 0 && (
            <ul>
              {kinds.map(([type, { label, hint, icon: Icon }]) => (
                <li key={type}>
                  <button type="button" onClick={() => onAdd(newField(type))}>
                    <span>
                      <Icon size={18} />
                    </span>
                    <b>{label}</b>
                    <small>{hint}</small>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {ready.length > 0 && (
            <>
              <h4>Ready-made questions</h4>
              <div className="oa-ready">
                {ready.map(([label, type, extra]) => (
                  <button type="button" key={label} onClick={() => onAdd(newField(type, { label, ...structuredClone(extra) }))}>
                    <Plus size={14} /> {label}
                  </button>
                ))}
              </div>
            </>
          )}
          {!kinds.length && !ready.length && <p className="oa-note">Nothing matches. A short answer works for most questions.</p>}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- the builder

export default function FormBuilder({ start = {}, today, onClose, onSaved }) {
  const draft = useDraft("form");
  const form = draft.value;
  const [mode, setMode] = useState(start.mode || "edit"), // edit | preview
    [device, setDevice] = useState("desktop"),
    [active, setActive] = useState(start.section || form.sections[0]?.id || ""),
    [selected, setSelected] = useState(start.section ? "section" : ""), // "" (the form) | "section" | a field id
    [adding, setAdding] = useState(null), // where a new question goes: { section, at }
    [removing, setRemoving] = useState(null),
    [panel, setPanel] = useState(""); // on small screens: outline | settings
  const canvas = useRef(null);
  const section = form.sections.find((s) => s.id === active) || form.sections[0];
  const field = section?.fields.find((f) => f.id === selected) || null;
  const problems = Array.isArray(draft.problems.form) ? draft.problems.form : [];
  const has = (id) => problems.some((p) => p.field === id || (p.section === id && !p.field));
  const partsOf = (sectionId, fieldId) => Object.fromEntries(problems.filter((p) => p.section === sectionId && p.field === fieldId && p.part).map((p) => [p.part, p.message]));

  const setForm = (change, tag) => draft.set((f) => change(f), tag);
  // A message goes away once the part it is about is edited; saving checks everything again.
  const fixed = (sectionId, fieldId, parts) => {
    const left = problems.filter((p) => !(p.section === sectionId && p.field === fieldId && (!parts || parts.includes(p.part))));
    if (left.length < problems.length) draft.setProblems({ ...draft.problems, form: left }, left.length ? draft.error : "");
  };
  const setSection = (id, changes, tag) => setForm((f) => ({ ...f, sections: f.sections.map((s) => (s.id === id ? { ...s, ...(typeof changes === "function" ? changes(s) : changes) } : s)) }), tag);
  const setField = (id, change, tag) => setSection(section.id, (s) => ({ fields: s.fields.map((x) => (x.id === id ? change(x) : x)) }), tag);
  const choose = (sectionId, what = "section") => {
    setActive(sectionId);
    setSelected(what);
    if (what) setPanel("settings");
  };
  const addField = (made) => {
    const at = adding.at;
    setSection(adding.section, (s) => ({ fields: [...s.fields.slice(0, at), made, ...s.fields.slice(at)] }));
    choose(adding.section, made.id);
    setAdding(null);
    requestAnimationFrame(() => requestAnimationFrame(() => canvas.current?.querySelector(".oa-hit.on")?.scrollIntoView({ block: "center", behavior: "smooth" })));
  };
  const addSection = () => {
    const made = newSection();
    setForm((f) => ({ ...f, sections: [...f.sections, made] }));
    choose(made.id);
  };
  const removeField = (id) => {
    setSection(section.id, (s) => ({ fields: s.fields.filter((x) => x.id !== id) }));
    setSelected("section");
  };
  const removeSection = (id) => {
    const index = form.sections.findIndex((s) => s.id === id);
    const next = form.sections[index + 1] || form.sections[index - 1];
    setForm((f) => ({ ...f, sections: f.sections.filter((s) => s.id !== id) }));
    setActive(next?.id || "");
    setSelected("");
    setRemoving(null);
  };
  const shift = (id, by) => setSection(section.id, (s) => ({ fields: move(s.fields, s.fields.findIndex((x) => x.id === id), s.fields.findIndex((x) => x.id === id) + by) }));
  const moveTo = (id, target) => {
    if (target === section.id) return;
    setForm((f) => {
      const item = f.sections.flatMap((s) => s.fields).find((x) => x.id === id);
      return { ...f, sections: f.sections.map((s) => (s.fields.some((x) => x.id === id) ? { ...s, fields: s.fields.filter((x) => x.id !== id) } : s.id === target ? { ...s, fields: [...s.fields, item] } : s)) };
    });
    choose(target, id);
  };
  const sectionDrag = useDrag("section", (from, to, after) => setForm((f) => ({ ...f, sections: reorder(f.sections, from, to, after) })));
  const fieldDrag = useDrag("field", (from, to, after) => setSection(section.id, (s) => ({ fields: reorder(s.fields, from, to, after) })));

  // Another section, mode or screen size starts at its top.
  useEffect(() => {
    if (canvas.current) canvas.current.scrollTop = 0;
  }, [active, mode, device]);
  // Undo can take away what was selected.
  useEffect(() => {
    if (!form.sections.some((s) => s.id === active)) setActive(form.sections[0]?.id || "");
  }, [form.sections, active]);

  // ---- preview: a candidate's own journey, with answers that go nowhere
  const shown = useMemo(() => visible(form), [form]);
  const [answers, setAnswers] = useState({}),
    [files, setFiles] = useState({}),
    [step, setStep] = useState(""),
    [begun, setBegun] = useState(false),
    [sent, setSent] = useState(false);
  useEffect(() => {
    if (mode !== "preview") return;
    setAnswers(startAnswers(shown, SAMPLE));
    setFiles({});
    setSent(false);
    setBegun(Boolean(start.section) || selected !== "");
    setStep(shown.sections.some((s) => s.id === active) ? active : shown.sections[0]?.id || "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);
  const canvasAnswers = useMemo(() => startAnswers(form, SAMPLE), [form]);
  const pretendUpload = (f, list) =>
    setFiles((all) => ({
      ...all,
      [f.id]: [...(all[f.id] || []), ...list.map((x, i) => ({ id: `${x.name}-${Date.now()}-${i}`, name: x.name, size: x.size, kind: "" }))],
    }));

  const tools = ({ section: s, field: f }) => {
    if (!f)
      return (
        <button type="button" className={`oa-hit head${selected === "section" ? " on" : ""}`} aria-label={`Edit the section ${s.title}`} onClick={() => choose(s.id)}>
          <span>
            <PencilLine size={13} /> Edit section
          </span>
        </button>
      );
    const index = s.fields.findIndex((x) => x.id === f.id);
    return (
      <>
        <button
          type="button"
          className={`oa-hit${selected === f.id ? " on" : ""}${has(f.id) ? " bad" : ""}`}
          aria-label={`Edit ${f.label || "this question"}`}
          aria-pressed={selected === f.id}
          onClick={() => choose(s.id, f.id)}
          {...fieldDrag.grip(f.id)}
          {...fieldDrag.props(f.id)}
        >
          <span>
            <GripVertical size={13} /> {f.hidden ? "Hidden" : KINDS[f.type].label}
          </span>
        </button>
        {selected === f.id && (
          <span className="oa-hit-tools">
            <button type="button" aria-label="Move up" disabled={!index} onClick={() => shift(f.id, -1)}>
              <ArrowUp size={15} />
            </button>
            <button type="button" aria-label="Move down" disabled={index === s.fields.length - 1} onClick={() => shift(f.id, 1)}>
              <ArrowDown size={15} />
            </button>
            <button type="button" aria-label="Duplicate" onClick={() => setSection(s.id, (x) => ({ fields: [...x.fields.slice(0, index + 1), copyField(f), ...x.fields.slice(index + 1)] }))}>
              <Copy size={14} />
            </button>
            <button type="button" aria-label={f.hidden ? "Show" : "Hide"} onClick={() => setField(f.id, (x) => ({ ...x, hidden: !x.hidden }))}>
              {f.hidden ? <Eye size={15} /> : <EyeOff size={15} />}
            </button>
            <button type="button" aria-label="Remove" onClick={() => removeField(f.id)}>
              <Trash2 size={14} />
            </button>
            <button type="button" className="plus" aria-label="Add a question below" onClick={() => setAdding({ section: s.id, at: index + 1 })}>
              <Plus size={15} />
            </button>
          </span>
        )}
      </>
    );
  };

  const edit = mode === "edit";
  return (
    <FullScreen label="Form builder" onClose={onClose} className={`oa-builder ${mode}`}>
      <header className="oa-fullbar">
        <div>
          <Choice
            label="View"
            value={mode}
            onChange={setMode}
            options={[
              { key: "edit", text: "Edit", icon: PencilLine },
              { key: "preview", text: "Preview", icon: Eye },
            ]}
          />
          <Choice
            label="Screen size"
            value={device}
            onChange={setDevice}
            options={[
              { key: "desktop", icon: Monitor, title: "Computer" },
              { key: "phone", icon: Smartphone, title: "Phone" },
            ]}
          />
        </div>
        <DraftBar draft={draft} what="the form" onSaved={onSaved} onFailed={(e) => {
          const first = Array.isArray(e.detail?.fields?.form) && e.detail.fields.form.find((p) => p.section);
          setMode("edit");
          if (first) choose(first.section, first.field || "section");
        }} />
        <button type="button" className="icon-btn" aria-label="Close the builder" onClick={onClose}>
          <X size={21} />
        </button>
      </header>
      <DraftProblems draft={draft} />

      <div className="oa-build">
        {edit && (
          <aside className={`oa-outline${panel === "outline" ? " shown" : ""}`}>
            <button type="button" className={`oa-outline-form${selected === "" ? " on" : ""}`} onClick={() => { setSelected(""); setPanel("settings"); }}>
              <Settings2 size={16} /> Title and welcome text
            </button>
            <h3>Sections</h3>
            <ol>
              {form.sections.map((s, i) => {
                const Icon = sectionIcon(s.icon);
                const into = fieldDrag.into(`into-${s.id}`, (id) => moveTo(id, s.id));
                return (
                  <li key={s.id} {...sectionDrag.props(s.id)}>
                    <div {...into} className={`${s.id === section?.id ? "on" : ""}${s.hidden ? " is-hidden" : ""}`}>
                      <span className="oa-grip" {...sectionDrag.grip(s.id)} aria-hidden="true">
                        <GripVertical size={14} />
                      </span>
                      <button type="button" onClick={() => { choose(s.id); setPanel(""); }}>
                        <Icon size={16} />
                        <span>
                          <b>{s.title || "Untitled section"}</b>
                          <small>{s.hidden ? "Hidden" : plural(s.fields.filter((f) => !f.hidden).length, "question")}</small>
                        </span>
                        {(has(s.id) || s.fields.some((f) => has(f.id))) && <CircleAlert size={15} className="oa-bad" aria-label="Needs fixing" />}
                      </button>
                      <button type="button" className="icon-btn" aria-label={`Move ${s.title} up`} disabled={!i} onClick={() => setForm((f) => ({ ...f, sections: move(f.sections, i, i - 1) }))}>
                        <ArrowUp size={14} />
                      </button>
                      <button type="button" className="icon-btn" aria-label={`Move ${s.title} down`} disabled={i === form.sections.length - 1} onClick={() => setForm((f) => ({ ...f, sections: move(f.sections, i, i + 1) }))}>
                        <ArrowDown size={14} />
                      </button>
                    </div>
                  </li>
                );
              })}
            </ol>
            <button type="button" className="oa-add-line" onClick={addSection}>
              <Plus size={16} /> Add a section
            </button>
          </aside>
        )}

        <div className="oa-canvas" ref={canvas}>
          <div className={`oa-sheet ob-box ${device}`}>
            {edit ? (
              section ? (
                <>
                  <FormFlow form={form} answers={canvasAnswers} onAnswer={() => {}} files={{}} uploads={{}} onUpload={() => {}} onCancelUpload={() => {}} onRemoveFile={() => {}} today={today} step={section.id} onStep={() => {}} onSubmit={() => {}} preview renderTools={tools} />
                  <button type="button" className="oa-add-here" onClick={() => setAdding({ section: section.id, at: section.fields.length })}>
                    <Plus size={18} /> Add a question to {section.title || "this section"}
                  </button>
                </>
              ) : (
                <div className="oa-none">
                  <FileText size={28} />
                  <b>This form is empty</b>
                  <span>Add a section to begin.</span>
                  <Button icon={Plus} onClick={addSection}>
                    Add a section
                  </Button>
                </div>
              )
            ) : (
              <>
                <p className="oa-preview-note">This is what candidates see. Try it: nothing you type here is saved or sent.</p>
                {sent ? (
                  <div className="oa-none">
                    <ListChecks size={30} />
                    <b>This is where the ending page appears</b>
                    <span>See it in the Ending page tab.</span>
                    <Button variant="secondary" onClick={() => setSent(false)}>
                      Back to the form
                    </Button>
                  </div>
                ) : !shown.sections.length ? (
                  <div className="oa-none">
                    <b>Nothing to show yet</b>
                    <span>Every question is hidden.</span>
                  </div>
                ) : begun ? (
                  <FormFlow
                    form={shown}
                    answers={answers}
                    onAnswer={(id, value) => setAnswers((a) => ({ ...a, [id]: value }))}
                    files={files}
                    uploads={{}}
                    onUpload={pretendUpload}
                    onCancelUpload={() => {}}
                    onRemoveFile={(f, file) => setFiles((all) => ({ ...all, [f.id]: all[f.id].filter((x) => x.id !== file.id) }))}
                    today={today}
                    step={step}
                    onStep={(id) => {
                      setStep(id);
                      if (form.sections.some((s) => s.id === id)) {
                        setActive(id); // switching back to Edit lands on the same section
                        setSelected("section");
                      }
                    }}
                    onSubmit={() => setSent(true)}
                    deadlineText="Thu, 14 Jan 2027, 6:00 PM IST"
                    preview
                  />
                ) : (
                  <Welcome firstName="Asha" form={shown} deadlineText="Thu, 14 Jan 2027, 6:00 PM IST" onStart={() => setBegun(true)} />
                )}
              </>
            )}
          </div>
        </div>

        {edit && (
          <aside className={`oa-settings${panel === "settings" ? " shown" : ""}`}>
            <button type="button" className="icon-btn oa-settings-close" aria-label="Close settings" onClick={() => setPanel("")}>
              <X size={18} />
            </button>
            {field ? (
              <>
                <h3>Question settings</h3>
                <FieldInspector
                  key={field.id}
                  field={field}
                  form={form}
                  sectionId={section.id}
                  today={today}
                  problems={partsOf(section.id, field.id)}
                  onChange={(changes, tag) => {
                    setField(field.id, (x) => ({ ...x, ...changes }), tag);
                    fixed(section.id, field.id, Object.keys(changes));
                  }}
                  onReplace={(next) => {
                    setField(field.id, () => next);
                    fixed(section.id, field.id);
                  }}
                  onMoveTo={(target) => moveTo(field.id, target)}
                  onUp={section.fields[0].id !== field.id ? () => shift(field.id, -1) : undefined}
                  onDown={section.fields.at(-1).id !== field.id ? () => shift(field.id, 1) : undefined}
                  onCopy={() => setSection(section.id, (s) => ({ fields: s.fields.flatMap((x) => (x.id === field.id ? [x, copyField(x)] : [x])) }))}
                  onRemove={() => removeField(field.id)}
                />
              </>
            ) : selected === "section" && section ? (
              <>
                <h3>Section settings</h3>
                {problems.filter((p) => p.section === section.id && !p.field && p.part !== "title").map((p, i) => (
                  <Problem key={i}>{p.message}</Problem>
                ))}
                <Entry label="Section title" problem={partsOf(section.id, "").title}>
                  <input value={section.title} maxLength={80} onChange={(e) => {
                    setSection(section.id, { title: e.target.value }, `${section.id}.title`);
                    fixed(section.id, "", ["title"]);
                  }} />
                </Entry>
                <Entry label="Text under the title">
                  <textarea rows={3} value={section.description} maxLength={400} onChange={(e) => setSection(section.id, { description: e.target.value }, `${section.id}.description`)} />
                </Entry>
                <div className="oa-entry">
                  <div className="oa-entry-label">
                    <span>Icon</span>
                  </div>
                  <div className="oa-icon-choice" role="radiogroup" aria-label="Icon">
                    {Object.entries(SECTION_ICONS).map(([key, Icon]) => (
                      <button key={key} type="button" role="radio" aria-checked={section.icon === key} aria-label={key.replace("-", " ")} className={section.icon === key ? "on" : ""} onClick={() => setSection(section.id, { icon: key })}>
                        <Icon size={18} />
                      </button>
                    ))}
                  </div>
                </div>
                <div className="oa-switches">
                  <Switch icon={EyeOff} label="Hide this section" hint="Keeps it here without showing it to candidates." checked={Boolean(section.hidden)} onChange={(hidden) => setSection(section.id, { hidden })} />
                </div>
                <Button variant="secondary" icon={Plus} onClick={() => setAdding({ section: section.id, at: section.fields.length })}>
                  Add a question
                </Button>
                <Button variant="ghost" className="oa-danger-text" icon={Trash2} onClick={() => (section.fields.length ? setRemoving(section) : removeSection(section.id))}>
                  Remove this section
                </Button>
              </>
            ) : (
              <>
                <h3>Title and welcome text</h3>
                <p className="oa-note">Candidates see this once, right after they verify their email.</p>
                <Entry label="Form title" hint="Printed on the PDF of each filled form." problem={partsOf("", "").title}>
                  <input value={form.title} maxLength={120} onChange={(e) => {
                    setForm((f) => ({ ...f, title: e.target.value }), "title");
                    fixed("", "", ["title"]);
                  }} />
                </Entry>
                <Entry label="Welcome text">
                  <textarea rows={5} value={form.intro} maxLength={1000} onChange={(e) => setForm((f) => ({ ...f, intro: e.target.value }), "intro")} />
                </Entry>
                <Entry label="Privacy promise">
                  <textarea rows={5} value={form.privacy} maxLength={1000} onChange={(e) => setForm((f) => ({ ...f, privacy: e.target.value }), "privacy")} />
                </Entry>
              </>
            )}
          </aside>
        )}
      </div>
      {edit && (
        <nav className="oa-build-tabs" aria-label="Builder panels">
          <button type="button" onClick={() => setPanel(panel === "outline" ? "" : "outline")}>
            <ListChecks size={18} /> Sections
          </button>
          <button type="button" onClick={() => section && setAdding({ section: section.id, at: section.fields.length })}>
            <Plus size={18} /> Add
          </button>
          <button type="button" onClick={() => setPanel(panel === "settings" ? "" : "settings")}>
            <Settings2 size={18} /> Settings
          </button>
        </nav>
      )}
      {adding && <AddMenu onAdd={addField} onClose={() => setAdding(null)} asked={new Set(form.sections.flatMap((s) => s.fields).map((f) => f.label.toLowerCase()))} />}
      {removing && (
        <Confirm title={`Remove “${removing.title}”?`} action="Remove section" danger icon={Trash2} onClose={() => setRemoving(null)} onConfirm={() => removeSection(removing.id)}>
          Its {plural(removing.fields.length, "question")} will go too. Forms already submitted keep their answers. You can undo this until you close the page.
        </Confirm>
      )}
    </FullScreen>
  );
}
