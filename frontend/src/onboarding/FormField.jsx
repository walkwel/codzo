// One question of the onboarding form, whatever its kind. The candidate's page and the form
// builder's preview both draw their fields with this, so HR sees exactly what candidates see.
import React, { useId, useRef, useState } from "react";
import {
  Camera,
  Check,
  CheckCircle2,
  CircleAlert,
  Copy,
  Eye,
  FileText,
  Image as ImageIcon,
  LockKeyhole,
  Plus,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import { acceptTypes, acceptWords, checkField, emptyRow, emptyValue, isEmpty, isNa, NA, settle } from "./rules";

const sizeText = (bytes) => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);
const dayBefore = (iso) => {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
};

// Draws the control for a single answer (everything except lists, files and consent).
function Control({ field, value, onChange, onBlur, id, describedBy, invalid, today, disabled, labelId }) {
  const text = isNa(value) ? "" : value;
  const common = {
    id,
    disabled,
    onBlur,
    "aria-invalid": invalid || undefined,
    "aria-describedby": describedBy,
    "aria-required": field.required !== false || undefined,
  };
  if (field.type === "textarea")
    return (
      <textarea
        {...common}
        rows={3}
        value={text}
        placeholder={field.placeholder || ""}
        maxLength={(field.max_length || 2000) + 200}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  if (field.type === "select")
    return (
      <select {...common} value={text} className={text ? "" : "ob-unset"} onChange={(e) => onChange(e.target.value)}>
        <option value="">{field.placeholder || "Choose…"}</option>
        {field.options.map((o) => (
          <option key={o}>{o}</option>
        ))}
      </select>
    );
  if (field.type === "radio" || field.type === "checkboxes") {
    const many = field.type === "checkboxes";
    const chosen = many ? (Array.isArray(value) ? value : []) : [text];
    return (
      <div className="ob-choices" role={many ? "group" : "radiogroup"} aria-labelledby={labelId} aria-describedby={describedBy} onBlur={onBlur}>
        {field.options.map((option, index) => {
          const on = chosen.includes(option);
          return (
            <label key={option} className={`ob-choice${on ? " on" : ""}${disabled ? " off" : ""}`}>
              <input
                type={many ? "checkbox" : "radio"}
                id={index ? undefined : id}
                name={id}
                checked={on}
                disabled={disabled}
                onChange={() => onChange(many ? (on ? chosen.filter((x) => x !== option) : [...chosen, option]) : option)}
              />
              {on && <Check size={14} />}
              <span>{option}</span>
            </label>
          );
        })}
      </div>
    );
  }
  const kinds = { email: "email", phone: "tel", date: "date" };
  return (
    <input
      {...common}
      type={kinds[field.type] || "text"}
      inputMode={field.type === "number" ? "decimal" : ["digits", "aadhaar", "pincode"].includes(field.format) ? "numeric" : undefined}
      className={field.type === "signature" ? "ob-signature-input" : field.type === "date" && !text ? "ob-unset" : undefined}
      value={text}
      placeholder={field.placeholder || (field.type === "signature" ? "Your full name" : "")}
      autoComplete={field.type === "signature" ? "off" : undefined}
      min={field.type === "date" ? (field.date_rule === "future" ? today : "1900-01-01") : undefined}
      max={field.type === "date" ? (field.date_rule === "past" && today ? dayBefore(today) : "2100-12-31") : undefined}
      maxLength={field.type === "date" ? undefined : (field.max_length || 200) + 60}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

function Problem({ id, children }) {
  return children ? (
    <p className="ob-problem" id={id}>
      <CircleAlert size={14} />
      <span>{children}</span>
    </p>
  ) : null;
}

function NotApplicable({ field, value, onChange, disabled, name }) {
  if (!field.allow_na) return null;
  const on = isNa(value);
  return (
    <label className={`ob-na${on ? " on" : ""}`}>
      <input type="checkbox" checked={on} disabled={disabled} aria-label={`${field.na_label}: ${name || field.label}`} onChange={() => onChange(on ? emptyValue(field) : NA)} />
      <i>{on && <Check size={11} strokeWidth={3} />}</i>
      <span>{field.na_label || "Not applicable"}</span>
    </label>
  );
}

// ---------------------------------------------------------------- lists: rows people can add to

function ListField({ field, value, onChange, problems, shown, onTouch, today, disabled, baseId }) {
  const rows = Array.isArray(value) ? value : [];
  const last = useRef(null);
  const setRow = (index, id, next) => onChange(rows.map((row, i) => (i === index ? { ...row, [id]: next } : row)));
  const add = () => {
    onChange([...rows, emptyRow(field)]);
    requestAnimationFrame(() => requestAnimationFrame(() => last.current?.querySelector("input, select, textarea")?.focus()));
  };
  return (
    <div className="ob-list">
      {rows.map((row, index) => (
        <div className="ob-row" key={index} ref={index === rows.length - 1 ? last : null}>
          <div className="ob-row-head">
            <span className="ob-row-number">{index + 1}</span>
            <b>
              {field.item_label[0].toUpperCase() + field.item_label.slice(1)} {index + 1}
            </b>
            {rows.length > field.min_rows && !disabled && (
              <button type="button" className="ob-row-remove" aria-label={`Remove ${field.item_label} ${index + 1}`} onClick={() => onChange(rows.filter((_, i) => i !== index))}>
                <Trash2 size={15} />
                <span>Remove</span>
              </button>
            )}
          </div>
          <div className="ob-grid">
            {field.fields.map((column) => {
              const where = `${index}.${column.id}`;
              const id = `${baseId}-${index}-${column.id}`;
              const problem = shown(where) ? problems[where] : "";
              const cell = row[column.id];
              return (
                <div key={column.id} className={`ob-field w-${column.width || "full"}${problem ? " bad" : ""}`} data-field={`${field.id}.${where}`}>
                  <label className="ob-label" htmlFor={id} id={`${id}-label`}>
                    <span>{column.label}</span>
                    {column.required !== false && <em aria-hidden="true">*</em>}
                  </label>
                  <Control
                    field={column}
                    value={cell}
                    id={id}
                    labelId={`${id}-label`}
                    today={today}
                    invalid={Boolean(problem)}
                    describedBy={problem ? `${id}-problem` : undefined}
                    disabled={disabled || isNa(cell)}
                    onChange={(next) => setRow(index, column.id, next)}
                    onBlur={() => onTouch(where, cell)}
                  />
                  {column.help && !problem && <small className="ob-help">{column.help}</small>}
                  <Problem id={`${id}-problem`}>{problem}</Problem>
                  <NotApplicable field={column} value={cell} disabled={disabled} name={`${column.label}, ${field.item_label} ${index + 1}`} onChange={(next) => setRow(index, column.id, next)} />
                </div>
              );
            })}
          </div>
        </div>
      ))}
      {!disabled &&
        (rows.length < field.max_rows ? (
          <button type="button" className="ob-add" onClick={add}>
            <Plus size={17} />
            Add {rows.length ? "another" : "a"} {field.item_label}
          </button>
        ) : (
          <small className="ob-help">That's the most you can add here ({field.max_rows}).</small>
        ))}
    </div>
  );
}

// ---------------------------------------------------------------- documents

function FileField({ field, value, files, uploads, onUpload, onCancel, onRemove, documentUrl, id, describedBy, disabled }) {
  const [over, setOver] = useState(false);
  const picker = useRef(null);
  const working = uploads || [];
  const room = field.max_files - files.length - working.filter((u) => !u.error).length;
  const photo = field.accept.length === 1 && field.accept[0] === "image";
  const take = (list) => {
    const chosen = [...list].slice(0, Math.max(0, room));
    if (chosen.length) onUpload(chosen, list.length > chosen.length);
  };
  return (
    <div className="ob-files">
      {files.map((file) => (
        <div className="ob-file" key={file.id}>
          <span className="ob-file-icon">{["jpg", "png"].includes(file.kind) ? <ImageIcon size={18} /> : <FileText size={18} />}</span>
          <span className="ob-file-name">
            <b title={file.name}>{file.name}</b>
            <small>
              <CheckCircle2 size={12} /> Uploaded · {sizeText(file.size)}
              {file.needs_password && <em>This PDF may be locked. If it asks for a password, upload an unlocked copy.</em>}
            </small>
          </span>
          {documentUrl && ["pdf", "jpg", "png"].includes(file.kind) && (
            <a className="ob-file-action" href={documentUrl(file.id)} target="_blank" rel="noreferrer" aria-label={`View ${file.name}`}>
              <Eye size={16} />
            </a>
          )}
          {!disabled && (
            <button type="button" className="ob-file-action danger" aria-label={`Remove ${file.name}`} onClick={() => onRemove(file)}>
              <Trash2 size={16} />
            </button>
          )}
        </div>
      ))}
      {working.map((item) => (
        <div className={`ob-file${item.error ? " failed" : " busy"}`} key={item.key}>
          <span className="ob-file-icon">{item.error ? <CircleAlert size={18} /> : <UploadCloud size={18} />}</span>
          <span className="ob-file-name">
            <b title={item.name}>{item.name}</b>
            {item.error ? (
              <small role="alert">{item.error}</small>
            ) : (
              <span className="ob-bar" role="progressbar" aria-label={`Uploading ${item.name}`} aria-valuenow={item.progress} aria-valuemin={0} aria-valuemax={100}>
                <i style={{ width: `${item.progress}%` }} />
              </span>
            )}
          </span>
          {!item.error && <span className="ob-file-percent">{item.progress < 100 ? `${item.progress}%` : "Checking…"}</span>}
          <button type="button" className="ob-file-action" aria-label={item.error ? "Dismiss" : "Cancel upload"} onClick={() => onCancel(item.key)}>
            <X size={16} />
          </button>
        </div>
      ))}
      {room > 0 && !isNa(value) && !disabled && (
        <label
          className={`ob-drop${over ? " over" : ""}${files.length ? " small" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            take(e.dataTransfer.files);
          }}
        >
          <input
            ref={picker}
            id={id}
            type="file"
            accept={acceptTypes(field)}
            multiple={field.max_files > 1}
            aria-describedby={describedBy}
            onChange={(e) => {
              take([...e.target.files]);
              e.target.value = "";
            }}
          />
          <span className="ob-drop-icon">{photo ? <Camera size={20} /> : <UploadCloud size={20} />}</span>
          <span>
            <b>{files.length ? "Add another file" : photo ? "Choose or take a photo" : "Choose a file, or drop it here"}</b>
            <small>
              {acceptWords(field)} · up to {field.max_mb} MB
              {field.max_files > 1 && ` each · up to ${field.max_files} files`}
            </small>
          </span>
        </label>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- the field itself

export default function FormField({
  field,
  value,
  onChange,
  answers = {},
  sourceLabel = "",
  files = [],
  uploads,
  onUpload,
  onCancel,
  onRemove,
  documentUrl,
  today = "",
  showAll = false,
  extraProblems,
  disabled = false,
}) {
  const baseId = useId();
  const [touched, setTouched] = useState({}); // where the person has been: problems wait until they've left a field
  if (field.type === "note")
    return (
      <div className="ob-note" data-field={field.id}>
        {field.label && <b>{field.label}</b>}
        <p>{field.text}</p>
      </div>
    );
  const found = { ...checkField(field, value, files.length, today), ...extraProblems };
  const shown = (where) => showAll || Boolean(touched[where]) || Boolean(extraProblems?.[where]);
  const na = isNa(value);
  const locked = Boolean(field.locked && value);
  const problem = shown("") ? found[""] : "";
  const settled = settle(field, value);
  const good = !Object.keys(found).length && (field.type === "file" ? files.length > 0 || na : field.type === "list" ? na || settled.length > 0 : !isEmpty(settled));
  const problemId = `${baseId}-problem`;
  const helpId = `${baseId}-help`;
  const describedBy = [problem && problemId, field.help && helpId].filter(Boolean).join(" ") || undefined;
  const touch = (where, current) => {
    if (!isEmpty(current)) setTouched((t) => (t[where] ? t : { ...t, [where]: true }));
  };
  const label = (
    <>
      <span>{field.label}</span>
      {field.required !== false ? <em aria-hidden="true">*</em> : <small className="ob-optional">Optional</small>}
      {good && <CheckCircle2 className="ob-tick" size={16} aria-label="Done" />}
      {locked && <LockKeyhole className="ob-lock" size={13} aria-hidden="true" />}
    </>
  );
  const source = field.same_as ? answers[field.same_as] : "";
  const same = Boolean(source) && !isNa(source) && source === value;
  const wide = field.type === "list" || field.type === "consent";
  return (
    <div className={`ob-field kind-${field.type} w-${wide ? "full" : field.width || "full"}${problem ? " bad" : ""}${na ? " is-na" : ""}`} data-field={field.id}>
      {field.type === "consent" ? (
        <div className={`ob-consent${value ? " on" : ""}`}>
          {field.text && (
            <div className="ob-consent-text" tabIndex={0} role="group" aria-label="Declaration">
              {field.text.split(/\n+/).map((line, i) => (
                <p key={i}>{line}</p>
              ))}
            </div>
          )}
          <label>
            <input type="checkbox" checked={value === true} disabled={disabled} aria-describedby={describedBy} onChange={(e) => onChange(e.target.checked)} />
            <i>{value === true && <Check size={14} strokeWidth={3} />}</i>
            <span>
              {field.label}
              {field.required !== false && <em aria-hidden="true"> *</em>}
            </span>
          </label>
        </div>
      ) : (
        <div className="ob-label-line">
          {["list", "radio", "checkboxes"].includes(field.type) ? (
            <div className="ob-label" id={`${baseId}-label`}>
              {label}
            </div>
          ) : (
            <label className="ob-label" htmlFor={baseId}>
              {label}
            </label>
          )}
          {field.same_as && Boolean(source) && !disabled && (
            <button type="button" className={`ob-same${same ? " on" : ""}`} aria-pressed={same} onClick={() => onChange(same ? "" : source)}>
              {same ? <Check size={13} /> : <Copy size={13} />}
              Same as {sourceLabel.toLowerCase() || "above"}
            </button>
          )}
        </div>
      )}
      {field.help && ["list", "file"].includes(field.type) && (
        <small className="ob-help" id={helpId}>
          {field.help}
        </small>
      )}
      {field.type === "list" ? (
        !na && (
          <ListField field={field} value={value} onChange={onChange} problems={found} shown={shown} onTouch={touch} today={today} disabled={disabled} baseId={baseId} />
        )
      ) : field.type === "file" ? (
        <FileField
          field={field}
          value={value}
          files={files}
          uploads={uploads}
          onUpload={onUpload}
          onCancel={onCancel}
          onRemove={onRemove}
          documentUrl={documentUrl}
          id={baseId}
          describedBy={describedBy}
          disabled={disabled}
        />
      ) : (
        field.type !== "consent" && (
          <Control
            field={field}
            value={value ?? ""}
            onChange={onChange}
            onBlur={() => touch("", value)}
            id={baseId}
            labelId={`${baseId}-label`}
            describedBy={describedBy}
            invalid={Boolean(problem)}
            today={today}
            disabled={disabled || na || locked}
          />
        )
      )}
      {field.type === "signature" && value && (
        <div className="ob-signature" aria-hidden="true">
          <span>{value}</span>
        </div>
      )}
      {field.type === "textarea" && !na && String(value || "").length > (field.max_length || 2000) * 0.8 && (
        <small className="ob-help ob-count">
          {[...String(value)].length} of {field.max_length} characters
        </small>
      )}
      {field.help && !["list", "file"].includes(field.type) && !problem && (
        <small className="ob-help" id={helpId}>
          {field.help}
        </small>
      )}
      <Problem id={problemId}>{problem}</Problem>
      {!(field.type === "file" && files.length > 0) && <NotApplicable field={field} value={value} onChange={onChange} disabled={disabled} />}
    </div>
  );
}
