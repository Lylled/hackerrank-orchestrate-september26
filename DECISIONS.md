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
