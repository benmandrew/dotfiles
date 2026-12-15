#!/usr/bin/env bash
set -euo pipefail

# Render every chezmoi template, then lint each rendering with the real linter
# for the language it produces.
#
# This runs beside the strip pass in `make lint-strip` rather than replacing it,
# because the two read different things. The strip pass deletes `{{ ... }}`
# with sed, which leaves both arms of an `{{ if eq .chezmoi.os "darwin" }}`
# concatenated into a file no shell would accept, so shellcheck can only run
# there at --severity=error without drowning in damage the strip itself did.
# A rendering is real shell and takes --enable all and shfmt.
#
# Every template renders once for darwin and once for linux, through
# --override-data, so a Linux CI run reads the macOS arm of each OS branch with
# the real validator. A rendering still takes this machine's arm wherever a
# template tests something else: its hostname, its data, or a file or command
# on this machine through stat, output or lookPath. The strip pass reads those.
#
# --source is not optional. Without it chezmoi resolves the source directory
# from the destination, which on a CI runner is not this checkout, and
# home/.chezmoidata.yaml is then never read: config.fish.tmpl renders without
# its ATUIN_HOST_NAME line, exits 0, and the check passes having read a file
# that is not the one being shipped.

# The script's own parent rather than git's top level: the pre-commit hook runs
# this from a checkout of the index in a temporary directory, which is not a
# git work tree.
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${repo_root}" || exit 1

out_dir="$(mktemp -d)"
# shellcheck disable=SC2064  # expand out_dir now, not when the trap fires
trap "rm -rf '${out_dir}'" EXIT INT TERM

status=0

# What each template renders to. Anything unnamed is still rendered, and the
# render exiting non-zero is the whole check for it, which is all a zathurarc
# can be given.
classify() {
    case "$1" in
        home/dot_config/fish/*.fish.tmpl) printf 'fish' ;;
        home/run_*.sh.tmpl) printf 'bash' ;;
        # The modify_ one-liners render to the same script as the fragment they
        # include, so linting both is redundant today. They are linted anyway,
        # since the redundancy holds only while the one-liner stays a bare
        # includeTemplate and nothing enforces that.
        *-modify.sh.tmpl | */modify_*.json.tmpl) printf 'sh' ;;
        *.json.tmpl) printf 'json' ;;
        home/dot_gitconfig.tmpl) printf 'gitconfig' ;;
        home/private_dot_ssh/private_config.tmpl) printf 'ssh' ;;
        home/dot_config/ghostty/config.tmpl) printf 'ghostty' ;;
        home/dot_tmux.conf.tmpl) printf 'tmux' ;;
        *.plist.tmpl) printf 'plist' ;;
        *) printf 'none' ;;
    esac
}

seen=0
fish_files=()
bash_files=()
sh_files=()
json_files=()
gitconfig_files=()
ssh_files=()
ghostty_files=()
tmux_files=()
plist_files=()

templates=()

# NUL-separated: "home/Library/Application Support/..." carries a space, and a
# word-split loop silently renders two paths that do not exist and reports
# both as failures.
#
# shellcheck disable=SC2312  # the pipeline into the process substitution masks
# find's status, and a find that failed would run this loop zero times and
# report clean. The seen count below is what actually covers that, since it
# fails on an empty list however the list came to be empty.
while IFS= read -r -d '' template; do
    templates+=("${template}")
done < <(find home -name '*.tmpl' -print0 | sort -z)

for os in darwin linux; do
    for template in "${templates[@]}"; do
        rendered="${out_dir}/${os}-$(printf '%s' "${template}" | tr '/ ' '__')"
        # chezmoi reads the config template only on `chezmoi init`, and defines
        # its prompt functions only there, so render it as init would.
        init=""
        [[ "${template}" == home/.chezmoi.toml.tmpl ]] && init="--init"
        override_data="{\"chezmoi\":{\"os\":\"${os}\"}}"
        if ! chezmoi --source . execute-template ${init:+"${init}"} \
            --override-data "${override_data}" <"${template}" >"${rendered}" 2>"${rendered}.err"; then
            printf 'render failed: %s (%s)\n' "${template}" "${os}" >&2
            sed 's/^/    /' "${rendered}.err" >&2
            status=1
            continue
        fi
        rm -f "${rendered}.err"

        seen=$((seen + 1))
        dialect="$(classify "${template}")"
        case "${dialect}" in
            fish) fish_files+=("${rendered}") ;;
            bash) bash_files+=("${rendered}") ;;
            sh) sh_files+=("${rendered}") ;;
            json) json_files+=("${rendered}") ;;
            gitconfig) gitconfig_files+=("${rendered}") ;;
            ssh) ssh_files+=("${rendered}") ;;
            ghostty) ghostty_files+=("${rendered}") ;;
            tmux) tmux_files+=("${rendered}") ;;
            plist) plist_files+=("${rendered}") ;;
            *) ;;
        esac
    done
done

if ((seen == 0)); then
    printf 'no templates found under home/ — expected at least one\n' >&2
    exit 1
fi

# Every rendering below assumes its input rendered. Bail rather than lint a
# partial set and report the survivors as a pass.
if ((status != 0)); then
    exit "${status}"
fi

# The three style-only exclusions the Makefile applies to the deployed
# scripts. A run_*.sh.tmpl renders to a chezmoi run_ script, which is the same
# class of file as the run_*.sh the Makefile already excludes them for, so
# holding the templated half to a stricter standard than its siblings would be
# arbitrary. Everything that finds a bug still applies in full, which is how
# SC2310 and SC2312 came to be answered in the templates rather than here.
#
# shfmt reads a rendering the same way it reads a script, but a diff it finds
# cannot be written back: the fix belongs in the template, by hand. So -d
# only, never -w, and no counterpart in `make fmt`.
# Repeated flags rather than one comma-separated argument: shellcheck reads
# both, and the comma form is an unquoted comma inside an array literal,
# which is what SC2054 exists to catch.
deployed_exclude=(--exclude SC2250 --exclude SC2249 --exclude SC2292)

if ((${#bash_files[@]} > 0)); then
    shellcheck --external-sources --shell bash --enable all \
        "${deployed_exclude[@]}" "${bash_files[@]}" || status=1
    shfmt -ln bash -i 4 -ci -d "${bash_files[@]}" || status=1
fi

if ((${#sh_files[@]} > 0)); then
    shellcheck --external-sources --shell sh --enable all \
        "${deployed_exclude[@]}" "${sh_files[@]}" || status=1
    shfmt -ln posix -i 4 -ci -d "${sh_files[@]}" || status=1
fi

# fish parses its own rendering, and fish_indent holds it to the one layout
# fish has. The config branches on `uname` at run time, never on .chezmoi.os,
# so one rendering carries every platform's arm.
for rendered in "${fish_files[@]}"; do
    fish --no-execute "${rendered}" || status=1
    fish_indent --check "${rendered}" || status=1
done

for rendered in "${ghostty_files[@]}"; do
    ghostty +validate-config --config-file="${rendered}" || status=1
done

# source-file -n parses without running anything, so tpm and run-shell stay
# idle, and reports a syntax error, which a bare `tmux -f` does not. It cannot
# see an unknown option. The server runs on a socket of its own, so it never
# touches the one in use.
for rendered in "${tmux_files[@]}"; do
    socket="lint-templates-$$"
    tmux -L "${socket}" -f /dev/null start-server \; source-file -n "${rendered}" || status=1
    tmux -L "${socket}" kill-server 2>/dev/null || true
done

for rendered in "${plist_files[@]}"; do
    python3 -I -c 'import plistlib, sys; plistlib.load(open(sys.argv[1], "rb"))' "${rendered}" || status=1
done

for rendered in "${json_files[@]}"; do
    jq -e . "${rendered}" >/dev/null || status=1
done

# git parses the rendered gitconfig. It is the only reader that agrees with
# git about what a section header is, which is the mistake this repository has
# already made once: core.pager sat under [diff "prose"] and was read as
# diff.prose.pager, silently, for as long as it took to notice delta was never
# running.
for rendered in "${gitconfig_files[@]}"; do
    git config --file "${rendered}" --list >/dev/null || status=1
done

for rendered in "${ssh_files[@]}"; do
    sshconfig-lint --config "${rendered}" || status=1
done

exit "${status}"
