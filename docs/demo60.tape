# The 60-second demo: report → sync → the hook stopping a repeat.
# Re-record with: vhs docs/demo60.tape
# It reads the real local logs of whoever runs it (--public scrubs paths and names). Instruction files and state go to a
# throwaway folder and sync runs with --global-only, so recording never changes a real instruction file.
Output docs/demo60.gif
Output docs/demo60.mp4
Set Shell bash
Set FontSize 15
Set Width 1400
Set Height 760
Set Padding 24
Set Theme "Catppuccin Mocha"
Set TypingSpeed 40ms
Hide
Type "export PS1='$ ' DO_NOT_TRACK=1 LOGS=$HOME/.claude/projects D=$(mktemp -d) && export CLAUDE_CONFIG_DIR=$D/claude CODEX_HOME=$D/codex ORCHESTRA_REVIEW_HOME=$D/state && mkdir -p $D/claude && clear"
Enter
Show
Type "# 1. What does my coding agent keep getting wrong?"
Enter
Sleep 500ms
Type "orchestra-review --claude-dir $LOGS --source claude-code --public --top 4 | head -27"
Enter
Sleep 9s
Type "clear"
Enter
Type "# 2. Add a one-line fix for every mistake seen in 3+ sessions"
Enter
Sleep 500ms
Type "orchestra-review sync --global-only --claude-dir $LOGS --source claude-code | cut -c1-60"
Enter
Sleep 4s
Type "tail -4 $CLAUDE_CONFIG_DIR/CLAUDE.md | cut -c1-120"
Enter
Sleep 6s
Type "clear"
Enter
Type "# 3. The Claude Code hook stops a known mistake before it runs (zsh would fail on `echo ====`)"
Enter
Sleep 500ms
Type `echo '{"tool_name":"Bash","tool_input":{"command":"echo ===="}}' | orchestra-review hook pre-tool-use | python3 -m json.tool`
Enter
Sleep 7s
Type "orchestra-review --claude-dir $LOGS --source claude-code --public | grep 'hook stopped'"
Enter
Sleep 6s
Type "# pipx install orchestra-review   ·   review.varuntx.us runs it in your browser"
Enter
Sleep 4s
