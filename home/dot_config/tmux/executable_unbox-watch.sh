#!/bin/sh
# Convert box-drawing tables that reach tmux's buffers without passing through
# copy.sh.
#
# Claude Code in fullscreen mode takes the mouse, so a drag in its pane is
# Claude's own selection. Claude copies it over OSC 52, which tmux, with
# set-clipboard on, stores as a buffer and passes to the outer terminal as it
# is. No key binding of ours runs, so unbox never sees the text.
#
# tmux has no hook for a new buffer, but a control-mode client is told of each
# one with %paste-buffer-changed. This attaches one, read-only and ignoring
# size, and sends every new buffer that unbox changes to copy.sh, which writes
# the converted text to the clipboard after the original.
#
# Started by the session-created hook, and by dot_tmux.conf.tmpl when it is
# sourced into a running server. One runs per server.

unbox=$HOME/.local/bin/unbox
copy=$HOME/.config/tmux/copy.sh
[ -x "$unbox" ] && [ -x "$copy" ] || exit 0

socket=$(tmux display -p '#{socket_path}' 2>/dev/null) || exit 0
unset TMUX

# mkdir is atomic, so of the hook and the config load racing at server start,
# only one wins. A lock left by a killed watcher names a dead pid.
lock=$socket.unbox-watch
if ! mkdir "$lock" 2>/dev/null; then
    pid=$(cat "$lock/pid" 2>/dev/null)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        exit 0
    fi
    rm -rf "$lock"
    mkdir "$lock" 2>/dev/null || exit 0
fi
echo $$ >"$lock/pid"
trap 'rm -rf "$lock"' EXIT
trap 'exit 1' HUP INT TERM

handle() {
    last=
    while IFS= read -r line; do
        case $line in
            "%paste-buffer-changed "*) ;;
            *) continue ;;
        esac
        raw=$(tmux -S "$socket" show-buffer -b "${line#* }" 2>/dev/null) || continue
        case $raw in
            *│* | *┃* | *║*) ;;
            *) continue ;;
        esac
        out=$(printf '%s\n' "$raw" | "$unbox")
        # copy.sh's own buffer comes back here already converted, and Claude
        # sends each copy twice, so either check stops a second write.
        [ "$out" = "$raw" ] && continue
        [ "$out" = "$last" ] && continue
        last=$out
        printf '%s' "$out" | "$copy"
    done
}

# Control mode exits at the end of its input, so it reads from a FIFO this
# shell holds open on fd 3. When the watcher exits, the FIFO closes and tmux
# detaches. When tmux detaches first, because its session closed, it attaches
# again to any session that is left, for as long as this shell is alive: a
# FIFO at end of input would detach every new attach at once.
fifo=$lock/in
mkfifo "$fifo" || exit 1
{
    # $$ is this shell's pid, even in the subshell.
    while kill -0 "$$" 2>/dev/null && tmux -S "$socket" has-session 2>/dev/null; do
        tmux -S "$socket" -C attach -f no-output,ignore-size,read-only
        sleep 1
    done
} <"$fifo" 2>/dev/null | handle &
exec 3>"$fifo"
wait
