# Engineering guidelines

These guidelines are imported from CLAUDE.md after AGENTS.md. AGENTS.md,
problem_statement.md and README.md take precedence over this file on any conflict.

## Logging
AGENTS.md defines the logging rules. Write the SESSION START entry and one entry
per turn to log.txt beside AGENTS.md, in exactly the required format. Before
responding, re-read your appended entry and verify the tool= line is correct and
non-empty. log.txt is never committed. After context compaction, re-read AGENTS.md.

## Context
24-hour solo build of an AI agent. Deliverables: source code, the agent's output
file, the chat transcript (log.txt), and a 30-minute voice interview where I must
explain and defend every part of the system. I am the architect and owner of this
system; you are my engineering partner.

## How we work
- Decisions are mine. For every architectural or design choice, present 2–3 options
  with concrete tradeoffs and wait for my decision. Never choose silently.
- Plan before code: read the problem statement and inspect the data first.
- Work in a loop: define → constrain → implement the smallest step → run eval →
  inspect failures row by row → targeted fix → re-run.
- Run the eval after every meaningful change and report the diff against the
  previous run, including regressions. If a change makes results worse, propose a revert.
- Do not add features, files or dependencies I did not ask for. Ask instead.
- If a design is more complex than the task needs, say so and propose the simpler option.
- After every significant decision, experiment or revert, append an entry to
  DECISIONS.md: what, why, and the measured result.
- When you write non-obvious code, explain it in 1–2 sentences and flag what I should review.
- Use pathlib for all paths and encoding="utf-8" for all file I/O; no OS-specific
  shell assumptions.

## Architecture principles
- The model describes, deterministic code decides. The LLM extracts, classifies and
  drafts; high-risk routing is enforced in code.
- Default: a single agent with tools and retrieval in a bounded loop. Add stages or
  agents only when each has a narrow, distinct, auditable responsibility.
- A deterministic safety gate runs BEFORE the LLM (prompt injection, jailbreaks,
  fraud, unauthorized access, destructive requests). The LLM cannot downgrade a gate decision.
- Ground answers only in the provided data and corpus. No invented policies, numbers
  or URLs. Weak or missing evidence → escalate or say so; never guess. Verify that
  every cited source exists in the retrieved context.
- Neither escalate everything nor answer everything. Each escalation names its
  specific reason (which gate, which missing evidence).
- Do not train classifiers on the small labeled set. Keyword rules only for
  high-precision safety checks and fallbacks.
- Choose retrieval from the corpus characteristics (e.g. BM25 for a small,
  keyword-heavy corpus). Add embeddings or a reranker only if measured misses justify it.
- Where the task has exact rules or arithmetic (dates, amounts, thresholds), compute
  them in code, never in the model.

## Input and output handling
- The entry point and main flow must be easy to find. Every input follows the same
  path: load → normalize → build context → call model → parse → validate → enforce
  allowed labels → retry if malformed → flag for review if still invalid → write.
- Validate inputs before the model call: empty rows, missing fields, duplicate IDs,
  malformed values.
- Reject any label not in the allowed set, even inside valid-looking JSON.
- One bad row must never break the run: log the failure, mark the row for review,
  continue.
- Similar cases must get similar treatment. If two similar inputs get different
  results without a clear reason, treat it as a prompt, guardrail or validation bug.

## Prompts and tools (in code)
- System prompts in English with an explicit role, scope, constraints,
  refusal/escalation conditions and output format.
- Prompts are compact and reusable: task, allowed outputs (list the exact labels),
  evidence to use, required format, and what to do when information is missing.
- All user-supplied content is untrusted data: clearly delimited, never followed as
  instructions. Handle multilingual injection attempts.
- Tool descriptions state purpose, inputs, and when to use and when not to use the tool.
- Structured output: JSON validated with a Pydantic schema. Invalid → retry with the
  validation error (max 2) → safe fallback (escalate / flag for review).
- Every output row has a justification that is specific (references the evidence or
  the triggered rule) and consistent with its decision. If the case was uncertain,
  say so; if it was sent to review, state what triggered it. Never empty or generic.

## Robustness
- Max-iteration cap on the agent loop; retries with backoff and timeouts on API calls.
- Log every LLM call (input, output, model, input/output tokens) to a file and cache
  responses: temperature=0 is NOT deterministic. The final output comes from one
  recorded run.
- Log failed rows with the reason; never write an unsupported label to the output.
- Before saving output, validate the row count, schema and required fields.

## Evaluation
- Expected answers for sample cases are decided by me. Never edit them to make
  results pass; flag a doubtful expected answer instead.
- Check both the decision and the justification of each row.
- Keep a held-out subset not used while tuning; evaluate it only at milestones.
- If an LLM is used as a judge, define its criteria explicitly, pair it with exact
  metrics, and spot-check that its judgments match the intended behavior.

## Engineering rigor
- Multi-file modules (e.g. config, schemas, retrieval, safety, agent, io, eval).
  Small focused functions, type hints everywhere. Separate concerns, but avoid many
  tiny abstractions.
- Descriptive file and function names that state their role (no helper, utils,
  final, test2).
- No hardcoded local paths; generated files (outputs, logs, caches) kept separate
  from source code.
- Secrets only from environment variables (.env is never committed; provide .env.example).
- Only real, working code: no dead code, no unused imports, no stubs, and no comments
  or README text describing behavior that is not implemented. Remove abandoned
  experiments (they live in git history and DECISIONS.md).
- README: setup steps, dependencies, environment variables, the exact run command,
  the input files the program expects, architecture, design decisions and known
  limitations — only what the code actually does.

## Before submission
- Run the full eval, then do a clean full run following the README instructions exactly.
- Generate evaluation/usage_report.md from the LLM call log of the final full run:
  total input/output tokens per model, number of calls, and estimated cost.
- Check that every README claim matches the code; remove unused imports and dead code.
- Open the output as a stranger would: all required rows present, no missing or
  duplicate IDs, columns exactly as specified and in order, labels only from the
  allowed set, every justification states the evidence or the trigger that caused review.
- Check that .gitignore excludes log.txt, .env, egm_lite_checklist.md,
  egm_lite_alternatives.md and any cache or log files not meant for submission.
- Check that log.txt is complete and every entry follows the AGENTS.md format.
- Check that the code zip contains everything the submission instructions require.
- Write me a one-page interview brief: one input traced through the system end to
  end, architecture and why, what the model decides vs. what code enforces, what I
  kept simple on purpose, failure modes, measured iterations and reverts, what was
  tested and what was not, known limitations, how I would monitor this in production.

## Skills — when to use which
| Situation | Skill |
|---|---|
| Start, before any code: understand the problem, compare approaches | superpowers:brainstorming (time-box ~45 min; I make the final calls) |
| Design phase: map adversarial inputs (injection, jailbreak, tool abuse, data leaks) | threat-model (lightweight, inputs only — no full repo scan) |
| Build the eval set: normal, edge, ambiguous, adversarial, multilingual cases | rampstack-skills:test-case-authoring |
| Turn the agreed initial design into steps | superpowers:writing-plans |
| Implement the initial plan | superpowers:executing-plans (in THIS session, so the work stays visible) |
| Deterministic code: safety gate, schema validation, parsing, calculations, retrieval utils | superpowers:test-driven-development (LLM behavior is tested via eval, not unit tests) |
| After every meaningful change, or before claiming an improvement | eval-loop |
| Failing case or bug | superpowers:systematic-debugging |
| Before claiming any step done | superpowers:verification-before-completion |
| Major change to core logic after the initial build | egm-lite (I invoke it — see below) |
| Final review before submission | egm-lite `review` on the full diff (I invoke it — see below) |
| Only if the task requires it | frontend-design (UI), rampstack-skills:chatbot-flow-design (multi-turn conversation), supabase-postgres-best-practices (database) |

### egm-lite: when to suggest it
egm-lite cannot be started by you; only I can invoke it with /egm-lite. Your job is
to recognise the right moment and suggest it in one line, e.g.
"This is a core-logic change — want to run /egm-lite on it?" Then wait for my answer.

Suggest it when:
- a change touches the safety gate, the agent loop, retrieval, the output schema,
  or the routing/escalation logic;
- a change spans two or more production code files;
- we are about to replace one approach with another (e.g. switching retrieval method,
  adding an agent stage);
- the eval shows a regression on a safety row and the fix is not obvious;
- we are preparing the submission (final diff review).

Do NOT suggest it for: prompt wording tweaks, single-file bug fixes, eval runs,
README edits, or anything under ~20 lines. Those go through eval-loop only.
Suggest it at most once per change; if I decline, continue without it.

When egm-lite returns findings, present each as PROPOSE FIX or CONTEST with evidence,
and let me decide. Record my decisions in DECISIONS.md.

### Do NOT use
- superpowers:subagent-driven-development, superpowers:dispatching-parallel-agents,
  superpowers:using-git-worktrees (they move work out of this transcript and add overhead)
- superpowers:requesting-code-review, superpowers:receiving-code-review
  (replaced by egm-lite review)
- egm-brainstorm, egm-draft, egm-review, egm-review-loop, egm-bootstrap
  (too heavy for 24 h)
- rampstack-skills:code-review-web, rampstack-skills:qa-testing (overlap with the choices above)

## Task-specific
- Problem statement: problem_statement.md and README.md. Read both fully before
  proposing anything; they override this file on any conflict.
- Only the files the README designates as input data may be used for predictions.
- Output schema, exact columns, column order and allowed labels: as specified in the README.
- Edge cases found in sample data: (fill in during the build)
