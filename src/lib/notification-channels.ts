export const TRANSIENT_NOTICE_DISMISS_MS = 5000;
export const TRANSIENT_ERROR_DISMISS_MS = TRANSIENT_NOTICE_DISMISS_MS + 1500;
export const MAX_UNDO_BANNERS = 3;

export type TransientNoticeTone = 'success' | 'pending' | 'error';
export type TransientNoticeHeading = 'All set' | 'In progress' | 'Action needs attention';

export type TransientNotice = {
	id: number;
	message: string;
	error: boolean;
	pending: boolean;
	tone: TransientNoticeTone;
	heading: TransientNoticeHeading;
};

export type UndoDecisionItem = {
	id: number;
	decision_id: number;
};

export type UndoMutedAuthor = {
	key: string;
	name: string;
};

export type UndoFollowedAuthor = {
	key: string;
	name: string;
	action: 'follow' | 'unfollow';
};

export type UndoMutedSeries = {
	key: string;
	name: string;
	author_keys?: string[];
};

export type UndoMutedGenre = {
	key: string;
	name: string;
};

export type UndoBulkEdit = {
	key: string;
	tagSnapshots: Array<{
		id: number;
		tags: string[];
		original_language?: string | null;
		country?: string | null;
	}>;
	decisions?: UndoDecisionItem[];
};

export type UndoBanner = {
	key: string;
	decisions: UndoDecisionItem[];
	mutedAuthor?: UndoMutedAuthor;
	followedAuthor?: UndoFollowedAuthor;
	mutedSeries?: UndoMutedSeries;
	mutedGenre?: UndoMutedGenre;
	bulkEditUndo?: UndoBulkEdit;
	id?: number;
	undo_id?: number;
	message: string;
	undo_label?: string;
	profileId?: string;
};

export type NotificationSnapshot = {
	transientNotice: TransientNotice | null;
	undoBanner: UndoBanner | null;
	undoBanners: UndoBanner[];
	announcedUndo: UndoBanner | null;
};

export type NotificationFormPayload = {
	message?: string;
	error?: boolean;
	pending?: boolean;
	id?: number;
	undo_id?: number;
	undo_decisions?: UndoDecisionItem[];
	undo_muted_author?: UndoMutedAuthor;
	undo_followed_author?: UndoFollowedAuthor;
	undo_muted_series?: UndoMutedSeries;
	undo_muted_genre?: UndoMutedGenre;
	undo_bulk_edit?: UndoBulkEdit;
	undo_label?: string;
	profileId?: string;
} | null | undefined;

function normalizeProfileId(profileId: string | null | undefined): string | undefined {
	const trimmed = profileId?.trim();
	return trimmed ? trimmed : undefined;
}

const BULK_SHORTLIST_MESSAGE_PATTERN = /^\d+ books? added to your shortlist\.$/;
const BULK_SHORTLIST_UNDO_LABEL_PATTERN = /^shortlisting \d+ books?$/;

function formatNarrowedBulkBannerCopy(
	banner: UndoBanner,
	remainingCount: number
): Pick<UndoBanner, 'message' | 'undo_label'> {
	const message = BULK_SHORTLIST_MESSAGE_PATTERN.test(banner.message)
		? `${remainingCount} book${remainingCount === 1 ? '' : 's'} added to your shortlist.`
		: banner.message;
	const undo_label =
		banner.undo_label !== undefined && BULK_SHORTLIST_UNDO_LABEL_PATTERN.test(banner.undo_label)
			? remainingCount === 1
				? 'shortlisting this book'
				: `shortlisting ${remainingCount} books`
			: banner.undo_label;
	return { message, undo_label };
}

function buildNarrowedBanner(banner: UndoBanner, remaining: UndoDecisionItem[]): UndoBanner | null {
	if (banner.bulkEditUndo) {
		const nextBulkEdit: UndoBulkEdit = {
			...banner.bulkEditUndo,
			...(remaining.length ? { decisions: remaining } : {})
		};
		if (!remaining.length) {
			delete nextBulkEdit.decisions;
		}
		if (!remaining.length && !nextBulkEdit.tagSnapshots.length) {
			return null;
		}
		return {
			...banner,
			decisions: remaining,
			bulkEditUndo: nextBulkEdit
		};
	}
	if (!remaining.length) return null;
	const single = remaining.length === 1 ? remaining[0] : undefined;
	const copy = formatNarrowedBulkBannerCopy(banner, remaining.length);
	return {
		...banner,
		key: `undo-${remaining.map((item) => item.decision_id).join('-')}`,
		decisions: remaining,
		id: single?.id,
		undo_id: single?.decision_id,
		message: copy.message,
		undo_label: copy.undo_label
	};
}

function narrowBannerExcludingBooks(
	banner: UndoBanner,
	excludedBookIds: ReadonlySet<number>
): UndoBanner | null {
	if (!banner.decisions.some((item) => excludedBookIds.has(item.id))) {
		return banner;
	}
	return buildNarrowedBanner(
		banner,
		banner.decisions.filter((item) => !excludedBookIds.has(item.id))
	);
}

function narrowBannerExcludingDecision(banner: UndoBanner, decisionId: number): UndoBanner | null {
	if (!banner.decisions.some((item) => item.decision_id === decisionId)) {
		return banner;
	}
	return buildNarrowedBanner(
		banner,
		banner.decisions.filter((item) => item.decision_id !== decisionId)
	);
}

export function createNotificationChannels(
	onChange?: (snapshot: NotificationSnapshot) => void,
	options?: {
		dismissMs?: number;
		errorDismissMs?: number;
		autoDismiss?: boolean;
		maxUndoBanners?: number;
		profileId?: string | null;
	}
) {
	const dismissMs = options?.dismissMs ?? TRANSIENT_NOTICE_DISMISS_MS;
	const errorDismissMs = options?.errorDismissMs ?? TRANSIENT_ERROR_DISMISS_MS;
	const autoDismiss = options?.autoDismiss ?? true;
	const maxUndoBanners = Math.max(1, options?.maxUndoBanners ?? MAX_UNDO_BANNERS);

	let transientNotice: TransientNotice | null = null;
	let undoBanners: UndoBanner[] = [];
	let announcedUndo: UndoBanner | null = null;
	let activeProfileId: string | undefined = normalizeProfileId(options?.profileId);
	let nextId = 0;
	let timer: ReturnType<typeof setTimeout> | null = null;
	let currentDelay = dismissMs;
	let pointerInside = false;
	let focusInside = false;
	let paused = false;
	let lastForm: NotificationFormPayload = undefined;

	function snapshot(): NotificationSnapshot {
		return {
			transientNotice,
			undoBanner: undoBanners[0] ?? null,
			undoBanners: [...undoBanners],
			announcedUndo
		};
	}

	function emit() {
		onChange?.(snapshot());
	}

	function clearTimer() {
		if (timer !== null) {
			clearTimeout(timer);
			timer = null;
		}
	}

	function resetPauseFlags() {
		pointerInside = false;
		focusInside = false;
		paused = false;
	}

	function scheduleTransientDismiss() {
		clearTimer();
		const activeId = transientNotice?.id;
		if (!autoDismiss || activeId === undefined || paused || currentDelay <= 0) return;
		timer = setTimeout(() => {
			if (transientNotice?.id !== activeId) return;
			timer = null;
			resetPauseFlags();
			transientNotice = null;
			emit();
		}, currentDelay);
	}

	function syncPause() {
		const shouldPause = pointerInside || focusInside;
		if (shouldPause === paused) return;
		paused = shouldPause;
		if (paused) {
			clearTimer();
		} else if (transientNotice) {
			scheduleTransientDismiss();
		}
	}

	function showTransient(message: string, tone: TransientNoticeTone) {
		const trimmed = message.trim();
		if (!trimmed) return;
		clearTimer();
		const id = ++nextId;
		const error = tone === 'error';
		const pending = tone === 'pending';
		const heading: TransientNoticeHeading = error
			? 'Action needs attention'
			: pending
				? 'In progress'
				: 'All set';
		transientNotice = { id, message: trimmed, error, pending, tone, heading };
		currentDelay = error ? errorDismissMs : dismissMs;
		scheduleTransientDismiss();
		emit();
	}

	return {
		getState: snapshot,
		setProfile(profileId: string | null | undefined) {
			const nextProfileId = normalizeProfileId(profileId);
			if (nextProfileId === activeProfileId) return;
			const switchedFromBoundProfile = activeProfileId !== undefined;
			activeProfileId = nextProfileId;
			if (switchedFromBoundProfile) {
				const hadState =
					transientNotice !== null || undoBanners.length > 0 || announcedUndo !== null;
				clearTimer();
				resetPauseFlags();
				transientNotice = null;
				undoBanners = [];
				announcedUndo = null;
				if (hadState) emit();
				return;
			}
			if (nextProfileId !== undefined) {
				const filtered = undoBanners.filter(
					(banner) => !banner.profileId || banner.profileId === nextProfileId
				);
				if (filtered.length !== undoBanners.length) {
					undoBanners = filtered;
					if (announcedUndo?.profileId && announcedUndo.profileId !== nextProfileId) {
						announcedUndo = null;
					}
					emit();
				}
			}
		},
		applyForm(form: NotificationFormPayload) {
			if (form === lastForm) return;
			lastForm = form;
			const formProfileId = normalizeProfileId(form?.profileId);
			if (formProfileId && activeProfileId && formProfileId !== activeProfileId) {
				return;
			}
			if (!form?.message || !form.message.trim()) return;
			if (!form.error) {
				const decisions: UndoDecisionItem[] = form.undo_decisions?.length
					? form.undo_decisions
					: form.undo_id && form.id
						? [{ id: form.id, decision_id: form.undo_id }]
						: [];
				if (decisions.length) {
					const single = decisions.length === 1 ? decisions[0] : undefined;
					const resolvedProfileId = formProfileId ?? activeProfileId;
					const nextBanner: UndoBanner = {
						key: `undo-${decisions.map((item) => item.decision_id).join('-')}`,
						decisions,
						id: single?.id ?? form.id,
						undo_id: single?.decision_id ?? form.undo_id,
						message: form.message.trim(),
						undo_label: form.undo_label,
						...(resolvedProfileId ? { profileId: resolvedProfileId } : {})
					};
					const touchedBookIds = new Set(decisions.map((item) => item.id));
					const pruned = undoBanners
						.map((banner) => narrowBannerExcludingBooks(banner, touchedBookIds))
						.filter((banner): banner is UndoBanner => banner !== null);
					undoBanners = [nextBanner, ...pruned].slice(0, maxUndoBanners);
					announcedUndo = nextBanner;
					emit();
					return;
				}
				const mutedAuthorKey = form.undo_muted_author?.key?.trim();
				const mutedAuthorName = form.undo_muted_author?.name?.trim();
				if (mutedAuthorKey && mutedAuthorName) {
					const resolvedProfileId = formProfileId ?? activeProfileId;
					const bannerKey = `undo-mute-${mutedAuthorKey}`;
					const nextBanner: UndoBanner = {
						key: bannerKey,
						decisions: [],
						mutedAuthor: { key: mutedAuthorKey, name: mutedAuthorName },
						message: form.message.trim(),
						undo_label: form.undo_label,
						...(resolvedProfileId ? { profileId: resolvedProfileId } : {})
					};
					const pruned = undoBanners.filter((banner) => banner.key !== bannerKey);
					undoBanners = [nextBanner, ...pruned].slice(0, maxUndoBanners);
					announcedUndo = nextBanner;
					emit();
					return;
				}
				const followedAuthorKey = form.undo_followed_author?.key?.trim();
				const followedAuthorName = form.undo_followed_author?.name?.trim();
				const followedAuthorAction = form.undo_followed_author?.action;
				if (
					followedAuthorKey &&
					followedAuthorName &&
					(followedAuthorAction === 'follow' || followedAuthorAction === 'unfollow')
				) {
					const resolvedProfileId = formProfileId ?? activeProfileId;
					const bannerKey = `undo-follow-${followedAuthorKey}`;
					const nextBanner: UndoBanner = {
						key: bannerKey,
						decisions: [],
						followedAuthor: {
							key: followedAuthorKey,
							name: followedAuthorName,
							action: followedAuthorAction
						},
						message: form.message.trim(),
						undo_label: form.undo_label,
						...(resolvedProfileId ? { profileId: resolvedProfileId } : {})
					};
					const pruned = undoBanners.filter((banner) => banner.key !== bannerKey);
					undoBanners = [nextBanner, ...pruned].slice(0, maxUndoBanners);
					announcedUndo = nextBanner;
					emit();
					return;
				}
				const mutedSeriesKey = form.undo_muted_series?.key?.trim();
				const mutedSeriesName = form.undo_muted_series?.name?.trim();
				if (mutedSeriesKey && mutedSeriesName) {
					const resolvedProfileId = formProfileId ?? activeProfileId;
					const bannerKey = `undo-mute-series-${mutedSeriesKey}`;
					const nextBanner: UndoBanner = {
						key: bannerKey,
						decisions: [],
						mutedSeries: {
							key: mutedSeriesKey,
							name: mutedSeriesName,
							...(Array.isArray(form.undo_muted_series?.author_keys)
								? { author_keys: form.undo_muted_series.author_keys }
								: {})
						},
						message: form.message.trim(),
						undo_label: form.undo_label,
						...(resolvedProfileId ? { profileId: resolvedProfileId } : {})
					};
					const pruned = undoBanners.filter((banner) => banner.key !== bannerKey);
					undoBanners = [nextBanner, ...pruned].slice(0, maxUndoBanners);
					announcedUndo = nextBanner;
					emit();
					return;
				}
				const bulkEditUndo = form.undo_bulk_edit;
				if (
					bulkEditUndo?.key?.trim() &&
					(bulkEditUndo.tagSnapshots.length > 0 || (bulkEditUndo.decisions?.length ?? 0) > 0)
				) {
					const resolvedProfileId = formProfileId ?? activeProfileId;
					const bannerKey = bulkEditUndo.key.trim();
					const nextBanner: UndoBanner = {
						key: bannerKey,
						decisions: bulkEditUndo.decisions ?? [],
						bulkEditUndo: {
							key: bannerKey,
							tagSnapshots: bulkEditUndo.tagSnapshots.map((snap) => ({
								id: snap.id,
								tags: [...snap.tags],
								...(Object.prototype.hasOwnProperty.call(snap, "original_language")
									? { original_language: snap.original_language ?? null }
									: {}),
								...(Object.prototype.hasOwnProperty.call(snap, "country")
									? { country: snap.country ?? null }
									: {})
							})),
							...(bulkEditUndo.decisions?.length ? { decisions: [...bulkEditUndo.decisions] } : {})
						},
						message: form.message.trim(),
						undo_label: form.undo_label,
						...(resolvedProfileId ? { profileId: resolvedProfileId } : {})
					};
					const touchedBookIds = new Set(
						(bulkEditUndo.decisions ?? []).map((item) => item.id)
					);
					const pruned = undoBanners
						.filter((banner) => banner.key !== bannerKey)
						.map((banner) =>
							touchedBookIds.size ? narrowBannerExcludingBooks(banner, touchedBookIds) : banner
						)
						.filter((banner): banner is UndoBanner => banner !== null);
					undoBanners = [nextBanner, ...pruned].slice(0, maxUndoBanners);
					announcedUndo = nextBanner;
					emit();
					return;
				}
				const mutedGenreKey = form.undo_muted_genre?.key?.trim();
				const mutedGenreName = form.undo_muted_genre?.name?.trim();
				if (mutedGenreKey && mutedGenreName) {
					const resolvedProfileId = formProfileId ?? activeProfileId;
					const bannerKey = `undo-mute-genre-${mutedGenreKey}`;
					const nextBanner: UndoBanner = {
						key: bannerKey,
						decisions: [],
						mutedGenre: {
							key: mutedGenreKey,
							name: mutedGenreName
						},
						message: form.message.trim(),
						undo_label: form.undo_label,
						...(resolvedProfileId ? { profileId: resolvedProfileId } : {})
					};
					const pruned = undoBanners.filter((banner) => banner.key !== bannerKey);
					undoBanners = [nextBanner, ...pruned].slice(0, maxUndoBanners);
					announcedUndo = nextBanner;
					emit();
					return;
				}
			}
			showTransient(
				form.message,
				form.error ? 'error' : form.pending ? 'pending' : 'success'
			);
		},
		announceError(message: string) {
			showTransient(message, 'error');
		},
		announcePending(message: string) {
			showTransient(message, 'pending');
		},
		announceSuccess(message: string) {
			showTransient(message, 'success');
		},
		clearPending() {
			if (!transientNotice?.pending) return;
			clearTimer();
			resetPauseFlags();
			transientNotice = null;
			emit();
		},
		dismissTransient() {
			clearTimer();
			resetPauseFlags();
			if (!transientNotice) return;
			transientNotice = null;
			emit();
		},
		dismissUndo(key?: string) {
			if (key === undefined) {
				if (!undoBanners.length) return;
				undoBanners = [];
				announcedUndo = null;
				emit();
				return;
			}
			if (!undoBanners.some((banner) => banner.key === key)) return;
			undoBanners = undoBanners.filter((banner) => banner.key !== key);
			if (announcedUndo?.key === key) announcedUndo = null;
			emit();
		},
		dismissAll() {
			const hadActive = Boolean(transientNotice || undoBanners.length);
			clearTimer();
			resetPauseFlags();
			if (!hadActive) return false;
			transientNotice = null;
			undoBanners = [];
			announcedUndo = null;
			emit();
			return true;
		},
		clearUndoKey(key: string) {
			if (!undoBanners.some((banner) => banner.key === key)) return;
			undoBanners = undoBanners.filter((banner) => banner.key !== key);
			if (announcedUndo?.key === key) announcedUndo = null;
			emit();
		},
		clearUndoDecision(decisionId: number) {
			if (
				!undoBanners.some((banner) =>
					banner.decisions.some((item) => item.decision_id === decisionId)
				)
			) {
				return;
			}
			undoBanners = undoBanners
				.map((banner) => narrowBannerExcludingDecision(banner, decisionId))
				.filter((banner): banner is UndoBanner => banner !== null);
			if (announcedUndo?.decisions.some((item) => item.decision_id === decisionId)) {
				announcedUndo = narrowBannerExcludingDecision(announcedUndo, decisionId);
			}
			emit();
		},
		clearUndoForBook(bookId: number) {
			if (!undoBanners.some((banner) => banner.decisions.some((item) => item.id === bookId))) {
				return;
			}
			const excluded = new Set([bookId]);
			undoBanners = undoBanners
				.map((banner) => narrowBannerExcludingBooks(banner, excluded))
				.filter((banner): banner is UndoBanner => banner !== null);
			if (announcedUndo?.decisions.some((item) => item.id === bookId)) {
				announcedUndo = narrowBannerExcludingBooks(announcedUndo, excluded);
			}
			emit();
		},
		setPointerInside(inside: boolean) {
			pointerInside = inside;
			syncPause();
		},
		setFocusInside(inside: boolean) {
			focusInside = inside;
			syncPause();
		},
		destroy() {
			clearTimer();
		}
	};
}
