#!/usr/bin/env bash
# Run an Explore subagent on haiku when the call names no model.
#
# Run as a PreToolUse hook on Agent, with the hook's JSON on stdin. The agents
# in ~/.claude/agents set their model in frontmatter, but a built-in agent
# takes whatever the call passes. Explore only searches and reads, so it needs
# no stronger model; a call that names a model keeps it. The hook replaces the
# whole input, so it echoes every other field unchanged. "allow" is needed for
# Claude Code to apply updatedInput; spawning an agent is authorised anyway.
set -u

command -v jq >/dev/null 2>&1 || exit 0
input="$(cat)"

printf '%s' "$input" | jq -e '
  .tool_input.subagent_type == "Explore" and ((.tool_input.model // "") == "")
' >/dev/null 2>&1 || exit 0

printf '%s' "$input" | jq '{
  hookSpecificOutput: {
    hookEventName: "PreToolUse",
    permissionDecision: "allow",
    permissionDecisionReason: "Explore runs on haiku unless the call names a model.",
    updatedInput: (.tool_input + {model: "haiku"})
  }
}'
