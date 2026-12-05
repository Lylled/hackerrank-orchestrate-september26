# Interview brief — Buy or Wait?

## 1. One request, end to end (sample `request_02`)

**Input.**
- **The request:** user_02 asks on 2025-08-05 whether a IDR 46,018,000 trip can be paid by 2025-10-10. Partial payment is not allowed.
- **The profile:**
  - balance IDR 60,383,889.20, minimum to keep IDR 29,158,400;
  - accepts only `partial_payment|installments`, at most 7 installment months.
- **The options:** full payment, 3 × 15,952,906.67 every 30 days, or 18 × 2,914,473.33 every 31 days.
- **The evidence:** one Indonesian payroll message: "salary rises to IDR 42,750,000 from 2025-08-15".

**Path through the code** (`code/buyorwait/pipeline.py`).
1. **Load and validate.** Pydantic schemas parse every CSV row. An invalid row never disappears silently: it sends the requests that depend on it to a fallback row with a review reason.
2. **Cash items.** Pending debits are reserved today, scheduled rows count on their settlement date, and settled history is already in the balance.
3. **Recurrence.** 11 series are found from history: salary monthly, groceries every 10 days, transport every 14 days, the rest monthly. Salary is projected at its lowest recent amount (33,345,000 on the 15th). Debits are projected at the upper median of recent amounts.
4. **Safety gate, then the model.**
   - **Gate:** a deterministic keyword gate (English and Indonesian injection patterns) passes the message.
   - **The model's answer:** Claude Opus 5.5 returns one schema-bound fact, with no free text: `amount_change`, salary, 42,750,000 IDR, effective 2025-08-15, high confidence, not unverified, not asking for money.
   - **Code checks it:** this fact adds money, so it is applied only because it is high-confidence and verified. The salary projection becomes 42,750,000 from 15 August.
5. **Forecast.** Daily balances over 90 days, with credits before debits on the same day. The lowest headroom above the minimum is IDR 17.9M, so full payment is not safe today. The first safe full-payment date is 2025-09-15.
6. **Plans.**
   - **Ruled out:** wait needs full payment to be accepted, and it isn't. Partial payment is not allowed for this request.
   - **Installment options:** 18 × every 31 days is about 18 months, over the 7-month limit. 3 × every 30 days (90 days, about 2.9 months) fits, keeps the minimum safe and ends on 7 October, before the deadline, so it is chosen.
7. **Explain and write.** A template fills in only numbers from the row and the request: "Use 3 installments of IDR 15,952,906.67, starting 8 August 2025. This leaves at least IDR 29,158,400 available." Before writing, the output is checked for row count, ids, allowed labels, the amount bound, the plan format and CSV-formula characters.

**Result:** status, method, plan, earliest date and spending changes all match the sample. The amount (17,944,836.37 vs the sample's 17,229,139.20) does not; see section 8. Without the message, this row was wrong (fixed in milestone M2).

## 2. Architecture and why

**The model describes, deterministic code decides.**
- **The model's job:** one call per message or image, returning a Pydantic-validated fact (change type, amount, currency, dates, confidence, flags).
- **Code's job:** forecasting, every rule of the spec, plan ranking and the explanation.
- **Why:** the spec's rules are exact (dates, minimum balance, plan order), so arithmetic in a model would be unreliable and impossible to audit.
- **What I rejected:**
  - the model deciding through tools, because it is not auditable;
  - one call per user with all evidence, because it widens an injection's reach and lets the model resolve conflicts;
  - model-written explanations, because the samples are formulaic, templates cannot contradict the numbers, and they are cheaper.

**Layered safety.**
- A deterministic gate runs before any model call, and the model cannot override it.
- Evidence is wrapped in tags as untrusted data.
- Every output field is schema-validated.
- Request text and the profile are never sent to the model.
- Flagged evidence can only make the forecast stricter, never add money.

**Conflicts** follow AGENTS.md 6.3: explicit cancellation or amendment first, then the newer record, then the settled record, then the safer reading.

## 3. What the model decides vs what code enforces

| Model (extracts) | Code (decides) |
|---|---|
| What a message or receipt says: change type, amount, currency, dates | Whether that fact is applied: money-adding facts need high confidence, verified, not asking for payment |
| Confidence and flags (unverified claim, asks for payment) | Only salary counts as confirmed income; an approved invoice waits until it settles |
| Text visible in an image | The safety gate on messages and on image text |
| — | Recurrence, the 90-day forecast, minimum balance, plan eligibility and ranking, spending changes, explanation, output validation |

## 4. Kept simple on purpose

- **No retrieval, embeddings or agent loop.** The evidence per request is one or two items, linked by id or by category.
- **Explanation templates** instead of generated text, with a code check that every number and date in an explanation appears in the row.
- **No classifier trained on the 25 samples,** and no thresholds tuned to them (my general-agent principle). The parameters come from general reasoning: 1.5 missed cycles means a series has ended, a 25% spread marks variable pay, and gaps from 7 to 27 days count as a cadence.
- **Fixed exchange rates by exact date,** never interpolated. A missing rate makes the amount unknown, never zero.

## 5. Failure modes and how they are handled

| Failure | Handling |
|---|---|
| Invalid input row | A fallback row (0, `not_affordable`, `not_recommended`) with a review reason; the run continues |
| Duplicate ids | The run stops, because the output would be ambiguous |
| Blank amount or missing rate on a future debit | Unknown amount, then the fallback row naming the bill and its due date |
| Unknown credit | Not counted, with a review entry |
| Prompt injection or scam message | Blocked by the gate, or flagged and then only allowed to make the forecast stricter |
| Missing or unreadable image | The bill stays unconfirmed, giving the fallback row |
| Model returns invalid JSON | Up to 2 retries with the validation error, then the item is marked unusable and noted for review |
| API key or SDK missing | The run stops before writing anything (both were silent failures once) |
| Non-deterministic model output | Every call is logged and cached; the final output comes from one recorded run |

## 6. Measured iterations and reverts (details in `DECISIONS.md`)

- **Debit amount rule** (dev status, 19 samples):
  - maximum of recent amounts: 11/19;
  - upper median: 16/19, chosen as conservative but not extreme.
- **Variable pay:**
  - a 10% band broke request_01 and edge case EC-11;
  - a 25% band with at least 3 amounts, chosen.
- **Cadences:** any steady 7–27 day gap counts (groceries every 10 days were not being reserved).
- **EC-10:** the owner corrected its expected value (20,000 was carried over from another case; the right value is 5,000).
- **Prompt-hardening revert:** removed when the API credit ran out, to keep the run replayable from cache. Restored for the final run.
- **Code review rounds:**
  - **Bugs fixed:** 31-day installment months, unknown credits, strict fallback for invalid rows, currency of image and message amounts, month-end series, overdue scheduled bills.
  - **Two merged bills** (one dead path removed): the split I added was itself wrong for renamed variable pay, so it now applies to bills only.
- **Final run variance:**
  - **The problem:** identical message templates got different model confidence between runs.
  - **The fix:** code rules where the spec has one. Invoices are not counted until settled, and "remaining salary X" is always the category total.
- **Experiments with no gain** (not adopted): four other amount formulas; salary at the median or the last amount; a longer activity window.

## 7. Tested and not tested

**Tested:**
- **Unit tests:** 184 offline tests, written test-first for the deterministic code.
- **Edge cases:** 9 synthetic cases, all passing, covering injection in English and Indonesian, a scam message, image text injection, a missing image, currency conversion, a late fee, request text never sent to the model, and others.
- **Evaluation:** every field is scored per sample, on 19 development and 6 held-out samples. The comparisons were run before and after each change, without the model and from cache (0 API calls).

**Results:**

| Field | Dev (tuned on) | Held-out |
|---|---|---|
| status | 16/19 | 3/6 |
| payment method | 17/19 | 3/6 |
| payment plan | 16/19 | 3/6 |
| earliest date | 15/19 | 2/6 |
| exact amount | 2/19 | 1/6 |
| explanation consistent | 19/19 | 6/6 |

**Not tested:**
- **Statistical confidence:** 6 held-out rows give a wide range, and that set has been looked at four times.
- **Model stability at scale:** only two live runs were compared, and 3 of 250 rows differed.
- **Real banking data:** none was used.

## 8. Known limitations

- **Exact amounts:** `amount_safe_to_pay` rarely matches the samples exactly, because the samples' projection formula could not be recovered. The median error on dev is 8.5%.
- **Near-threshold decisions:** a request close to the limit can flip. For example, a 2% difference turns "pay now" into "needs spending changes".
- **Irregular spending** (no steady gap, not monthly) is not reserved.
- **Variable income** is never projected.
- **Remaining-salary messages:** when the model misses the stated remaining amount, all salary of that category stops (the stricter reading; request_50 and request_58).
- **Strict direction:** the output says `not_recommended` in 37% of requests, against 28% in the samples. Most errors are stricter than the samples, but one held-out error was looser.

## 9. Monitoring in production

- **Review queue:** watch the volume of fallback rows and review entries by reason (unconfirmed amount, invalid row, blocked evidence, money-adding fact not applied).
- **Model drift:** re-run a fixed set of evidence items and alert when confidence or flags flip. That flip was the main variance found here.
- **Decision mix:** track the share of `not_recommended` against a baseline, and sample its explanations for human review.
- **Cost and latency:** per-run cost, tokens, cache hit rate and error rate, from the call log.
- **Outcomes:** whether "safe" decisions led to balances below the user's minimum; this measures the real error, not agreement with the samples.
- **Prompt or model changes:** each one changes the cache keys, so it gets a fresh recorded run and an edge-case run before release.
