// Everything HR can change about one question.
import React, { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, ChevronDown, Copy, EyeOff, Plus, Trash2, X } from "lucide-react";
import FormField from "../../onboarding/FormField";
import { emptyRow, emptyValue } from "../../onboarding/rules";
import { COLUMN_KINDS, FORMATS, KINDS, PREFILLS, convert, newColumn } from "./fields";
import { Choice, Entry, Problem, Stepper, Switch, move } from "./parts";

const WIDTHS = [
  { key: "full", text: "Full" },
  { key: "half", text: "½", title: "Half" },
  { key: "third", text: "⅓", title: "A third" },
  { key: "quarter", text: "¼", title: "A quarter" },
];
const texty = (type) => ["text", "textarea", "signature"].includes(type);

// A number typed freely: the form only changes when it is a real number (or empty, when that's allowed).
function NumberInput({ value, onChange, min, max, empty = false, ...rest }) {
  const [draft, setDraft] = useState(value ?? "");
  useEffect(() => setDraft((d) => (Number(d) === value && d !== "" ? d : (value ?? ""))), [value]);
  return (
    <input
      {...rest}
      inputMode="decimal"
      value={draft}
      onChange={(e) => {
        const text = e.target.value.trim();
        setDraft(e.target.value);
        if (!text) return empty && onChange(null);
        const number = Number(text);
        return Number.isFinite(number) && (min == null || number >= min) && (max == null || number <= max) && onChange(number);
      }}
      onBlur={() => setDraft(value ?? "")}
    />
  );
}

function Options({ options, onChange, problem }) {
  const list = useRef(null);
  const set = (index, value) => onChange(options.map((o, i) => (i === index ? value : o)), `option-${index}`);
  const add = (at) => {
    onChange([...options.slice(0, at), "", ...options.slice(at)]);
    requestAnimationFrame(() => requestAnimationFrame(() => list.current?.querySelectorAll("input")[at]?.focus()));
  };
  return (
    <div className="oa-options" ref={list}>
      <span className="oa-group-label">Choices</span>
      {options.map((option, i) => (
        <div key={i}>
          <input
            aria-label={`Choice ${i + 1}`}
            value={option}
            maxLength={120}
            onChange={(e) => set(i, e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                add(i + 1);
              }
            }}
            onPaste={(e) => {
              // A pasted column becomes one choice per line.
              const lines = e.clipboardData.getData("text").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
              if (lines.length < 2) return;
              e.preventDefault();
              onChange([...options.slice(0, i), ...(option ? [option] : []), ...lines, ...options.slice(i + 1)].slice(0, 60));
            }}
          />
          <button type="button" className="icon-btn" aria-label={`Move choice ${i + 1} up`} disabled={!i} onClick={() => onChange(move(options, i, i - 1))}>
            <ArrowUp size={14} />
          </button>
          <button type="button" className="icon-btn" aria-label={`Remove choice ${i + 1}`} disabled={options.length < 2} onClick={() => onChange(options.filter((_, x) => x !== i))}>
            <X size={15} />
          </button>
        </div>
      ))}
      <button type="button" className="oa-add-line" onClick={() => add(options.length)}>
        <Plus size={15} /> Add a choice
      </button>
      <Problem>{problem}</Problem>
    </div>
  );
}

function Columns({ field, onChange, problem, fieldProblems }) {
  const [open, setOpen] = useState("");
  const { fields } = field;
  const set = (index, next, tag) => onChange({ fields: fields.map((c, i) => (i === index ? next : c)) }, tag);
  return (
    <div className="oa-columns">
      <span className="oa-group-label">Questions in each {field.item_label || "entry"}</span>
      {fields.map((column, i) => {
        const { icon: Icon, label } = KINDS[column.type];
        const shown = open === column.id;
        return (
          <div key={column.id} className={shown ? "open" : ""}>
            <div>
              <button type="button" aria-expanded={shown} onClick={() => setOpen(shown ? "" : column.id)}>
                <Icon size={15} />
                <span>
                  <b>{column.label || "No label"}</b>
                  <small>
                    {label}
                    {column.required === false ? " · optional" : ""}
                  </small>
                </span>
                <ChevronDown size={16} />
              </button>
              <button type="button" className="icon-btn" aria-label={`Move ${column.label} up`} disabled={!i} onClick={() => onChange({ fields: move(fields, i, i - 1) })}>
                <ArrowUp size={14} />
              </button>
              <button type="button" className="icon-btn" aria-label={`Remove ${column.label}`} disabled={fields.length < 2} onClick={() => onChange({ fields: fields.filter((c) => c.id !== column.id) })}>
                <Trash2 size={14} />
              </button>
            </div>
            {shown && <FieldInspector field={column} column onChange={(changes, tag) => set(i, { ...column, ...changes }, tag)} onReplace={(next) => set(i, next)} problems={fieldProblems} />}
          </div>
        );
      })}
      {fields.length < 12 && (
        <button
          type="button"
          className="oa-add-line"
          onClick={() => {
            const column = newColumn();
            onChange({ fields: [...fields, column] });
            setOpen(column.id);
          }}
        >
          <Plus size={15} /> Add a question to each {field.item_label || "entry"}
        </button>
      )}
      <Problem>{problem}</Problem>
    </div>
  );
}

// The starting answer is entered with the question itself, so it can only be one the question accepts.
function StartingAnswer({ field, onChange, today, problem }) {
  const list = field.type === "list";
  const asked = { ...field, required: false, allow_na: false, locked: false, same_as: "", help: "", width: "full", label: list ? "Rows to start with" : "Starting answer", hidden: false };
  const value = list ? (field.default || []).map((row) => ({ ...emptyRow(field), ...row })) : (field.default ?? emptyValue(field));
  if (list) {
    asked.min_rows = 0;
    asked.fields = field.fields.map((c) => ({ ...c, required: false, allow_na: false, help: "" }));
  }
  const tidy = (next) =>
    list ? next.map((row) => Object.fromEntries(Object.entries(row).filter(([, v]) => v !== "" && !(Array.isArray(v) && !v.length)))) : next;
  return (
    <div className="oa-starting ob-box">
      <FormField field={asked} value={value} onChange={(next) => onChange(tidy(next))} today={today} />
      <Problem>{problem}</Problem>
    </div>
  );
}

export default function FieldInspector({ field, onChange, onReplace, column = false, form, sectionId, onMoveTo, onCopy, onRemove, onUp, onDown, problems = {}, today = "" }) {
  const { type } = field;
  const set = (key, tag = key) => (value) => onChange({ [key]: value }, `${field.id}.${tag}`);
  const typed = (key) => ({ value: field[key] ?? "", onChange: (e) => set(key)(e.target.value) });
  const answers = !["note"].includes(type);
  const sources = !column && ["text", "textarea", "phone", "email"].includes(type) && form ? form.sections.flatMap((s) => s.fields).filter((f) => f.id !== field.id && f.type === type) : [];
  const label = useRef(null);
  useEffect(() => {
    if (field.label === "New question") label.current?.querySelector("input")?.select();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [field.id]);
  return (
    <div className={`oa-inspector${column ? " nested" : ""}`} ref={label}>
      {!column && (
        <div className="oa-inspector-actions">
          <button type="button" className="icon-btn" aria-label="Move up" title="Move up" disabled={!onUp} onClick={onUp}>
            <ArrowUp size={17} />
          </button>
          <button type="button" className="icon-btn" aria-label="Move down" title="Move down" disabled={!onDown} onClick={onDown}>
            <ArrowDown size={17} />
          </button>
          <button type="button" className="icon-btn" aria-label="Duplicate" title="Duplicate" onClick={onCopy}>
            <Copy size={16} />
          </button>
          <button type="button" className="icon-btn danger" aria-label="Remove this question" title="Remove this question" onClick={onRemove}>
            <Trash2 size={16} />
          </button>
        </div>
      )}
      <Entry label={type === "note" ? "Heading" : type === "consent" ? "Words beside the tick box" : "Question"} problem={problems.label}>
        <input {...typed("label")} maxLength={200} />
      </Entry>
      <Entry label="Kind of answer" hint={KINDS[type].hint} problem={problems.type}>
        <select value={type} onChange={(e) => onReplace(convert(field, e.target.value, column))}>
          {(column ? COLUMN_KINDS : Object.keys(KINDS)).map((key) => (
            <option key={key} value={key}>
              {KINDS[key].label}
            </option>
          ))}
        </select>
      </Entry>

      {(type === "note" || type === "consent") && (
        <Entry label={type === "note" ? "What candidates read" : "What they agree to"} problem={problems.text}>
          <textarea rows={6} {...typed("text")} />
        </Entry>
      )}
      {["select", "radio", "checkboxes"].includes(type) && <Options options={field.options} problem={problems.options} onChange={(options, tag = "") => onChange({ options }, tag && `${field.id}.${tag}`)} />}
      {type === "file" && (
        <>
          <fieldset className="oa-accept">
            <legend>Files they can upload</legend>
            {[
              ["pdf", "PDF"],
              ["image", "Photo (JPG, PNG)"],
              ["word", "Word"],
            ].map(([key, name]) => {
              const on = field.accept.includes(key);
              return (
                <label key={key} className={on ? "on" : ""}>
                  <input type="checkbox" checked={on} disabled={on && field.accept.length === 1} onChange={() => set("accept")(on ? field.accept.filter((a) => a !== key) : [...field.accept, key])} />
                  {name}
                </label>
              );
            })}
            <Problem>{problems.accept}</Problem>
          </fieldset>
          <div className="oa-pair">
            <Entry label="Largest size, per file">
              <Stepper label="Largest size" value={field.max_mb} min={1} max={10} unit="MB" onChange={set("max_mb")} />
            </Entry>
            <Entry label="Most files">
              <Stepper label="Most files" value={field.max_files} min={1} max={10} unit={field.max_files === 1 ? "file" : "files"} onChange={set("max_files")} />
            </Entry>
          </div>
        </>
      )}
      {type === "list" && (
        <>
          <Entry label="What each entry is called" hint={`Used on the button: “Add another ${field.item_label || "entry"}”.`}>
            <input {...typed("item_label")} maxLength={60} />
          </Entry>
          <div className="oa-pair">
            <Entry label="At least" problem={problems.min_rows}>
              <Stepper label="Fewest entries" value={field.min_rows} min={1} max={field.max_rows} onChange={set("min_rows")} />
            </Entry>
            <Entry label="At most">
              <Stepper label="Most entries" value={field.max_rows} min={field.min_rows} max={30} onChange={set("max_rows")} />
            </Entry>
          </div>
          <Columns field={field} onChange={onChange} problem={problems.fields} fieldProblems={{}} />
        </>
      )}

      {answers && (
        <div className="oa-switches">
          <Switch label="Required" hint={field.required === false ? "Candidates can leave this empty." : "Candidates must answer before submitting."} checked={field.required !== false} onChange={set("required")} />
          {!["consent", "signature"].includes(type) && (
            <Switch label="Allow “Not applicable”" hint="They can tick a box instead of answering." checked={Boolean(field.allow_na)} onChange={(on) => onChange({ allow_na: on, na_label: field.na_label || "Not applicable" })} />
          )}
        </div>
      )}
      {field.allow_na && (
        <Entry label="Words on that box">
          <input {...typed("na_label")} maxLength={80} placeholder="Not applicable" />
        </Entry>
      )}
      {type !== "note" && (
        <Entry label="Help text" hint="A short hint under the question.">
          <input {...typed("help")} maxLength={400} />
        </Entry>
      )}
      {["text", "textarea", "email", "phone", "number", "select", "signature"].includes(type) && (
        <Entry label="Example inside the box">
          <input {...typed("placeholder")} maxLength={160} />
        </Entry>
      )}
      {!["list", "consent", "note"].includes(type) && (
        <div className="oa-entry">
          <div className="oa-entry-label">
            <span>Width</span>
          </div>
          <Choice label="Width" value={field.width || "full"} onChange={set("width")} options={WIDTHS} />
        </div>
      )}

      {(texty(type) || type === "number" || type === "date") && (
        <details className="oa-rules" open={Boolean(problems.min_length || problems.min) || undefined}>
          <summary>
            What counts as a good answer <ChevronDown size={16} />
          </summary>
          {type === "text" && (
            <Entry label="Must look like">
              <select {...typed("format")}>
                {FORMATS.map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
            </Entry>
          )}
          {texty(type) && (
            <div className="oa-pair">
              <Entry label="Fewest characters" problem={problems.min_length}>
                <NumberInput value={field.min_length} min={0} max={5000} onChange={(n) => set("min_length")(Math.round(n))} />
              </Entry>
              <Entry label="Most characters">
                <NumberInput value={field.max_length} min={1} max={5000} onChange={(n) => set("max_length")(Math.round(n))} />
              </Entry>
            </div>
          )}
          {type === "number" && (
            <>
              <div className="oa-pair">
                <Entry label="Smallest" problem={problems.min}>
                  <NumberInput empty value={field.min} onChange={set("min")} placeholder="Any" />
                </Entry>
                <Entry label="Largest">
                  <NumberInput empty value={field.max} onChange={set("max")} placeholder="Any" />
                </Entry>
              </div>
              <Switch label="Whole numbers only" checked={Boolean(field.whole)} onChange={set("whole")} />
            </>
          )}
          {type === "date" && (
            <Entry label="Dates allowed">
              <select value={field.date_rule || "any"} onChange={(e) => set("date_rule")(e.target.value)}>
                <option value="any">Any date</option>
                <option value="past">Only past dates</option>
                <option value="future">Today or later</option>
              </select>
            </Entry>
          )}
        </details>
      )}

      {!column && !["file", "consent", "signature", "note"].includes(type) && (
        <details className="oa-rules" open={Boolean(problems.default) || undefined}>
          <summary>
            Fill it in for them <ChevronDown size={16} />
          </summary>
          {field.prefill !== undefined && (
            <Entry label="Start with what we know">
              <select value={field.prefill || ""} onChange={(e) => onChange({ prefill: e.target.value, locked: e.target.value ? field.locked : false })}>
                {PREFILLS.map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
            </Entry>
          )}
          {field.prefill && <Switch label="Lock it" hint="Candidates see it but can't change it." checked={Boolean(field.locked)} onChange={set("locked")} />}
          {!field.prefill && <StartingAnswer field={field} today={today} problem={problems.default} onChange={(value) => onChange({ default: value }, `${field.id}.default`)} />}
          {sources.length > 0 && (
            <Entry label="Offer “Same as…”" hint="A button that copies another answer.">
              <select value={field.same_as || ""} onChange={(e) => set("same_as")(e.target.value)}>
                <option value="">No</option>
                {sources.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.label}
                  </option>
                ))}
              </select>
            </Entry>
          )}
        </details>
      )}
      {!column && (
        <div className="oa-switches">
          <Switch icon={EyeOff} label="Hide from candidates" hint="Keeps the question here without asking it." checked={Boolean(field.hidden)} onChange={set("hidden")} />
        </div>
      )}
      {!column && form.sections.length > 1 && (
        <Entry label="Section">
          <select value={sectionId} onChange={(e) => onMoveTo(e.target.value)}>
            {form.sections.map((s) => (
              <option key={s.id} value={s.id}>
                {s.title || "Untitled section"}
              </option>
            ))}
          </select>
        </Entry>
      )}
    </div>
  );
}
