---
name: autonomous
description: Run a task end to end with nobody watching, for hours or overnight, until a check command proves it is done. Use when the user asks for a task to run autonomously, unattended, overnight, while they sleep or are away, or asks to resume or stop such a run. Not for a task that fits in one sitting.
argument-hint: "[task] | resume RUN | stop RUN | status"
hooks:
  Stop:
    - hooks:
        - type: command
          command: ~/.claude/skills/autonomous/scripts/autorun hook stop
  PreToolUse:
    - matcher: AskUserQuestion|EnterPlanMode|ExitPlanMode
      hooks:
        - type: command
          command: ~/.claude/skills/autonomous/scripts/autorun hook ask
  PermissionRequest:
    - hooks:
        - type: command
          command: ~/.claude/skills/autonomous/scripts/autorun hook permission
---

# Autonomous run

Request: $ARGUMENTS

You will work alone until the task is done. `autorun` below means `~/.claude/skills/autonomous/scripts/autorun`; `autorun COMMAND --help` lists the options. It holds the run's state, keeps the machine awake, and supervises long commands. While a run is active, its hooks refuse questions and permission prompts, and send you back to work if you end a turn early.

For `resume RUN`, run `autorun resume RUN --session ${CLAUDE_SESSION_ID}`, set the heartbeat again (step 5 of "Start"), and continue from "Work". For `stop RUN`, see "End". For `status`, run `autorun status`.

## Start

The user can leave at any moment, so get what you need from them first. Aim to ask within a minute.

1. Run `autorun init RUN --session ${CLAUDE_SESSION_ID}`, with a short name for the task. It prints warnings as well. Then read only what you need to find your questions: the request, the project's rules, and a quick look at the code or data the task names.
2. Ask every necessary question now, in one message, even if the user is leaving. A question is necessary if a wrong guess would waste the run, or if only the user can give the answer, such as access to a service, a budget, or leave to push. For anything else, choose, and record it as an assumption. Never ask for confirmation to start.
   - Write the questions as plain text, not with AskUserQuestion, which waits for ever if the user has gone. Number them, give the options letters, and mark the one you will take, so that "1a 2b" is a full answer.
   - In the same message, name any warning only the user can fix, such as mains power or the lid. If auto mode is off, ask them to turn it on with Shift+Tab, since every prompt will be denied.
   - Run `caffeinate -i sleep 600 || sleep 600` with `run_in_background`, which wakes you if no answer comes. Go on with step 3 while you wait, then end the turn. If it wakes you first, take the options you marked, record them as assumptions, and start. Treat an unanswered request for leave as a no. An answer that comes later still counts.
   - If nothing is necessary, skip the questions and the timer, and go on.
3. Read the rest: the tests, and the code the task touches. Fill in the `GOAL.md` that `init` made, and list the steps in `PROGRESS.md`.
4. Once you have the answers, or the timer has ended, choose the check: one command that fails now and exits 0 only when the goal is met. Test the result itself, such as a test suite, a reproduced number, or a file's content. A check that looks only for a file you write proves nothing. If no such command exists, write the check script first, outside the files the work will change. Then run `autorun start RUN --check CMD --hours H`, from the directory the check runs in.
5. Set the heartbeat with CronCreate, which wakes you if every other signal fails: cron `13,43 * * * *`, recurring, with the prompt "Heartbeat for autonomous run RUN. Run `autorun status RUN`; if it is running, act on what you see and go on, else delete this heartbeat."
6. Fix each `WARN` that `start` printed. Tell the user, in one message, the goal, the check, the deadline, and any warning only they can still fix. Then go on with the work in the same turn.

## Work

Take one step at a time from `PROGRESS.md`. Verify it with a command, commit it on the run's branch, and update `PROGRESS.md` before you take the next. Files survive compaction and crashes, and your memory does not, so write down the next step, each decision, and how to undo it. When this conversation has just been compacted or resumed, run `autorun status RUN` and read `GOAL.md` and `PROGRESS.md` before you do anything else.

**Choices.** If a choice can be undone, take the best option and log it under Decisions. If it cannot, write it under Parked with what it blocks, and do other work. The run gives you no new permission: never push, publish, deploy, spend money, send a message, or delete what you did not make, unless the user asked for that in the task. If a call is denied, do not reach the same end by another route.

**Long commands.** Run anything that can take over 2 minutes as a job:

```bash
autorun job RUN train --memory 8 --metric 'loss=(\S+)' --better min -- uv run train.py
autorun wait RUN train    # with run_in_background
```

- The job survives your shell and your session. `wait` returns when it ends, stalls, prints a NaN, or stops improving, and you are woken then. Do other work in the meantime, or end your turn.
- `--memory` is a limit in GB, and the job is stopped when it goes over. Estimate it from a small trial first. After an `oom`, change something that lowers memory, such as batch size or the number of workers, before you try again.
- Make the command print its progress, without a pager or a `tail`. Make it save checkpoints, and resume from them, if it runs for over an hour.
- Run a server with `--service`, so that nothing waits for it.
- Never stop a process that you did not start.

**When you are woken.** Read the event and the log before you act. A `stalled` or `quiet` job can be doing slow work, so look for evidence before you run `autorun kill`. On a `plateau`, compare the job with the baseline, and stop it if more time will not change the conclusion. At a heartbeat, ask whether the numbers have moved since the last one.

**Experiments.** Measure the baseline first, and keep the command and the budget the same for every trial. Record each trial, with failures, as `autorun result RUN --status keep|discard|crash|oom --metric V "what you tried"`. Read `results.tsv` before you choose the next, and do not repeat a failed idea. Revert what you do not keep.

**When you are stuck.** After 3 failures on one step, stop changing details. Write down the assumption that the attempts share, return to the last good commit, and try something that does not rest on it. If that fails too, park the step and take another. Never weaken a test, the check, or `GOAL.md` to make progress.

## End

1. When every step is done or parked, start one fresh subagent. Give it only the path to `GOAL.md` and the diff or the results, and ask it what is missing or wrong. Fix what it finds.
2. Write `REPORT.md` in the run's directory: the outcome first, then the evidence (each command and its result), what was not checked, decisions and how to undo them, and what is parked. Include what `denied.log` lists, if it exists.
3. Run `autorun finish RUN`. It runs the check, and ends the run only if the check passes.
4. If the check cannot pass, run `autorun stop RUN --reason REASON --why TEXT`. The reason is `deadline`, `plateau`, or `blocked`, and `blocked` means that no step is left that you can do. Use `user` only when the user asked you to stop.
5. Both commands let the machine sleep again. Delete the heartbeat with CronDelete, and give the user the outcome, what needs their decision, and the path to `REPORT.md`. Say plainly if the goal was not met.
