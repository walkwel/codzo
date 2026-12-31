// The ending page and the company brief: words on the left, the real page on the right.
import React, { useRef, useState } from "react";
import {
  AlignLeft,
  ArrowDown,
  ArrowUp,
  ChevronDown,
  CircleAlert,
  Eye,
  EyeOff,
  GripVertical,
  Hash,
  Image as ImageIcon,
  LayoutGrid,
  Milestone,
  Plus,
  Quote,
  Tags,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Button } from "../../ui";
import CompanyBrief, { BriefStory } from "../../onboarding/CompanyBrief";
import { EndingPage, FullPage } from "./PagePreview";
import { useDraft } from "./drafts";
import { DraftBar, DraftProblems, Entry, Over, Problem, move, newId, reorder, useDrag } from "./parts";
import { SAMPLE_READER, previewCompany } from "./preview";

export function FinishEditor({ options, onSaved }) {
  const draft = useDraft("finish");
  const { value, problems } = draft;
  const [full, setFull] = useState(false);
  const scroller = useRef(null);
  const set = (key, next, tag = key) => {
    draft.set((v) => ({ ...v, [key]: next }), tag);
    if (problems[key]) draft.clearProblem(key);
  };
  const box = (key) => ({ value: value[key], onChange: (e) => set(key, e.target.value) });
  const setItem = (i, changes, tag) => set("bring", value.bring.map((x, n) => (n === i ? { ...x, ...changes } : x)), `bring-${i}-${tag}`);
  return (
    <div className="oa-editor">
      <section className="oa-edit">
        <DraftBar draft={draft} what="the ending page" onSaved={onSaved} />
        <DraftProblems draft={draft} />
        <fieldset>
          <legend>Thank you</legend>
          <Entry label="Headline" hint="{first_name} becomes their own name." problem={problems.headline}>
            <input {...box("headline")} maxLength={120} />
          </Entry>
          <Entry label="Message" problem={problems.message}>
            <textarea rows={3} {...box("message")} maxLength={1500} />
          </Entry>
        </fieldset>
        <fieldset>
          <legend>What to bring on joining day</legend>
          <Entry label="Title" problem={problems.bring_title}>
            <input {...box("bring_title")} maxLength={120} />
          </Entry>
          <Entry label="Note under it">
            <textarea rows={2} {...box("bring_note")} maxLength={600} />
          </Entry>
          <ul className="oa-items">
            {value.bring.map((item, i) => (
              <li key={i}>
                <input aria-label={`Item ${i + 1}`} value={item.title} maxLength={160} placeholder="What to bring" onChange={(e) => setItem(i, { title: e.target.value }, "title")} />
                <input aria-label={`Note for item ${i + 1}`} value={item.note} maxLength={400} placeholder="A short note, if needed" onChange={(e) => setItem(i, { note: e.target.value }, "note")} />
                <button type="button" className="icon-btn" aria-label={`Move item ${i + 1} up`} disabled={!i} onClick={() => set("bring", move(value.bring, i, i - 1), "")}>
                  <ArrowUp size={15} />
                </button>
                <button type="button" className="icon-btn" aria-label={`Remove item ${i + 1}`} onClick={() => set("bring", value.bring.filter((_, n) => n !== i), "")}>
                  <X size={16} />
                </button>
              </li>
            ))}
          </ul>
          <Problem>{problems.bring}</Problem>
          <button type="button" className="oa-add-line" onClick={() => set("bring", [...value.bring, { title: "", note: "" }], "")}>
            <Plus size={16} /> Add something to bring
          </button>
        </fieldset>
        <fieldset>
          <legend>Company card</legend>
          <p className="oa-note">Opens the company brief. The joining day comes after it on the page, and has its own tab.</p>
          <Entry label="Title" problem={problems.company_title}>
            <input {...box("company_title")} maxLength={120} />
          </Entry>
          <Entry label="Text">
            <textarea rows={2} {...box("company_text")} maxLength={600} />
          </Entry>
        </fieldset>
        <fieldset>
          <legend>Questions</legend>
          <Entry label="Title" problem={problems.questions_title}>
            <input {...box("questions_title")} maxLength={120} />
          </Entry>
          <Entry label="Text">
            <textarea rows={2} {...box("questions_text")} maxLength={600} />
          </Entry>
        </fieldset>
      </section>
      <section className="oa-live story" aria-label="Preview">
        <Button variant="secondary" icon={Eye} onClick={() => setFull(true)}>
          Full screen, as candidates see it
        </Button>
        <div className="ob-box" ref={scroller}>
          <EndingPage options={options} root={scroller} />
        </div>
      </section>
      {full && <FullPage options={options} onClose={() => setFull(false)} />}
    </div>
  );
}

// ---------------------------------------------------------------- the company brief

const BLOCKS = {
  text: ["Text", AlignLeft, "Paragraphs"],
  stats: ["Numbers", Hash, "Big figures, like 200+"],
  cards: ["Cards", LayoutGrid, "Services, values, benefits"],
  steps: ["Timeline", Milestone, "Your story, step by step"],
  chips: ["Tags", Tags, "Technologies, tools"],
  quote: ["Quote", Quote, "A mission or a message"],
  photo: ["Photo", ImageIcon, "The team or the office"],
};
const ENTRY = { stats: ["Figure", "What it counts"], cards: ["Title", "Text"], steps: ["Year or step", "What happened"], chips: ["Tag", ""] };

// A photo made small enough to load at once: at most 1600 px and 380 KB.
async function shrink(file) {
  if (!/^image\/(png|jpeg|webp)$/.test(file.type)) throw new Error("Choose a JPG, PNG or WebP photo.");
  let picture;
  try {
    picture = await createImageBitmap(file);
  } catch {
    throw new Error("This photo can't be read. Choose another one.");
  }
  for (const [size, quality] of [[1600, 0.85], [1400, 0.75], [1200, 0.65], [1000, 0.55], [800, 0.45]]) {
    const scale = Math.min(1, size / Math.max(picture.width, picture.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(picture.width * scale));
    canvas.height = Math.max(1, Math.round(picture.height * scale));
    const pen = canvas.getContext("2d");
    pen.fillStyle = "#fff";
    pen.fillRect(0, 0, canvas.width, canvas.height);
    pen.drawImage(picture, 0, 0, canvas.width, canvas.height);
    const url = canvas.toDataURL("image/jpeg", quality);
    if ((url.length * 3) / 4 < 380_000) return url;
  }
  throw new Error("This photo is too detailed to use. Choose another one.");
}

function BlockEditor({ block, problem, onChange }) {
  const [wrong, setWrong] = useState("");
  const names = ENTRY[block.kind];
  const items = (next, tag = "") => onChange({ items: next }, tag);
  return (
    <div className="oa-block-body">
      <Entry label={block.kind === "quote" ? "Small heading" : "Title"}>
        <input value={block.title} maxLength={120} onChange={(e) => onChange({ title: e.target.value }, "title")} />
      </Entry>
      <Entry label={block.kind === "quote" ? "The quote" : names || block.kind === "photo" ? "Text under the title" : "Text"} hint={block.kind === "text" ? "Leave an empty line between paragraphs." : ""}>
        <textarea rows={names || block.kind === "photo" ? 2 : 6} value={block.text} maxLength={5000} onChange={(e) => onChange({ text: e.target.value }, "text")} />
      </Entry>
      {block.kind === "photo" && (
        <div className="oa-photo">
          {block.image && <img src={block.image} alt="" />}
          <label className="btn btn-secondary">
            <Upload size={16} /> {block.image ? "Change the photo" : "Choose a photo"}
            <input
              type="file"
              accept="image/jpeg,image/png,image/webp"
              className="sr-only"
              onChange={async (e) => {
                const file = e.target.files[0];
                e.target.value = "";
                if (!file) return;
                try {
                  onChange({ image: await shrink(file) });
                  setWrong("");
                } catch (error) {
                  setWrong(error.message);
                }
              }}
            />
          </label>
        </div>
      )}
      {names && (
        <>
          <ul className={`oa-items${names[1] ? "" : " single"}`}>
            {block.items.map((item, i) => (
              <li key={i}>
                <input aria-label={`${names[0]} ${i + 1}`} placeholder={names[0]} value={item.title} maxLength={160} onChange={(e) => items(block.items.map((x, n) => (n === i ? { ...x, title: e.target.value } : x)), `title-${i}`)} />
                {names[1] && <textarea rows={1} aria-label={`${names[1]} ${i + 1}`} placeholder={names[1]} value={item.text} maxLength={800} onChange={(e) => items(block.items.map((x, n) => (n === i ? { ...x, text: e.target.value } : x)), `text-${i}`)} />}
                <button type="button" className="icon-btn" aria-label={`Move entry ${i + 1} up`} disabled={!i} onClick={() => items(move(block.items, i, i - 1))}>
                  <ArrowUp size={15} />
                </button>
                <button type="button" className="icon-btn" aria-label={`Remove entry ${i + 1}`} onClick={() => items(block.items.filter((_, n) => n !== i))}>
                  <X size={16} />
                </button>
              </li>
            ))}
          </ul>
          <button type="button" className="oa-add-line" onClick={() => items([...block.items, { title: "", text: "" }])}>
            <Plus size={16} /> Add an entry
          </button>
        </>
      )}
      <Problem>{wrong || problem}</Problem>
    </div>
  );
}

export function CompanyEditor({ onSaved }) {
  const draft = useDraft("company");
  const { value, problems } = draft;
  const [open, setOpen] = useState(""),
    [choosing, setChoosing] = useState(false),
    [full, setFull] = useState(false);
  const shown = previewCompany(value);
  const scroller = useRef(null);
  const set = (changes, tag) => draft.set((v) => ({ ...v, ...changes }), tag);
  const setBlock = (id, changes, tag) => {
    draft.set((v) => ({ ...v, blocks: v.blocks.map((b) => (b.id === id ? { ...b, ...changes } : b)) }), tag && `${id}-${tag}`);
    if (problems[`block.${id}`]) draft.clearProblem(`block.${id}`);
  };
  const show = (id) => requestAnimationFrame(() => scroller.current?.querySelector(`[data-block="${id}"]`)?.scrollIntoView({ behavior: "smooth", block: "start" }));
  const add = (kind) => {
    const block = { id: newId("b"), kind, title: "", text: "", items: ENTRY[kind] ? [{ title: "", text: "" }] : [], ...(kind === "photo" ? { image: "" } : {}) };
    set({ blocks: [...value.blocks, block] });
    setOpen(block.id);
    setChoosing(false);
    requestAnimationFrame(() => show(block.id));
  };
  const drag = useDrag("block", (from, to, after) => draft.set((v) => ({ ...v, blocks: reorder(v.blocks, from, to, after) })));
  return (
    <div className="oa-editor">
      <section className="oa-edit">
        <DraftBar draft={draft} what="the company brief" onSaved={onSaved} onFailed={(e) => {
          const first = Object.keys(e.detail?.fields || {}).find((k) => k.startsWith("block."));
          if (first) setOpen(first.slice(6));
        }} />
        <DraftProblems draft={draft} />
        <fieldset>
          <legend>Opening</legend>
          <Entry label="Small line above">
            <input value={value.eyebrow} maxLength={80} onChange={(e) => set({ eyebrow: e.target.value }, "eyebrow")} />
          </Entry>
          <Entry label="Headline" problem={problems.headline}>
            <input value={value.headline} maxLength={160} onChange={(e) => set({ headline: e.target.value }, "headline")} />
          </Entry>
          <Entry label="Introduction">
            <textarea rows={3} value={value.intro} maxLength={1500} onChange={(e) => set({ intro: e.target.value }, "intro")} />
          </Entry>
        </fieldset>
        <fieldset>
          <legend>Website link</legend>
          <Entry label="Web address" hint="Shown at the top and the end of the brief; it opens in a new tab. Leave it empty for no link." problem={problems.site}>
            <input
              inputMode="url"
              value={value.site}
              maxLength={300}
              placeholder="https://walkweltech.com"
              onChange={(e) => {
                set({ site: e.target.value }, "site");
                if (problems.site) draft.clearProblem("site");
              }}
            />
          </Entry>
          <Entry label="Words on the link">
            <input value={value.site_label} maxLength={60} placeholder="Visit walkweltech.com" onChange={(e) => set({ site_label: e.target.value }, "site_label")} />
          </Entry>
        </fieldset>
        <fieldset>
          <legend>Parts of the story</legend>
          <Problem>{problems.blocks}</Problem>
          <ol className="oa-blocks">
            {value.blocks.map((block, i) => {
              const [name, Icon] = BLOCKS[block.kind];
              const shown = open === block.id;
              const title = block.title || block.text.slice(0, 40) || "Untitled";
              return (
                <li key={block.id} {...drag.props(block.id)} className={`${shown ? "open" : ""}${block.hidden ? " is-hidden" : ""}`}>
                  <div>
                    <span className="oa-grip" {...drag.grip(block.id)} aria-hidden="true">
                      <GripVertical size={15} />
                    </span>
                    <button type="button" aria-expanded={shown} onClick={() => { setOpen(shown ? "" : block.id); show(block.id); }}>
                      <Icon size={16} />
                      <span>
                        <b>{title}</b>
                        <small>{block.hidden ? `${name} · hidden` : name}</small>
                      </span>
                      {problems[`block.${block.id}`] && <CircleAlert size={15} className="oa-bad" aria-label="Needs fixing" />}
                      <ChevronDown size={16} />
                    </button>
                    <button type="button" className="icon-btn" aria-label={`Move ${title} up`} disabled={!i} onClick={() => set({ blocks: move(value.blocks, i, i - 1) })}>
                      <ArrowUp size={15} />
                    </button>
                    <button type="button" className="icon-btn" aria-label={`Move ${title} down`} disabled={i === value.blocks.length - 1} onClick={() => set({ blocks: move(value.blocks, i, i + 1) })}>
                      <ArrowDown size={15} />
                    </button>
                    <button type="button" className="icon-btn" aria-label={`${block.hidden ? "Show" : "Hide"} ${title}`} onClick={() => setBlock(block.id, { hidden: !block.hidden })}>
                      {block.hidden ? <EyeOff size={15} /> : <Eye size={15} />}
                    </button>
                    <button type="button" className="icon-btn" aria-label={`Remove ${title}`} onClick={() => set({ blocks: value.blocks.filter((b) => b.id !== block.id) })}>
                      <Trash2 size={15} />
                    </button>
                  </div>
                  {shown && <BlockEditor block={block} problem={problems[`block.${block.id}`]} onChange={(changes, tag) => setBlock(block.id, changes, tag)} />}
                </li>
              );
            })}
          </ol>
          {choosing ? (
            <div className="oa-kinds">
              {Object.entries(BLOCKS).map(([kind, [name, Icon, hint]]) => (
                <button key={kind} type="button" onClick={() => add(kind)}>
                  <Icon size={18} />
                  <b>{name}</b>
                  <small>{hint}</small>
                </button>
              ))}
            </div>
          ) : (
            <button type="button" className="oa-add-line" onClick={() => setChoosing(true)}>
              <Plus size={16} /> Add a part
            </button>
          )}
        </fieldset>
      </section>
      <section className="oa-live story" aria-label="Preview">
        <Button variant="secondary" icon={Eye} onClick={() => setFull(true)}>
          Full screen, as candidates see it
        </Button>
        <div ref={scroller}>
          <BriefStory company={shown} root={scroller} />
        </div>
      </section>
      {full && (
        <Over>
          <CompanyBrief company={shown} reader={SAMPLE_READER} onClose={() => setFull(false)} />
        </Over>
      )}
    </div>
  );
}
