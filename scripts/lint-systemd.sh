#!/usr/bin/env bash
set -euo pipefail

# Verify the user units with systemd-analyze, apart from whether each unit's
# commands exist on the machine running the check.
#
# systemd-analyze fails a unit whose command it cannot find, and what it can
# find depends on where it runs. A CI runner has none of the scripts chezmoi
# deploys to ~/.local/bin, so ai-isms.service and recolour-icons-remove.service
# failed there. A bare name such as tmux is looked up on the search path built
# into systemd-analyze, which for the devShell's systemd is its own store
# directory alone, so tmux.service failed on every machine, although the
# systemd that loads it finds /usr/local/bin/tmux. CI failed on every run from
# 2026-11-18 for these reasons alone.
#
# So a missing command passes in two cases. One under ~/.local/bin passes when
# chezmoi deploys it from home/dot_local/bin. A bare name passes, since only
# the systemd that loads the unit can say where it resolves. Every other line
# systemd-analyze prints fails the check.

# The script's own parent rather than git's top level: the pre-commit hook runs
# from a checkout of the index, which is not a git work tree.
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${repo_root}" || exit 1

if ! command -v systemd-analyze >/dev/null 2>&1; then
    echo 'systemd-analyze unavailable; skipping (Linux CI runs this check).'
    exit 0
fi

units=()
# shellcheck disable=SC2312  # a find that failed lists nothing, which the
# empty-list test below fails on, however the list came to be empty.
while IFS= read -r -d '' unit; do
    units+=("${unit}")
done < <(find home/dot_config/systemd/user -type f \
    \( -name '*.service' -o -name '*.timer' -o -name '*.slice' \) -print0 | sort -z)

if ((${#units[@]} == 0)); then
    echo 'no units found under home/dot_config/systemd/user' >&2
    exit 1
fi

# The verify gets a runtime directory of its own. systemd-analyze 249, Ubuntu
# 22.04's, deletes $XDG_RUNTIME_DIR/systemd/private and leaves a dead socket
# in its place, so every later client of the user manager that has no
# fallback to the bus is refused until the manager restarts.
runtime_dir="$(mktemp -d)"
trap 'rm -rf -- "${runtime_dir}"' EXIT

verify_status=0
output="$(XDG_RUNTIME_DIR="${runtime_dir}" \
    systemd-analyze --user verify "${units[@]}" 2>&1)" || verify_status=$?

missing='^[^:]+: Command (.+) is not executable: No such file or directory$'
failed=0
while IFS= read -r line; do
    [[ -n "${line}" ]] || continue
    if [[ "${line}" =~ ${missing} ]]; then
        command_path="${BASH_REMATCH[1]}"
        case "${command_path}" in
            "${HOME}"/.local/bin/*)
                name="${command_path#"${HOME}"/.local/bin/}"
                if [[ -f "home/dot_local/bin/executable_${name}" ||
                    -f "home/dot_local/bin/executable_${name}.tmpl" ]]; then
                    continue
                fi
                ;;
            */*) ;;
            *) continue ;;
        esac
    fi
    printf '%s\n' "${line}" >&2
    failed=1
done <<<"${output}"

# A failure that printed nothing would otherwise pass.
if ((verify_status != 0 && failed == 0)) && [[ -z "${output}" ]]; then
    echo "systemd-analyze exited ${verify_status} with no output" >&2
    failed=1
fi

exit "${failed}"
