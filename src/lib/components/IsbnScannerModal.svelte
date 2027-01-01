<script lang="ts">
	import { onDestroy, untrack, type Snippet } from 'svelte';
	import { CameraOff, Check, RefreshCw, ScanBarcode, X } from '@lucide/svelte';
	import type { FocusTarget } from '#lib/actions/modal-focus.js';
	import {
		describeCameraScannerError,
		extractScannedIsbn,
		getBarcodeDetectorConstructor,
		stopMediaStream,
		type BarcodeDetectorLike,
		type CameraScannerErrorReason,
		type IsbnScannerCloseReason,
	} from '#lib/barcode-scanner.js';
	import {
		DEFAULT_CONTINUOUS_SCAN_COOLDOWN_MS,
		shouldAcceptContinuousScan,
	} from '#lib/shelf-audit.js';
	import InlineAlert from '#lib/components/InlineAlert.svelte';
	import ModalDialog from '#lib/components/ModalDialog.svelte';
	import StatusRegion from '#lib/components/StatusRegion.svelte';

	const SCAN_INTERVAL_MS = 160;
	const NON_ISBN_ANNOUNCEMENT_COOLDOWN_MS = 2500;
	const CONTINUOUS_FLASH_MS = 650;

	type DetectedIsbnOutcome =
		| void
		| {
				status?: 'queued' | 'duplicate';
				message?: string;
				count?: number;
		  };

	let {
		open = false,
		mode = 'single',
		cooldownMs = DEFAULT_CONTINUOUS_SCAN_COOLDOWN_MS,
		scannedCount = undefined,
		continuousCountLabel = 'scanned',
		pauseCamera = false,
		opener = undefined,
		fallback = undefined,
		restoreFocus = undefined,
		dialogId = 'isbn-scanner-dialog',
		title = undefined,
		description = undefined,
		closeAriaLabel = 'Close ISBN barcode scanner',
		dialogClass = 'relative isolate max-h-[min(44rem,calc(100dvh-2rem))] w-[min(32rem,calc(100vw-2rem))] rounded-[2rem] border border-surface-300-700/60 preset-filled-surface-50-950 shadow-2xl shadow-surface-950/60 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:flex-col [@media(min-height:28rem)]:overflow-y-hidden',
		statusFeedback = '',
		statusFeedbackSeq = 0,
		onDetected,
		onClose,
		children = undefined,
		footer = undefined,
	}: {
		open?: boolean;
		mode?: 'single' | 'continuous';
		cooldownMs?: number;
		scannedCount?: number;
		continuousCountLabel?: string;
		pauseCamera?: boolean;
		opener?: Element | null;
		fallback?: FocusTarget | readonly FocusTarget[];
		restoreFocus?: boolean;
		dialogId?: string;
		title?: string;
		description?: string;
		closeAriaLabel?: string;
		dialogClass?: string;
		statusFeedback?: string;
		statusFeedbackSeq?: number;
		onDetected: (isbn: string) => DetectedIsbnOutcome | Promise<DetectedIsbnOutcome>;
		onClose: (reason?: IsbnScannerCloseReason) => void;
		children?: Snippet;
		footer?: Snippet;
	} = $props();

	let videoEl = $state<HTMLVideoElement | null>(null);
	let scannerState = $state<'idle' | 'starting' | 'scanning' | 'error'>('idle');
	let errorMessage = $state('');
	let errorReason = $state<CameraScannerErrorReason | null>(null);
	let canRetry = $state(false);
	let statusMessage = $state('');
	let statusSeq = $state(0);
	let scanFlashActive = $state(false);
	let sessionScannedCount = $state(0);
	let lastScannedIsbn = $state('');

	let activeStream: MediaStream | null = null;
	let scanTimerId: ReturnType<typeof setTimeout> | null = null;
	let flashTimerId: ReturnType<typeof setTimeout> | null = null;
	let activeSessionId = 0;
	let lastNonIsbnNoticeAt = 0;
	let lastStatusFeedbackKey = '';
	let lastDetectedAtByIsbn = new Map<string, number>();
	const effectiveScannedCount = $derived(
		typeof scannedCount === 'number' ? scannedCount : sessionScannedCount,
	);

	const effectiveRestoreFocus = $derived(
		restoreFocus !== undefined ? restoreFocus : errorReason !== 'denied',
	);

	function triggerScanFlash() {
		if (flashTimerId !== null) {
			clearTimeout(flashTimerId);
			flashTimerId = null;
		}
		scanFlashActive = true;
		flashTimerId = setTimeout(() => {
			scanFlashActive = false;
			flashTimerId = null;
		}, CONTINUOUS_FLASH_MS);
	}

	function announceStatus(message: string) {
		statusMessage = message;
		statusSeq += 1;
	}

	function clearScanTimer() {
		if (scanTimerId !== null) {
			clearTimeout(scanTimerId);
			scanTimerId = null;
		}
	}

	function stopScanner(options?: { resetState?: boolean }) {
		activeSessionId += 1;
		clearScanTimer();
		if (flashTimerId !== null) {
			clearTimeout(flashTimerId);
			flashTimerId = null;
		}
		scanFlashActive = false;
		if (activeStream) {
			stopMediaStream(activeStream);
			activeStream = null;
		}
		if (videoEl) {
			try {
				videoEl.pause();
			} catch {
				// Ignore pause errors during teardown.
			}
			videoEl.srcObject = null;
		}
		if (options?.resetState) {
			scannerState = 'idle';
			errorMessage = '';
			errorReason = null;
			canRetry = false;
			statusMessage = '';
			lastNonIsbnNoticeAt = 0;
			lastDetectedAtByIsbn.clear();
			sessionScannedCount = 0;
			lastScannedIsbn = '';
			lastStatusFeedbackKey = '';
		}
	}

	function stopStaleStream(stream: MediaStream, video: HTMLVideoElement) {
		if (activeStream === stream) return;

		stopMediaStream(stream);
		if (video.srcObject === stream) {
			try {
				video.pause();
			} catch {
				// Ignore pause errors while releasing an outdated camera stream.
			}
			video.srcObject = null;
		}
	}

	function handleDismiss(reason?: IsbnScannerCloseReason) {
		const effectiveReason =
			reason ?? (errorReason === 'denied' ? 'denied' : errorReason ? 'error' : 'cancel');
		stopScanner({ resetState: true });
		onClose(effectiveReason);
	}

	async function acquireRearCameraStream(): Promise<MediaStream> {
		const mediaDevices = navigator.mediaDevices;
		if (!mediaDevices || typeof mediaDevices.getUserMedia !== 'function') {
			const err = new Error('Camera API unavailable');
			err.name = window.isSecureContext === false ? 'SecurityError' : 'NotSupportedError';
			throw err;
		}

		try {
			return await mediaDevices.getUserMedia({
				video: { facingMode: { ideal: 'environment' } },
				audio: false,
			});
		} catch (err) {
			if (
				err &&
				typeof err === 'object' &&
				'name' in err &&
				err.name === 'OverconstrainedError'
			) {
				return await mediaDevices.getUserMedia({
					video: true,
					audio: false,
				});
			}
			throw err;
		}
	}

	function scheduleScanTick(sessionId: number, detector: BarcodeDetectorLike) {
		clearScanTimer();
		if (sessionId !== activeSessionId) return;
		scanTimerId = setTimeout(() => {
			void runScanTick(sessionId, detector);
		}, SCAN_INTERVAL_MS);
	}

	async function runScanTick(sessionId: number, detector: BarcodeDetectorLike) {
		if (sessionId !== activeSessionId) return;
		const video = videoEl;
		if (!video || video.readyState < 2) {
			scheduleScanTick(sessionId, detector);
			return;
		}

		try {
			const detected = await detector.detect(video);
			if (sessionId !== activeSessionId) return;

			const { isbn, sawNonIsbnBarcode } = extractScannedIsbn(detected);
			if (isbn) {
				if (mode === 'continuous') {
					if (
						shouldAcceptContinuousScan(
							isbn,
							lastDetectedAtByIsbn,
							Date.now(),
							cooldownMs,
						)
					) {
						triggerScanFlash();
						lastScannedIsbn = isbn;
						const outcome = await onDetected(isbn);
						if (sessionId !== activeSessionId) return;
						if (outcome?.status === 'duplicate') {
							announceStatus(
								outcome.message ?? `ISBN ${isbn} was already processed. Scan the next book.`,
							);
						} else {
							sessionScannedCount += 1;
							const nextCount =
								typeof outcome?.count === 'number'
									? outcome.count
									: typeof scannedCount === 'number'
										? scannedCount
										: sessionScannedCount;
							const action = continuousCountLabel === 'queued' ? 'Queued' : 'Scanned';
							announceStatus(
								outcome?.message ??
									`${action} ISBN ${isbn}. ${nextCount} ${nextCount === 1 ? 'book' : 'books'} ${continuousCountLabel}. Ready for next barcode.`,
							);
						}
					}
					if (sessionId === activeSessionId) {
						scheduleScanTick(sessionId, detector);
					}
					return;
				}
				stopScanner({ resetState: true });
				await onDetected(isbn);
				return;
			}

			if (sawNonIsbnBarcode) {
				const now = Date.now();
				if (now - lastNonIsbnNoticeAt >= NON_ISBN_ANNOUNCEMENT_COOLDOWN_MS) {
					lastNonIsbnNoticeAt = now;
					announceStatus(
						'That barcode is not a book ISBN (978 or 979). Point the camera at the ISBN barcode on the back cover.',
					);
				}
			}
		} catch {
			// Ignore transient single-frame detection failures and keep scanning.
		}

		if (sessionId === activeSessionId) {
			scheduleScanTick(sessionId, detector);
		}
	}

	async function startScanner() {
		stopScanner();
		const sessionId = activeSessionId;

		scannerState = 'starting';
		errorMessage = '';
		errorReason = null;
		canRetry = false;
		lastNonIsbnNoticeAt = 0;
		announceStatus('Starting camera for ISBN barcode scanning.');

		if (typeof window === 'undefined' || window.isSecureContext === false) {
			const details = describeCameraScannerError(null, false);
			scannerState = 'error';
			errorMessage = details.message;
			errorReason = details.reason;
			canRetry = details.canRetry;
			announceStatus(details.message);
			return;
		}

		const Detector = getBarcodeDetectorConstructor();
		if (!Detector) {
			const err = new Error('BarcodeDetector unavailable');
			err.name = 'NotSupportedError';
			const details = describeCameraScannerError(err, true);
			scannerState = 'error';
			errorMessage = details.message;
			errorReason = details.reason;
			canRetry = details.canRetry;
			announceStatus(details.message);
			return;
		}

		let detector: BarcodeDetectorLike;
		try {
			detector = new Detector({ formats: ['ean_13'] });
		} catch (err) {
			const details = describeCameraScannerError(err, true);
			scannerState = 'error';
			errorMessage = details.message;
			errorReason = details.reason;
			canRetry = details.canRetry;
			announceStatus(details.message);
			return;
		}

		let stream: MediaStream;
		try {
			stream = await acquireRearCameraStream();
		} catch (err) {
			if (sessionId !== activeSessionId) return;
			const details = describeCameraScannerError(err, true);
			scannerState = 'error';
			errorMessage = details.message;
			errorReason = details.reason;
			canRetry = details.canRetry;
			announceStatus(details.message);
			return;
		}

		if (sessionId !== activeSessionId) {
			stopMediaStream(stream);
			return;
		}

		activeStream = stream;
		const video = videoEl;
		if (video) {
			video.srcObject = stream;
			try {
				await video.play();
			} catch {
				if (sessionId !== activeSessionId) {
					stopStaleStream(stream, video);
					return;
				}

				stopScanner();
				scannerState = 'error';
				errorMessage =
					'Could not start the camera preview. Try again or close this dialog to type the ISBN manually.';
				errorReason = 'unknown';
				canRetry = true;
				announceStatus(errorMessage);
				return;
			}
		}

		if (sessionId !== activeSessionId) {
			if (video) stopStaleStream(stream, video);
			return;
		}

		scannerState = 'scanning';
		announceStatus(
			mode === 'continuous'
				? 'Camera ready for continuous scanning. Scan each book ISBN barcode.'
				: 'Camera ready. Point the rear camera at the book ISBN barcode.',
		);
		scheduleScanTick(sessionId, detector);
	}

	$effect(() => {
		if (!statusFeedbackSeq || !statusFeedback) return;
		const feedbackKey = `${statusFeedbackSeq}:${statusFeedback}`;
		if (feedbackKey === lastStatusFeedbackKey) return;
		lastStatusFeedbackKey = feedbackKey;
		announceStatus(statusFeedback);
	});

	$effect(() => {
		if (!open) {
			untrack(() => stopScanner({ resetState: true }));
			return;
		}
		if (pauseCamera) {
			untrack(() => stopScanner({ resetState: false }));
			return;
		}
		if (!videoEl) return;

		untrack(() => {
			void startScanner();
		});

		const handleVisibilityChange = () => {
			if (document.hidden) {
				handleDismiss('cancel');
			}
		};
		const handlePageHide = () => {
			stopScanner({ resetState: true });
		};

		document.addEventListener('visibilitychange', handleVisibilityChange);
		window.addEventListener('pagehide', handlePageHide);
		window.addEventListener('beforeunload', handlePageHide);

		return () => {
			document.removeEventListener('visibilitychange', handleVisibilityChange);
			window.removeEventListener('pagehide', handlePageHide);
			window.removeEventListener('beforeunload', handlePageHide);
			stopScanner();
		};
	});

	onDestroy(() => {
		stopScanner();
	});
</script>

<ModalDialog
	id={dialogId}
	{open}
	{opener}
	{fallback}
	restoreFocus={effectiveRestoreFocus}
	ariaLabelledby={`${dialogId}-title`}
	ariaDescribedby={`${dialogId}-description`}
	onClose={() => handleDismiss()}
	class={dialogClass}
>
	<div
		class="flex shrink-0 items-start justify-between gap-3 border-b border-surface-200-800/70 p-4 sm:p-5"
	>
		<div class="flex min-w-0 flex-1 items-start gap-3">
			<span
				class="grid size-10 shrink-0 place-items-center rounded-2xl border border-primary-500/25 bg-primary-500/10 text-primary-700-300"
				aria-hidden="true"
			>
				<ScanBarcode size={18} />
			</span>
			<div class="min-w-0 flex-1">
				<h2
					id={`${dialogId}-title`}
					class="text-reflow text-lg font-semibold leading-snug tracking-tight text-surface-950-50 sm:text-xl"
				>
					{title ??
						(mode === 'continuous' ? 'Scan stack of ISBN barcodes' : 'Scan ISBN barcode')}
				</h2>
				<p
					id={`${dialogId}-description`}
					class="text-reflow mt-0.5 text-sm text-surface-700-300"
				>
					{description ??
						(mode === 'continuous'
							? 'Keep scanning 13-digit ISBN barcodes on back covers. Select Done when your stack is ready.'
							: 'Point your camera at the 13-digit ISBN barcode on the back cover.')}
				</p>
			</div>
		</div>
		<button
			type="button"
			data-modal-initial-focus
			class="btn btn-icon btn-sm min-h-11 min-w-11 shrink-0 rounded-full preset-tonal-surface"
			aria-label={closeAriaLabel}
			onclick={() => handleDismiss()}
		>
			<X size={17} />
		</button>
	</div>

	<div
		class="min-w-0 space-y-4 p-4 sm:p-5 [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:overflow-y-auto"
	>
		<StatusRegion
			message={statusMessage}
			contextKey={statusSeq > 0 ? `${dialogId}-${statusSeq}` : undefined}
			immediate={true}
			announceOnMount={true}
		/>

		{#if !pauseCamera}
			<div
				class={[
					'relative aspect-[4/3] w-full overflow-hidden rounded-2xl border bg-surface-950 transition-colors',
					scanFlashActive
						? 'border-success-500 ring-2 ring-success-500/60'
						: 'border-surface-300-700/60',
				]}
				data-scanner-viewfinder
				data-scanner-mode={mode}
			>
				<video
					bind:this={videoEl}
					autoplay
					playsinline
					muted
					class={['h-full w-full object-cover', { 'opacity-0': scannerState === 'error' }]}
					aria-label="Camera viewfinder for ISBN barcode scanning"
				></video>

				{#if scannerState === 'starting'}
					<div
						class="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-surface-950/85 p-4 text-center text-surface-50"
					>
						<RefreshCw size={22} class="animate-spin motion-reduce:animate-none" aria-hidden="true" />
						<p class="text-sm font-medium">Starting camera…</p>
					</div>
				{:else if scannerState === 'scanning'}
					<div
						class="pointer-events-none absolute inset-0 flex items-center justify-center p-6"
						aria-hidden="true"
					>
						<div
							class={[
								'relative h-32 w-full max-w-[18rem] rounded-xl border-2 shadow-[0_0_0_9999px_rgba(9,9,11,0.45)] transition-colors',
								scanFlashActive ? 'border-success-400' : 'border-primary-400/90',
							]}
						>
							<div
								class="absolute inset-x-3 top-1/2 h-0.5 -translate-y-1/2 rounded-full bg-primary-400/90 animate-pulse motion-reduce:animate-none"
							></div>
						</div>
					</div>
				{:else if scannerState === 'error'}
					<div
						class="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-surface-950/90 p-5 text-center text-surface-200"
						aria-hidden="true"
					>
						<CameraOff size={28} class="text-surface-400" />
						<p class="text-xs font-medium text-surface-300">Camera unavailable</p>
					</div>
				{/if}
			</div>

			{#if scannerState === 'error' && errorMessage}
				<div class="flex flex-wrap items-center justify-between gap-2">
					<div class="min-w-0 flex-1">
						<InlineAlert size="sm" message={errorMessage} />
					</div>
					{#if mode === 'continuous' && canRetry}
						<button
							type="button"
							class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
							onclick={() => void startScanner()}
						>
							<RefreshCw size={15} />
							Retry camera
						</button>
					{/if}
				</div>
			{:else if statusMessage && scannerState === 'scanning' && mode === 'single'}
				<p class="text-reflow text-xs text-surface-700-300">{statusMessage}</p>
			{/if}
		{/if}

		{#if children}
			{@render children()}
		{/if}

		{#if mode === 'continuous'}
			<div
				class="flex flex-wrap items-center justify-between gap-2 rounded-container border border-surface-300-700/60 bg-surface-500/10 px-3 py-2 text-xs"
				data-scanner-continuous-summary
			>
				<span class="font-semibold text-surface-950-50" data-scanner-queued-count>
					{effectiveScannedCount}
					{effectiveScannedCount === 1 ? 'book' : 'books'} {continuousCountLabel}
				</span>
				{#if lastScannedIsbn}
					<span class="text-surface-700-300" data-scanner-last-isbn>
						Last scanned: {lastScannedIsbn}
					</span>
				{:else}
					<span class="text-surface-700-300">Camera stays active between scans</span>
				{/if}
			</div>
		{/if}
	</div>

	<div
		class="flex shrink-0 flex-col-reverse gap-2 border-t border-surface-200-800/70 bg-surface-950/5 p-4 sm:flex-row sm:justify-end sm:px-5 sm:py-4"
	>
		{#if footer}
			{@render footer()}
		{:else}
			{#if scannerState === 'error' && canRetry}
				<button
					type="button"
					class="btn btn-reflow min-h-11 preset-tonal-secondary"
					onclick={() => void startScanner()}
				>
					<RefreshCw size={16} />
					Try again
				</button>
			{/if}
			{#if mode === 'continuous'}
				<button
					type="button"
					data-scanner-done
					class="btn btn-reflow min-h-11 preset-filled-primary-500"
					onclick={() => handleDismiss('done')}
				>
					<Check size={16} />
					Done{#if effectiveScannedCount > 0} ({effectiveScannedCount}){/if}
				</button>
			{:else}
				<button
					type="button"
					class="btn btn-reflow min-h-11 preset-tonal-surface"
					onclick={() => handleDismiss()}
				>
					{scannerState === 'error' ? 'Type ISBN manually' : 'Cancel'}
				</button>
			{/if}
		{/if}
	</div>
</ModalDialog>
