import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const REPO_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const dockerfilePath = join(REPO_ROOT, 'Dockerfile');
const dockerignorePath = join(REPO_ROOT, '.dockerignore');
const engineDockerfilePath = join(REPO_ROOT, 'engine', 'Dockerfile');
const engineDockerignorePath = join(REPO_ROOT, 'engine', '.dockerignore');
const ciWorkflowPath = join(REPO_ROOT, '.github', 'workflows', 'ci.yml');

function readConfigLines(filePath: string): string[] {
	return readFileSync(filePath, 'utf8')
		.split(/\r?\n/)
		.map((line) => line.trim())
		.filter((line) => line.length > 0 && !line.startsWith('#'));
}

function globToRegExp(pattern: string): RegExp {
	const normalized = pattern.replace(/\/+$/, '');
	if (normalized.startsWith('**/')) {
		const suffix = normalized
			.slice(3)
			.replace(/[.+^${}()|[\]\\]/g, '\\$&')
			.replace(/\*/g, '[^/]*');
		return new RegExp(`(?:^|/)${suffix}(?:/|$)`);
	}
	const escaped = normalized
		.replace(/[.+^${}()|[\]\\]/g, '\\$&')
		.replace(/\*/g, '[^/]*');
	return new RegExp(`^${escaped}(?:/|$)`);
}

function isIgnoredByDockerignore(relativePath: string, rules: string[]): boolean {
	let ignored = false;
	for (const rule of rules) {
		const negated = rule.startsWith('!');
		const pattern = negated ? rule.slice(1).trim() : rule;
		if (!pattern) continue;
		if (globToRegExp(pattern).test(relativePath)) {
			ignored = !negated;
		}
	}
	return ignored;
}

const FROM_STAGE_REGEX = /^FROM(?:\s+--platform=(\S+))?\s+(?!--)(\S+)(?:\s+AS\s+(\S+))?$/i;
const PINNED_IMAGE_REGEX = /^([^\s@]+)@sha256:([0-9a-f]{64})$/;

interface DockerStageHeader {
	stageName: string;
	platform: string | null;
	image: string;
}

function parseStageHeaders(dockerfileLines: string[]): DockerStageHeader[] {
	const headers: DockerStageHeader[] = [];
	for (const line of dockerfileLines) {
		const fromMatch = FROM_STAGE_REGEX.exec(line);
		if (fromMatch) {
			headers.push({
				platform: fromMatch[1] ?? null,
				image: fromMatch[2],
				stageName: fromMatch[3] ?? '',
			});
		}
	}
	return headers;
}

function parseStagePlatforms(dockerfileLines: string[]): Map<string, string | null> {
	const platforms = new Map<string, string | null>();
	for (const header of parseStageHeaders(dockerfileLines)) {
		platforms.set(header.stageName, header.platform);
	}
	return platforms;
}

function parseStageInstructions(dockerfileLines: string[], stageName: string): string[] {
	const stages = new Map<string, string[]>();
	let currentStage: string | null = null;

	for (const line of dockerfileLines) {
		const fromMatch = FROM_STAGE_REGEX.exec(line);
		if (fromMatch) {
			currentStage = fromMatch[3] ?? '';
			stages.set(currentStage, []);
			continue;
		}
		if (currentStage !== null) {
			stages.get(currentStage)?.push(line);
		}
	}

	return stages.get(stageName) ?? [];
}

function validateStageImagePinsAndParity(
	fileLabel: string,
	stageHeaders: DockerStageHeader[],
	parityStages: { first: string; second: string; expectedRepo: string },
	errors: string[],
): void {
	const priorStages = new Set<string>();
	const pinnedByStage = new Map<string, { repo: string; digest: string }>();

	for (const header of stageHeaders) {
		const stageLabel = header.stageName || '<unnamed>';
		const isInternalStageRef = priorStages.has(header.image.toLowerCase());
		if (!isInternalStageRef) {
			const pinnedMatch = PINNED_IMAGE_REGEX.exec(header.image);
			if (!pinnedMatch) {
				errors.push(
					`${fileLabel} ${stageLabel} stage base image must be pinned with a 64-character lowercase @sha256: digest`,
				);
			} else if (header.stageName) {
				pinnedByStage.set(header.stageName, {
					repo: pinnedMatch[1],
					digest: pinnedMatch[2],
				});
			}
		}
		if (header.stageName) {
			priorStages.add(header.stageName.toLowerCase());
		}
	}

	const firstPinned = pinnedByStage.get(parityStages.first);
	const secondPinned = pinnedByStage.get(parityStages.second);
	if (firstPinned && firstPinned.repo !== parityStages.expectedRepo) {
		errors.push(
			`${fileLabel} ${parityStages.first} stage must use ${parityStages.expectedRepo}`,
		);
	}
	if (secondPinned && secondPinned.repo !== parityStages.expectedRepo) {
		errors.push(
			`${fileLabel} ${parityStages.second} stage must use ${parityStages.expectedRepo}`,
		);
	}
	if (
		firstPinned &&
		secondPinned &&
		firstPinned.repo === parityStages.expectedRepo &&
		secondPinned.repo === parityStages.expectedRepo &&
		firstPinned.digest !== secondPinned.digest
	) {
		errors.push(
			`${fileLabel} ${parityStages.first} and ${parityStages.second} stages must share the same ${parityStages.expectedRepo} @sha256: digest`,
		);
	}
}

function joinContinuedLines(dockerfileLines: string[]): string[] {
	const joined: string[] = [];
	let buffer = '';
	for (const line of dockerfileLines) {
		if (line.endsWith('\\')) {
			const withoutSlash = line.slice(0, -1).trimEnd();
			buffer = buffer ? `${buffer} ${withoutSlash}` : withoutSlash;
		} else if (buffer) {
			joined.push(`${buffer} ${line}`);
			buffer = '';
		} else {
			joined.push(line);
		}
	}
	if (buffer) {
		joined.push(buffer);
	}
	return joined;
}

function extractPipRequirementTarget(tokens: string[]): string | null {
	for (let i = 0; i < tokens.length; i += 1) {
		const token = tokens[i];
		if ((token === '-r' || token === '--requirement') && i + 1 < tokens.length) {
			return tokens[i + 1].replace(/^\.\//, '');
		}
		if (token.startsWith('--requirement=')) {
			return token.slice('--requirement='.length).replace(/^\.\//, '');
		}
	}
	return null;
}

function isPipWheelsInstall(tokens: string[]): boolean {
	for (let i = 0; i < tokens.length; i += 1) {
		const token = tokens[i];
		if ((token === '--find-links' || token === '-f') && tokens[i + 1] === '/wheels') {
			return true;
		}
		if (token === '--find-links=/wheels' || token.startsWith('/wheels/')) {
			return true;
		}
	}
	return false;
}

function isPipWheelDirTarget(tokens: string[], targetDir: string): boolean {
	for (let i = 0; i < tokens.length; i += 1) {
		const token = tokens[i];
		if ((token === '--wheel-dir' || token === '-w') && tokens[i + 1] === targetDir) {
			return true;
		}
		if (token === `--wheel-dir=${targetDir}` || token === `-w=${targetDir}`) {
			return true;
		}
	}
	return false;
}

function hasStrictOnlyBinaryAll(tokens: string[]): boolean {
	if (!tokens.includes('--only-binary=:all:')) {
		return false;
	}
	return !tokens.some(
		(token) =>
			token === '--no-binary' ||
			token.startsWith('--no-binary=') ||
			token === '--prefer-binary' ||
			token === '--only-binary' ||
			(token.startsWith('--only-binary=') && token !== '--only-binary=:all:'),
	);
}

function validateEngineDockerConfig(dockerfileLines: string[]): string[] {
	const errors: string[] = [];
	const joinedLines = joinContinuedLines(dockerfileLines);
	const stageHeaders = parseStageHeaders(joinedLines);

	const stageNames: string[] = [];
	const seenStages = new Set<string>();
	const stagePlatforms = new Map<string, string | null>();
	for (const header of stageHeaders) {
		const { platform, stageName } = header;
		if (!stageName) {
			errors.push('engine/Dockerfile must name every FROM stage');
		} else if (seenStages.has(stageName)) {
			errors.push(`engine/Dockerfile defines duplicate stage ${stageName}`);
		}
		if (!seenStages.has(stageName)) {
			seenStages.add(stageName);
			stageNames.push(stageName);
			stagePlatforms.set(stageName, platform);
		}
	}

	validateStageImagePinsAndParity(
		'engine/Dockerfile',
		stageHeaders,
		{ first: 'build', second: 'runtime', expectedRepo: 'python:3.12-slim' },
		errors,
	);

	for (const requiredStage of ['export', 'build', 'runtime']) {
		if (parseStageInstructions(joinedLines, requiredStage).length === 0) {
			errors.push(`engine/Dockerfile missing ${requiredStage} stage`);
		}
	}

	for (const hostStage of ['export', 'build']) {
		if (seenStages.has(hostStage) && stagePlatforms.get(hostStage) !== '$BUILDPLATFORM') {
			errors.push(`engine/Dockerfile ${hostStage} stage must set --platform=$BUILDPLATFORM`);
		}
	}
	if (seenStages.has('runtime') && stagePlatforms.get('runtime') !== null) {
		errors.push('engine/Dockerfile runtime stage must omit --platform');
	}

	let sawBuildRequirementsInstall = false;
	let sawRuntimeRequirementsInstall = false;
	let sawWheelsInstall = false;
	let buildWheelCount = 0;

	for (const stageName of stageNames) {
		const stageLabel = stageName || '<unnamed>';
		const instructions = parseStageInstructions(joinedLines, stageName);
		if (instructions.some(isRootContextCopyInstruction)) {
			errors.push(`engine/Dockerfile ${stageLabel} stage must not copy the root build context`);
		}
		for (const instruction of instructions) {
			if (!/^RUN\s+/i.test(instruction)) continue;
			const subcommands = instruction
				.replace(/^RUN\s+/i, '')
				.split(/&&|\|\||;/)
				.map((part) => part.trim())
				.filter(Boolean);

			for (const subcommand of subcommands) {
				if (/\bpip3?\s+wheel(?:\s|$)/.test(subcommand)) {
					const tokens = subcommand.split(/\s+/).filter(Boolean);
					if (
						stageName === 'build' &&
						isPipWheelDirTarget(tokens, '/wheels') &&
						buildWheelCount === 0
					) {
						buildWheelCount += 1;
						for (const requiredFlag of [
							'--no-cache-dir',
							'--no-deps',
							'--no-build-isolation',
							'--no-index',
						]) {
							if (!tokens.includes(requiredFlag)) {
								errors.push(
									`engine/Dockerfile build stage pip wheel for /wheels must pass ${requiredFlag}`,
								);
							}
						}
					} else {
						errors.push(
							`engine/Dockerfile ${stageLabel} stage contains unexpected pip wheel command: ${subcommand}`,
						);
					}
					continue;
				}
				if (!/\bpip3?\s+install(?:\s|$)/.test(subcommand)) continue;
				const tokens = subcommand.split(/\s+/).filter(Boolean);
				const requirementTarget = extractPipRequirementTarget(tokens);

				if (stageName === 'build' && requirementTarget === 'build-requirements.txt') {
					sawBuildRequirementsInstall = true;
					if (!tokens.includes('--no-deps')) {
						errors.push(
							'engine/Dockerfile build stage pip install for build-requirements.txt must pass --no-deps',
						);
					}
					if (!tokens.includes('--require-hashes')) {
						errors.push(
							'engine/Dockerfile build stage pip install for build-requirements.txt must pass --require-hashes',
						);
					}
					if (!hasStrictOnlyBinaryAll(tokens)) {
						errors.push(
							'engine/Dockerfile build stage pip install for build-requirements.txt must pass --only-binary=:all:',
						);
					}
				} else if (stageName === 'runtime' && requirementTarget === 'requirements.txt') {
					sawRuntimeRequirementsInstall = true;
					if (!tokens.includes('--no-deps')) {
						errors.push(
							'engine/Dockerfile runtime stage pip install for requirements.txt must pass --no-deps',
						);
					}
					if (!tokens.includes('--require-hashes')) {
						errors.push(
							'engine/Dockerfile runtime stage pip install for requirements.txt must pass --require-hashes',
						);
					}
					if (!hasStrictOnlyBinaryAll(tokens)) {
						errors.push(
							'engine/Dockerfile runtime stage pip install for requirements.txt must pass --only-binary=:all:',
						);
					}
				} else if (
					stageName === 'runtime' &&
					requirementTarget === null &&
					isPipWheelsInstall(tokens)
				) {
					sawWheelsInstall = true;
					if (!tokens.includes('--no-deps')) {
						errors.push(
							'engine/Dockerfile runtime stage pip install for /wheels must pass --no-deps',
						);
					}
					if (!tokens.includes('--no-index')) {
						errors.push(
							'engine/Dockerfile runtime stage pip install for /wheels must pass --no-index',
						);
					}
					if (!hasStrictOnlyBinaryAll(tokens)) {
						errors.push(
							'engine/Dockerfile runtime stage pip install for /wheels must pass --only-binary=:all:',
						);
					}
				} else {
					errors.push(
						`engine/Dockerfile ${stageLabel} stage contains unexpected pip install command: ${subcommand}`,
					);
					if (!tokens.includes('--no-deps')) {
						errors.push(`engine/Dockerfile ${stageLabel} stage pip install must pass --no-deps`);
					}
					if (!tokens.includes('--require-hashes')) {
						errors.push(
							`engine/Dockerfile ${stageLabel} stage pip install must pass --require-hashes`,
						);
					}
					if (!hasStrictOnlyBinaryAll(tokens)) {
						errors.push(
							`engine/Dockerfile ${stageLabel} stage pip install must pass --only-binary=:all:`,
						);
					}
				}
			}
		}
	}

	if (seenStages.has('build') && !sawBuildRequirementsInstall) {
		errors.push('engine/Dockerfile build stage must install build-requirements.txt with pip install');
	}
	if (seenStages.has('build') && buildWheelCount === 0) {
		errors.push('engine/Dockerfile build stage must build /wheels with pip wheel');
	}
	if (seenStages.has('runtime') && !sawRuntimeRequirementsInstall) {
		errors.push('engine/Dockerfile runtime stage must install requirements.txt with pip install');
	}
	if (seenStages.has('runtime') && !sawWheelsInstall) {
		errors.push('engine/Dockerfile runtime stage must install /wheels with pip install');
	}

	return errors;
}

function validateEngineRuntimeAndCiBackupConfig(
	dockerfileLines: string[],
	ciWorkflowSource: string,
): string[] {
	const errors: string[] = [];
	const runtimeStage = parseStageInstructions(joinContinuedLines(dockerfileLines), 'runtime');
	if (runtimeStage.length === 0) {
		errors.push('engine/Dockerfile missing runtime stage');
		return errors;
	}

	const envTokens = runtimeStage
		.filter((line) => line.startsWith('ENV '))
		.flatMap((line) => line.slice(4).trim().split(/\s+/));
	if (!envTokens.includes('AFTERWORD_DB=/data/afterword.db')) {
		errors.push('engine/Dockerfile runtime stage must set AFTERWORD_DB=/data/afterword.db');
	}
	if (!envTokens.includes('AFTERWORD_BACKUP_DIR=/backups')) {
		errors.push('engine/Dockerfile runtime stage must set AFTERWORD_BACKUP_DIR=/backups');
	}

	const userAfterwordIndex = runtimeStage.indexOf('USER afterword');
	if (userAfterwordIndex < 0) {
		errors.push('engine/Dockerfile runtime stage must switch to USER afterword');
	}

	const storagePrepIndex = runtimeStage.findIndex(
		(line) =>
			line.startsWith('RUN ') &&
			/mkdir\s+-p(?:\s+\S+)*\s+\/data(?:\s|$)/.test(line) &&
			/mkdir\s+-p(?:\s+\S+)*\s+\/backups(?:\s|$)/.test(line) &&
			/chown\s+-R\s+afterword:afterword(?:\s+\S+)*\s+\/data(?:\s|$)/.test(line) &&
			/chown\s+-R\s+afterword:afterword(?:\s+\S+)*\s+\/backups(?:\s|$)/.test(line),
	);
	if (storagePrepIndex < 0) {
		errors.push(
			'engine/Dockerfile runtime stage must create and chown /data and /backups for afterword',
		);
	} else if (userAfterwordIndex >= 0 && storagePrepIndex >= userAfterwordIndex) {
		errors.push('engine/Dockerfile runtime stage must create /data and /backups before USER afterword');
	}

	if (!runtimeStage.includes('VOLUME ["/data", "/backups"]')) {
		errors.push('engine/Dockerfile runtime stage must declare VOLUME ["/data", "/backups"]');
	}

	const engineRunMatch =
		/docker run -d[\s\S]*?--name bookward-smoke-engine[\s\S]*?bookward-engine:ci/.exec(
			ciWorkflowSource,
		);
	if (!engineRunMatch) {
		errors.push('ci.yml must boot bookward-smoke-engine from bookward-engine:ci');
	} else if (engineRunMatch[0].includes('AFTERWORD_BACKUP_DIR')) {
		errors.push(
			'ci.yml bookward-smoke-engine must rely on the image AFTERWORD_BACKUP_DIR default without -e override',
		);
	}

	const smokeExecIndex = ciWorkflowSource.indexOf('python /tmp/community_smoke.py');
	const backupExecMatch =
		/docker exec\s+-i\s+bookward-smoke-engine\s+python\s+-\s*<<'PY'([\s\S]*?)^\s*PY\b/m.exec(
			ciWorkflowSource,
		);
	if (smokeExecIndex < 0) {
		errors.push('ci.yml must run python /tmp/community_smoke.py');
	}
	if (!backupExecMatch) {
		errors.push(
			'ci.yml must run docker exec -i bookward-smoke-engine python heredoc to verify /backups',
		);
	} else {
		if (smokeExecIndex >= 0 && backupExecMatch.index <= smokeExecIndex) {
			errors.push('ci.yml must verify /backups on bookward-smoke-engine after community_smoke.py');
		}
		const scriptBody = backupExecMatch[1];
		for (const requiredToken of [
			'backup_directory()',
			'auth_backup_directory()',
			'Path("/backups")',
			'Path("/backups/auth-registry")',
			'create_backup()',
			'create_auth_backup()',
		]) {
			if (!scriptBody.includes(requiredToken)) {
				errors.push(`ci.yml /backups smoke check missing ${requiredToken}`);
			}
		}
	}

	return errors;
}

const REQUIRED_DOCKERIGNORE_RULES = [
	'backups',
	'**/.env*',
	'**/*.db*',
	'**/*.sqlite*',
	'**/*secret.key',
	'**/*.bookward-restore-in-progress.json*',
	'engine',
	'docs',
	'scripts',
	'.github',
	'.vscode',
	'.gitignore',
	'*.md',
	'compose*.yaml',
	'Dockerfile*',
	'.dockerignore',
	'**/*.spec.ts',
	'**/*.test.ts',
	'**/*.spec.js',
	'**/*.test.js',
	'src/lib/test-chrome.ts',
	'src/lib/test-workflow-yaml.ts',
	'src/lib/components/svelte-dom-test-harness.ts',
];

const EXCLUDED_DOCKER_CONTEXT_PATHS = [
	'backups',
	'backups/bookward-20260101T000000Z-12345678.sqlite3',
	'backups/bookward-20260101T000000Z-12345678.secret.key',
	'engine',
	'engine/afterword_engine/main.py',
	'docs',
	'docs/reading-workflow.md',
	'scripts',
	'scripts/community_smoke.py',
	'.github',
	'.github/workflows/ci.yml',
	'.vscode',
	'.gitignore',
	'.stitch.json',
	'README.md',
	'SECURITY.md',
	'compose.yaml',
	'compose.gpu.yaml',
	'Dockerfile',
	'.dockerignore',
	'node_modules',
	'.svelte-kit',
	'build',
	'.env',
	'.env.example',
	'.env.test',
	'src/.env.test',
	'.git',
	'afterword.db',
	'afterword.db-wal',
	'src/local.sqlite3-wal',
	'src/local.sqlite3-shm',
	'secret.key',
	'auth_registry.secret.key',
	'src/auth_registry.secret.key',
	'src/profile.sqlite3.secret.key',
	'.bookward-restore-in-progress.json',
	'.bookward-restore-in-progress.json.key',
	'src/.afterword.bookward-restore-in-progress.json.key',
	'src/hooks.server.spec.ts',
	'src/lib/docker-config.spec.ts',
	'src/lib/unit.test.ts',
	'src/lib/unit.spec.js',
	'src/lib/unit.test.js',
	'src/lib/counter.svelte.spec.ts',
	'src/lib/counter.svelte.test.js',
	'src/lib/dialog.browser.spec.ts',
	'src/lib/dialog.browser.test.js',
	'src/lib/reactive.browser.svelte.spec.ts',
	'src/lib/reactive.svelte.browser.spec.ts',
	'src/lib/motion.spec.ts',
	'src/routes/api/librarr/search/stream.spec.ts',
	'src/lib/test-chrome.ts',
	'src/lib/test-workflow-yaml.ts',
	'src/lib/components/svelte-dom-test-harness.ts',
];

const KEPT_WEB_INPUTS = [
	'package.json',
	'package-lock.json',
	'.npmrc',
	'tsconfig.json',
	'vite.config.ts',
	'server.js',
	'static',
	'static/robots.txt',
	'src',
	'src/app.html',
	'src/hooks.server.ts',
	'src/lib/server/theme-contrast.ts',
	'src/routes/+page.svelte',
	'src/routes/api/backups/+server.ts',
];

const REQUIRED_BUILD_INPUTS = ['tsconfig.json', 'vite.config.ts', 'server.js', 'static', 'src'];
const RUNTIME_BUILD_COPY = 'COPY --chown=node:node --from=build /app/build ./build';
const RUNTIME_SERVER_COPY = 'COPY --chown=node:node --from=build /app/server.js ./server.js';
const RUNTIME_CMD = 'CMD ["node", "server.js"]';

function extractContextCopySources(instruction: string): string[] {
	const copyMatch = /^COPY\s+([\s\S]+)$/i.exec(instruction.trim());
	if (!copyMatch) return [];

	let rest = copyMatch[1].trim();
	while (rest.startsWith('--')) {
		const flagMatch = /^(--\S+)(?:\s+([\s\S]*))?$/.exec(rest);
		if (!flagMatch) break;
		if (/^--from=/i.test(flagMatch[1])) {
			return [];
		}
		rest = (flagMatch[2] ?? '').trim();
	}

	let pathTokens: string[];
	if (rest.startsWith('[')) {
		try {
			const parsed = JSON.parse(rest);
			if (!Array.isArray(parsed) || !parsed.every((item) => typeof item === 'string')) {
				return [];
			}
			pathTokens = parsed;
		} catch {
			return [];
		}
	} else {
		pathTokens = rest.split(/\s+/).filter(Boolean);
	}

	if (pathTokens.length < 2) return [];
	return pathTokens
		.slice(0, -1)
		.map((source) => source.replace(/^(?:\.\/)+/, '').replace(/\/+$/, ''));
}

function isRootContextCopyInstruction(instruction: string): boolean {
	return extractContextCopySources(instruction).some((source) => source === '.' || source === '');
}

function copyInstructionIncludesInput(instruction: string, requiredInput: string): boolean {
	return extractContextCopySources(instruction).includes(requiredInput);
}

function validateWebDockerConfig(dockerignoreRules: string[], dockerfileLines: string[]): string[] {
	const errors: string[] = [];
	const joinedLines = joinContinuedLines(dockerfileLines);

	for (const rule of REQUIRED_DOCKERIGNORE_RULES) {
		if (!dockerignoreRules.includes(rule)) {
			errors.push(`.dockerignore missing required rule: ${rule}`);
		}
	}

	for (const candidate of EXCLUDED_DOCKER_CONTEXT_PATHS) {
		if (!isIgnoredByDockerignore(candidate, dockerignoreRules)) {
			errors.push(`${candidate} should be excluded from the root Docker context`);
		}
	}

	for (const input of KEPT_WEB_INPUTS) {
		if (isIgnoredByDockerignore(input, dockerignoreRules)) {
			errors.push(`${input} should remain in the root Docker context`);
		}
	}

	const stageHeaders = parseStageHeaders(joinedLines);
	validateStageImagePinsAndParity(
		'Dockerfile',
		stageHeaders,
		{ first: 'build', second: 'runtime', expectedRepo: 'node:24-bookworm-slim' },
		errors,
	);

	const stagePlatforms = parseStagePlatforms(joinedLines);
	const buildStage = parseStageInstructions(joinedLines, 'build');
	if (buildStage.length === 0) {
		errors.push('Dockerfile missing build stage');
	} else {
		if (stagePlatforms.get('build') !== '$BUILDPLATFORM') {
			errors.push('Dockerfile build stage must set --platform=$BUILDPLATFORM');
		}
		if (buildStage.some(isRootContextCopyInstruction)) {
			errors.push('build stage must not copy the root build context');
		}

		const manifestCopyIndex = buildStage.findIndex(
			(line) =>
				copyInstructionIncludesInput(line, 'package*.json') &&
				copyInstructionIncludesInput(line, '.npmrc'),
		);
		const npmCiIndex = buildStage.indexOf('RUN npm ci --ignore-scripts');
		const buildRunIndex = buildStage.indexOf('RUN npm run check && npm run build');

		if (manifestCopyIndex < 0) {
			errors.push('build stage must copy package*.json and .npmrc');
		}
		if (npmCiIndex <= manifestCopyIndex) {
			errors.push('build stage must run npm ci --ignore-scripts after copying manifests');
		}
		if (buildRunIndex <= npmCiIndex) {
			errors.push('build stage must run check and build after npm ci');
		}

		if (npmCiIndex >= 0 && buildRunIndex > npmCiIndex) {
			const copyBeforeBuild = buildStage.slice(npmCiIndex + 1, buildRunIndex);
			for (const requiredInput of REQUIRED_BUILD_INPUTS) {
				if (!copyBeforeBuild.some((line) => copyInstructionIncludesInput(line, requiredInput))) {
					errors.push(`build stage should explicitly copy ${requiredInput} after npm ci`);
				}
			}
		}
	}

	const runtimeStage = parseStageInstructions(joinedLines, 'runtime');
	if (runtimeStage.length === 0) {
		errors.push('Dockerfile missing runtime stage');
	} else {
		if (stagePlatforms.get('runtime') !== null) {
			errors.push('Dockerfile runtime stage must omit --platform');
		}
		if (runtimeStage.some(isRootContextCopyInstruction)) {
			errors.push('runtime stage must not copy the root build context');
		}
		const manifestCopyIndex = runtimeStage.findIndex(
			(line) =>
				copyInstructionIncludesInput(line, 'package*.json') &&
				copyInstructionIncludesInput(line, '.npmrc'),
		);
		const prodInstallIndex = runtimeStage.indexOf('RUN npm ci --omit=dev --ignore-scripts');
		const buildCopyIndex = runtimeStage.indexOf(RUNTIME_BUILD_COPY);
		const serverCopyIndex = runtimeStage.indexOf(RUNTIME_SERVER_COPY);
		const userNodeIndex = runtimeStage.indexOf('USER node');
		const cmdLines = runtimeStage.filter((line) => /^CMD\b/i.test(line));
		const entrypointLines = runtimeStage.filter((line) => /^ENTRYPOINT\b/i.test(line));
		const lastRuntimeInstruction = runtimeStage[runtimeStage.length - 1];

		if (manifestCopyIndex < 0) {
			errors.push('runtime stage must copy package*.json and .npmrc');
		}
		if (prodInstallIndex <= manifestCopyIndex) {
			errors.push(
				'runtime stage must run npm ci --omit=dev --ignore-scripts after copying manifests',
			);
		}
		if (buildCopyIndex <= prodInstallIndex) {
			errors.push('runtime stage must copy /app/build after production npm ci');
		}
		if (serverCopyIndex <= prodInstallIndex) {
			errors.push('runtime stage must copy /app/server.js after production npm ci');
		}
		if (userNodeIndex <= buildCopyIndex) {
			errors.push('runtime stage must switch to USER node after copying /app/build');
		}
		if (userNodeIndex <= serverCopyIndex) {
			errors.push('runtime stage must copy /app/server.js before USER node');
		}
		if (runtimeStage.some((line) => line.includes('chown -R'))) {
			errors.push('runtime stage must not run recursive chown -R');
		}
		if (entrypointLines.length > 0) {
			errors.push('runtime stage must not override CMD with ENTRYPOINT');
		}
		if (cmdLines.length !== 1 || cmdLines[0] !== RUNTIME_CMD) {
			errors.push(`runtime stage must declare exactly ${RUNTIME_CMD}`);
		}
		if (lastRuntimeInstruction !== RUNTIME_CMD || runtimeStage.length - 1 <= userNodeIndex) {
			errors.push(`runtime stage must end with ${RUNTIME_CMD} after USER node`);
		}
	}

	return errors;
}

describe('root Docker web build configuration', () => {
	const dockerignoreRules = readConfigLines(dockerignorePath);
	const dockerfileLines = readConfigLines(dockerfilePath);

	it('excludes non-web paths in .dockerignore while keeping web build inputs', () => {
		for (const rule of REQUIRED_DOCKERIGNORE_RULES) {
			expect(dockerignoreRules, `.dockerignore should contain ${rule}`).toContain(rule);
		}

		for (const candidate of EXCLUDED_DOCKER_CONTEXT_PATHS) {
			expect(
				isIgnoredByDockerignore(candidate, dockerignoreRules),
				`${candidate} should be excluded from the root Docker context`,
			).toBe(true);
		}

		for (const input of KEPT_WEB_INPUTS) {
			expect(
				isIgnoredByDockerignore(input, dockerignoreRules),
				`${input} should remain in the root Docker context`,
			).toBe(false);
		}
	});

	it('copies explicit web inputs including server.js in the build stage without COPY . .', () => {
		const buildStage = parseStageInstructions(dockerfileLines, 'build');
		expect(buildStage.length).toBeGreaterThan(0);

		expect(buildStage.some(isRootContextCopyInstruction)).toBe(false);

		const manifestCopyIndex = buildStage.findIndex(
			(line) =>
				copyInstructionIncludesInput(line, 'package*.json') &&
				copyInstructionIncludesInput(line, '.npmrc'),
		);
		const npmCiIndex = buildStage.indexOf('RUN npm ci --ignore-scripts');
		const buildRunIndex = buildStage.indexOf('RUN npm run check && npm run build');

		expect(manifestCopyIndex).toBeGreaterThanOrEqual(0);
		expect(npmCiIndex).toBeGreaterThan(manifestCopyIndex);
		expect(buildRunIndex).toBeGreaterThan(npmCiIndex);

		const copyBeforeBuild = buildStage.slice(npmCiIndex + 1, buildRunIndex);
		for (const requiredInput of REQUIRED_BUILD_INPUTS) {
			expect(
				copyBeforeBuild.some((line) => copyInstructionIncludesInput(line, requiredInput)),
				`build stage should explicitly copy ${requiredInput} after npm ci`,
			).toBe(true);
		}
	});

	it('copies build output and server.js before USER node and ends with CMD ["node", "server.js"]', () => {
		const runtimeStage = parseStageInstructions(dockerfileLines, 'runtime');
		expect(runtimeStage.length).toBeGreaterThan(0);

		const manifestCopyIndex = runtimeStage.findIndex(
			(line) =>
				copyInstructionIncludesInput(line, 'package*.json') &&
				copyInstructionIncludesInput(line, '.npmrc'),
		);
		const prodInstallIndex = runtimeStage.indexOf('RUN npm ci --omit=dev --ignore-scripts');
		const buildCopyIndex = runtimeStage.indexOf(RUNTIME_BUILD_COPY);
		const serverCopyIndex = runtimeStage.indexOf(RUNTIME_SERVER_COPY);
		const userNodeIndex = runtimeStage.indexOf('USER node');
		const cmdIndex = runtimeStage.indexOf(RUNTIME_CMD);

		expect(manifestCopyIndex).toBeGreaterThanOrEqual(0);
		expect(prodInstallIndex).toBeGreaterThan(manifestCopyIndex);
		expect(buildCopyIndex).toBeGreaterThan(prodInstallIndex);
		expect(serverCopyIndex).toBeGreaterThan(prodInstallIndex);
		expect(userNodeIndex).toBeGreaterThan(buildCopyIndex);
		expect(userNodeIndex).toBeGreaterThan(serverCopyIndex);
		expect(cmdIndex).toBeGreaterThan(userNodeIndex);
		expect(runtimeStage[runtimeStage.length - 1]).toBe(RUNTIME_CMD);
		expect(runtimeStage.some((line) => line.includes('chown -R'))).toBe(false);
		expect(validateWebDockerConfig(dockerignoreRules, dockerfileLines)).toEqual([]);
	});

	it('rejects .dockerignore server.js exclusions, missing server.js copies, and regressed runtime CMD', () => {
		expect(
			validateWebDockerConfig([...dockerignoreRules, 'server.js'], dockerfileLines),
		).toContain('server.js should remain in the root Docker context');
		expect(
			validateWebDockerConfig([...dockerignoreRules, '*.js'], dockerfileLines),
		).toContain('server.js should remain in the root Docker context');
		expect(
			validateWebDockerConfig([...dockerignoreRules, '*.js', '!server.js'], dockerfileLines),
		).toEqual([]);

		const withoutBuildServerCopy = dockerfileLines.map((line) =>
			line === 'COPY tsconfig.json vite.config.ts server.js ./'
				? 'COPY tsconfig.json vite.config.ts ./'
				: line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, withoutBuildServerCopy)).toContain(
			'build stage should explicitly copy server.js after npm ci',
		);

		const withoutRuntimeServerCopy = dockerfileLines.filter(
			(line) => line !== RUNTIME_SERVER_COPY,
		);
		expect(validateWebDockerConfig(dockerignoreRules, withoutRuntimeServerCopy)).toContain(
			'runtime stage must copy /app/server.js after production npm ci',
		);

		const unchownedRuntimeServerCopy = dockerfileLines.map((line) =>
			line === RUNTIME_SERVER_COPY ? 'COPY --from=build /app/server.js ./server.js' : line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, unchownedRuntimeServerCopy)).toContain(
			'runtime stage must copy /app/server.js after production npm ci',
		);

		const serverCopiedBeforeProdInstall = (() => {
			const mutated = withoutRuntimeServerCopy.slice();
			const prodInstallIdx = mutated.indexOf('RUN npm ci --omit=dev --ignore-scripts');
			mutated.splice(prodInstallIdx, 0, RUNTIME_SERVER_COPY);
			return mutated;
		})();
		expect(validateWebDockerConfig(dockerignoreRules, serverCopiedBeforeProdInstall)).toContain(
			'runtime stage must copy /app/server.js after production npm ci',
		);

		const serverCopiedAfterUserNode = (() => {
			const mutated = withoutRuntimeServerCopy.slice();
			const userIdx = mutated.indexOf('USER node');
			mutated.splice(userIdx + 1, 0, RUNTIME_SERVER_COPY);
			return mutated;
		})();
		expect(validateWebDockerConfig(dockerignoreRules, serverCopiedAfterUserNode)).toContain(
			'runtime stage must copy /app/server.js before USER node',
		);

		const regressedBuildCmd = dockerfileLines.map((line) =>
			line === RUNTIME_CMD ? 'CMD ["node", "build"]' : line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, regressedBuildCmd)).toContain(
			`runtime stage must declare exactly ${RUNTIME_CMD}`,
		);
		expect(validateWebDockerConfig(dockerignoreRules, regressedBuildCmd)).toContain(
			`runtime stage must end with ${RUNTIME_CMD} after USER node`,
		);

		const cmdNotFinalInstruction = (() => {
			const mutated = dockerfileLines.filter((line) => line !== 'EXPOSE 3000');
			mutated.push('EXPOSE 3000');
			return mutated;
		})();
		expect(validateWebDockerConfig(dockerignoreRules, cmdNotFinalInstruction)).toContain(
			`runtime stage must end with ${RUNTIME_CMD} after USER node`,
		);

		const requiredTestExclusions: ReadonlyArray<[string, string]> = [
			['backups', 'backups'],
			['**/.env*', 'src/.env.test'],
			['**/*.db*', 'afterword.db-wal'],
			['**/*.sqlite*', 'src/local.sqlite3-wal'],
			['**/*secret.key', 'src/auth_registry.secret.key'],
			[
				'**/*.bookward-restore-in-progress.json*',
				'src/.afterword.bookward-restore-in-progress.json.key',
			],
			['**/*.spec.ts', 'src/hooks.server.spec.ts'],
			['**/*.test.ts', 'src/lib/unit.test.ts'],
			['**/*.spec.js', 'src/lib/unit.spec.js'],
			['**/*.test.js', 'src/lib/unit.test.js'],
			['src/lib/test-chrome.ts', 'src/lib/test-chrome.ts'],
			['src/lib/test-workflow-yaml.ts', 'src/lib/test-workflow-yaml.ts'],
			[
				'src/lib/components/svelte-dom-test-harness.ts',
				'src/lib/components/svelte-dom-test-harness.ts',
			],
		];
		for (const [missingRule, leakedPath] of requiredTestExclusions) {
			const withoutTestRule = dockerignoreRules.filter((rule) => rule !== missingRule);
			const missingRuleErrors = validateWebDockerConfig(withoutTestRule, dockerfileLines);
			expect(missingRuleErrors).toContain(`.dockerignore missing required rule: ${missingRule}`);
			expect(missingRuleErrors).toContain(
				`${leakedPath} should be excluded from the root Docker context`,
			);
		}

		const shallowSrcSpecGlob = dockerignoreRules.map((rule) =>
			rule === '**/*.spec.ts' ? 'src/**/*.spec.ts' : rule,
		);
		const shallowSpecErrors = validateWebDockerConfig(shallowSrcSpecGlob, dockerfileLines);
		expect(shallowSpecErrors).toContain('.dockerignore missing required rule: **/*.spec.ts');
		expect(shallowSpecErrors).toContain(
			'src/hooks.server.spec.ts should be excluded from the root Docker context',
		);
		expect(shallowSpecErrors).toContain(
			'src/routes/api/librarr/search/stream.spec.ts should be excluded from the root Docker context',
		);

		expect(
			validateWebDockerConfig([...dockerignoreRules, '*.ts'], dockerfileLines),
		).toContain('vite.config.ts should remain in the root Docker context');

		const broadRecursiveTsErrors = validateWebDockerConfig(
			[...dockerignoreRules, '**/*.ts'],
			dockerfileLines,
		);
		expect(broadRecursiveTsErrors).toContain(
			'vite.config.ts should remain in the root Docker context',
		);
		expect(broadRecursiveTsErrors).toContain(
			'src/hooks.server.ts should remain in the root Docker context',
		);
		expect(broadRecursiveTsErrors).toContain(
			'src/lib/server/theme-contrast.ts should remain in the root Docker context',
		);

		const broadSrcTsErrors = validateWebDockerConfig(
			[...dockerignoreRules, '**/*.ts', '!vite.config.ts'],
			dockerfileLines,
		);
		expect(broadSrcTsErrors).toContain(
			'src/hooks.server.ts should remain in the root Docker context',
		);
		expect(broadSrcTsErrors).toContain(
			'src/lib/server/theme-contrast.ts should remain in the root Docker context',
		);
	});
	it('keeps blank ADDRESS_HEADER default and probes /login?manual=1 in runtime HEALTHCHECK', () => {
		const runtimeStage = parseStageInstructions(dockerfileLines, 'runtime');
		const envLine = runtimeStage.find((line) => line.startsWith('ENV '));
		expect(envLine).toBeDefined();
		expect(envLine).toContain('ADDRESS_HEADER=""');
		expect(envLine).toContain('XFF_DEPTH=1');

		const userNodeIndex = runtimeStage.indexOf('USER node');
		const exposeIndex = runtimeStage.indexOf('EXPOSE 3000');
		const healthcheckIndex = runtimeStage.findIndex((line) => line.startsWith('HEALTHCHECK '));
		const cmdIndex = runtimeStage.indexOf('CMD ["node", "server.js"]');

		expect(healthcheckIndex).toBeGreaterThan(userNodeIndex);
		expect(healthcheckIndex).toBeGreaterThan(exposeIndex);
		expect(cmdIndex).toBeGreaterThan(healthcheckIndex);
		expect(runtimeStage[healthcheckIndex]).toContain(
			'HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD node -e',
		);
		expect(runtimeStage[healthcheckIndex]).toContain('/login?manual=1');
	});

	it('targets $BUILDPLATFORM in the build stage while omitting --platform in runtime', () => {
		const stagePlatforms = parseStagePlatforms(dockerfileLines);
		expect(stagePlatforms.get('build')).toBe('$BUILDPLATFORM');
		expect(stagePlatforms.get('runtime')).toBeNull();

		const buildWithoutPlatform = dockerfileLines.map((line) =>
			/\bAS\s+build$/i.test(line) ? line.replace(/\s+--platform=\$BUILDPLATFORM\b/, '') : line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, buildWithoutPlatform)).toContain(
			'Dockerfile build stage must set --platform=$BUILDPLATFORM',
		);

		const runtimeWithPlatform = dockerfileLines.map((line) =>
			/\bAS\s+runtime$/i.test(line)
				? line.replace(/^FROM\s+/i, 'FROM --platform=$BUILDPLATFORM ')
				: line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, runtimeWithPlatform)).toContain(
			'Dockerfile runtime stage must omit --platform',
		);
	});

	it('enforces @sha256: image pins, stage digest parity, and rejects root-context COPY variants', () => {
		expect(validateWebDockerConfig(dockerignoreRules, dockerfileLines)).toEqual([]);

		const unpinnedBuild = dockerfileLines.map((line) =>
			/\bAS\s+build$/i.test(line) ? line.replace(/@sha256:[0-9a-f]{64}/, '') : line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, unpinnedBuild)).toContain(
			'Dockerfile build stage base image must be pinned with a 64-character lowercase @sha256: digest',
		);

		const truncatedRuntimeDigest = dockerfileLines.map((line) =>
			/\bAS\s+runtime$/i.test(line) ? line.replace(/@sha256:[0-9a-f]{64}/, '@sha256:deadbeef') : line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, truncatedRuntimeDigest)).toContain(
			'Dockerfile runtime stage base image must be pinned with a 64-character lowercase @sha256: digest',
		);

		const uppercaseDigest = dockerfileLines.map((line) =>
			/\bAS\s+runtime$/i.test(line)
				? line.replace(/@sha256:[0-9a-f]{64}/, `@sha256:${'A'.repeat(64)}`)
				: line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, uppercaseDigest)).toContain(
			'Dockerfile runtime stage base image must be pinned with a 64-character lowercase @sha256: digest',
		);

		const mismatchedRuntimeDigest = dockerfileLines.map((line) =>
			/\bAS\s+runtime$/i.test(line)
				? line.replace(/@sha256:[0-9a-f]{64}/, `@sha256:${'0'.repeat(64)}`)
				: line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, mismatchedRuntimeDigest)).toContain(
			'Dockerfile build and runtime stages must share the same node:24-bookworm-slim @sha256: digest',
		);

		const withInternalStageRef = [...dockerfileLines, 'FROM build AS verify', 'RUN true'];
		expect(validateWebDockerConfig(dockerignoreRules, withInternalStageRef)).toEqual([]);

		for (const rootCopyVariant of [
			'COPY . .',
			'COPY . ./',
			'COPY ./ .',
			'COPY --chown=node:node . .',
			'copy --chown=node:node ./ /app',
			'COPY [".", "."]',
			'COPY --chown=node:node ["./", "/app"]',
		]) {
			const withBuildRootCopy = (() => {
				const mutated = dockerfileLines.slice();
				const buildRunIdx = mutated.indexOf('RUN npm run check && npm run build');
				mutated.splice(buildRunIdx, 0, rootCopyVariant);
				return mutated;
			})();
			expect(
				validateWebDockerConfig(dockerignoreRules, withBuildRootCopy),
				`expected build root-copy rejection for ${rootCopyVariant}`,
			).toContain('build stage must not copy the root build context');
		}

		const withRuntimeRootCopy = (() => {
			const mutated = dockerfileLines.slice();
			const userIdx = mutated.indexOf('USER node');
			mutated.splice(userIdx, 0, 'COPY --chown=node:node . ./');
			return mutated;
		})();
		expect(validateWebDockerConfig(dockerignoreRules, withRuntimeRootCopy)).toContain(
			'runtime stage must not copy the root build context',
		);

		expect(isRootContextCopyInstruction('COPY --from=build . .')).toBe(false);
		expect(isRootContextCopyInstruction('COPY --from=build [".", "."]')).toBe(false);
	});
});

describe('engine Docker build configuration (./engine)', () => {
	const engineDockerignoreRules = readConfigLines(engineDockerignorePath);
	const engineDockerfileLines = readConfigLines(engineDockerfilePath);

	it('excludes scripts, caches, docs, databases, and secrets in engine/.dockerignore while keeping engine inputs', () => {
		const requiredRules = [
			'.venv',
			'**/.venv',
			'.pytest_cache',
			'**/.pytest_cache',
			'.mypy_cache',
			'**/.mypy_cache',
			'.ruff_cache',
			'**/.ruff_cache',
			'tests',
			'**/__pycache__',
			'**/*.pyc',
			'*.egg-info',
			'**/*.egg-info',
			'build',
			'dist',
			'wheels',
			'data',
			'backups',
			'scripts',
			'.git',
			'.gitignore',
			'.env*',
			'**/.env*',
			'**/*.db*',
			'**/*.sqlite*',
			'**/*secret.key',
			'**/*.bookward-restore-in-progress.json*',
			'*.md',
			'**/*.md',
			'Dockerfile*',
			'.dockerignore',
		];
		for (const rule of requiredRules) {
			expect(engineDockerignoreRules, `engine/.dockerignore should contain ${rule}`).toContain(
				rule,
			);
		}

		const excludedPaths = [
			'scripts/evaluate_ranking.py',
			'tests/test_engine.py',
			'Dockerfile',
			'.dockerignore',
			'.git',
			'.gitignore',
			'README.md',
			'afterword_engine/NOTES.md',
			'.env',
			'.env.local',
			'.env.test',
			'afterword_engine/.env',
			'afterword_engine/.env.test',
			'afterword.db',
			'afterword.db-wal',
			'afterword_engine/local.db',
			'afterword_engine/auth.sqlite3',
			'afterword_engine/auth.sqlite3-wal',
			'afterword_engine/auth.sqlite3-shm',
			'secret.key',
			'auth_registry.secret.key',
			'afterword_engine/secret.key',
			'afterword_engine/auth_registry.secret.key',
			'afterword_engine/profile.sqlite3.secret.key',
			'.bookward-restore-in-progress.json',
			'.bookward-restore-in-progress.json.key',
			'afterword_engine/.afterword.bookward-restore-in-progress.json.key',
			'.venv',
			'afterword_engine/.venv',
			'.pytest_cache',
			'afterword_engine/.pytest_cache',
			'.mypy_cache',
			'afterword_engine/.mypy_cache',
			'.ruff_cache',
			'afterword_engine/.ruff_cache',
			'afterword_engine/__pycache__/main.cpython-312.pyc',
			'afterword_engine/main.pyc',
			'bookward_engine.egg-info',
			'afterword_engine/bookward_engine.egg-info',
			'build',
			'dist',
			'wheels',
			'data',
			'backups',
			'backups/bookward-20260101T000000Z-12345678.sqlite3',
			'backups/bookward-20260101T000000Z-12345678.secret.key',
		];
		for (const candidate of excludedPaths) {
			expect(
				isIgnoredByDockerignore(candidate, engineDockerignoreRules),
				`${candidate} should be excluded from the ./engine Docker context`,
			).toBe(true);
		}

		const keptEngineInputs = [
			'pyproject.toml',
			'uv.lock',
			'afterword_engine',
			'afterword_engine/backups.py',
			'afterword_engine/main.py',
			'afterword_engine/seed.json',
			'afterword_engine/association_sources/openlibrary.py',
		];
		for (const input of keptEngineInputs) {
			expect(
				isIgnoredByDockerignore(input, engineDockerignoreRules),
				`${input} should remain in the ./engine Docker context`,
			).toBe(false);
		}
	});

	it('exports locked hashes in the export stage without COPY . .', () => {
		const exportStage = parseStageInstructions(engineDockerfileLines, 'export');
		expect(exportStage.length).toBeGreaterThan(0);
		expect(exportStage.some(isRootContextCopyInstruction)).toBe(false);

		const manifestCopyIndex = exportStage.findIndex(
			(line) =>
				line.startsWith('COPY ') && line.includes('pyproject.toml') && line.includes('uv.lock'),
		);
		const uvExportIndex = exportStage.findIndex(
			(line) => line.startsWith('RUN ') && line.includes('uv export --locked --offline'),
		);

		expect(manifestCopyIndex).toBeGreaterThanOrEqual(0);
		expect(uvExportIndex).toBeGreaterThan(manifestCopyIndex);
	});

	it('copies build-requirements.txt before pyproject.toml and afterword_engine in the build stage', () => {
		const buildStage = parseStageInstructions(engineDockerfileLines, 'build');
		expect(buildStage.length).toBeGreaterThan(0);
		expect(buildStage.some(isRootContextCopyInstruction)).toBe(false);

		const buildRequirementsCopyIndex = buildStage.findIndex(
			(line) =>
				line.startsWith('COPY ') &&
				line.includes('--from=export') &&
				line.includes('build-requirements.txt'),
		);
		const pyprojectCopyIndex = buildStage.findIndex(
			(line) => line.startsWith('COPY ') && line.includes('pyproject.toml'),
		);
		const packageCopyIndex = buildStage.findIndex(
			(line) => line.startsWith('COPY ') && line.includes('afterword_engine'),
		);

		expect(buildRequirementsCopyIndex).toBeGreaterThanOrEqual(0);
		expect(pyprojectCopyIndex).toBeGreaterThan(buildRequirementsCopyIndex);
		expect(packageCopyIndex).toBeGreaterThan(buildRequirementsCopyIndex);
	});

	it('installs /wheels, prepares /data and /backups before USER afterword, and sets runtime backup defaults and VOLUME', () => {
		const runtimeStage = parseStageInstructions(
			joinContinuedLines(engineDockerfileLines),
			'runtime',
		);
		expect(runtimeStage.length).toBeGreaterThan(0);
		expect(runtimeStage.some(isRootContextCopyInstruction)).toBe(false);

		const envLine = runtimeStage.find((line) => line.startsWith('ENV '));
		expect(envLine).toBeDefined();
		expect(envLine).toContain('AFTERWORD_DB=/data/afterword.db');
		expect(envLine).toContain('AFTERWORD_BACKUP_DIR=/backups');

		const wheelsCopyIndex = runtimeStage.findIndex(
			(line) => line.startsWith('COPY ') && line.includes('--from=build') && line.includes('/wheels'),
		);
		const wheelsInstallIndex = runtimeStage.findIndex(
			(line) => line.startsWith('RUN ') && line.includes('pip install') && line.includes('/wheels'),
		);
		const storagePrepIndex = runtimeStage.findIndex(
			(line) =>
				line.startsWith('RUN ') &&
				line.includes('mkdir -p /data /backups') &&
				line.includes('chown -R afterword:afterword /app /data /backups'),
		);
		const userAfterwordIndex = runtimeStage.indexOf('USER afterword');
		const volumeIndex = runtimeStage.indexOf('VOLUME ["/data", "/backups"]');

		expect(wheelsCopyIndex).toBeGreaterThanOrEqual(0);
		expect(wheelsInstallIndex).toBeGreaterThan(wheelsCopyIndex);
		expect(storagePrepIndex).toBeGreaterThanOrEqual(0);
		expect(userAfterwordIndex).toBeGreaterThan(wheelsInstallIndex);
		expect(userAfterwordIndex).toBeGreaterThan(storagePrepIndex);
		expect(volumeIndex).toBeGreaterThan(userAfterwordIndex);
		expect(validateEngineDockerConfig(engineDockerfileLines)).toEqual([]);
	});

	it('enforces --only-binary=:all:, --require-hashes, --no-deps, and --no-index across all engine pip install commands', () => {
		expect(validateEngineDockerConfig(engineDockerfileLines)).toEqual([]);

		const buildWithoutOnlyBinary = engineDockerfileLines.map((line) =>
			line.includes('build-requirements.txt') && line.includes('pip install')
				? line.replace(/\s+--only-binary=:all:/, '')
				: line,
		);
		expect(validateEngineDockerConfig(buildWithoutOnlyBinary)).toContain(
			'engine/Dockerfile build stage pip install for build-requirements.txt must pass --only-binary=:all:',
		);

		const buildWithoutRequireHashes = engineDockerfileLines.map((line) =>
			line.includes('build-requirements.txt') && line.includes('pip install')
				? line.replace(/\s+--require-hashes/, '')
				: line,
		);
		expect(validateEngineDockerConfig(buildWithoutRequireHashes)).toContain(
			'engine/Dockerfile build stage pip install for build-requirements.txt must pass --require-hashes',
		);

		const buildWithoutNoDeps = engineDockerfileLines.map((line) =>
			line.includes('build-requirements.txt') && line.includes('pip install')
				? line.replace(/\s+--no-deps/, '')
				: line,
		);
		expect(validateEngineDockerConfig(buildWithoutNoDeps)).toContain(
			'engine/Dockerfile build stage pip install for build-requirements.txt must pass --no-deps',
		);

		const runtimeRequirementsWithoutOnlyBinary = engineDockerfileLines.map((line) =>
			line.includes('-r requirements.txt') && line.includes('pip install')
				? line.replace(/\s+--only-binary=:all:/, '')
				: line,
		);
		expect(validateEngineDockerConfig(runtimeRequirementsWithoutOnlyBinary)).toContain(
			'engine/Dockerfile runtime stage pip install for requirements.txt must pass --only-binary=:all:',
		);

		const runtimeRequirementsWithoutRequireHashes = engineDockerfileLines.map((line) =>
			line.includes('-r requirements.txt') && line.includes('pip install')
				? line.replace(/\s+--require-hashes/, '')
				: line,
		);
		expect(validateEngineDockerConfig(runtimeRequirementsWithoutRequireHashes)).toContain(
			'engine/Dockerfile runtime stage pip install for requirements.txt must pass --require-hashes',
		);

		const runtimeRequirementsWithoutNoDeps = engineDockerfileLines.map((line) =>
			line.includes('-r requirements.txt') && line.includes('pip install')
				? line.replace(/\s+--no-deps/, '')
				: line,
		);
		expect(validateEngineDockerConfig(runtimeRequirementsWithoutNoDeps)).toContain(
			'engine/Dockerfile runtime stage pip install for requirements.txt must pass --no-deps',
		);

		const wheelsWithoutOnlyBinary = engineDockerfileLines.map((line) =>
			line.includes('/wheels') && line.includes('pip install')
				? line.replace(/\s+--only-binary=:all:/, '')
				: line,
		);
		expect(validateEngineDockerConfig(wheelsWithoutOnlyBinary)).toContain(
			'engine/Dockerfile runtime stage pip install for /wheels must pass --only-binary=:all:',
		);

		const wheelsWithoutNoIndex = engineDockerfileLines.map((line) =>
			line.includes('/wheels') && line.includes('pip install')
				? line.replace(/\s+--no-index/, '')
				: line,
		);
		expect(validateEngineDockerConfig(wheelsWithoutNoIndex)).toContain(
			'engine/Dockerfile runtime stage pip install for /wheels must pass --no-index',
		);

		const wheelsWithoutNoDeps = engineDockerfileLines.map((line) =>
			line.includes('/wheels') && line.includes('pip install')
				? line.replace(/\s+--no-deps/, '')
				: line,
		);
		expect(validateEngineDockerConfig(wheelsWithoutNoDeps)).toContain(
			'engine/Dockerfile runtime stage pip install for /wheels must pass --no-deps',
		);

		const weakenedNoBinaryOverride = engineDockerfileLines.map((line) =>
			line.includes('-r requirements.txt') && line.includes('pip install')
				? line.replace(
						'--only-binary=:all:',
						'--only-binary=:all: --no-binary=hatchling',
					)
				: line,
		);
		expect(validateEngineDockerConfig(weakenedNoBinaryOverride)).toContain(
			'engine/Dockerfile runtime stage pip install for requirements.txt must pass --only-binary=:all:',
		);

		const chainedUnhashedRuntimeInstall = engineDockerfileLines.map((line) =>
			line === '&& pip check \\' ? '&& pip install setuptools && pip check \\' : line,
		);
		const chainedErrors = validateEngineDockerConfig(chainedUnhashedRuntimeInstall);
		expect(chainedErrors).toContain(
			'engine/Dockerfile runtime stage contains unexpected pip install command: pip install setuptools',
		);
		expect(chainedErrors).toContain(
			'engine/Dockerfile runtime stage pip install must pass --require-hashes',
		);
		expect(chainedErrors).toContain(
			'engine/Dockerfile runtime stage pip install must pass --only-binary=:all:',
		);

		const exportStageUnhardenedInstall = (() => {
			const mutated = engineDockerfileLines.slice();
			const buildFromIdx = mutated.findIndex((line) => /\bAS\s+build$/i.test(line));
			mutated.splice(buildFromIdx, 0, 'RUN pip install --no-deps -r extra.txt');
			return mutated;
		})();
		const exportStageErrors = validateEngineDockerConfig(exportStageUnhardenedInstall);
		expect(exportStageErrors).toContain(
			'engine/Dockerfile export stage pip install must pass --require-hashes',
		);
		expect(exportStageErrors).toContain(
			'engine/Dockerfile export stage pip install must pass --only-binary=:all:',
		);
	});

	it('enforces @sha256: pins, stage digest parity, offline pip wheel flags, and rejects root-context COPY variants', () => {
		expect(validateEngineDockerConfig(engineDockerfileLines)).toEqual([]);

		const unpinnedExport = engineDockerfileLines.map((line) =>
			/\bAS\s+export$/i.test(line) ? line.replace(/@sha256:[0-9a-f]{64}/, '') : line,
		);
		expect(validateEngineDockerConfig(unpinnedExport)).toContain(
			'engine/Dockerfile export stage base image must be pinned with a 64-character lowercase @sha256: digest',
		);

		const unpinnedBuild = engineDockerfileLines.map((line) =>
			/\bAS\s+build$/i.test(line) ? line.replace(/@sha256:[0-9a-f]{64}/, '') : line,
		);
		expect(validateEngineDockerConfig(unpinnedBuild)).toContain(
			'engine/Dockerfile build stage base image must be pinned with a 64-character lowercase @sha256: digest',
		);

		const mismatchedPythonDigest = engineDockerfileLines.map((line) =>
			/\bAS\s+runtime$/i.test(line)
				? line.replace(/@sha256:[0-9a-f]{64}/, `@sha256:${'0'.repeat(64)}`)
				: line,
		);
		expect(validateEngineDockerConfig(mismatchedPythonDigest)).toContain(
			'engine/Dockerfile build and runtime stages must share the same python:3.12-slim @sha256: digest',
		);

		const withInternalStageRef = [...engineDockerfileLines, 'FROM build AS verify', 'RUN true'];
		expect(validateEngineDockerConfig(withInternalStageRef)).toEqual([]);

		for (const requiredFlag of [
			'--no-cache-dir',
			'--no-deps',
			'--no-build-isolation',
			'--no-index',
		]) {
			const withoutFlag = engineDockerfileLines.map((line) =>
				line.includes('pip wheel') ? line.replace(new RegExp(`\\s+${requiredFlag}`), '') : line,
			);
			expect(validateEngineDockerConfig(withoutFlag)).toContain(
				`engine/Dockerfile build stage pip wheel for /wheels must pass ${requiredFlag}`,
			);
		}

		const withoutPipWheel = engineDockerfileLines.filter((line) => !line.includes('pip wheel'));
		expect(validateEngineDockerConfig(withoutPipWheel)).toContain(
			'engine/Dockerfile build stage must build /wheels with pip wheel',
		);

		const wrongWheelDir = engineDockerfileLines.map((line) =>
			line.includes('pip wheel') ? line.replace('--wheel-dir /wheels', '--wheel-dir /tmp/wheels') : line,
		);
		const wrongWheelDirErrors = validateEngineDockerConfig(wrongWheelDir);
		expect(wrongWheelDirErrors).toContain(
			'engine/Dockerfile build stage must build /wheels with pip wheel',
		);
		expect(
			wrongWheelDirErrors.some((err) =>
				err.startsWith('engine/Dockerfile build stage contains unexpected pip wheel command:'),
			),
		).toBe(true);

		const unexpectedRuntimePipWheel = [
			...engineDockerfileLines,
			'RUN pip3 wheel --no-cache-dir --no-deps --no-build-isolation --no-index --wheel-dir /wheels .',
		];
		expect(
			validateEngineDockerConfig(unexpectedRuntimePipWheel).some((err) =>
				err.startsWith('engine/Dockerfile runtime stage contains unexpected pip wheel command:'),
			),
		).toBe(true);

		for (const rootCopyVariant of [
			'COPY . ./',
			'COPY --chown=afterword:afterword . .',
			'COPY [".", "."]',
		]) {
			const withBuildRootCopy = (() => {
				const mutated = engineDockerfileLines.slice();
				const wheelIdx = mutated.findIndex((line) => line.includes('pip wheel'));
				mutated.splice(wheelIdx, 0, rootCopyVariant);
				return mutated;
			})();
			expect(
				validateEngineDockerConfig(withBuildRootCopy),
				`expected engine build root-copy rejection for ${rootCopyVariant}`,
			).toContain('engine/Dockerfile build stage must not copy the root build context');
		}
	});

	it('targets $BUILDPLATFORM in export and build stages while omitting --platform in runtime', () => {
		const stagePlatforms = parseStagePlatforms(engineDockerfileLines);
		expect(stagePlatforms.get('export')).toBe('$BUILDPLATFORM');
		expect(stagePlatforms.get('build')).toBe('$BUILDPLATFORM');
		expect(stagePlatforms.get('runtime')).toBeNull();

		const exportWithoutPlatform = engineDockerfileLines.map((line) =>
			/\bAS\s+export$/i.test(line) ? line.replace(/\s+--platform=\$BUILDPLATFORM\b/, '') : line,
		);
		expect(validateEngineDockerConfig(exportWithoutPlatform)).toContain(
			'engine/Dockerfile export stage must set --platform=$BUILDPLATFORM',
		);

		const buildWithoutPlatform = engineDockerfileLines.map((line) =>
			/\bAS\s+build$/i.test(line) ? line.replace(/\s+--platform=\$BUILDPLATFORM\b/, '') : line,
		);
		expect(validateEngineDockerConfig(buildWithoutPlatform)).toContain(
			'engine/Dockerfile build stage must set --platform=$BUILDPLATFORM',
		);

		const runtimeWithPlatform = engineDockerfileLines.map((line) =>
			/\bAS\s+runtime$/i.test(line)
				? line.replace(/^FROM\s+/i, 'FROM --platform=$BUILDPLATFORM ')
				: line,
		);
		expect(validateEngineDockerConfig(runtimeWithPlatform)).toContain(
			'engine/Dockerfile runtime stage must omit --platform',
		);
	});

	it(
		'verifies /backups directory resolution and snapshot writes on bookward-smoke-engine in ci.yml',
		() => {
			const ciWorkflowSource = readFileSync(ciWorkflowPath, 'utf8');
			expect(
				validateEngineRuntimeAndCiBackupConfig(engineDockerfileLines, ciWorkflowSource),
			).toEqual([]);

			const withoutBackupEnv = engineDockerfileLines.map((line) =>
				line.replace(/\s+AFTERWORD_BACKUP_DIR=\/backups\b/, ''),
			);
			expect(validateEngineRuntimeAndCiBackupConfig(withoutBackupEnv, ciWorkflowSource)).toContain(
				'engine/Dockerfile runtime stage must set AFTERWORD_BACKUP_DIR=/backups',
			);

			const withoutVolume = engineDockerfileLines.filter(
				(line) => line !== 'VOLUME ["/data", "/backups"]',
			);
			expect(validateEngineRuntimeAndCiBackupConfig(withoutVolume, ciWorkflowSource)).toContain(
				'engine/Dockerfile runtime stage must declare VOLUME ["/data", "/backups"]',
			);

			const prepAfterUser = (() => {
				const joined = joinContinuedLines(engineDockerfileLines);
				const prepLine = joined.find(
					(line) => line.startsWith('RUN ') && line.includes('mkdir -p /data /backups'),
				);
				expect(prepLine).toBeDefined();
				const withoutPrep = joined.filter((line) => line !== prepLine);
				const userIdx = withoutPrep.indexOf('USER afterword');
				withoutPrep.splice(userIdx + 1, 0, prepLine!);
				return withoutPrep;
			})();
			expect(validateEngineRuntimeAndCiBackupConfig(prepAfterUser, ciWorkflowSource)).toContain(
				'engine/Dockerfile runtime stage must create /data and /backups before USER afterword',
			);

			const overriddenSmokeEnv = ciWorkflowSource.replace(
				'-e AFTERWORD_BACKUP_INTERVAL_HOURS=0 \\',
				'-e AFTERWORD_BACKUP_DIR=/backups \\\n            -e AFTERWORD_BACKUP_INTERVAL_HOURS=0 \\',
			);
			expect(
				validateEngineRuntimeAndCiBackupConfig(engineDockerfileLines, overriddenSmokeEnv),
			).toContain(
				'ci.yml bookward-smoke-engine must rely on the image AFTERWORD_BACKUP_DIR default without -e override',
			);

			const nonInteractiveExec = ciWorkflowSource.replace(
				"docker exec -i bookward-smoke-engine python - <<'PY'",
				"docker exec bookward-smoke-engine python - <<'PY'",
			);
			expect(
				validateEngineRuntimeAndCiBackupConfig(engineDockerfileLines, nonInteractiveExec),
			).toContain(
				'ci.yml must run docker exec -i bookward-smoke-engine python heredoc to verify /backups',
			);
		},
	);
});
