#!/usr/bin/env bash
# Deny a Bash `gh issue|pr create|edit|comment` whose body holds an escaped
# backtick (\`).
#
# Run as a PreToolUse hook on Bash, with the hook's JSON on stdin. A body
# written in a quoted heredoc (<<'EOF') keeps each \` as written, so the
# backslashes reach GitHub. The check is textual: it searches the command,
# which covers --body and heredocs, and the file that --body-file or -F names.
# It also blocks a \` in a double-quoted --body, which bash would unescape.
set -u

command -v jq >/dev/null 2>&1 || exit 0
input="$(cat)"
cmd="$(printf '%s' "$input" | jq -r '.tool_input.command // empty' 2>/dev/null)" || exit 0
cwd="$(printf '%s' "$input" | jq -r '.cwd // empty' 2>/dev/null)"

printf '%s\n' "$cmd" |
    grep -Eq '(^|[^[:alnum:]_-])gh[[:space:]]+(issue|pr)[[:space:]]+(create|edit|comment)' ||
    exit 0

deny() {
    jq -n --arg reason "$1" '{
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: $reason
    }
  }'
    exit 0
}

msg='Body contains escaped backticks (\`), which GitHub shows with the backslash. Write the body to a file with plain backticks and pass it with --body-file.'

printf '%s\n' "$cmd" | grep -Fq '\`' && deny "$msg"

# Paths given to --body-file / -F, as `--body-file x`, `--body-file=x` or `-F x`.
while IFS= read -r path; do
    path="${path#[\"\']}"
    path="${path%[\"\']}"
    [ -n "$path" ] && [ "$path" != "-" ] || continue
    case "$path" in
        \~/*) path="$HOME/${path#\~/}" ;;
        /*) ;;
        *) [ -n "$cwd" ] && path="$cwd/$path" ;;
    esac
    [ -f "$path" ] && grep -Fq '\`' "$path" && deny "$msg ($path)"
done < <(printf '%s\n' "$cmd" |
    { grep -Eo '(--body-file|-F)([[:space:]]+|=)("[^"]*"|'"'"'[^'"'"']*'"'"'|[^[:space:];|&]+)' || true; } |
    sed -E 's/^(--body-file|-F)([[:space:]]+|=)//' || true)

exit 0
