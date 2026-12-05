# Buy or Wait? — solution

A financial decision agent for every row of `dataset/requests.csv`. Deterministic Python makes
every decision. The model (Claude Opus 5.5) only reads messages and images and returns
schema-bound facts, which the code then checks and applies.

## Setup

- Python 3.12 or newer (the code uses PEP 695 generics).
- From the repository root (`code/requirements.txt` is the same file, so the code package installs on its own):

```bash
pip install -r requirements.txt
```

  Dependencies: `anthropic` (Claude API SDK), `pydantic` (schemas and validation), `pytest` (tests).
- Environment variable (see `.env.example`, also copied into `code/`). It is read from the environment only and never logged;
  the program does not load a `.env` file itself, so set the variable in your shell or environment:
  - `BUYORWAIT_ANTHROPIC_API_KEY`: Anthropic API key used for message and image extraction.

## Run

```bash
python code/main.py
```

This reads `dataset/` and writes `output.csv` in the repository root. A model run stops before
writing anything if the API key is not set or the `anthropic` package is not installed. Each run also creates
`runs/<timestamp>-run/` with:
- `llm_calls.jsonl`: one line per model call (model, tokens, request without image data, response);
- `review.csv`: rows and evidence that need a human look, each with its reason.

Options:
- `--data-dir DIR`: a folder with the same layout as `dataset/`.
- `--output FILE`
- `--requests-file NAME` (default `requests.csv`)
- `--no-model`: skip message and image extraction; a blank amount then stays unconfirmed.

Model responses are cached in `.cache/llm/` by a hash of model, prompt and content, so a re-run
reproduces the recorded facts instead of asking the model again.

Input files used: `financial_profiles.csv`, `financial_events.csv`, `exchange_rates.csv`,
`requests.csv`, `request_payment_options.csv`, `messages.csv`, `images.csv` and `media/images/*.png`.
`sample_requests.csv` is used only by the evaluation.

## Evaluation and usage report

```bash
python code/evaluation/main.py --split dev
python code/evaluation/main.py --split heldout
python code/evaluation/main.py --split edge
python code/evaluation/usage_report.py runs/<timestamp>-run [--output-run runs/<timestamp>-run]
cd code && python -m pytest -q
```

- `dev` / `heldout` split the 25 public samples; the held-out ids are in `evaluation/heldout_samples.txt`.
- `edge` runs the synthetic cases in `code/tests/fixtures/`.
- The runner scores every output field and checks that each amount and date in the explanation
  appears in the row, the request, the profile's minimum balance or an unconfirmed item's due date. It prints the difference from the previous report of the same split.
- `usage_report.py` writes `code/evaluation/usage_report.md` from a run's call log (a model with no known price, such as a refusal fallback, is listed with its tokens and "unknown" cost); `--output-run` checks that a later run wrote `output.csv` purely from that run's cached responses (0 API calls) and says so.

## Architecture

Every request follows the same path, in `buyorwait/pipeline.py`:

1. **Load and validate** (`data_loading.py`, `schemas.py`): Pydantic models for every input row.
   Duplicate ids stop the run; an invalid row is set aside, written to the review file, and does
   not stop the run. No invalid row is dropped silently (`pipeline.py`):
   - an invalid request row still gets a fallback output row (appended after the valid rows);
   - an invalid payment-option row sends its request to the fallback;
   - an invalid event, message or image row sends that user's requests (or the one request it
     names) to the fallback;
   - an invalid exchange-rate row acts as a missing rate (step 3).
2. **Cash items** (`cash_state.py`): event rows that still move money from `request_date` on.
   - Settled history is already in the balance.
   - Pending debits are reserved on `request_date`.
   - Pending credits, failed and cancelled rows, unrealized values and duplicates are ignored.
   - Scheduled rows count on their settlement date. An overdue scheduled debit (dated before
     `request_date`) is reserved on `request_date`; an overdue scheduled credit is not counted.
   - Foreign amounts are converted at the dated rate (`money.py`).
   - A blank amount or a missing rate becomes an *unknown amount*, never zero. It keeps the event's
     currency and settlement date, so evidence that fills it is converted correctly.
3. **Recurrence** (`recurrence.py`): series with any steady gap from 7 to 27 days (weekly, every 10
   days, fortnightly …) or on the same day of every month, found per category
   first, then per description.
   - A series needs 3 occurrences (salary 2) and must be active within 1.5 cadences.
   - Projected debits use the upper median of recent amounts (the higher middle value, never below
     the median); salary uses the lowest.
   - Only salary is projected as future income, and only when it is steady: if 3 or more recent
     payments differ by more than 25% (gig payouts, commission), the series is not projected.
   - Several bills (debits) in one category that each recur on their own (e.g. one on the 5th, one on the
     20th) stay separate series, even though together they show a steady gap; a category whose
     descriptions are not regular on their own (groceries at changing shops) stays one series.
   - A monthly bill paid on the 1st one month and the 30th or 31st another is one series, when the
     two day groups overlap in time and still give one payment per month.
   - A past amount with no exchange rate is not used, and a review note names it. If no recent
     amount of a series can be converted, its next payments become unknown amounts.
   - `reduce_to` amounts are converted to the home currency for the forecast; the output action
     keeps the event's own currency.
4. **Evidence** (`evidence_extraction.py`, `evidence_application.py`):
   - A deterministic gate (`safety_gate.py`, English and Indonesian injection patterns) runs before
     any model call.
   - The model returns one `EvidenceFact` or `ImageFact` per item (structured JSON output,
     validated, up to 2 schema retries). The request text and the profile are never sent.
   - Image text is gated after the call; if it trips the gate, the whole fact is discarded.
   - Code applies the facts oldest first, so a newer record wins. Cancellations, amendments,
     percentage changes, pay-day moves, ended income and confirmed new income are supported.
   - A fact that would add money applies only if it is high-confidence, not an unverified claim
     and not asking the user for money.
   - Images fill blank amounts, using the late amount when the payment date is after the printed
     due date. An image amount without a currency is taken in the event's currency.
   - A message amount is converted at the settlement date of the record it changes (the named
     event, the series, the payment, or the income it confirms). Without a currency it is read in
     that record's currency. If it could belong to records in different currencies, the safer reading
     is used: the lowest for income, the highest for a debit.
   - Messages sent after `request_date` are ignored.
   - Only salary counts as confirmed income; any other confirmed or approved payment (e.g. a client
     invoice awaiting settlement) is not counted until it settles, whatever confidence the model gave.
   - "Income ended; the remaining salary is X" is handled as the category total whether the model
     labels it an ended income or an amount change.
5. **Forecast** (`forecast.py`): daily balances over 90 days (`request_date` to day 89),
   credits before debits within a day.
   - `amount_safe_to_pay` is the lowest headroom above the minimum, floored to the cent and capped
     at the request.
   - `earliest_date_for_full_payment` is the first day the full amount keeps every later balance
     above the minimum.
6. **Plans** (`plans.py`): candidates are full payment today, wait, partial payment (two payments,
   per the spec) and each supplied installment option.
   - Eligibility follows the user's methods and `max_installment_months`.
   - Safe plans are ranked by the spec's six keys.
   - If nothing is safe, plans that need spending changes are tried: up to three `stop` /
     `reduce_to` changes on flexible, non-protected series in categories the user allows.
   - Otherwise the result is `not_affordable` / `not_recommended`.
7. **Explain and write** (`explanations.py`, `output_writing.py`):
   - Explanations come from templates that use only numbers from the row and the request.
   - Before writing, the code checks the row count, ids, allowed labels, the amount bound and the
     plan format, and neutralises cells that could be read as spreadsheet formulas.
   - If an unknown debit falls inside the window, the row falls back to `0` / `not_affordable` /
     `not_recommended`, the explanation names the item and its date, and a review entry is written.
     An unknown credit is not counted and gets a review entry.

## Design decisions

The full log, with measured results, is in `DECISIONS.md` at the repository root. In short:
- The model describes and the code decides.
- Money is `Decimal` throughout.
- When records conflict, the safer interpretation wins.
- The final output comes from one recorded run, and responses are cached because sampling is not
  deterministic.

## Known limitations

- Irregular spending (no steady gap and not monthly) is not detected as recurring, so it is not
  reserved.
- Projected amounts (upper median of recent debits, lowest recent salary) are an approximation.
  They rarely match the samples' exact `amount_safe_to_pay`; an unusually large next bill is not
  fully reserved.
- Variable income is never projected: income in another category, or salary whose recent payments
  differ by more than 25%.
- A stated income total that covers several pay series is placed on the latest pay day; which
  income ended is not identified.
- Installment length is measured with a 31-day month, so a schedule of one payment per calendar
  month counts as its number of payments. Long 28-day schedules count slightly short (24 payments
  every 28 days = 21.7 months) and can pass a limit that an average-month count would exceed.
- Only one month-end merge is tried per group (the earliest-day and latest-day clusters).
- A new income or a new recurring expense stated in a message without a currency, and not linked
  to any record, is read in the home currency.
- Model flags (confidence, unverified claim, the change type) can differ between runs for messages
  built from the same template. Code rules remove the variance where the spec has a rule (invoices,
  remaining salary); when the model misses the remaining amount, the ended income stops all
  projected salary of that category (the stricter reading). The final output comes from one
  recorded run.
