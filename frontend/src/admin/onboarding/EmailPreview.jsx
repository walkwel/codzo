// An onboarding email exactly as the server will send it, kept apart from the page: its own
// frame, with scripts, links and forms switched off.
import React, { useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { useDraft } from "./drafts";
import { Problem } from "./parts";

export default function EmailPreview({ reminder = false, saved = true, mail }) {
  const draft = useDraft("email");
  const value = draft && (saved ? draft.saved : draft.value);
  const [message, setMessage] = useState(null),
    [error, setError] = useState(""),
    [height, setHeight] = useState(560);
  const request = useRef(0);
  const text = JSON.stringify(value || null);
  useEffect(() => {
    if (!value) return undefined;
    const id = ++request.current;
    const timer = setTimeout(
      async () => {
        try {
          const answer = await api("/admin/onboarding/email/preview", { method: "POST", body: { value, reminder } });
          if (id === request.current) {
            setMessage(answer);
            setError("");
          }
        } catch (e) {
          if (id === request.current) setError(e.message);
        }
      },
      message ? 350 : 0,
    );
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, reminder]);
  return (
    <div className="oa-mail">
      <div className="oa-mail-head">
        <span aria-hidden="true">W</span>
        <div>
          {/* Microsoft 365 shows the mailbox's own name, which only it knows, so the address is the honest preview. */}
          <b>{mail?.provider === "microsoft365" ? mail.sender : value?.sender_name || "Walkwel"}</b>
          <small>To Asha Verma (an example)</small>
          <strong>{message?.subject || "…"}</strong>
        </div>
      </div>
      {error && <Problem>{error}</Problem>}
      {message && (
        <iframe
          title="Email preview"
          sandbox="allow-same-origin"
          srcDoc={message.html}
          style={{ height }}
          onLoad={(e) => {
            const page = e.currentTarget.contentDocument;
            if (page?.body) setHeight(Math.min(2400, page.documentElement.scrollHeight + 2));
            page?.addEventListener("click", (event) => event.preventDefault());
          }}
        />
      )}
    </div>
  );
}
