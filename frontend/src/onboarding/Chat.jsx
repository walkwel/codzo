// Questions between a candidate and the HR team (both sides use this).
import React, { useEffect, useRef, useState } from "react";
import { MessageCircleQuestion, SendHorizontal } from "lucide-react";
import { Button } from "../ui";
import { date, time } from "../api";

const LIMIT = 2000;

export default function Chat({ messages, mine, onSend, placeholder, emptyTitle, emptyText, themName, sendLabel = "Send" }) {
  const [text, setText] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const log = useRef(null);
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [messages.length]);
  const send = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      await onSend(text.trim());
      setText("");
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ob-chat">
      <div className="ob-chat-log" ref={log} role="log" aria-label="Messages" tabIndex={messages.length ? 0 : undefined}>
        {messages.length ? (
          messages.map((m) => (
            <div key={m.id} className={`ob-bubble${m.sender === mine ? " mine" : ""}`}>
              <p>{m.body}</p>
              <small>
                {m.sender === mine ? (m.author ? `${m.author} · ` : "You · ") : `${themName} · `}
                {date(m.created_at)}, {time(m.created_at)}
              </small>
            </div>
          ))
        ) : (
          <div className="ob-chat-empty">
            <MessageCircleQuestion size={26} />
            <b>{emptyTitle}</b>
            <span>{emptyText}</span>
          </div>
        )}
      </div>
      <form
        className="ob-chat-form"
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <textarea
          aria-label={placeholder}
          placeholder={placeholder}
          rows={2}
          maxLength={LIMIT}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send();
          }}
        />
        <Button type="submit" icon={SendHorizontal} busy={busy} disabled={!text.trim()}>
          {sendLabel}
        </Button>
      </form>
      {text.length > LIMIT * 0.9 && (
        <small className="ob-help">
          {text.length} of {LIMIT} characters
        </small>
      )}
      {error && (
        <p className="ob-problem" role="alert">
          <span>{error}</span>
        </p>
      )}
    </div>
  );
}
