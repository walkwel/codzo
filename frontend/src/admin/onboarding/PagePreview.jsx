// The ending page as candidates see it, made from the drafts on screen: beside HR's editors, and
// full screen at the size of a computer or a phone.
import React, { useLayoutEffect, useRef, useState } from "react";
import { Monitor, Smartphone, X } from "lucide-react";
import CompanyBrief from "../../onboarding/CompanyBrief";
import FinishPage from "../../onboarding/FinishPage";
import { useDraft } from "./drafts";
import { Choice, FullScreen, Over } from "./parts";
import { SAMPLE_READER, fill, previewCompany, previewDay } from "./preview";

export function EndingPage({ options, root }) {
  const finish = useDraft("finish").value,
    company = useDraft("company").value,
    day = useDraft("day").value;
  const [brief, setBrief] = useState(false);
  const received = useRef(Date.now() / 1000);
  return (
    <>
      <FinishPage
        finish={{ ...finish, headline: fill(finish.headline, options), message: fill(finish.message, options) }}
        day={previewDay(day, options)}
        root={root}
        submittedAt={received.current}
        messages={[]}
        onSend={async () => {
          throw new Error("This is a preview, so nothing is sent.");
        }}
        onOpenCompany={() => setBrief(true)}
        contact={{ email: options.contact_email, phone: options.contact_phone }}
      />
      {brief && (
        <Over>
          <CompanyBrief company={previewCompany(company)} reader={SAMPLE_READER} onClose={() => setBrief(false)} />
        </Over>
      )}
    </>
  );
}

// `at` is the part of the page to open it at.
export function FullPage({ options, at, onClose }) {
  const scroller = useRef(null);
  const [device, setDevice] = useState("desktop");
  useLayoutEffect(() => {
    const view = scroller.current,
      part = at && view.querySelector(at);
    if (part) view.scrollTop += part.getBoundingClientRect().top - view.getBoundingClientRect().top;
  }, [at, device]);
  return (
    <FullScreen label="The ending page, as candidates see it" onClose={onClose} className="oa-page">
      <header className="oa-fullbar">
        <div>
          <h2>The ending page</h2>
          <Choice
            label="Screen size"
            value={device}
            onChange={setDevice}
            options={[
              { key: "desktop", icon: Monitor, title: "Computer" },
              { key: "phone", icon: Smartphone, title: "Phone" },
            ]}
          />
        </div>
        <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
          <X size={21} />
        </button>
      </header>
      <div className={`oa-canvas ${device}`} ref={scroller}>
        <div className={`oa-sheet ob-box ${device}`}>
          <EndingPage options={options} root={scroller} />
        </div>
      </div>
    </FullScreen>
  );
}
