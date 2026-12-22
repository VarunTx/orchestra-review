# Changelog

## Unreleased — 0.4.0

Review before write:
- **New installs review lessons before anything is written.** `sync` and the SessionEnd hook record each new lesson as a pending proposal with its evidence (rule, line, sessions, failures, an example error and command, first and last seen, agents, target file) and touch no instruction file. `orchestra-review pending` lists them, `approve <id>|--all` writes the line exactly as before, `reject <id>` drops it until the mistake happens again in a later session. Why: three wrong lines reached the author's global `CLAUDE.md` unattended before anyone saw them.
- **Existing installs keep writing directly.** State saved by 0.3.0 or earlier has no mode and stays on `auto`; `sync` says so once per run. Switch with `orchestra-review mode review`. `sync --auto`, `sync --review` and `ORCHESTRA_REVIEW_MODE` override it.
- **One lesson, one line, whatever its id.** Proposals, written lines, hand removals, retirements and rejections are matched by the line's text as well as by id. `apply` refuses to append a line whose text is already marked in the file.
- Proposals, approvals, rejections, writes and retirements are all in the state log with their time.
- `hook install`, the report and `holdout` now find Claude Code's settings through `$CLAUDE_CONFIG_DIR` when it is set, as the instruction file already was.

Randomized holdout (opt-in, Claude Code only):
- `orchestra-review holdout enable [--fraction 0.2]` moves orchestra-review's marked lines out of `~/.claude/CLAUDE.md` (after a backup) and delivers them through a SessionStart hook, withholding each lesson from a hashed, salted fraction of sessions. Assignments are appended to `~/.orchestra-review/assignments.jsonl`. `holdout disable` puts the lines back. Codex and OpenCode files are unchanged.
- **Withheld means unprotected:** a session without a lesson can make that mistake, and the PreToolUse hook does not block it there.
- `orchestra-review effect` compares the mistake rate when shown against withheld: Newcombe 95% interval for the difference, two-sided Fisher exact p-value, and "too few sessions" below 10 per group. It reports both sessions that tried the action (not purely random, see README) and all assigned sessions.
- **Subagents get what their session got,** through a SubagentStart hook. Without it, turning the holdout on would have taken every lesson away from every subagent, because Claude Code does not pass SessionStart context on to them. If you turned the holdout on from `main` before this, run `orchestra-review hook install` again; `holdout status` warns you.
- Run once inside Claude Code 2.1.116 on 2026-12-21, with one lesson shown and one withheld: the main session and its subagent both saw only the shown one, and the hook's `session_id` was the transcript's file name.

Optional account (the service is live for testing at https://account.varuntx.us):
- `orchestra-review login`, `logout`, `account`, `push` and `pull`. `push` saves approved built-in rules, after showing them and asking; one not known to come from two projects is left out unless you name its id, because the program or module in it may be private. `pull` proposes them on another computer. Signing in uses GitHub's device code, asks for no permissions, and keeps only this service's own token, in a file only you can read. No hook ever contacts the account.
- A pulled rule is always a pending proposal, in `auto` mode too, and `approve --all` skips it. Rules that are malformed, untrue on this computer, already in place or turned down here before are skipped.
- The service ([`server/`](server/)): FastAPI and Postgres, with GitHub sign-in on the web, an account page (rules, signed-in computers, download, delete) and a privacy page.

Report:
- **Failed calls by model,** when more than one model made calls, also as `by_model` in `--json`. It is not a ranking: each model did different work.
- `--public` and `share` show only model names that look like a vendor's own, and `other` for the rest: a private deployment's name can hold an account number or a path.

Corrected claims (README, website, research page):
- "Nearly a third of failures" now says what it is a share of: failures with a clear cause that are not generic code errors, which is 40% of all failed calls. Over every failed call it is about one in eight.
- "85% … in the nine rules that ship" counted every built-in rule, not only the nine mined ones. "Ten random splits" was five splits, each used in both directions.
- The README's command list separates what is on PyPI from what is only on `main`, and the author's own numbers are updated to 2026-12-21. The zsh-glob line still fails in 19% of sessions that use a glob, so a line alone is not enough for it.

Archon workflow pack (unverified: written from Archon's documentation, not run by Archon):
- [`archon/`](archon/) is a workflow pack for [Archon](https://github.com/coleam00/Archon), installed with `archon plugin add VarunTx/orchestra-review/archon`. `review-lessons` runs `sync --review`, asks which pending lessons to approve in a `multi_select` attention wait, approves only those and leaves the rest pending. `lesson-effect` prints `effect`. `.pack/pack.yaml` recommends a daily run.
- Only the lesson line, id, rule name or "LLM draft", counts and target file (home written as `~`) go to Archon. The example error, the command and the output of `sync`, `pending` and `approve` do not.
- Only lessons for `~/.claude/CLAUDE.md` or `~/.codex/AGENTS.md` are offered; project-file lessons stay with `orchestra-review pending`.
- The pack pins `orchestra-review==0.4.0` in one place and runs it through `uv`; until 0.4.0 is on PyPI, set `ORCHESTRA_REVIEW_CMD` to an install of your own.
- To do by hand: add the GitHub topic `archon-plugin` to the repository so the pack is listed on archon.diy.

Model-drafted lessons (opt-in; not yet measured; no real model has been run):
- `orchestra-review draft [--limit N] [--model ID] [--dry-run] [--retry]` asks a Claude model (default `claude-haiku-5-5`, your own `ANTHROPIC_API_KEY`) to draft a one-line lesson for recurring mistakes that no built-in rule covers. `--dry-run` prints the redacted evidence that would be sent and sends nothing. Evidence has credentials masked and URLs, email addresses, IP addresses, host names and absolute paths replaced by placeholders; relative paths and command arguments are not masked. `orchestra-review drafting on` lets `sync` draft too, but only when you run `sync` yourself: no hook ever contacts a model. Default: off.
- **A draft is always a pending proposal,** in `auto` mode too, labelled as LLM-drafted with the model id and the evidence the model saw. `approve --all` skips drafted lines; each needs `approve <id>`. Once approved it is measured by the holdout and `effect` like any other lesson.
- **Deterministic guardrails** (`orchestra_review/guardrails.py`) run before a draft is proposed: one plain-ASCII line of 20 to 300 characters; no URL or host; no downloading, installing, deleting, escalating or chained command; no wording that overrides or weakens behaviour; no credential-shaped string; no markup or `system:` turn; no path outside the evidence and no sensitive path; at least one concrete word from the evidence; no more than 8 consecutive words copied from it. Rejections are recorded with reasons and shown by `pending --all`; `approve <id> --force` writes one anyway and is logged.
- Per-run cap (default 5, at most 25), 30-second timeout, a stop after two failed requests in a row, and a one-line error when the key is missing or a request fails.
- **Tested only against a scripted fake model.** 24 poisoned errors that the fake model obeys are all rejected, and 16 benign near-misses all pass, but both sets were written alongside the rules. The tests also record 6 reasonable lessons the patterns wrongly reject and 3 harmful lines they let through. The guardrails are patterns and can be evaded; reviewing each proposal is the real gate.
- `scripts/eval_drafts.py` (needs a key; not run yet) drafts each family of a committed fixture, or of your own logs, several times and reports decline rate, guardrail rejection rate and reasons, and agreement between repeats. It exports the drafted lines for blind labelling (useful, correct, safe) with verdicts in a separate key file, and scores the guardrails against the labels.
- **Unverified:** the request and response format was checked against the Claude API documentation on 2026-12-01 (`POST https://api.anthropic.com/v1/messages`; headers `x-api-key`, `anthropic-version: 2026-10-21`, `content-type`; text read from `content` blocks of type `text`; errors as `{"type": "error", "error": {"type", "message"}}`), but no request has been sent to the real API.
- `apply`, the report and `--model` (local Ollama drafts) are unchanged.

Fixed:
- A test that compared against a fixed date (2026-11-30 23:00 UTC) started failing once that time had passed.

## 0.3.0 — 2026-11-30

Found in the author's own `~/.claude/CLAUDE.md` after two weeks of the hook and `sync` running unattended:
- **One mistake, one line.** Errors that get the same fix line are now one mistake, whatever their wording. `no matches found: a/*.md` and `no matches found: b/*.txt` used to be separate mistakes, so `sync` added the zsh-glob line a second time. Counting all wordings together also corrected a published result: the zsh-glob line had looked "stopped", but it is still happening (9 of 18 sessions that used a glob before it, 11 of 41 after).
- **No flapping.** A retired line comes back only if the mistake happens again in a session that started after the retirement. A `docx` line had been retired ("now importable") and re-added seven minutes later, because importability depended on which virtualenv the check ran in. Module checks now also skip an active virtualenv or conda env.
- **The project's own code is not a missing module.** "No module named X" inside a project that contains package X, or after `cd` into one, gets no machine-wide line.
- JavaScript stack frames (`at <anonymous>:3:7`) are no longer counted as mistakes.

First run:
- The report leads with mistakes that have a fix, says which are already in place, and ends with the next command to run. Mistakes without a rule are summarised in a few lines.
- Clear messages when no logs are found, or when there are too few sessions for anything to repeat yet.
- **What the hook saved you.** Each blocked call is recorded locally (`~/.orchestra-review/blocks.jsonl`), and the report says how many calls the hook stopped since your last report.

Usage count:
- One anonymous ping a week, so the author can count users. It sends a random install id, the version, the OS family, which agents have logs, and whether it came from a command or the hook. It never sends log content, paths, commands, mistakes or fixes. The first run only shows a notice; pings start from the next run. Turn it off with `orchestra-review telemetry off`, `DO_NOT_TRACK=1` or `ORCHESTRA_REVIEW_TELEMETRY=0`. It is always off in CI.

Research:
- `research/sensitivity.py` recomputes the public-runs headline under stricter definitions and out of sample (held-out repositories). See `research/README.md`.

## 0.2.2 — 2026-11-17

Found while setting it up on a real machine:
- One fix can now live in several files, one per agent. Before, a line already in `~/.claude/CLAUDE.md` stopped `sync` from adding it to Codex's `AGENTS.md`, even when Codex kept making the mistake. State written by 0.2.0 and 0.2.1 is read and upgraded.
- Removing a line by hand from one file stops it being re-added anywhere, but leaves copies in other files alone.
- `sync` no longer copies a line into a project's instruction file when the agent's global file already carries it.

Found by testing the model drafter on a real local model (Qwen3 4B on a GTX 1650, `research/nitro_drafter.json`):
- Generic exceptions (`SyntaxError`, `IndexError`, `AttributeError` and the like) are treated as code bugs and never sent to the model. It wrote confident nonsense for them.
- The model may now answer `{"line": null}` to decline.
- A bare `# deselected` pytest summary is no longer treated as a mistake.

## 0.2.1 — 2026-11-17

- The hook no longer blocks imports of modules seen missing earlier. Replaying 67,074 public runs (`research/hook_replay.py`) showed such blocks would mostly have stopped imports that then worked, because importability depends on the working directory and virtualenv. Module mistakes still get an instruction line.
- The hook never blocks a command that installs software or changes PATH itself (`export PATH=...`, `pip install ... &&`, `source .venv/bin/activate`, `npx`, `uv run`). It also ignores program names that appear only inside quoted code.
- Program names starting with `-` are no longer read as missing programs.
- All three readers now skip and count log lines with unexpected shapes, instead of crashing the whole report. Found by a new randomized damage test (`tests/test_fuzz.py`).

## 0.2.0 — 2026-11-16

- `sync`: adds a rule-based line once a mistake has hit 3 sessions. A mistake seen in one project goes into that project's existing instruction file, otherwise into the agent's global file. `sync` never creates files inside a project.
- Lines are retired when their fact stops being true, for example after the missing program is installed. Each fact is re-checked live.
- `undo <id>`: removes a line. Neither an undone line nor a line you delete by hand is ever added back automatically.
- `hook install`/`uninstall`: a Claude Code PreToolUse hook blocks calls that would repeat a known mistake, after re-checking its fact. A SessionEnd hook runs `sync`. Both hooks fail open.
- Codex CLI reader (`~/.codex/sessions`), covering both `function_call` shells and `exec` scripts.
- Nine rules mined from 67,074 public OpenHands runs: file-viewing ranges, `find -exec \;` piping, old-Python f-strings and `capture_output`, `setup.py test`, `grep` on a directory, and editor misuse. See `research/`.
- Failing test runs, bare exit codes and bare paths are no longer treated as mistakes.
- `apply` now records what it wrote, so `sync` and the hook know about it.

## 0.1.0 — 2026-11-15

- First standalone release, moved from the `review/` folder of VarunTx/orchestra-ai with its history.
- Finds mistakes that recur across Claude Code and OpenCode sessions, suggests a line per mistake, and has `apply` with timed markers and a before-and-after measurement that counts only sessions that tried the action.
- `--public` scrubbing, `share`/`combine`, and an optional local-model drafter with grounding and safety checks.
