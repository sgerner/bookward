export type PendingFocusableElementLike = {
	focus: (options?: { preventScroll?: boolean }) => void;
	isConnected?: boolean;
	disabled?: boolean;
	tagName?: string;
	parentElement?: PendingElementAncestorLike | null;
	hasAttribute?: (name: string) => boolean;
	getAttribute?: (name: string) => string | null;
	closest?: (selector: string) => unknown;
};

export type PendingElementAncestorLike = {
	tagName?: string;
	open?: boolean;
	parentElement?: PendingElementAncestorLike | null;
	hasAttribute?: (name: string) => boolean;
	getAttribute?: (name: string) => string | null;
};

export type PendingFocusDocumentLike = {
	activeElement: unknown;
	body?: unknown;
	documentElement?: unknown;
	querySelector: (selector: string) => PendingFocusableElementLike | null;
};

export type PendingFocusFallback =
	| string
	| PendingFocusableElementLike
	| null
	| undefined
	| ReadonlyArray<string | PendingFocusableElementLike | null | undefined>
	| ((doc: PendingFocusDocumentLike) => PendingFocusableElementLike | string | null | undefined);

function isDisabledControl(element: PendingFocusableElementLike): boolean {
	if (element.disabled === true) return true;
	return Boolean(element.hasAttribute?.('disabled'));
}

function isInsideClosedDetails(element: PendingFocusableElementLike): boolean {
	let current: PendingElementAncestorLike | null | undefined = element.parentElement;
	let child: PendingFocusableElementLike | PendingElementAncestorLike = element;
	while (current) {
		if (current.tagName?.toUpperCase() === 'DETAILS' && current.open === false) {
			const isDirectSummary =
				child === element &&
				child.tagName?.toUpperCase() === 'SUMMARY' &&
				element.parentElement === current;
			if (!isDirectSummary) {
				return true;
			}
		}
		child = current;
		current = current.parentElement;
	}
	return false;
}

function isInertOrHidden(element: PendingFocusableElementLike): boolean {
	if (element.hasAttribute?.('hidden') || element.hasAttribute?.('inert')) return true;
	if (element.getAttribute?.('aria-hidden') === 'true') return true;
	if (isInsideClosedDetails(element)) return true;
	if (typeof element.closest === 'function') {
		if (element.closest('[inert], [hidden], [aria-hidden="true"]')) return true;
	}
	return false;
}

export function isUsablePendingFocusTarget(
	element: unknown
): element is PendingFocusableElementLike {
	if (!element || typeof element !== 'object') return false;
	const candidate = element as PendingFocusableElementLike;
	if (typeof candidate.focus !== 'function') return false;
	if (candidate.isConnected === false) return false;
	if (isDisabledControl(candidate)) return false;
	if (isInertOrHidden(candidate)) return false;
	return true;
}

export function isDocumentFocusLost(
	doc: PendingFocusDocumentLike,
	active: unknown = doc.activeElement
): boolean {
	if (!active) return true;
	if (doc.body !== undefined && active === doc.body) return true;
	if (doc.documentElement !== undefined && active === doc.documentElement) return true;
	return !isUsablePendingFocusTarget(active);
}

function resolveCandidate(
	doc: PendingFocusDocumentLike,
	entry: string | PendingFocusableElementLike | null | undefined
): PendingFocusableElementLike | null {
	if (!entry) return null;
	if (typeof entry === 'string') {
		const found = doc.querySelector(entry);
		return isUsablePendingFocusTarget(found) ? found : null;
	}
	return isUsablePendingFocusTarget(entry) ? entry : null;
}

export function resolvePendingFocusFallback(
	doc: PendingFocusDocumentLike,
	fallback: PendingFocusFallback
): PendingFocusableElementLike | null {
	if (!fallback) return null;
	if (typeof fallback === 'function') {
		const resolved = fallback(doc);
		return resolveCandidate(doc, resolved);
	}
	if (Array.isArray(fallback)) {
		for (const item of fallback) {
			const match = resolveCandidate(doc, item);
			if (match) return match;
		}
		return null;
	}
	return resolveCandidate(
		doc,
		fallback as string | PendingFocusableElementLike | null | undefined
	);
}

export function reconcilePendingFocusAfterUpdate(params: {
	doc: PendingFocusDocumentLike | null | undefined;
	submitter: PendingFocusableElementLike | null | undefined;
	hadFocus: boolean;
	fallback?: PendingFocusFallback;
}): void {
	const { doc, submitter, hadFocus, fallback } = params;
	if (!hadFocus || !doc) return;

	const active = doc.activeElement;
	// Do not move focus if the user already focused another usable connected control while the request ran.
	if (active && active !== submitter && !isDocumentFocusLost(doc, active)) {
		return;
	}

	if (!isDocumentFocusLost(doc, active)) {
		return;
	}

	if (isUsablePendingFocusTarget(submitter)) {
		submitter.focus({ preventScroll: true });
		return;
	}

	const fallbackTarget = resolvePendingFocusFallback(doc, fallback);
	fallbackTarget?.focus({ preventScroll: true });
}

export type ReadHistoryDateFocusKind = 'input' | 'save';

export function captureReadHistoryDateFocus(
	doc: PendingFocusDocumentLike | null | undefined,
	itemId: number
): ReadHistoryDateFocusKind | null {
	if (!doc || !doc.activeElement) return null;
	const input = doc.querySelector(`#read-date-${itemId}`);
	if (input && doc.activeElement === input) return 'input';
	const saveButton = doc.querySelector(`[data-save-read-date="${itemId}"]`);
	if (saveButton && doc.activeElement === saveButton) return 'save';
	return null;
}

export function reconcileReadHistoryDateFocus(params: {
	doc: PendingFocusDocumentLike | null | undefined;
	itemId: number;
	targetKind: ReadHistoryDateFocusKind | null;
}): void {
	const { doc, itemId, targetKind } = params;
	if (!doc || !targetKind) return;

	const primarySelector =
		targetKind === 'input' ? `#read-date-${itemId}` : `[data-save-read-date="${itemId}"]`;
	const secondarySelector =
		targetKind === 'input' ? `[data-save-read-date="${itemId}"]` : `#read-date-${itemId}`;

	const primary = doc.querySelector(primarySelector);
	const active = doc.activeElement;

	// If focus is already on the intended control, nothing to do.
	if (primary && active === primary && isUsablePendingFocusTarget(primary)) {
		return;
	}

	// Do not steal focus if the user deliberately moved focus to another usable control.
	if (active && !isDocumentFocusLost(doc, active)) {
		return;
	}

	if (isUsablePendingFocusTarget(primary)) {
		primary.focus({ preventScroll: true });
		return;
	}

	const secondary = doc.querySelector(secondarySelector);
	if (isUsablePendingFocusTarget(secondary)) {
		secondary.focus({ preventScroll: true });
	}
}
