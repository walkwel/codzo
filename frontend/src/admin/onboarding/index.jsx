// Onboarding, for the HR team: people, questions, and everything candidates see.
import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, Building2, CalendarClock, ClipboardList, Flag, Mail, MessageCircleQuestion, RefreshCw, ShieldAlert, SlidersHorizontal, UserPlus, UsersRound } from "lucide-react";
import { Button, Empty, Loading, PageHeading } from "../../ui";
import { LoadEmpty, plural, useData } from "../common";
import DayEditor from "./DayEditor";
import { claimDrafts, seedDraft, useDraft } from "./drafts";
import EmailEditor from "./EmailEditor";
import FormBuilder, { FormOverview } from "./FormBuilder";
import Options from "./Options";
import { CompanyEditor, FinishEditor } from "./PageEditors";
import People, { StartPanel } from "./People";
import PersonDrawer from "./PersonDrawer";
import Questions from "./Questions";
import StartWizard from "./StartWizard";
import { Toast } from "./parts";

const TABS = [
  ["people", "People", UsersRound],
  ["questions", "Questions", MessageCircleQuestion],
  ["form", "Joining form", ClipboardList],
  ["email", "Emails", Mail],
  ["finish", "Ending page", Flag],
  ["company", "Company brief", Building2],
  ["day", "Joining day", CalendarClock],
  ["options", "Options", SlidersHorizontal],
];
const PARTS = ["form", "email", "finish", "company", "day", "options"];
const SAVED = {
  email: "Emails saved. The next ones you send will use them.",
  finish: "Ending page saved. Candidates see it now.",
  company: "Company brief saved. Candidates see it now.",
  day: "Joining day saved. Candidates see the change now.",
  options: "Options saved.",
};

export default function Onboarding({ who, navigate, onChanged }) {
  const overview = useData("/admin/onboarding", 15_000);
  const config = useData("/admin/onboarding/config");
  const [tab, setTab] = useState("people"),
    [person, setPerson] = useState(""),
    [starting, setStarting] = useState(false),
    [builder, setBuilder] = useState(null),
    [toast, setToast] = useState(null),
    [changes, setChanges] = useState(0);
  const { data } = overview;
  const tabs = useRef(null);
  // On a phone the tabs scroll sideways: keep the open one in view.
  useEffect(() => {
    const bar = tabs.current,
      on = bar?.querySelector(".on");
    if (on) bar.scrollTo({ left: on.offsetLeft - (bar.clientWidth - on.offsetWidth) / 2, behavior: "smooth" });
  }, [tab]);
  claimDrafts(who);
  // While an update goes live, this page can be ahead of the server for a moment and know a part the server doesn't.
  const ahead = Boolean(config.data) && PARTS.some((key) => !config.data[key]);
  useEffect(() => {
    if (config.data && !ahead) for (const key of PARTS) seedDraft(key, config.data[key]);
  }, [config.data, ahead]);
  const drafts = Object.fromEntries(PARTS.map((key) => [key, useDraft(key)])); // eslint-disable-line react-hooks/rules-of-hooks
  const ready = PARTS.every((key) => drafts[key]);
  const refresh = () => {
    overview.reload();
    setChanges((n) => n + 1);
    onChanged();
  };
  // Gone from the list at once, even when the refreshed list is slow to arrive.
  const forget = (id) => {
    setPerson("");
    refresh();
    overview.setData((old) => old && { ...old, people: old.people.filter((p) => p.id !== id) });
  };
  const saved = (key) => (part) => {
    refresh();
    const filling = part?.filling;
    setToast({ text: key === "form" ? `Form saved.${filling ? ` ${plural(filling, "person", "people")} filling it in now will see the new version; their answers are kept.` : " New candidates will see it."}` : SAVED[key] });
  };

  const reload = () => {
    overview.reload();
    config.reload();
  };
  if (ahead)
    return (
      <Empty
        icon={RefreshCw}
        title="Onboarding is being updated"
        action={
          <Button variant="secondary" icon={RefreshCw} onClick={reload}>
            Try again
          </Button>
        }
      >
        The server hasn't switched to the new version yet. Try again in a minute. If this stays, ask whoever runs the server to restart it.
      </Empty>
    );
  if (overview.loading || (!ready && !config.error)) return <Loading label="Opening onboarding…" />;
  if (!data || !ready) return <LoadEmpty icon={UsersRound} error={overview.error || config.error || "Not loaded"} reload={reload} />;
  const waiting = data.people.filter((p) => p.question_status === "open").length;
  const options = drafts.options.saved;
  return (
    <>
      <PageHeading eyebrow="NEW JOINERS" title="Onboarding" description="From selected to day one: send each person their form, follow along, and have everything ready.">
        <Button icon={UserPlus} onClick={() => setStarting(true)}>
          Start onboarding
        </Button>
      </PageHeading>

      {!data.encrypted && (
        <div className="oa-banner rose" role="alert">
          <ShieldAlert size={20} />
          <div>
            <b>Onboarding can't start on this server yet</b>
            <p>Documents and answers must be stored encrypted. Ask whoever runs the server to set CODZO_SECRET_KEY, then reload this page.</p>
          </div>
        </div>
      )}
      {data.encrypted && !data.mail.ready && (
        <div className="oa-banner amber" role="status">
          <AlertTriangle size={20} />
          <div>
            <b>Emails can't be sent right now</b>
            <p>{data.mail.reason} Candidates also need email to receive their sign-in code.</p>
          </div>
          <Button variant="secondary" onClick={() => navigate("email")}>
            Email settings
          </Button>
        </div>
      )}

      <div className="oa-shell">
        <nav className="oa-nav" aria-label="Onboarding" ref={tabs}>
          {TABS.map(([key, label, Icon]) => (
            <button key={key} type="button" className={tab === key ? "on" : ""} aria-current={tab === key ? "page" : undefined} onClick={() => setTab(key)}>
              <Icon size={17} />
              {label}
              {key === "questions" && waiting > 0 && <span className="hot">{waiting}</span>}
              {key === "people" && data.people.length > 0 && <span>{data.people.length}</span>}
              {drafts[key]?.dirty && <i title="Unsaved changes" aria-label="Unsaved changes" />}
            </button>
          ))}
        </nav>
        <div className="oa-tab" key={tab}>
          {tab === "people" &&
            (data.people.length ? (
              <People data={data} reload={refresh} onOpen={setPerson} onStart={() => setStarting(true)} onToast={setToast} />
            ) : (
              <StartPanel form={data.form} onStart={() => setStarting(true)} />
            ))}
          {tab === "questions" && <Questions changes={changes} onOpen={setPerson} onChanged={refresh} onToast={setToast} />}
          {tab === "form" && <FormOverview onOpen={setBuilder} />}
          {tab === "email" && <EmailEditor mail={data.mail} placeholders={config.data?.placeholders || {}} onSaved={saved("email")} onSettings={() => navigate("email")} />}
          {tab === "finish" && <FinishEditor options={options} onSaved={saved("finish")} />}
          {tab === "company" && <CompanyEditor onSaved={saved("company")} />}
          {tab === "day" && <DayEditor options={options} today={config.data?.today || ""} onSaved={saved("day")} />}
          {tab === "options" && <Options onSaved={saved("options")} />}
        </div>
      </div>

      {builder && <FormBuilder start={builder} today={config.data?.today || ""} onClose={() => setBuilder(null)} onSaved={saved("form")} />}
      {person && <PersonDrawer key={person} id={person} mail={data.mail} linkDays={options.link_days} onClose={() => setPerson("")} onChanged={refresh} onDeleted={forget} onToast={setToast} />}
      {starting && (
        <StartWizard
          data={data}
          today={config.data?.today || ""}
          onClose={() => setStarting(false)}
          onDone={() => {
            setTab("people");
            refresh();
          }}
          onEditEmail={() => {
            setStarting(false);
            setTab("email");
          }}
          onEditDay={() => {
            setStarting(false);
            setTab("day");
          }}
        />
      )}
      <Toast toast={toast} onClose={() => setToast(null)} />
    </>
  );
}
