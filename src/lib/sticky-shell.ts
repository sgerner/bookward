export const MIN_CLEAR_VIEWPORT_HEIGHT_PX = 160;
export const TOAST_HEADER_GAP_PX = 12;
export const SCROLL_PADDING_BUFFER_PX = 15;

export const ROOT_SCROLL_PADDING_TOP_VAR = '--sticky-shell-scroll-padding-top';
export const ROOT_SCROLL_PADDING_BOTTOM_VAR = '--sticky-shell-scroll-padding-bottom';
export const SHELL_TOAST_TOP_VAR = '--sticky-shell-toast-top';
export const SHELL_SWITCH_SCROLL_MARGIN_VAR = '--sticky-shell-switch-scroll-margin';

export type StickyShellOptions = {
	toastActive?: boolean;
	toastKey?: string;
	viewKey?: string;
};

export type StickyShellMeasurement = {
	viewportHeight: number;
	headerHeight: number;
	mobileNavHeight: number;
	toastHeight: number;
	toastActive: boolean;
};

export type StickyShellMetrics = {
	demoted: boolean;
	clearViewportHeight: number;
	scrollPaddingTopPx: number;
	scrollPaddingBottomPx: number;
	toastTopPx: number;
};

export type NotificationEscapeContext = {
	openReadMenuId?: number | null;
	root?: ParentNode | null;
	activeElement?: Element | null;
};

const shellSyncRegistry = new WeakMap<HTMLElement, () => void>();

export function observeStickyElements(
	elements: Iterable<Element | null | undefined>,
	onSync: () => void,
): () => void {
	onSync();
	if (typeof window === 'undefined') {
		return () => {};
	}
	const observer =
		typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => onSync()) : null;
	if (observer) {
		for (const element of elements) {
			if (element) observer.observe(element, { box: 'border-box' });
		}
	}
	window.addEventListener('resize', onSync);
	return () => {
		observer?.disconnect();
		window.removeEventListener('resize', onSync);
	};
}

export function computeStickyShellMetrics(
	input: StickyShellMeasurement,
): StickyShellMetrics {
	const headerHeight = Math.max(0, input.headerHeight);
	const mobileNavHeight = Math.max(0, input.mobileNavHeight);
	const toastHeight = input.toastActive ? Math.max(0, input.toastHeight) : 0;
	const toastAllowance = toastHeight > 0 ? TOAST_HEADER_GAP_PX + toastHeight : 0;
	const clearViewportHeight =
		input.viewportHeight - (headerHeight + mobileNavHeight + toastAllowance);

	if (clearViewportHeight < MIN_CLEAR_VIEWPORT_HEIGHT_PX) {
		return {
			demoted: true,
			clearViewportHeight,
			scrollPaddingTopPx: 0,
			scrollPaddingBottomPx: 0,
			toastTopPx: 0,
		};
	}

	const toastTopPx = Math.ceil(headerHeight + TOAST_HEADER_GAP_PX);
	const scrollPaddingTopPx =
		toastHeight > 0
			? toastTopPx + Math.ceil(toastHeight) + SCROLL_PADDING_BUFFER_PX
			: headerHeight > 0
				? Math.ceil(headerHeight) + SCROLL_PADDING_BUFFER_PX
				: 0;
	const scrollPaddingBottomPx =
		mobileNavHeight > 0 ? Math.ceil(mobileNavHeight) + SCROLL_PADDING_BUFFER_PX : 0;

	return {
		demoted: false,
		clearViewportHeight,
		scrollPaddingTopPx,
		scrollPaddingBottomPx,
		toastTopPx,
	};
}

function isSelectTarget(value: unknown): boolean {
	if (!value || typeof value !== 'object') return false;
	const candidate = value as {
		tagName?: unknown;
		closest?: (selector: string) => Element | null;
	};
	if (typeof candidate.tagName === 'string' && candidate.tagName.toUpperCase() === 'SELECT') {
		return true;
	}
	if (typeof candidate.closest === 'function') {
		return Boolean(candidate.closest('select'));
	}
	return false;
}

export function canDismissNotificationsOnEscape(
	event: Pick<KeyboardEvent, 'key' | 'defaultPrevented' | 'isComposing' | 'target'>,
	context: NotificationEscapeContext = {},
): boolean {
	if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) {
		return false;
	}
	if (context.openReadMenuId !== undefined && context.openReadMenuId !== null) {
		return false;
	}
	const activeElement =
		context.activeElement !== undefined
			? context.activeElement
			: typeof document !== 'undefined'
				? document.activeElement
				: null;
	if (isSelectTarget(event.target) || isSelectTarget(activeElement)) {
		return false;
	}

	const root =
		context.root !== undefined
			? context.root
			: typeof document !== 'undefined'
				? document
				: null;
	if (root && typeof root.querySelector === 'function') {
		if (root.querySelector('dialog[open]')) return false;
		if (root.querySelector('[data-popover-root][data-popover-open="true"]')) return false;
		try {
			if (root.querySelector(':popover-open')) return false;
		} catch {
			// Ignore environments whose selector engine lacks :popover-open.
		}
	}

	return true;
}

function isElementRendered(element: HTMLElement | null): element is HTMLElement {
	if (!element) return false;
	if (element.hasAttribute('hidden')) return false;
	if (typeof getComputedStyle === 'function') {
		const style = getComputedStyle(element);
		if (style.display === 'none' || style.visibility === 'hidden') {
			return false;
		}
	}
	return true;
}

function measuredHeight(element: HTMLElement | null): number {
	if (!isElementRendered(element)) return 0;
	const rectHeight = element.getBoundingClientRect().height;
	return Number.isFinite(rectHeight) && rectHeight > 0 ? rectHeight : 0;
}

function isLeavingToastChild(element: Element): boolean {
	if (element.hasAttribute('inert')) return true;
	if (element.children && element.children.length > 0) {
		return Array.from(element.children).every((grand) => grand.hasAttribute('inert'));
	}
	return false;
}

function measuredToastHeight(toastStackEl: HTMLElement | null): number {
	if (!isElementRendered(toastStackEl)) return 0;
	if (
		!toastStackEl.hasAttribute('inert') &&
		typeof toastStackEl.querySelector === 'function' &&
		toastStackEl.children &&
		toastStackEl.children.length > 0 &&
		toastStackEl.querySelector('[inert]')
	) {
		const activeChildren = Array.from(toastStackEl.children).filter(
			(child): child is HTMLElement => !isLeavingToastChild(child),
		);
		if (activeChildren.length === 0) return 0;
		const stackStyle =
			typeof getComputedStyle === 'function' ? getComputedStyle(toastStackEl) : null;
		const gapPx = stackStyle ? parseFloat(stackStyle.rowGap || stackStyle.gap || '0') || 0 : 0;
		let total = 0;
		for (const child of activeChildren) {
			if (typeof child.querySelector === 'function' && child.querySelector(':scope > [inert]')) {
				const liveInner = Array.from(child.children).filter(
					(grand): grand is HTMLElement => !grand.hasAttribute('inert'),
				);
				if (liveInner.length > 0) {
					total += Math.max(...liveInner.map((el) => measuredHeight(el)));
					continue;
				}
			}
			total += measuredHeight(child);
		}
		return total + gapPx * Math.max(0, activeChildren.length - 1);
	}
	return measuredHeight(toastStackEl);
}

function resolveFocusedMainElement(params: {
	shellNode: HTMLElement;
	headerEl: HTMLElement | null;
	mobileNavEl: HTMLElement | null;
	toastStackEl: HTMLElement | null;
}): HTMLElement | null {
	const { shellNode, headerEl, mobileNavEl, toastStackEl } = params;
	const active = typeof document !== 'undefined' ? document.activeElement : null;
	if (
		!active ||
		typeof active.getBoundingClientRect !== 'function' ||
		!shellNode.contains(active) ||
		headerEl?.contains(active) ||
		mobileNavEl?.contains(active) ||
		(toastStackEl && toastStackEl.contains(active))
	) {
		return null;
	}
	if (typeof active.closest === 'function') {
		if (
			active.closest('dialog[open]') ||
			active.closest('[data-popover-root][data-popover-open="true"]')
		) {
			return null;
		}
	}

	return active.classList?.contains?.('sr-only') && typeof active.closest === 'function'
		? ((active.closest('label') as HTMLElement | null) ?? (active as HTMLElement))
		: (active as HTMLElement);
}

function computeEffectiveToastTopPx(params: {
	shellNode: HTMLElement;
	headerEl: HTMLElement | null;
	mobileNavEl: HTMLElement | null;
	toastStackEl: HTMLElement | null;
	toastHeight: number;
	metrics: StickyShellMetrics;
	viewportHeight: number;
	mobileNavHeight: number;
}): number {
	const {
		shellNode,
		headerEl,
		mobileNavEl,
		toastStackEl,
		toastHeight,
		metrics,
		viewportHeight,
		mobileNavHeight,
	} = params;
	if (metrics.demoted || !isElementRendered(toastStackEl) || toastHeight <= 0) {
		return metrics.toastTopPx;
	}
	const visualActive = resolveFocusedMainElement({
		shellNode,
		headerEl,
		mobileNavEl,
		toastStackEl,
	});
	if (!visualActive) {
		return metrics.toastTopPx;
	}

	const activeRect = visualActive.getBoundingClientRect();
	const toastRect = toastStackEl.getBoundingClientRect();
	if (
		activeRect.width <= 0 ||
		activeRect.height <= 0 ||
		toastRect.width <= 0 ||
		toastRect.height <= 0
	) {
		return metrics.toastTopPx;
	}

	const restingTop = metrics.toastTopPx;
	const toastHeightPx = Math.ceil(toastHeight);
	const restingBottom = restingTop + toastHeightPx;
	const overlapsX =
		Math.min(activeRect.right + 4, toastRect.right) >
		Math.max(activeRect.left - 4, toastRect.left);
	const overlapsY =
		Math.min(activeRect.bottom + 4, restingBottom) >
		Math.max(activeRect.top - 4, restingTop);

	if (!overlapsX || !overlapsY) {
		return restingTop;
	}

	const belowTop = Math.ceil(activeRect.bottom + TOAST_HEADER_GAP_PX);
	const maxBottom = viewportHeight - Math.ceil(mobileNavHeight) - 8;
	if (belowTop + toastHeightPx <= maxBottom) {
		return belowTop;
	}
	const aboveTop = Math.floor(activeRect.top - TOAST_HEADER_GAP_PX - toastHeightPx);
	if (aboveTop >= restingTop) {
		return aboveTop;
	}
	return belowTop < maxBottom - 24 ? belowTop : restingTop;
}

export function stickyShellToast(node: HTMLElement) {
	const shell =
		typeof node.closest === 'function'
			? node.closest<HTMLElement>('[data-sticky-shell]')
			: null;
	const notify = () => {
		if (shell) shellSyncRegistry.get(shell)?.();
	};
	notify();
	return {
		destroy() {
			notify();
		},
	};
}

export function stickyShell(node: HTMLElement, initialOptions: StickyShellOptions = {}) {
	if (typeof window === 'undefined' || typeof ResizeObserver === 'undefined') {
		return {
			update() {},
			destroy() {},
		};
	}

	let options = initialOptions;
	let observedToastEl: HTMLElement | null = null;

	const rootStyle = document.documentElement.style;

	const clearManagedStyles = () => {
		node.removeAttribute('data-sticky-demoted');
		node.style.removeProperty(SHELL_TOAST_TOP_VAR);
		node.style.removeProperty(SHELL_SWITCH_SCROLL_MARGIN_VAR);
		rootStyle.removeProperty(ROOT_SCROLL_PADDING_TOP_VAR);
		rootStyle.removeProperty(ROOT_SCROLL_PADDING_BOTTOM_VAR);
	};

	const getElements = () => {
		const headerEl = node.querySelector<HTMLElement>(':scope > header');
		const mobileNavEl = node.querySelector<HTMLElement>(
			':scope > nav[aria-label="Mobile navigation"]',
		);
		const toastStackEl = node.querySelector<HTMLElement>('[data-sticky-toast-stack]');
		return { headerEl, mobileNavEl, toastStackEl };
	};

	let observer: ResizeObserver | null = null;
	let previousDemoted = false;
	let previousScrollPaddingTopPx = 0;

	const sync = () => {
		const viewportHeight = window.innerHeight;
		if (!Number.isFinite(viewportHeight) || viewportHeight <= 0) {
			return;
		}
		const { headerEl, mobileNavEl, toastStackEl } = getElements();
		if (toastStackEl !== observedToastEl) {
			if (observedToastEl) observer?.unobserve(observedToastEl);
			observedToastEl = toastStackEl;
			if (observedToastEl) observer?.observe(observedToastEl, { box: 'border-box' });
		}

		const headerHeight = measuredHeight(headerEl);
		const mobileNavHeight = measuredHeight(mobileNavEl);
		const toastActive =
			options.toastActive !== undefined ? options.toastActive : Boolean(toastStackEl);
		const toastHeight = toastActive ? measuredToastHeight(toastStackEl) : 0;

		if (
			headerHeight === 0 &&
			mobileNavHeight === 0 &&
			toastHeight === 0 &&
			isElementRendered(headerEl)
		) {
			return;
		}

		const metrics = computeStickyShellMetrics({
			viewportHeight,
			headerHeight,
			mobileNavHeight,
			toastHeight,
			toastActive,
		});

		if (metrics.demoted) {
			previousDemoted = true;
			previousScrollPaddingTopPx = 0;
			node.setAttribute('data-sticky-demoted', 'true');
			node.style.removeProperty(SHELL_TOAST_TOP_VAR);
			node.style.setProperty(SHELL_SWITCH_SCROLL_MARGIN_VAR, '0px');
			rootStyle.setProperty(ROOT_SCROLL_PADDING_TOP_VAR, '0px');
			rootStyle.setProperty(ROOT_SCROLL_PADDING_BOTTOM_VAR, '0px');
			return;
		}

		const shouldKeepFocusedMainClear =
			previousDemoted || metrics.scrollPaddingTopPx > previousScrollPaddingTopPx;
		const focusedMainEl = shouldKeepFocusedMainClear
			? resolveFocusedMainElement({
					shellNode: node,
					headerEl,
					mobileNavEl,
					toastStackEl,
				})
			: null;
		const beforeFocusRect = focusedMainEl ? focusedMainEl.getBoundingClientRect() : null;
		const wasFocusOnScreen =
			beforeFocusRect !== null &&
			beforeFocusRect.width > 0 &&
			beforeFocusRect.height > 0 &&
			beforeFocusRect.bottom > 0 &&
			beforeFocusRect.top < viewportHeight;

		previousDemoted = false;
		previousScrollPaddingTopPx = metrics.scrollPaddingTopPx;
		node.removeAttribute('data-sticky-demoted');
		node.style.setProperty(SHELL_SWITCH_SCROLL_MARGIN_VAR, '0px');

		rootStyle.setProperty(
			ROOT_SCROLL_PADDING_TOP_VAR,
			metrics.scrollPaddingTopPx > 0
				? `calc(${metrics.scrollPaddingTopPx}px + env(safe-area-inset-top, 0px))`
				: '0px',
		);
		rootStyle.setProperty(
			ROOT_SCROLL_PADDING_BOTTOM_VAR,
			metrics.scrollPaddingBottomPx > 0 ? `${metrics.scrollPaddingBottomPx}px` : '0px',
		);

		if (
			wasFocusOnScreen &&
			focusedMainEl &&
			typeof window.scrollBy === 'function' &&
			(window.scrollY ?? 0) > 0
		) {
			const afterFocusRect = focusedMainEl.getBoundingClientRect();
			const topObstructionPx =
				toastActive && toastHeight > 0
					? metrics.toastTopPx + Math.ceil(toastHeight)
					: Math.ceil(headerHeight);
			if (afterFocusRect.height > 0 && afterFocusRect.top < topObstructionPx) {
				window.scrollBy(0, Math.floor(afterFocusRect.top - metrics.scrollPaddingTopPx));
			}
		}

		const effectiveToastTopPx = computeEffectiveToastTopPx({
			shellNode: node,
			headerEl,
			mobileNavEl,
			toastStackEl: toastActive ? toastStackEl : null,
			toastHeight,
			metrics,
			viewportHeight,
			mobileNavHeight,
		});

		node.style.setProperty(
			SHELL_TOAST_TOP_VAR,
			`calc(${effectiveToastTopPx}px + env(safe-area-inset-top, 0px))`,
		);
	};

	const { headerEl, mobileNavEl, toastStackEl } = getElements();
	observer = new ResizeObserver(() => sync());
	if (headerEl) observer.observe(headerEl, { box: 'border-box' });
	if (mobileNavEl) observer.observe(mobileNavEl, { box: 'border-box' });
	if (toastStackEl) {
		observedToastEl = toastStackEl;
		observer.observe(toastStackEl, { box: 'border-box' });
	}

	const onFocusChange = () => {
		if (options.toastActive || observedToastEl) {
			sync();
		}
	};

	shellSyncRegistry.set(node, sync);
	sync();
	window.addEventListener('resize', sync);
	node.addEventListener('focusin', onFocusChange);
	node.addEventListener('focusout', onFocusChange);

	return {
		update(nextOptions: StickyShellOptions = {}) {
			options = nextOptions;
			sync();
		},
		destroy() {
			observer?.disconnect();
			observer = null;
			observedToastEl = null;
			shellSyncRegistry.delete(node);
			window.removeEventListener('resize', sync);
			node.removeEventListener('focusin', onFocusChange);
			node.removeEventListener('focusout', onFocusChange);
			clearManagedStyles();
		},
	};
}
