// The ending page: what to bring, the company brief and questions for HR.
import React, { useState } from "react";
import { ArrowUpRight, Backpack, Building2, Check, MessageCircleQuestion, PartyPopper } from "lucide-react";
import { date, time } from "../api";
import Chat from "./Chat";

const PIECES = Array.from({ length: 36 }, (_, i) => ({
  "--x": `${(i * 37) % 100}%`,
  "--d": `${((i * 13) % 20) / 10}s`,
  "--t": `${3 + ((i * 7) % 20) / 10}s`,
  "--r": `${(i * 47) % 360}deg`,
  "--c": ["#eacb86", "#9d9af6", "#ffffff", "#13a57a", "#4d48df", "#dcb258"][i % 6],
}));

export default function FinishPage({ finish, submittedAt, justSubmitted, messages, onSend, onOpenCompany, opening, companyError, contact }) {
  const [packed, setPacked] = useState({});
  const count = Object.values(packed).filter(Boolean).length;
  return (
    <div className="ob-finish">
      <section className="ob-finish-hero">
        {justSubmitted && (
          <div className="ob-confetti" aria-hidden="true">
            {PIECES.map((style, i) => (
              <i key={i} style={style} />
            ))}
          </div>
        )}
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
      </section>

      <div className="ob-finish-grid">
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

        <button type="button" className="ob-explore" onClick={onOpenCompany} disabled={opening}>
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

        <section className="ob-card ob-questions">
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
