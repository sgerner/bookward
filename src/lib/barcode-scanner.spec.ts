import { describe, expect, it, vi } from 'vitest';
import {
	describeCameraScannerError,
	extractScannedIsbn,
	stopMediaStream,
	supportsIsbnBarcodeScanner,
	type BarcodeDetectorConstructorLike,
} from './barcode-scanner.js';

describe('supportsIsbnBarcodeScanner', () => {
	it('returns true only when getUserMedia and BarcodeDetector ean_13 support are available', async () => {
		const FakeDetector = Object.assign(
			vi.fn(function () {
				return { detect: vi.fn(async () => []) };
			}) as unknown as BarcodeDetectorConstructorLike,
			{
				getSupportedFormats: vi.fn(async () => ['qr_code', 'ean_13']),
			},
		);

		const supported = await supportsIsbnBarcodeScanner({
			window: { isSecureContext: true, BarcodeDetector: FakeDetector },
			navigator: {
				mediaDevices: {
					getUserMedia: vi.fn(async () => ({ getTracks: () => [] }) as unknown as MediaStream),
				},
			},
		});

		expect(supported).toBe(true);
		expect(FakeDetector.getSupportedFormats).toHaveBeenCalledTimes(1);
	});

	it('returns false when ean_13 is not in supported formats', async () => {
		const FakeDetector = Object.assign(
			vi.fn() as unknown as BarcodeDetectorConstructorLike,
			{
				getSupportedFormats: vi.fn(async () => ['qr_code', 'code_128']),
			},
		);

		const supported = await supportsIsbnBarcodeScanner({
			window: { isSecureContext: true, BarcodeDetector: FakeDetector },
			navigator: {
				mediaDevices: {
					getUserMedia: vi.fn(async () => ({ getTracks: () => [] }) as unknown as MediaStream),
				},
			},
		});

		expect(supported).toBe(false);
	});

	it('returns false when getUserMedia or BarcodeDetector is unavailable or throws', async () => {
		await expect(
			supportsIsbnBarcodeScanner({
				window: { isSecureContext: true },
				navigator: {
					mediaDevices: {
						getUserMedia: vi.fn(async () => ({ getTracks: () => [] }) as unknown as MediaStream),
					},
				},
			}),
		).resolves.toBe(false);

		const ThrowingDetector = Object.assign(
			vi.fn() as unknown as BarcodeDetectorConstructorLike,
			{
				getSupportedFormats: vi.fn(async () => {
					throw new Error('unsupported');
				}),
			},
		);

		await expect(
			supportsIsbnBarcodeScanner({
				window: { isSecureContext: true, BarcodeDetector: ThrowingDetector },
				navigator: {
					mediaDevices: {
						getUserMedia: vi.fn(async () => ({ getTracks: () => [] }) as unknown as MediaStream),
					},
				},
			}),
		).resolves.toBe(false);

		await expect(
			supportsIsbnBarcodeScanner({
				window: { isSecureContext: true, BarcodeDetector: ThrowingDetector },
				navigator: {},
			}),
		).resolves.toBe(false);
	});
});

describe('extractScannedIsbn', () => {
	it('accepts valid 978 and 979 ISBN-13 barcodes', () => {
		expect(
			extractScannedIsbn([{ rawValue: '9780441172719', format: 'ean_13' }]),
		).toEqual({
			isbn: '9780441172719',
			sawNonIsbnBarcode: false,
		});

		expect(
			extractScannedIsbn([{ rawValue: '979-10-323-0569-0', format: 'ean_13' }]),
		).toEqual({
			isbn: '9791032305690',
			sawNonIsbnBarcode: false,
		});
	});

	it('rejects non-ISBN EAN-13 retail barcodes and invalid checksums while signaling sawNonIsbnBarcode', () => {
		// Valid EAN-13 checksum (4006381333931), but not a 978/979 book ISBN prefix.
		expect(
			extractScannedIsbn([{ rawValue: '4006381333931', format: 'ean_13' }]),
		).toEqual({
			isbn: null,
			sawNonIsbnBarcode: true,
		});

		// Invalid checksum for 978 prefix.
		expect(
			extractScannedIsbn([{ rawValue: '9780441172710', format: 'ean_13' }]),
		).toEqual({
			isbn: null,
			sawNonIsbnBarcode: true,
		});
	});

	it('returns no match and sawNonIsbnBarcode=false for empty detections', () => {
		expect(extractScannedIsbn([])).toEqual({
			isbn: null,
			sawNonIsbnBarcode: false,
		});
	});
});

describe('stopMediaStream', () => {
	it('stops every track even if an earlier track throws', () => {
		const stopFirst = vi.fn(() => {
			throw new Error('track already stopped');
		});
		const stopSecond = vi.fn();
		const stream = {
			getTracks: () => [{ stop: stopFirst }, { stop: stopSecond }],
		} as unknown as MediaStream;

		stopMediaStream(stream);

		expect(stopFirst).toHaveBeenCalledTimes(1);
		expect(stopSecond).toHaveBeenCalledTimes(1);
	});
});

describe('describeCameraScannerError', () => {
	it('classifies permission denial, missing hardware, insecure context, and busy camera errors', () => {
		const denied = describeCameraScannerError(
			Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }),
			true,
		);
		expect(denied.reason).toBe('denied');
		expect(denied.canRetry).toBe(true);
		expect(denied.message).toMatch(/denied/i);

		const missing = describeCameraScannerError(
			Object.assign(new Error('No device'), { name: 'NotFoundError' }),
			true,
		);
		expect(missing.reason).toBe('missing');
		expect(missing.canRetry).toBe(false);
		expect(missing.message).toMatch(/no camera/i);

		const insecure = describeCameraScannerError(null, false);
		expect(insecure.reason).toBe('insecure');
		expect(insecure.canRetry).toBe(false);
		expect(insecure.message).toMatch(/https/i);

		const busy = describeCameraScannerError(
			Object.assign(new Error('Device busy'), { name: 'NotReadableError' }),
			true,
		);
		expect(busy.reason).toBe('busy');
		expect(busy.canRetry).toBe(true);
		expect(busy.message).toMatch(/in use/i);
	});
});
