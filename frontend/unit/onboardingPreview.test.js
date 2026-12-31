// What HR's previews make of drafts nobody has saved yet.
import test from "node:test";
import assert from "node:assert/strict";
import { fill, joiningDate, previewCompany, previewDay } from "../src/admin/onboarding/preview.js";

const stop = (changes) => ({ id: "a", start: "09:30", end: "", icon: "flag", title: "Welcome", text: "", items: [], ...changes });
const day = (changes) => ({ show: true, eyebrow: "", headline: "Hello, {first_name}!", intro: "", date: "2027-01-18", stops: [stop()], facts: [], closing: "", ...changes });

test("the website link is previewed as saving would leave it", () => {
  const link = (site, site_label = "") => {
    const shown = previewCompany({ site, site_label });
    return [shown.site, shown.site_label];
  };
  // The examples of test_the_brief_links_to_the_website, which the server judges.
  assert.deepEqual(link("walkweltech.com/careers", "See our openings"), ["https://walkweltech.com/careers", "See our openings"]);
  assert.deepEqual(link(" https://www.Walkweltech.com:443/a?b=c#d "), ["https://www.Walkweltech.com:443/a?b=c#d", "Visit walkweltech.com"]);
  for (const bad of ["", "javascript:alert(1)", "javascript://walkweltech.com/%0aalert(1)", "data:text/html,hi", "mailto:hr@walkweltech.com", "ftp://walkweltech.com", "https://walkweltech.com@evil.example", "https://walkweltech", "https://walk weltech.com", 'https://walkweltech.com/"onclick="x', "//walkweltech.com"])
    assert.equal(link(bad)[0], "", bad);
});

test("the joining day is previewed with a sample name, without empty lines", () => {
  assert.equal(fill("Hi {first_name}, {name} at {company}: {unknown} {hr_email}", { contact_email: "hr@walkweltech.com" }), "Hi Asha, Asha Verma at Walkwel Technology: {unknown} hr@walkweltech.com");
  const shown = previewDay(day({ stops: [stop({ title: "", items: [{ title: "", text: "" }, { title: "Tea", text: "" }] })], facts: [{ title: "", text: "" }] }), {});
  assert.deepEqual([shown.headline, shown.stops[0].title, shown.stops[0].items.length, shown.facts.length], ["Hello, Asha!", "New stop", 1, 0]);
  for (const nothing of [{ show: false }, { stops: [] }, { stops: [stop({ start: "" })] }, { stops: [stop({ hidden: true })] }]) assert.deepEqual([previewDay(day(nothing), {}), joiningDate(day(nothing))], [null, ""]);
  assert.equal(joiningDate(day()), "2027-01-18");
});
