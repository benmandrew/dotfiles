/**
 * Gives Pi windows the tmux chips and bells Claude Code windows have.
 *
 * Those come from records keyed by pid that claude-pane-session, idle-notify.sh
 * and claude-tab-title read. Claude Code writes its own to
 * ~/.claude*\/sessions; this writes the same fields for Pi to
 * ~/.pi/agent/tmux/<pid>.json, which the scripts read as well.
 *
 * As in Claude Code, a session idle for a minute posts a notification and
 * flags its window. agent_settled is the end of a whole run, after any retry,
 * compaction or queued follow-up.
 */

import { spawn } from "node:child_process";
import { mkdirSync, readdirSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { basename, join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const HOME = homedir();
const DIR = join(HOME, ".pi", "agent", "tmux");
const RECORD = join(DIR, `${process.pid}.json`);
// Claude Code's idle_prompt notification fires after the same minute.
const IDLE_MS = 60_000;

function alive(pid: number): boolean {
	try {
		process.kill(pid, 0);
		return true;
	} catch (error) {
		return (error as NodeJS.ErrnoException).code === "EPERM";
	}
}

// A record left by a Pi that crashed would hand its pid's title and bell to
// whatever process the kernel gives that pid next.
function pruneDead(): void {
	for (const file of readdirSync(DIR)) {
		const pid = Number(file.replace(/\.json$/, ""));
		if (Number.isInteger(pid) && pid !== process.pid && !alive(pid)) {
			try {
				unlinkSync(join(DIR, file));
			} catch {}
		}
	}
}

// Detached, so a slow tmux never holds up the agent.
function run(script: string, input?: string, env?: Record<string, string>): void {
	try {
		const child = spawn(script, [], {
			detached: true,
			stdio: [input === undefined ? "ignore" : "pipe", "ignore", "ignore"],
			env: { ...process.env, ...env },
		});
		child.on("error", () => {});
		if (input !== undefined) child.stdin?.end(input);
		child.unref();
	} catch {}
}

const refresh = () => run(join(HOME, ".claude", "tmux-status-refresh.sh"));

export default function (pi: ExtensionAPI) {
	if (!process.env.TMUX) return;

	let sessionId = "";
	let name = "";
	let cwd = "";
	let status: "busy" | "idle" = "idle";
	// claude-pane-session turns an idle bar blue a minute after this.
	let updatedAt = Date.now();
	let idleTimer: NodeJS.Timeout | undefined;

	// Written beside the target and renamed over it, since the status line
	// reads it on every tick.
	function write(next: "busy" | "idle" = status): void {
		if (next !== status) updatedAt = Date.now();
		status = next;
		const record = { pid: process.pid, sessionId, name, cwd, status, statusUpdatedAt: updatedAt };
		try {
			mkdirSync(DIR, { recursive: true });
			const tmp = join(DIR, `.${process.pid}.tmp`);
			writeFileSync(tmp, JSON.stringify(record));
			renameSync(tmp, RECORD);
		} catch {}
		refresh();
	}

	function remove(): void {
		try {
			unlinkSync(RECORD);
		} catch {}
	}

	// The "-pi" suffix plays the part of the two characters Claude Code ends
	// its agent names with, so claude-tab-title renders "task:pi".
	function nameFor(sessionName: string | undefined): string {
		return sessionName || `${basename(cwd)}-pi`;
	}

	function cancelIdle(): void {
		if (idleTimer) clearTimeout(idleTimer);
		idleTimer = undefined;
	}

	pi.on("session_start", async (_event, ctx) => {
		sessionId = ctx.sessionManager.getSessionId();
		cwd = ctx.cwd;
		name = nameFor(ctx.sessionManager.getSessionName());
		try {
			mkdirSync(DIR, { recursive: true });
			pruneDead();
		} catch {}
		write("idle");
	});

	pi.on("session_info_changed", async (event) => {
		name = nameFor(event.name);
		write();
	});

	pi.on("agent_start", async () => {
		cancelIdle();
		write("busy");
	});

	pi.on("agent_settled", async () => {
		write("idle");
		cancelIdle();
		idleTimer = setTimeout(() => {
			idleTimer = undefined;
			run(
				join(HOME, ".claude", "idle-notify.sh"),
				JSON.stringify({ cwd, session_id: sessionId }),
				{ IDLE_NOTIFY_APP: "Pi" },
			);
		}, IDLE_MS);
		idleTimer.unref();
	});

	pi.on("session_shutdown", async () => {
		cancelIdle();
		remove();
		refresh();
	});

	process.once("exit", remove);
}
