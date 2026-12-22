---
name: prepare-application
description: Prepare a job application from a specific job description and candidate-approved evidence. Tailor a resume draft, map form fields, check the final attachment, and reconcile a user-confirmed submission with local records. Does not fill or submit external forms.
---

# Prepare a job application

Use one role per run. This works without JobTrack; if the user uses it, carry the existing job ID through the preparation card, archive, and handoff. Follow the user's private workspace rules, but do not include them in shared files. Read only the relevant materials the user authorizes. In a fictional rehearsal, use only the supplied synthetic inputs; do not load private materials, visit a recruitment site, or write to the board or archive. Explain that an agent may send what it reads to its model provider; ask for excerpts or redacted inputs when full documents are unnecessary.

## Prepare a reviewable draft

1. **Identify the role.** Verify employer, role and location from the official JD or a user-provided copy. Record the source and date checked. Distinguish requirements from preferences; flag unknown eligibility, timing, or deadlines. If only an unverified summary is available, label the draft provisional and ask for the JD; do not declare a match or readiness to submit.
2. **Map requirements to evidence.** For each important requirement, record the JD excerpt, a local evidence reference, and proposed wording or a gap. Do not infer skills, dates, metrics, responsibilities, eligibility, or contact details. Distinguish personal contributions from team outcomes. Keep internal evidence references in the preparation card, not in the submit-ready text.
3. **Prepare the resume and form.** Keep the original and base resume intact; propose a separate, clearly labeled role-specific revision, or explain why the base version suffices. For form fields, use the user's provided field list or screenshots. Draft supported fields (including relevant optional or repeatable entries within form limits) and leave unknown values blank in copy-ready text. Separately list required gaps and fields that need the user's own entry or decision, such as IDs, references' contact details, declarations, and consent. If the form is not available, label proposed fields as suggestions, not as the site's requirements.
4. **Review the final file.** Check the actual file intended for submission, not just the source draft. Verify target employer, role, file name, exposed content, formatting, page breaks, and attachment requirements. Check for leftovers from another application. If the file isn't available or a required field is unresolved, say what is blocked. Don't call a draft ready or invent a passed check. The user reviews, fills and submits on the recruitment site; this skill does not enter data there, operate the submit button, or send email.

Return a **preparation card**: job ID if known; source/date and role identity; requirement → evidence → wording or gap; candidate resume file/version; field drafts and questions; attachment checks; status and one next action. By default return this in chat. If asked to save, confirm the job-specific destination outside the public checkout and preserve original material.

## Reconcile only after the user submits

- Chat approval of a draft, a filled form and a click are not proof of submission. A receipt must match the target role or a known application reference; a receipt for another role at the same employer does not count. If the outcome isn't confirmed, leave the actual submission date, actual resume version and `已投` status untouched; suggest checking for confirmation rather than retrying.
- When the user confirms submission with a receipt or another checkable confirmation, ask for the actual submission date and file/version used if missing. Archive only the actual submitted copy and confirmation in the user's private archive when authorized; do not replace a prior submission's files. If details are missing, say what could not be archived or recorded.
- For JobTrack, return the verified job ID, status, actual submission date, actual resume version or filename, and next step for manual entry. This skill only proposes the board update; it does not write to JobTrack or its database. Do not put full answers, contact information or raw receipts into board notes. Keep the same job ID in the private archive for lookup.
