# A shell takes its environment once, when it starts, but a pane outlives the
# client that opened it. A pane opened over SSH keeps the SSH session's
# DISPLAY and SSH_AUTH_SOCK after you attach locally, so `code .` finds no
# display. When a client attaches, tmux updates the session environment with
# the variables in its update-environment option. Before each command, copy that
# environment into the shell. tmux marks a variable to remove with a leading "-".
status is-interactive; or return
set -q TMUX; or return

function __tmux_env_refresh --on-event fish_preexec
    for line in (tmux show-environment 2>/dev/null)
        if string match -q -- '-*' $line
            set -e (string sub -s 2 -- $line)
        else
            set -l kv (string split -m 1 = -- $line)
            set -gx $kv[1] $kv[2]
        end
    end
end
