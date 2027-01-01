import { extractReadContributors } from './reading-history-metadata.js';

export type MuteRuleMode = 'hide' | 'label';

export type PersonalRuleLabelKind = 'author' | 'series' | 'genre';

export type PersonalRuleLabel = {
	kind: PersonalRuleLabelKind;
	key: string;
	name: string;
	label: string;
};

export const MAX_MUTE_RULE_LABEL_TEXT_LENGTH = 80;

export function normalizeMuteRuleMode(value: unknown): MuteRuleMode {
	return String(value ?? '').trim().toLowerCase() === 'label' ? 'label' : 'hide';
}

export function normalizeMuteRuleLabelText(value: unknown): string {
	if (value === null || value === undefined) return '';
	const cleaned = String(value).normalize('NFKC').replace(/\s+/g, ' ').trim();
	if (cleaned.length > MAX_MUTE_RULE_LABEL_TEXT_LENGTH) {
		return cleaned.slice(0, MAX_MUTE_RULE_LABEL_TEXT_LENGTH).trim();
	}
	return cleaned;
}

export function getMuteRuleMode(
	entry: { mode?: string | null } | null | undefined
): MuteRuleMode {
	return normalizeMuteRuleMode(entry?.mode);
}

export function getMuteRuleLabelDisplay(entry: {
	key?: string | null;
	name?: string | null;
	label_text?: string | null;
}): string {
	const custom = normalizeMuteRuleLabelText(entry?.label_text);
	if (custom) return custom;
	return String(entry?.name ?? entry?.key ?? '').trim();
}

export type MutedAuthor = {
	key: string;
	name: string;
	mode?: MuteRuleMode;
	label_text?: string;
};

export type FollowedAuthor = MutedAuthor;

const AUTHOR_SUFFIXES = new Set([
	'jr',
	'sr',
	'ii',
	'iii',
	'iv',
	'v',
	'vi',
	'vii',
	'viii',
	'phd',
	'md'
]);
const INVERTED_SURNAME_PARTICLES = new Set([
	'da',
	'de',
	'del',
	'della',
	'des',
	'di',
	'du',
	'el',
	'la',
	'le',
	'st',
	'van',
	'von'
]);
const INVERTED_COMPOUND_PARTICLES = new Set(['de la', 'van der', 'van den', 'von der']);
const NON_AUTHOR_KEYS = new Set([
	'',
	'unknown',
	'unknown author',
	'various',
	'various authors',
	'anonymous',
	'n a',
	'na',
	'none',
	'null',
	'et al'
]);
const ROLE_TAG_RE = /\s*(?:\([^)]*\)|\[[^\]]*\])\s*/g;
const ROLE_TAG_CAPTURE_RE = /\(([^()]+)\)|\[([^\[\]]+)\]/g;
const ROLE_CLAUSE_SPLIT_RE = /\s*(?:,|;|&|\/|\band\b)\s*/i;
const PRIMARY_ROLE_CLAUSE_RE =
	/^(?:goodreads\s+|primary\s+|original\s+|lead\s+)?(?:authors?|co-?authors?|writers?|creators?)$/i;
const SECONDARY_ROLE_CLAUSE_RE = new RegExp(
	'^(?:(?:series|general|volume|contributing|consulting|associate|managing|guest|anthology)\\s+)?(?:' +
		'translators?|translations?|translated(?:\\s+by\\b.*)?|trans\\.?|tr\\.?' +
		'|narrators?|narrations?|narrated(?:\\s+by\\b.*)?|readers?|read\\s+by\\b.*|performers?|performed(?:\\s+by\\b.*)?' +
		'|editors?|edited(?:\\s+by\\b.*)?|eds?\\.?|compilers?|compiled(?:\\s+by\\b.*)?' +
		'|illustrators?|illustrations?|illustrated(?:\\s+by\\b.*)?|illus\\.?' +
		'|artists?|cover\\s+(?:artists?|illustrators?|design(?:ers?)?)|photographers?' +
		'|introduction(?:\\s+by\\b.*)?|introducers?|forewords?(?:\\s+by\\b.*)?|afterwords?(?:\\s+by\\b.*)?' +
		'|prefaces?(?:\\s+by\\b.*)?|commentary|commentators?|notes|annotations?|annotated(?:\\s+by\\b.*)?' +
		'|adapters?|adaptations?|adapted(?:\\s+by\\b.*)?|contributors?' +
		')$',
	'i'
);
const CONTRIBUTOR_SPLIT_RE = /\s*(?:;|\/|\band\b|&|\+)\s*/i;
const COMMA_SPLIT_RE = /\s*,\s*/;
const ET_AL_SUFFIX_RE = /\s*,?\s*\bet\s+al\.?$/i;

function classifyRoleTag(inner: string): 'primary' | 'secondary' | null {
	const clauses = inner
		.split(ROLE_CLAUSE_SPLIT_RE)
		.map((part) => part.trim())
		.filter(Boolean);
	if (!clauses.length) return null;
	let sawPrimary = false;
	let sawSecondary = false;
	for (const clause of clauses) {
		if (PRIMARY_ROLE_CLAUSE_RE.test(clause)) {
			sawPrimary = true;
		} else if (SECONDARY_ROLE_CLAUSE_RE.test(clause)) {
			sawSecondary = true;
		} else {
			return null;
		}
	}
	if (sawPrimary) return 'primary';
	if (sawSecondary) return 'secondary';
	return null;
}

function classifyPartRoles(rawPart: string): {
	cleaned: string;
	isSecondary: boolean;
	sawRole: boolean;
} {
	let sawPrimary = false;
	let sawSecondary = false;
	if (rawPart.includes('(') || rawPart.includes('[')) {
		for (const match of rawPart.matchAll(ROLE_TAG_CAPTURE_RE)) {
			const inner = (match[1] ?? match[2] ?? '').trim();
			if (!inner) continue;
			const kind = classifyRoleTag(inner);
			if (kind === 'primary') {
				sawPrimary = true;
			} else if (kind === 'secondary') {
				sawSecondary = true;
			}
		}
	}
	const cleaned = rawPart
		.replace(ROLE_TAG_RE, ' ')
		.replace(ET_AL_SUFFIX_RE, '')
		.replace(/\s+/g, ' ')
		.trim();
	return {
		cleaned,
		isSecondary: sawSecondary && !sawPrimary,
		sawRole: sawPrimary || sawSecondary
	};
}

function splitOutsideParens(text: string, sepRe: RegExp): string[] {
	if (!text.includes('(') && !text.includes('[')) {
		return text
			.split(sepRe)
			.map((part) => part.trim())
			.filter(Boolean);
	}
	let parenDepth = 0;
	let bracketDepth = 0;
	let masked = '';
	for (const ch of text) {
		if (ch === '(') {
			parenDepth += 1;
			masked += '\0';
		} else if (ch === ')' && parenDepth > 0) {
			parenDepth -= 1;
			masked += '\0';
		} else if (ch === '[') {
			bracketDepth += 1;
			masked += '\0';
		} else if (ch === ']' && bracketDepth > 0) {
			bracketDepth -= 1;
			masked += '\0';
		} else if (parenDepth > 0 || bracketDepth > 0) {
			masked += '\0';
		} else {
			masked += ch;
		}
	}
	const globalRe = new RegExp(
		sepRe.source,
		sepRe.flags.includes('g') ? sepRe.flags : `${sepRe.flags}g`
	);
	const parts: string[] = [];
	let start = 0;
	for (const match of masked.matchAll(globalRe)) {
		const idx = match.index ?? 0;
		const piece = text.slice(start, idx).trim();
		if (piece) parts.push(piece);
		start = idx + match[0].length;
	}
	const tail = text.slice(start).trim();
	if (tail) parts.push(tail);
	return parts;
}

function looksLikeInvertedAuthorPair(
	key0: string,
	key1: string,
	hasRole0 = false,
	isSecondary1 = false
): boolean {
	if (hasRole0 || !key0 || !key1) return false;
	if (NON_AUTHOR_KEYS.has(key0) || NON_AUTHOR_KEYS.has(key1)) return false;
	const words0 = key0.split(' ');
	const surnameOk =
		words0.length === 1 ||
		(words0.length === 2 && INVERTED_SURNAME_PARTICLES.has(words0[0])) ||
		(words0.length === 3 && INVERTED_COMPOUND_PARTICLES.has(`${words0[0]} ${words0[1]}`));
	if (!surnameOk) return false;
	const words1 = key1.split(' ');
	let nonInitialCount = words1.length;
	while (nonInitialCount > 1 && words1[nonInitialCount - 1].length === 1) {
		nonInitialCount -= 1;
	}
	if (isSecondary1) {
		return nonInitialCount === 1;
	}
	return nonInitialCount <= 2;
}

function foldLatinText(value: string): string {
	return value
		.normalize('NFKD')
		.replace(/[\u0300-\u036f]/g, '')
		.toLowerCase()
		.replace(/[^a-z0-9\s]/g, ' ')
		.replace(/\s+/g, ' ')
		.trim();
}

export function normalizeMutedAuthorKey(value: string): string {
	const cleaned = value.replace(ROLE_TAG_RE, ' ').trim();
	const tokens = foldLatinText(cleaned).split(' ').filter(Boolean);
	if (!tokens.length) return '';
	const initials: string[] = [];
	while (tokens.length > 0 && tokens[0].length === 1) {
		initials.push(tokens.shift()!);
	}
	if (initials.length > 0) {
		tokens.unshift(initials.join(''));
	}
	while (tokens.length >= 2 && tokens[tokens.length - 2] === 'et' && tokens[tokens.length - 1] === 'al') {
		tokens.splice(-2, 2);
	}
	while (tokens.length > 0 && AUTHOR_SUFFIXES.has(tokens[tokens.length - 1])) {
		tokens.pop();
	}
	return tokens.join(' ');
}

function cleanAuthorDisplayName(value: string): string {
	return value
		.replace(ROLE_TAG_RE, ' ')
		.replace(ET_AL_SUFFIX_RE, '')
		.replace(/\s+/g, ' ')
		.replace(/[\s,]+$/, '')
		.trim();
}

function parseAuthorContributors(author: string | null | undefined): MutedAuthor[] {
	const raw = String(author ?? '')
		.trim()
		.replace(ET_AL_SUFFIX_RE, '')
		.trim();
	if (!raw) return [];
	const primaryPairs: MutedAuthor[] = [];
	const secondaryPairs: MutedAuthor[] = [];
	const seenPrimary = new Set<string>();
	const seenSecondary = new Set<string>();
	const addPair = (key: string, display: string, isSecondary: boolean) => {
		if (!key || NON_AUTHOR_KEYS.has(key)) return;
		const seen = isSecondary ? seenSecondary : seenPrimary;
		if (seen.has(key)) return;
		seen.add(key);
		const target = isSecondary ? secondaryPairs : primaryPairs;
		target.push({ key, name: cleanAuthorDisplayName(display) || display.trim() });
	};
	for (const segment of splitOutsideParens(raw, CONTRIBUTOR_SPLIT_RE)) {
		const commaParts = splitOutsideParens(segment, COMMA_SPLIT_RE);
		if (!commaParts.length) continue;
		const parsedParts: Array<{ cleaned: string; isSecondary: boolean; sawRole: boolean }> = [];
		for (const rawPart of commaParts) {
			const { cleaned, isSecondary, sawRole } = classifyPartRoles(rawPart);
			if (!cleaned) continue;
			const suffixToken = cleaned.replace(/\.+$/g, '').toLowerCase();
			if (AUTHOR_SUFFIXES.has(suffixToken) && parsedParts.length > 0) {
				if (sawRole) {
					const prev = parsedParts[parsedParts.length - 1];
					const mergedSecondary =
						(prev.isSecondary || isSecondary) &&
						!((prev.sawRole && !prev.isSecondary) || (sawRole && !isSecondary));
					parsedParts[parsedParts.length - 1] = {
						cleaned: prev.cleaned,
						isSecondary: mergedSecondary,
						sawRole: true
					};
				}
				continue;
			}
			const partKey = normalizeMutedAuthorKey(cleaned);
			if (!partKey || NON_AUTHOR_KEYS.has(partKey)) {
				continue;
			}
			parsedParts.push({ cleaned, isSecondary, sawRole });
		}
		if (!parsedParts.length) continue;
		if (parsedParts.length === 1) {
			const [only] = parsedParts;
			addPair(normalizeMutedAuthorKey(only.cleaned), only.cleaned, only.isSecondary);
			continue;
		}
		if (parsedParts.length === 2) {
			const [part0, part1] = parsedParts;
			const key0 = normalizeMutedAuthorKey(part0.cleaned);
			const key1 = normalizeMutedAuthorKey(part1.cleaned);
			if (looksLikeInvertedAuthorPair(key0, key1, part0.sawRole, part1.isSecondary)) {
				addPair(
					normalizeMutedAuthorKey(`${part1.cleaned} ${part0.cleaned}`),
					`${part0.cleaned}, ${part1.cleaned}`,
					part1.isSecondary
				);
				continue;
			}
		}
		for (const part of parsedParts) {
			addPair(normalizeMutedAuthorKey(part.cleaned), part.cleaned, part.isSecondary);
		}
	}
	return primaryPairs.length > 0 ? primaryPairs : secondaryPairs;
}

export function extractAuthorMatchKeys(author: string | null | undefined): string[] {
	return parseAuthorContributors(author).map((pair) => pair.key);
}

/** Each person named in a narrator or translator credit, in credit order. */
export function splitContributorCredit(credit: string): string[] {
	// Keys keep only Latin letters, so other scripts would be dropped: split those plainly.
	const names = /[^\p{Script=Latin}\P{L}]/u.test(credit)
		? extractReadContributors(credit)
		: // Without role tags, so that a tagged name is not ranked below the others.
			parseAuthorContributors(credit.replace(ROLE_TAG_RE, ' ')).map((pair) => pair.name);
	return names.length ? names : [credit];
}

export function extractPrimaryMutedAuthor(
	author: string | null | undefined,
	options?: { mode?: MuteRuleMode | null; label_text?: string | null }
): MutedAuthor | null {
	const primary = parseAuthorContributors(author)[0] ?? null;
	if (!primary) return null;
	const mode = normalizeMuteRuleMode(options?.mode);
	const labelText = normalizeMuteRuleLabelText(options?.label_text);
	return {
		...primary,
		...(mode === 'label' ? { mode } : {}),
		...(labelText ? { label_text: labelText } : {})
	};
}

export function buildMutedAuthorKeySet(
	mutedAuthors: ReadonlyArray<MutedAuthor> | null | undefined
): Set<string> {
	const set = new Set<string>();
	if (!Array.isArray(mutedAuthors)) return set;
	for (const entry of mutedAuthors) {
		if (getMuteRuleMode(entry) === 'label') continue;
		const key = String(entry?.key ?? '').trim().toLowerCase();
		if (key) set.add(key);
		for (const matchKey of extractAuthorMatchKeys(entry?.name)) {
			set.add(matchKey);
		}
	}
	return set;
}

export function getMatchedAuthorRuleLabels(
	author: string | null | undefined,
	mutedAuthors: ReadonlyArray<MutedAuthor> | null | undefined
): PersonalRuleLabel[] {
	if (!Array.isArray(mutedAuthors) || mutedAuthors.length === 0) return [];
	const authorKeys = new Set(extractAuthorMatchKeys(author));
	if (authorKeys.size === 0) return [];
	const matches: PersonalRuleLabel[] = [];
	const seen = new Set<string>();
	for (const entry of mutedAuthors) {
		if (getMuteRuleMode(entry) !== 'label') continue;
		const entryKey = String(entry?.key ?? '').trim().toLowerCase();
		if (!entryKey || seen.has(entryKey)) continue;
		const entryKeys = new Set<string>([entryKey, ...extractAuthorMatchKeys(entry?.name)]);
		const matched = [...authorKeys].some((key) => entryKeys.has(key));
		if (!matched) continue;
		seen.add(entryKey);
		matches.push({
			kind: 'author',
			key: entryKey,
			name: String(entry?.name ?? entryKey),
			label: getMuteRuleLabelDisplay(entry)
		});
	}
	return matches;
}

export function isAuthorMuted(
	author: string | null | undefined,
	mutedKeys: ReadonlySet<string>
): boolean {
	if (!mutedKeys.size) return false;
	return extractAuthorMatchKeys(author).some((key) => mutedKeys.has(key));
}

export const extractPrimaryFollowedAuthor = extractPrimaryMutedAuthor;
export const buildFollowedAuthorKeySet = buildMutedAuthorKeySet;
export const isAuthorFollowed = isAuthorMuted;

export function findMatchedFollowedAuthor(
	author: string | null | undefined,
	followedAuthors: ReadonlyArray<FollowedAuthor> | null | undefined
): FollowedAuthor | undefined {
	if (!Array.isArray(followedAuthors) || followedAuthors.length === 0) return undefined;
	const authorKeys = extractAuthorMatchKeys(author);
	if (authorKeys.length === 0) return undefined;

	const entryKeySets = followedAuthors.map((entry) => ({
		entry,
		exactKey: String(entry?.key ?? '').trim().toLowerCase(),
		keys: buildFollowedAuthorKeySet([entry])
	}));

	for (const key of authorKeys) {
		const exactMatch = entryKeySets.find((item) => item.exactKey === key);
		if (exactMatch) return exactMatch.entry;
		const keySetMatch = entryKeySets.find((item) => item.keys.has(key));
		if (keySetMatch) return keySetMatch.entry;
	}
	return undefined;
}
