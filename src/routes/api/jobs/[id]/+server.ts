import type { RequestHandler } from './$types';
import { z } from 'zod';
import { SESSION_COOKIE } from '#lib/server/cookies.js';
import {
	engine,
	engineStatus,
	isServiceAuthMismatch,
	sanitizeJobError,
	sanitizeJobResult
} from '#lib/server/engine.js';
import { currentSessionToken, withSessionToken } from '#lib/server/request-context.js';

type EngineJobRecord = {
	id?: unknown;
	kind?: unknown;
	status?: unknown;
	progress?: unknown;
	result?: unknown;
	error?: unknown;
	created_at?: unknown;
	started_at?: unknown;
	finished_at?: unknown;
	heartbeat_at?: unknown;
	lease_token?: unknown;
};

type PublicJobStatus = 'queued' | 'running' | 'complete' | 'failed';

const AUTH_REQUIRED_MESSAGE = 'Authentication required. Sign in again to continue.';
const INVALID_JOB_ID_MESSAGE = 'Invalid job ID.';
const NO_STORE_HEADERS = { 'cache-control': 'private, no-store' };

function readCookieFromHeader(cookieHeader: string | null | undefined, name: string): string {
	if (!cookieHeader) return '';
	for (const part of cookieHeader.split(';')) {
		const eqIndex = part.indexOf('=');
		if (eqIndex === -1) continue;
		const key = part.slice(0, eqIndex).trim();
		if (key !== name) continue;
		const rawValue = part.slice(eqIndex + 1).trim();
		try {
			return decodeURIComponent(rawValue).trim();
		} catch {
			return rawValue;
		}
	}
	return '';
}

function normalizeJobStatus(status: unknown, raw?: EngineJobRecord): PublicJobStatus {
	const normalized = typeof status === 'string' ? status.trim().toLowerCase() : '';
	if (normalized === 'queued' || normalized === 'running') {
		return normalized;
	}
	if (normalized === 'complete' || normalized === 'completed' || normalized === 'done') {
		return 'complete';
	}
	if (
		normalized === 'failed' ||
		normalized === 'error' ||
		normalized === 'cancelled' ||
		normalized === 'canceled' ||
		normalized === 'aborted'
	) {
		return 'failed';
	}
	if (typeof raw?.error === 'string' && raw.error.trim()) {
		return 'failed';
	}
	if (typeof raw?.finished_at === 'string' && raw.finished_at.trim()) {
		return 'complete';
	}
	return 'queued';
}

function normalizeJobProgress(progress: unknown, status: PublicJobStatus): number {
	if (status === 'complete') return 1;
	if (typeof progress === 'number' && Number.isFinite(progress)) {
		return Math.max(0, Math.min(1, progress));
	}
	return 0;
}

function optionalTimestamp(value: unknown): string | null {
	return typeof value === 'string' && value.trim() ? value : null;
}

export const GET: RequestHandler = async ({ params, cookies, request, locals }) => {
	const sessionCookie =
		cookies?.get?.(SESSION_COOKIE)?.trim() ||
		readCookieFromHeader(request?.headers?.get('cookie'), SESSION_COOKIE);
	if (!sessionCookie && !locals?.user) {
		return Response.json(
			{ detail: AUTH_REQUIRED_MESSAGE, message: AUTH_REQUIRED_MESSAGE },
			{ status: 401, headers: NO_STORE_HEADERS }
		);
	}

	const parsedId = z.uuid().safeParse(params?.id?.trim());
	if (!parsedId.success) {
		return Response.json(
			{ detail: INVALID_JOB_ID_MESSAGE, message: INVALID_JOB_ID_MESSAGE },
			{ status: 400, headers: NO_STORE_HEADERS }
		);
	}

	const jobId = parsedId.data;
	const fetchJob = () => engine<EngineJobRecord>(`/api/jobs/${encodeURIComponent(jobId)}`);

	try {
		const raw =
			sessionCookie && !currentSessionToken()
				? await withSessionToken(sessionCookie, fetchJob)
				: await fetchJob();
		const status = normalizeJobStatus(raw?.status, raw);
		return Response.json(
			{
				id: typeof raw?.id === 'string' && raw.id.trim() ? raw.id : jobId,
				kind: typeof raw?.kind === 'string' ? raw.kind : '',
				status,
				progress: normalizeJobProgress(raw?.progress, status),
				result: sanitizeJobResult(raw?.result),
				error: sanitizeJobError(raw?.error),
				created_at: optionalTimestamp(raw?.created_at),
				started_at: optionalTimestamp(raw?.started_at),
				finished_at: optionalTimestamp(raw?.finished_at)
			},
			{ headers: NO_STORE_HEADERS }
		);
	} catch (error) {
		const status = engineStatus(error);
		const detail = error instanceof Error ? error.message : 'Job status could not be loaded.';
		return Response.json(
			{
				detail,
				message: detail,
				...(isServiceAuthMismatch(error) ? { code: error.code } : {})
			},
			{ status, headers: NO_STORE_HEADERS }
		);
	}
};
