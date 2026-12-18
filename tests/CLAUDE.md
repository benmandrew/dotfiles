# Tests of What `home/` Deploys

`make test-home` runs these with `unittest`, in the devShell, since they need chezmoi and jq. node comes from the machine, for the VS Code script, and a test that lacks a tool skips. `scripts/tests` holds the installer's tests, which need only a python3.

## `test_modify.py`

Each `modify_` script runs on random JSON objects, on input it cannot merge, and on an empty target. The *oracle* for an object is jq's `*` merge, computed in Python, with `whole` keys replaced outright, so a new key replaced whole in a script needs its entry in `SCRIPTS`. Input the script cannot merge must come back byte for byte, and a second run must change nothing. VS Code input carries comments and trailing commas, and a 2 MB file must strip in under 5 s, where the old regex took 17 s for 970 KB.

`FUZZ_SEED` fixes the random cases (default 1; `random` prints the seed it picks) and `FUZZ_RUNS` sets the count per script (default 40, about 11 s in all).

## `test_autorun.py`

Runs the `autonomous` skill's supervisor with `HOME` in a temporary directory, a stand-in `caffeinate` first on `PATH`, and `AUTORUN_TICK` at 0.1 s. One test uses the real `caffeinate` and reads `pmset`, so it skips off macOS. The tests start real detached processes, so `tearDown` kills every job and waits for the guard to exit.

## Awks

`support.awk_shims` puts each awk it finds first on `PATH` as `awk`: gawk, mawk, busybox, and one-true-awk under its packaged names. `TEST_AWKS` adds awks by path, for one whose binary is named `awk`, as nixpkgs' `onetrue-awk` is. Run each under `LC_ALL=C` and `C.UTF-8`, since gawk and one-true-awk's second edition count characters only in a UTF-8 locale, while the awk macOS ships and mawk always count bytes.

## Adding a regression test

Give the input that failed, with a comment naming what broke and what it cost, as `test_compact_status.py` and `test_git_wt.py` do. A test that runs a hook sets `CLAUDE_CONFIG_DIR` or `HOME` to a temporary directory, never the real one.
