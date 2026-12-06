import { describe, expect, it } from 'vitest';
import {
	actionErrorMessage,
	clientFetchErrorMessage,
	ensureTerminalPunctuation,
	isNetworkFetchTypeError,
	payloadErrorMessage
} from './client-errors';

describe('client error message helpers', () => {
	it('reads payload.message first and falls back to payload.detail on 401 and 409 responses', () => {
		expect(
			payloadErrorMessage({ message: 'Explicit message', detail: 'Server detail' }, 'Fallback')
		).toBe('Explicit message');
		expect(
			payloadErrorMessage({ detail: 'Authentication required. Sign in again to continue.' }, 'Fallback')
		).toBe('Authentication required. Sign in again to continue.');
		expect(
			payloadErrorMessage(
				{ detail: 'This page belongs to a different profile. Reload before continuing.' },
				'Fallback'
			)
		).toBe('This page belongs to a different profile. Reload before continuing.');
		expect(payloadErrorMessage({}, 'Fallback')).toBe('Fallback');
		expect(payloadErrorMessage(null, 'Fallback')).toBe('Fallback');
	});

	it('extracts action failure and error messages from either message or detail', () => {
		expect(
			actionErrorMessage({
				type: 'failure',
				data: { message: 'Choose a valid rating.' }
			})
		).toBe('Choose a valid rating.');
		expect(
			actionErrorMessage({
				type: 'error',
				error: { detail: 'This page belongs to a different profile. Reload before continuing.' }
			})
		).toBe('This page belongs to a different profile. Reload before continuing.');
		expect(actionErrorMessage({ type: 'error' }, 'Custom fallback')).toBe('Custom fallback');
	});

	it('maps network fetch TypeError rejections to domain fallback copy while preserving server Error messages', () => {
		expect(isNetworkFetchTypeError(new TypeError('Failed to fetch'))).toBe(true);
		expect(isNetworkFetchTypeError({ name: 'TypeError', message: 'Load failed' })).toBe(true);
		expect(isNetworkFetchTypeError(new Error('Database locked'))).toBe(false);

		expect(
			clientFetchErrorMessage(
				new TypeError('Failed to fetch'),
				'Shortlist could not be loaded.'
			)
		).toBe('Shortlist could not be loaded.');
		expect(
			clientFetchErrorMessage(
				new TypeError('NetworkError when attempting to fetch resource.'),
				'Librarr search failed.'
			)
		).toBe('Librarr search failed.');
		expect(
			clientFetchErrorMessage(
				{ name: 'TypeError', message: 'Load failed' },
				'Could not load digest preview.'
			)
		).toBe('Could not load digest preview.');
		expect(
			clientFetchErrorMessage(new Error('Database locked'), 'Past decisions could not be loaded.')
		).toBe('Database locked');
		expect(
			clientFetchErrorMessage(new Error('   '), 'Reading history could not be loaded.')
		).toBe('Reading history could not be loaded.');
		expect(clientFetchErrorMessage('unexpected', 'Could not load models.dev catalog.')).toBe(
			'Could not load models.dev catalog.'
		);
	});

	it('ensures terminal punctuation before concatenated score status sentences', () => {
		expect(ensureTerminalPunctuation('Reading history scores could not be loaded.')).toBe(
			'Reading history scores could not be loaded.'
		);
		expect(ensureTerminalPunctuation('Upstream scoring timed out')).toBe(
			'Upstream scoring timed out.'
		);
		expect(ensureTerminalPunctuation('Try again later!')).toBe('Try again later!');
		expect(ensureTerminalPunctuation('   ')).toBe('');
	});
});
