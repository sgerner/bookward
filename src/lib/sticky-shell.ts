import { motionScrollBehavior, type MatchMediaTarget } from './motion.js';

export const MIN_CLEAR_VIEWPORT_HEIGHT_PX = 160;
export const SHORT_VIEWPORT_MEDIA_QUERY = '(max-height: 20rem)';
export const TOAST_EDGE_GAP_PX = 12;
export const SCROLL_PADDING_BUFFER_PX = 15;
export const INNER_SCROLLPORT_MIN_PADDING_PX = 16;

export const STICKY_DEMOTED_ATTR = 'data-sticky-demoted';
export const ROOT_SCROLL_PADDING_TOP_VAR = '--sticky-shell-scroll-padding-top';
export const ROOT_SCROLL_PADDING_BOTTOM_VAR = '--sticky-shell-scroll-padding-bottom';
export const MAIN_SCROLL_PADDING_TOP_VAR = '--sticky-shell-main-scroll-padding-top';
export const MAIN_SCROLL_PADDING_BOTTOM_VAR = '--sticky-shell-main-scroll-padding-bottom';
export const SHELL_TOAST_BOTTOM_VAR = '--sticky-shell-toast-bottom';
export const SHELL_TOAST_CLEARANCE_VAR = '--sticky-shell-toast-clearance';
export const SHELL_HEADER_BOTTOM_VAR = '--sticky-shell-header-bottom';
export const SHELL_NAV_TOP_VAR = '--sticky-shell-nav-top';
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
	shortViewport?: boolean;
};

export type StickyShellMetrics = {
	demoted: boolean;
	clearViewportHeight: number;
	scrollPaddingTopPx: number;
	scrollPaddingBottomPx: number;
	/** Gap between the viewport bottom and the toast stack. */
	toastOffsetPx: number;
};

export type InnerScrollportMeasurement = {
	scrollportTop: number;
	scrollportBottom: number;
	scrollportHeight: number;
	topObstructionBottom: number;
	bottomObstructionTop: number;
	demoted: boolean;
};

export type InnerScrollportPadding = {
	scrollPaddingTopPx: number;
	scrollPaddingBottomPx: number;
};

export type StickyShellSnapshot = {
	demoted: boolean;
	viewportHeight: number;
	headerHeight: number;
	headerBottom: number;
	mobileNavHeight: number;
	mobileNavTop: number;
	toastActive: boolean;
	toastHeight: number;
	scrollPaddingTopPx: number;
	scrollPaddingBottomPx: number;
	mainScrollPaddingTopPx: number;
	mainScrollPaddingBottomPx: number;
};

export type NotificationEscapeContext = {
	openReadMenuId?: number | null;
	root?: ParentNode | null;
	activeElement?: Element | null;
};

type ShellController = {
	sync: () => StickyShellSnapshot | null;
	getSnapshot: () => StickyShellSnapshot | null;
	subscribe: (listener: (snapshot: StickyShellSnapshot) => void) => () => void;
	withSuppressedFocusAutoScroll: (fn: () => void) => void;
};

const shellRegistry = new WeakMap<HTMLElement, ShellController>();

function resolveShellElement(target?: Element | Document | null): HTMLElement | null {
	if (target && typeof target === 'object') {
		const elementCandidate = target as Partial<HTMLElement>;
		if (
			typeof elementCandidate.hasAttribute === 'function' &&
			elementCandidate.hasAttribute('data-sticky-shell')
		) {
			return target as HTMLElement;
		}
		if (typeof elementCandidate.closest === 'function') {
			const ancestor = elementCandidate.closest<HTMLElement>('[data-sticky-shell]');
			if (ancestor) return ancestor;
		}
		if ('querySelector' in target && typeof target.querySelector === 'function') {
			const descendant = target.querySelector<HTMLElement>('[data-sticky-shell]');
			if (descendant) return descendant;
		}
	}
	if (typeof document !== 'undefined' && typeof document.querySelector === 'function') {
		return document.querySelector<HTMLElement>('[data-sticky-shell]');
	}
	return null;
}

export function observeStickyElements(
	elements: Iterable<Element | null | undefined>,
	onSync: () => void,
): () => void {
	let disposed = false;
	const notify = () => {
		if (!disposed) onSync();
	};
	notify();
	if (typeof window === 'undefined') {
		return () => {
			disposed = true;
		};
	}
	const observer =
		typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => notify()) : null;
	if (observer) {
		for (const element of elements) {
			if (element) observer.observe(element, { box: 'border-box' });
		}
	}
	const visualViewport = window.visualViewport;
	window.addEventListener('resize', notify);
	visualViewport?.addEventListener('resize', notify);
	return () => {
		disposed = true;
		observer?.disconnect();
		window.removeEventListener('resize', notify);
		visualViewport?.removeEventListener('resize', notify);
	};
}

export function computeStickyShellMetrics(
	input: StickyShellMeasurement,
): StickyShellMetrics {
	const headerHeight = Math.max(0, input.headerHeight);
	const mobileNavHeight = Math.max(0, input.mobileNavHeight);
	const toastHeight = input.toastActive ? Math.max(0, input.toastHeight) : 0;
	const toastAllowance = toastHeight > 0 ? TOAST_EDGE_GAP_PX + toastHeight : 0;
	const clearViewportHeight =
		input.viewportHeight - (headerHeight + mobileNavHeight + toastAllowance);

	if (input.shortViewport || clearViewportHeight < MIN_CLEAR_VIEWPORT_HEIGHT_PX) {
		return {
			demoted: true,
			clearViewportHeight,
			scrollPaddingTopPx: 0,
			scrollPaddingBottomPx: 0,
			toastOffsetPx: 0,
		};
	}

	const toastOffsetPx = Math.ceil(mobileNavHeight + TOAST_EDGE_GAP_PX);
	const scrollPaddingTopPx =
		headerHeight > 0 ? Math.ceil(headerHeight) + SCROLL_PADDING_BUFFER_PX : 0;
	const scrollPaddingBottomPx =
		toastHeight > 0
			? toastOffsetPx + Math.ceil(toastHeight) + SCROLL_PADDING_BUFFER_PX
			: mobileNavHeight > 0
				? Math.ceil(mobileNavHeight) + SCROLL_PADDING_BUFFER_PX
				: 0;

	return {
		demoted: false,
		clearViewportHeight,
		scrollPaddingTopPx,
		scrollPaddingBottomPx,
		toastOffsetPx,
	};
}

export function computeInnerScrollportPadding(
	input: InnerScrollportMeasurement,
): InnerScrollportPadding {
	if (input.demoted) {
		return {
			scrollPaddingTopPx: 0,
			scrollPaddingBottomPx: 0,
		};
	}
	const maxPadding =
		input.scrollportHeight > 0 ? Math.floor(input.scrollportHeight * 0.5) : Infinity;
	const topIntrusion = Math.max(0, input.topObstructionBottom - input.scrollportTop);
	const rawTop =
		topIntrusion > 0
			? Math.ceil(topIntrusion + SCROLL_PADDING_BUFFER_PX)
			: INNER_SCROLLPORT_MIN_PADDING_PX;
	const bottomIntrusion = Math.max(0, input.scrollportBottom - input.bottomObstructionTop);
	const rawBottom =
		bottomIntrusion > 0
			? Math.ceil(bottomIntrusion + SCROLL_PADDING_BUFFER_PX)
			: INNER_SCROLLPORT_MIN_PADDING_PX;

	return {
		scrollPaddingTopPx: Math.min(rawTop, maxPadding),
		scrollPaddingBottomPx: Math.min(rawBottom, maxPadding),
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
			// A closing modal is an inert popover while it fades out.
			if (root.querySelector(':popover-open:not([inert])')) return false;
		} catch {
			// Ignore environments whose selector engine lacks :popover-open.
		}
	}

	return true;
}

function isElementRendered(element: HTMLElement | null): element is HTMLElement {
	if (!element) return false;
	if (element.hasAttribute?.('hidden')) return false;
	if (typeof getComputedStyle === 'function') {
		const style = getComputedStyle(element);
		if (style.display === 'none' || style.visibility === 'hidden') {
			return false;
		}
	}
	return true;
}

function isScrollableElement(element: HTMLElement | null): element is HTMLElement {
	if (!element || typeof getComputedStyle !== 'function') return false;
	const overflowY = getComputedStyle(element).overflowY;
	return overflowY === 'auto' || overflowY === 'scroll';
}

function isShortViewportHeight(viewportHeight: number): boolean {
	if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
		try {
			return Boolean(window.matchMedia(SHORT_VIEWPORT_MEDIA_QUERY)?.matches);
		} catch {
			// Fall back to pixel height comparison below.
		}
	}
	return viewportHeight <= 320;
}

function measuredHeight(element: HTMLElement | null): number {
	if (!isElementRendered(element)) return 0;
	const rectHeight = element.getBoundingClientRect().height;
	return Number.isFinite(rectHeight) && rectHeight > 0 ? rectHeight : 0;
}

function isLeavingToastChild(element: Element): boolean {
	if (element.hasAttribute?.('inert')) return true;
	if (element.children && element.children.length > 0) {
		return Array.from(element.children).every((grand) => grand.hasAttribute?.('inert'));
	}
	return false;
}

function getActiveToastChildren(toastStackEl: HTMLElement | null): HTMLElement[] {
	if (!toastStackEl?.children || toastStackEl.children.length === 0) return [];
	return Array.from(toastStackEl.children).filter(
		(child): child is HTMLElement => !isLeavingToastChild(child),
	);
}

function measuredToastHeight(toastStackEl: HTMLElement | null): number {
	if (!isElementRendered(toastStackEl)) return 0;
	if (
		!toastStackEl.hasAttribute?.('inert') &&
		typeof toastStackEl.querySelector === 'function' &&
		toastStackEl.children &&
		toastStackEl.children.length > 0 &&
		toastStackEl.querySelector('[inert]')
	) {
		const activeChildren = getActiveToastChildren(toastStackEl);
		if (activeChildren.length === 0) return 0;
		const stackStyle =
			typeof getComputedStyle === 'function' ? getComputedStyle(toastStackEl) : null;
		const gapPx = stackStyle ? parseFloat(stackStyle.rowGap || stackStyle.gap || '0') || 0 : 0;
		let total = 0;
		for (const child of activeChildren) {
			if (typeof child.querySelector === 'function' && child.querySelector(':scope > [inert]')) {
				const liveInner = Array.from(child.children).filter(
					(grand): grand is HTMLElement => !grand.hasAttribute?.('inert'),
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

function overlapsHorizontally(a: DOMRect, b: DOMRect): boolean {
	return Math.min(a.right + 4, b.right) > Math.max(a.left - 4, b.left);
}

function ensureFocusedMainElementClear(params: {
	focusedMainEl: HTMLElement;
	mainEl: HTMLElement | null;
	toastStackEl: HTMLElement | null;
	metrics: StickyShellMetrics;
	innerPadding: InnerScrollportPadding | null;
	headerHeight: number;
	mobileNavHeight: number;
	toastHeight: number;
	viewportHeight: number;
	allowOffscreenFocusJump: boolean;
}): void {
	const {
		focusedMainEl,
		mainEl,
		toastStackEl,
		metrics,
		innerPadding,
		headerHeight,
		mobileNavHeight,
		toastHeight,
		viewportHeight,
		allowOffscreenFocusJump,
	} = params;
	if (metrics.demoted || focusedMainEl === mainEl) return;

	const focusRect = focusedMainEl.getBoundingClientRect();
	if (focusRect.width <= 0 || focusRect.height <= 0) return;

	const wasOnScreen = focusRect.bottom > 0 && focusRect.top < viewportHeight;
	if (!wasOnScreen && !allowOffscreenFocusJump) return;

	// The toast only fills the right corner, so controls beside it need no scrolling.
	const behindToast =
		toastHeight > 0 &&
		toastStackEl !== null &&
		overlapsHorizontally(focusRect, toastStackEl.getBoundingClientRect());
	const topObstructionBottom = Math.ceil(headerHeight);
	const bottomObstructionTop =
		viewportHeight -
		(behindToast
			? metrics.toastOffsetPx + Math.ceil(toastHeight)
			: Math.ceil(mobileNavHeight));

	if (mainEl && innerPadding && isScrollableElement(mainEl)) {
		const mainRect = mainEl.getBoundingClientRect();
		const scrollTop = mainEl.scrollTop ?? 0;
		const maxScrollTop = Math.max(0, (mainEl.scrollHeight ?? 0) - (mainEl.clientHeight ?? 0));
		const effectiveTopObstruction = Math.max(mainRect.top, topObstructionBottom);
		const targetClearTop = mainRect.top + innerPadding.scrollPaddingTopPx;
		const bottomLimit = Math.min(mainRect.bottom, bottomObstructionTop);
		const targetClearBottom = bottomLimit - SCROLL_PADDING_BUFFER_PX;

		if (focusRect.top < effectiveTopObstruction && scrollTop > 0) {
			const delta = Math.max(-scrollTop, Math.floor(focusRect.top - targetClearTop));
			if (delta < 0) mainEl.scrollTop = scrollTop + delta;
			return;
		}
		if (focusRect.bottom > bottomLimit && scrollTop < maxScrollTop) {
			const maxDownward = Math.max(0, Math.floor(focusRect.top - targetClearTop));
			const neededDownward = Math.ceil(focusRect.bottom - targetClearBottom);
			const delta = Math.min(maxScrollTop - scrollTop, maxDownward, neededDownward);
			if (delta > 0) mainEl.scrollTop = scrollTop + delta;
		}
		return;
	}

	if (typeof window === 'undefined' || typeof window.scrollBy !== 'function') return;
	const scrollY = window.scrollY ?? 0;
	const targetClearTop = metrics.scrollPaddingTopPx;
	if (focusRect.top < topObstructionBottom && scrollY > 0) {
		const delta = Math.max(-scrollY, Math.floor(focusRect.top - targetClearTop));
		if (delta < 0) {
			window.scrollBy(0, delta);
		}
		return;
	}

	const hasBottomObstruction =
		behindToast || mobileNavHeight > 0 || focusRect.top >= viewportHeight;
	if (hasBottomObstruction && focusRect.bottom > bottomObstructionTop) {
		const targetClearBottom = bottomObstructionTop - SCROLL_PADDING_BUFFER_PX;
		const maxDownward = Math.max(0, Math.floor(focusRect.top - targetClearTop));
		const neededDownward = Math.ceil(focusRect.bottom - targetClearBottom);
		const delta = Math.min(maxDownward, neededDownward);
		if (delta > 0) {
			window.scrollBy(0, delta);
		}
	}
}

/** Lifts the toast off a focused control that scrolling could not clear. */
function computeEffectiveToastOffsetPx(params: {
	shellNode: HTMLElement;
	headerEl: HTMLElement | null;
	mobileNavEl: HTMLElement | null;
	toastStackEl: HTMLElement | null;
	toastHeight: number;
	metrics: StickyShellMetrics;
	viewportHeight: number;
	headerHeight: number;
}): number {
	const {
		shellNode,
		headerEl,
		mobileNavEl,
		toastStackEl,
		toastHeight,
		metrics,
		viewportHeight,
		headerHeight,
	} = params;
	const restingOffset = metrics.toastOffsetPx;
	if (metrics.demoted || !isElementRendered(toastStackEl) || toastHeight <= 0) {
		return restingOffset;
	}
	const visualActive = resolveFocusedMainElement({
		shellNode,
		headerEl,
		mobileNavEl,
		toastStackEl,
	});
	if (!visualActive) return restingOffset;

	const activeRect = visualActive.getBoundingClientRect();
	const toastRect = toastStackEl.getBoundingClientRect();
	if (
		activeRect.width <= 0 ||
		activeRect.height <= 0 ||
		toastRect.width <= 0 ||
		toastRect.height <= 0
	) {
		return restingOffset;
	}

	const toastHeightPx = Math.ceil(toastHeight);
	const restingBottom = viewportHeight - restingOffset;
	const restingTop = restingBottom - toastHeightPx;
	const overlapsY =
		Math.min(activeRect.bottom + 4, restingBottom) > Math.max(activeRect.top - 4, restingTop);
	if (!overlapsY || !overlapsHorizontally(activeRect, toastRect)) return restingOffset;

	const aboveBottom = Math.floor(activeRect.top - TOAST_EDGE_GAP_PX);
	const fitsBelowHeader = aboveBottom - toastHeightPx >= headerHeight + 8;
	return fitsBelowHeader ? viewportHeight - aboveBottom : restingOffset;
}

export function syncStickyShell(target?: Element | Document | null): StickyShellSnapshot | null {
	const shell = resolveShellElement(target);
	if (!shell) return null;
	return shellRegistry.get(shell)?.sync() ?? null;
}

export function subscribeStickyShell(
	target: Element | null | undefined,
	listener: (snapshot: StickyShellSnapshot) => void,
): () => void {
	const shell = resolveShellElement(target ?? null);
	const controller = shell ? shellRegistry.get(shell) : undefined;
	if (controller) {
		return controller.subscribe(listener);
	}

	if (typeof window === 'undefined') {
		return () => {};
	}
	const fallbackHeader =
		(target && typeof target.closest === 'function' ? target.closest('header') : null) ??
		(typeof document !== 'undefined' && typeof document.querySelector === 'function'
			? document.querySelector<HTMLElement>('[data-sticky-shell] > header')
			: null);
	if (!fallbackHeader) {
		return () => {};
	}

	return observeStickyElements([fallbackHeader], () => {
		const viewportHeight = window.innerHeight || 0;
		const shortViewport = isShortViewportHeight(viewportHeight);
		const headerStyle =
			typeof getComputedStyle === 'function' ? getComputedStyle(fallbackHeader) : null;
		const isStickyHeader =
			!shortViewport &&
			(headerStyle?.position === 'sticky' || headerStyle?.position === 'fixed');
		const headerRect = fallbackHeader.getBoundingClientRect();
		const headerHeight = isStickyHeader ? Math.max(0, headerRect.height) : 0;
		const headerBottom = isStickyHeader ? Math.max(0, headerRect.bottom) : 0;
		const metrics = computeStickyShellMetrics({
			viewportHeight,
			headerHeight,
			mobileNavHeight: 0,
			toastHeight: 0,
			toastActive: false,
			shortViewport: !isStickyHeader || shortViewport,
		});
		listener({
			demoted: metrics.demoted,
			viewportHeight,
			headerHeight,
			headerBottom,
			mobileNavHeight: 0,
			mobileNavTop: viewportHeight,
			toastActive: false,
			toastHeight: 0,
			scrollPaddingTopPx: metrics.scrollPaddingTopPx,
			scrollPaddingBottomPx: metrics.scrollPaddingBottomPx,
			mainScrollPaddingTopPx: 0,
			mainScrollPaddingBottomPx: 0,
		});
	});
}

export function resetStickyShellScrollTop(target?: Element | Document | null): void {
	const shell = resolveShellElement(target);
	const mainEl =
		shell?.querySelector<HTMLElement>('#main-content') ??
		(typeof document !== 'undefined' && typeof document.getElementById === 'function'
			? (document.getElementById('main-content') as HTMLElement | null)
			: null);
	if (mainEl) {
		mainEl.scrollTop = 0;
	}
	if (typeof window !== 'undefined' && typeof window.scrollTo === 'function') {
		window.scrollTo(0, 0);
	}
}

export function scrollIntoStickyShellView(
	element: HTMLElement | null | undefined,
	options: {
		behavior?: ScrollBehavior;
		focus?: boolean;
		win?: MatchMediaTarget;
	} = {},
): boolean {
	if (!element) return false;
	const shell = resolveShellElement(element);
	const controller = shell ? shellRegistry.get(shell) : undefined;
	controller?.sync();

	const behavior = options.behavior ?? motionScrollBehavior(options.win);
	if (typeof element.scrollIntoView === 'function') {
		element.scrollIntoView({ behavior, block: 'start' });
	}
	if (options.focus !== false && typeof element.focus === 'function') {
		const focusNow = () => element.focus({ preventScroll: true });
		if (behavior === 'smooth' && controller) {
			controller.withSuppressedFocusAutoScroll(focusNow);
		} else {
			focusNow();
		}
	}
	return true;
}

export function stickyShellToast(node: HTMLElement) {
	const shell =
		typeof node.closest === 'function'
			? node.closest<HTMLElement>('[data-sticky-shell]')
			: null;
	const notify = () => {
		if (shell) shellRegistry.get(shell)?.sync();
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
	let destroyed = false;
	let focusEventPending = false;
	let suppressFocusAutoScroll = false;
	const observedElements = new Set<Element>();
	const subscribers = new Set<(snapshot: StickyShellSnapshot) => void>();
	let latestSnapshot: StickyShellSnapshot | null = null;

	const rootStyle = document.documentElement.style;

	const clearManagedStyles = () => {
		node.removeAttribute(STICKY_DEMOTED_ATTR);
		node.style.removeProperty(SHELL_TOAST_BOTTOM_VAR);
		node.style.removeProperty(SHELL_TOAST_CLEARANCE_VAR);
		node.style.removeProperty(SHELL_HEADER_BOTTOM_VAR);
		node.style.removeProperty(SHELL_NAV_TOP_VAR);
		node.style.removeProperty(SHELL_SWITCH_SCROLL_MARGIN_VAR);
		node.style.removeProperty(MAIN_SCROLL_PADDING_TOP_VAR);
		node.style.removeProperty(MAIN_SCROLL_PADDING_BOTTOM_VAR);
		rootStyle.removeProperty(ROOT_SCROLL_PADDING_TOP_VAR);
		rootStyle.removeProperty(ROOT_SCROLL_PADDING_BOTTOM_VAR);
	};

	const getElements = () => {
		const headerEl = node.querySelector<HTMLElement>(':scope > header');
		const mainEl = node.querySelector<HTMLElement>('#main-content');
		const mobileNavEl = node.querySelector<HTMLElement>(
			':scope > nav[aria-label="Mobile navigation"]',
		);
		const toastStackEl = node.querySelector<HTMLElement>('[data-sticky-toast-stack]');
		return { headerEl, mainEl, mobileNavEl, toastStackEl };
	};

	let observer: ResizeObserver | null = null;
	let previousDemoted = false;
	let previousScrollPaddingTopPx = 0;
	let previousScrollPaddingBottomPx = 0;
	let previousMainScrollPaddingBottomPx = 0;

	const reconcileObservedElements = (params: {
		headerEl: HTMLElement | null;
		mainEl: HTMLElement | null;
		mobileNavEl: HTMLElement | null;
		toastStackEl: HTMLElement | null;
	}) => {
		if (!observer) return;
		const nextObserved = new Set<Element>();
		if (params.headerEl) nextObserved.add(params.headerEl);
		if (params.mainEl) nextObserved.add(params.mainEl);
		if (params.mobileNavEl) nextObserved.add(params.mobileNavEl);
		if (params.toastStackEl) {
			nextObserved.add(params.toastStackEl);
			for (const child of getActiveToastChildren(params.toastStackEl)) {
				nextObserved.add(child);
			}
		}

		for (const existing of observedElements) {
			if (!nextObserved.has(existing)) {
				observer.unobserve(existing);
				observedElements.delete(existing);
			}
		}
		for (const candidate of nextObserved) {
			if (!observedElements.has(candidate)) {
				observer.observe(candidate, { box: 'border-box' });
				observedElements.add(candidate);
			}
		}
	};

	const publishSnapshot = (snapshot: StickyShellSnapshot) => {
		latestSnapshot = snapshot;
		for (const subscriber of subscribers) {
			subscriber(snapshot);
		}
	};

	const sync = (): StickyShellSnapshot | null => {
		if (destroyed) return null;
		const viewportHeight = window.innerHeight;
		if (!Number.isFinite(viewportHeight) || viewportHeight <= 0) {
			return latestSnapshot;
		}
		const { headerEl, mainEl, mobileNavEl, toastStackEl } = getElements();
		reconcileObservedElements({ headerEl, mainEl, mobileNavEl, toastStackEl });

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
			return latestSnapshot;
		}

		const shortViewport = isShortViewportHeight(viewportHeight);
		const metrics = computeStickyShellMetrics({
			viewportHeight,
			headerHeight,
			mobileNavHeight,
			toastHeight,
			toastActive,
			shortViewport,
		});

		if (metrics.demoted) {
			previousDemoted = true;
			previousScrollPaddingTopPx = 0;
			previousScrollPaddingBottomPx = 0;
			previousMainScrollPaddingBottomPx = 0;
			node.setAttribute(STICKY_DEMOTED_ATTR, 'true');
			node.style.removeProperty(SHELL_TOAST_BOTTOM_VAR);
			node.style.removeProperty(SHELL_TOAST_CLEARANCE_VAR);
			node.style.setProperty(SHELL_HEADER_BOTTOM_VAR, '0px');
			node.style.setProperty(SHELL_NAV_TOP_VAR, `${Math.round(viewportHeight)}px`);
			node.style.setProperty(SHELL_SWITCH_SCROLL_MARGIN_VAR, '0px');
			node.style.setProperty(MAIN_SCROLL_PADDING_TOP_VAR, '0px');
			node.style.setProperty(MAIN_SCROLL_PADDING_BOTTOM_VAR, '0px');
			rootStyle.setProperty(ROOT_SCROLL_PADDING_TOP_VAR, '0px');
			rootStyle.setProperty(ROOT_SCROLL_PADDING_BOTTOM_VAR, '0px');

			const demotedSnapshot: StickyShellSnapshot = {
				demoted: true,
				viewportHeight,
				headerHeight,
				headerBottom: 0,
				mobileNavHeight,
				mobileNavTop: viewportHeight,
				toastActive,
				toastHeight,
				scrollPaddingTopPx: 0,
				scrollPaddingBottomPx: 0,
				mainScrollPaddingTopPx: 0,
				mainScrollPaddingBottomPx: 0,
			};
			publishSnapshot(demotedSnapshot);
			return demotedSnapshot;
		}

		const headerRect = isElementRendered(headerEl) ? headerEl.getBoundingClientRect() : null;
		const headerBottom = headerRect ? Math.max(0, headerRect.bottom) : headerHeight;
		const mobileNavRect = isElementRendered(mobileNavEl)
			? mobileNavEl.getBoundingClientRect()
			: null;
		const mobileNavTop =
			mobileNavHeight > 0 && mobileNavRect
				? Math.min(viewportHeight, Math.max(0, mobileNavRect.top))
				: viewportHeight;

		const mainIsScrollport = isScrollableElement(mainEl);
		let innerPadding: InnerScrollportPadding | null = null;
		if (mainEl && mainIsScrollport && typeof mainEl.getBoundingClientRect === 'function') {
			const mainRect = mainEl.getBoundingClientRect();
			const mainHeight = mainEl.clientHeight || Math.max(0, mainRect.height);
			const navStyle =
				mobileNavEl && typeof getComputedStyle === 'function'
					? getComputedStyle(mobileNavEl)
					: null;
			const bottomObstructionTop =
				toastHeight > 0
					? viewportHeight - metrics.toastOffsetPx - Math.ceil(toastHeight)
					: mobileNavHeight > 0 && navStyle?.position !== 'static'
						? mobileNavTop
						: mainRect.bottom;
			innerPadding = computeInnerScrollportPadding({
				scrollportTop: mainRect.top,
				scrollportBottom: mainRect.bottom,
				scrollportHeight: mainHeight,
				topObstructionBottom: Math.ceil(headerHeight),
				bottomObstructionTop,
				demoted: false,
			});
		}

		const clearanceGrew =
			previousDemoted ||
			metrics.scrollPaddingTopPx > previousScrollPaddingTopPx ||
			metrics.scrollPaddingBottomPx > previousScrollPaddingBottomPx ||
			(innerPadding !== null &&
				innerPadding.scrollPaddingBottomPx > previousMainScrollPaddingBottomPx);
		const shouldKeepFocusedMainClear =
			!suppressFocusAutoScroll && (focusEventPending || clearanceGrew);
		const focusedMainEl = shouldKeepFocusedMainClear
			? resolveFocusedMainElement({
					shellNode: node,
					headerEl,
					mobileNavEl,
					toastStackEl,
				})
			: null;

		previousDemoted = false;
		previousScrollPaddingTopPx = metrics.scrollPaddingTopPx;
		previousScrollPaddingBottomPx = metrics.scrollPaddingBottomPx;
		previousMainScrollPaddingBottomPx = innerPadding?.scrollPaddingBottomPx ?? 0;

		node.removeAttribute(STICKY_DEMOTED_ATTR);
		node.style.setProperty(
			SHELL_TOAST_CLEARANCE_VAR,
			toastHeight > 0 ? `${TOAST_EDGE_GAP_PX + Math.ceil(toastHeight)}px` : '0px',
		);
		node.style.setProperty(SHELL_HEADER_BOTTOM_VAR, `${Math.ceil(headerBottom)}px`);
		node.style.setProperty(SHELL_NAV_TOP_VAR, `${Math.floor(mobileNavTop)}px`);
		node.style.setProperty(SHELL_SWITCH_SCROLL_MARGIN_VAR, '0px');
		if (innerPadding) {
			node.style.setProperty(
				MAIN_SCROLL_PADDING_TOP_VAR,
				`${innerPadding.scrollPaddingTopPx}px`,
			);
			node.style.setProperty(
				MAIN_SCROLL_PADDING_BOTTOM_VAR,
				`${innerPadding.scrollPaddingBottomPx}px`,
			);
		} else {
			node.style.removeProperty(MAIN_SCROLL_PADDING_TOP_VAR);
			node.style.removeProperty(MAIN_SCROLL_PADDING_BOTTOM_VAR);
		}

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

		if (focusedMainEl) {
			ensureFocusedMainElementClear({
				focusedMainEl,
				mainEl,
				toastStackEl,
				metrics,
				innerPadding,
				headerHeight,
				mobileNavHeight,
				toastHeight,
				viewportHeight,
				allowOffscreenFocusJump: focusEventPending,
			});
		}

		const toastOffsetPx = computeEffectiveToastOffsetPx({
			shellNode: node,
			headerEl,
			mobileNavEl,
			toastStackEl: toastActive ? toastStackEl : null,
			toastHeight,
			metrics,
			viewportHeight,
			headerHeight,
		});

		node.style.setProperty(
			SHELL_TOAST_BOTTOM_VAR,
			// The mobile nav's measured height already includes the safe area.
			mobileNavHeight > 0
				? `${toastOffsetPx}px`
				: `calc(${toastOffsetPx}px + env(safe-area-inset-bottom, 0px))`,
		);

		const snapshot: StickyShellSnapshot = {
			demoted: false,
			viewportHeight,
			headerHeight,
			headerBottom,
			mobileNavHeight,
			mobileNavTop,
			toastActive,
			toastHeight,
			scrollPaddingTopPx: metrics.scrollPaddingTopPx,
			scrollPaddingBottomPx: metrics.scrollPaddingBottomPx,
			mainScrollPaddingTopPx: innerPadding?.scrollPaddingTopPx ?? 0,
			mainScrollPaddingBottomPx: innerPadding?.scrollPaddingBottomPx ?? 0,
		};
		publishSnapshot(snapshot);
		return snapshot;
	};

	const controller: ShellController = {
		sync,
		getSnapshot: () => latestSnapshot,
		subscribe(listener) {
			if (destroyed) return () => {};
			subscribers.add(listener);
			const current = latestSnapshot ?? sync();
			if (current) listener(current);
			return () => {
				subscribers.delete(listener);
			};
		},
		withSuppressedFocusAutoScroll(fn) {
			const previous = suppressFocusAutoScroll;
			suppressFocusAutoScroll = true;
			try {
				fn();
			} finally {
				suppressFocusAutoScroll = previous;
			}
		},
	};

	observer = new ResizeObserver(() => {
		if (!destroyed) sync();
	});

	const onResize = () => {
		if (!destroyed) sync();
	};
	const onFocusIn = () => {
		if (destroyed) return;
		focusEventPending = true;
		try {
			sync();
		} finally {
			focusEventPending = false;
		}
	};
	const onFocusOut = () => {
		if (destroyed) return;
		if (options.toastActive || node.querySelector('[data-sticky-toast-stack]')) {
			sync();
		}
	};

	const visualViewport = window.visualViewport;
	shellRegistry.set(node, controller);
	sync();
	window.addEventListener('resize', onResize);
	visualViewport?.addEventListener('resize', onResize);
	node.addEventListener('focusin', onFocusIn);
	node.addEventListener('focusout', onFocusOut);

	return {
		update(nextOptions: StickyShellOptions = {}) {
			if (destroyed) return;
			options = nextOptions;
			sync();
		},
		destroy() {
			if (destroyed) return;
			destroyed = true;
			subscribers.clear();
			observedElements.clear();
			observer?.disconnect();
			observer = null;
			shellRegistry.delete(node);
			window.removeEventListener('resize', onResize);
			visualViewport?.removeEventListener('resize', onResize);
			node.removeEventListener('focusin', onFocusIn);
			node.removeEventListener('focusout', onFocusOut);
			clearManagedStyles();
		},
	};
}
