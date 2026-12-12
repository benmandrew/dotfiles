#!/usr/bin/env bash
# Keep the session's name equal to its tmux window title.
#
# Run as the UserPromptSubmit hook, with the hook's JSON on stdin. While the
# window has no title, print a reminder to set one: Claude Code adds a
# UserPromptSubmit hook's stdout to the context beside the prompt, which the
# model acts on far more reliably than on the same rule in CLAUDE.md.
#
# Once claude-tab-title has written ~/.claude/tab-titles/<pid>, return that
# title as the hook's sessionTitle, which has the effect of /rename. Other
# sessions address this one by that name with SendMessage, so the word on the
# tab is the word to send to. claude-tab-title runs inside a turn, where no hook
# can rename, so the name follows on the next prompt. A /rename by hand lasts
# only until then; rename with claude-tab-title.
#
# The session file is found by its sessionId, in every profile's sessions/ (see
# claude-tab-title). Only interactive sessions inside tmux take part: a
# `claude -p` run has no window to title.
set -u

[ -n "${TMUX:-}" ] || exit 0
command -v jq >/dev/null 2>&1 || exit 0
input="$(cat)"
session_id="$(printf '%s' "$input" | jq -r '.session_id // empty' 2>/dev/null)" || exit 0
[ -n "$session_id" ] || exit 0

file="$(grep -l -F "\"sessionId\":\"$session_id\"" "${HOME}"/.claude*/sessions/*.json 2>/dev/null | head -n1 || true)"
[ -n "$file" ] || exit 0
grep -q -F '"kind":"interactive"' "$file" || exit 0

pid="${file##*/}"
pid="${pid%.json}"
title_file="${HOME}/.claude/tab-titles/$pid"

if [ ! -f "$title_file" ]; then
    # shellcheck disable=SC2016 # the backticks are markdown for the model
    echo 'This tmux window has no title. Before other work, run `claude-tab-title <word>` with one word that names the task.'
    exit 0
fi

title="$(head -n1 "$title_file")"
[ -n "$title" ] || exit 0
# The hook input carries the current title as session_title; the session file's
# name stands in where a version leaves it out.
current="$(printf '%s' "$input" | jq -r 'if has("session_title") then .session_title // "" else empty end' 2>/dev/null)"
[ -n "$current" ] || current="$(jq -r '.name // empty' "$file" 2>/dev/null)"
[ "$current" = "$title" ] && exit 0

jq -n --arg t "$title" '{hookSpecificOutput: {hookEventName: "UserPromptSubmit", sessionTitle: $t}}'
