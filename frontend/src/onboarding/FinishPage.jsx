// The ending page: what to bring, the way into the company brief, the joining day hour by hour
// (always open, so nobody misses it) and, at the end, questions for HR.
import React, { useRef, useState } from "react";
import { ArrowDown, ArrowUpRight, Backpack, Building2, CalendarClock, Check, MessageCircleQuestion, PartyPopper } from "lucide-react";
import { date, time } from "../api";
import Chat from "./Chat";
import Confetti from "./Confetti";
import JoiningDay from "./JoiningDay";
import { slideTo } from "./motion";

// `root` is what scrolls in HR's previews; `questions` is where the page's header leads.
export default function FinishPage({ finish, day, root, questions, submittedAt, justSubmitted, messages, onSend, onOpenCompany, opening, companyError, contact }) {
  const [packed, setPacked] = useState({});
  const plan = useRef(null);
  const count = Object.values(packed).filter(Boolean).length;
  return (
    <div className="ob-finish">
      <div className="ob-finish-in">
        <section className="ob-finish-hero">
          {justSubmitted && <Confetti />}
          <span className="ob-seal">
            <PartyPopper size={34} />
          </span>
          <h1>{finish.headline}</h1>
          <p>{finish.message}</p>
          {submittedAt && (
            <span className="ob-chip gold">
              <Check size={14} strokeWidth={3} /> Received {date(submittedAt)}, {time(submittedAt)}
            </span>
          )}
          {day && (
            <button type="button" className="ob-to-day" onClick={() => slideTo(plan.current, root)}>
              <CalendarClock size={19} aria-hidden="true" /> See your joining day{" "}
              <span className="ob-nudge" aria-hidden="true">
                <ArrowDown size={17} />
              </span>
            </button>
          )}
        </section>

        {finish.bring.length > 0 && (
          <section className="ob-card ob-bring">
            <header>
              <span className="ob-card-icon gold">
                <Backpack size={20} />
              </span>
              <div>
                <h2>{finish.bring_title}</h2>
                {finish.bring_note && <p>{finish.bring_note}</p>}
              </div>
            </header>
            <ul>
              {finish.bring.map((item, i) => (
                <li key={i}>
                  <label className={packed[i] ? "on" : ""}>
                    <input type="checkbox" checked={Boolean(packed[i])} onChange={() => setPacked((p) => ({ ...p, [i]: !p[i] }))} />
                    <i>{packed[i] && <Check size={13} strokeWidth={3} />}</i>
                    <span>
                      <b>{item.title}</b>
                      {item.note && <small>{item.note}</small>}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
            <small className="ob-help" aria-live="polite">
              {count === finish.bring.length ? "All packed. You're ready for day one!" : "Tick each one off as you pack it. This is only for you."}
            </small>
          </section>
        )}

        {/* Busy rather than disabled, so that closing the brief gives the focus back to this card. */}
        <button type="button" className="ob-explore" onClick={onOpenCompany} aria-busy={opening}>
          <span className="ob-explore-art" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          <span className="ob-card-icon light">
            <Building2 size={20} />
          </span>
          <strong>{finish.company_title}</strong>
          <span>{finish.company_text}</span>
          <em>
            {opening ? "Opening…" : "Explore the company"} <ArrowUpRight size={17} />
          </em>
          {companyError && <small role="alert">{companyError}</small>}
        </button>
      </div>

      {day && (
        <div className="ob-finish-day" ref={plan} tabIndex={-1}>
          <JoiningDay day={day} root={root} />
        </div>
      )}

      <div className="ob-finish-in">
        <section className="ob-card ob-questions" ref={questions} tabIndex={-1}>
          <header>
            <span className="ob-card-icon">
              <MessageCircleQuestion size={20} />
            </span>
            <div>
              <h2>{finish.questions_title}</h2>
              {finish.questions_text && <p>{finish.questions_text}</p>}
            </div>
          </header>
          <Chat
            messages={messages}
            mine="candidate"
            themName="Walkwel HR"
            onSend={onSend}
            placeholder="Type your question…"
            sendLabel="Ask HR"
            emptyTitle="No questions yet"
            emptyText="Timings, documents, travel, laptop: ask us anything."
          />
          {contact?.email && (
            <p className="ob-contact">
              Prefer email? Write to <a href={`mailto:${contact.email}`}>{contact.email}</a>
              {contact.phone && (
                <>
                  {" "}
                  or call <a href={`tel:${contact.phone.replace(/[^+\d]/g, "")}`}>{contact.phone}</a>
                </>
              )}
            </p>
          )}
        </section>
      </div>
    </div>
  );
}
