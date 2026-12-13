import { describe, expect, it } from 'vitest';
import {
	buildMutedAuthorKeySet,
	extractAuthorMatchKeys,
	extractPrimaryMutedAuthor,
	isAuthorMuted,
	normalizeMutedAuthorKey
} from './muted-authors.js';
import { createNotificationChannels } from './notification-channels.js';

describe('muted-authors utilities', () => {
	it('normalizes Latin accents, initials, and suffixes', () => {
		expect(normalizeMutedAuthorKey('José Saramago')).toBe('jose saramago');
		expect(normalizeMutedAuthorKey('N. K. Jemisin')).toBe('nk jemisin');
		expect(normalizeMutedAuthorKey('Tamsyn Muir (Author)')).toBe('tamsyn muir');
		expect(normalizeMutedAuthorKey('Walter M. Miller Jr.')).toBe('walter m miller');
	});

	it('matches single and co-authored strings against muted keys', () => {
		const mutedKeys = buildMutedAuthorKeySet([
			{ key: 'tamsyn muir', name: 'Tamsyn Muir' },
			{ key: 'jose saramago', name: 'José Saramago' }
		]);
		expect(isAuthorMuted('Tamsyn Muir', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Tamsyn Muir & Guest Editor', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Jose Saramago', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Ursula K. Le Guin', mutedKeys)).toBe(false);
	});

	it('handles inverted Last, First pairs, compound surname particles, suffixes, and comma-separated co-authors', () => {
		expect(extractAuthorMatchKeys('Atkinson, Kate')).toEqual(['kate atkinson']);
		expect(extractAuthorMatchKeys('Le Guin, Ursula K.')).toEqual(['ursula k le guin']);
		expect(extractAuthorMatchKeys('De La Cruz, Melissa')).toEqual(['melissa de la cruz']);
		expect(extractAuthorMatchKeys('Kurt Vonnegut, Jr.')).toEqual(['kurt vonnegut']);
		expect(extractAuthorMatchKeys('Kurt Vonnegut, Jr. (Author)')).toEqual(['kurt vonnegut']);
		expect(extractAuthorMatchKeys('Neil Gaiman, Terry Pratchett')).toEqual([
			'neil gaiman',
			'terry pratchett'
		]);
		expect(extractAuthorMatchKeys('Kurt Vonnegut, Jr., Terry Pratchett')).toEqual([
			'kurt vonnegut',
			'terry pratchett'
		]);
		expect(extractAuthorMatchKeys('Neil Gaiman (Author, Editor), Terry Pratchett')).toEqual([
			'neil gaiman',
			'terry pratchett'
		]);
		expect(extractAuthorMatchKeys('Tamsyn Muir, N. K. Jemisin, Susanna Clarke')).toEqual([
			'tamsyn muir',
			'nk jemisin',
			'susanna clarke'
		]);

		const mutedKeys = buildMutedAuthorKeySet([
			{ key: 'kate atkinson', name: 'Atkinson, Kate' },
			{ key: 'ursula k le guin', name: 'Ursula K. Le Guin' },
			{ key: 'terry pratchett', name: 'Terry Pratchett' },
			{ key: 'kurt vonnegut', name: 'Kurt Vonnegut' }
		]);
		expect(isAuthorMuted('Kate Atkinson', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Atkinson, Kate', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Le Guin, Ursula K.', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Neil Gaiman, Terry Pratchett', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Kurt Vonnegut, Jr.', mutedKeys)).toBe(true);
		expect(isAuthorMuted('Morton, Kate', mutedKeys)).toBe(false);
	});

	it('extracts primary contributor key and display name matching backend normalization', () => {
		expect(extractPrimaryMutedAuthor('Tamsyn Muir')).toEqual({
			key: 'tamsyn muir',
			name: 'Tamsyn Muir'
		});
		expect(extractPrimaryMutedAuthor('José Saramago')).toEqual({
			key: 'jose saramago',
			name: 'José Saramago'
		});
		expect(extractPrimaryMutedAuthor('N. K. Jemisin')).toEqual({
			key: 'nk jemisin',
			name: 'N. K. Jemisin'
		});
		expect(extractPrimaryMutedAuthor('Tamsyn Muir (Author)')).toEqual({
			key: 'tamsyn muir',
			name: 'Tamsyn Muir'
		});
		expect(extractPrimaryMutedAuthor('Walter M. Miller Jr.')).toEqual({
			key: 'walter m miller',
			name: 'Walter M. Miller Jr.'
		});
		expect(extractPrimaryMutedAuthor('Tamsyn Muir et al.')).toEqual({
			key: 'tamsyn muir',
			name: 'Tamsyn Muir'
		});
		expect(extractPrimaryMutedAuthor('Tamsyn Muir & Guest Editor')).toEqual({
			key: 'tamsyn muir',
			name: 'Tamsyn Muir'
		});
		expect(extractPrimaryMutedAuthor('Neil Gaiman and Terry Pratchett')).toEqual({
			key: 'neil gaiman',
			name: 'Neil Gaiman'
		});
		expect(extractPrimaryMutedAuthor('Amal El-Mohtar / Max Gladstone')).toEqual({
			key: 'amal el mohtar',
			name: 'Amal El-Mohtar'
		});
		expect(extractPrimaryMutedAuthor('José Saramago; Margaret Jull Costa')).toEqual({
			key: 'jose saramago',
			name: 'José Saramago'
		});
		expect(extractPrimaryMutedAuthor('N. K. Jemisin + Guest Coauthor')).toEqual({
			key: 'nk jemisin',
			name: 'N. K. Jemisin'
		});
		// Inverted and comma-separated forms must agree with extractAuthorMatchKeys
		// (and the backend display map): flipped key, backend-style display label.
		expect(extractPrimaryMutedAuthor('Atkinson, Kate')).toEqual({
			key: 'kate atkinson',
			name: 'Atkinson, Kate'
		});
		expect(extractPrimaryMutedAuthor('Le Guin, Ursula K.')).toEqual({
			key: 'ursula k le guin',
			name: 'Le Guin, Ursula K.'
		});
		expect(extractPrimaryMutedAuthor('De La Cruz, Melissa')).toEqual({
			key: 'melissa de la cruz',
			name: 'De La Cruz, Melissa'
		});
		expect(extractPrimaryMutedAuthor('Kurt Vonnegut, Jr.')).toEqual({
			key: 'kurt vonnegut',
			name: 'Kurt Vonnegut'
		});
		expect(extractPrimaryMutedAuthor('Neil Gaiman, Terry Pratchett')).toEqual({
			key: 'neil gaiman',
			name: 'Neil Gaiman'
		});
		expect(extractPrimaryMutedAuthor('Kurt Vonnegut, Jr., Terry Pratchett')).toEqual({
			key: 'kurt vonnegut',
			name: 'Kurt Vonnegut'
		});
		expect(extractPrimaryMutedAuthor('Unknown')).toBeNull();
		expect(extractPrimaryMutedAuthor('Unknown Author')).toBeNull();
		expect(extractPrimaryMutedAuthor('   ')).toBeNull();
		expect(extractPrimaryMutedAuthor(null)).toBeNull();
		expect(extractPrimaryMutedAuthor(undefined)).toBeNull();
		// Primary key is always the first match key from the shared parser.
		for (const author of [
			'Tamsyn Muir & Guest Editor',
			'Atkinson, Kate',
			'Neil Gaiman, Terry Pratchett',
			'N. K. Jemisin + Guest Coauthor'
		]) {
			expect(extractPrimaryMutedAuthor(author)?.key).toBe(
				extractAuthorMatchKeys(author)[0]
			);
		}
	});
});

describe('notification channels muted author undo banners', () => {
	it('creates and clears a muted-author undo banner in the toast stack', () => {
		const channels = createNotificationChannels(undefined, { autoDismiss: false });
		channels.applyForm({
			message: 'Muted Tamsyn Muir. Hidden from Discover and weekly digests.',
			undo_muted_author: { key: 'tamsyn muir', name: 'Tamsyn Muir' },
			undo_label: 'muting Tamsyn Muir'
		});

		const state = channels.getState();
		expect(state.undoBanners).toHaveLength(1);
		expect(state.undoBanners[0]).toMatchObject({
			key: 'undo-mute-tamsyn muir',
			decisions: [],
			mutedAuthor: { key: 'tamsyn muir', name: 'Tamsyn Muir' },
			message: 'Muted Tamsyn Muir. Hidden from Discover and weekly digests.'
		});
		expect(state.transientNotice).toBeNull();

		channels.clearUndoKey('undo-mute-tamsyn muir');
		expect(channels.getState().undoBanners).toHaveLength(0);
	});
});
