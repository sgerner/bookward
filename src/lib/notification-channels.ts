export const TRANSIENT_NOTICE_DISMISS_MS = 5000;
export const TRANSIENT_ERROR_DISMISS_MS = TRANSIENT_NOTICE_DISMISS_MS + 1500;
export const MAX_UNDO_BANNERS = 3;

export type TransientNotice = {
	id: number;
	message: string;
	error: boolean;
};

export type UndoDecisionItem = {
	id: number;
	decision_id: number;
};

export type UndoBanner = {
	key: string;
	decisions: UndoDecisionItem[];
	id?: number;
	undo_id?: number;
	message: string;
	undo_label?: string;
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
	id?: number;
	undo_id?: number;
	undo_decisions?: UndoDecisionItem[];
	undo_label?: string;
} | null | undefined;

function narrowBannerExcludingBooks(
	banner: UndoBanner,
	excludedBookIds: ReadonlySet<number>
): UndoBanner | null {
	if (!banner.decisions.some((item) => excludedBookIds.has(item.id))) {
		return banner;
	}
	const remaining = banner.decisions.filter((item) => !excludedBookIds.has(item.id));
	if (!remaining.length) return null;
	const single = remaining.length === 1 ? remaining[0] : undefined;
	return {
		...banner,
		key: `undo-${remaining.map((item) => item.decision_id).join('-')}`,
		decisions: remaining,
		id: single?.id,
		undo_id: single?.decision_id
	};
}

function narrowBannerExcludingDecision(banner: UndoBanner, decisionId: number): UndoBanner | null {
	if (!banner.decisions.some((item) => item.decision_id === decisionId)) {
		return banner;
	}
	const remaining = banner.decisions.filter((item) => item.decision_id !== decisionId);
	if (!remaining.length) return null;
	const single = remaining.length === 1 ? remaining[0] : undefined;
	return {
		...banner,
		key: `undo-${remaining.map((item) => item.decision_id).join('-')}`,
		decisions: remaining,
		id: single?.id,
		undo_id: single?.decision_id
	};
}

export function createNotificationChannels(
	onChange?: (snapshot: NotificationSnapshot) => void,
	options?: {
		dismissMs?: number;
		errorDismissMs?: number;
		maxUndoBanners?: number;
	}
) {
	const dismissMs = options?.dismissMs ?? TRANSIENT_NOTICE_DISMISS_MS;
	const errorDismissMs = options?.errorDismissMs ?? TRANSIENT_ERROR_DISMISS_MS;
	const maxUndoBanners = Math.max(1, options?.maxUndoBanners ?? MAX_UNDO_BANNERS);

	let transientNotice: TransientNotice | null = null;
	let undoBanners: UndoBanner[] = [];
	let announcedUndo: UndoBanner | null = null;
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
		if (activeId === undefined || paused || currentDelay <= 0) return;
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

	function showTransient(message: string, error: boolean) {
		const trimmed = message.trim();
		if (!trimmed) return;
		clearTimer();
		const id = ++nextId;
		transientNotice = { id, message: trimmed, error };
		currentDelay = error ? errorDismissMs : dismissMs;
		scheduleTransientDismiss();
		emit();
	}

	return {
		getState: snapshot,
		applyForm(form: NotificationFormPayload) {
			if (form === lastForm) return;
			lastForm = form;
			if (!form?.message || !form.message.trim()) return;
			if (!form.error) {
				const decisions: UndoDecisionItem[] = form.undo_decisions?.length
					? form.undo_decisions
					: form.undo_id && form.id
						? [{ id: form.id, decision_id: form.undo_id }]
						: [];
				if (decisions.length) {
					const single = decisions.length === 1 ? decisions[0] : undefined;
					const nextBanner: UndoBanner = {
						key: `undo-${decisions.map((item) => item.decision_id).join('-')}`,
						decisions,
						id: single?.id ?? form.id,
						undo_id: single?.decision_id ?? form.undo_id,
						message: form.message.trim(),
						undo_label: form.undo_label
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
			}
			showTransient(form.message, Boolean(form.error));
		},
		announceError(message: string) {
			showTransient(message, true);
		},
		announceSuccess(message: string) {
			showTransient(message, false);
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
