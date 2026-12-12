/**
 * Paces NebulaONE requests to the deployment's token-rate limit, so a tool
 * loop slows down near the limit and seldom meets a 429.
 *
 * Azure meters a deployment as a token bucket. A request takes its estimated
 * cost when it starts, from the prompt alone: cached tokens count in full, and
 * max_output_tokens and streaming change nothing. The bucket refills at
 * x-ratelimit-limit-tokens per x-ratelimit-renewalperiod-tokens seconds, up to
 * that limit, and every response reports what is left in
 * x-ratelimit-remaining-tokens. This mirrors
 * the bucket from those headers. Before each request it estimates the cost from
 * the payload's length, at a rate per character learned from what earlier
 * requests took, and holds the request until the bucket has room; Pi awaits
 * before_provider_request handlers, so the sleep delays the send.
 *
 * Other sessions on the same deployment draw on the bucket too. Their use shows
 * up in the next response's header, and as noise in the learned rate, which the
 * clamp and the averaging keep small.
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const PROVIDER = "nebulaone";
const STATUS_KEY = "nebulaone-rate";
// A wait shorter than this is not worth a status line.
const QUIET_WAIT_MS = 500;

// Azure's values on the gpt-6-luna deployment, used until a response reports.
let limit = 250_000;
let periodMs = 60_000;

// The bucket held `tokens` at time `at`, in ms; it may be negative after a
// send, which the refill pays back.
let tokens = limit;
let at = Date.now();
// Set from a 429's retry-after, which overrides the estimate.
let blockedUntil = 0;

// Azure charged plain prose about 0.25 tokens a character, and Pi's payloads,
// JSON included, about 0.1. The rate is learned, starting from the higher
// figure so that a fresh session errs towards waiting.
let tokensPerChar = 0.25;

interface Pending {
	before: number;
	sentAt: number;
	chars: number;
}
let pending: Pending | undefined;

function level(now: number): number {
	return Math.min(limit, tokens + ((now - at) * limit) / periodMs);
}

function header(headers: Record<string, string>, name: string): number | undefined {
	const raw = headers[name];
	if (raw === undefined || raw.trim() === "") return undefined;
	const value = Number(raw);
	return Number.isFinite(value) ? value : undefined;
}

function sleep(ms: number, signal: AbortSignal | undefined): Promise<void> {
	return new Promise((resolve, reject) => {
		if (signal?.aborted) return reject(signal.reason);
		const onAbort = () => {
			clearTimeout(timer);
			reject(signal?.reason);
		};
		const timer = setTimeout(() => {
			signal?.removeEventListener("abort", onAbort);
			resolve();
		}, ms);
		signal?.addEventListener("abort", onAbort, { once: true });
	});
}

// What Azure charged the pending request: the bucket at admission less what it
// reported left. Admission falls somewhere before the headers arrived, so the
// refill counted here runs slightly high, which errs towards waiting.
function learn(p: Pending, remaining: number, now: number): void {
	const admitted = Math.min(limit, p.before + ((now - p.sentAt) * limit) / periodMs);
	const charged = admitted - remaining;
	if (p.chars <= 0 || charged <= 0) return;
	const observed = Math.min(1, Math.max(0.02, charged / p.chars));
	tokensPerChar = (tokensPerChar + observed) / 2;
}

export default function (pi: ExtensionAPI) {
	pi.on("before_provider_request", async (event, ctx) => {
		if (ctx.model?.provider !== PROVIDER) return;

		const chars = JSON.stringify(event.payload).length;
		// A request larger than the whole bucket waits only for a full one.
		const cost = Math.min(limit, tokensPerChar * chars);

		const now = Date.now();
		const waitMs = Math.max(blockedUntil - now, ((cost - level(now)) * periodMs) / limit);
		if (waitMs > 0) {
			if (waitMs > QUIET_WAIT_MS) {
				ctx.ui.setStatus(STATUS_KEY, `NebulaONE rate limit: waiting ${Math.ceil(waitMs / 1000)}s`);
			}
			try {
				await sleep(waitMs, ctx.signal);
			} catch {
				// Esc aborted the run, and with it the request this would send.
				return;
			} finally {
				ctx.ui.setStatus(STATUS_KEY, undefined);
			}
		}

		const sentAt = Date.now();
		const before = level(sentAt);
		tokens = before - cost;
		at = sentAt;
		pending = { before, sentAt, chars };
	});

	pi.on("after_provider_response", (event, ctx) => {
		if (ctx.model?.provider !== PROVIDER) return;
		const now = Date.now();
		const { headers } = event;

		const newLimit = header(headers, "x-ratelimit-limit-tokens");
		if (newLimit !== undefined && newLimit > 0) limit = newLimit;
		const period = header(headers, "x-ratelimit-renewalperiod-tokens");
		if (period !== undefined && period > 0) periodMs = period * 1000;
		const remaining = header(headers, "x-ratelimit-remaining-tokens");

		if (event.status === 429) {
			const retryMs =
				header(headers, "retry-after-ms") ??
				(header(headers, "retry-after") ?? 0) * 1000;
			blockedUntil = Math.max(blockedUntil, now + retryMs);
			tokens = remaining ?? 0;
			at = now;
			pending = undefined;
			return;
		}

		if (remaining === undefined) return;
		if (pending && event.status < 300) learn(pending, remaining, now);
		pending = undefined;
		tokens = remaining;
		at = now;
	});
}
