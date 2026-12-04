# Hackathon prep: problems to fix before the real event

Trial run of the HackerRank Orchestrate "Buy or Wait?" task, used as a dress
rehearsal. Every friction point we hit goes here with a concrete fix to apply
before next week's hackathon. This file is for preparation only; leave it out
of the submitted code.zip.

## Time box

- Start: 2026-12-04T20:02Z (session start)
- End: 2026-12-05T20:02Z (24 h)
- Milestone elapsed times are recorded in log.txt.

## Problems found

| # | Problem | What happened | Fix before the hackathon | Status |
|---|---|---|---|---|
| 1 | Starter repo has no `.gitignore` | `log.txt` (the chat transcript) would have been committed with everything else | First 5 minutes: add `.gitignore` with `log.txt`, `.env`, `egm_lite_*.md`, `__pycache__/`, caches and run logs | Fixed in trial run |
| 2 | Hook conflicts with the guidelines | A Stop hook says "commit and push all untracked files"; the guidelines say never commit `log.txt` | Solved by #1. Know that hooks and CLAUDE.md can clash; decide which wins up front | Fixed in trial run |
| 3 | Auto mode blocked commit and push | The first `git commit` + `git push` was denied by the permission classifier until approved in chat | Before the event, allow `git commit` / `git push` to the dev branch in Claude Code settings, or expect to approve each push | Open |
| 4 | No LLM API key | No provider key in the environment, so no model calls can run | Get the key this week, set a spend limit in the provider console, and make one test call. In a cloud session, add it through the secure credential form (host `api.anthropic.com`), never in chat; locally use `ant auth login` or `ANTHROPIC_API_KEY` in `.env` | Open |
| 5 | `ANTHROPIC_BASE_URL` is already set in the cloud environment | The Anthropic SDK reads this variable automatically, so app calls might go to an unexpected endpoint | Check the value and what it points to before the first API call; set the client base URL explicitly if needed | Open (verify) |
