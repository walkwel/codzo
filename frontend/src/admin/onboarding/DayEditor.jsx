// The joining day: its date, its stops by the clock and what happens at each one, beside the real thing.
import React, { useRef, useState } from "react";
import { ArrowUp, CalendarHeart, ChevronDown, CircleAlert, Eye, EyeOff, Plus, Trash2, X } from "lucide-react";
import { Button } from "../../ui";
import { plural } from "../common";
import JoiningDay from "../../onboarding/JoiningDay";
import { clock, clockText, howLong, inOrder, longDate, minutes } from "../../onboarding/day";
import { DAY_ICONS, dayIcon } from "../../onboarding/icons";
import { FullPage } from "./PagePreview";
import { useDraft } from "./drafts";
import { DraftBar, DraftProblems, Entry, Problem, Switch, move, newId } from "./parts";
import { previewDay } from "./preview";

const STOPS_MAX = 12,
  ACTIVITIES_MAX = 12,
  FACTS_MAX = 6; // the server's own limits
const asTime = (total) => {
  const at = Math.min(total, 23 * 60 + 45);
  return `${String(Math.floor(at / 60)).padStart(2, "0")}:${String(at % 60).padStart(2, "0")}`;
};

function IconButton({ icon, open, label, onClick }) {
  const Icon = dayIcon(icon);
  return (
    <button type="button" className={`oa-icon-pick${open ? " on" : ""}`} aria-label={label} aria-expanded={open} title="Change the icon" onClick={onClick}>
      <Icon size={19} />
    </button>
  );
}

function IconChoice({ value, onPick }) {
  return (
    <div className="oa-icon-choice small" role="radiogroup" aria-label="Icon">
      {Object.entries(DAY_ICONS).map(([key, Icon]) => (
        <button key={key} type="button" role="radio" aria-checked={value === key} aria-label={key.replace("-", " ")} title={key.replace("-", " ")} className={value === key ? "on" : ""} onClick={() => onPick(key)}>
          <Icon size={18} />
        </button>
      ))}
    </div>
  );
}

// Lines with an icon, a name and a few words: a stop's activities, or the good-to-know lines.
function Lines({ items, max, what, names, add, onChange }) {
  const [picking, setPicking] = useState(-1);
  const edit = (i, changes, tag) => onChange(items.map((x, n) => (n === i ? { ...x, ...changes } : x)), tag && `${tag}-${i}`);
  return (
    <>
      <ul className="oa-items icons">
        {items.map((item, i) => (
          <li key={i}>
            <IconButton icon={item.icon} open={picking === i} label={`Icon of ${item.title || `${what} ${i + 1}`}`} onClick={() => setPicking(picking === i ? -1 : i)} />
            <input aria-label={`${what} ${i + 1}`} placeholder={names[0]} value={item.title} maxLength={80} onChange={(e) => edit(i, { title: e.target.value }, "title")} />
            <input aria-label={`About ${what.toLowerCase()} ${i + 1}`} placeholder={names[1]} value={item.text} maxLength={300} onChange={(e) => edit(i, { text: e.target.value }, "text")} />
            <button type="button" className="icon-btn" aria-label={`Move ${what.toLowerCase()} ${i + 1} up`} disabled={!i} onClick={() => { setPicking(-1); onChange(move(items, i, i - 1)); }}>
              <ArrowUp size={15} />
            </button>
            <button type="button" className="icon-btn" aria-label={`Remove ${what.toLowerCase()} ${i + 1}`} onClick={() => { setPicking(-1); onChange(items.filter((_, n) => n !== i)); }}>
              <X size={16} />
            </button>
            {picking === i && <IconChoice value={item.icon} onPick={(icon) => { edit(i, { icon }); setPicking(-1); }} />}
          </li>
        ))}
      </ul>
      {items.length < max && (
        <button type="button" className="oa-add-line" onClick={() => onChange([...items, { icon: "star", title: "", text: "" }])}>
          <Plus size={16} /> {add}
        </button>
      )}
    </>
  );
}

function StopEditor({ stop, problem, overlap, onChange }) {
  const [picking, setPicking] = useState(false);
  return (
    <div className="oa-block-body">
      <div className="oa-pair">
        <Entry label="Starts" problem={problem("start")}>
          <input type="time" value={stop.start} onChange={(e) => onChange({ start: e.target.value }, "start")} />
        </Entry>
        <Entry label="Ends" problem={problem("end")} hint={howLong(stop.start, stop.end) || "Leave empty if it has no fixed end."}>
          <input type="time" value={stop.end} onChange={(e) => onChange({ end: e.target.value }, "end")} />
        </Entry>
      </div>
      {overlap && <p className="oa-note amber">{overlap}</p>}
      <div className="oa-titled">
        <IconButton icon={stop.icon} open={picking} label="Icon of this stop" onClick={() => setPicking(!picking)} />
        <Entry label="Title" problem={problem("title")}>
          <input value={stop.title} maxLength={80} onChange={(e) => onChange({ title: e.target.value }, "title")} />
        </Entry>
      </div>
      {picking && <IconChoice value={stop.icon} onPick={(icon) => { onChange({ icon }); setPicking(false); }} />}
      <Entry label="A few words under it" hint="Only if the title needs them.">
        <textarea rows={2} value={stop.text} maxLength={600} onChange={(e) => onChange({ text: e.target.value }, "text")} />
      </Entry>
      <div className="oa-lines">
        <b>What happens</b>
        <Lines items={stop.items} max={ACTIVITIES_MAX} what="Activity" names={["What", "A few words about it"]} add="Add an activity" onChange={(items, tag) => onChange({ items }, tag)} />
        <Problem>{problem("items")}</Problem>
      </div>
    </div>
  );
}

export default function DayEditor({ options, today, onSaved }) {
  const draft = useDraft("day");
  const { value, problems } = draft;
  const [open, setOpen] = useState(""),
    [full, setFull] = useState(false);
  const scroller = useRef(null);
  const shown = previewDay(value, options);
  const stops = value.stops;
  const set = (changes, tag) => {
    draft.set((v) => ({ ...v, ...changes }), tag);
    const fixed = Object.keys(changes).filter((key) => problems[key]);
    if (fixed.length) draft.clearProblem(...fixed);
  };
  const box = (key) => ({ value: value[key], onChange: (e) => set({ [key]: e.target.value }, key) });
  const setStop = (id, changes, tag) => {
    draft.set((v) => ({ ...v, stops: v.stops.map((s) => (s.id === id ? { ...s, ...changes } : s)) }), tag && `${id}-${tag}`);
    // Two stops at the same time are one problem shown on one of them, so a change to either may fix it.
    const old = Object.keys(problems).filter((key) => key === "stops" || key.startsWith(`stop.${id}.`) || (changes.start !== undefined && /^stop\..+\.start$/.test(key)));
    if (old.length) draft.clearProblem(...old);
  };
  const show = (id) =>
    requestAnimationFrame(() => {
      const view = scroller.current,
        card = view?.querySelector(`[data-stop="${id}"]`);
      if (card) view.scrollTo({ top: view.scrollTop + card.getBoundingClientRect().top - view.getBoundingClientRect().top - 160, behavior: "smooth" });
    });
  const add = () => {
    const last = inOrder(stops).at(-1);
    const start = last ? asTime(Number.isNaN(minutes(last.end)) ? minutes(last.start) + 60 : minutes(last.end)) : "09:30";
    const stop = { id: newId("s"), start, end: "", icon: "star", title: "", text: "", items: [] };
    set({ stops: [...stops, stop] });
    setOpen(stop.id);
    show(stop.id);
  };
  // Stops that run into the next one are allowed, but usually a slip.
  const overlap = (stop) => {
    const day = inOrder(stops);
    const at = day.findIndex((s) => s.id === stop.id); // -1 while it is hidden or has no start time
    const next = at >= 0 && day[at + 1];
    return next && minutes(stop.end) > minutes(next.start) ? `This ends after “${next.title || "the next stop"}” starts, at ${clockText(next.start)}.` : "";
  };
  const past = longDate(value.date) && today && value.date < today;
  return (
    <div className="oa-editor">
      <section className="oa-edit">
        <DraftBar draft={draft} what="the joining day" onSaved={onSaved} onFailed={(e) => {
          const first = Object.keys(e.detail?.fields || {}).find((k) => k.startsWith("stop."));
          if (first) {
            setOpen(first.split(".")[1]);
            show(first.split(".")[1]);
          }
        }} />
        <DraftProblems draft={draft} />
        <Switch icon={CalendarHeart} label="Show the joining day" hint={value.show ? "Candidates see it on the ending page, once their form is in." : "The ending page leaves it out."} checked={value.show} onChange={(next) => set({ show: next })} />
        <fieldset>
          <legend>Opening</legend>
          <Entry label="Joining day" problem={problems.date} hint={past ? "" : longDate(value.date) || "Without a date, candidates see the day's plan and no countdown."}>
            <input type="date" value={value.date} onChange={(e) => set({ date: e.target.value }, "date")} />
          </Entry>
          {past && !problems.date && <p className="oa-note amber">{longDate(value.date)} has passed. Choose the next joining day before you start a new group.</p>}
          <Entry label="Small line above" problem={problems.eyebrow}>
            <input {...box("eyebrow")} maxLength={80} />
          </Entry>
          <Entry label="Headline" problem={problems.headline} hint="{first_name} becomes their own name, here and below.">
            <input {...box("headline")} maxLength={120} />
          </Entry>
          <Entry label="Introduction" problem={problems.intro}>
            <textarea rows={3} {...box("intro")} maxLength={1000} />
          </Entry>
        </fieldset>
        <fieldset>
          <legend>The stops</legend>
          <Problem>{problems.stops}</Problem>
          <ol className="oa-blocks oa-stops">
            {stops.map((stop) => {
              const Icon = dayIcon(stop.icon);
              const shownNow = open === stop.id;
              const title = stop.title || "New stop";
              const wrong = Object.keys(problems).some((key) => key.startsWith(`stop.${stop.id}.`));
              const { time, half } = Number.isNaN(minutes(stop.start)) ? { time: "–", half: "" } : clock(minutes(stop.start));
              return (
                <li key={stop.id} className={`${shownNow ? "open" : ""}${stop.hidden ? " is-hidden" : ""}`}>
                  <div>
                    <button type="button" aria-expanded={shownNow} onClick={() => { setOpen(shownNow ? "" : stop.id); show(stop.id); }}>
                      <em>
                        {time}
                        <small>{half}</small>
                      </em>
                      <Icon size={18} />
                      <span>
                        <b>{title}</b>
                        <small>{[stop.hidden && "hidden", howLong(stop.start, stop.end), stop.items.length > 0 && plural(stop.items.length, "activity", "activities")].filter(Boolean).join(" · ") || "No activities yet"}</small>
                      </span>
                      {wrong && <CircleAlert size={15} className="oa-bad" aria-label="Needs fixing" />}
                      <ChevronDown size={16} />
                    </button>
                    <button type="button" className="icon-btn" aria-label={`${stop.hidden ? "Show" : "Hide"} ${title}`} onClick={() => setStop(stop.id, { hidden: !stop.hidden })}>
                      {stop.hidden ? <EyeOff size={15} /> : <Eye size={15} />}
                    </button>
                    <button type="button" className="icon-btn" aria-label={`Remove ${title}`} onClick={() => set({ stops: stops.filter((s) => s.id !== stop.id) })}>
                      <Trash2 size={15} />
                    </button>
                  </div>
                  {shownNow && <StopEditor stop={stop} overlap={overlap(stop)} problem={(key) => problems[`stop.${stop.id}.${key}`]} onChange={(changes, tag) => setStop(stop.id, changes, tag)} />}
                </li>
              );
            })}
          </ol>
          {stops.length < STOPS_MAX ? (
            <button type="button" className="oa-add-line" onClick={add}>
              <Plus size={16} /> Add a stop
            </button>
          ) : (
            <p className="oa-note">A day has room for {STOPS_MAX} stops.</p>
          )}
          <p className="oa-note">Candidates always see the stops in the order of the clock.</p>
        </fieldset>
        <fieldset>
          <legend>Good to know</legend>
          <Lines items={value.facts} max={FACTS_MAX} what="Line" names={["Dress code", "Smart casuals"]} add="Add a line" onChange={(facts, tag) => set({ facts }, tag && `facts-${tag}`)} />
          <Problem>{problems.facts}</Problem>
          <Entry label="Goodbye" problem={problems.closing}>
            <input {...box("closing")} maxLength={160} />
          </Entry>
        </fieldset>
      </section>
      <section className="oa-live story" aria-label="Preview">
        <Button variant="secondary" icon={Eye} disabled={!shown} onClick={() => setFull(true)}>
          Full screen, as candidates see it
        </Button>
        <div className="ob-box" ref={scroller}>
          {shown ? (
            <JoiningDay day={shown} root={scroller} />
          ) : (
            <div className="oa-none">
              <CalendarHeart size={34} />
              <b>{value.show ? "No stops yet" : "The joining day is switched off"}</b>
              <p>{value.show ? "Add the first stop to see the day take shape here." : "Switch it on to show candidates how their first day goes."}</p>
            </div>
          )}
        </div>
      </section>
      {full && shown && <FullPage options={options} at=".jd" onClose={() => setFull(false)} />}
    </div>
  );
}
