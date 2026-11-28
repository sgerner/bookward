export const JOB_POLL_INTERVAL_MS = 1500;
export const JOB_MAX_CONSECUTIVE_POLL_ERRORS = 5;
const MAX_FOLLOWUP_DEPTH = 2;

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

export type JobTrackerSnapshot = {
	activeCount: number;
	syncRunning: boolean;
	rebuildEmbeddingsRunning: boolean;
	syncScanningSources: boolean;
	scanningSourceIds: Set<number>;
};

export type TrackJobInput = {
	jobIds: readonly string[];
	actionKey: string;
	kindHint?: string;
	sourceId?: number | null;
	announceCompletion?: boolean;
};

export type SettledJobRecord = {
	id: string;
	kind: string;
	actionKey: string;
	sourceId: number | null;
	announceCompletion: boolean;
	result: Record<string, unknown> | null;
	error: string | null;
};

type TrackedJobEntry = {
	id: string;
	actionKey: string;
	kind: string;
	sourceId: number | null;
	announceCompletion: boolean;
	followupDepth: number;
	consecutivePollErrors: number;
	inFlight: boolean;
};

type PolledJobPayload = {
	id?: unknown;
	kind?: unknown;
	status?: unknown;
	progress?: unknown;
	result?: unknown;
	error?: unknown;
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
	if (result.status === 'failed') {
		return typeof result.error === 'string' && result.error.trim()
			? result.error.trim()
			: 'The background action could not be completed.';
	}
	return null;
}

export function formatCompletedJobNotice(job: SettledJobRecord): string | null {
	if (!job.announceCompletion) return null;
	const kind = job.kind;
	const result = job.result;

	if (kind === 'sync' || job.actionKey === 'sync') {
		const errors = Array.isArray(result?.errors) ? result.errors : [];
		if (errors.length > 0) {
			return `Sources refreshed with ${errors.length} source${errors.length === 1 ? '' : 's'} needing attention.`;
		}
		return 'Sources scanned and recommendations refreshed.';
	}
	if (kind === 'rebuild_embeddings' || job.actionKey === 'rebuild-embeddings') {
		return 'Embeddings rebuilt and recommendations refreshed.';
	}
	if (kind.startsWith('digest:test:')) {
		const channel = kind.slice('digest:test:'.length);
		return `${channel === 'discord' ? 'Discord' : 'Email'} test sent.`;
	}
	if (kind === 'digest:manual' || kind === 'digest:force' || job.actionKey === 'digest-run') {
		if (result?.status === 'skipped') {
			if (result.reason === 'no_new_recommendations') {
				return 'Digest skipped: no new recommendations matched your minimum score.';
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
	if (kind === 'candidate_quality') {
		const remaining = typeof result?.remaining === 'number' ? result.remaining : null;
		if (remaining !== null && remaining > 0) return null;
		return 'Catalog audit complete and recommendations queued for refresh.';
	}
	return null;
}

export function formatFailedJobNotice(job: SettledJobRecord): string {
	const cleaned = job.error?.trim();
	if (cleaned) return cleaned;
	if (job.kind === 'sync' || job.actionKey === 'sync') {
		return 'Recommendation refresh failed.';
	}
	if (job.kind === 'rebuild_embeddings' || job.actionKey === 'rebuild-embeddings') {
		return 'Embedding rebuild failed.';
	}
	if (job.kind.startsWith('source:') || job.sourceId !== null) {
		return 'Source scan failed.';
	}
	return 'A background update could not be completed.';
}

export type CreateJobTrackerOptions = {
	fetchImpl?: typeof fetch;
	getHeaders?: () => Record<string, string>;
	pollIntervalMs?: number;
	enabled?: () => boolean;
	onStateChange?: (snapshot: JobTrackerSnapshot) => void;
	onSettled?: (batch: {
		completed: SettledJobRecord[];
		failed: SettledJobRecord[];
	}) => void | Promise<void>;
	onCompletionNotice?: (message: string, job: SettledJobRecord) => void;
	onFailureNotice?: (message: string, job: SettledJobRecord) => void;
};

export function createJobTracker(options: CreateJobTrackerOptions = {}) {
	const pollIntervalMs = options.pollIntervalMs ?? JOB_POLL_INTERVAL_MS;
	const jobs = new Map<string, TrackedJobEntry>();
	let timer: ReturnType<typeof setInterval> | null = null;
	let destroyed = false;

	function computeSnapshot(): JobTrackerSnapshot {
		let syncRunning = false;
		let rebuildEmbeddingsRunning = false;
		const scanningSourceIds = new Set<number>();

		for (const entry of jobs.values()) {
			if (entry.kind === 'sync' || entry.actionKey === 'sync') {
				syncRunning = true;
			}
			if (entry.kind === 'rebuild_embeddings' || entry.actionKey === 'rebuild-embeddings') {
				rebuildEmbeddingsRunning = true;
			}
			const sourceId = entry.sourceId ?? parseSourceJobKind(entry.kind);
			if (sourceId !== null) {
				scanningSourceIds.add(sourceId);
			}
		}

		return {
			activeCount: jobs.size,
			syncRunning,
			rebuildEmbeddingsRunning,
			syncScanningSources: syncRunning,
			scanningSourceIds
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
		followupDepth = 0
	): boolean {
		const trimmed = rawId.trim();
		if (!isUuidJobId(trimmed)) return false;
		const existing = jobs.get(trimmed);
		if (existing) {
			if (input.announceCompletion) existing.announceCompletion = true;
			if (input.sourceId != null && existing.sourceId === null) {
				existing.sourceId = input.sourceId;
			}
			if (input.kindHint && !existing.kind) {
				existing.kind = input.kindHint;
			}
			if (input.actionKey === 'sync' || input.actionKey === 'rebuild-embeddings') {
				existing.actionKey = input.actionKey;
			}
			return false;
		}

		const inferredKind =
			input.kindHint ??
			(input.actionKey === 'sync'
				? 'sync'
				: input.actionKey === 'rebuild-embeddings'
					? 'rebuild_embeddings'
					: input.sourceId != null
						? `source:${input.sourceId}`
						: '');

		jobs.set(trimmed, {
			id: trimmed,
			actionKey: input.actionKey,
			kind: inferredKind,
			sourceId: input.sourceId ?? parseSourceJobKind(inferredKind),
			announceCompletion: Boolean(input.announceCompletion),
			followupDepth,
			consecutivePollErrors: 0,
			inFlight: false
		});
		return true;
	}

	async function pollNow(): Promise<void> {
		if (destroyed) return;
		if (jobs.size === 0) {
			stopTimer();
			return;
		}
		const fetchFn = options.fetchImpl ?? (typeof fetch !== 'undefined' ? fetch : undefined);
		if (!fetchFn) return;

		const entries = [...jobs.values()].filter((entry) => !entry.inFlight);
		if (!entries.length) return;

		const completed: SettledJobRecord[] = [];
		const failed: SettledJobRecord[] = [];
		let stateChanged = false;
		const headers = options.getHeaders?.() ?? {};

		await Promise.all(
			entries.map(async (entry) => {
				entry.inFlight = true;
				try {
					const response = await fetchFn(`/api/jobs/${encodeURIComponent(entry.id)}`, {
						method: 'GET',
						headers
					});
					const payload = ((await response.json().catch(() => ({}))) ?? {}) as PolledJobPayload;

					if (destroyed || !jobs.has(entry.id)) return;

					if (!response.ok) {
						if (response.status === 404 || response.status === 400 || response.status === 401 || response.status === 409) {
							jobs.delete(entry.id);
							stateChanged = true;
							return;
						}
						entry.consecutivePollErrors += 1;
						if (entry.consecutivePollErrors >= JOB_MAX_CONSECUTIVE_POLL_ERRORS) {
							jobs.delete(entry.id);
							stateChanged = true;
							const errDetail =
								typeof payload.message === 'string' && payload.message.trim()
									? payload.message.trim()
									: typeof payload.detail === 'string' && payload.detail.trim()
										? payload.detail.trim()
										: 'Job status could not be verified.';
							failed.push({
								id: entry.id,
								kind: entry.kind,
								actionKey: entry.actionKey,
								sourceId: entry.sourceId,
								announceCompletion: entry.announceCompletion,
								result: null,
								error: errDetail
							});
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

					const status = typeof payload.status === 'string' ? payload.status : 'queued';
					if (status !== 'complete' && status !== 'failed') {
						return;
					}

					jobs.delete(entry.id);
					stateChanged = true;

					const result = parseResultObject(payload.result);
					const directError =
						typeof payload.error === 'string' && payload.error.trim()
							? payload.error.trim()
							: null;
					const embeddedFailure = status === 'complete' ? extractEmbeddedResultFailure(result) : null;

					const settled: SettledJobRecord = {
						id: entry.id,
						kind: entry.kind,
						actionKey: entry.actionKey,
						sourceId: entry.sourceId,
						announceCompletion: entry.announceCompletion,
						result,
						error: directError ?? embeddedFailure
					};

					if (status === 'failed' || embeddedFailure) {
						failed.push(settled);
						return;
					}

					completed.push(settled);

					if (result && entry.followupDepth < MAX_FOLLOWUP_DEPTH) {
						for (const followupKey of ['score_job_id', 'job_id'] as const) {
							const followupId = result[followupKey];
							if (isUuidJobId(followupId)) {
								registerSingleJob(
									followupId,
									{
										actionKey: entry.actionKey,
										kindHint: followupKey === 'score_job_id' ? 'score' : undefined,
										announceCompletion: false
									},
									entry.followupDepth + 1
								);
							}
						}
					}
				} catch {
					if (destroyed || !jobs.has(entry.id)) return;
					entry.consecutivePollErrors += 1;
					if (entry.consecutivePollErrors >= JOB_MAX_CONSECUTIVE_POLL_ERRORS) {
						jobs.delete(entry.id);
						stateChanged = true;
						failed.push({
							id: entry.id,
							kind: entry.kind,
							actionKey: entry.actionKey,
							sourceId: entry.sourceId,
							announceCompletion: entry.announceCompletion,
							result: null,
							error: "Bookward's recommendation engine is unavailable."
						});
					}
				} finally {
					entry.inFlight = false;
				}
			})
		);

		if (destroyed) return;
		if (jobs.size === 0) {
			stopTimer();
		} else {
			ensureTimer();
		}

		if (stateChanged) {
			emitState();
		}

		if (completed.length > 0 || failed.length > 0) {
			await options.onSettled?.({ completed, failed });
			for (const job of completed) {
				const notice = formatCompletedJobNotice(job);
				if (notice) {
					options.onCompletionNotice?.(notice, job);
				}
			}
			for (const job of failed) {
				options.onFailureNotice?.(formatFailedJobNotice(job), job);
			}
		}
	}

	return {
		getState: computeSnapshot,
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
			stopTimer();
			jobs.clear();
			if (hadJobs) {
				emitState();
			}
		},
		destroy() {
			destroyed = true;
			stopTimer();
			jobs.clear();
		}
	};
}
