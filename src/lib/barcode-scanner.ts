import { canonicalIsbn } from '#lib/reading-history-metadata.js';

export interface DetectedBarcodeLike {
	rawValue?: string;
	format?: string;
}

export interface BarcodeDetectorLike {
	detect(source: ImageBitmapSource): Promise<DetectedBarcodeLike[]>;
}

export interface BarcodeDetectorConstructorLike {
	new (options?: { formats?: string[] }): BarcodeDetectorLike;
	getSupportedFormats?: () => Promise<string[]>;
}

export interface BarcodeScannerEnvironment {
	window?: {
		isSecureContext?: boolean;
		BarcodeDetector?: BarcodeDetectorConstructorLike;
	};
	navigator?: {
		mediaDevices?: {
			getUserMedia?: (constraints: MediaStreamConstraints) => Promise<MediaStream>;
		};
	};
}

export type IsbnScannerCloseReason = 'cancel' | 'denied' | 'error' | 'detected' | 'done';

export type CameraScannerErrorReason =
	| 'denied'
	| 'missing'
	| 'insecure'
	| 'busy'
	| 'unsupported'
	| 'unknown';

export interface CameraScannerErrorDetails {
	reason: CameraScannerErrorReason;
	message: string;
	canRetry: boolean;
}

export interface ExtractedIsbnResult {
	isbn: string | null;
	sawNonIsbnBarcode: boolean;
}

export function getBarcodeDetectorConstructor(
	env?: BarcodeScannerEnvironment,
): BarcodeDetectorConstructorLike | null {
	const win =
		env && 'window' in env
			? env.window
			: typeof window !== 'undefined'
				? (window as unknown as {
						isSecureContext?: boolean;
						BarcodeDetector?: BarcodeDetectorConstructorLike;
					})
				: undefined;
	const candidate = win?.BarcodeDetector;
	return typeof candidate === 'function' ? candidate : null;
}

export async function supportsIsbnBarcodeScanner(
	env?: BarcodeScannerEnvironment,
): Promise<boolean> {
	const nav =
		env && 'navigator' in env
			? env.navigator
			: typeof navigator !== 'undefined'
				? navigator
				: undefined;
	if (typeof nav?.mediaDevices?.getUserMedia !== 'function') {
		return false;
	}

	const Detector = getBarcodeDetectorConstructor(env);
	if (!Detector || typeof Detector.getSupportedFormats !== 'function') {
		return false;
	}

	try {
		const formats = await Detector.getSupportedFormats();
		return (
			Array.isArray(formats) &&
			formats.some(
				(format) => typeof format === 'string' && format.toLowerCase() === 'ean_13',
			)
		);
	} catch {
		return false;
	}
}

export function extractScannedIsbn(
	barcodes: readonly DetectedBarcodeLike[],
): ExtractedIsbnResult {
	let sawNonIsbnBarcode = false;

	for (const barcode of barcodes) {
		const raw = typeof barcode?.rawValue === 'string' ? barcode.rawValue.trim() : '';
		if (!raw) continue;
		const canonical = canonicalIsbn(raw);
		if (canonical && /^97[89][0-9]{10}$/.test(canonical)) {
			return { isbn: canonical, sawNonIsbnBarcode: false };
		}
		sawNonIsbnBarcode = true;
	}

	return { isbn: null, sawNonIsbnBarcode };
}

export function stopMediaStream(stream: MediaStream | null | undefined): void {
	if (!stream || typeof stream.getTracks !== 'function') return;
	for (const track of stream.getTracks()) {
		try {
			track.stop();
		} catch {
			// Continue stopping remaining tracks even if one track throws.
		}
	}
}

export function describeCameraScannerError(
	error: unknown,
	isSecureContext = true,
): CameraScannerErrorDetails {
	const name =
		error && typeof error === 'object' && 'name' in error && typeof error.name === 'string'
			? error.name
			: '';

	if (!isSecureContext || name === 'SecurityError') {
		return {
			reason: 'insecure',
			message:
				'Camera barcode scanning requires a secure (HTTPS or localhost) connection. Close this dialog to type the ISBN manually.',
			canRetry: false,
		};
	}

	if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
		return {
			reason: 'denied',
			message:
				'Camera access was denied. Allow camera access in your browser settings to scan barcodes, or close this dialog to type the ISBN manually.',
			canRetry: true,
		};
	}

	if (
		name === 'NotFoundError' ||
		name === 'DevicesNotFoundError' ||
		name === 'OverconstrainedError'
	) {
		return {
			reason: 'missing',
			message:
				'No camera was found on this device. Close this dialog to type the ISBN manually.',
			canRetry: false,
		};
	}

	if (name === 'NotReadableError' || name === 'TrackStartError') {
		return {
			reason: 'busy',
			message:
				'Your camera is currently in use or could not be started. Close other apps using the camera and try again, or type the ISBN manually.',
			canRetry: true,
		};
	}

	if (name === 'NotSupportedError') {
		return {
			reason: 'unsupported',
			message:
				'This browser does not support native ISBN barcode scanning. Close this dialog to type the ISBN manually.',
			canRetry: false,
		};
	}

	return {
		reason: 'unknown',
		message:
			'Could not start the camera barcode scanner. Try again or close this dialog to type the ISBN manually.',
		canRetry: true,
	};
}
