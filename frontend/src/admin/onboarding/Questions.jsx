// The questions inbox: every conversation, those waiting for an answer first.
import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, CheckCheck, ExternalLink, Inbox, RotateCcw } from "lucide-react";
import { api } from "../../api";
import { Badge, Button, Loading, MiniAvatar } from "../../ui";
import { LoadEmpty, useData } from "../common";
import Chat from "../../onboarding/Chat";
import { Choice, relative } from "./parts";

const TONES = { open: ["Waiting for you", "amber"], answered: ["Answered", "green"], closed: ["Settled", "gray"] };

export default function Questions({ changes, onOpen, onChanged, onToast }) {
  const { data, error, loading, reload, setData } = useData("/admin/onboarding/questions", 15_000);
  const [show, setShow] = useState("open"),
    [id, setId] = useState(""),
    [busy, setBusy] = useState(false);
  // Something changed elsewhere, such as in the person's panel over this page: show it now.
  const shown = useRef(changes);
  useEffect(() => {
    if (shown.current === changes) return;
    shown.current = changes;
    reload();
  }, [changes, reload]);
  const threads = data?.threads || [];
  const waiting = threads.filter((t) => t.question_status === "open");
  const rows = show === "open" ? waiting : threads;
  const current = threads.find((t) => t.id === id) || null;
  const unread = current?.unread || 0;
  const update = (changes) => setData((d) => ({ threads: d.threads.map((t) => (t.id === id ? { ...t, ...changes } : t)) }));
  useEffect(() => {
    if (!id || !unread) return;
    api(`/admin/onboarding/people/${id}/messages/read`, { method: "POST" })
      .then(() => update({ unread: 0 }))
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, unread]);

  if (loading) return <Loading label="Opening questions…" />;
  if (!threads.length)
    return (
      <LoadEmpty icon={Inbox} error={error} reload={reload} title="No questions yet">
        When someone in onboarding asks something, it lands here. Your reply reaches them on their page and by email.
      </LoadEmpty>
    );
  const settle = async (action) => {
    setBusy(true);
    try {
      update(await api(`/admin/onboarding/people/${id}/messages/${action}`, { method: "POST" }));
      onChanged();
    } catch (e) {
      onToast({ tone: "rose", text: e.message });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className={`oa-inbox${current ? " reading" : ""}`}>
      <section>
        <Choice
          label="Show"
          small
          value={show}
          onChange={setShow}
          options={[
            { key: "open", text: `Waiting (${waiting.length})` },
            { key: "all", text: `All (${threads.length})` },
          ]}
        />
        <ul>
          {rows.map((t) => {
            const last = t.messages.at(-1);
            return (
              <li key={t.id}>
                <button type="button" className={`${t.id === id ? "on" : ""}${t.unread ? " unread" : ""}`} onClick={() => setId(t.id)}>
                  <MiniAvatar name={t.name} size="small" />
                  <span>
                    <b>{t.name}</b>
                    <small>{last ? `${last.sender === "hr" ? "HR: " : ""}${last.body}` : ""}</small>
                  </span>
                  <time>{relative(t.question_at)}</time>
                </button>
              </li>
            );
          })}
          {!rows.length && (
            <li className="oa-none">
              <CheckCheck size={26} />
              <b>All answered</b>
              <span>Nobody is waiting for a reply.</span>
            </li>
          )}
        </ul>
      </section>
      <section className="oa-thread">
        {current ? (
          <>
            <header>
              <button type="button" className="icon-btn oa-back" aria-label="Back to the list" onClick={() => setId("")}>
                <ArrowLeft size={19} />
              </button>
              <MiniAvatar name={current.name} />
              <div>
                <h3>{current.name}</h3>
                <small>{current.email}</small>
              </div>
              <Badge tone={TONES[current.question_status][1]}>{TONES[current.question_status][0]}</Badge>
              <Button variant="secondary" icon={ExternalLink} onClick={() => onOpen(current.id)}>
                Their form
              </Button>
              {current.question_status === "closed" ? (
                <Button variant="secondary" icon={RotateCcw} busy={busy} onClick={() => settle("reopen")}>
                  Reopen
                </Button>
              ) : (
                <Button variant="secondary" icon={CheckCheck} busy={busy} onClick={() => settle("close")}>
                  Mark settled
                </Button>
              )}
            </header>
            <Chat
              key={current.id}
              messages={current.messages}
              mine="hr"
              themName={current.name}
              onSend={async (body) => {
                const answer = await api(`/admin/onboarding/people/${id}/messages`, { method: "POST", body: { body } });
                update({ messages: answer.messages, question_status: "answered", question_at: Date.now() / 1000, unread: 0 });
                onChanged();
                onToast({ text: answer.emailed ? "Reply sent. They'll get it by email too." : "Reply saved. They'll see it on their page." });
              }}
              placeholder={`Reply to ${current.name.split(" ")[0]}…`}
              sendLabel="Send reply"
              emptyTitle=""
              emptyText=""
            />
          </>
        ) : (
          <div className="oa-none">
            <Inbox size={30} />
            <b>Choose a conversation</b>
            <span>Your reply reaches them on their page and by email.</span>
          </div>
        )}
      </section>
    </div>
  );
}
