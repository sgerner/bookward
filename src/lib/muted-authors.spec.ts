import { describe, expect, it } from 'vitest';
import {
	buildMutedAuthorKeySet,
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
