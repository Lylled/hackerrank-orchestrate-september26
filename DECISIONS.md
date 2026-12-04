# Decisions

## 2026-12-04 — LLM provider and model: Anthropic, Claude Opus 5.5
- What: use Claude Opus 5.5 (`claude-opus-5-5`) for the model-driven parts (reading messages and receipt images, drafting explanations).
- Why: the model's share of the work is small (~215 messages, 16 images, 250 explanations), so cost is low (~$7 estimated per full run) and extraction quality matters most, since errors flow straight into the deterministic money logic. Alternatives considered: Sonnet 5.5 (~$3.5/run, slightly weaker), Haiku 5.5 (~$0.20/run, higher misread risk).
- Result: not measured yet.

## 2026-12-04 — Model/code split: model extracts facts only, code writes the explanation
- What: the LLM only reads messages and receipt images and returns structured facts (schema-validated JSON). All forecasting, decision rules and `decision_explanation` are deterministic code; explanations come from one template per decision type.
- Why: the specification only asks for a short, grounded explanation scored on "usefulness and consistency". The 25 sample explanations are formulaic (85-158 chars: action + amount + date + safety reason, where "at least X" is the profile's `minimum_balance_to_keep`), so templates can match them and cannot contradict the other fields. Cheaper (~215 message + 16 image calls instead of +250 explanation calls) and more consistent. Alternatives: model drafts the explanation from computed facts (better prose, needs a contradiction check); model decides via tools (rejected: against "model describes, code decides").
- Result: not measured yet. Revisit after the first eval if templates read poorly on edge cases.
