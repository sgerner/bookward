<script lang="ts">
	import RadioGroup from './RadioGroup.svelte';
	import { isQuarterStarRating, starButtonLabel } from '#lib/reading-history-ratings.js';

	type Props = {
		value?: number | null;
		max?: number;
		label?: string;
		labelledBy?: string;
		clearLabel?: string;
		size?: 'sm' | 'md';
		busy?: boolean;
		disabled?: boolean;
		ariaDisabled?: boolean;
		selectOnMove?: boolean;
		groupKey?: string;
		onchange?: (
			rating: number | null,
			trigger: HTMLElement | null,
			clearedViaButton: boolean,
		) => void;
	};

	let {
		value = $bindable(0),
		max = 5,
		label = 'Optional book rating',
		labelledBy,
		clearLabel = 'Clear rating',
		size,
		busy,
		disabled = false,
		ariaDisabled = false,
		selectOnMove,
		groupKey,
		onchange,
	}: Props = $props();

	const fallbackLabelId = $props.id();
	const fractionalDescriptionId = `${fallbackLabelId}-fractional`;
	const fineSelectId = `${fallbackLabelId}-fine-select`;
	const resolvedLabelledBy = $derived(labelledBy ?? fallbackLabelId);
	const resolvedSize = $derived(size ?? (groupKey ? 'sm' : 'md'));
	const resolvedSelectOnMove = $derived(selectOnMove ?? onchange === undefined);
	const ratings = $derived(Array.from({ length: max }, (_, index) => index + 1));
	const quarterRatings = $derived(Array.from({ length: max * 4 }, (_, index) => (index + 1) / 4));
	const normalizedValue = $derived(
		typeof value === 'number' && Number.isFinite(value) && value > 0 && value <= max
			? value
			: null,
	);
	const hasRating = $derived(normalizedValue !== null);
	const isFractional = $derived(
		normalizedValue !== null && !Number.isInteger(normalizedValue),
	);
	const isNonQuarterImported = $derived(
		normalizedValue !== null && !isQuarterStarRating(normalizedValue, max),
	);
	const checkedValue = $derived(
		normalizedValue !== null
			? Math.min(max, Math.max(1, Math.round(normalizedValue)))
			: null,
	);
	const fineSelectValue = $derived(normalizedValue === null ? '' : String(normalizedValue));
	const fineSelectLabel = $derived(`${label} in 0.25-star steps`);

	let ratingGroup = $state<{ focusFirst: () => void } | null>(null);
	let lastRadioTrigger: HTMLElement | null = null;
	let clearToNull = $state(value !== 0);

	$effect(() => {
		if (value === null) {
			clearToNull = true;
		} else if (value === 0) {
			clearToNull = false;
		}
	});

	export function focusFirst() {
		ratingGroup?.focusFirst();
	}

	function starFillPercent(starRating: number, current: number | null): number {
		if (current === null || current <= starRating - 1) return 0;
		if (current >= starRating) return 100;
		const fraction = current - (starRating - 1);
		return Math.min(99, Math.max(1, Math.round(fraction * 100)));
	}

	function resolveRadioTrigger(): HTMLElement | null {
		if (lastRadioTrigger) {
			const trigger = lastRadioTrigger;
			lastRadioTrigger = null;
			return trigger;
		}
		if (typeof document !== 'undefined' && document.activeElement instanceof HTMLElement) {
			return document.activeElement;
		}
		return null;
	}

	function selectRating(next: number, trigger: HTMLElement | null) {
		value = next;
		onchange?.(next, trigger, false);
	}

	function clearFromRadio(trigger: HTMLElement | null) {
		if (!hasRating) {
			lastRadioTrigger = null;
			return;
		}
		const cleared = clearToNull ? null : 0;
		onchange?.(null, trigger, false);
		value = cleared;
	}

	function handleFineSelectChange(event: Event & { currentTarget: HTMLSelectElement }) {
		if (ariaDisabled) return;
		const raw = event.currentTarget.value;
		if (!raw) {
			if (normalizedValue !== null) {
				const cleared = clearToNull ? null : 0;
				onchange?.(null, event.currentTarget, false);
				value = cleared;
			}
			return;
		}
		const next = Number(raw);
		if (isQuarterStarRating(next, max)) {
			selectRating(next, event.currentTarget);
		}
	}

	function clearFromButton(trigger: HTMLElement) {
		if (ariaDisabled) return;
		if (onchange) {
			onchange(null, trigger, true);
			value = clearToNull ? null : 0;
		} else {
			value = clearToNull ? null : 0;
			ratingGroup?.focusFirst();
		}
	}
</script>

<div
	class={`flex flex-wrap items-center ${resolvedSize === 'sm' ? 'gap-1.5' : 'mt-3 gap-2'}`}
	data-rating-group={groupKey}
>
	{#if !labelledBy}
		<span id={fallbackLabelId} class="sr-only">{label}</span>
	{/if}
	{#if isFractional}
		<span id={fractionalDescriptionId} class="sr-only">
			Current rating: {normalizedValue} out of {max} stars. Selecting a star saves a whole-star rating.
		</span>
	{/if}
	<RadioGroup
		bind:this={ratingGroup}
		items={ratings}
		value={checkedValue}
		labelledBy={resolvedLabelledBy}
		describedBy={isFractional ? fractionalDescriptionId : undefined}
		{busy}
		{disabled}
		{ariaDisabled}
		columns={1}
		selectOnMove={resolvedSelectOnMove}
		clearable
		clearOnReselect={!isFractional}
		class={`flex flex-wrap items-center ${resolvedSize === 'sm' ? 'gap-1.5' : 'gap-2'}`}
		onSelect={(rating) => selectRating(rating, resolveRadioTrigger())}
		onClear={() => clearFromRadio(resolveRadioTrigger())}
	>
		{#snippet item(rating, radio)}
			{const fillPercent = $derived(starFillPercent(rating, normalizedValue))}
			{const active = $derived(fillPercent === 100)}
			{const partial = $derived(fillPercent > 0 && fillPercent < 100)}
			<button
				type="button"
				role="radio"
				{disabled}
				aria-disabled={ariaDisabled || undefined}
				class={`star-rating-btn grid place-items-center disabled:cursor-not-allowed disabled:opacity-60 ${
					resolvedSize === 'sm' ? 'size-9 rounded-lg text-base' : 'size-11 rounded-xl text-xl'
				}`}
				data-rating-star={groupKey ? `${groupKey}-${rating}` : undefined}
				data-active={active ? 'true' : 'false'}
				data-partial={partial ? 'true' : undefined}
				data-fill={String(fillPercent)}
				style={partial ? `--star-fill: ${fillPercent}%` : undefined}
				aria-label={starButtonLabel(rating)}
				aria-checked={radio.checked}
				tabindex={radio.tabIndex}
				onclick={(event) => {
					lastRadioTrigger = event.currentTarget;
					radio.select();
				}}
			>
				<span class="star-glyph" aria-hidden="true">
					<svg class="star-icon star-icon-idle" viewBox="0 0 24 24" focusable="false">
						<path
							d="M12 2.25l2.92 5.91 6.53.95-4.73 4.6 1.12 6.5L12 17.14l-5.84 3.07 1.12-6.5-4.73-4.6 6.53-.95L12 2.25z"
							fill="none"
							stroke="currentColor"
							stroke-width="1.9"
							stroke-linejoin="round"
						/>
					</svg>
					{#if fillPercent > 0}
						<svg
							class="star-icon star-icon-fill"
							viewBox="0 0 24 24"
							focusable="false"
							style={`clip-path: inset(0 ${100 - fillPercent}% 0 0)`}
						>
							<path
								d="M12 2.25l2.92 5.91 6.53.95-4.73 4.6 1.12 6.5L12 17.14l-5.84 3.07 1.12-6.5-4.73-4.6 6.53-.95L12 2.25z"
								fill="currentColor"
								stroke="currentColor"
								stroke-width="1.9"
								stroke-linejoin="round"
							/>
						</svg>
					{/if}
				</span>
			</button>
		{/snippet}
	</RadioGroup>
	<label for={fineSelectId} class="sr-only">{fineSelectLabel}</label>
	<select
		id={fineSelectId}
		{disabled}
		aria-disabled={ariaDisabled || undefined}
		aria-busy={busy}
		data-rating-select={groupKey}
		value={fineSelectValue}
		class={`star-rating-select select min-w-0 w-auto max-w-full preset-tonal-surface disabled:cursor-not-allowed disabled:opacity-60 ${
			resolvedSize === 'sm'
				? 'min-h-9 rounded-lg py-1 pl-2.5 pr-7 text-xs'
				: 'min-h-11 rounded-xl py-1.5 pl-3 pr-8 text-sm'
		}`}
		onchange={handleFineSelectChange}
	>
		<option value="">Unrated</option>
		{#if isNonQuarterImported && normalizedValue !== null}
			<option value={String(normalizedValue)} disabled>
				{starButtonLabel(normalizedValue)} (imported)
			</option>
		{/if}
		{#each quarterRatings as step (step)}
			<option value={String(step)}>
				{starButtonLabel(step)}
			</option>
		{/each}
	</select>
	{#if hasRating}
		<button
			type="button"
			{disabled}
			aria-disabled={ariaDisabled || undefined}
			aria-busy={busy}
			data-rating-clear={groupKey}
			class={`star-rating-clear btn btn-sm btn-reflow preset-tonal-surface ${
				resolvedSize === 'sm' ? 'min-h-9 text-xs' : 'min-h-11'
			}`}
			onclick={(event) => clearFromButton(event.currentTarget)}
		>
			{clearLabel}
		</button>
	{/if}
</div>

<style>
	.star-rating-btn {
		border: 1.5px solid var(--star-idle-border);
		background-color: var(--star-idle-bg);
		color: var(--star-idle-fg);
		transition:
			transform 160ms ease,
			border-color 160ms ease,
			background-color 160ms ease,
			color 160ms ease,
			box-shadow 160ms ease;
	}

	.star-glyph {
		position: relative;
		display: inline-grid;
		width: 1.15em;
		height: 1.15em;
		place-items: center;
	}

	.star-icon {
		grid-area: 1 / 1;
		width: 100%;
		height: 100%;
		display: block;
	}

	.star-icon-idle {
		color: var(--star-idle-fg);
	}

	.star-icon-fill {
		color: var(--star-active-fg);
	}

	.star-rating-btn:hover:not(:disabled) {
		transform: translateY(-2px);
		border-color: var(--star-active-border);
		color: var(--star-active-fg);
	}

	.star-rating-btn:hover:not(:disabled) .star-icon-idle {
		color: var(--star-active-fg);
	}

	.star-rating-btn[data-partial='true'] {
		border: 2px solid var(--star-active-border);
		background: linear-gradient(
			to right,
			var(--star-active-bg) var(--star-fill, 50%),
			var(--star-idle-bg) var(--star-fill, 50%)
		);
	}

	.star-rating-btn[data-active='true'] {
		border: 2px solid var(--star-active-border);
		background-color: var(--star-active-bg);
		color: var(--star-active-fg);
	}

	.star-rating-btn[data-active='true'] .star-icon-idle {
		color: var(--star-active-fg);
	}

	.star-rating-btn:focus-visible,
	.star-rating-select:focus-visible,
	.star-rating-clear:focus-visible {
		outline: 2px solid var(--focus-ring-outer);
		outline-offset: 2px;
		box-shadow:
			0 0 0 2px var(--focus-ring-inner),
			0 0 0 4px var(--focus-ring-outer);
	}

	.star-rating-select {
		border: 1px solid var(--field-border);
	}

	.star-rating-clear {
		border: 1px solid var(--control-border);
	}

	@media (prefers-reduced-motion: reduce) {
		.star-rating-btn,
		.star-rating-select,
		.star-rating-clear {
			transition: none;
		}

		.star-rating-btn:hover:not(:disabled) {
			transform: none;
		}
	}

	@media (forced-colors: active) {
		.star-rating-btn {
			forced-color-adjust: none;
			border: 1.5px solid ButtonText;
			background: Canvas;
			color: ButtonText;
		}

		.star-rating-btn .star-icon-idle {
			color: ButtonText;
		}

		.star-rating-btn[data-partial='true'] {
			border: 2px solid Highlight;
			background: Canvas;
		}

		.star-rating-btn[data-partial='true'] .star-icon-fill {
			color: Highlight;
		}

		.star-rating-btn[data-active='true'] {
			border: 2px solid Highlight;
			background: Highlight;
			color: HighlightText;
		}

		.star-rating-btn[data-active='true'] .star-icon-idle,
		.star-rating-btn[data-active='true'] .star-icon-fill {
			color: HighlightText;
		}

		.star-rating-select {
			border: 1.5px solid ButtonText;
			background-color: Field;
			color: FieldText;
		}

		.star-rating-btn:focus-visible,
		.star-rating-select:focus-visible,
		.star-rating-clear:focus-visible {
			outline: 2px solid Highlight;
			outline-offset: 2px;
		}
	}
</style>
