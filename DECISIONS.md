# Decisions

## 2026-12-04 — LLM provider and model: Anthropic, Claude Opus 5.5
- What: use Claude Opus 5.5 (`claude-opus-5-5`) for the model-driven parts (reading messages and receipt images, drafting explanations).
- Why: the model's share of the work is small (~215 messages, 16 images, 250 explanations), so cost is low (~$7 estimated per full run) and extraction quality matters most, since errors flow straight into the deterministic money logic. Alternatives considered: Sonnet 5.5 (~$3.5/run, slightly weaker), Haiku 5.5 (~$0.20/run, higher misread risk).
- Result: not measured yet.
