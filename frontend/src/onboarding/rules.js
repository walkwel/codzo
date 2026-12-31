// The rules of the onboarding form, exactly as the server applies them on submit
// (codzo/platform/onboarding_form.py). Both are checked against tests/onboarding_rules.json.
import { emailProblem, phoneProblem } from "../candidateForm.js";

const FORMATS = {
  letters: [/^[\p{L}\p{Nl}\p{No}][^\p{Nd}_]*$/u, "Use letters only, without digits."],
  digits: [/^[0-9]+$/, "Use digits only."],
  aadhaar: [/^[2-9][0-9]{3} ?[0-9]{4} ?[0-9]{4}$/, "An Aadhaar number has 12 digits, for example 2345 6789 0123."],
  pan: [/^[A-Za-z]{5}[0-9]{4}[A-Za-z]$/, "A PAN has 5 letters, 4 digits and a letter, for example ABCDE1234F."],
  pincode: [/^[1-9][0-9]{5}$/, "A PIN code has 6 digits, for example 160055."],
  ifsc: [/^[A-Za-z]{4}0[A-Za-z0-9]{6}$/, "An IFSC code has 11 characters, for example SBIN0001234."],
  url: [/^https?:\/\/[^\s/]+\.[^\s]+$/, "Enter the full link, starting with https://"],
};
const TEXT_MAX = 5000;
const letters = (text) => [...text].length; // an emoji counts once, as on the server

export const NA = { na: true };
export const isNa = (value) => Boolean(value && typeof value === "object" && !Array.isArray(value) && value.na === true);
export const isEmpty = (value) => value == null || value === false || value === "" || (Array.isArray(value) && !value.length);
export const emptyValue = (field) => (["checkboxes", "list"].includes(field.type) ? [] : field.type === "consent" ? false : "");
export const emptyRow = (field) => Object.fromEntries(field.fields.map((c) => [c.id, emptyValue(c)]));
const rowIsEmpty = (row) => Object.values(row).every(isEmpty);

function isoDate(text) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (!match) return "";
  const [year, month, day] = match.slice(1).map(Number);
  const real = new Date(Date.UTC(year, month - 1, day));
  return year >= 1900 && year <= 2100 && real.getUTCMonth() === month - 1 && real.getUTCDate() === day ? text : "";
}

// The value as the server will store it.
export function settle(field, value) {
  const kind = field.type;
  if (isNa(value)) return field.allow_na ? NA : emptyValue(field);
  if (kind === "checkboxes") return field.options.filter((o) => Array.isArray(value) && value.includes(o));
  if (kind === "consent") return value === true;
  if (kind === "list")
    return (Array.isArray(value) ? value : [])
      .slice(0, field.max_rows)
      .map((row) => Object.fromEntries(field.fields.map((c) => [c.id, settle(c, row?.[c.id])])));
  if (typeof value !== "string" && typeof value !== "number") return "";
  let text = String(value).replace(/\r\n?/g, "\n");
  text = (kind === "textarea" ? text : text.replace(/\s+/g, " ")).trim();
  if (kind === "select" || kind === "radio") return field.options.includes(text) ? text : "";
  if (kind === "date") return isoDate(text);
  return text;
}

export function requiredMessage(field) {
  const message =
    {
      select: "Choose one.",
      radio: "Choose one.",
      checkboxes: "Choose at least one.",
      date: "Choose a date.",
      consent: "Please read this and tick the box to continue.",
      signature: "Type your full name to sign.",
      file: "Upload this document.",
    }[field.type] || "This is required.";
  return field.allow_na ? `${message.replace(/\.$/, "")}, or tick “${field.na_label || "Not applicable"}”.` : message;
}

function valueProblem(field, value, today) {
  const kind = field.type;
  if (["text", "textarea", "signature"].includes(kind)) {
    const length = letters(value);
    if (length < (field.min_length || 0)) return `This looks too short. Use at least ${field.min_length} characters.`;
    if (length > (field.max_length || TEXT_MAX)) return `This is too long. Use at most ${field.max_length || TEXT_MAX} characters.`;
    const format = FORMATS[field.format];
    return format && !format[0].test(value) ? format[1] : "";
  }
  if (kind === "email") return emailProblem(value);
  if (kind === "phone") return phoneProblem(value);
  if (kind === "number") {
    if (!/^[+-]?([0-9]+(\.[0-9]+)?|\.[0-9]+)$/.test(value)) return "Enter a number, using digits only.";
    const number = Number(value);
    if (field.whole && !Number.isInteger(number)) return "Enter a whole number, without decimals.";
    if (field.min != null && number < field.min) return `This must be ${field.min} or more.`;
    if (field.max != null && number > field.max) return `This must be ${field.max} or less.`;
  }
  if (kind === "date") {
    if (field.date_rule === "past" && value >= today) return "Choose a date in the past.";
    if (field.date_rule === "future" && value < today) return "Choose today or a later date.";
  }
  return "";
}

// One answer's problem ("" when it's fine). Lists return a problem per column instead: see checkField.
export function answerProblem(field, raw, today) {
  const value = settle(field, raw);
  if (isNa(value)) return "";
  if (isEmpty(value)) return field.required === false ? "" : requiredMessage(field);
  return valueProblem(field, value, today);
}

// Everything wrong with one field: { "": message } or, for a list, { "row.column": message }.
export function checkField(field, raw, fileCount = 0, today = "") {
  if (field.type === "note") return {};
  if (field.type === "file") {
    if (fileCount) {
      const most = field.max_files ?? 1;
      return fileCount > most ? { "": `Keep it to ${most} ${most === 1 ? "file" : "files"}. Remove the extra ones.` } : {};
    }
    if ((isNa(raw) && field.allow_na) || field.required === false) return {};
    return { "": requiredMessage(field) };
  }
  if (field.type !== "list") {
    const problem = answerProblem(field, raw, today);
    return problem ? { "": problem } : {};
  }
  const rows = settle(field, raw);
  if (isNa(rows)) return {};
  const filled = rows.filter((row) => !rowIsEmpty(row));
  if (!filled.length && field.required === false) return {};
  const problems = {};
  rows.forEach((row, index) => {
    if (rowIsEmpty(row) && filled.length >= field.min_rows) return;
    for (const column of field.fields) {
      const problem = answerProblem(column, row[column.id], today);
      if (problem) problems[`${index}.${column.id}`] = problem;
    }
  });
  if (rows.length < field.min_rows) problems[""] = `Add at least ${field.min_rows} ${field.item_label}${field.min_rows === 1 ? "" : " entries"}.`;
  return problems;
}

// How far along each section is: { [section id]: { done, total, problems: { "field" | "field.row.column": message } } }.
export function checkForm(form, answers, files, today) {
  const sections = {};
  for (const section of form.sections) {
    const state = { done: 0, total: 0, problems: {} };
    for (const field of section.fields) {
      if (field.type === "note") continue;
      const found = Object.entries(checkField(field, answers[field.id], files[field.id]?.length || 0, today));
      if (field.required !== false || found.length) {
        state.total += 1;
        if (!found.length) state.done += 1;
      }
      for (const [where, message] of found) state.problems[where ? `${field.id}.${where}` : field.id] = message;
    }
    sections[section.id] = state;
  }
  return sections;
}

export function totals(sections) {
  const all = Object.values(sections);
  const done = all.reduce((sum, s) => sum + s.done, 0);
  const total = all.reduce((sum, s) => sum + s.total, 0);
  return { done, total, percent: total ? Math.round((done / total) * 100) : 100 };
}

export const showDate = (iso) =>
  isoDate(iso || "")
    ? new Date(`${iso}T12:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })
    : "";

// One answer as text, for the review step ("" when it was left empty).
export function showAnswer(field, raw) {
  const value = settle(field, raw);
  if (isNa(value)) return field.na_label || "Not applicable";
  if (isEmpty(value)) return "";
  if (field.type === "checkboxes") return value.join(", ");
  if (field.type === "consent") return "Agreed";
  if (field.type === "date") return showDate(value);
  return String(value);
}

// The answers a form starts with (the builder's preview uses this; real candidates get theirs from the server).
export function startAnswers(form, person = {}) {
  const answers = {};
  for (const section of form.sections)
    for (const field of section.fields) {
      if (["note", "file", "consent", "signature"].includes(field.type)) continue;
      if (field.type === "list") {
        const rows = (field.default || []).map((row) => ({ ...emptyRow(field), ...row }));
        while (rows.length < field.min_rows) rows.push(emptyRow(field));
        answers[field.id] = rows;
      } else answers[field.id] = person[field.prefill] || field.default || emptyValue(field);
    }
  return answers;
}

export const ACCEPT = {
  pdf: { label: "PDF", types: ".pdf,application/pdf" },
  image: { label: "JPG or PNG", types: ".jpg,.jpeg,.png,image/jpeg,image/png" },
  word: { label: "Word", types: ".doc,.docx,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document" },
};
export const acceptTypes = (field) => field.accept.map((a) => ACCEPT[a].types).join(",");
export const acceptWords = (field) => {
  const names = field.accept.flatMap((a) => ACCEPT[a].label.split(" or "));
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} or ${names.at(-1)}` : names[0] || "";
};

// What a chosen file would be refused for, before spending time on uploading it.
export function fileProblem(field, file) {
  if (!file.size) return `“${file.name}” is empty. Choose it again.`;
  if (file.size > field.max_mb * 1024 * 1024)
    return `“${file.name}” is ${(file.size / 1024 / 1024).toFixed(1)} MB. Upload one of ${field.max_mb} MB or less.`;
  const ending = file.name.toLowerCase().split(".").pop();
  if (ending === "heic" || ending === "heif") return "iPhone HEIC photos can't be opened on most computers. Save it as a JPG and upload that.";
  const allowed = { pdf: ["pdf"], image: ["jpg", "jpeg", "png"], word: ["doc", "docx"] };
  if (file.name.includes(".") && !field.accept.some((a) => allowed[a].includes(ending))) return `Upload a ${acceptWords(field)} file here.`;
  return "";
}
