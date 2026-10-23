import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check } from "lucide-react";
import { Button, useLayer } from "./ui";

// A short spotlight tour. Each step highlights part of the page and says what it
// does. A step's target is a selector (or several, highlighted together); its
// optional `before` prepares the page first (for example, switching the editor).
// Steps whose target is not on this screen are skipped.
const PAD = 8;
const GAP = 14;
const EDGE = 12;

function elementsFor(target) {
  return (Array.isArray(target) ? target : [target]).map((selector) => document.querySelector(selector)).filter(Boolean);
}

function boxFor(target) {
  const boxes = elementsFor(target)
    .map((element) => element.getBoundingClientRect())
    .filter((box) => box.width > 0 && box.height > 0);
  if (!boxes.length) return null;
  const top = Math.min(...boxes.map((b) => b.top));
  const left = Math.min(...boxes.map((b) => b.left));
  return {
    top,
    left,
    width: Math.max(...boxes.map((b) => b.right)) - left,
    height: Math.max(...boxes.map((b) => b.bottom)) - top,
  };
}

const sameBox = (a, b) =>
  a === b || (a && b && ["top", "left", "width", "height"].every((key) => Math.abs(a[key] - b[key]) < 0.5));

// Where the card goes: below the highlight, else above, else beside it, else over
// its lower edge. Always inside the window.
function placeCard(box, height) {
  const viewW = window.innerWidth;
  const viewH = window.innerHeight;
  const width = Math.min(372, viewW - 2 * EDGE);
  const clampLeft = (value) => Math.min(Math.max(EDGE, value), viewW - width - EDGE);
  const clampTop = (value) => Math.min(Math.max(EDGE, value), Math.max(EDGE, viewH - height - EDGE));
  if (!box) return { top: clampTop((viewH - height) / 2), left: clampLeft((viewW - width) / 2), width };
  const centred = clampLeft(box.left + box.width / 2 - width / 2);
  const below = box.top + box.height + PAD + GAP;
  if (below + height <= viewH - EDGE) return { top: below, left: centred, width };
  const above = box.top - PAD - GAP - height;
  if (above >= EDGE) return { top: above, left: centred, width };
  const middle = clampTop(box.top + box.height / 2 - height / 2);
  if (viewW - (box.left + box.width) - PAD - GAP >= width + EDGE) return { top: middle, left: box.left + box.width + PAD + GAP, width };
  if (box.left - PAD - GAP >= width + EDGE) return { top: middle, left: box.left - PAD - GAP - width, width };
  return { top: clampTop(Math.min(box.top + box.height, viewH) - height - 2 * GAP), left: centred, width };
}

export function GuidedTour({ steps, onClose, label = "Guided tour" }) {
  const [index, setIndex] = useState(0),
    [box, setBox] = useState(null),
    [ready, setReady] = useState(false),
    [place, setPlace] = useState(null);
  const ref = useRef(null);
  const direction = useRef(1);
  const close = useRef(onClose);
  close.current = onClose;
  useLayer(ref, onClose);
  const step = steps[index];
  const last = index === steps.length - 1;

  useEffect(() => {
    let cancelled = false;
    setReady(false);
    (async () => {
      try {
        await step.before?.();
      } catch {}
      // The page may still be rendering what the step points at.
      const started = Date.now();
      while (!cancelled && !boxFor(step.target) && Date.now() - started < 2500) await new Promise((resolve) => setTimeout(resolve, 60));
      if (cancelled) return;
      const [element] = elementsFor(step.target);
      if (!element || !boxFor(step.target)) {
        const to = index + direction.current;
        if (to >= 0 && to < steps.length) setIndex(to);
        else close.current?.();
        return;
      }
      element.scrollIntoView({ block: "nearest", inline: "nearest" });
      setBox(boxFor(step.target));
      setReady(true);
    })();
    return () => {
      cancelled = true;
    };
  }, [index]);

  // Follow the highlight while the window resizes, scrolls or the layout settles.
  useEffect(() => {
    if (!ready) return;
    const measure = () => {
      const next = boxFor(step.target);
      if (next) setBox((current) => (sameBox(current, next) ? current : next));
    };
    const timer = setInterval(measure, 350);
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      clearInterval(timer);
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [ready, index]);

  // Measured after the step's text renders, before the browser paints it.
  useLayoutEffect(() => {
    setPlace(placeCard(ready ? box : null, ref.current?.offsetHeight || 220));
  }, [box, ready, index]);

  useEffect(() => {
    if (ready) ref.current?.querySelector(".tour-next")?.focus({ preventScroll: true });
  }, [ready, index]);

  const go = (delta) => {
    direction.current = delta;
    const to = index + delta;
    if (to >= steps.length) close.current?.();
    else if (to >= 0) setIndex(to);
  };
  const keys = (event) => {
    if (event.key === "ArrowRight") {
      event.preventDefault();
      go(1);
    } else if (event.key === "ArrowLeft" && index > 0) {
      event.preventDefault();
      go(-1);
    }
  };
  return (
    <div className={`tour-layer ${ready && box ? "" : "dim"}`} onMouseDown={(event) => event.preventDefault()}>
      {ready && box && (
        <div
          className="tour-spotlight"
          aria-hidden="true"
          style={{ top: box.top - PAD, left: box.left - PAD, width: box.width + 2 * PAD, height: box.height + 2 * PAD }}
        />
      )}
      <section
        ref={ref}
        className={`tour-card ${ready ? "" : "waiting"}`}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        aria-describedby="tour-step-body"
        style={place ? { top: place.top, left: place.left, width: place.width } : { visibility: "hidden" }}
        onKeyDown={keys}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="tour-card-top">
          <span className="tour-count">
            Step {index + 1} of {steps.length}
          </span>
          <button type="button" className="tour-skip" onClick={() => close.current?.()}>
            Skip tour
          </button>
        </div>
        <h3>{step.title}</h3>
        <p id="tour-step-body">{step.body}</p>
        <div className="tour-progress" aria-hidden="true">
          {steps.map((item, i) => (
            <i key={item.title} className={i === index ? "on" : i < index ? "done" : ""} />
          ))}
        </div>
        <div className="tour-actions">
          {index > 0 && (
            <Button type="button" variant="secondary" icon={ArrowLeft} onClick={() => go(-1)}>
              Back
            </Button>
          )}
          <Button type="button" className="tour-next" icon={last ? Check : ArrowRight} onClick={() => go(1)}>
            {last ? "Start coding" : "Next"}
          </Button>
        </div>
      </section>
    </div>
  );
}
