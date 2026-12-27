import {
	normalizeCatalogQuality,
	type CatalogAuditStatus,
	type CatalogQuality
} from '#lib/catalog-quality.js';

export const JOB_POLL_INTERVAL_MS = 1500;
export const JOB_MAX_CONSECUTIVE_POLL_ERRORS = 5;
export const JOB_MAX_CONCURRENT_POLLS = 4;
const MAX_FOLLOWUP_DEPTH = 4;
const MAX_BATCH_FOLLOWUP_DEPTH = 100;
const MAX_SETTLED_ID_HISTORY = 256;

const UUID_PATTERN =
	/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuidJobId(value: unknown): value is string {
	return typeof value === 'string' && UUID_PATTERN.test(value.trim());
}

function normalizeCandidateId(value: unknown): string | null {
	if (typeof value === 'string') {
		const trimmed = value.trim();
		return trimmed ? trimmed : null;
	}
	if (typeof value === 'number' && Number.isFinite(value)) {
		return String(value);
	}
	return null;
}

export function extractQueuedJobIds(payload: unknown): string[] {
	if (!payload || typeof payload !== 'object') return [];
	const record = payload as Record<string, unknown>;
	const collected: string[] = [];
	const add = (raw: unknown) => {
		const normalized = normalizeCandidateId(raw);
		if (normalized && !collected.includes(normalized)) {
			collected.push(normalized);
		}
	};

	add(record.job_id);
	const jobIds = record.job_ids;
	if (Array.isArray(jobIds)) {
		for (const entry of jobIds) add(entry);
	} else if (jobIds && typeof jobIds === 'object') {
		for (const entry of Object.values(jobIds as Record<string, unknown>)) {
			add(entry);
		}
	}
	return collected;
}

export function parseSourceJobKind(kind: string | null | undefined): number | null {
	if (!kind || !kind.startsWith('source:')) return null;
	const raw = kind.slice('source:'.length).trim();
	if (!/^[1-9]\d*$/.test(raw)) return null;
	const parsed = Number(raw);
	return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export type OverviewJobEntry = {
	id: string;
	kind: string;
};

export type OverviewJobSnapshot = {
	active: boolean;
	source_ids: number[];
	sync: boolean;
	score: boolean;
	job_ids: string[];
	entries: OverviewJobEntry[];
};

export const IDLE_OVERVIEW_JOBS: OverviewJobSnapshot = {
	active: false,
	source_ids: [],
	sync: false,
	score: false,
	job_ids: [],
	entries: []
};

export function normalizeOverviewJobs(raw: unknown): OverviewJobSnapshot {
	if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
		return {
			active: false,
			source_ids: [],
			sync: false,
			score: false,
			job_ids: [],
			entries: []
		};
	}
	const record = raw as Record<string, unknown>;
	const sourceIds: number[] = [];
	if (Array.isArray(record.source_ids)) {
		for (const item of record.source_ids) {
			if (typeof item === 'number' && Number.isSafeInteger(item) && item > 0 && !sourceIds.includes(item)) {
				sourceIds.push(item);
			}
		}
	}
	const entries: OverviewJobEntry[] = [];
	const seenIds = new Set<string>();
	if (Array.isArray(record.entries)) {
		for (const item of record.entries) {
			if (!item || typeof item !== 'object' || Array.isArray(item)) continue;
			const entryRecord = item as Record<string, unknown>;
			const id = normalizeCandidateId(entryRecord.id);
			if (!id || !isUuidJobId(id) || seenIds.has(id)) continue;
			seenIds.add(id);
			const kind = typeof entryRecord.kind === 'string' ? entryRecord.kind.trim() : '';
			entries.push({ id, kind });
			const parsedSource = parseSourceJobKind(kind);
			if (parsedSource !== null && !sourceIds.includes(parsedSource)) {
				sourceIds.push(parsedSource);
			}
		}
	}
	const jobIds: string[] = entries.map((entry) => entry.id);
	if (Array.isArray(record.job_ids)) {
		for (const rawId of record.job_ids) {
			const id = normalizeCandidateId(rawId);
			if (id && isUuidJobId(id) && !seenIds.has(id)) {
				seenIds.add(id);
				jobIds.push(id);
			}
		}
	}
	const sync = Boolean(record.sync) || entries.some((entry) => entry.kind === 'sync');
	const score =
		Boolean(record.score) ||
		entries.some(
			(entry) =>
				entry.kind === 'score' ||
				entry.kind === 'rebuild_embeddings' ||
				entry.kind === 'candidate_quality' ||
				entry.kind === 'candidate_quality_recovery'
		);
	const active =
		Boolean(record.active) || jobIds.length > 0 || sourceIds.length > 0 || sync || score;
	return {
		active,
		source_ids: sourceIds,
		sync,
		score,
		job_ids: jobIds,
		entries
	};
}

export type NormalizedPolledJobStatus = 'queued' | 'running' | 'complete' | 'failed';

export function normalizePolledJobStatus(payload: {
	status?: unknown;
	error?: unknown;
	finished_at?: unknown;
}): NormalizedPolledJobStatus {
	const raw = typeof payload.status === 'string' ? payload.status.trim().toLowerCase() : '';
	if (raw === 'queued' || raw === 'running') return raw;
	if (raw === 'complete' || raw === 'completed' || raw === 'done') return 'complete';
	if (
		raw === 'failed' ||
		raw === 'error' ||
		raw === 'cancelled' ||
		raw === 'canceled' ||
		raw === 'aborted'
	) {
		return 'failed';
	}
	if (typeof payload.error === 'string' && payload.error.trim()) {
		return 'failed';
	}
	if (typeof payload.finished_at === 'string' && payload.finished_at.trim()) {
		return 'complete';
	}
	return 'queued';
}

export type JobTrackerSnapshot = {
	activeCount: number;
	pendingNoticeCount: number;
	syncRunning: boolean;
	rebuildEmbeddingsRunning: boolean;
	catalogAuditRunning: boolean;
	digestRunning: boolean;
	scanningActive: boolean;
	scoringActive: boolean;
	syncScanningSources: boolean;
	scanningSourceIds: Set<number>;
	pendingActionKeys: Set<string>;
};

export function createEmptyJobTrackerSnapshot(): JobTrackerSnapshot {
	return {
		activeCount: 0,
		pendingNoticeCount: 0,
		syncRunning: false,
		rebuildEmbeddingsRunning: false,
		catalogAuditRunning: false,
		digestRunning: false,
		scanningActive: false,
		scoringActive: false,
		syncScanningSources: false,
		scanningSourceIds: new Set(),
		pendingActionKeys: new Set()
	};
}

export type TrackJobInput = {
	jobIds: readonly string[];
	actionKey: string;
	kindHint?: string;
	sourceId?: number | null;
	announceCompletion?: boolean;
	trackedSeq?: number;
	skipIfSettled?: boolean;
};

export type SettledJobRecord = {
	id: string;
	kind: string;
	actionKey: string;
	sourceId: number | null;
	announceCompletion: boolean;
	trackedSeq?: number;
	chainedFollowup?: boolean;
	result: Record<string, unknown> | null;
	error: string | null;
};

type TrackedJobEntry = {
	id: string;
	actionKey: string;
	kind: string;
	sourceId: number | null;
	announceCompletion: boolean;
	trackedSeq: number;
	followupDepth: number;
	batchDepth: number;
	consecutivePollErrors: number;
	inFlight: boolean;
	abortController: AbortController | null;
};

type PolledJobPayload = {
	id?: unknown;
	kind?: unknown;
	status?: unknown;
	progress?: unknown;
	result?: unknown;
	error?: unknown;
	finished_at?: unknown;
	detail?: unknown;
	message?: unknown;
};

function parseResultObject(rawResult: unknown): Record<string, unknown> | null {
	if (!rawResult) return null;
	if (typeof rawResult === 'string') {
		try {
			const parsed = JSON.parse(rawResult) as unknown;
			return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
				? (parsed as Record<string, unknown>)
				: null;
		} catch {
			return null;
		}
	}
	if (typeof rawResult === 'object' && !Array.isArray(rawResult)) {
		return rawResult as Record<string, unknown>;
	}
	return null;
}

function extractEmbeddedResultFailure(result: Record<string, unknown> | null): string | null {
	if (!result) return null;
	const channels = Array.isArray(result.channels) ? result.channels : [];
	const failedChannels = channels.filter(
		(entry): entry is { channel?: unknown; status?: unknown; error?: unknown } =>
			Boolean(entry && typeof entry === 'object' && (entry as { status?: unknown }).status === 'failed')
	);
	if (failedChannels.length) {
		return failedChannels
			.map((entry) => {
				const label =
					entry.channel === 'discord'
						? 'Discord'
						: entry.channel === 'email'
							? 'Email'
							: String(entry.channel || 'Channel');
				const detail = typeof entry.error === 'string' && entry.error.trim() ? entry.error.trim() : '';
				return detail ? `${label}: ${detail}` : `${label} delivery failed.`;
			})
			.join(' ');
	}
	const deliveries = Array.isArray(result.deliveries) ? result.deliveries : [];
	const failedDelivery = deliveries.find(
		(entry): entry is { status?: unknown; error?: unknown } =>
			Boolean(
				entry &&
					typeof entry === 'object' &&
					(entry as { status?: unknown }).status === 'failed' &&
					typeof (entry as { error?: unknown }).error === 'string' &&
					(entry as { error: string }).error.trim()
			)
	);
	if (result.status === 'failed') {
		if (typeof result.error === 'string' && result.error.trim()) {
			return result.error.trim();
		}
		if (failedDelivery?.error) {
			return String(failedDelivery.error).trim();
		}
		if (result.reason === 'retry_limit_reached') {
			return 'Digest delivery reached the automatic retry limit.';
		}
		return 'The background action could not be completed.';
	}
	return null;
}

export function formatCompletedJobNotice(job: SettledJobRecord): string | null {
	if (!job.announceCompletion) return null;
	const kind = job.kind;
	const result = job.result;
	const hasChainedFollowup =
		job.chainedFollowup ??
		(isUuidJobId(result?.followup_job_id) && result.followup_job_id.trim() !== job.id);

	if (kind === 'sync' || job.actionKey === 'sync') {
		if (hasChainedFollowup) return null;
		const errors = Array.isArray(result?.errors) ? result.errors : [];
		if (errors.length > 0) {
			return `Sources refreshed with ${errors.length} source${errors.length === 1 ? '' : 's'} needing attention.`;
		}
		return 'Sources scanned and recommendations refreshed.';
	}
	if (kind === 'rebuild_embeddings' || job.actionKey === 'rebuild-embeddings') {
		if (result?.skipped || hasChainedFollowup) return null;
		return 'Embeddings rebuilt and recommendations refreshed.';
	}
	if (job.actionKey === 'csv-import' || job.actionKey === 'goodreads-csv') {
		return 'Recommendations refreshed.';
	}
	if (kind.startsWith('digest:test:') || job.actionKey.startsWith('digest-test-')) {
		const channel = kind.startsWith('digest:test:')
			? kind.slice('digest:test:'.length)
			: job.actionKey.slice('digest-test-'.length);
		const label =
			channel === 'discord' ? 'Discord' : channel === 'webhook' ? 'Webhook' : 'Email';
		return `${label} test sent.`;
	}
	if (kind === 'digest:manual' || kind === 'digest:force' || job.actionKey === 'digest-run') {
		if (result?.status === 'skipped') {
			if (result.reason === 'no_new_recommendations') {
				return 'Digest skipped: no new recommendations matched your minimum score. Your weekly schedule stays armed.';
			}
			if (result.reason === 'already_delivered') {
				return result.period
					? `Digest skipped: ${String(result.period)} was already delivered.`
					: 'Digest skipped: this period was already delivered.';
			}
			if (result.reason === 'no_channels') {
				return 'Digest skipped: enable and save at least one delivery channel first.';
			}
			return 'Digest skipped.';
		}
		const count = typeof result?.items === 'number' ? result.items : null;
		return count !== null
			? `Digest sent with ${count} book${count === 1 ? '' : 's'}.`
			: 'Digest sent.';
	}
	if (kind.startsWith('notification_retry:') || job.actionKey.startsWith('digest-retry')) {
		if (result?.duplicate) return 'Digest delivery was already sent.';
		return 'Digest delivery sent.';
	}
	if (
		kind === 'candidate_quality' ||
		kind === 'candidate_quality_recovery' ||
		job.actionKey.startsWith('catalog-audit-')
	) {
		if (result?.skipped || Boolean(result?.followup_deferred)) {
			return null;
		}
		const remaining = typeof result?.remaining === 'number' ? result.remaining : null;
		if ((remaining !== null && remaining > 0) || hasChainedFollowup) return null;
		return 'Catalog audit complete and recommendations queued for refresh.';
	}
	return null;
}

export function formatFailedJobNotice(job: SettledJobRecord): string {
	const cleaned = job.error?.trim();
	if (cleaned) return cleaned;
	if (
		job.kind === 'sync' ||
		job.actionKey === 'sync' ||
		job.actionKey === 'csv-import' ||
		job.actionKey === 'goodreads-csv'
	) {
		return 'Recommendation refresh failed.';
	}
	if (job.kind === 'rebuild_embeddings' || job.actionKey === 'rebuild-embeddings') {
		return 'Embedding rebuild failed.';
	}
	if (job.kind.startsWith('source:') || job.sourceId !== null) {
		return 'Source scan failed.';
	}
	if (
		job.kind === 'candidate_quality' ||
		job.kind === 'candidate_quality_recovery' ||
		job.actionKey.startsWith('catalog-audit-')
	) {
		return 'Catalog audit failed.';
	}
	if (
		job.kind.startsWith('digest:') ||
		job.kind.startsWith('notification_retry:') ||
		job.actionKey.startsWith('digest-')
	) {
		return 'Digest could not be delivered.';
	}
	return 'A background update could not be completed.';
}

function isScoreActionKey(actionKey: string): boolean {
	return (
		actionKey === 'csv-import' ||
		actionKey === 'goodreads-csv' ||
		actionKey === 'paste-source' ||
		actionKey === 'history-rating' ||
		actionKey === 'history-date' ||
		actionKey === 'history-delete' ||
		actionKey === 'llm-rerank' ||
		actionKey === 'toggle-default' ||
		actionKey.startsWith('read-') ||
		actionKey.startsWith('shortlist-read-')
	);
}

function inferKindFromInput(input: Omit<TrackJobInput, 'jobIds'>): string {
	if (input.kindHint) return input.kindHint;
	if (input.actionKey === 'sync' || input.actionKey === 'opml-import') return 'sync';
	if (input.actionKey === 'rebuild-embeddings' || input.actionKey === 'embeddings') {
		return 'rebuild_embeddings';
	}
	if (input.actionKey.startsWith('catalog-audit-')) return 'candidate_quality';
	if (input.actionKey === 'digest-run') return 'digest:manual';
	if (input.actionKey.startsWith('digest-test-')) {
		return `digest:test:${input.actionKey.slice('digest-test-'.length)}`;
	}
	if (input.actionKey.startsWith('digest-retry')) return 'notification_retry:pending';
	if (isScoreActionKey(input.actionKey)) {
		return 'score';
	}
	if (input.actionKey === 'goodreads-rss') return 'goodreads_rss';
	if (input.sourceId != null) return `source:${input.sourceId}`;
	return '';
}

export type SettledJobBatch = {
	completed: SettledJobRecord[];
	failed: SettledJobRecord[];
	dropped: SettledJobRecord[];
};

export type CreateJobTrackerOptions = {
	fetchImpl?: typeof fetch;
	getHeaders?: () => Record<string, string>;
	pollIntervalMs?: number;
	enabled?: () => boolean;
	onStateChange?: (snapshot: JobTrackerSnapshot) => void;
	onSettled?: (batch: SettledJobBatch) => void | Promise<void>;
	onCompletionNotice?: (message: string, job: SettledJobRecord) => void;
	onFailureNotice?: (message: string, job: SettledJobRecord) => void;
	onPendingCleared?: () => void;
};

async function forEachWithConcurrency<T>(
	values: readonly T[],
	limit: number,
	shouldContinue: () => boolean,
	task: (value: T) => Promise<void>
): Promise<void> {
	let nextIndex = 0;
	const workerCount = Math.min(limit, values.length);
	await Promise.all(
		Array.from({ length: workerCount }, async () => {
			while (shouldContinue() && nextIndex < values.length) {
				const value = values[nextIndex++] as T;
				await task(value);
			}
		})
	);
}

export function createJobTracker(options: CreateJobTrackerOptions = {}) {
	const pollIntervalMs = options.pollIntervalMs ?? JOB_POLL_INTERVAL_MS;
	const jobs = new Map<string, TrackedJobEntry>();
	const settledIds = new Set<string>();
	let timer: ReturnType<typeof setInterval> | null = null;
	let generation = 0;
	let destroyed = false;
	let pollInFlight = false;

	function rememberSettledId(id: string) {
		settledIds.add(id);
		if (settledIds.size > MAX_SETTLED_ID_HISTORY) {
			const oldest = settledIds.values().next().value;
			if (oldest !== undefined) {
				settledIds.delete(oldest);
			}
		}
	}

	function computeSnapshot(): JobTrackerSnapshot {
		let pendingNoticeCount = 0;
		let syncRunning = false;
		let rebuildEmbeddingsRunning = false;
		let catalogAuditRunning = false;
		let digestRunning = false;
		let scanningActive = false;
		let scoringActive = false;
		const scanningSourceIds = new Set<number>();
		const pendingActionKeys = new Set<string>();

		for (const entry of jobs.values()) {
			if (entry.announceCompletion) {
				pendingNoticeCount += 1;
				if (entry.actionKey) {
					pendingActionKeys.add(entry.actionKey);
				}
			}
			if (entry.kind === 'sync' || (!entry.kind && entry.actionKey === 'sync')) {
				syncRunning = true;
				scanningActive = true;
			} else if (entry.kind === 'sync_due') {
				scanningActive = true;
			}
			if (
				entry.kind === 'rebuild_embeddings' ||
				(!entry.kind && entry.actionKey === 'rebuild-embeddings')
			) {
				rebuildEmbeddingsRunning = true;
				scoringActive = true;
			}
			if (
				entry.kind === 'candidate_quality' ||
				entry.kind === 'candidate_quality_recovery' ||
				(!entry.kind && entry.actionKey.startsWith('catalog-audit-'))
			) {
				catalogAuditRunning = true;
				scoringActive = true;
			}
			if (
				entry.kind === 'digest' ||
				entry.kind.startsWith('digest:') ||
				entry.kind.startsWith('notification_retry:') ||
				(!entry.kind &&
					(entry.actionKey === 'digest-run' ||
						entry.actionKey.startsWith('digest-test-') ||
						entry.actionKey.startsWith('digest-retry')))
			) {
				digestRunning = true;
			}
			if (
				entry.kind === 'score' ||
				entry.kind === 'metadata' ||
				entry.kind === 'goodreads_rss' ||
				entry.kind.startsWith('association:') ||
				(!entry.kind && isScoreActionKey(entry.actionKey))
			) {
				scoringActive = true;
			}
			const sourceId =
				parseSourceJobKind(entry.kind) ??
				(!entry.kind || entry.kind.startsWith('source:') ? entry.sourceId : null);
			if (sourceId !== null) {
				scanningSourceIds.add(sourceId);
				scanningActive = true;
			}
		}

		return {
			activeCount: jobs.size,
			pendingNoticeCount,
			syncRunning,
			rebuildEmbeddingsRunning,
			catalogAuditRunning,
			digestRunning,
			scanningActive,
			scoringActive,
			syncScanningSources: syncRunning,
			scanningSourceIds,
			pendingActionKeys
		};
	}

	function emitState() {
		options.onStateChange?.(computeSnapshot());
	}

	function stopTimer() {
		if (timer !== null) {
			clearInterval(timer);
			timer = null;
		}
	}

	function abortAllInFlight() {
		for (const entry of jobs.values()) {
			entry.abortController?.abort();
			entry.abortController = null;
			entry.inFlight = false;
		}
	}

	function ensureTimer() {
		if (destroyed || jobs.size === 0 || timer !== null) return;
		if (options.enabled && !options.enabled()) return;
		timer = setInterval(() => {
			void pollNow();
		}, pollIntervalMs);
	}

	function registerSingleJob(
		rawId: string,
		input: Omit<TrackJobInput, 'jobIds'>,
		followupDepth = 0,
		batchDepth = 0
	): boolean {
		const trimmed = rawId.trim();
		if (!isUuidJobId(trimmed)) return false;
		if ((followupDepth > 0 || batchDepth > 0 || input.skipIfSettled) && settledIds.has(trimmed)) {
			return false;
		}
		if (followupDepth === 0 && batchDepth === 0 && !input.skipIfSettled) {
			settledIds.delete(trimmed);
		}
		const incomingSeq = input.trackedSeq ?? 0;
		const existing = jobs.get(trimmed);
		if (existing) {
			const hadGenericActionKey =
				existing.actionKey === '' ||
				existing.actionKey === 'passive' ||
				existing.actionKey === 'form';
			if (input.announceCompletion) existing.announceCompletion = true;
			if (incomingSeq > existing.trackedSeq) existing.trackedSeq = incomingSeq;
			if (followupDepth > existing.followupDepth) existing.followupDepth = followupDepth;
			if (
				input.actionKey &&
				input.actionKey !== 'passive' &&
				input.actionKey !== 'form' &&
				(hadGenericActionKey ||
					input.actionKey === 'sync' ||
					input.actionKey === 'rebuild-embeddings' ||
					input.actionKey === 'csv-import' ||
					input.actionKey === 'goodreads-csv')
			) {
				existing.actionKey = input.actionKey;
			}
			if (input.kindHint && (!existing.kind || hadGenericActionKey || input.kindHint === 'score')) {
				existing.kind = input.kindHint;
				if (input.kindHint === 'score') {
					existing.sourceId = null;
				}
			} else if (!existing.kind) {
				const reInferred = inferKindFromInput({
					...input,
					actionKey: existing.actionKey
				});
				if (reInferred) {
					existing.kind = reInferred;
				}
			}
			if (input.sourceId != null && existing.sourceId === null && existing.kind !== 'score') {
				existing.sourceId = input.sourceId;
			}
			return false;
		}

		const inferredKind = inferKindFromInput(input);

		jobs.set(trimmed, {
			id: trimmed,
			actionKey: input.actionKey,
			kind: inferredKind,
			sourceId: input.sourceId ?? parseSourceJobKind(inferredKind),
			announceCompletion: Boolean(input.announceCompletion),
			trackedSeq: incomingSeq,
			followupDepth,
			batchDepth,
			consecutivePollErrors: 0,
			inFlight: false,
			abortController: null
		});
		return true;
	}

	function toSettledRecord(
		entry: TrackedJobEntry,
		result: Record<string, unknown> | null,
		error: string | null
	): SettledJobRecord {
		return {
			id: entry.id,
			kind: entry.kind,
			actionKey: entry.actionKey,
			sourceId: entry.sourceId,
			announceCompletion: entry.announceCompletion,
			trackedSeq: entry.trackedSeq,
			result,
			error
		};
	}

	async function pollNow(): Promise<void> {
		if (pollInFlight) return;
		pollInFlight = true;
		try {
			await pollNowInternal();
		} finally {
			pollInFlight = false;
		}
	}

	async function pollNowInternal(): Promise<void> {
		if (destroyed) return;
		if (jobs.size === 0) {
			stopTimer();
			return;
		}
		const fetchFn = options.fetchImpl ?? (typeof fetch !== 'undefined' ? fetch : undefined);
		if (!fetchFn) return;

		const entries = [...jobs.values()].filter((entry) => !entry.inFlight);
		if (!entries.length) return;

		const pollGeneration = generation;
		const completed: SettledJobRecord[] = [];
		const failed: SettledJobRecord[] = [];
		const dropped: SettledJobRecord[] = [];
		let stateChanged = false;
		const headers = options.getHeaders?.() ?? {};

		await forEachWithConcurrency(
			entries,
			JOB_MAX_CONCURRENT_POLLS,
			() => !destroyed && pollGeneration === generation,
			async (entry) => {
				const controller = new AbortController();
				entry.inFlight = true;
				entry.abortController = controller;
				try {
					const response = await fetchFn(`/api/jobs/${encodeURIComponent(entry.id)}`, {
						method: 'GET',
						headers,
						signal: controller.signal
					});
					const payload = ((await response.json().catch(() => ({}))) ?? {}) as PolledJobPayload;

					if (
						destroyed ||
						pollGeneration !== generation ||
						controller.signal.aborted ||
						jobs.get(entry.id) !== entry
					) {
						return;
					}

					if (!response.ok) {
						if (
							response.status === 404 ||
							response.status === 400 ||
							response.status === 401 ||
							response.status === 409
						) {
							jobs.delete(entry.id);
							rememberSettledId(entry.id);
							stateChanged = true;
							dropped.push(toSettledRecord(entry, null, null));
							return;
						}
						entry.consecutivePollErrors += 1;
						if (entry.consecutivePollErrors >= JOB_MAX_CONSECUTIVE_POLL_ERRORS) {
							jobs.delete(entry.id);
							rememberSettledId(entry.id);
							stateChanged = true;
							const errDetail =
								typeof payload.message === 'string' && payload.message.trim()
									? payload.message.trim()
									: typeof payload.detail === 'string' && payload.detail.trim()
										? payload.detail.trim()
										: 'Job status could not be verified.';
							failed.push(toSettledRecord(entry, null, errDetail));
						}
						return;
					}

					entry.consecutivePollErrors = 0;
					if (typeof payload.kind === 'string' && payload.kind) {
						if (entry.kind !== payload.kind) {
							entry.kind = payload.kind;
							stateChanged = true;
						}
						const parsedSource = parseSourceJobKind(payload.kind);
						if (parsedSource !== null && entry.sourceId !== parsedSource) {
							entry.sourceId = parsedSource;
							stateChanged = true;
						}
					}

					const status = normalizePolledJobStatus(payload);
					if (status !== 'complete' && status !== 'failed') {
						return;
					}

					jobs.delete(entry.id);
					rememberSettledId(entry.id);
					stateChanged = true;

					const result = parseResultObject(payload.result);
					const directError =
						typeof payload.error === 'string' && payload.error.trim()
							? payload.error.trim()
							: null;
					const embeddedFailure = status === 'complete' ? extractEmbeddedResultFailure(result) : null;
					const settled = toSettledRecord(entry, result, directError ?? embeddedFailure);

					if (status === 'failed' || embeddedFailure) {
						failed.push(settled);
						return;
					}

					completed.push(settled);

					let chainedFollowup = false;
					if (result) {
						const rawBatchFollowup = result.followup_job_id;
						if (
							isUuidJobId(rawBatchFollowup) &&
							rawBatchFollowup.trim() !== entry.id &&
							entry.batchDepth < MAX_BATCH_FOLLOWUP_DEPTH
						) {
							const followupId = rawBatchFollowup.trim();
							const wasAdded = registerSingleJob(
								followupId,
								{
									actionKey: entry.actionKey,
									kindHint: entry.kind || undefined,
									sourceId: entry.sourceId,
									announceCompletion: entry.announceCompletion,
									trackedSeq: entry.trackedSeq
								},
								entry.followupDepth,
								entry.batchDepth + 1
							);
							chainedFollowup = wasAdded || jobs.has(followupId);
						}

						if (entry.followupDepth < MAX_FOLLOWUP_DEPTH) {
							for (const followupKey of [
								'quality_job_id',
								'metadata_job_id',
								'score_job_id',
								'job_id'
							] as const) {
								const followupId = result[followupKey];
								if (isUuidJobId(followupId) && followupId.trim() !== entry.id) {
									const kindHint =
										followupKey === 'quality_job_id'
											? 'candidate_quality_recovery'
											: followupKey === 'metadata_job_id'
												? 'metadata'
												: followupKey === 'score_job_id' || entry.kind === 'goodreads_rss'
													? 'score'
													: undefined;
									registerSingleJob(
										followupId,
										{
											actionKey: entry.actionKey,
											kindHint,
											sourceId: null,
											announceCompletion: false,
											trackedSeq: entry.trackedSeq
										},
										entry.followupDepth + 1,
										0
									);
								}
							}
						}
					}
					settled.chainedFollowup = chainedFollowup;
				} catch {
					if (
						destroyed ||
						pollGeneration !== generation ||
						controller.signal.aborted ||
						jobs.get(entry.id) !== entry
					) {
						return;
					}
					entry.consecutivePollErrors += 1;
					if (entry.consecutivePollErrors >= JOB_MAX_CONSECUTIVE_POLL_ERRORS) {
						jobs.delete(entry.id);
						rememberSettledId(entry.id);
						stateChanged = true;
						failed.push(
							toSettledRecord(entry, null, "Bookward's recommendation engine is unavailable.")
						);
					}
				} finally {
					if (entry.abortController === controller) {
						entry.abortController = null;
					}
					entry.inFlight = false;
				}
			}
		);

		if (destroyed || pollGeneration !== generation) return;
		if (jobs.size === 0) {
			stopTimer();
		} else {
			ensureTimer();
		}

		const nextSnapshot = computeSnapshot();
		if (stateChanged) {
			options.onStateChange?.(nextSnapshot);
		}

		if (completed.length > 0 || failed.length > 0 || dropped.length > 0) {
			await options.onSettled?.({ completed, failed, dropped });
			if (destroyed || pollGeneration !== generation) return;

			let emittedNotice = false;
			for (const job of completed) {
				const notice = formatCompletedJobNotice(job);
				if (notice) {
					emittedNotice = true;
					options.onCompletionNotice?.(notice, job);
				}
			}
			for (const job of failed) {
				emittedNotice = true;
				options.onFailureNotice?.(formatFailedJobNotice(job), job);
			}

			const settledPendingNotice = [...completed, ...failed, ...dropped].some(
				(job) => job.announceCompletion
			);
			if (!emittedNotice && settledPendingNotice && computeSnapshot().pendingNoticeCount === 0) {
				options.onPendingCleared?.();
			}
		}
	}

	return {
		getState: computeSnapshot,
		hasJob(rawId: string): boolean {
			return jobs.has(rawId.trim());
		},
		hasSettled(rawId: string): boolean {
			return settledIds.has(rawId.trim());
		},
		track(input: TrackJobInput): number {
			if (destroyed) return 0;
			let added = 0;
			let mutated = false;
			for (const rawId of input.jobIds) {
				const before = jobs.has(rawId.trim());
				const wasAdded = registerSingleJob(rawId, input);
				if (wasAdded) {
					added += 1;
					mutated = true;
				} else if (before) {
					mutated = true;
				}
			}
			if (mutated) {
				emitState();
				ensureTimer();
			}
			return added;
		},
		pollNow,
		reset() {
			const hadJobs = jobs.size > 0;
			generation += 1;
			stopTimer();
			abortAllInFlight();
			jobs.clear();
			settledIds.clear();
			if (hadJobs) {
				emitState();
			}
		},
		destroy() {
			destroyed = true;
			generation += 1;
			stopTimer();
			abortAllInFlight();
			jobs.clear();
			settledIds.clear();
		}
	};
}

export type ActionJobView = 'discover' | 'saved' | 'decisions' | 'sources' | 'settings';

export type SettledSourceRecord = Record<string, unknown> & {
	id: number;
	name: string;
	label: string;
	url: string;
	enabled: number;
	kind: string;
	is_default: number;
	is_custom: boolean;
	lifecycle: 'permanent' | 'one_time';
};

export type SettledJobDelta = {
	sourceUpsert?: SettledSourceRecord;
	sourcePatch?: Record<string, unknown> & { id: number };
	profile?: { digest: Record<string, unknown> };
	catalogQuality?: CatalogQuality;
	catalogAuditPatch?: Partial<CatalogAuditStatus>;
};

export type ScoreMutationFence = {
	seq: number;
	finish: () => void;
};

function toSettledSourceRecord(raw: unknown): SettledSourceRecord | null {
	if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
	const item = raw as Record<string, unknown>;
	if (
		typeof item.id !== 'number' ||
		!Number.isSafeInteger(item.id) ||
		item.id <= 0 ||
		typeof item.name !== 'string' ||
		typeof item.url !== 'string'
	) {
		return null;
	}
	const isDefault = typeof item.is_default === 'number' ? item.is_default : 0;
	if (isDefault) return null;
	const kind = typeof item.kind === 'string' ? item.kind : 'web';
	const lifecycle = item.lifecycle === 'one_time' ? 'one_time' : 'permanent';
	const rawFilters =
		item.filters && typeof item.filters === 'object' && !Array.isArray(item.filters)
			? (item.filters as Record<string, unknown>)
			: null;
	const includeGenres = Array.isArray(rawFilters?.include_genres)
		? rawFilters.include_genres.filter((g): g is string => typeof g === 'string')
		: [];
	const excludeGenres = Array.isArray(rawFilters?.exclude_genres)
		? rawFilters.exclude_genres.filter((g): g is string => typeof g === 'string')
		: [];
	return {
		...item,
		id: item.id,
		name: item.name,
		label: typeof item.label === 'string' && item.label ? item.label : item.name,
		url: item.url,
		enabled: typeof item.enabled === 'number' ? item.enabled : item.enabled ? 1 : 0,
		kind,
		is_default: isDefault,
		is_custom: typeof item.is_custom === 'boolean' ? item.is_custom : kind === 'web',
		lifecycle,
		filters: {
			include_genres: includeGenres,
			exclude_genres: excludeGenres
		}
	};
}

function isPaginationResetAction(actionKey: string, kind: string): boolean {
	return (
		kind === 'sync' ||
		kind === 'rebuild_embeddings' ||
		kind === 'goodreads_rss' ||
		actionKey === 'sync' ||
		actionKey === 'rebuild-embeddings' ||
		actionKey === 'embeddings' ||
		actionKey === 'opml-import' ||
		actionKey === 'csv-import' ||
		actionKey === 'goodreads-csv' ||
		actionKey === 'goodreads-rss' ||
		actionKey === 'history-rating' ||
		actionKey === 'history-date' ||
		actionKey === 'history-delete' ||
		actionKey.startsWith('read-') ||
		actionKey.startsWith('shortlist-read-')
	);
}

function didSourceJobChangeCandidates(result: Record<string, unknown> | null): boolean {
	if (!result) return true;
	if (result.skipped) return false;
	if ('collected' in result) {
		const collected = typeof result.collected === 'number' ? result.collected : 0;
		const quality =
			result.quality && typeof result.quality === 'object' && !Array.isArray(result.quality)
				? (result.quality as Record<string, unknown>)
				: null;
		const statusChanged = typeof quality?.status_changed === 'number' ? quality.status_changed : 0;
		const accepted = typeof quality?.accepted === 'number' ? quality.accepted : 0;
		const deduped = typeof quality?.deduped === 'number' ? quality.deduped : 0;
		return collected > 0 || statusChanged > 0 || accepted > 0 || deduped > 0;
	}
	if (typeof result.imported === 'number') {
		return result.imported > 0 || isUuidJobId(result.score_job_id) === false;
	}
	if (typeof result.scored === 'number') {
		return result.scored > 0;
	}
	return true;
}

function didCatalogAuditChangeCandidates(result: Record<string, unknown> | null): boolean {
	if (!result) return true;
	const remaining = typeof result.remaining === 'number' ? result.remaining : 0;
	if (remaining > 0 || isUuidJobId(result.followup_job_id)) {
		return false;
	}
	if (isUuidJobId(result.score_job_id)) {
		// Chained `score` job will refresh recommendations once scoring completes.
		return false;
	}
	if (Boolean(result.followup_deferred)) {
		return false;
	}
	const scored = typeof result.scored === 'number' ? result.scored : 0;
	const statusChanged = typeof result.status_changed === 'number' ? result.status_changed : 0;
	const accepted = typeof result.accepted === 'number' ? result.accepted : 0;
	const quarantined = typeof result.quarantined === 'number' ? result.quarantined : 0;
	const deduped = typeof result.deduped === 'number' ? result.deduped : 0;
	if (
		'scored' in result ||
		'status_changed' in result ||
		'accepted' in result ||
		'quarantined' in result ||
		'deduped' in result ||
		'audited' in result
	) {
		return scored > 0 || statusChanged > 0 || accepted > 0 || quarantined > 0 || deduped > 0;
	}
	return true;
}

export type ActionJobCoordinatorOptions = {
	getActiveView: () => ActionJobView;
	getTrackerState: () => JobTrackerSnapshot;
	pollActiveJobs?: () => Promise<void>;
	isServerPreparingDiscover?: () => boolean;
	applyDelta: (delta: SettledJobDelta) => void;
	refreshDiscoverWorkspace: (options: {
		resetPagination: boolean;
		refreshDecisions: boolean;
	}) => Promise<void>;
	refreshQueriedDecisions?: () => void;
	reloadReadingHistoryItems?: () => void;
	invalidateReadingHistoryScores?: () => void;
};

export function createActionJobCoordinator(options: ActionJobCoordinatorOptions) {
	let sequence = 0;
	const sourceSeqById = new Map<number, number>();
	let allSourcesSeq = 0;
	let digestSeq = 0;
	let catalogQualitySeq = 0;
	let latestScoreMutationSeq = 0;
	let latestSettledScoreSeq = 0;
	let latestFlushedScoreSeq = 0;
	let inFlightScoreMutations = 0;

	let pendingDiscoverRefresh = false;
	let pendingPaginationReset = false;
	let pendingDecisionsRefresh = false;
	let refreshInFlight: Promise<void> | null = null;
	let flushCount = 0;
	let resetGeneration = 0;

	function isSourceFresh(sourceId: number, trackedSeq: number): boolean {
		const minSeq = Math.max(allSourcesSeq, sourceSeqById.get(sourceId) ?? 0);
		return trackedSeq >= minSeq;
	}

	function applySettledSources(
		rawSources: unknown,
		seq: number,
		skipSourceId: number | null = null
	): void {
		if (!Array.isArray(rawSources)) return;
		for (const rawSource of rawSources) {
			const upserted = toSettledSourceRecord(rawSource);
			if (upserted && upserted.id !== skipSourceId && isSourceFresh(upserted.id, seq)) {
				options.applyDelta({ sourceUpsert: upserted });
			}
		}
	}

	function recordAction(
		actionKey: string,
		meta: { sourceId?: number | null } = {}
	): number {
		const seq = ++sequence;
		const sourceId = meta.sourceId ?? null;
		if (sourceId !== null && sourceId > 0) {
			sourceSeqById.set(sourceId, seq);
		}
		if (actionKey === 'opml-import' || actionKey === 'restore-backup') {
			allSourcesSeq = seq;
		}
		if (actionKey === 'digest-settings') {
			digestSeq = seq;
		}
		if (actionKey.startsWith('catalog-audit-')) {
			catalogQualitySeq = seq;
		}
		if (isScoreActionKey(actionKey)) {
			latestScoreMutationSeq = Math.max(latestScoreMutationSeq, seq);
		}
		return seq;
	}

	function beginScoreMutation(
		actionKey = 'score-mutation',
		meta: { sourceId?: number | null } = {}
	): ScoreMutationFence {
		const seq = recordAction(actionKey, meta);
		latestScoreMutationSeq = Math.max(latestScoreMutationSeq, seq);
		const capturedGeneration = resetGeneration;
		inFlightScoreMutations += 1;
		let finished = false;
		return {
			seq,
			finish() {
				if (finished) return;
				finished = true;
				if (capturedGeneration !== resetGeneration) return;
				inFlightScoreMutations = Math.max(0, inFlightScoreMutations - 1);
				if (inFlightScoreMutations === 0 && pendingDiscoverRefresh) {
					void maybeFlushDiscoverRefresh();
				}
			}
		};
	}

	function canFlushDiscoverNow(forceForDiscoverAction = false): boolean {
		if (!pendingDiscoverRefresh) return false;
		if (!forceForDiscoverAction && options.getActiveView() !== 'discover') {
			return false;
		}
		if (inFlightScoreMutations > 0) {
			return false;
		}
		const trackerState = options.getTrackerState();
		if (trackerState.scoringActive || trackerState.syncRunning) {
			return false;
		}
		return true;
	}

	async function maybeFlushDiscoverRefresh(forceForDiscoverAction = false): Promise<boolean> {
		if (!canFlushDiscoverNow(forceForDiscoverAction)) {
			return false;
		}
		if (refreshInFlight) {
			await refreshInFlight;
			return true;
		}
		const capturedGeneration = resetGeneration;
		const runLoop = async () => {
			while (
				capturedGeneration === resetGeneration &&
				canFlushDiscoverNow(forceForDiscoverAction)
			) {
				const resetPagination = pendingPaginationReset;
				const refreshDecisions = pendingDecisionsRefresh;
				const settledScoreSeqAtStart = latestSettledScoreSeq;
				pendingDiscoverRefresh = false;
				pendingPaginationReset = false;
				pendingDecisionsRefresh = false;
				await options.refreshDiscoverWorkspace({
					resetPagination,
					refreshDecisions
				});
				if (capturedGeneration === resetGeneration) {
					flushCount += 1;
					latestFlushedScoreSeq = Math.max(latestFlushedScoreSeq, settledScoreSeqAtStart);
				}
			}
		};
		refreshInFlight = runLoop().finally(() => {
			if (capturedGeneration === resetGeneration) {
				refreshInFlight = null;
			}
		});
		await refreshInFlight;
		return true;
	}

	async function handleSettledBatch(batch: SettledJobBatch): Promise<void> {
		const { completed, failed, dropped } = batch;
		if (completed.length === 0 && failed.length === 0 && dropped.length === 0) return;

		let needsDiscoverRefresh = false;
		let resetsPagination = false;
		let refreshesDecisions = false;
		let reloadsHistoryItems = false;
		let invalidatesHistoryScores = false;

		for (const job of completed) {
			const seq = job.trackedSeq ?? 0;
			const kind = job.kind;
			const result = job.result;

			if (
				kind === 'digest' ||
				kind.startsWith('digest:') ||
				kind.startsWith('notification_retry:')
			) {
				if (
					result?.digest &&
					typeof result.digest === 'object' &&
					!Array.isArray(result.digest) &&
					seq >= digestSeq
				) {
					options.applyDelta({
						profile: { digest: result.digest as Record<string, unknown> }
					});
				}
				continue;
			}

			if (kind === 'candidate_quality' || kind === 'candidate_quality_recovery') {
				applySettledSources(result?.sources, seq);
				if (seq >= catalogQualitySeq) {
					if (result?.quality_summary) {
						options.applyDelta({
							catalogQuality: normalizeCatalogQuality(result.quality_summary)
						});
					} else if (
						!(typeof result?.remaining === 'number' && result.remaining > 0) &&
						!isUuidJobId(result?.followup_job_id)
					) {
						options.applyDelta({
							catalogAuditPatch: {
								status: 'complete',
								active: false,
								job_id: null
							}
						});
					}
				}
				if (didCatalogAuditChangeCandidates(result)) {
					needsDiscoverRefresh = true;
					refreshesDecisions = true;
				}
				continue;
			}

			if (kind === 'read_work_identities' || kind === 'read_metadata') {
				if (!result?.skipped) {
					reloadsHistoryItems = true;
				}
				continue;
			}

			if (kind === 'metadata') {
				applySettledSources(result?.sources, seq);
				const updatedCount = typeof result?.metadata === 'number' ? result.metadata : 0;
				if (
					!isUuidJobId(result?.followup_job_id) &&
					!isUuidJobId(result?.score_job_id) &&
					updatedCount > 0
				) {
					needsDiscoverRefresh = true;
				}
				continue;
			}

			if (kind === 'goodreads_rss') {
				if (!result?.skipped) {
					reloadsHistoryItems = true;
					if (!isUuidJobId(result?.job_id)) {
						const imported = typeof result?.imported === 'number' ? result.imported : 1;
						if (imported > 0) {
							needsDiscoverRefresh = true;
							resetsPagination = true;
						}
					}
				}
				continue;
			}

			if (kind.startsWith('source:')) {
				const sourceId =
					job.sourceId ??
					parseSourceJobKind(kind) ??
					(typeof result?.source_id === 'number' ? result.source_id : null);
				let appliedPrimary = false;
				if (sourceId !== null && isSourceFresh(sourceId, seq)) {
					const upserted = toSettledSourceRecord(result?.source);
					if (upserted) {
						options.applyDelta({ sourceUpsert: upserted });
						appliedPrimary = true;
					} else if (!result?.skipped && typeof result?.collected === 'number') {
						options.applyDelta({
							sourcePatch: {
								id: sourceId,
								last_status: result.collected > 0 ? `ok:${result.collected}` : 'empty:0'
							}
						});
						appliedPrimary = true;
					}
				}
				applySettledSources(result?.sources, seq, appliedPrimary ? sourceId : null);
				if (!isUuidJobId(result?.score_job_id)) {
					const changed =
						didSourceJobChangeCandidates(result) ||
						Boolean(options.isServerPreparingDiscover?.());
					if (changed) {
						needsDiscoverRefresh = true;
						refreshesDecisions = true;
						invalidatesHistoryScores = true;
						if (isPaginationResetAction(job.actionKey, kind)) {
							resetsPagination = true;
						}
					}
				}
				continue;
			}

			if (kind === 'sync' || kind === 'sync_due') {
				applySettledSources(result?.sources, seq);
				if (result?.skipped !== 'not_due' && result?.skipped !== 'all_sources_failed') {
					needsDiscoverRefresh = true;
					resetsPagination = true;
					refreshesDecisions = true;
					invalidatesHistoryScores = true;
				}
				continue;
			}

			if (kind.startsWith('association:')) {
				applySettledSources(result?.sources, seq);
				if (!result?.skipped) {
					needsDiscoverRefresh = true;
				}
				continue;
			}

			if (kind === 'score' || kind === 'rebuild_embeddings') {
				if (result?.skipped) {
					continue;
				}
				if (kind === 'score' && seq > 0 && seq < latestFlushedScoreSeq) {
					continue;
				}
				if (kind === 'score' && seq > 0) {
					latestSettledScoreSeq = Math.max(latestSettledScoreSeq, seq);
				}
				needsDiscoverRefresh = true;
				invalidatesHistoryScores = true;
				if (isPaginationResetAction(job.actionKey, kind)) {
					resetsPagination = true;
				}
				continue;
			}

			if (kind === 'librarr_deliveries') {
				// Runs every few minutes; only a changed outcome is worth a reload.
				if (result?.updated) needsDiscoverRefresh = true;
				continue;
			}

			// Fallback for any custom or future recommendation job kind.
			if (!result?.skipped) {
				needsDiscoverRefresh = true;
				if (isPaginationResetAction(job.actionKey, kind)) {
					resetsPagination = true;
				}
			}
		}

		for (const job of failed) {
			const seq = job.trackedSeq ?? 0;
			const kind = job.kind;
			const result = job.result;

			if (
				(kind === 'digest' ||
					kind.startsWith('digest:') ||
					kind.startsWith('notification_retry:')) &&
				result?.digest &&
				typeof result.digest === 'object' &&
				!Array.isArray(result.digest) &&
				seq >= digestSeq
			) {
				options.applyDelta({
					profile: { digest: result.digest as Record<string, unknown> }
				});
			}

			if (
				(kind === 'candidate_quality' || kind === 'candidate_quality_recovery') &&
				seq >= catalogQualitySeq
			) {
				if (result?.quality_summary) {
					options.applyDelta({
						catalogQuality: normalizeCatalogQuality(result.quality_summary)
					});
				} else {
					options.applyDelta({
						catalogAuditPatch: {
							status: 'failed',
							active: false,
							can_retry: true,
							last_error: job.error ?? 'Catalog audit failed.'
						}
					});
				}
			}

			if (kind.startsWith('source:')) {
				const sourceId =
					job.sourceId ??
					parseSourceJobKind(kind) ??
					(typeof result?.source_id === 'number' ? result.source_id : null);
				if (sourceId !== null && isSourceFresh(sourceId, seq)) {
					const upserted = toSettledSourceRecord(result?.source);
					if (upserted) {
						options.applyDelta({ sourceUpsert: upserted });
					} else {
						options.applyDelta({
							sourcePatch: {
								id: sourceId,
								last_status: `error:${job.error ?? 'Source scan failed.'}`
							}
						});
					}
				}
			}

			if (kind === 'sync' || kind === 'sync_due' || kind.startsWith('association:')) {
				applySettledSources(result?.sources, seq);
			}

			// If initial SSR load reported preparation active and the background job failed,
			// refresh Discover once when no active jobs remain so empty-state preparation clears.
			if (
				options.isServerPreparingDiscover?.() &&
				options.getTrackerState().activeCount === 0
			) {
				needsDiscoverRefresh = true;
			}
		}

		for (const job of dropped) {
			const seq = job.trackedSeq ?? 0;
			const kind = job.kind;
			if (
				(kind === 'candidate_quality' || kind === 'candidate_quality_recovery') &&
				seq >= catalogQualitySeq
			) {
				options.applyDelta({
					catalogAuditPatch: {
						status: 'idle',
						active: false,
						job_id: null
					}
				});
			}
		}

		if (
			options.isServerPreparingDiscover?.() &&
			options.getTrackerState().activeCount === 0
		) {
			needsDiscoverRefresh = true;
		}

		if (reloadsHistoryItems) {
			options.reloadReadingHistoryItems?.();
		} else if (invalidatesHistoryScores) {
			options.invalidateReadingHistoryScores?.();
		}

		if (refreshesDecisions && options.getActiveView() === 'decisions') {
			options.refreshQueriedDecisions?.();
		}

		if (needsDiscoverRefresh) {
			pendingDiscoverRefresh = true;
			if (resetsPagination) pendingPaginationReset = true;
			if (refreshesDecisions) pendingDecisionsRefresh = true;
		}
		if (pendingDiscoverRefresh) {
			await maybeFlushDiscoverRefresh();
		}
	}

	return {
		recordAction,
		beginScoreMutation,
		hasInFlightScoreMutations: () => inFlightScoreMutations > 0,
		hasPendingDiscoverRefresh: () => pendingDiscoverRefresh,
		isSupersededScoreFailure(job: SettledJobRecord): boolean {
			return (
				job.kind === 'score' &&
				(job.trackedSeq ?? 0) > 0 &&
				(job.trackedSeq ?? 0) < latestScoreMutationSeq
			);
		},
		handleSettledBatch,
		flushDiscoverRefresh: () => maybeFlushDiscoverRefresh(false),
		async flushBeforeDiscoverPagination(): Promise<boolean> {
			const capturedGeneration = resetGeneration;
			const flushCountBefore = flushCount;
			if (
				inFlightScoreMutations === 0 &&
				options.getTrackerState().scoringActive &&
				options.pollActiveJobs
			) {
				await options.pollActiveJobs();
				if (capturedGeneration !== resetGeneration) return false;
			}
			const flushedAfterPoll = await maybeFlushDiscoverRefresh(true);
			if (capturedGeneration !== resetGeneration) return false;
			return flushedAfterPoll || flushCount !== flushCountBefore;
		},
		reset() {
			resetGeneration += 1;
			sourceSeqById.clear();
			allSourcesSeq = 0;
			digestSeq = 0;
			catalogQualitySeq = 0;
			latestScoreMutationSeq = 0;
			latestSettledScoreSeq = 0;
			latestFlushedScoreSeq = 0;
			inFlightScoreMutations = 0;
			pendingDiscoverRefresh = false;
			pendingPaginationReset = false;
			pendingDecisionsRefresh = false;
			refreshInFlight = null;
			flushCount = 0;
		}
	};
}
