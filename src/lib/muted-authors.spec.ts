import { describe, expect, it } from 'vitest';
import {
	buildFollowedAuthorKeySet,
	buildMutedAuthorKeySet,
	extractAuthorMatchKeys,
	extractPrimaryFollowedAuthor,
	extractPrimaryMutedAuthor,
	findMatchedFollowedAuthor,
	getMatchedAuthorRuleLabels,
	getMuteRuleLabelDisplay,
	getMuteRuleMode,
	isAuthorFollowed,
	isAuthorMuted,
	MAX_MUTE_RULE_LABEL_TEXT_LENGTH,
	normalizeMutedAuthorKey,
	normalizeMuteRuleLabelText,
	normalizeMuteRuleMode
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
			'N. K. Jemisin + Guest Coauthor',
			'Martin, George R. R.',
			'Poe, Edgar Allan',
			'Le Guin, Ursula Kroeber'
		]) {
			expect(extractPrimaryMutedAuthor(author)?.key).toBe(
				extractAuthorMatchKeys(author)[0]
			);
		}
	});

	it('handles inverted middle-name, multi-initial, particle-surname, non-collision, and mononym translator cases', () => {
		const invertedCases: Array<[string, string, string]> = [
			['George R. R. Martin', 'Martin, George R. R.', 'george r r martin'],
			['Edgar Allan Poe', 'Poe, Edgar Allan', 'edgar allan poe'],
			['Arthur Conan Doyle', 'Doyle, Arthur Conan', 'arthur conan doyle'],
			['David Foster Wallace', 'Wallace, David Foster', 'david foster wallace'],
			['Harriet Beecher Stowe', 'Stowe, Harriet Beecher', 'harriet beecher stowe'],
			['Ursula Kroeber Le Guin', 'Le Guin, Ursula Kroeber', 'ursula kroeber le guin'],
			['Ursula Kroeber L. Le Guin', 'Le Guin, Ursula Kroeber L.', 'ursula kroeber l le guin']
		];

		for (const [direct, inverted, expectedKey] of invertedCases) {
			expect(extractAuthorMatchKeys(direct)).toEqual([expectedKey]);
			expect(extractAuthorMatchKeys(inverted)).toEqual([expectedKey]);
			expect(extractPrimaryMutedAuthor(inverted)).toEqual({
				key: expectedKey,
				name: inverted
			});
			const mutedKeys = buildMutedAuthorKeySet([{ key: expectedKey, name: inverted }]);
			expect(isAuthorMuted(direct, mutedKeys)).toBe(true);
			expect(isAuthorMuted(inverted, mutedKeys)).toBe(true);
		}

		// Bare surname non-collision: muting "Martin, George R. R." must not mute "Martin, Mary Jane".
		const martinMutedKeys = buildMutedAuthorKeySet([
			extractPrimaryMutedAuthor('Martin, George R. R.')!
		]);
		expect(isAuthorMuted('George R. R. Martin', martinMutedKeys)).toBe(true);
		expect(isAuthorMuted('Martin, Mary Jane', martinMutedKeys)).toBe(false);
		expect(isAuthorMuted('Mary Jane Martin', martinMutedKeys)).toBe(false);

		// Mononym primary author + secondary-role contributor must not invert.
		expect(extractAuthorMatchKeys('Homer, Emily Wilson (Translator)')).toEqual(['homer']);
		expect(extractAuthorMatchKeys('Homer, Emily Wilson (Translator)')).not.toContain(
			'emily wilson homer'
		);
		expect(extractPrimaryMutedAuthor('Homer, Emily Wilson (Translator)')).toEqual({
			key: 'homer',
			name: 'Homer'
		});
		expect(extractAuthorMatchKeys('Plato, Desmond Lee (Translator)')).toEqual(['plato']);

		// Inverted single-token or trailing-initial secondary contributor still inverts when no primary exists.
		expect(extractAuthorMatchKeys('Wilson, Emily (Translator)')).toEqual(['emily wilson']);
		expect(extractAuthorMatchKeys('Martin, George R. R. (Editor)')).toEqual([
			'george r r martin'
		]);
	});

	it('matches followed secondary co-authors and preserves credit order with exact primary preference', () => {
		const bobOnly = [{ key: 'bob jones', name: 'Bob Jones' }];
		expect(findMatchedFollowedAuthor('Alice Smith & Bob Jones', bobOnly)).toEqual({
			key: 'bob jones',
			name: 'Bob Jones'
		});
		expect(findMatchedFollowedAuthor('Alice Smith, Bob Jones', bobOnly)).toEqual({
			key: 'bob jones',
			name: 'Bob Jones'
		});
		expect(findMatchedFollowedAuthor('Alice Smith & Carol Reed', bobOnly)).toBeUndefined();

		// When multiple co-authors are followed, match in credit order regardless of followedAuthors list order.
		const secondaryListedFirst = [
			{ key: 'bob jones', name: 'Bob Jones' },
			{ key: 'alice smith', name: 'Alice Smith' }
		];
		expect(findMatchedFollowedAuthor('Alice Smith & Bob Jones', secondaryListedFirst)).toEqual({
			key: 'alice smith',
			name: 'Alice Smith'
		});

		// Prefer an exact primary key match over a co-authored entry that only matches via entry.name.
		const coAuthoredEntryFirst = [
			{ key: 'carol reed', name: 'Carol Reed & Alice Smith' },
			{ key: 'alice smith', name: 'Alice Smith' }
		];
		expect(findMatchedFollowedAuthor('Alice Smith & Bob Jones', coAuthoredEntryFirst)).toEqual({
			key: 'alice smith',
			name: 'Alice Smith'
		});

		// Falls back to normalized entry name key sets (e.g. inverted or accented entries).
		const invertedEntry = [{ key: 'legacy-atkinson', name: 'Atkinson, Kate' }];
		expect(findMatchedFollowedAuthor('Alice Smith & Kate Atkinson', invertedEntry)).toEqual({
			key: 'legacy-atkinson',
			name: 'Atkinson, Kate'
		});

		expect(findMatchedFollowedAuthor('Alice Smith & Bob Jones', [])).toBeUndefined();
		expect(findMatchedFollowedAuthor('', bobOnly)).toBeUndefined();
		expect(findMatchedFollowedAuthor(null, bobOnly)).toBeUndefined();
	});

	it('normalizes mute rule mode and label text, skips label-mode entries in hide sets, and computes matched author labels', () => {
		expect(normalizeMuteRuleMode(undefined)).toBe('hide');
		expect(normalizeMuteRuleMode('other')).toBe('hide');
		expect(normalizeMuteRuleMode('LABEL')).toBe('label');
		expect(getMuteRuleMode({})).toBe('hide');
		expect(getMuteRuleMode({ mode: 'label' })).toBe('label');

		const overlong = '  ' + 'B'.repeat(100) + '  ';
		expect(normalizeMuteRuleLabelText(overlong)).toBe('B'.repeat(MAX_MUTE_RULE_LABEL_TEXT_LENGTH));
		expect(normalizeMuteRuleLabelText('   ')).toBe('');

		expect(
			getMuteRuleLabelDisplay({ key: 'tamsyn muir', name: 'Tamsyn Muir' })
		).toBe('Tamsyn Muir');
		expect(
			getMuteRuleLabelDisplay({
				key: 'tamsyn muir',
				name: 'Tamsyn Muir',
				label_text: '  Wait for paperback  '
			})
		).toBe('Wait for paperback');

		const rules = [
			{ key: 'tamsyn muir', name: 'Tamsyn Muir', mode: 'label' as const, label_text: 'Wait for paperback' },
			{ key: 'nk jemisin', name: 'N. K. Jemisin', mode: 'label' as const },
			{ key: 'jose saramago', name: 'José Saramago', mode: 'hide' as const }
		];
		const hideKeys = buildMutedAuthorKeySet(rules);
		expect(hideKeys.has('jose saramago')).toBe(true);
		expect(hideKeys.has('tamsyn muir')).toBe(false);
		expect(hideKeys.has('nk jemisin')).toBe(false);

		expect(getMatchedAuthorRuleLabels('Tamsyn Muir & N. K. Jemisin', rules)).toEqual([
			{
				kind: 'author',
				key: 'tamsyn muir',
				name: 'Tamsyn Muir',
				label: 'Wait for paperback'
			},
			{
				kind: 'author',
				key: 'nk jemisin',
				name: 'N. K. Jemisin',
				label: 'N. K. Jemisin'
			}
		]);
		expect(getMatchedAuthorRuleLabels('José Saramago', rules)).toEqual([]);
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

	it('matches followed authors with Latin folding and creates follow/unfollow undo banners', () => {
		expect(extractPrimaryFollowedAuthor('José Saramago')).toEqual({
			key: 'jose saramago',
			name: 'José Saramago'
		});
		const followedKeys = buildFollowedAuthorKeySet([
			{ key: 'jose saramago', name: 'José Saramago' },
			{ key: 'nk jemisin', name: 'N. K. Jemisin' }
		]);
		expect(isAuthorFollowed('Jose Saramago', followedKeys)).toBe(true);
		expect(isAuthorFollowed('N. K. Jemisin & Guest', followedKeys)).toBe(true);
		expect(isAuthorFollowed('Tamsyn Muir', followedKeys)).toBe(false);

		const channels = createNotificationChannels(undefined, { autoDismiss: false });
		channels.applyForm({
			message: 'Following N. K. Jemisin.',
			undo_followed_author: { key: 'nk jemisin', name: 'N. K. Jemisin', action: 'follow' },
			undo_label: 'following N. K. Jemisin'
		});

		let state = channels.getState();
		expect(state.undoBanners).toHaveLength(1);
		expect(state.undoBanners[0]).toMatchObject({
			key: 'undo-follow-nk jemisin',
			followedAuthor: { key: 'nk jemisin', name: 'N. K. Jemisin', action: 'follow' },
			message: 'Following N. K. Jemisin.'
		});

		channels.applyForm({
			message: 'Unfollowed N. K. Jemisin.',
			undo_followed_author: { key: 'nk jemisin', name: 'N. K. Jemisin', action: 'unfollow' },
			undo_label: 'unfollowing N. K. Jemisin'
		});
		state = channels.getState();
		expect(state.undoBanners).toHaveLength(1);
		expect(state.undoBanners[0]).toMatchObject({
			key: 'undo-follow-nk jemisin',
			followedAuthor: { key: 'nk jemisin', name: 'N. K. Jemisin', action: 'unfollow' },
			message: 'Unfollowed N. K. Jemisin.'
		});
	});
});
