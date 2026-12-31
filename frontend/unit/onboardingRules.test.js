// The browser's onboarding rules, against the same cases the server is tested with.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { checkField, checkForm, fileProblem, settle, startAnswers, totals } from "../src/onboarding/rules.js";

const { cases, lists } = JSON.parse(readFileSync(new URL("../../tests/onboarding_rules.json", import.meta.url), "utf8"));
const now = new Date();
const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;

for (const item of cases)
  test(`rule: ${item.name}`, () => {
    const value = item.value === "today" ? today : item.value;
    assert.equal(checkField({ id: "f", label: "F", required: true, ...item.field }, value, item.files || 0, today)[""] || "", item.problem);
  });

const SKILLS = {
  id: "f",
  type: "list",
  item_label: "skill",
  max_rows: 5,
  fields: [
    { id: "skill", type: "text", required: true },
    { id: "level", type: "radio", required: true, options: ["Beginner", "Advanced"] },
  ],
};
for (const item of lists)
  test(`list: ${item.name}`, () => {
    assert.deepEqual(checkField({ ...SKILLS, min_rows: item.min_rows, required: item.required ?? true }, item.rows, 0, today), item.problems);
  });

test("progress counts required fields only, and starting answers fill in what is known", () => {
  const form = {
    sections: [
      { id: "a", fields: [{ id: "name", type: "text", required: true, prefill: "name" }, { id: "nick", type: "text", required: false }] },
      { id: "b", fields: [{ id: "doc", type: "file", required: true, accept: ["pdf"], max_mb: 5, max_files: 1 }, { ...SKILLS, id: "skills", min_rows: 2 }] },
    ],
  };
  const answers = startAnswers(form, { name: "Asha" });
  assert.equal(answers.name, "Asha");
  assert.equal(answers.skills.length, 2);
  const before = checkForm(form, answers, {}, today);
  assert.deepEqual(totals(before), { done: 1, total: 3, percent: 33 });
  assert.deepEqual(Object.keys(before.b.problems), ["doc", "skills.0.skill", "skills.0.level", "skills.1.skill", "skills.1.level"]);
  answers.skills = [{ skill: "PHP", level: "Advanced" }, { skill: "Go", level: "Beginner" }];
  assert.equal(totals(checkForm(form, answers, { doc: [{ id: 1 }] }, today)).percent, 100);
});

test("a chosen file is checked before it is uploaded", () => {
  const field = { accept: ["pdf", "image"], max_mb: 5 };
  assert.equal(fileProblem(field, { name: "a.pdf", size: 10 }), "");
  assert.match(fileProblem(field, { name: "a.pdf", size: 6 * 1024 * 1024 }), /5 MB or less/);
  assert.match(fileProblem(field, { name: "a.docx", size: 10 }), /a PDF, JPG or PNG file/);
  assert.match(fileProblem(field, { name: "IMG.HEIC", size: 10 }), /HEIC/);
  assert.match(fileProblem(field, { name: "a.pdf", size: 0 }), /empty/);
});

test("odd values settle to what the server stores", () => {
  assert.equal(settle({ type: "text" }, "  a \n b "), "a b");
  assert.equal(settle({ type: "textarea" }, " a \r\n b "), "a \n b");
  assert.equal(settle({ type: "text" }, null), "");
});
