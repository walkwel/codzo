// What candidates would see, from drafts nobody has saved yet, with a sample person's details.
import { inOrder } from "../../onboarding/day.js";

export const SAMPLE_READER = "Asha Verma · asha.verma@example.com";

export const fill = (text, options) =>
  (text || "").replace(/\{(\w+)\}/g, (whole, key) => ({ name: "Asha Verma", first_name: "Asha", company: "Walkwel Technology", hr_email: options.contact_email })[key] ?? whole);

// The company brief with its website link as saving would leave it, or none while it isn't an address.
export function previewCompany(company) {
  const typed = company.site.trim();
  const site = !typed || typed.includes("://") ? typed : `https://${typed}`;
  const host = /^https?:\/\/((?:[\w-]+\.)+[a-z]{2,})(?::\d{1,5})?(?:[/?#][^\s<>"'\\]*)?$/i.exec(site)?.[1];
  return { ...company, site: host ? site : "", site_label: company.site_label.trim() || `Visit ${host?.toLowerCase().replace(/^www\./, "")}` };
}

// The joining day, or null while it is switched off or has no stop with a time.
export function previewDay(day, options) {
  if (!day.show || !inOrder(day.stops).length) return null;
  const said = (list) => list.filter((x) => x.title || x.text);
  return {
    ...day,
    ...Object.fromEntries(["eyebrow", "headline", "intro", "closing"].map((key) => [key, fill(day[key], options)])),
    stops: day.stops.map((stop) => ({ ...stop, title: stop.title || "New stop", items: said(stop.items) })),
    facts: said(day.facts),
  };
}

// The date candidates are shown, if any.
export const joiningDate = (day) => (day.show && inOrder(day.stops).length ? day.date : "");
