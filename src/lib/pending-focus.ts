import {
	isFocusableTarget,
	resolveFocusTarget,
	type FocusTarget
} from '#lib/actions/modal-focus.js';

export type PendingFocusDocumentLike = {
	activeElement: unknown;
	body?: unknown;
	documentElement?: unknown;
	querySelector: <E extends Element = Element>(selector: string) => E | null;
	querySelectorAll?: <E extends Element = Element>(selector: string) => NodeListOf<E> | E[];
};

export function isDocumentFocusLost(
	doc: PendingFocusDocumentLike | null | undefined,
	active: unknown = doc?.activeElement
): boolean {
	if (!doc || !active) return true;
	if (doc.body !== undefined && active === doc.body) return true;
	if (doc.documentElement !== undefined && active === doc.documentElement) return true;
	return !isFocusableTarget(active as Element);
}

export const SOURCE_TRIAGE_FALLBACK_SELECTORS: readonly string[] = [
	'#sources-active-panel button[role="switch"]:not(:disabled)',
	'[data-clear-source-filters]',
	'#sources-search-input',
	'[aria-label="Filter sources by status"] button[aria-pressed="true"]',
	'[role="tab"][aria-selected="true"]',
	'#sources-view-heading'
];

export function resolvePendingActionFallback(
	key: string,
	formElement?: (ParentNode & { closest?: (selector: string) => Element | null }) | null
): FocusTarget | readonly FocusTarget[] {
	if (key.startsWith('catalog-audit-')) {
		return ['#catalog-audit-settings button:not(:disabled)', '#catalog-audit-settings'];
	}
	if (key === 'toggle-default' || key.startsWith('toggle-source-')) {
		return SOURCE_TRIAGE_FALLBACK_SELECTORS;
	}
	if (key.startsWith('source-lifecycle-')) {
		const id = key.slice('source-lifecycle-'.length);
		return [
			`[data-source-lifecycle="${id}"]`,
			'[role="tab"][aria-selected="true"]',
			'#source-tab-all'
		];
	}
	if (key.startsWith('source-filters-')) {
		return [
			() =>
				formElement?.querySelector<HTMLElement>(
					'button[type="submit"][value="save"]:not(:disabled)'
				) ?? null,
			() => formElement?.querySelector<HTMLElement>('button[type="submit"]:not(:disabled)') ?? null,
			() => formElement?.closest?.('details')?.querySelector<HTMLElement>('summary') ?? null
		];
	}
	if (key === 'clear-nyt-key' || key === 'clear-librarything-key') {
		return [
			'[data-unreadable-credentials-warning] button[type="submit"]:not(:disabled)',
			'#backup-recovery button[type="submit"]:not(:disabled)',
			'#backup-recovery'
		];
	}
	if (key === 'goodreads-rss' || key === 'librarr' || key === 'source') {
		return () =>
			formElement?.querySelector<HTMLElement>('button[type="submit"]:not(:disabled)') ?? null;
	}
	return undefined;
}

export function reconcilePendingFocusAfterUpdate(params: {
	doc: PendingFocusDocumentLike | null | undefined;
	submitter: Element | null | undefined;
	hadFocus: boolean;
	fallback?: FocusTarget | readonly FocusTarget[];
}): void {
	const { doc, submitter, hadFocus, fallback } = params;
	if (!hadFocus || !doc) return;

	const active = doc.activeElement;
	if (active && active !== submitter && !isDocumentFocusLost(doc, active)) {
		return;
	}
	if (!isDocumentFocusLost(doc, active)) {
		return;
	}

	const candidates: FocusTarget[] = [submitter ?? null];
	if (Array.isArray(fallback)) {
		candidates.push(...fallback);
	} else if (fallback !== undefined) {
		candidates.push(fallback as FocusTarget);
	}

	resolveFocusTarget(candidates, doc as unknown as ParentNode)?.focus({ preventScroll: true });
}

export type RetryFocusOutcome = 'ready' | 'error';

export type RetryFocusScopeLike = {
	contains?: (node: Node | null) => boolean;
};

export type RetryFocusContext = {
	doc: PendingFocusDocumentLike | null;
	priorActive: Element | null;
	hadFocusBeforeRetry: boolean;
	parkedTarget: HTMLElement | null;
};

function toFocusCandidateList(
	target: FocusTarget | readonly FocusTarget[] | undefined
): FocusTarget[] {
	if (target === undefined) return [];
	if (Array.isArray(target)) return [...target];
	return [target as FocusTarget];
}

export function captureRetryFocusContext(params?: {
	doc?: PendingFocusDocumentLike | null;
	scope?: RetryFocusScopeLike | null;
}): RetryFocusContext {
	const doc =
		params?.doc !== undefined
			? params.doc
			: typeof document !== 'undefined'
				? document
				: null;
	const active = doc?.activeElement;
	const priorActive = active && typeof active === 'object' ? (active as Element) : null;
	const scope = params?.scope ?? null;
	const inScope =
		scope && typeof scope.contains === 'function'
			? Boolean(priorActive && scope.contains(priorActive as unknown as Node))
			: true;
	const hadFocusBeforeRetry = Boolean(
		doc && (!isDocumentFocusLost(doc, active) || (scope && active === scope)) && inScope
	);
	return {
		doc,
		priorActive,
		hadFocusBeforeRetry,
		parkedTarget: null
	};
}

export function parkRetryFocusTarget(
	context: RetryFocusContext | null | undefined,
	targets: FocusTarget | readonly FocusTarget[],
	root?: (ParentNode & RetryFocusScopeLike) | null
): HTMLElement | null {
	const doc = context?.doc;
	if (!doc || (!context?.hadFocusBeforeRetry && !root)) return null;
	const active = doc.activeElement;
	const escapedScope = Boolean(
		root &&
			typeof root.contains === 'function' &&
			(!active || !root.contains(active as unknown as Node))
	);
	if (!isDocumentFocusLost(doc, active) && !escapedScope) {
		return null;
	}
	const searchRoot = root ?? (doc as unknown as ParentNode);
	const target = resolveFocusTarget(toFocusCandidateList(targets), searchRoot);
	if (target) {
		target.focus({ preventScroll: true });
		if (context) {
			context.parkedTarget = target;
		}
		return target;
	}
	return null;
}

export function reconcileRetryFocusAfterUpdate(params: {
	context: RetryFocusContext | null | undefined;
	outcome: RetryFocusOutcome;
	retryTargets?: FocusTarget | readonly FocusTarget[];
	recoveryTargets?: FocusTarget | readonly FocusTarget[];
	scope?: (ParentNode & RetryFocusScopeLike) | null;
}): HTMLElement | null {
	const { context, outcome, retryTargets, recoveryTargets, scope } = params;
	const doc = context?.doc;
	if (!doc) return null;

	const active = doc.activeElement;
	const focusLost = isDocumentFocusLost(doc, active);
	const escapedScope = Boolean(
		scope &&
			typeof scope.contains === 'function' &&
			(!active || !scope.contains(active as unknown as Node))
	);
	if (!context?.hadFocusBeforeRetry && !escapedScope) {
		return null;
	}

	const stoodOnParked = Boolean(context?.parkedTarget && active === context.parkedTarget);
	const stoodOnPriorTrigger = Boolean(context?.priorActive && active === context.priorActive);

	if (!focusLost && !escapedScope && !stoodOnParked) {
		if (outcome === 'error' && stoodOnPriorTrigger) {
			return active as HTMLElement;
		}
		if (!(outcome === 'ready' && stoodOnPriorTrigger)) {
			return null;
		}
	}

	const retryList = toFocusCandidateList(retryTargets);
	const recoveryList = toFocusCandidateList(recoveryTargets);
	const candidates =
		outcome === 'error' ? [...retryList, ...recoveryList] : [...recoveryList, ...retryList];
	const searchRoot = scope ?? (doc as unknown as ParentNode);
	const target = resolveFocusTarget(candidates, searchRoot);
	if (target) {
		target.focus({ preventScroll: true });
		return target;
	}
	if (scope && typeof (scope as unknown as HTMLElement).focus === 'function') {
		const scopeElement = scope as unknown as HTMLElement;
		scopeElement.focus({ preventScroll: true });
		return scopeElement;
	}
	return null;
}

export type ReadHistoryDateFocusKind = 'input' | 'save' | 'clear';

export function captureReadHistoryDateFocus(
	doc: PendingFocusDocumentLike | null | undefined,
	itemId: number
): ReadHistoryDateFocusKind | null {
	if (!doc || !doc.activeElement) return null;
	const input = doc.querySelector(`#read-date-${itemId}`);
	if (input && doc.activeElement === input) return 'input';
	const saveButton = doc.querySelector(`[data-save-read-date="${itemId}"]`);
	if (saveButton && doc.activeElement === saveButton) return 'save';
	const clearButton = doc.querySelector(`[data-clear-read-date="${itemId}"]`);
	if (clearButton && doc.activeElement === clearButton) return 'clear';
	return null;
}

export function buildReadHistoryDateFocusFallbacks(params: {
	itemId: number;
	nextFocusId?: number | null;
}): string[] {
	const { itemId, nextFocusId = null } = params;
	const targets: string[] = [];
	if (nextFocusId !== null && nextFocusId !== itemId) {
		targets.push(`#read-date-${nextFocusId}`);
	}
	targets.push(
		`input[id^="read-date-"]:not(#read-date-${itemId})`,
		'#reading-history-source-filter',
		'#reading-history-rating-filter',
		'[aria-label="Filter and sort read books"] select',
		'[aria-label="History filters"] button[aria-pressed="true"]',
		'[aria-label="Filter history"] button[aria-pressed="true"]',
		'[data-view-heading]'
	);
	return targets;
}

export function reconcileReadHistoryDateFocus(params: {
	doc: PendingFocusDocumentLike | null | undefined;
	itemId: number;
	targetKind: ReadHistoryDateFocusKind | null;
	fallback?: FocusTarget | readonly FocusTarget[];
}): void {
	const { doc, itemId, targetKind, fallback } = params;
	if (!doc || !targetKind) return;

	const inputSelector = `#read-date-${itemId}`;
	const saveSelector = `[data-save-read-date="${itemId}"]`;
	const clearSelector = `[data-clear-read-date="${itemId}"]`;

	const primarySelector =
		targetKind === 'input'
			? inputSelector
			: targetKind === 'save'
				? saveSelector
				: clearSelector;
	const fallbackSelectors =
		targetKind === 'input'
			? [saveSelector]
			: targetKind === 'save'
				? [inputSelector]
				: [inputSelector, saveSelector];

	const primary = doc.querySelector<HTMLElement>(primarySelector);
	const dateInput = doc.querySelector<HTMLElement>(inputSelector);
	const active = doc.activeElement;

	if (primary && active === primary && isFocusableTarget(primary)) {
		return;
	}

	// If Clear date rolled back after a failure while focus stood on the fallback date input, restore Clear date.
	const stoodOnClearFallback =
		targetKind === 'clear' && primary && dateInput && active === dateInput;

	if (active && !stoodOnClearFallback && !isDocumentFocusLost(doc, active)) {
		return;
	}

	const candidates: FocusTarget[] = [primary, ...fallbackSelectors];
	if (Array.isArray(fallback)) {
		candidates.push(...fallback);
	} else if (fallback !== undefined) {
		candidates.push(fallback as FocusTarget);
	}

	resolveFocusTarget(candidates, doc as unknown as ParentNode)?.focus({
		preventScroll: true
	});
}

export type ReadHistoryReviewFocusKind = 'input' | 'save' | 'clear';

export function captureReadHistoryReviewFocus(
	doc: PendingFocusDocumentLike | null | undefined,
	itemId: number
): ReadHistoryReviewFocusKind | null {
	if (!doc || !doc.activeElement) return null;
	const input = doc.querySelector(`#read-review-${itemId}`);
	if (input && doc.activeElement === input) return 'input';
	const saveButton = doc.querySelector(`[data-save-read-review="${itemId}"]`);
	if (saveButton && doc.activeElement === saveButton) return 'save';
	const clearButton = doc.querySelector(`[data-clear-read-review="${itemId}"]`);
	if (clearButton && doc.activeElement === clearButton) return 'clear';
	return null;
}

export function buildReadHistoryReviewFocusFallbacks(params: {
	itemId: number;
	nextFocusId?: number | null;
}): string[] {
	const { itemId, nextFocusId = null } = params;
	const targets: string[] = [];
	if (nextFocusId !== null && nextFocusId !== itemId) {
		targets.push(`#read-review-${nextFocusId}`, `#read-date-${nextFocusId}`);
	}
	targets.push(
		`textarea[id^="read-review-"]:not(#read-review-${itemId})`,
		`input[id^="read-date-"]:not(#read-date-${itemId})`,
		'#reading-history-source-filter',
		'#reading-history-rating-filter',
		'[aria-label="Filter and sort read books"] select',
		'[aria-label="History filters"] button[aria-pressed="true"]',
		'[aria-label="Filter history"] button[aria-pressed="true"]',
		'[data-view-heading]'
	);
	return targets;
}

export function reconcileReadHistoryReviewFocus(params: {
	doc: PendingFocusDocumentLike | null | undefined;
	itemId: number;
	targetKind: ReadHistoryReviewFocusKind | null;
	fallback?: FocusTarget | readonly FocusTarget[];
}): void {
	const { doc, itemId, targetKind, fallback } = params;
	if (!doc || !targetKind) return;

	const inputSelector = `#read-review-${itemId}`;
	const saveSelector = `[data-save-read-review="${itemId}"]`;
	const clearSelector = `[data-clear-read-review="${itemId}"]`;

	const primarySelector =
		targetKind === 'input'
			? inputSelector
			: targetKind === 'save'
				? saveSelector
				: clearSelector;
	const fallbackSelectors: FocusTarget[] =
		targetKind === 'input'
			? [saveSelector, clearSelector]
			: targetKind === 'save'
				? [inputSelector, clearSelector]
				: [inputSelector, saveSelector];

	const primary = doc.querySelector<HTMLElement>(primarySelector);
	const reviewInput = doc.querySelector<HTMLElement>(inputSelector);
	const active = doc.activeElement;

	if (primary && active === primary && isFocusableTarget(primary)) {
		return;
	}

	if (active && !isDocumentFocusLost(doc, active)) {
		return;
	}

	const summaryFallback: FocusTarget = () =>
		(reviewInput ?? primary)?.closest?.('details')?.querySelector<HTMLElement>('summary') ?? null;

	const candidates: FocusTarget[] = [primary, ...fallbackSelectors, summaryFallback];
	if (Array.isArray(fallback)) {
		candidates.push(...fallback);
	} else if (fallback !== undefined) {
		candidates.push(fallback as FocusTarget);
	}

	resolveFocusTarget(candidates, doc as unknown as ParentNode)?.focus({
		preventScroll: true
	});
}

export function captureReadHistoryExclusionFocus(
	doc: PendingFocusDocumentLike | null | undefined,
	itemId: number
): boolean {
	if (!doc || !doc.activeElement) return false;
	const toggleButton = doc.querySelector(`[data-exclude-recs-toggle="${itemId}"]`);
	return Boolean(toggleButton && doc.activeElement === toggleButton);
}

export function buildReadHistoryExclusionFocusFallbacks(params: {
	itemId: number;
	nextFocusId?: number | null;
}): string[] {
	const { itemId, nextFocusId = null } = params;
	const targets: string[] = [];
	if (nextFocusId !== null && nextFocusId !== itemId) {
		targets.push(`[data-exclude-recs-toggle="${nextFocusId}"]`);
	}
	targets.push(
		`[data-exclude-recs-toggle]:not([data-exclude-recs-toggle="${itemId}"])`,
		'#reading-history-recommendations-filter',
		'#reading-history-source-filter',
		'#reading-history-rating-filter',
		'[aria-label="Filter and sort read books"] select',
		'[aria-label="History filters"] button[aria-pressed="true"]',
		'[aria-label="Filter history"] button[aria-pressed="true"]',
		'[data-view-heading]'
	);
	return targets;
}

export function reconcileReadHistoryExclusionFocus(params: {
	doc: PendingFocusDocumentLike | null | undefined;
	itemId: number;
	hadFocus: boolean;
	fallback?: FocusTarget | readonly FocusTarget[];
}): void {
	const { doc, itemId, hadFocus, fallback } = params;
	if (!doc || !hadFocus) return;

	const primarySelector = `[data-exclude-recs-toggle="${itemId}"]`;
	const primary = doc.querySelector<HTMLElement>(primarySelector);
	const active = doc.activeElement;

	if (primary && active === primary && isFocusableTarget(primary)) {
		return;
	}

	if (active && !isDocumentFocusLost(doc, active)) {
		return;
	}

	const candidates: FocusTarget[] = [primary];
	if (Array.isArray(fallback)) {
		candidates.push(...fallback);
	} else if (fallback !== undefined) {
		candidates.push(fallback as FocusTarget);
	}

	resolveFocusTarget(candidates, doc as unknown as ParentNode)?.focus({
		preventScroll: true
	});
}
