import { describe, expect, it, vi } from 'vitest';
import { nextRovingIndex, rovingFocus } from './roving-focus';

type FakeRadio = {
	attributes: Map<string, string>;
	getAttribute: (name: string) => string | null;
	setAttribute: (name: string, value: string) => void;
	contains: (target: unknown) => boolean;
	focus: ReturnType<typeof vi.fn>;
	scrollIntoView: ReturnType<typeof vi.fn>;
};

function createFakeRadio(checked = false): FakeRadio {
	const attributes = new Map<string, string>([
		['role', 'radio'],
		['aria-checked', checked ? 'true' : 'false'],
	]);
	const radio: FakeRadio = {
		attributes,
		getAttribute: (name) => attributes.get(name) ?? null,
		setAttribute: (name, value) => {
			attributes.set(name, value);
		},
		contains: (target) => target === radio,
		focus: vi.fn(),
		scrollIntoView: vi.fn(),
	};
	return radio;
}

function createFakeContainer(radios: FakeRadio[]) {
	const listeners = new Map<string, Set<(event: unknown) => void>>();
	const rawNode = {
		isConnected: true,
		querySelectorAll: () => radios,
		contains: (target: unknown) => radios.some((radio) => radio === target),
		addEventListener: (type: string, handler: (event: unknown) => void) => {
			if (!listeners.has(type)) listeners.set(type, new Set());
			listeners.get(type)!.add(handler);
		},
		removeEventListener: (type: string, handler: (event: unknown) => void) => {
			listeners.get(type)?.delete(handler);
		},
	};
	return {
		node: rawNode as unknown as HTMLElement,
		setConnected(next: boolean) {
			rawNode.isConnected = next;
		},
		dispatch(type: string, event: Record<string, unknown>) {
			for (const handler of listeners.get(type) ?? []) {
				handler(event);
			}
		},
		listenerCount(type: string) {
			return listeners.get(type)?.size ?? 0;
		},
	};
}

describe('nextRovingIndex', () => {
	it('navigates 1D radiogroups with wrapping and Home/End support', () => {
		expect(nextRovingIndex(0, 5, 'ArrowRight', 1)).toBe(1);
		expect(nextRovingIndex(0, 5, 'ArrowDown', 1)).toBe(1);
		expect(nextRovingIndex(4, 5, 'ArrowRight', 1)).toBe(0);
		expect(nextRovingIndex(0, 5, 'ArrowLeft', 1)).toBe(4);
		expect(nextRovingIndex(0, 5, 'ArrowUp', 1)).toBe(4);
		expect(nextRovingIndex(3, 5, 'Home', 1)).toBe(0);
		expect(nextRovingIndex(1, 5, 'End', 1)).toBe(4);
		expect(nextRovingIndex(1, 5, 'Enter', 1)).toBeNull();
		expect(nextRovingIndex(0, 0, 'ArrowRight', 1)).toBeNull();
	});

	it('treats single-row multi-column groups such as 3 color modes consistently', () => {
		expect(nextRovingIndex(0, 3, 'ArrowRight', 3)).toBe(1);
		expect(nextRovingIndex(0, 3, 'ArrowDown', 3)).toBe(1);
		expect(nextRovingIndex(2, 3, 'ArrowRight', 3)).toBe(0);
		expect(nextRovingIndex(0, 3, 'ArrowLeft', 3)).toBe(2);
		expect(nextRovingIndex(0, 3, 'ArrowUp', 3)).toBe(2);
	});

	it('navigates 2D palette grids across rows and columns with wrapping', () => {
		// 24 palettes across 2 columns
		expect(nextRovingIndex(0, 24, 'ArrowDown', 2)).toBe(2);
		expect(nextRovingIndex(1, 24, 'ArrowDown', 2)).toBe(3);
		expect(nextRovingIndex(22, 24, 'ArrowDown', 2)).toBe(0);
		expect(nextRovingIndex(23, 24, 'ArrowDown', 2)).toBe(1);

		expect(nextRovingIndex(2, 24, 'ArrowUp', 2)).toBe(0);
		expect(nextRovingIndex(0, 24, 'ArrowUp', 2)).toBe(22);
		expect(nextRovingIndex(1, 24, 'ArrowUp', 2)).toBe(23);

		expect(nextRovingIndex(1, 24, 'ArrowRight', 2)).toBe(2);
		expect(nextRovingIndex(23, 24, 'ArrowRight', 2)).toBe(0);
		expect(nextRovingIndex(0, 24, 'ArrowLeft', 2)).toBe(23);
		expect(nextRovingIndex(10, 24, 'Home', 2)).toBe(0);
		expect(nextRovingIndex(10, 24, 'End', 2)).toBe(23);
	});

	it('handles uneven final rows in 2D grids without out-of-bounds indices', () => {
		// 5 items in 2 columns: [0, 1], [2, 3], [4]
		expect(nextRovingIndex(3, 5, 'ArrowDown', 2)).toBe(1);
		expect(nextRovingIndex(4, 5, 'ArrowDown', 2)).toBe(0);
		expect(nextRovingIndex(0, 5, 'ArrowUp', 2)).toBe(4);
		expect(nextRovingIndex(1, 5, 'ArrowUp', 2)).toBe(3);
	});
});

describe('rovingFocus action', () => {
	it('maintains a single tabindex=0 stop and moves focus in 2D without auto-selecting', () => {
		const radios = Array.from({ length: 6 }, (_, idx) => createFakeRadio(idx === 1));
		const { node, dispatch, listenerCount } = createFakeContainer(radios);
		const onMove = vi.fn();
		const onActiveIndexChange = vi.fn();

		const handle = rovingFocus(node, {
			columns: 2,
			selectedIndex: 1,
			onMove,
			onActiveIndexChange,
		});

		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual([
			'-1',
			'0',
			'-1',
			'-1',
			'-1',
			'-1',
		]);

		const preventDefault = vi.fn();
		dispatch('keydown', { key: 'ArrowDown', target: radios[1], preventDefault });

		expect(preventDefault).toHaveBeenCalledTimes(1);
		expect(radios[3].focus).toHaveBeenCalledTimes(1);
		expect(radios[3].scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
		expect(onMove).toHaveBeenCalledWith(3);
		expect(onActiveIndexChange).toHaveBeenCalledWith(3);
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual([
			'-1',
			'-1',
			'-1',
			'0',
			'-1',
			'-1',
		]);

		// Re-running update with unchanged selectedIndex preserves roving position at index 3
		handle.update({
			columns: 2,
			selectedIndex: 1,
			onMove,
			onActiveIndexChange,
		});
		expect(radios[3].getAttribute('tabindex')).toBe('0');

		// Updating selectedIndex when an option is chosen syncs tabindex=0 to the new selection
		handle.update({
			columns: 2,
			selectedIndex: 4,
			onMove,
			onActiveIndexChange,
		});
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual([
			'-1',
			'-1',
			'-1',
			'-1',
			'0',
			'-1',
		]);

		handle.destroy();
		expect(listenerCount('keydown')).toBe(0);
		expect(listenerCount('focusin')).toBe(0);
		expect(listenerCount('focusout')).toBe(0);
	});

	it('restores tabindex=0 to selectedIndex or 0 on focusout when focus leaves the container, without resetting on OS window blur', () => {
		let docHasFocus = true;
		const radios = Array.from({ length: 5 }, (_, idx) => createFakeRadio(idx === 3));
		const container = createFakeContainer(radios);
		(container.node as unknown as { ownerDocument: { hasFocus: () => boolean } }).ownerDocument = {
			hasFocus: () => docHasFocus,
		};
		const onActiveIndexChange = vi.fn();

		const handle = rovingFocus(container.node, {
			columns: 1,
			selectedIndex: 3,
			onActiveIndexChange,
		});

		// Arrow preview moves focus from index 3 (checked) to index 1 (unchecked)
		container.dispatch('keydown', {
			key: 'ArrowLeft',
			target: radios[3],
			preventDefault: vi.fn(),
		});
		container.dispatch('keydown', {
			key: 'ArrowLeft',
			target: radios[2],
			preventDefault: vi.fn(),
		});
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['-1', '0', '-1', '-1', '-1']);

		// Moving focus between radios inside the container keeps activeIndex on the target radio
		container.dispatch('focusout', { target: radios[2], relatedTarget: radios[1] });
		expect(radios[1].getAttribute('tabindex')).toBe('0');

		// OS window blur (relatedTarget === null while document lacks focus) preserves roving stop
		docHasFocus = false;
		container.dispatch('focusout', { target: radios[1], relatedTarget: null });
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['-1', '0', '-1', '-1', '-1']);

		// Tabbing out to an external element restores tabindex=0 to selectedIndex (3)
		docHasFocus = true;
		const externalControl = {};
		onActiveIndexChange.mockClear();
		container.dispatch('focusout', { target: radios[1], relatedTarget: externalControl });
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['-1', '-1', '-1', '0', '-1']);
		expect(onActiveIndexChange).toHaveBeenCalledWith(3);

		// Unrated group (selectedIndex = -1) restores tabindex=0 to index 0 on focusout
		for (const radio of radios) radio.setAttribute('aria-checked', 'false');
		handle.update({
			columns: 1,
			selectedIndex: -1,
			onActiveIndexChange,
		});
		container.dispatch('keydown', {
			key: 'ArrowRight',
			target: radios[0],
			preventDefault: vi.fn(),
		});
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['-1', '0', '-1', '-1', '-1']);

		onActiveIndexChange.mockClear();
		container.dispatch('focusout', { target: radios[1], relatedTarget: null });
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1', '-1']);
		expect(onActiveIndexChange).toHaveBeenCalledWith(0);

		handle.destroy();
		expect(container.listenerCount('focusout')).toBe(0);
	});

	it('clears optional ratings on Backspace and Delete while keeping one focusable stop', () => {
		const radios = Array.from({ length: 5 }, () => createFakeRadio(false));
		const { node, dispatch } = createFakeContainer(radios);
		const onClear = vi.fn();

		rovingFocus(node, {
			columns: 1,
			selectedIndex: -1,
			onClear,
		});

		// Unselected optional group starts with index 0 as the single Tab stop
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1', '-1']);

		dispatch('focusin', { target: radios[2] });
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['-1', '-1', '0', '-1', '-1']);

		const preventBackspace = vi.fn();
		dispatch('keydown', { key: 'Backspace', target: radios[2], preventDefault: preventBackspace });
		expect(preventBackspace).toHaveBeenCalledTimes(1);
		expect(onClear).toHaveBeenCalledTimes(1);
		expect(radios.filter((r) => r.getAttribute('tabindex') === '0')).toHaveLength(1);

		const preventDelete = vi.fn();
		dispatch('keydown', { key: 'Delete', target: radios[2], preventDefault: preventDelete });
		expect(preventDelete).toHaveBeenCalledTimes(1);
		expect(onClear).toHaveBeenCalledTimes(2);
	});

	it('supports role="tab" tablists using aria-selected="true" and toggle groups using aria-pressed="true" when selectedIndex is omitted', () => {
		const tabs = Array.from({ length: 3 }, (_, idx) => {
			const tab = createFakeRadio(false);
			tab.setAttribute('role', 'tab');
			tab.attributes.delete('aria-checked');
			tab.setAttribute('aria-selected', idx === 1 ? 'true' : 'false');
			return tab;
		});
		const { node, dispatch } = createFakeContainer(tabs);
		const onMove = vi.fn();

		rovingFocus(node, {
			columns: 1,
			itemSelector: '[role="tab"]:not(:disabled)',
			onMove,
		});

		expect(tabs.map((t) => t.getAttribute('tabindex'))).toEqual(['-1', '0', '-1']);

		const preventDefault = vi.fn();
		dispatch('keydown', { key: 'ArrowRight', target: tabs[1], preventDefault });
		expect(preventDefault).toHaveBeenCalledTimes(1);
		expect(tabs[2].focus).toHaveBeenCalledTimes(1);
		expect(onMove).toHaveBeenCalledWith(2);
		expect(tabs.map((t) => t.getAttribute('tabindex'))).toEqual(['-1', '-1', '0']);

		const toggles = Array.from({ length: 3 }, (_, idx) => {
			const toggle = createFakeRadio(false);
			toggle.attributes.delete('role');
			toggle.attributes.delete('aria-checked');
			toggle.setAttribute('aria-pressed', idx === 2 ? 'true' : 'false');
			return toggle;
		});
		const toggleGroup = createFakeContainer(toggles);
		rovingFocus(toggleGroup.node, {
			columns: 1,
			itemSelector: 'button[aria-pressed]:not(:disabled)',
		});

		expect(toggles.map((t) => t.getAttribute('tabindex'))).toEqual(['-1', '-1', '0']);
		const preventHome = vi.fn();
		toggleGroup.dispatch('keydown', { key: 'Home', target: toggles[2], preventDefault: preventHome });
		expect(preventHome).toHaveBeenCalledTimes(1);
		expect(toggles[0].focus).toHaveBeenCalledTimes(1);
		expect(toggles.map((t) => t.getAttribute('tabindex'))).toEqual(['0', '-1', '-1']);

		// Focus leaving group restores tabindex="0" to the aria-pressed="true" toggle
		toggleGroup.dispatch('focusout', { target: toggles[0], relatedTarget: null });
		expect(toggles.map((t) => t.getAttribute('tabindex'))).toEqual(['-1', '-1', '0']);
	});

	it('skips onActiveIndexChange and tab-stop mutations during detached focus events and after destroy()', () => {
		const radios = Array.from({ length: 4 }, (_, idx) => createFakeRadio(idx === 2));
		const container = createFakeContainer(radios);
		let capturedFocusIn: ((event: unknown) => void) | undefined;
		let capturedFocusOut: ((event: unknown) => void) | undefined;
		const origAdd = container.node.addEventListener.bind(container.node);
		container.node.addEventListener = ((type: string, handler: (event: unknown) => void) => {
			if (type === 'focusin') capturedFocusIn = handler;
			if (type === 'focusout') capturedFocusOut = handler;
			origAdd(type, handler as EventListener);
		}) as typeof container.node.addEventListener;

		const onActiveIndexChange = vi.fn();
		const handle = rovingFocus(container.node, {
			columns: 1,
			selectedIndex: 2,
			onActiveIndexChange,
		});

		// Move roving stop to index 0 before detachment
		container.dispatch('keydown', {
			key: 'Home',
			target: radios[2],
			preventDefault: vi.fn(),
		});
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1']);
		onActiveIndexChange.mockClear();

		// 1. Detached target (individual item unmounted while group stays connected)
		const detachedRadio = Object.assign(createFakeRadio(false), { isConnected: false });
		container.dispatch('focusin', { target: detachedRadio });
		container.dispatch('focusout', { target: detachedRadio, relatedTarget: null });
		container.dispatch('focusout', { target: null, relatedTarget: null });
		expect(onActiveIndexChange).not.toHaveBeenCalled();
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1']);

		// 2. Detached container (Svelte 5 block teardown removes group node before destroy())
		container.setConnected(false);
		container.dispatch('focusin', { target: radios[1] });
		container.dispatch('focusout', { target: radios[0], relatedTarget: null });
		expect(onActiveIndexChange).not.toHaveBeenCalled();
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1']);

		// 3. Reconnect, then destroy() — stale references to focusin/focusout must no-op
		container.setConnected(true);
		handle.destroy();
		capturedFocusIn?.({ target: radios[1] });
		capturedFocusOut?.({ target: radios[0], relatedTarget: null });
		expect(onActiveIndexChange).not.toHaveBeenCalled();
		expect(radios.map((r) => r.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1']);
	});
});
