# Orchestra Review for Archon

An [Archon](https://github.com/coleam00/Archon) workflow pack with two workflows:

- **`review-lessons`** runs `orchestra-review sync --review` over your agent logs, then asks you in Archon's attention queue which of the proposed lessons to approve, and writes only those.
- **`lesson-effect`** prints `orchestra-review effect`, the result of the randomized holdout. It asks nothing and never pauses.

**Status: tested with Archon 0.17.2 from a checkout (`--workflow-source`), not yet installed with `archon plugin add`.** What was run and what is still unverified is listed [below](#what-was-checked).

## What you need

- **Archon 0.15.0 or later.** This minimum is a judgement, not a tested bound: 0.15.0 is the newest release the documentation names (it is where unknown manifest keys stopped being refused). The documentation does not say which release added the features the pack uses: attention waits with a `multi_select` form, options read from an upstream output, `with:` bindings on script nodes, and `.pack/pack.yaml` bindings.
- **`uv` on PATH.** Archon runs `runtime: uv` scripts with it, and the scripts start Orchestra Review with it.
- **Orchestra Review 0.4.0.** The scripts run `uv tool run --from orchestra-review==0.4.0 orchestra-review …`. The version is pinned in one place, `REQUIREMENT` in [`.shared/orchestra_glue.py`](.shared/orchestra_glue.py).
  - **0.4.0 is not on PyPI yet** (0.3.0 is, and it has no review mode). Until it is, point the pack at an install of your own by setting `ORCHESTRA_REVIEW_CMD` in Archon's environment, for example `ORCHESTRA_REVIEW_CMD="$HOME/.local/bin/orchestra-review"`.
- **A host run.** The scripts read `~/.claude/projects` and `~/.codex/sessions` and write `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` and `~/.orchestra-review/`. A container run sees none of these.

## Install and run

```sh
archon plugin add VarunTx/orchestra-review/archon
archon workflow run VarunTx/orchestra-review:review-lessons
archon workflow run VarunTx/orchestra-review:lesson-effect
```

To try it from a checkout without installing: `archon validate workflows --workflow-source ./archon`, then `archon workflow run review-lessons --workflow-source ./archon`.

### What `review-lessons` does

1. **`list`** runs `orchestra-review sync --review`, which records new proposals and writes no instruction file, then reads `orchestra-review pending --json`.
2. **`choose`** is skipped when nothing is waiting. Otherwise it is a `multi_select` attention wait with one option per lesson and a last option, "Approve none of these".
3. **`approve`** runs `orchestra-review approve <id> …` for the lessons you chose.
   - Everything you did not choose stays pending. Nothing is rejected; use `orchestra-review reject <id>` for that.
   - If "Approve none of these" is among the choices, nothing is approved, whatever else was chosen.
   - A lesson is approved only if it is still pending with the same line and the same target file as when the question was asked.
   - `--all` and `--force` are never used.

A lesson's id is 8 hex characters and can start with a digit, so its option id is `lesson-<id>`.

### A daily run

[`.pack/pack.yaml`](.pack/pack.yaml) recommends one binding, `daily-review`: `review-lessons` every 86400 seconds, one run at a time, skipping a tick while a run is in progress. It starts nothing by itself. `archon pack bindings` turns it into a binding file for you to register; see Archon's trigger guide.

Unverified: whether a run that is paused at the question holds the binding's one slot, so that later ticks are skipped until you answer.

## What is sent where

Archon stores node outputs and attention items in its database and can route a question to Slack or another chat.

- **Sent to Archon:** each offered lesson's line, its id, the rule name or "LLM draft", the session and failure counts, and the target file with your home directory written as `~`.
- **Never sent to Archon:** the example error, the command, anything the drafting model saw or claimed, the model id, and the output of `sync`, `pending` or `approve`. If a command fails, the node fails with its exit code only.
- **A lesson line is itself text from your machine.** A built-in rule's line can name a program or a Python module. An LLM-drafted line is marked `[LLM draft]`; it passed Orchestra Review's pattern guardrails and nothing more, so read it as untrusted text.
- **`lesson-effect`** prints lesson lines, ids and session counts. The report has no command or error text.
- **Orchestra Review's own settings still apply.** If you turned `drafting on`, `sync` sends redacted evidence to the Claude API as it would in a terminal. The weekly usage ping is sent unless you turned telemetry off.

## Limits

- **Nothing from your account.** A rule that `pull` proposed has no evidence on this computer to show, so review it with `orchestra-review pending`.
- **Only user-level files.** A lesson is offered only if every file it would go to is `~/.claude/CLAUDE.md` or `~/.codex/AGENTS.md` (or their `$CLAUDE_CONFIG_DIR` and `$CODEX_HOME` equivalents). Archon usually runs agents in worktrees, and a line written to a project's file in the main checkout may never reach them. Lessons for a project file, or for OpenCode's global file, are counted in the question and left for `orchestra-review pending`.
- **Logs read.** `sync` runs with its defaults: Claude Code and Codex logs, and OpenCode sessions for the run's working directory if `opencode` is installed.
- **The holdout randomizes per Claude session, and one Archon run is many sessions.** Each AI node of an Archon workflow starts its own Claude Code session, so within one run some nodes are shown a lesson and others have it withheld. `effect` compares sessions, not Archon runs.
- **Lessons reach Archon's Claude nodes only on a host run.** Archon's Claude provider loads project and user settings by default, so `~/.claude/CLAUDE.md` and the hooks in `~/.claude/settings.json` apply there. In a container they do not exist.
- **Archon's pack contract moves fast.** The manifest, layout and wait forms used here may change. `tests/test_archon_pack.py` in this repository holds the files to the documented rules, not to Archon.

## What was checked

Without Archon, by `tests/test_archon_pack.py`:

- the glue: ids to option ids and back, the "none" choice, filtering by target file, and that no command or error text is in any output;
- the three scripts, run against the real `orchestra-review` command line with temporary homes;
- the structure: manifest keys, entrypoint paths, one YAML per workflow folder, unique node ids, every `depends_on` and `$node.output.field` reference, script files, and that script output fits the declared `output_format`.

The workflow files were also read with a full YAML parser once, and gave the same result as the tests' own reader.

Run in Archon 0.17.2 on 2026-12-01, from this checkout with `--workflow-source`, `--no-worktree`, a temporary Claude config directory and Orchestra Review from source (`ORCHESTRA_REVIEW_CMD`), on one machine's real session logs:

- `archon validate workflows --workflow-source archon` reports both workflows valid with no warnings;
- `review-lessons` paused with a `multi_select` question built from `$list.output.options`: four lessons with `lesson-` option ids plus `none`, a fifth lesson for a project file held back, and no command or error text shown;
- answering with two lessons resumed the run, `approve` received `INPUTS_DECISIONS` and `INPUTS_LESSONS`, and exactly those two lines were written; answering `none` on a second run wrote nothing;
- `lesson-effect` completed without pausing and printed the holdout report.

Still unverified:

- installing with `archon plugin add VarunTx/orchestra-review/archon` (needs the published repo) and running it as `VarunTx/orchestra-review:review-lessons`;
- the default launch, `uv tool run --from orchestra-review==0.4.0`, until 0.4.0 is on PyPI;
- runs in a worktree (the default) and scheduled runs through a binding, including whether a paused run holds the binding's slot;
- that Archon's own Claude and Codex runs write session logs where Orchestra Review reads them (inferred from Archon's source, not observed);
- how the question looks in the web console or in chat.

## For the index

To be listed on archon.diy, the GitHub repository needs the topic `archon-plugin`. It has not been set. Installing with `archon plugin add` works without it.
