// What HR can build a form from: kinds of answers, ready-made questions, and how one becomes another.
import {
  AlignLeft,
  AtSign,
  CalendarDays,
  CheckSquare,
  ChevronDownSquare,
  CircleDot,
  FileUp,
  Hash,
  Info,
  ListPlus,
  PenLine,
  Phone,
  ShieldCheck,
  Type,
} from "lucide-react";
import { newId } from "./parts";

export const KINDS = {
  text: { label: "Short answer", hint: "One line, like a name or a city", icon: Type },
  textarea: { label: "Long answer", hint: "Several lines, like an address", icon: AlignLeft },
  email: { label: "Email", hint: "Checked as an email address", icon: AtSign },
  phone: { label: "Phone number", hint: "Checked as a phone number", icon: Phone },
  number: { label: "Number", hint: "With a smallest and largest, if you like", icon: Hash },
  date: { label: "Date", hint: "Any date, or only past or future", icon: CalendarDays },
  select: { label: "Dropdown", hint: "One choice from a longer list", icon: ChevronDownSquare },
  radio: { label: "One choice", hint: "One of a few buttons, like Yes or No", icon: CircleDot },
  checkboxes: { label: "Several choices", hint: "As many as apply", icon: CheckSquare },
  file: { label: "Document upload", hint: "PDF, photo or Word, with your size limit", icon: FileUp },
  list: { label: "Repeating group", hint: "Candidates add as many as they need, like skills", icon: ListPlus },
  consent: { label: "Agreement", hint: "Text to read, and a box to tick", icon: ShieldCheck },
  signature: { label: "Signature", hint: "Signed by typing their full name", icon: PenLine },
  note: { label: "Instructions", hint: "Text only, nothing to fill in", icon: Info },
};
export const COLUMN_KINDS = ["text", "textarea", "email", "phone", "number", "date", "select", "radio", "checkboxes"];
export const FORMATS = [
  ["", "Anything"],
  ["letters", "Letters only"],
  ["digits", "Digits only"],
  ["aadhaar", "Aadhaar number"],
  ["pan", "PAN"],
  ["pincode", "PIN code"],
  ["ifsc", "IFSC code"],
  ["url", "Web link"],
];
export const PREFILLS = [
  ["", "Nothing"],
  ["name", "Their name"],
  ["email", "Their email"],
  ["phone", "Their phone number"],
  ["course", "Their course"],
  ["roll_number", "Their roll number"],
];

const text = (max_length = 200) => ({ placeholder: "", min_length: 0, max_length });
const plain = (kind) =>
  ({
    text: { ...text(), format: "", prefill: "", same_as: "", default: "" },
    textarea: { ...text(1000), prefill: "", same_as: "", default: "" },
    email: { placeholder: "", prefill: "", same_as: "", default: "" },
    phone: { placeholder: "", prefill: "", same_as: "", default: "" },
    number: { placeholder: "", whole: false, min: null, max: null, default: "" },
    date: { placeholder: "", date_rule: "any", default: "" },
    select: { placeholder: "", options: ["First choice", "Second choice"], default: "" },
    radio: { options: ["Yes", "No"], default: "" },
    checkboxes: { options: ["First choice", "Second choice"], default: [] },
    file: { accept: ["pdf", "image"], max_mb: 5, max_files: 1 },
    list: {
      item_label: "entry",
      min_rows: 1,
      max_rows: 10,
      default: [],
      fields: [{ id: newId("c"), type: "text", label: "Name", help: "", width: "full", required: true, ...text(), format: "" }],
    },
    consent: { text: "Write what candidates are agreeing to here." },
    signature: { ...text(120) },
    note: { text: "Write your instructions here." },
  })[kind];

const LABELS = { consent: "I have read this and I agree", signature: "Sign by typing your full name", note: "Please note" };

export function newField(type, extra = {}) {
  const field = { id: newId("f"), type, label: LABELS[type] || "New question", help: "", width: "full", ...plain(type), ...extra };
  if (type !== "note") field.required = extra.required ?? true;
  return field;
}
export function newColumn(type = "text") {
  const { prefill, same_as, default: start, ...field } = newField(type, { label: "New question" }); // eslint-disable-line no-unused-vars
  return { ...field, id: newId("c") };
}
export const newSection = () => ({ id: newId("s"), title: "New section", description: "", icon: "file", fields: [newField("text")] });

// The same question, asked another way: what still makes sense is kept.
export function convert(field, type, column = false) {
  const fresh = column ? newColumn(type) : newField(type);
  const kept = {};
  for (const key of ["id", "label", "help", "width", "required", "hidden", "allow_na", "na_label"]) if (field[key] !== undefined) kept[key] = field[key];
  for (const key of ["placeholder", "min_length", "max_length", "options", "text"]) if (field[key] !== undefined && fresh[key] !== undefined) kept[key] = field[key];
  if (["consent", "signature", "note"].includes(type)) {
    delete kept.allow_na;
    delete kept.na_label;
  }
  if (type === "note") delete kept.required;
  return { ...fresh, ...kept };
}

export function copyField(field) {
  return { ...structuredClone(field), id: newId("f"), label: `${field.label} (copy)`.slice(0, 200) };
}

// Questions other joining forms often have.
export const READY_MADE = [
  ["Aadhaar number", "text", { format: "aadhaar", placeholder: "2345 6789 0123", width: "half" }],
  ["PAN number", "text", { format: "pan", placeholder: "ABCDE1234F", width: "half", allow_na: true, na_label: "I don't have a PAN yet" }],
  ["Blood group", "select", { options: ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"], width: "half" }],
  ["Gender", "select", { options: ["Female", "Male", "Another gender", "Prefer not to say"], width: "half" }],
  ["LinkedIn profile", "text", { format: "url", placeholder: "https://www.linkedin.com/in/…", width: "half", required: false }],
  ["GitHub or portfolio", "text", { format: "url", placeholder: "https://github.com/…", width: "half", required: false }],
  ["Bank account number", "text", { format: "digits", min_length: 8, max_length: 20, width: "half" }],
  ["IFSC code", "text", { format: "ifsc", placeholder: "SBIN0001234", width: "half" }],
  ["T-shirt size", "radio", { options: ["XS", "S", "M", "L", "XL", "XXL"] }],
  ["Medical conditions we should know about", "textarea", { max_length: 500, allow_na: true, na_label: "None" }],
];
