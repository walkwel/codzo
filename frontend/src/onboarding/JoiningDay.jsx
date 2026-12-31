// The joining day, hour by hour, always open on the ending page: a sunrise, then a dial whose sun
// travels from stop to stop as the reader scrolls, taps a time, uses the arrow keys or presses
// Play, and a send-off at dusk. HR's editor shows this same section beside the words.
//
// `root` is what scrolls when that isn't the page itself (HR's previews).
import React, { memo, useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowLeft, ArrowRight, CalendarDays, Pause, Play, RotateCcw } from "lucide-react";
import Confetti from "./Confetti";
import Paragraphs from "./Paragraphs";
import Skyline from "./Skyline";
import { arcPath, arcPoint, clock, clockText, howLong, inOrder, longDate, minutes, moment, placeAt, places, skyAt, startOf, stripPath, stripPoint, untilText } from "./day";
import { dayIcon } from "./icons";
import { calm, headOver, slideTo } from "./motion";

const LINE = 0.42; // how far down the screen a stop becomes the one being read
const ARC = { cx: 220, cy: 262, rx: 170, ry: 170, lift: 5 }; // the dial, in a box of 440 by 320
const STRIP = { from: 28, to: 372, foot: 27, rise: 9 }; // the same path on phones, in a box of 400 by 48
const MANY = 7; // more stops than this get smaller buttons there
const CROWD = 10; // more than this have no room for every time beside the dial either
const Town = memo(Skyline);

function useNow(every) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), every);
    return () => clearInterval(timer);
  }, [every]);
  return now;
}

// The clock runs from one time to the next instead of jumping.
function useRunning(target) {
  const [value, setValue] = useState(target);
  const at = useRef(target);
  useEffect(() => {
    const from = at.current;
    if (from === target) return undefined;
    const put = (next) => {
      at.current = next;
      setValue(next);
    };
    if (calm()) {
      put(target);
      return undefined;
    }
    const length = Math.min(1500, 650 + Math.abs(target - from) * 2.5);
    let start = 0,
      frame = 0;
    const tick = (now) => {
      start = start || now;
      const part = Math.min(1, (now - start) / length);
      const eased = part < 0.5 ? 2 * part * part : 1 - (2 - 2 * part) ** 2 / 2;
      put(part < 1 ? from + (target - from) * eased : target);
      if (part < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target]);
  return value;
}

// True once the element's top has come `up` percent up the screen, however tall it is.
function useSeen(ref, root, up) {
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (seen) return undefined;
    const watcher = new IntersectionObserver(([entry]) => entry.isIntersecting && setSeen(true), { root: root?.current || null, rootMargin: `0px 0px -${up}% 0px` });
    watcher.observe(ref.current);
    return () => watcher.disconnect();
  }, [ref, root, seen, up]);
  return seen;
}

function Countdown({ stops, startsAt }) {
  const state = moment(stops, startsAt, useNow(1000));
  if (state.when === "now") return <p className="jd-today">{untilText(state)}</p>;
  if (state.when !== "before" && state.when !== "today") return null;
  const { left } = state;
  const parts = [
    ["day", Math.floor(left / 86400)],
    ["hour", Math.floor(left / 3600) % 24],
    ["minute", Math.floor(left / 60) % 60],
    ["second", left % 60],
  ];
  return (
    <div className="jd-count" role="timer" aria-label={untilText(state)}>
      {parts.map(([name, value]) => (
        <span key={name} aria-hidden="true">
          <b key={value}>{String(value).padStart(2, "0")}</b>
          <small>{value === 1 ? name : `${name}s`}</small>
        </span>
      ))}
    </div>
  );
}

// The coloured bits that drift about the headline and lean away from the pointer: where each is, in
// percent, then where it is on a phone, whose words leave it only the edges.
const BITS = [
  ["dot", 6, 16, 4, 11], ["wave", 13, 34, 5, 67], ["tri", 5, 57, 3, 53], ["bar", 20, 12, 24, 4], ["dot", 24, 47], ["tri", 31, 9], ["bar", 11, 74, 11, 80], ["wave", 27, 69],
  ["dot", 94, 14, 93, 16], ["bar", 88, 31, 94, 38], ["wave", 80, 11, 68, 3], ["tri", 95, 49, 92, 54], ["dot", 76, 42], ["bar", 70, 8], ["tri", 87, 68, 86, 69], ["wave", 73, 71],
];
const Bits = () => (
  <div className="jd-bits" aria-hidden="true">
    {BITS.map(([kind, x, y, px, py], i) => (
      <i key={i} className={`${kind}${px ? "" : " wide"}`} style={{ "--x": `${x}%`, "--y": `${y}%`, "--px": `${px}%`, "--py": `${py}%`, "--i": i, "--k": ((i % 4) + 1) / 2 }}>
        {kind === "wave" && (
          <svg viewBox="0 0 34 14">
            <path d="M2 9C6 1 11 1 15 7s9 7 17-3" />
          </svg>
        )}
      </i>
    ))}
  </div>
);

// ---------------------------------------------------------------- the dial

const where = (point, width, height) => [`${(point.x / width) * 100}%`, `${(point.y / height) * 100}%`];

function Dial({ stops, active, live, playing, hold, onGo, onPlay, holder }) {
  const starts = stops.map((s) => minutes(s.start));
  const spots = places(starts); // on the dial by the clock; on phones evenly, with room for a thumb
  const even = starts.map((_, i) => (starts.length > 1 ? i / (starts.length - 1) : 0.5));
  const time = useRunning(starts[active]);
  const sky = skyAt(time);
  const sun = placeAt(time, starts, spots),
    evenSun = placeAt(time, starts, even);
  const { time: digits, half } = clock(time);
  const stop = stops[active];
  const at = (place, evenly) => {
    const point = arcPoint(place, ARC);
    const [x, y] = where(point, 440, 320),
      [px, py] = where(stripPoint(evenly, STRIP), 400, 48);
    // The time is written on the inner side of the arc.
    return { "--x": x, "--y": y, "--px": px, "--py": py, "--lx": `${((ARC.cx - point.x) / ARC.rx) * 41}px`, "--ly": `${((ARC.cy - point.y) / ARC.ry) * 41}px` };
  };
  return (
    <div className="jd-dial" ref={holder}>
      <div className="jd-view">
        <div className="jd-sky" aria-hidden="true">
          <i className="jd-air" style={{ background: `linear-gradient(${sky.top}, ${sky.middle} 50%, ${sky.low} 86%)` }} />
          <i className="jd-stars" style={{ opacity: sky.stars }} />
          <Town lights={Math.round(sky.lights * 10) / 10} />
        </div>
        <nav className={`jd-spots${stops.length > MANY ? " many" : ""}${stops.length > CROWD ? " crowd" : ""}`} aria-label="Stops of the day">
          <svg className="jd-arc" viewBox="0 0 440 320" aria-hidden="true">
            <path className="face" d="M112 262a108 108 0 0 1 216 0z" />
            <path className="way" d={arcPath(0, 1, ARC)} />
            <path className="gone" d={arcPath(0, sun, ARC)} />
          </svg>
          <svg className="jd-track" viewBox="0 0 400 48" preserveAspectRatio="none" aria-hidden="true">
            <path className="way" d={stripPath(1, STRIP)} />
            <path className="gone" d={stripPath(evenSun, STRIP)} />
          </svg>
          <i className="jd-sun" aria-hidden="true" style={{ ...at(sun, evenSun), "--sun": sky.sun }} />
          {stops.map((s, i) => {
            const Icon = dayIcon(s.icon);
            const { time: label } = clock(starts[i]);
            return (
              <button
                key={s.id}
                type="button"
                style={at(spots[i], even[i])}
                className={i === active ? "on" : i < active ? "gone" : ""}
                aria-current={i === active ? "step" : undefined}
                aria-label={`${clockText(s.start)}, ${s.title}`}
                title={s.title}
                data-live={live?.at === i || undefined}
                onClick={() => onGo(i)}
              >
                <Icon size={20} aria-hidden="true" />
                <small aria-hidden="true">{label}</small>
              </button>
            );
          })}
        </nav>
        <p className="jd-time" aria-hidden="true">
          <b>
            {digits} <small>{half}</small>
          </b>
          <span>{stop.end ? `to ${clockText(stop.end)}` : "onwards"}</span>
        </p>
      </div>
      <div className="jd-panel">
        <div className="jd-what">
          <small>
            Stop {active + 1} of {stops.length}
          </small>
          <strong key={stop.id}>{stop.title}</strong>
        </div>
        <div className="jd-controls">
          <button type="button" className="jd-step" aria-label="Previous stop" disabled={!active} onClick={() => onGo(active - 1)}>
            <ArrowLeft size={19} />
          </button>
          <button type="button" className="jd-play" aria-label={playing ? "Pause" : "Play the day"} onClick={onPlay}>
            {playing ? <Pause size={18} /> : <Play size={18} />}
            <span>{playing ? "Pause" : "Play the day"}</span>
            {playing && <i key={active} style={{ "--hold": `${hold}ms` }} />}
          </button>
          <button type="button" className="jd-step" aria-label="Next stop" disabled={active === stops.length - 1} onClick={() => onGo(active + 1)}>
            <ArrowRight size={19} />
          </button>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- one stop

function Stop({ stop, index, active, live, next, onNext }) {
  const Icon = dayIcon(stop.icon);
  const long = howLong(stop.start, stop.end);
  return (
    <li className={`jd-stop tint-${index % 3}${index === active ? " on" : ""}`} data-stop={stop.id} tabIndex={-1}>
      <article className="jd-card">
        {live && <span className="jd-live">{live.next ? "Up next" : "Happening now"}</span>}
        <header>
          <span className="jd-icon" aria-hidden="true">
            <Icon size={27} />
          </span>
          <div>
            <p className="jd-when">
              <time dateTime={stop.start}>{clockText(stop.start)}</time>
              {stop.end && (
                <>
                  {" to "}
                  <time dateTime={stop.end}>{clockText(stop.end)}</time>
                </>
              )}
              {long && <em>{long}</em>}
            </p>
            <h3>{stop.title}</h3>
          </div>
        </header>
        <Paragraphs text={stop.text} />
        {stop.items.length > 0 && (
          <ol>
            {stop.items.map((item, i) => {
              const Small = dayIcon(item.icon);
              return (
                <li key={i} style={{ "--i": i }}>
                  <span aria-hidden="true">
                    <Small size={20} />
                  </span>
                  <div>
                    <b>{item.title}</b>
                    {item.text && <p>{item.text}</p>}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </article>
      <button type="button" className="jd-next" onClick={onNext}>
        {next ? (
          <>
            <small>Next, {clockText(next.start)}</small>
            <b>{next.title}</b>
          </>
        ) : (
          <>
            <small>That's day one</small>
            <b>One last thing</b>
          </>
        )}
        <ArrowDown size={18} aria-hidden="true" />
      </button>
    </li>
  );
}

// ---------------------------------------------------------------- the whole day

function Day({ day, stops, root }) {
  const startsAt = day.starts_at ?? startOf(day.date, stops[0]?.start);
  const state = moment(stops, startsAt, useNow(20_000));
  const live = state.when === "now" ? state : null;
  const [reading, setReading] = useState(0),
    [playing, setPlaying] = useState(false);
  const active = Math.min(reading, stops.length - 1); // HR may have just removed the last one
  const box = useRef(null),
    hero = useRef(null),
    walk = useRef(null),
    dial = useRef(null),
    list = useRef(null),
    end = useRef(null);
  const risen = useSeen(hero, root, 28),
    ended = useSeen(end, root, 50); // the confetti waits until the send-off is what is being looked at
  // What floats about the headline rests while the reader is elsewhere on the page.
  useEffect(() => {
    const opening = hero.current;
    const watcher = new IntersectionObserver(([entry]) => opening.toggleAttribute("data-away", !entry.isIntersecting), { root: root?.current || null });
    watcher.observe(opening);
    return () => watcher.disconnect();
  }, [root]);
  const ids = stops.map((s) => s.id).join();
  const current = useRef(0);
  useEffect(() => {
    current.current = active;
  });

  // How high a card can sit and be seen whole, and the reading line, both in pixels from the top of
  // what scrolls; `top` is where that starts on the screen. On phones the dial is a strip above the cards.
  const measure = useCallback(() => {
    const view = root?.current || document.scrollingElement;
    const strip = dial.current.offsetWidth > box.current.offsetWidth * 0.75,
      stays = getComputedStyle(dial.current).position === "sticky";
    const clear = headOver(box.current) + (!strip ? 28 : stays ? dial.current.offsetHeight + 14 : 18);
    return { top: root?.current ? view.getBoundingClientRect().top : 0, strip, clear, line: Math.max(view.clientHeight * LINE, clear + 40) };
  }, [root]);

  // The last stop to pass the reading line is the one the dial shows.
  useEffect(() => {
    const read = () => {
      const { top, line } = measure();
      setReading(Math.max(0, [...list.current.children].filter((stop) => stop.getBoundingClientRect().top <= top + line).length - 1));
    };
    const page = root?.current || window;
    read();
    page.addEventListener("scroll", read, { passive: true });
    window.addEventListener("resize", read);
    return () => {
      page.removeEventListener("scroll", read);
      window.removeEventListener("resize", read);
    };
  }, [ids, measure, root]);
  // Each card arrives with a little motion.
  useEffect(() => {
    const watcher = new IntersectionObserver((entries) => entries.forEach((e) => e.isIntersecting && e.target.setAttribute("data-seen", "")), { root: root?.current || null, rootMargin: "0px 0px -9% 0px" });
    [...list.current.children].forEach((stop) => watcher.observe(stop));
    return () => watcher.disconnect();
  }, [ids, root]);

  // Bring a stop to the reading line: beside the dial a short card sits in the middle and a tall one
  // starts near the top; on phones each starts right below the strip.
  const go = useCallback(
    (index) => {
      const stop = list.current?.children[index];
      if (!stop) return;
      const { strip, clear, line } = measure();
      slideTo(stop, root, strip ? clear : Math.max(clear, Math.min(line - 24, line - stop.firstElementChild.offsetHeight / 2)));
    },
    [measure, root],
  );
  const finish = useCallback(() => slideTo(end.current, root), [root]);

  // Left and right walk through the day while it is on screen, except when they are needed for
  // typing or something is open on top of the page.
  useEffect(() => {
    const page = root?.current || document;
    const keys = (e) => {
      if (!["ArrowLeft", "ArrowRight"].includes(e.key) || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      const over = document.querySelector('[aria-modal="true"]');
      if (e.target.closest?.("input, textarea, select") || (over && !over.contains(box.current))) return;
      const { top, line } = measure(),
        area = walk.current.getBoundingClientRect();
      if (area.top > top + line || area.bottom < top + line) return;
      e.preventDefault();
      go(current.current + (e.key === "ArrowRight" ? 1 : -1));
    };
    page.addEventListener("keydown", keys);
    return () => page.removeEventListener("keydown", keys);
  }, [go, measure, root]);

  // Play: long enough on each stop to read it. Touching anything else hands the day back.
  const hold = 2600 + 900 * (stops[active]?.items.length || 0);
  useEffect(() => {
    if (!playing) return undefined;
    const page = root?.current || document;
    const halt = (e) => !e.target.closest?.(".jd-play") && setPlaying(false);
    const touches = ["wheel", "touchmove", "pointerdown", "keydown"];
    touches.forEach((name) => page.addEventListener(name, halt, { passive: true }));
    return () => touches.forEach((name) => page.removeEventListener(name, halt));
  }, [playing, root]);
  useEffect(() => {
    if (!playing) return undefined;
    const timer = setTimeout(() => {
      if (active < stops.length - 1) go(active + 1);
      else {
        setPlaying(false);
        finish();
      }
    }, hold);
    return () => clearTimeout(timer);
  }, [playing, active, hold, stops.length, go, finish]);
  const play = () => {
    if (!playing) go(active === stops.length - 1 ? 0 : active);
    setPlaying(!playing);
  };

  const lean = (e) => {
    const area = e.currentTarget.getBoundingClientRect();
    e.currentTarget.style.setProperty("--mx", ((e.clientX - area.left) / area.width - 0.5).toFixed(3));
    e.currentTarget.style.setProperty("--my", ((e.clientY - area.top) / area.height - 0.5).toFixed(3));
  };
  return (
    <section className="jd" aria-label="Your joining day" ref={box}>
      <div className={`jd-hero${risen ? " seen" : ""}`} ref={hero} onPointerMove={lean}>
        <i className="jd-rise" aria-hidden="true" />
        <Bits />
        <Town lights={0.4} sign="#1b2468" />
        <div className="jd-hello">
          {day.eyebrow && <span className="jd-eyebrow">{day.eyebrow}</span>}
          <h2>{day.headline}</h2>
          <Paragraphs text={day.intro} />
          {longDate(day.date) && (
            <span className="jd-date">
              <CalendarDays size={18} aria-hidden="true" /> {longDate(day.date)}
            </span>
          )}
          <Countdown stops={stops} startsAt={startsAt} />
          <button type="button" className="jd-start" onClick={() => go(live ? live.at : 0)}>
            {live ? "See what's on now" : "Walk through the day"}{" "}
            <span className="ob-nudge" aria-hidden="true">
              <ArrowDown size={18} />
            </span>
          </button>
        </div>
      </div>

      <div className="jd-walk" ref={walk}>
        <Dial stops={stops} active={active} live={live} playing={playing} hold={hold} onGo={go} onPlay={play} holder={dial} />
        <ol className="jd-stops" ref={list}>
          {stops.map((stop, i) => (
            <Stop key={stop.id} stop={stop} index={i} active={active} live={live?.at === i ? live : null} next={stops[i + 1]} onNext={() => (stops[i + 1] ? go(i + 1) : finish())} />
          ))}
        </ol>
      </div>

      <footer className={`jd-end${ended ? " seen" : ""}`} ref={end} tabIndex={-1}>
        <i className="jd-stars" aria-hidden="true" />
        {ended && <Confetti />}
        <div>
          {day.closing && <h2>{day.closing}</h2>}
          {longDate(day.date) && (
            <p>
              {longDate(day.date)}, {clockText(stops[0].start)}
              {untilText(state) && <b>{untilText(state)}</b>}
            </p>
          )}
          {day.facts.length > 0 && (
            <ul>
              {day.facts.map((fact, i) => {
                const Icon = dayIcon(fact.icon);
                return (
                  <li key={i} style={{ "--i": i }}>
                    <span aria-hidden="true">
                      <Icon size={22} />
                    </span>
                    <div>
                      <b>{fact.title}</b>
                      {fact.text && <p>{fact.text}</p>}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
          <button type="button" className="jd-again" onClick={() => go(0)}>
            <RotateCcw size={17} aria-hidden="true" /> Walk through it again
          </button>
        </div>
        <Town lights={1} sign="#fff" />
      </footer>
    </section>
  );
}

export default function JoiningDay({ day, ...rest }) {
  const stops = inOrder(day.stops);
  return stops.length ? <Day day={day} stops={stops} {...rest} /> : null;
}
