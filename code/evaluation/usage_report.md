# Usage report — final full-dataset run

- Run: `20261205T133243027918Z-run` (call log `llm_calls.jsonl` in that run folder; not part of the submission)
- Requests in `dataset/requests.csv`: 250
- The model only extracts facts from messages and images; every decision is computed in code.
  Requests without messages or images need no model call.
- Output tokens include the model's thinking tokens (billed as output).
- `output.csv` was written by run `20261205T133918291770Z-run` with the final code from this run's cached model responses: 209 cache hits, 0 API calls, the same responses.

## Per model

| Provider | Model | API calls | Cache hits | Errors | Invalid responses | Input tokens | Output tokens | Estimated cost (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Anthropic (Claude API) | `claude-opus-5-5` | 209 | 0 | 0 | 0 | 382,877 | 35,516 | $2.2418 |

## Overall

| Metric | Value |
|---|---:|
| Model API calls | 209 |
| Input tokens | 382,877 |
| Output tokens | 35,516 |
| Total tokens | 418,393 |
| Average tokens per request | 1,673.6 |
| Average model calls per request | 0.84 |
| Estimated total cost | $2.2418 |
| Estimated cost per request | $0.0090 |

Pricing used: `claude-opus-5-5` $4 per million input tokens, $20 per million output tokens.
