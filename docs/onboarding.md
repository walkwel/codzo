# Onboarding

Selected candidates fill in their joining form on the platform, and the HR team follows every step from **Onboarding** in the admin workspace.

## For the HR team

### Start onboarding

1. Open **Onboarding → Start onboarding**.
2. Choose the assessment, or search every assessment by name, email, roll number or phone. Tick the selected students, use **Shortlisted** to see only those marked in their reports, or press **Paste emails** and paste the list in any format. **Add by hand** is for a joiner who took no assessment here.
3. Check each email and phone number: candidates verify with exactly these. Anything that would lock someone out is marked in red.
4. Press **Continue**, choose how long the links work (14 days by default), look at the email, and **Send**.

Each person gets their own private link. The **People** tab shows who hasn't started, who is filling in the form, who has submitted, and any problem with a link or an email.

### Follow and finish

Open a person to read their answers and documents, answer their questions, see what happened and when, and:

- **Approve** the form, or **Ask for changes**: the form opens again with every answer kept, and your note reaches the candidate by email and on the form.
- Download the **Form PDF**, or **Everything (ZIP)** with the documents. **Spreadsheet** and **All forms & documents** on the People tab do the same for everyone, or for the people you tick.
- Send a reminder, give more time, copy or replace the link, switch it off, correct a name, email or phone, or delete the person with everything they gave.

**Questions** gathers what candidates ask. A reply reaches them on their page and by email.

### Change what candidates see

Each of these starts with a Walkwel default that is ready to use. Edits stay as a draft until you press **Save**; undo, redo and "go back to the default" are always there.

| Tab | What you can change |
| --- | --- |
| **Joining form** | Add, remove, hide, reorder and duplicate sections and questions. For each question: its words, kind of answer, required or optional, "Not applicable", hint, width, starting answer, limits, and for documents the file types, size (1–10 MB) and number of files. A repeating group lets candidates add as many entries as they need, such as skills. **Preview** is the candidate's own page, on a computer or a phone. |
| **Emails** | The onboarding email and the reminder, the button, the sender's name and the reply address. **Send yourself a test** sends the version on screen. |
| **Ending page** | The thank-you, what to bring on joining day, and the company and question cards. |
| **Company brief** | The view-only story of the company: text, numbers, cards, a timeline, tags, a quote and photos. |
| **Options** | Contact details, how long links work, and which alerts HR gets by email. |

Saving a changed form does not lose anyone's answers. People filling it in see the new version; a form already submitted keeps the questions it was submitted with.

## What candidates do

They open the link, enter the email and phone they registered with, and type the 6-digit code emailed to them. The form is split into short steps, saves as they type, and can be finished later or on another device. After submitting, the same link opens only the ending page: what to bring, the company brief, and a place to ask HR.

## How it is protected

- A link works only with that person's own email, phone and a fresh code. Wrong details get the same answer whichever part is wrong, so the page never reveals who was selected.
- Codes last 10 minutes and allow 5 tries. A new one can be asked for after 45 seconds, up to 6 an hour. Too many wrong tries pause sign-in for 30 minutes; HR sees this and can lift it.
- A session ends after 2 hours without activity, or 12 hours at most, and at once when HR closes or replaces the link.
- Answers are encrypted in the database and documents on disk. A document's type is checked from its contents, not its name.
- Every sign-in, upload, download and HR action is recorded on the person's **Activity** tab.
- The company brief has no file to download, can't be printed, and carries the reader's name. As with any page, a screenshot can't be prevented.
- Every administrator of the workspace can open Onboarding and its documents: there is one administrator role.

## For whoever runs the server

- **`CODZO_SECRET_KEY` is required.** Onboarding refuses to start without it, because the documents must be encrypted. Set it in `.env` for the API and the worker.
- **Never lose that key.** Answers and documents can't be read without it. To change it, use `CODZO_SECRET_KEY=new-key,old-key` and **keep the old key in the list for as long as onboarding records made with it exist**: unlike the email password, they are not encrypted again when you save the email settings.
- **Back up the database and the media volume together** (`platform-media`; documents are in its `onboarding` folder), and the key separately from both.
- **Email must work**, because sign-in codes are sent by email. Set it up under **Email settings**; see [invitation emails](deployment.md#invite-only-assessments-and-invitation-emails). The worker sends codes before any other email.
- **To send as `hr@walkweltech.com`**, use the Microsoft 365 option with that mailbox. The domain's mail records allow only Microsoft 365, so the same address sent through another service (Brevo, for example) is likely to land in spam until that service is authenticated for the domain.
- **With Microsoft 365, candidates see the mailbox's own name as the sender**, whatever *Sender's name* says: Microsoft ignores a name set by an application. To change it, rename the mailbox in Microsoft 365. Sent emails are kept in the mailbox's Sent Items, except sign-in codes.
- Links start with `CODZO_INVITE_LINK_BASE`, or the first `https://` origin in `CODZO_PUBLIC_ORIGIN`.
- A document can be up to 10 MB, so the web server in front must allow 10 MB request bodies. The provided Nginx files do.
- The database tables are added when the new version first starts. Nothing existing changes.

## Tests

- `tests/test_onboarding.py`: the rules, security, emails, files and downloads.
- `tests/onboarding_rules.json`: one set of examples that both the server and the page (`frontend/unit/onboardingRules.test.js`) must judge the same way.
- `frontend/e2e/onboarding.spec.js`: HR and candidate journeys in a real browser. It needs the QA mail server (`/__qa__/sent-mail`) to read codes.
