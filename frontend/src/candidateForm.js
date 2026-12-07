// Plain-words checks for the candidate sign-in form. Each returns "" when the value is
// fine, or one sentence that says exactly what to change. The server applies the same
// rules (codzo/platform/router.py, Join) and words its refusals the same way.

export const CANDIDATE_FIELDS = ["join_code", "name", "roll_number", "course", "phone", "email"];

export const FIELD_LABELS = {
  join_code: "Assessment code",
  name: "Full name",
  roll_number: "Roll / admission number",
  course: "Course / program",
  phone: "Phone number",
  email: "Email address",
};

// "Check the highlighted field: Phone number." / "Check the 2 highlighted fields: Phone number and Email address."
export function problemSummary(problems) {
  const names = CANDIDATE_FIELDS.filter((name) => problems[name]).map((name) => FIELD_LABELS[name]);
  if (!names.length) return "";
  if (names.length === 1) return `Check the highlighted field: ${names[0]}.`;
  return `Check the ${names.length} highlighted fields: ${names.slice(0, -1).join(", ")} and ${names.at(-1)}.`;
}

const PHONE_EXAMPLE = "for example 98765 43210 or +91 98765 43210";
const EMAIL_EXAMPLE = "for example name@college.edu";

// “a”, “b” and “c” (at most five, each once).
function quoted(characters) {
  const shown = [...new Set(characters)].slice(0, 5).map((c) => `“${c}”`);
  return shown.length > 1 ? `${shown.slice(0, -1).join(", ")} and ${shown.at(-1)}` : shown[0];
}

export function phoneProblem(raw) {
  const value = String(raw ?? "").trim();
  if (!value) return `Enter your phone number, ${PHONE_EXAMPLE}.`;
  const unusable = value.replace(/[0-9 ()+.-]/g, "");
  if (unusable) return `A phone number can only have digits (spaces and dashes are fine). Remove ${quoted(unusable)}.`;
  if (value.indexOf("+", 1) !== -1) return `Put + only at the very start, before the country code, ${PHONE_EXAMPLE}.`;
  const digits = (value.match(/[0-9]/g) || []).length;
  if (digits < 7)
    return `This has only ${digits} ${digits === 1 ? "digit" : "digits"}. Enter your full mobile number (10 digits), ${PHONE_EXAMPLE}.`;
  if (digits > 15) return `This has ${digits} digits, which is too many for a phone number. Check for extra digits.`;
  if (value.length > 20) return `This is too long. Write the number with at most 20 characters, ${PHONE_EXAMPLE}.`;
  if (!/^\+?\(?[0-9]/.test(value)) return `Start with a digit, or with + followed straight away by the country code, ${PHONE_EXAMPLE}.`;
  return "";
}

export function emailProblem(raw) {
  const value = String(raw ?? "").trim();
  if (!value) return `Enter your email address, ${EMAIL_EXAMPLE}.`;
  if (/\s/.test(value)) return "Remove the spaces from your email address.";
  const ats = value.split("@").length - 1;
  if (ats === 0) return `An email address needs an @, ${EMAIL_EXAMPLE}.`;
  if (ats > 1) return "Use only one @ in your email address.";
  const [local, domain] = value.split("@");
  if (!local) return `Add your name before the @, ${EMAIL_EXAMPLE}.`;
  if (!domain) return `Add the part after the @, ${EMAIL_EXAMPLE}.`;
  if (value.length > 254) return "This email address is too long (at most 254 characters).";
  if (local.length > 64) return "The part before the @ is too long (at most 64 characters).";
  const unusable = local.replace(/[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]/g, "");
  if (unusable) return `The part before the @ can't contain ${quoted(unusable)}.`;
  if (value.includes("..")) return "Remove the double dot (..) from your email address.";
  if (!domain.includes(".")) return `The part after the @ needs a dot and an ending, for example ${local}@college.edu.`;
  if (/[^A-Za-z0-9.-]/.test(domain)) return "The part after the @ can only have letters, digits, dots and dashes.";
  if (domain.split(".").some((part) => !part || part.startsWith("-") || part.endsWith("-") || part.length > 63))
    return `Check the part after the @, ${EMAIL_EXAMPLE}.`;
  return "";
}

const TEXT_RULES = {
  join_code: { min: 3, max: 32, label: "The assessment code",
               empty: "Enter the assessment code your placement coordinator shared.",
               short: "This code is too short. Check the assessment code your placement coordinator shared." },
  name: { min: 2, max: 120, label: "Your name", empty: "Enter your full name.", short: "Enter your full name (at least 2 characters)." },
  roll_number: { min: 1, max: 80, label: "The roll number", empty: "Enter your roll or admission number." },
  course: { min: 1, max: 120, label: "The course name", empty: "Enter your course or program, for example B.Tech Computer Science." },
};

export function fieldProblem(name, raw) {
  if (name === "phone") return phoneProblem(raw);
  if (name === "email") return emailProblem(raw);
  const rule = TEXT_RULES[name];
  if (!rule) return "";
  const value = String(raw ?? "").trim();
  if (!value) return rule.empty;
  if (value.length < rule.min) return rule.short;
  if (value.length > rule.max) return `${rule.label} is too long (at most ${rule.max} characters).`;
  return "";
}

// Every field's problem, in form order; fields that are fine are left out.
export function formProblems(form) {
  return Object.fromEntries(CANDIDATE_FIELDS.map((name) => [name, fieldProblem(name, form[name])]).filter(([, problem]) => problem));
}

export const OUTDATED_SERVER =
  "The assessment server has not been updated for this sign-in form, so it cannot accept your details yet. " +
  "Please tell your invigilator or placement coordinator.";

// The server accepts sign-ins only from its public address (CODZO_PUBLIC_ORIGIN); a page opened
// through another address (a LAN IP, localhost) is refused with "origin does not match".
export const WRONG_ADDRESS =
  "This page was opened from an address the assessment server does not accept. " +
  "Open the assessment from the link your placement coordinator shared.";

// A refused sign-in, as messages beside the fields it is about plus one general message.
export function serverProblems(error, form) {
  const fields = {};
  let general = "";
  if (Array.isArray(error?.detail)) {
    for (const item of error.detail) {
      const name = item.loc?.[item.loc.length - 1];
      if (item.type === "extra_forbidden") {
        general = OUTDATED_SERVER;
      } else if (CANDIDATE_FIELDS.includes(name) && !fields[name]) {
        // The server's own words for phone and email; for the rest, this form's message.
        fields[name] = ["phone", "email"].includes(item.type) ? item.msg : fieldProblem(name, form[name]) || item.msg;
      }
    }
  } else if (error?.status === 404) {
    fields.join_code = "No assessment uses this code. Check it with your placement coordinator.";
  } else if (error?.status === 403 && /origin does not match/i.test(error.message || "")) {
    general = WRONG_ADDRESS;
  }
  if (!general) general = Object.keys(fields).length ? "" : error?.message || "Sign-in did not work. Please try again.";
  return { fields, general };
}
