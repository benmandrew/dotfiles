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
# A rendering is real shell and takes --enable all and shfmt. What a rendering
# cannot see is the arm not taken: seven of the shell templates branch on
# .chezmoi.os or .chezmoi.arch, and CI is Linux only, so the darwin side of
# each would go unread if the strip pass were dropped.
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
# render exiting non-zero is the whole check for it — which is all a zathurarc
# or a tmux.conf can be given. `tmux -f` is not a validator: it exits 0 on an
# option it does not recognise and on an unterminated string alike, reporting
# neither to its exit status.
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

# NUL-separated: "home/Library/Application Support/..." carries a space, and a
# word-split loop silently renders two paths that do not exist and reports
# both as failures.
#
# shellcheck disable=SC2312  # the pipeline into the process substitution masks
# find's status, and a find that failed would run this loop zero times and
# report clean. The seen count below is what actually covers that, since it
# fails on an empty list however the list came to be empty.
while IFS= read -r -d '' template; do
    rendered="${out_dir}/$(printf '%s' "${template}" | tr '/ ' '__')"
    # chezmoi reads the config template only on `chezmoi init`, and defines
    # its prompt functions only there, so render it as init would.
    init=""
    [[ "${template}" == home/.chezmoi.toml.tmpl ]] && init="--init"
    if ! chezmoi --source . execute-template ${init:+"${init}"} <"${template}" >"${rendered}" 2>"${rendered}.err"; then
        printf 'render failed: %s\n' "${template}" >&2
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
        *) ;;
    esac
done < <(find home -name '*.tmpl' -print0 | sort -z)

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

# This config has separate macOS and Linux arms. Render both explicitly so a
# Linux CI run still checks macOS-only keys, and vice versa.
for os in darwin linux; do
    rendered="${out_dir}/ghostty-${os}.conf"
    override_data="{\"chezmoi\":{\"os\":\"${os}\"}}"
    if ! chezmoi --source . execute-template --override-data "${override_data}" \
        <home/dot_config/ghostty/config.tmpl >"${rendered}"; then
        printf 'render failed: home/dot_config/ghostty/config.tmpl (%s)\n' "${os}" >&2
        status=1
        continue
    fi
    ghostty +validate-config --config-file="${rendered}" || status=1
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
