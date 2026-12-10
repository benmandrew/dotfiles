#!/usr/bin/env bash
# Deny a Bash `git commit-tree` that does not pass -S or --gpg-sign.
#
# Run as a PreToolUse hook on Bash, with the hook's JSON on stdin. Porcelain
# signs under commit.gpgsign, but commit-tree ignores that setting (tested on
# git 2.54) and writes an unsigned commit. The check is textual: a command
# that names git ... commit-tree and -S or --gpg-sign anywhere passes.
set -u

command -v jq >/dev/null 2>&1 || exit 0
cmd="$(jq -r '.tool_input.command // empty' 2>/dev/null)" || exit 0

printf '%s\n' "$cmd" | grep -Eq '(^|[^[:alnum:]_-])git[[:space:]]+([^;|&]*[[:space:]])?commit-tree([[:space:]]|$)' || exit 0
printf '%s\n' "$cmd" | grep -Eq '(^|[[:space:]])(-S|--gpg-sign)([^[:space:]]*)([[:space:]]|$)' && exit 0

jq -n '{
  hookSpecificOutput: {
    hookEventName: "PreToolUse",
    permissionDecision: "deny",
    permissionDecisionReason: "git commit-tree ignores commit.gpgsign and writes an unsigned commit. Pass -S."
  }
}'
