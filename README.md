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
- **Nearly a third of failures could be predicted from other repositories.** The recurring causes were learned from a random half of the repositories, then checked against the other half. **30% of the failures there** (29–31% across ten random splits) had a cause already seen in **10 or more** other repositories. Generic code errors such as `SyntaxError` are left out.
- **They are mostly about the agent's tools, not the code.** The largest was asking to view lines past the end of a file: 21,780 runs across 1,509 repositories. Second was piping after `find -exec ... \;`, which that shell tool rejects: 5,406 runs.
- **Every agent has its own.** Without OpenHands' tool quirks, the predictable share falls to 5.5%. A fixed list mined from one agent won't fit yours, so Orchestra Review learns yours from your own logs.
- **85% of those predictable failures have a one-line fix** in the nine rules that ship. The rules were mined from the same data, so this is in-sample.
- **Runs that hit a recurring mistake resolved their issue less often,** 44.5% against 53.6%. That's a correlation, not a measured effect.

Method, every definition tried, and limits: [`research/`](research/).

**In the author's own logs** (as of 2026-11-30): 178 sessions, almost all Claude Code, with 557 failed tool calls. **401 of those failures (72%) repeated an error from another session.** The ones with a fix were all about the machine:
- zsh erroring on a glob that matches nothing (20 sessions);
- zsh treating `echo ====` as a command (10 sessions);
- `pdftoppm` missing for PDF reads (9 sessions);
- `No module named 'fitz'` (5 sessions, across Claude Code and Codex).

Lines went into `~/.claude/CLAUDE.md` on 2026-11-13. Each line is judged only on sessions that **tried** the action it covers:

| Fix | Sessions that hit it / tried it, before | After | Verdict |
| --- | --- | --- | --- |
| zsh: quote words starting with `=` | 7 / 17 (41%) | 3 / 32 (9%) | reduced, still happening; the hook now blocks it |
| zsh: a glob that matches nothing is an error | 9 / 18 (50%) | 11 / 41 (27%) | reduced, still happening |
| `pypdf` not importable | 2 / 13 | 0 / 12 | stopped |
| `pdftoppm` missing for PDF reads | 9 / 10 | 0 / 0 | too early |
| `fitz` not importable | 5 / 13 | 0 / 4 | too early |

"Too early" means fewer than five sessions have tried the action since the line was added. One person's sessions are a small sample. An earlier version of this table said the glob line had "stopped" the mistake. It had only stopped one wording of it; counting every wording (0.3.0) shows it still happens.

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

## How it works

- **Finding mistakes.** A recurring mistake is a failure in two or more sessions that shares the same last error line, ignoring numbers and ids. Some failures are left out:
  - test runs that fail, because the agent is checking its work;
  - calls refused by a permission rule or interrupted by you, which are counted as blocked;
  - error lines that say nothing about the cause, such as a bare exit code or a path.
- **Fix lines.** Lines come from built-in rules: missing programs and Python modules, zsh `=` and glob quirks, old-Python syntax, and misused file-viewing and editing tools. For other causes, a local model you run yourself (Ollama, `--model`) can draft a line. A draft is kept only if it names the cause and contains no URL or command that downloads or deletes anything, because log text is untrusted and the line ends up in a file your agent obeys. Drafted lines are never added automatically.
- **`sync`.** It adds a rule-based line once a mistake has hit three sessions. If the mistake was seen in only one project, the line goes into that project's instruction file, but only if the file already exists; otherwise it goes into the agent's global file. Before keeping a line, `sync` re-checks its fact on this machine: is the program still missing, can the module still not be imported, is the shell still zsh? When a fact stops being true, for example after you install `poppler`, the line is removed and logged. A line you delete by hand, or remove with `undo`, is never added back.
- **The hook.** `hook install` adds two Claude Code hooks to `~/.claude/settings.json`, keeping a `.bak` copy of the original:
  - **Before a tool call** that would repeat a known mistake (running a missing program, an unquoted zsh `=word`, or reading a PDF without `pdftoppm`), the hook re-checks the fact and blocks the call with the fix as the reason. The agent corrects course without the failed step.
  - **Never blocked:**
    - missing Python modules, because importability depends on the working directory and virtualenv (a replay of 67k public runs showed most such blocks would have been wrong; see [`research/`](research/));
    - zsh glob mistakes, because whether a glob matches depends on the directory at run time;
    - commands that install software or change PATH themselves.
  - **When a session ends,** the other hook runs `sync`.

  Any error in either hook lets the call through.
- **Measurement.** Before-and-after counts only sessions that tried the relevant action, so a change of task can't look like a cure.
- **Privacy.** Logs are read locally and never sent anywhere, unless you point `--model` at a model server. `--public` and `share` drop paths, file names, project names and commands.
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
