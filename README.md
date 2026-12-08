# Buy or Wait? — an affordability agent for HackerRank Orchestrate

An AI-assisted financial decision agent that answers "Can I afford this?" for 250 purchase
requests. It decides whether each user should pay in full, pay partially, use installments, wait
or not proceed. Claude reads messages and receipt images and returns structured facts.
Deterministic Python makes every money decision.

This repository contains my solution to a past HackerRank Orchestrate hackathon challenge, which I completed afterwards as practice. **My submission scored 65.1/100, which would have placed 167th out of 3,620 participants (top 5%)**. The participant count includes only those who submitted every part of the challenge.

The evaluation was based on:
- The code
- Test results
- The chat transcript with the AI agent
- A technical interview with an AI interviewer

## The challenge

[HackerRank Orchestrate](https://www.hackerrank.com/contests/hackerrank-orchestrate-september26/challenges/buy-or-wait)
was a 24-hour AI-agent hackathon held in September 2026. The task, *Buy or Wait?*, was to build an
agent that decides whether a user can safely afford a requested expense.

Each user has:
- a balance and a minimum balance to keep;
- protected (essential) and flexible spending categories;
- accepted payment methods;
- a transaction history.

Around these sit pending and scheduled payments, exchange rates in five currencies (INR, ZAR,
IDR, USD, EUR), and free-text messages and receipt images. Some of these change the facts, for
example a pay rise, a cancelled bill, or a bill whose amount appears only in a photo. Some of the
messages are scams or prompt injections.

A recommendation counts as safe only if, across a 90-day forecast, the user:
- completes the whole payment plan;
- covers essential spending;
- never drops below their minimum balance.

For every request the output gives:
- the amount safe to pay today;
- an affordability status and a payment method;
- an exact payment plan and the earliest safe date for full payment;
- up to three spending changes;
- a short explanation.

The full specification is in [`problem_statement.md`](./problem_statement.md).

## What I did

I worked through the task after the event had closed, as a timed rehearsal for the next
Orchestrate hackathon. I kept to the same 24-hour time box and the same deliverables: `output.csv`,
`code.zip`, a token usage report and the chat transcript. I worked with Claude Code as the coding
agent and made the decisions myself:
- the model choice;
- the model/code split;
- the conflict rules;
- the approval of every edge-case expectation.

All decisions are recorded with their reasons and measured results in [`DECISIONS.md`](./DECISIONS.md).

Main choices:
- **The model describes, the code decides.** Claude Opus 5.5 makes one call per message or image
  and returns one Pydantic-validated fact: change type, amount, currency, dates, confidence and
  flags. Forecasting, plan selection and explanations are all deterministic code, so every
  decision can be audited and reproduced.
- **A general agent, not one fitted to the dataset.** No rules, keyword lists or thresholds are
  written for specific rows. Six of the 25 solved samples were held out before any code existed,
  to detect overfitting.
- **Layered safety.**
  - A deterministic gate checks for injection patterns in English and Indonesian before any model
    call.
  - Evidence is passed to the model as untrusted data.
  - The request text and the user profile are never sent to the model.
  - Flagged evidence can only make the forecast stricter, never add money.
  - Output cells are protected against spreadsheet formula injection.
- **Safe by default.** A blank amount or a missing exchange rate is treated as unknown, never zero.
  An unconfirmed bill leads to a "not recommended" answer and an entry in the review file.
- **Reproducible.** Every model call is logged and cached. The final `output.csv` was written from
  one recorded run with 0 new API calls.

## How it works

```text
CSV inputs ──► validation (Pydantic) ──► cash items + recurrence detection
                                              │
messages / images ──► safety gate ──► Claude (schema-bound facts) ──► conflict rules in code
                                              │
                         90-day daily forecast (credits before debits)
                                              │
              plan candidates: full · wait · partial · installments · spending changes
                                              │
               ranking by the spec's rules ──► template explanation ──► validated output.csv
```

| Module (`code/buyorwait/`) | Role |
|---|---|
| `data_loading.py`, `schemas.py` | Load and validate every input row; invalid rows go to a fallback row with a reason |
| `cash_state.py`, `money.py` | Pending, scheduled and overdue items; `Decimal` money; dated currency conversion |
| `recurrence.py` | Detects recurring series (7–27-day gaps or monthly) and projects them 90 days ahead |
| `safety_gate.py`, `evidence_extraction.py`, `llm_client.py` | Injection gate, schema-bound Claude calls, cache and call log |
| `evidence_application.py` | Applies facts oldest first: cancellations, amendments, pay changes, image amounts |
| `forecast.py` | Daily balances, safe amount and earliest safe full-payment date |
| `plans.py` | Plan eligibility, ranking and up to three `stop` / `reduce_to` spending changes |
| `explanations.py`, `output_writing.py` | Template explanations and final output checks |

[`docs/interview-brief.md`](./docs/interview-brief.md) traces one request through the whole
pipeline.

## Results

| Field | Development samples (19) | Held-out samples (6) |
|---|---|---|
| Affordability status | 16/19 | 3/6 |
| Payment method | 17/19 | 3/6 |
| Payment plan | 16/19 | 3/6 |
| Earliest full-payment date | 15/19 | 2/6 |
| Exact `amount_safe_to_pay` | 2/19 | 1/6 |
| Explanation consistent with the row | 19/19 | 6/6 |

Other measures:
- **Tests:** 184 offline unit tests and 9 synthetic edge cases, covering prompt injection, a scam
  message, a missing image, currency conversion, a late fee and more. All pass.
- **Cost of the final full run:** 209 Claude calls, 418k tokens, about $2.24 in total, or about
  $0.009 per request. See [`code/evaluation/usage_report.md`](./code/evaluation/usage_report.md).

## Running it

Requires Python 3.12 or newer and an Anthropic API key.

```bash
pip install -r requirements.txt
export BUYORWAIT_ANTHROPIC_API_KEY=...   # read from the environment only; no .env loading
python code/main.py                      # reads dataset/, writes output.csv
python code/main.py --no-model           # deterministic only, no API calls
```

Each run writes `runs/<timestamp>-run/` with a model call log and `review.csv`, which lists the
rows that need a human look.

Evaluation and tests:

```bash
python code/evaluation/main.py --split dev       # also: heldout, edge
cd code && python -m pytest -q
```

More options and the full architecture are described in [`code/README.md`](./code/README.md).

## Known limitations

- `amount_safe_to_pay` rarely matches the samples exactly, because the samples' projection formula
  could not be recovered. The median error on the development samples is 8.5%.
- Irregular spending with no steady gap is not reserved, and variable income is never projected.
- The agent is stricter than the samples: 37% of requests get `not_recommended`, against 28% in the
  samples.
- Six held-out rows are too few for a confident accuracy estimate.

## Repository layout

```text
code/              Solution, tests, fixtures and evaluation scripts
docs/              Interview brief, engineering guidelines, edge-case plan, prep notes
dataset/           Challenge input data (from HackerRank)
evaluation/        Held-out sample ids
DECISIONS.md       Decision log with measured results
output.csv         Final predictions for the 250 requests
code.zip           Submission package
```

## Credits

The problem statement, dataset and starter files are by HackerRank
([interviewstreet/hackerrank-orchestrate-september26](https://github.com/interviewstreet/hackerrank-orchestrate-september26)).
The solution was built with Claude Code; commits written by the agent are co-authored by Claude.
