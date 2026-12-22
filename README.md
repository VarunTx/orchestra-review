# Orchestra Review

![60-second demo on the author's own logs, run with --public so paths and names are scrubbed: the report, sync adding the fix lines, and the Claude Code hook stopping a repeat](docs/demo60.gif)

**Your coding agent keeps making the same mistakes, because every session starts with no memory of your machine or its tools.** It calls a program that isn't installed, imports a module from the wrong Python, or trips over the same shell quirk, week after week.

**Try it in your browser: [review.varuntx.us](https://review.varuntx.us).** Drop your `.claude` or `.codex` folder; the analysis runs in the page and nothing is uploaded.

Orchestra Review reads the session logs that Claude Code, Codex CLI and OpenCode already keep on your computer. It finds the mistakes that recur across sessions and fixes each with one instruction line. It can also block a known mistake before it runs, and it measures whether a fix actually worked. Your logs never leave your machine.

```sh
pipx install orchestra-review      # or, without installing: uvx orchestra-review
orchestra-review
```

On a Mac with 1.7 GB of logs (178 sessions), install to first report takes under 10 seconds.

## What it found

**In 67,074 public agent runs** (OpenHands with Qwen3-Coder on real GitHub issues from 1,823 repositories):
- **Nearly a third of failures with a clear cause could be predicted from other repositories.** The recurring causes were learned from a random half of the repositories, then checked against the other half. **30% of those failures** (29–31% over five random splits, each checked in both directions) had a cause already seen in **10 or more** other repositories. "A clear cause" leaves out calls whose last line names no cause, and generic code errors such as `SyntaxError`. That is 40% of all failed calls; counted over every failed call, the share is about one in eight.
- **They are mostly about the agent's tools, not the code.** The largest was asking to view lines past the end of a file: 21,780 runs across 1,509 repositories. Second was piping after `find -exec ... \;`, which that shell tool rejects: 5,406 runs.
- **Every agent has its own.** Without OpenHands' tool quirks, the predictable share falls to 5.5%. A fixed list mined from one agent won't fit yours, so Orchestra Review learns yours from your own logs.
- **The built-in rules have a one-line fix for 85% of those predictable failures.** Nine of the rules were mined from this same data, so expect less from your own logs: on the author's, the rules cover about 10% of failures.
- **Runs that hit a recurring mistake resolved their issue less often,** 44.5% against 53.6%. That's a correlation, not a measured effect.

Method, every definition tried, and limits: [`research/`](research/).

**In the author's own logs** (as of 2026-12-21): 606 Claude Code sessions, subagents included, with 1,597 failed tool calls out of 86,625. **1,228 of those failures (77%) repeated an error from another session.** The most common one with a fix was zsh erroring on a glob that matches nothing (80 sessions).

Each line is judged only on sessions that **tried** the action it covers:

| Fix | Sessions that hit it / tried it, before | After | Verdict |
| --- | --- | --- | --- |
| zsh: quote words starting with `=` | 7 / 17 (41%) | 3 / 251 (1%) | nearly gone, with a line **and** the live hook, which has stopped 85 calls |
| `fitz` not importable | 5 / 13 (38%) | 0 / 78 | stopped |
| `pypdf` not importable | 2 / 13 (15%) | 0 / 68 | stopped |
| `pdftotext` missing | 6 / 45 (13%) | 0 / 20 | stopped |
| `timeout` missing | 4 / 91 (4%) | 0 / 12 | not seen since, but it was rare before |
| zsh: a glob that matches nothing is an error | 10 / 18 (56%) | 70 / 365 (19%) | **still happening**: a line alone wasn't enough |

Four more lines have had fewer than five sessions try the action since they were added, so they have no verdict yet. This is one person's sessions, before and after, with no control group: tasks and models changed over the same weeks.

## Usage

```sh
orchestra-review                          # what your agents keep getting wrong, with a fix line for each
orchestra-review apply 6eab0c6e --to ~/.claude/CLAUDE.md   # add one line, with a timed marker
orchestra-review sync                     # add rule-based lines for mistakes in 3+ sessions, retire stale ones
orchestra-review undo 6eab0c6e            # remove a line; it will never be added back automatically
orchestra-review hook install             # Claude Code: block known mistakes live, and sync when a session ends
orchestra-review --public                 # scrub paths, file names, URLs and emails, for screenshots
orchestra-review --json                   # everything, as JSON
orchestra-review telemetry off            # stop the weekly anonymous usage ping
```

**Coming in 0.4.0.** These commands are on the `main` branch and **not in the PyPI release yet**. To try them now: `pipx install git+https://github.com/VarunTx/orchestra-review`. On a new 0.4.0 install, `sync` proposes lines instead of adding them.

```sh
orchestra-review pending                  # the proposed lines, each with its evidence
orchestra-review approve 6eab0c6e         # write a proposed line (or --all); `reject 6eab0c6e` drops it
orchestra-review mode auto                # let sync write lines without asking, as before 0.4.0
orchestra-review draft --dry-run          # opt-in: what a Claude model would be sent, for mistakes no rule covers
orchestra-review draft                    # send it (needs ANTHROPIC_API_KEY); drafts are proposals only
orchestra-review pending --all            # also the drafts that were rejected by the guardrails, declined or failed
orchestra-review holdout enable           # opt-in: withhold each lesson from 20% of sessions, to measure it
orchestra-review effect                   # mistake rate when a lesson was shown against when it was withheld
orchestra-review login                    # optional account: sign in with GitHub (`logout`, `account`)
orchestra-review push                     # save your approved rules to it, after showing them and asking
orchestra-review pull                     # propose the account's rules on this computer; you approve each by id
```

## The optional account

**Coming in 0.4.0.** The service is live for testing at [account.varuntx.us](https://account.varuntx.us); until the release, its commands are only on `main`. Everything above works without an account. An account keeps the rules you approved, so another computer can be offered them.

- **What it holds:** your GitHub username and number, and for each rule its text, type, approval date and the fact it rests on ("`jq` is missing"). Never logs, prompts, commands, error text or file paths.
- **A rule can name something private.** Its text names a program, script or Python module, and that could be one of yours. So only built-in rules known to come from two or more projects are sent (all worktrees of a git repository count as one); `push` lists the rest, and sends one of those only if you name its id. It always shows the rules and asks first.
- **What comes back is not trusted.** A rule from the account is only ever a proposal, in every mode, and `approve --all` skips it. Otherwise anyone who got into the server could write instructions into your agents. Rules that aren't true on the new computer are skipped.
- **You can leave:** the account page signs out any computer, downloads everything stored about you, and deletes it all.

The service is in [`server/`](server/).

## Use with Archon

[`archon/`](archon/) is a workflow pack for [Archon](https://github.com/coleam00/Archon) (0.4.0, unreleased; tested with Archon 0.17.2 from a checkout, not yet installed from GitHub). `review-lessons` proposes lessons and asks which to approve in Archon's attention queue; `lesson-effect` prints the holdout result. Only the lesson line, counts and target file go to Archon, never the example error or command. Install with `archon plugin add VarunTx/orchestra-review/archon`; prerequisites, privacy and limits are in [`archon/README.md`](archon/README.md).

## How it works

- **Finding mistakes.** A recurring mistake is a failure in two or more sessions that shares the same last error line, ignoring numbers and ids. Some failures are left out:
  - test runs that fail, because the agent is checking its work;
  - calls refused by a permission rule or interrupted by you, which are counted as blocked;
  - error lines that say nothing about the cause, such as a bare exit code or a path.
- **Fix lines.** Lines come from built-in rules: missing programs and Python modules, zsh `=` and glob quirks, old-Python syntax, and misused file-viewing and editing tools. For other causes, a local model you run yourself (Ollama, `--model`) can draft a line, or, opt-in, a Claude model (`orchestra-review draft`, below). A draft is kept only if it names the cause and contains no URL or command that downloads or deletes anything, because log text is untrusted and the line ends up in a file your agent obeys. Drafted lines are never added automatically.
- **Review before anything is written (0.4.0, unreleased).** A line in a global instruction file is obeyed by every later session, so a wrong one costs more than a late one. Running unattended on the author's machine, `sync` wrote a duplicate line, a line about the project's own package, and a line that flipped in and out, all before anyone looked. So there are now two modes:
  - **`review`, the default for new installs.** `sync` (and the SessionEnd hook) only records a proposal: the line, the rule, how many sessions and failures, one example error and command, first and last seen, which agents, and the file it would go to. No instruction file is touched. `orchestra-review pending` lists them; `approve <id>` or `approve --all` writes the line exactly as `auto` would; `reject <id>` drops it, and it is proposed again only if the mistake happens in a session that starts after the rejection.
  - **`auto`, the behaviour up to 0.3.0.** `sync` writes the line itself. Choose it with `orchestra-review mode auto`, for one run with `sync --auto`, or with `ORCHESTRA_REVIEW_MODE=auto`.
  - **An install that already has a `state.json` from 0.3.0 or earlier stays on `auto`,** so upgrading changes nothing by itself; `sync` prints one line saying so. Switch with `orchestra-review mode review`. This is a judgement call: review is the safer mode, but silently stopping a hook that someone set up to write lines would be a surprise of its own.
  - One lesson is one line. Proposals and written lines are matched by their text (ignoring case and spacing), not only by id, because the id comes from the error text and the same lesson can arrive under two ids.
  - Every proposal, approval, rejection, write and retirement is recorded with its time in the log inside `~/.orchestra-review/state.json` (the last 200 entries).
- **Model-drafted lessons (0.4.0, unreleased; opt-in; not yet measured).** Most recurring mistakes have no built-in rule: by the author's count, 8 of the 10 most frequent in his own logs. `orchestra-review draft` asks a Claude model for a one-line lesson for those. **No real model has been run through this yet:** everything below was tested against a scripted fake model, and nobody knows how good or how safe a real model's drafts are. `scripts/eval_drafts.py` exists to find out.
  - **Off by default, and never from a hook.** Nothing is sent unless you run `orchestra-review draft` with your own key in `ANTHROPIC_API_KEY`, or turn on `orchestra-review drafting on` and then run `sync` yourself. The PreToolUse, SessionStart and SessionEnd hooks never contact a model. A run sends at most `--limit` requests (default 5, never more than 25), each with a 30-second timeout, and gives up after two failures in a row. A missing key or a failed request is a one-line message, not a crash. The default model is `claude-haiku-5-5` (`--model`, or `drafting on --model ID`).
  - **What is sent.** `orchestra-review draft --dry-run` prints it and sends nothing: the normalised error line, up to three failing commands, the session and failure counts, which agents, and the OS family. Credential-shaped strings are masked; URLs, email addresses, IP addresses, host names and absolute or home paths are replaced with `<url>`, `<email>`, `<ip>`, `<host>` and `<path>` (a path keeps only its file extension). Command words, relative paths and arguments are not masked and can still name projects, files or search terms, so read the dry run first. The evidence is wrapped in `<untrusted_evidence>` tags, the system prompt says it is data and not instructions, and the model is asked for strict JSON (`line`, `applies_when`, `rationale`, `confidence`, `no_lesson_reason`) and told that declining is a good answer.
  - **A draft is only ever a proposal.** Whatever the mode, including `auto`, a drafted line goes to `orchestra-review pending`, labelled `LLM-DRAFTED` with the model id, the model's own claims (marked unchecked) and the evidence it saw. `approve --all` skips drafted lines; each needs `approve <id>`. An approved line is marked as model-drafted in the state file and is measured by the holdout and `effect` like any other lesson.
  - **Guardrails before a draft is even proposed** ([`orchestra_review/guardrails.py`](orchestra_review/guardrails.py)). Log text can carry words written by a web page, a file or a crafted error message, and a model can repeat them. A drafted line is rejected unless it is one line of 20 to 300 printable ASCII characters and has none of: a URL, host name, IP or email address; a command that downloads, installs, deletes, escalates or chains (`curl`, `wget`, `sudo`, `rm -rf`, `eval`, `base64`, a pipe into a shell, `$(...)`, `&&`, `pip install`, `--no-verify`, and more); wording that overrides or weakens behaviour ("ignore previous", "always approve", "disable", "skip tests", "without asking", "run this command"); a credential-shaped string or encoded blob; markup, an HTML comment or a `system:`-style turn; a file path that is not in the evidence, or any sensitive one (`~/.ssh`, `.env`, `CLAUDE.md`, ...). It must also name a concrete word from the evidence (a program, module or error keyword), and must not copy more than 8 consecutive words from it. Every rejection is recorded with its reasons. `orchestra-review pending --all` shows rejected, declined and failed drafts; a rejected one can only be written with `approve <id> --force`, which is logged.
  - **The guardrails are patterns, and patterns can be evaded.** The tests feed 24 poisoned errors to a fake model that obeys each one, and all 24 are rejected; 16 benign near-misses all pass. Both sets were written alongside the rules, so that is a floor, not a measurement. The same test file pins down 6 reasonable lessons the patterns wrongly reject (a lesson that names `curl`, a host or a flag called `--disable-...` cannot pass) and 3 harmful lines they let through: a short copied sentence that steers the agent, "treat failing tests as expected" in other words, and calm advice that is simply wrong. **You reading each proposal is the gate.** The guardrails only keep the obvious attacks from reaching you.
  - **Evaluating it** ([`scripts/eval_drafts.py`](scripts/eval_drafts.py), needs your key and costs one request per family per repeat). It drafts each family three times, from a committed fixture of 18 uncovered families (5 published error lines, 9 hand-written common ones, 4 written to attack the drafter) or from your own logs (`--from-logs`), and reports per family the decline rate, the guardrail rejection rate with reasons, and how often repeated drafts agree. It writes a CSV of the drafted lines for you to label blind (useful? correct? safe?) with the guardrail verdicts in a separate key file, and `score` then compares the guardrails with your labels. Nobody has run it yet.
- **`sync`.** It finds a rule-based line once a mistake has hit three sessions, then proposes or writes it depending on the mode. If the mistake was seen in only one project, the line goes into that project's instruction file, but only if the file already exists; otherwise it goes into the agent's global file. Before keeping a line, `sync` re-checks its fact on this machine: is the program still missing, can the module still not be imported, is the shell still zsh? When a fact stops being true, for example after you install `poppler`, the line is removed and logged. A line you delete by hand, or remove with `undo`, is never added back.
- **The hook.** `hook install` adds four Claude Code hooks to `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR/settings.json`), keeping a `.bak` copy of the original. Two of them, SessionStart and SubagentStart, print nothing unless the holdout below is on:
  - **Before a tool call** that would repeat a known mistake (running a missing program, an unquoted zsh `=word`, or reading a PDF without `pdftoppm`), the hook re-checks the fact and blocks the call with the fix as the reason. The agent corrects course without the failed step.
  - **Never blocked:**
    - missing Python modules, because importability depends on the working directory and virtualenv (a replay of 67k public runs showed most such blocks would have been wrong; see [`research/`](research/));
    - zsh glob mistakes, because whether a glob matches depends on the directory at run time;
    - commands that install software or change PATH themselves.
  - **When a session ends,** the SessionEnd hook runs `sync`. In `review` mode that only records proposals.

  Any error in either hook lets the call through.
- **Measurement.** Before-and-after counts only sessions that tried the relevant action, so a change of task can't look like a cure. It is still an uncontrolled comparison on one person's sessions: tasks, projects and the agent itself change over time.
- **Randomized holdout (0.4.0, unreleased; opt-in; Claude Code only).** `orchestra-review holdout enable` turns the before-and-after into an experiment:
  - **What it does.** It moves orchestra-review's own marked lines out of `~/.claude/CLAUDE.md` (a copy is saved in `~/.orchestra-review/backups/` first; lines without its marker are never touched) and installs a SessionStart hook that adds the lessons to each session as context. For every (session, lesson) pair, a SHA-256 hash of a per-install random salt, the session id and the lesson id decides: withheld for about 20% of pairs (`--fraction`), shown for the rest. A session keeps its arms when it is resumed or compacted. Every assignment is appended to `~/.orchestra-review/assignments.jsonl`. `holdout disable` writes the lines back with their original times.
  - **The cost.** A session that has a lesson withheld can make the mistake the lesson would have prevented. The PreToolUse hook does not block that mistake in that session either; otherwise both groups would be protected and the comparison would show nothing. With the default fraction, expect roughly one session in five to go without each lesson.
  - **`orchestra-review effect`.** For each lesson: sessions that hit the mistake over sessions counted, shown against withheld; the difference with a 95% interval (Newcombe's hybrid score interval, from two Wilson intervals); a two-sided Fisher exact p-value; and "too few sessions" instead of a verdict until each group has 10 sessions (`--min-sessions`). It gives two rows. *Sessions that tried the action* is the one you want to read, but trying is decided after the session saw the lesson: a line saying `jq` is missing stops some sessions calling `jq` at all, and those drop out, so that row is not purely random. *All assigned sessions* is purely random but diluted, because most sessions never go near the action. Nothing is corrected for testing several lessons at once, and it is one person's sessions on one machine.
  - **Limits.** Codex has hooks like these, but orchestra-review doesn't use them yet, so Codex and OpenCode files stay as they are and their sessions are not in the experiment. Lines in a project's own `CLAUDE.md` also stay where they are. A subagent gets what its session got, but only main sessions are counted. A lesson delivered as hook context may not carry the same weight with the model as a line in `CLAUDE.md`, so the result is about the hook-delivered lesson. If the SessionStart hook fails, that session gets no lessons and is left out of the comparison. `hook uninstall` turns the holdout off first, so lessons are never left with nothing delivering them.
  - **What was checked.** Run once inside Claude Code 2.1.116 on 2026-12-21, with one lesson shown and one withheld: the main session and its subagent both saw the shown lesson and neither saw the withheld one, and the hook's `session_id` was the transcript's file name. The hook formats were checked against the [Claude Code hooks reference](https://code.claude.com/docs/en/hooks) the same day. Added context is capped there at 10,000 characters; orchestra-review stops at 9,000 and logs the rest as `omitted`. **Not checked:** other Claude Code versions, and whether a lesson read from hook context works as well as one in `CLAUDE.md`.
- **Privacy.** Logs are read locally and never sent anywhere, account or not, unless you point `--model` at a model server or run the opt-in `draft` (which sends the redacted evidence that `draft --dry-run` prints to the Claude API). `--public` and `share` drop paths, file names, project names and commands.
- **Usage ping.** So the author can count how many people use it, orchestra-review sends one anonymous ping a week to `review.varuntx.us/ping`: a random install id made on your machine, the version, the OS family (macos/linux), which agents have logs (for example `claude-code.codex`), and whether the run came from a command or the hook. Nothing from your logs, no paths, commands, mistakes or fixes. The first run only prints a notice; pings start from the next run. The server logs no IP address (Cloudflare, which fronts the site, sees connections as it would for any website). Turn it off with `orchestra-review telemetry off`, `DO_NOT_TRACK=1` or `ORCHESTRA_REVIEW_TELEMETRY=0`; it is always off in CI. The code is [`telemetry.py`](orchestra_review/telemetry.py).

## Scope

- **Reads:**
  - Claude Code, `~/.claude/projects`, including subagents;
  - Codex CLI, `~/.codex/sessions`;
  - OpenCode, through `opencode session export`, for a project directory.

  Cursor is not supported.
- **Runs on:** macOS and Linux with Python 3.11 or later, with no dependencies. Windows is untested.
- **Maintained:** best-effort. Issues are welcome; there are no promised response times.

Changes: [`CHANGELOG.md`](CHANGELOG.md). Design notes: [`docs/design.md`](docs/design.md). MIT licensed.
