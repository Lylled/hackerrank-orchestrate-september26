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
| 4 | Claude API key cannot be added to a running cloud session | Key created (Claude Opus 5.5 chosen). The secure credential form does not work for Anthropic's own hosts; in a cloud environment the key can only go in an environment variable in the environment settings, readable by every session and command in that environment, and only a new session picks it up. Confirmed in trial: the variable was saved to the environment but the running session did not see it | Decide before the event where the model runs: locally (`.env` with `ANTHROPIC_API_KEY`, or `ant auth login`) or cloud (key as env var in a dedicated personal environment, set up before starting the session). Set a spend limit and make one test call beforehand | Open |
| 5 | `ANTHROPIC_BASE_URL` is already set in the cloud environment | Checked: it is `https://api.anthropic.com`, the normal endpoint | Nothing | Resolved |
| 6 | Transcript lives only in the ephemeral container | `log.txt` is gitignored and exists only in this cloud container; starting a new session (e.g. to pick up a key) or a container reset loses it | Work locally for the real event, or keep a backup copy of `log.txt` outside git (e.g. download it at each milestone). Never start a fresh cloud session mid-hackathon without saving the log first | Open |
| 7 | Unrelated plugins eat the context window | Before any real work, about 40% of the 400k context was taken by tool definitions and skills (mobile, Supabase, Playwright, marketing skills, etc.) that this task does not need; context will run out sooner and compaction comes earlier | Disable plugins and MCP servers that the hackathon does not need before the event; keep superpowers, egm-lite and claude-api | Open |
| 8 | Python SDK not installed | `anthropic` package is missing in the environment | Add it to `requirements.txt` and install at setup; check it imports | Open |
| 9 | Two cloud environments are both named "Default" | Only one of them holds `ANTHROPIC_API_KEY`; picking the wrong one in a new session means no key | Rename one of them (or create one named after the repo) before the event, so the right one is obvious | Fixed in trial run: a personal environment named "Hackathon" now exists |
| 10 | A new cloud session starts on a fresh branch from `main` | Session 2 started on `claude/vigilant-maxwell-u3hf93`, which had none of session 1's commits (`.gitignore`, prep doc, `DECISIONS.md`); they had to be fetched and merged by hand | Avoid switching sessions mid-event. If unavoidable, tell the new session in its first message which branch to continue from | Workaround known |
| 11 | `ANTHROPIC_API_KEY` still not visible in a fresh session | Session 2 runs in the "Hackathon" environment, which lists `ANTHROPIC_API_KEY`, yet the variable is not set in the session. Likely cause (not verified): the cloud runtime reserves this name for Claude Code itself | Store the key under a non-reserved name and pass it to the SDK explicitly (`api_key=os.environ["BUYORWAIT_ANTHROPIC_API_KEY"]`) | Fixed in trial run (session 3): `BUYORWAIT_ANTHROPIC_API_KEY` is visible and a test call to `claude-opus-5-5` returned HTTP 200. Cloud setup is usable; no need to switch to desktop |
| 12 | Transcript carried over by upload | `log.txt` from session 1 was uploaded into session 2 and restored, so the transcript stayed complete | Keep doing this at every session switch (see #6) | Workaround confirmed |
| 13 | Auto mode blocks some read-only checks | Listing environment variable names to debug #11 was denied by the permission classifier | Expect this; debug environment issues from the environment settings page instead | Open |
| 14 | Third session switch for the key | Fixing the key took two extra sessions (~30 min) and two branch/log hand-overs | At the real event: set up the environment and key, then make one test call, before starting the working session | Open |
| 15 | Agent wrote estimated log timestamps | Several log.txt entries in session 3 had invented times running ahead of the clock (up to 21:32 when it was 20:56 UTC); the log is append-only, so a correction entry was added | CLAUDE.md now says timestamps come from the system clock. Spot-check log times during the event | Fixed in trial run |
| 16 | `threat-model` skill named in the guidelines is not installed | At the design step the skill was unavailable; the threat model was done by hand (found 6 gaps beyond message injection) | Install a threat-model skill before the event, or change the guidelines to describe the manual pass | Open |
| 17 | Model cache and run folders lost at a session switch | `.cache/llm/` and `runs/` are git-ignored, so the new container had neither: the recorded run behind the committed output.csv and every earlier eval report were gone, and model evals would have made live, paid calls. The owner committed both on the old session's branch so they could be copied over (never merged) | Decide before the event where these folders are saved at each session switch or milestone (e.g. a dedicated artifacts branch, or a download), and leave them out of code.zip | Workaround used |
| 18 | Python packages missing in a fresh container | The first live run in the new session failed on every model call (`anthropic` not installed) and still wrote an output with all evidence dropped | Install `requirements.txt` in the environment's setup script before the event; the code now stops a model run when the SDK is missing | Fixed in trial run (fail-fast); setup script open |
