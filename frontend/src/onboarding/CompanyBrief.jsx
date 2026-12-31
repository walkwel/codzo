// The company brief: a full-screen, view-only story about Walkwel. It is never a file: it
// can't be printed, selected or saved from the page, and it carries the reader's name.
import React, { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUpRight, EyeOff, Quote, X } from "lucide-react";
import { useLayer } from "../ui";
import Paragraphs from "./Paragraphs";

// "200+" counts up from zero; anything that isn't a small number just appears.
function Counted({ text, run }) {
  const match = /^(\D*)(\d{1,6})(\D*)$/.exec(text);
  const target = match ? Number(match[2]) : 0;
  const year = target >= 1900 && target <= 2100;
  const still = !match || year || (typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [value, setValue] = useState(still ? target : 0);
  useEffect(() => {
    if (still || !run) return undefined;
    let frame;
    const start = performance.now();
    const tick = (now) => {
      const part = Math.min(1, (now - start) / 1100);
      setValue(Math.round(target * (1 - (1 - part) ** 3)));
      if (part < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [run, still, target]);
  return match ? `${match[1]}${still ? target : value}${match[3]}` : text;
}

// Walkwel's own website, in a new tab. It isn't told where the reader comes from: the address of
// this page is their private link.
const Site = ({ company: { site, site_label: label } }) =>
  site ? (
    <a className="cb-site" href={site} target="_blank" rel="noopener noreferrer">
      {label} <ArrowUpRight size={17} aria-hidden="true" />
    </a>
  ) : null;

function Block({ block, number, root }) {
  const ref = useRef(null);
  const [seen, setSeen] = useState(false);
  // It appears once it has come a little into view, however many screens tall HR made it.
  useEffect(() => {
    const watcher = new IntersectionObserver(([entry]) => entry.isIntersecting && setSeen(true), { root: root?.current || null, rootMargin: "0px 0px -9% 0px" });
    watcher.observe(ref.current);
    return () => watcher.disconnect();
  }, [root]);
  return (
    <section className={`cb-block cb-${block.kind}${seen ? " seen" : ""}`} ref={ref} data-block={block.id}>
      {block.kind === "quote" ? (
        <blockquote>
          <Quote size={34} aria-hidden="true" />
          {block.title && <small>{block.title}</small>}
          <Paragraphs text={block.text} />
        </blockquote>
      ) : (
        <>
          {(block.title || block.text) && (
            <header>
              <span className="cb-number" aria-hidden="true">
                {String(number).padStart(2, "0")}
              </span>
              <div>
                {block.title && <h3>{block.title}</h3>}
                <Paragraphs text={block.text} />
              </div>
            </header>
          )}
          {block.kind === "photo" && block.image && <img src={block.image} alt={block.title || "Walkwel"} draggable={false} />}
          {block.kind === "stats" && (
            <dl>
              {block.items.map((item, i) => (
                <div key={i}>
                  <dt>{item.text}</dt>
                  <dd>
                    <Counted text={item.title} run={seen} />
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {block.kind === "chips" && (
            <ul>
              {block.items.map((item, i) => (
                <li key={i}>{item.title}</li>
              ))}
            </ul>
          )}
          {(block.kind === "cards" || block.kind === "steps") && (
            <ol>
              {block.items.map((item, i) => (
                <li key={i} style={{ "--i": i }}>
                  {block.kind === "cards" && <i aria-hidden="true">{String(i + 1).padStart(2, "0")}</i>}
                  <b>{item.title}</b>
                  {item.text && <p>{item.text}</p>}
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  );
}

// The story itself, also shown beside HR's editor.
export function BriefStory({ company, root }) {
  const blocks = (company.blocks || []).filter((b) => !b.hidden);
  let number = 0;
  return (
    <article className="cb-story">
      <div className="cb-hero">
        {company.eyebrow && <span>{company.eyebrow}</span>}
        <h2>{company.headline}</h2>
        <Paragraphs text={company.intro} />
        <Site company={company} />
        {blocks.length > 0 && (
          <span className="cb-scroll" aria-hidden="true">
            <ArrowDown size={16} /> Scroll to explore
          </span>
        )}
      </div>
      {blocks.map((block) => {
        if (block.kind !== "quote" && (block.title || block.text)) number += 1;
        return <Block key={block.id} block={block} number={number} root={root} />;
      })}
      <footer className="cb-end">
        See you soon.
        <Site company={company} />
      </footer>
    </article>
  );
}

export default function CompanyBrief({ company, reader, onClose }) {
  const dialog = useRef(null);
  const scroller = useRef(null);
  const [read, setRead] = useState(0);
  useLayer(dialog, onClose);
  const chapters = (company.blocks || []).filter((b) => !b.hidden && b.title && b.kind !== "quote");
  const stop = (e) => e.preventDefault();
  return (
    <div
      className="cb"
      ref={dialog}
      role="dialog"
      aria-modal="true"
      aria-label="About Walkwel"
      onContextMenu={stop}
      onCopy={stop}
      onCut={stop}
      onDragStart={stop}
    >
      <div className="cb-top">
        <span className="cb-brand">Walkwel</span>
        <nav aria-label="Chapters">
          {chapters.map((b) => (
            <button key={b.id} type="button" onClick={() => scroller.current?.querySelector(`[data-block="${b.id}"]`)?.scrollIntoView({ behavior: "smooth" })}>
              {b.title}
            </button>
          ))}
        </nav>
        <span className="cb-only">
          <EyeOff size={13} /> View only
        </span>
        <button type="button" className="cb-close" aria-label="Close" onClick={onClose}>
          <X size={20} />
        </button>
        <i className="cb-progress" style={{ transform: `scaleX(${read})` }} />
      </div>
      <div
        className="cb-scroller"
        ref={scroller}
        tabIndex={0}
        onScroll={(e) => {
          const el = e.currentTarget;
          setRead(Math.min(1, el.scrollTop / Math.max(1, el.scrollHeight - el.clientHeight)));
        }}
      >
        <BriefStory company={company} root={scroller} />
      </div>
      {reader && (
        <div className="cb-mark" aria-hidden="true">
          {Array.from({ length: 12 }, (_, i) => (
            <span key={i}>{reader}</span>
          ))}
        </div>
      )}
    </div>
  );
}
