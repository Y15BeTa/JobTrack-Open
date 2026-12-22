---
name: prepare-application
description: Prepare a job application from a specific job description and candidate-approved evidence. Tailor a resume draft, fill in supported form fields, and check the final attachment. Defaults to a reviewable draft for the user to submit; if the user explicitly grants standing authorization, submit the application and update their private job records.
---

# Prepare a job application

Use one role per run. This works without JobTrack; if the user uses it, carry the existing job ID through the preparation card, archive, and handoff. Follow the user's private workspace rules, but do not include them in shared files. Read only the relevant materials the user authorizes. In a fictional rehearsal, use only the supplied synthetic inputs; do not load private materials, visit a recruitment site, or write to the board or archive. Explain that an agent may send what it reads to its model provider; ask for excerpts or redacted inputs when full documents are unnecessary.

## Prepare a reviewable draft

1. **Identify the role.** Verify employer, role and location from the official JD or a user-provided copy. Record the source and date checked. Distinguish requirements from preferences; flag unknown eligibility, timing, or deadlines. If only an unverified summary is available, label the draft provisional and ask for the JD; do not declare a match or readiness to submit.
2. **Map requirements to evidence.** For each important requirement, record the JD excerpt, a local evidence reference, and proposed wording or a gap. Do not infer skills, dates, metrics, responsibilities, eligibility, or contact details. Distinguish personal contributions from team outcomes. Keep internal evidence references in the preparation card, not in the submit-ready text.
3. **Prepare the resume and form.** Keep the original and base resume intact; propose a separate, clearly labeled role-specific revision, or explain why the base version suffices. For form fields, use the user's provided field list or screenshots. Fill every field the evidence supports, not only required ones: include all applicable education, work, internship and project entries, and add repeatable entries where the form allows. List education from the highest degree first and include every degree. Leave unknown values blank in copy-ready text. Separately list required gaps and fields that need the user's own entry or decision, such as IDs, references' contact details, declarations, and consent. If the form is not available, label proposed fields as suggestions, not as the site's requirements.
4. **Review the final file.** Check the actual file intended for submission, not just the source draft. Verify target employer, role, file name, exposed content, formatting, page breaks, and attachment requirements. Check for leftovers from another application. If the file isn't available or a required field is unresolved, say what is blocked. Don't call a draft ready or invent a passed check. Unless the authorization below applies, the user reviews, fills and submits on the recruitment site.
5. **Return a preparation card.** Include job ID if known; source/date and role identity; requirement → evidence → wording or gap; candidate resume file/version; field drafts and questions; attachment checks; status and one next action. By default return this in chat. If asked to save, confirm the job-specific destination outside the public checkout and preserve original material.

## Optional: authorized autonomous submission

Only use this mode when the user's own instructions explicitly authorize submitting applications for a stated class of roles **and** updating their private job records. Standing authorization waives the per-application wait for the user, not the checks.

Before submitting each role, confirm:

- it is within the authorized class and meets the user's hard criteria; required qualifications, deadline, graduation/availability and location do not conflict or remain unknown;
- the requirements–evidence map and final-file checks above passed; no claim is unsupported and no other company's details remain;
- every evidence-supported field and repeatable entry is filled, including optional ones; no required unknown or fresh declaration is guessed;
- the site is one the user authorized this way. If a login, CAPTCHA or one-time code needs the user, stop that application and report it; never bypass it. Don't accept unrelated terms or pay fees; ordinary consent needed for this application is fine when the user authorized submitting it.

Respect the batch limit and scope in the user's instructions. Do not duplicate a role already confirmed as submitted.

## Browser interaction and user focus

When browser automation is available, prefer a separate background or headless browser (for example Playwright or CDP) over driving the user's visible browser. Keep navigation, form reading and filling, uploads and verification out of the user's foreground. Reuse an authorized login session when this can be done without exposing credentials. JobTrack API calls, file checks, JD snapshots and searches do not require a visible window.

Do not repeatedly bring Chrome or another visible window to the foreground as a convenience. If a login, CAPTCHA or one-time code needs the user, stop that application and report it; do not bypass it. If a site genuinely requires the visible browser, explain why first and get the user's agreement, then do the work in one short batch and pause if they say they are using the computer. A background run is not proof of success: confirm the exact role's confirmation page, text or screenshot, and record the browser mode, focus switching and reason in the private application log.

After the site shows a confirmation for this exact role (not just a same-employer receipt for another role), record the result while it is fresh:

- the actual submission date, exact submitted file name, SHA-256 and receipt/confirmation evidence in the user's private archive;
- in JobTrack or the user's record, set `已投`, the actual date and resume filename, and add a `投递` round with result `已参加`, a concise note and the receipt source. Read the current record and revision first; re-read after writing. If writing fails, leave a pending note — never claim it succeeded.
- a short run summary for the user's spot-check: which roles were submitted, the evidence path for each, and which were skipped or need a decision.
- a field-level application log in the user's private archive: for every field in the submitted form, record the final value (including unchanged, blank and locked entries), the source or evidence and the reason for the value or decision; also include a brief action timeline, caveats and a short list for human spot-check. Write a draft before submitting and complete it with the receipt afterward. Never put this log in the public repo.

## Review, correct and improve

Review cadence is a user preference, not a universal gate. Follow the batch size and checkpoints the user specifies (for example one, five or ten roles before a review). If they authorize a batch without intermediate reviews, continue through it and gather the logs and reminder for a single batch review; do not pause to ask for approval after each application. Stop early only for a hard stop condition in the user's rules (for example an unknown qualification, a fresh declaration, login, CAPTCHA or a code requiring the user).

At the agreed review point, explicitly remind the user to spot-check the field-level log, starting with flagged items. When the user reports an error or a changed preference, append the correction to the private record without overwriting the original evidence, and update the private requirement, answer source or checklist that led to the mistake so it is not repeated. If the lesson is generic, propose a public skill or documentation change; never include the user's private data.

## If the user submits manually

- Chat approval of a draft, a filled form and a click are not proof of submission. A receipt must match the target role or a known application reference; a receipt for another role at the same employer does not count. If the outcome isn't confirmed, leave the actual submission date, actual resume version and `已投` status untouched; suggest checking for confirmation rather than retrying.
- When the user confirms submission with a receipt or another checkable confirmation, ask for the actual submission date and file/version used if missing. Archive only the actual submitted copy and confirmation in the user's private archive when authorized; do not replace a prior submission's files. If details are missing, say what could not be archived or recorded.
- For JobTrack in a manual-only workspace, return the verified job ID, status, actual submission date, actual resume version or filename, and next step for manual entry; do not write the board. In an authorized autonomous run, use the record procedure above. Do not put full answers, contact information or raw receipts into board notes. Keep the same job ID in the private archive for lookup.