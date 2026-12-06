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

export function resolvePendingActionFallback(
	key: string,
	formElement?: (ParentNode & { closest?: (selector: string) => Element | null }) | null
): FocusTarget | readonly FocusTarget[] {
	if (key.startsWith('catalog-audit-')) {
		return ['#catalog-audit-settings button:not(:disabled)', '#catalog-audit-settings'];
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
