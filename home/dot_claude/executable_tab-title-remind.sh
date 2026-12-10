#!/usr/bin/env bash
# Remind the model to title its tmux window while the window has no title.
#
# Run as the UserPromptSubmit hook, with the hook's JSON on stdin. Claude Code
# adds a UserPromptSubmit hook's stdout to the context beside the prompt, which
# the model acts on far more reliably than on the same rule in CLAUDE.md. Once
# claude-tab-title has written ~/.claude/tab-titles/<pid>, this prints nothing.
#
# The session file is found by its sessionId, in every profile's sessions/ (see
# claude-tab-title). Only interactive sessions inside tmux get the reminder: a
# `claude -p` run has no window to title.
set -u

[ -n "${TMUX:-}" ] || exit 0
command -v jq >/dev/null 2>&1 || exit 0
session_id="$(jq -r '.session_id // empty' 2>/dev/null)" || exit 0
[ -n "$session_id" ] || exit 0

file="$(grep -l -F "\"sessionId\":\"$session_id\"" "${HOME}"/.claude*/sessions/*.json 2>/dev/null | head -n1 || true)"
[ -n "$file" ] || exit 0
grep -q -F '"kind":"interactive"' "$file" || exit 0

pid="${file##*/}"
pid="${pid%.json}"
[ -f "${HOME}/.claude/tab-titles/$pid" ] && exit 0

# shellcheck disable=SC2016 # the backticks are markdown for the model
echo 'This tmux window has no title. Before other work, run `claude-tab-title <word>` with one word that names the task.'
