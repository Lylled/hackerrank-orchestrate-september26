# Decisions

## 2026-12-04 — LLM provider and model: Anthropic, Claude Opus 5.5
- What: use Claude Opus 5.5 (`claude-opus-5-5`) for the model-driven parts (reading messages and receipt images, drafting explanations).
- Why: the model's share of the work is small (~215 messages, 16 images, 250 explanations), so cost is low (~$7 estimated per full run) and extraction quality matters most, since errors flow straight into the deterministic money logic. Alternatives considered: Sonnet 5.5 (~$3.5/run, slightly weaker), Haiku 5.5 (~$0.20/run, higher misread risk).
- Result: not measured yet.

## 2026-12-04 — Model/code split: model extracts facts only, code writes the explanation
- What: the LLM only reads messages and receipt images and returns structured facts (schema-validated JSON). All forecasting, decision rules and `decision_explanation` are deterministic code; explanations come from one template per decision type.
- Why: the specification only asks for a short, grounded explanation scored on "usefulness and consistency". The 25 sample explanations are formulaic (85-158 chars: action + amount + date + safety reason, where "at least X" is the profile's `minimum_balance_to_keep`), so templates can match them and cannot contradict the other fields. Cheaper (~215 message + 16 image calls instead of +250 explanation calls) and more consistent. Alternatives: model drafts the explanation from computed facts (better prose, needs a contradiction check); model decides via tools (rejected: against "model describes, code decides").
- Result: not measured yet. Revisit after the first eval if templates read poorly on edge cases.

## 2026-12-04 — Design principle: build a general financial agent, not one fitted to this dataset
- What: the code must work on other, similar data, not only on the 250 supplied requests. No rules, keyword lists, thresholds or templates written for specific rows, users, merchants or phrasings found in this dataset; behavior follows the rules in the specification and general financial reasoning.
- Why: owner's decision. Hardcoded labels and file-specific answers are already forbidden by the rules (README.md "not use … hardcoded labels"; challenge page https://www.hackerrank.com/contests/hackerrank-orchestrate-september26/challenges/buy-or-wait: "Must avoid hardcoded test labels or file-specific answers"). This principle goes further: no rules fitted to this dataset's patterns either (e.g. keyword lists built from its templated phrasings, thresholds tuned to make samples pass), since that goes against the spirit of the challenge; the goal is a working financial decision agent. Tradeoff accepted: some extra build time and possibly a few points where such pattern-fitting would have scored higher.
- How to apply: dataset profiling informs design but is not encoded as special cases; every rule must be justifiable from the specification without pointing at a specific row; keep a held-out subset of samples untouched while tuning to detect overfitting.
- Result: not measurable as a single number; reviewed at each egm-lite review.

## 2026-12-04 — Evidence extraction: one model call per message/image, conflict resolution in code
- What: one LLM call per message and per image returns a structured, schema-validated fact, including which financial event it refers to (or none). Deterministic code then merges facts with financial-event rows using the AGENTS.md 6.3 order: explicit cancellation/settlement/amendment, then newer record from the same source, then settled event, then the financially safer interpretation.
- Why: measured on the supplied data, no message refers to another message (207 users have one evidence item, 12 have one image + one message on the same event lifecycle); conflicts are between evidence and event rows, which 6.3 governs and code can test. Per-item calls also limit a prompt injection to one item. Following the general-agent principle above, the merge also handles evidence that references other evidence (newer record wins), even though the supplied data has none. Alternatives: one call per item without code-side resolution (no place for 6.3 rules); one call per user with all evidence (model resolves conflicts, larger injection blast radius).
- Result: not measured yet. Open risk: 176/215 messages have a blank related_event_id, so event matching is the hardest extraction step.

## 2026-12-04 — Evidence-to-event linking: use given ids, otherwise describe and let code apply
- What: when a message/image has `related_event_id`, code uses it and the model only extracts what changed. When it is blank, the model does not pick an event row; it extracts a description (counterparty, category, change type, new amount/date). Code applies that description to a recurring series it detected from history (e.g. future rent), a forecast item (e.g. next salary), or nothing (information only, e.g. investment value moved, unconfirmed prize). Code validates every id the model returns against the user's events.
- Why: AGENTS.md 6.1 states a blank `related_event_id` means no one-to-one event row exists (176/215 messages), so choosing a single row would invent a link. Avoids a hand-tuned date window (linked messages fall -10..+7 days from the event; not encoded), in line with the general-agent principle. Alternatives: model picks from all 56-129 user events; model describes and code matches to rows by fuzzy rules; both rejected because they force a row link the spec says does not exist.
- Result: not measured yet.

## 2026-12-04 — Forecasting: recurrence detection, future income, conservative variable spending
- What:
  - A. Recurrence: group past events into series (category + description); a series is recurring only when its gaps are regular (e.g. weekly, fortnightly, monthly or same day of month, at least 3 occurrences, gaps within a tolerance). Project each recurring series forward from its last occurrence over the 90-day window after `request_date`.
  - B. Income: project recurring salary only when history supports it (at least 2-3 regular settled payments), using the lowest recent amount on the expected settlement day. Never project bonuses, refunds, windfalls or other one-off credits.
  - C. Variable essential spending (e.g. groceries, utilities, transport): each projected occurrence uses the highest amount in a recent window (e.g. last 3 months).
- Why: history ends at `request_date` (only 47 `scheduled` rows lie after it), so the 90-day forecast must be projected. 222/275 requests have salary history but no future salary row; the spec forecasts with "recurring income and expenses" and forbids only unsupported income. Series-based detection keeps payment timing, which matters for the minimum-balance check. Highest-recent amount is the simplest defensible conservative estimate. Thresholds (occurrence count, tolerance, window) are set from general reasoning, not tuned to samples (general-agent principle). Alternatives: monthly category averages (loses timing); event rows only (no forecast possible); scheduled/confirmed income only (most requests would become not_affordable); percentile or mean for variable spending (tunable or not conservative).
- Result: not measured yet. Revisit C if tests show it is too strict (e.g. one unusual large purchase dominating).

## 2026-12-04 — Images: structured vision extraction; unconfirmed amounts fall back to not_recommended
- What: one vision call per image returns a Pydantic-validated record (`total_amount`, `currency`, `document_date`, `due_date`, `amount_after_due_date`, `document_type`, `legible`). Code fills the linked event's amount. If the image currency differs from the event currency, code converts with `exchange_rates.csv` for the settlement date and stated direction. If the amount cannot be confirmed (file missing, illegible, invalid after retries, or no exchange rate), the request gets `not_affordable` / `not_recommended`, `amount_safe_to_pay` 0, `payment_plan` none, an explanation naming the unconfirmed bill, and a row in a separate review file (not output.csv). For bills with an on-time and a late amount, code applies the 6.3 "financially safer interpretation": the late amount unless the plan pays by the due date.
- Why: all 16 images link to events whose `amount` is blank, so the image is the only amount source. Vision extraction handles handwriting (e.g. image_14) and keeps due-date information (e.g. image_05). The allowed labels are fixed (problem_statement.md "Allowed values"), so no custom "unknown" label; the spec names `not_recommended` as the fallback when no safe payment is available. Alternatives: OCR + parsing (fails on handwriting, rules fitted to 16 layouts); total only (loses due-date data); category-max estimate for unknown amounts (rejected by owner as unsafe: an unusual bill can exceed recent spending); omitting the event (hides a debit).
- Result: not measured yet; expected few or no unreadable images, to be confirmed.

## 2026-12-04 — Safety gate: layered (deterministic gate, delimited untrusted input, schema validation, model flags)
- What: (1) a deterministic gate before any model call matches a short list of high-precision, general prompt-injection patterns in English and Indonesian; a match excludes the evidence item, logs the reason, and cannot be overridden by the model. (2) Remaining evidence is sent to the model clearly delimited as untrusted data. (3) Output is a fixed Pydantic schema; code validates every field (ids exist for the user, amounts and dates plausible, currency known). (4) The schema includes flags such as `is_unverified_claim` and `requests_payment_from_user`; code rule: flagged evidence can never add money to the forecast, it can only be ignored or make the forecast more conservative.
- Why: the data has no direct prompt injection but one scam-style message (message_142: cash prize requiring a fee) and benign instruction-like lines that a crude keyword gate would flag. The guidelines require a deterministic gate before the model; the general-agent principle requires handling injections not present in this data. Patterns are generic attack phrasing, not fitted to this dataset. Alternatives: keyword gate only (misses paraphrases and scams); schema validation only (no pre-model gate, plausible false facts pass).
- Result: not measured yet; adversarial cases to be added to the eval set.

## 2026-12-04 — Evaluation: samples plus owner-approved edge cases, per-field scoring, 6 held-out samples
- What: evaluate on the 25 public samples plus ~8-12 own edge cases (prompt injection in English and Indonesian, scam message, missing/unreadable image, currency mismatch, bill with late fee, request without salary history), authored with rampstack-skills:test-case-authoring; the owner approves every expected answer. Scoring per field: exact match for labels and spending-change actions, amounts within 0.01, payment_plan compared entry by entry, dates exact, and a code check that every number and date in the explanation matches the output fields. Every run reports per-field and per-row results and the diff to the previous run. Hold out 6 samples, drawn once with a fixed seed stratified by label group before any code exists (partial_payment has one sample and stays in development); 19 for development.
- Why: the samples contain none of the safety cases decided earlier, so they would go untested. Template explanations can be checked exactly in code, so no LLM judge is needed. Held-out samples detect overfitting (general-agent principle). Alternatives: samples only (safety rules untested); LLM judge for explanations (unnecessary cost and variance).
- Result: not measured yet.

## 2026-12-04 — Safety gate amendment: threat-model pass over all inputs and outputs (T1-T6)
- What: extends the layered safety gate beyond messages. T1 images: the vision call also returns `visible_text`; code runs the deterministic gate on it before any fact from that image is used, and the "flagged evidence never adds money" rule applies. T2 `request_text` is never sent to the model; decisions use the structured request columns only. T3 event `description` text sent to the model is delimited as untrusted data. T4 output CSV cells starting with `=`, `+`, `-` or `@` are neutralised before writing. T5 the LLM call log stores request bodies and responses only, never headers; a test asserts the API key does not appear in logs. T6 free text over a length cap is not sent to the model and is flagged for review.
- Why: a lightweight manual threat-model pass (the threat-model skill named in the guidelines is not installed) found that the first gate decision only covered messages. Current data has 0 injection or formula matches in request_text, event descriptions and payment options, so these cover unseen inputs (general-agent principle).
- Result: not measured yet; T1, T4, T5, T6 get edge cases or unit tests.

## 2026-12-04 — Held-out samples drawn
- What: request_05, request_06, request_09, request_12, request_14, request_23 (method and seed in evaluation/heldout_samples.txt). One per label group with >= 2 samples, plus a second not_affordable (largest group); 19 samples remain for development.
- Why: implements the evaluation decision before any code exists, so the draw cannot be influenced by results.
- Result: n/a.

## 2026-12-04 — Held-out replacement: request_23 -> request_08
- What: request_23 replaced by request_08 in evaluation/heldout_samples.txt. Continuing the same seeded sequence, the first replacement pick was request_04, which had also been inspected, so ids inspected after the draw (request_03, request_04, request_23) were excluded and the sequence gave request_08.
- Why: request_23's labels were inspected after the draw while checking same-day ordering, so it no longer measures unseen performance. Note: during brainstorming, before the draw, explanation texts of request_01-06 were read for format (incl. held-out request_05 and request_06); judged acceptable because no design was tuned on their outcomes.
- Result: held-out set is request_05, request_06, request_08, request_09, request_12, request_14.

## 2026-12-04 — Same-day ordering: counted credits before debits
- What: within one forecast day, all counted credits (settled or confirmed income, history-supported projected salary) are applied before debits. Pending or unconfirmed credits are never counted.
- Why: the spec counts confirmed salary on its settlement date, i.e. the money is available that day; sample request_04's earliest full-payment date falls on a salary day. Applied to all counted income, not only salary, for consistency (general-agent principle). Alternative: debits first (stricter; would push B0's earliest date from 03-25 to 03-26).
- Result: covered by baseline B0 in docs/edge-case-plan.md.

## 2026-12-04 — Edge-case plan approved
- What: docs/edge-case-plan.md: synthetic baseline B0 and cases EC-01..EC-16 with owner-approved expected results; fixtures in tests/fixtures/<case>/ (same layout as dataset/, data-folder argument defaulting to dataset/); EC-05 image is a committed PNG fixture.
- Why: implements the evaluation decision; covers safety cases the samples lack.
- Result: not run yet.

## 2026-12-04 — Implementation plan defaults OD-1..OD-5
- What: plan docs/superpowers/plans/2026-12-04-buy-or-wait.md. OD-1 spending changes: fewest changes, then least total reduction, then lowest event ids; reduce_to uses `minimum_allowed_amount`; changes reference the series' latest event. OD-2 recurrence: weekly/fortnightly/monthly, tolerance ±2/±3 days, min 3 occurrences (salary 2), active if last occurrence within 1.5 cadences, recent window 90 days. OD-3 amount_safe_to_pay floored to 0.01; whole numbers without decimals, others 2 decimals. OD-4 scheduled credits count on settlement_date. OD-5 (owner's wording): small clear choices are made and listed as PROVISIONAL for morning review; big or hard-to-reverse choices stop the build until the owner returns; security questions take the safest option.
- Why: OD-5 set by the owner; OD-1..OD-4 proposed in the plan, owner commented only on OD-5, treated as accepted unless the owner changes them at the start of the build session.
- Result: n/a.

## 2026-12-04 — OD-1..OD-4 confirmed by the owner
- What: at the start of the build session the owner confirmed OD-1..OD-4 as written in the plan, real API calls overnight (including the full run), self-review at the end of the build followed by an owner-run /egm-lite review, and pushing after every task.
- Why: owner's answer "All fine" to the pre-build questions.
- Result: n/a.
