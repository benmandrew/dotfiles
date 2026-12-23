/**
 * Keeps the transcript to what the model decided, not what it ran: the shell
 * and search tools draw no output while collapsed, and the shell row is hidden
 * whole, the way Claude Code folds a batch into "Ran N commands".
 *
 * This replaces pi-tool-display. That package owned the same rows, but always
 * drew the shell command line itself and had no hidden bash mode, so it could
 * not give a quiet transcript. Its search half hid results while keeping the
 * call, which the overrides here keep, and its richer diff layout is the only
 * feature the built-in edit/write renderers do not already cover.
 *
 * Ctrl+O still expands a row. Each override keeps the built-in renderer for the
 * collapsed slot and delegates to it once `context.expanded` is true, so a
 * failed build is reachable, only not shown by default.
 *
 * renderShell "self" is what drops the shell row outright, rather than leaving
 * the blank line ToolExecutionComponent's leading Spacer would draw around an
 * empty box. The search tools keep their call line, as the built-in read tool
 * does, so the default shell stays and no framing moves.
 */

import {
	createBashToolDefinition,
	createFindToolDefinition,
	createGrepToolDefinition,
	createLsToolDefinition,
} from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Container } from "@earendil-works/pi-tui";

const STATUS_KEY = "command-count";

function label(count: number): string | undefined {
	if (count === 0) return undefined;
	return `${count} command${count === 1 ? "" : "s"} run`;
}

export default function (pi: ExtensionAPI) {
	let count = 0;

	const show = (ctx: ExtensionContext): void => {
		ctx.ui.setStatus(STATUS_KEY, label(count));
	};

	// A run is one user prompt and everything it sets off; the count is "so
	// far" within it and stays on screen after agent_settled, so the total is
	// readable once the work is done.
	pi.on("agent_start", (_event, ctx) => {
		count = 0;
		show(ctx);
	});

	pi.on("tool_execution_end", (event, ctx) => {
		if (event.toolName !== "bash") return;
		count += 1;
		show(ctx);
	});

	const cwd = process.cwd();

	// Keeps the built-in prompt and execution; only the two render slots change.
	const bash = createBashToolDefinition(cwd);
	pi.registerTool({
		...bash,
		renderShell: "self",
		renderCall: (args, theme, context) =>
			context.expanded
				? (bash.renderCall?.(args, theme, context) ?? new Container())
				: new Container(),
		renderResult: (result, options, theme, context) =>
			context.expanded
				? (bash.renderResult?.(result, options, theme, context) ?? new Container())
				: new Container(),
	});

	// The call line names what was searched or listed, so it stays; only the
	// output is dropped when collapsed.
	const grep = createGrepToolDefinition(cwd);
	pi.registerTool({
		...grep,
		renderResult: (result, options, theme, context) =>
			options.expanded
				? (grep.renderResult?.(result, options, theme, context) ?? new Container())
				: new Container(),
	});

	const find = createFindToolDefinition(cwd);
	pi.registerTool({
		...find,
		renderResult: (result, options, theme, context) =>
			options.expanded
				? (find.renderResult?.(result, options, theme, context) ?? new Container())
				: new Container(),
	});

	const ls = createLsToolDefinition(cwd);
	pi.registerTool({
		...ls,
		renderResult: (result, options, theme, context) =>
			options.expanded
				? (ls.renderResult?.(result, options, theme, context) ?? new Container())
				: new Container(),
	});
}
