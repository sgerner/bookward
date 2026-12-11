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
const packageLockPath = join(REPO_ROOT, 'package-lock.json');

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

const FROM_STAGE_REGEX = /^FROM(?:\s+--platform=(\S+))?\s+(?!--)\S+(?:\s+AS\s+(\S+))?$/i;

function parseStagePlatforms(dockerfileLines: string[]): Map<string, string | null> {
	const platforms = new Map<string, string | null>();
	for (const line of dockerfileLines) {
		const fromMatch = FROM_STAGE_REGEX.exec(line);
		if (fromMatch) {
			const stageName = fromMatch[2] ?? '';
			platforms.set(stageName, fromMatch[1] ?? null);
		}
	}
	return platforms;
}

function parseStageInstructions(dockerfileLines: string[], stageName: string): string[] {
	const stages = new Map<string, string[]>();
	let currentStage: string | null = null;

	for (const line of dockerfileLines) {
		const fromMatch = FROM_STAGE_REGEX.exec(line);
		if (fromMatch) {
			currentStage = fromMatch[2] ?? '';
			stages.set(currentStage, []);
			continue;
		}
		if (currentStage !== null) {
			stages.get(currentStage)?.push(line);
		}
	}

	return stages.get(stageName) ?? [];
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

	const stageNames: string[] = [];
	const seenStages = new Set<string>();
	const stagePlatforms = new Map<string, string | null>();
	for (const line of joinedLines) {
		const fromMatch = FROM_STAGE_REGEX.exec(line);
		if (!fromMatch) continue;
		const platform = fromMatch[1] ?? null;
		const stageName = fromMatch[2] ?? '';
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

	for (const stageName of stageNames) {
		const stageLabel = stageName || '<unnamed>';
		const instructions = parseStageInstructions(joinedLines, stageName);
		for (const instruction of instructions) {
			if (!/^RUN\s+/i.test(instruction)) continue;
			const subcommands = instruction
				.replace(/^RUN\s+/i, '')
				.split(/&&|\|\||;/)
				.map((part) => part.trim())
				.filter(Boolean);

			for (const subcommand of subcommands) {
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

function validateCiSmokeWebConfig(ciWorkflowSource: string): string[] {
	const errors: string[] = [];
	const webRunMatch =
		/docker run -d(?:(?!docker run\b)[\s\S])*?--name bookward-smoke-web[\s\S]*?bookward:ci/.exec(
			ciWorkflowSource,
		);
	if (!webRunMatch) {
		errors.push('ci.yml must boot bookward-smoke-web from bookward:ci');
	} else if (
		!/-e\s+AFTERWORD_PUBLIC_URL=http:\/\/127\.0\.0\.1:3000(?:\s|\\|$)/.test(webRunMatch[0])
	) {
		errors.push(
			'ci.yml bookward-smoke-web must pass -e AFTERWORD_PUBLIC_URL=http://127.0.0.1:3000',
		);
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
const RUNTIME_PACKAGE_JSON_COPY =
	'COPY --chown=node:node --from=prod-deps /app/package.json ./package.json';
const RUNTIME_NODE_MODULES_COPY =
	'COPY --chown=node:node --from=prod-deps /app/node_modules ./node_modules';
const RUNTIME_BUILD_COPY = 'COPY --chown=node:node --from=build /app/build ./build';
const RUNTIME_SERVER_COPY = 'COPY --chown=node:node --from=build /app/server.js ./server.js';
const RUNTIME_CMD = 'CMD ["node", "server.js"]';
const RUNTIME_NPM_INSTALL_REGEX =
	/^RUN\b.*\bnpm\s+(?:ci|install|i|add|install-clean|ic|install-test|it|cit)(?:\s|$)/i;

interface PackageLockEntry {
	dev?: boolean;
	os?: unknown;
	cpu?: unknown;
	libc?: unknown;
	hasInstallScript?: unknown;
	gypfile?: unknown;
	optional?: unknown;
}

interface PackageLock {
	packages?: Record<string, PackageLockEntry>;
}

function hasNonEmptyConstraint(value: unknown): boolean {
	if (Array.isArray(value)) return value.length > 0;
	return Boolean(value);
}

function findPlatformSpecificProdDependencies(lockfile: PackageLock): string[] {
	const violations: string[] = [];
	const packages = lockfile.packages ?? {};

	for (const [pkgPath, entry] of Object.entries(packages)) {
		if (!pkgPath || entry.dev === true) continue;
		const reasons: string[] = [];
		if (hasNonEmptyConstraint(entry.os)) reasons.push('os');
		if (hasNonEmptyConstraint(entry.cpu)) reasons.push('cpu');
		if (hasNonEmptyConstraint(entry.libc)) reasons.push('libc');
		if (entry.hasInstallScript === true) reasons.push('hasInstallScript');
		if (entry.gypfile === true) reasons.push('gypfile');
		if (entry.optional === true) reasons.push('optional');
		if (reasons.length > 0) {
			violations.push(`${pkgPath} declares ${reasons.join(', ')}`);
		}
	}

	return violations;
}

function extractContextCopySources(instruction: string): string[] {
	if (!instruction.startsWith('COPY ')) return [];
	const tokens = instruction.slice(5).trim().split(/\s+/).filter(Boolean);
	const pathTokens: string[] = [];
	for (const token of tokens) {
		if (token.startsWith('--from=')) {
			return [];
		}
		if (token.startsWith('--')) {
			continue;
		}
		pathTokens.push(token);
	}
	if (pathTokens.length < 2) return [];
	return pathTokens
		.slice(0, -1)
		.map((source) => source.replace(/^\.\//, '').replace(/\/+$/, ''));
}

function copyInstructionIncludesInput(instruction: string, requiredInput: string): boolean {
	return extractContextCopySources(instruction).includes(requiredInput);
}

function validateWebDockerConfig(dockerignoreRules: string[], dockerfileLines: string[]): string[] {
	const errors: string[] = [];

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

	const stagePlatforms = parseStagePlatforms(dockerfileLines);
	const buildStage = parseStageInstructions(dockerfileLines, 'build');
	if (buildStage.length === 0) {
		errors.push('Dockerfile missing build stage');
	} else {
		if (stagePlatforms.get('build') !== '$BUILDPLATFORM') {
			errors.push('Dockerfile build stage must set --platform=$BUILDPLATFORM');
		}
		if (buildStage.includes('COPY . .')) {
			errors.push('build stage must not use COPY . .');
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

	const prodDepsStage = parseStageInstructions(dockerfileLines, 'prod-deps');
	if (prodDepsStage.length === 0) {
		errors.push('Dockerfile missing prod-deps stage');
	} else {
		if (stagePlatforms.get('prod-deps') !== '$BUILDPLATFORM') {
			errors.push('Dockerfile prod-deps stage must set --platform=$BUILDPLATFORM');
		}
		const manifestCopyIndex = prodDepsStage.findIndex(
			(line) =>
				copyInstructionIncludesInput(line, 'package*.json') &&
				copyInstructionIncludesInput(line, '.npmrc'),
		);
		const prodInstallIndex = prodDepsStage.indexOf('RUN npm ci --omit=dev --ignore-scripts');

		if (manifestCopyIndex < 0) {
			errors.push('prod-deps stage must copy package*.json and .npmrc');
		}
		if (prodInstallIndex <= manifestCopyIndex) {
			errors.push(
				'prod-deps stage must run npm ci --omit=dev --ignore-scripts after copying manifests',
			);
		}
	}

	const runtimeStage = parseStageInstructions(dockerfileLines, 'runtime');
	if (runtimeStage.length === 0) {
		errors.push('Dockerfile missing runtime stage');
	} else {
		if (stagePlatforms.get('runtime') !== null) {
			errors.push('Dockerfile runtime stage must omit --platform');
		}
		const joinedRuntimeStage = joinContinuedLines(runtimeStage);
		if (joinedRuntimeStage.some((line) => RUNTIME_NPM_INSTALL_REGEX.test(line))) {
			errors.push('runtime stage must not run npm install or npm ci');
		}
		const packageJsonCopyIndex = runtimeStage.indexOf(RUNTIME_PACKAGE_JSON_COPY);
		const nodeModulesCopyIndex = runtimeStage.indexOf(RUNTIME_NODE_MODULES_COPY);
		const buildCopyIndex = runtimeStage.indexOf(RUNTIME_BUILD_COPY);
		const serverCopyIndex = runtimeStage.indexOf(RUNTIME_SERVER_COPY);
		const userNodeIndex = runtimeStage.indexOf('USER node');
		const cmdLines = runtimeStage.filter((line) => /^CMD\b/i.test(line));
		const entrypointLines = runtimeStage.filter((line) => /^ENTRYPOINT\b/i.test(line));
		const lastRuntimeInstruction = runtimeStage[runtimeStage.length - 1];

		if (packageJsonCopyIndex < 0) {
			errors.push('runtime stage must copy /app/package.json from prod-deps with --chown=node:node');
		}
		if (nodeModulesCopyIndex < 0) {
			errors.push(
				'runtime stage must copy /app/node_modules from prod-deps with --chown=node:node',
			);
		}
		if (buildCopyIndex < 0) {
			errors.push('runtime stage must copy /app/build from build with --chown=node:node');
		}
		if (serverCopyIndex < 0) {
			errors.push('runtime stage must copy /app/server.js from build with --chown=node:node');
		}
		if (packageJsonCopyIndex >= 0 && userNodeIndex <= packageJsonCopyIndex) {
			errors.push('runtime stage must copy /app/package.json before USER node');
		}
		if (nodeModulesCopyIndex >= 0 && userNodeIndex <= nodeModulesCopyIndex) {
			errors.push('runtime stage must copy /app/node_modules before USER node');
		}
		if (buildCopyIndex >= 0 && userNodeIndex <= buildCopyIndex) {
			errors.push('runtime stage must switch to USER node after copying /app/build');
		}
		if (serverCopyIndex >= 0 && userNodeIndex <= serverCopyIndex) {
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

		expect(buildStage).not.toContain('COPY . .');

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

	it('installs production dependencies in prod-deps and copies runtime files before USER node without running npm in runtime', () => {
		const prodDepsStage = parseStageInstructions(dockerfileLines, 'prod-deps');
		expect(prodDepsStage.length).toBeGreaterThan(0);

		const manifestCopyIndex = prodDepsStage.findIndex(
			(line) =>
				copyInstructionIncludesInput(line, 'package*.json') &&
				copyInstructionIncludesInput(line, '.npmrc'),
		);
		const prodInstallIndex = prodDepsStage.indexOf('RUN npm ci --omit=dev --ignore-scripts');
		expect(manifestCopyIndex).toBeGreaterThanOrEqual(0);
		expect(prodInstallIndex).toBeGreaterThan(manifestCopyIndex);

		const runtimeStage = parseStageInstructions(dockerfileLines, 'runtime');
		expect(runtimeStage.length).toBeGreaterThan(0);

		const packageJsonCopyIndex = runtimeStage.indexOf(RUNTIME_PACKAGE_JSON_COPY);
		const nodeModulesCopyIndex = runtimeStage.indexOf(RUNTIME_NODE_MODULES_COPY);
		const buildCopyIndex = runtimeStage.indexOf(RUNTIME_BUILD_COPY);
		const serverCopyIndex = runtimeStage.indexOf(RUNTIME_SERVER_COPY);
		const userNodeIndex = runtimeStage.indexOf('USER node');
		const cmdIndex = runtimeStage.indexOf(RUNTIME_CMD);

		expect(runtimeStage.some((line) => RUNTIME_NPM_INSTALL_REGEX.test(line))).toBe(false);
		expect(packageJsonCopyIndex).toBeGreaterThanOrEqual(0);
		expect(nodeModulesCopyIndex).toBeGreaterThanOrEqual(0);
		expect(buildCopyIndex).toBeGreaterThanOrEqual(0);
		expect(serverCopyIndex).toBeGreaterThanOrEqual(0);
		expect(userNodeIndex).toBeGreaterThan(packageJsonCopyIndex);
		expect(userNodeIndex).toBeGreaterThan(nodeModulesCopyIndex);
		expect(userNodeIndex).toBeGreaterThan(buildCopyIndex);
		expect(userNodeIndex).toBeGreaterThan(serverCopyIndex);
		expect(cmdIndex).toBeGreaterThan(userNodeIndex);
		expect(runtimeStage[runtimeStage.length - 1]).toBe(RUNTIME_CMD);
		expect(runtimeStage.some((line) => line.includes('chown -R'))).toBe(false);
		expect(validateWebDockerConfig(dockerignoreRules, dockerfileLines)).toEqual([]);
	});

	it('rejects .dockerignore server.js exclusions, missing runtime copies, runtime npm installs, and regressed runtime CMD', () => {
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
			'runtime stage must copy /app/server.js from build with --chown=node:node',
		);

		const unchownedRuntimeServerCopy = dockerfileLines.map((line) =>
			line === RUNTIME_SERVER_COPY ? 'COPY --from=build /app/server.js ./server.js' : line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, unchownedRuntimeServerCopy)).toContain(
			'runtime stage must copy /app/server.js from build with --chown=node:node',
		);

		const withoutRuntimePackageJsonCopy = dockerfileLines.filter(
			(line) => line !== RUNTIME_PACKAGE_JSON_COPY,
		);
		expect(validateWebDockerConfig(dockerignoreRules, withoutRuntimePackageJsonCopy)).toContain(
			'runtime stage must copy /app/package.json from prod-deps with --chown=node:node',
		);

		const unchownedRuntimePackageJsonCopy = dockerfileLines.map((line) =>
			line === RUNTIME_PACKAGE_JSON_COPY
				? 'COPY --from=prod-deps /app/package.json ./package.json'
				: line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, unchownedRuntimePackageJsonCopy)).toContain(
			'runtime stage must copy /app/package.json from prod-deps with --chown=node:node',
		);

		const withoutRuntimeNodeModulesCopy = dockerfileLines.filter(
			(line) => line !== RUNTIME_NODE_MODULES_COPY,
		);
		expect(validateWebDockerConfig(dockerignoreRules, withoutRuntimeNodeModulesCopy)).toContain(
			'runtime stage must copy /app/node_modules from prod-deps with --chown=node:node',
		);

		const unchownedRuntimeNodeModulesCopy = dockerfileLines.map((line) =>
			line === RUNTIME_NODE_MODULES_COPY
				? 'COPY --from=prod-deps /app/node_modules ./node_modules'
				: line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, unchownedRuntimeNodeModulesCopy)).toContain(
			'runtime stage must copy /app/node_modules from prod-deps with --chown=node:node',
		);

		const runtimeWithNpmCi = (() => {
			const mutated = dockerfileLines.slice();
			const userIdx = mutated.indexOf('USER node');
			mutated.splice(userIdx, 0, 'RUN npm ci --omit=dev --ignore-scripts');
			return mutated;
		})();
		expect(validateWebDockerConfig(dockerignoreRules, runtimeWithNpmCi)).toContain(
			'runtime stage must not run npm install or npm ci',
		);

		const packageJsonCopiedAfterUserNode = (() => {
			const mutated = withoutRuntimePackageJsonCopy.slice();
			const userIdx = mutated.indexOf('USER node');
			mutated.splice(userIdx + 1, 0, RUNTIME_PACKAGE_JSON_COPY);
			return mutated;
		})();
		expect(validateWebDockerConfig(dockerignoreRules, packageJsonCopiedAfterUserNode)).toContain(
			'runtime stage must copy /app/package.json before USER node',
		);

		const nodeModulesCopiedAfterUserNode = (() => {
			const mutated = withoutRuntimeNodeModulesCopy.slice();
			const userIdx = mutated.indexOf('USER node');
			mutated.splice(userIdx + 1, 0, RUNTIME_NODE_MODULES_COPY);
			return mutated;
		})();
		expect(validateWebDockerConfig(dockerignoreRules, nodeModulesCopiedAfterUserNode)).toContain(
			'runtime stage must copy /app/node_modules before USER node',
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

	it('targets $BUILDPLATFORM in build and prod-deps stages while omitting --platform in runtime', () => {
		const stagePlatforms = parseStagePlatforms(dockerfileLines);
		expect(stagePlatforms.get('build')).toBe('$BUILDPLATFORM');
		expect(stagePlatforms.get('prod-deps')).toBe('$BUILDPLATFORM');
		expect(stagePlatforms.get('runtime')).toBeNull();

		const buildWithoutPlatform = dockerfileLines.map((line) =>
			/\bAS\s+build$/i.test(line) ? line.replace(/\s+--platform=\$BUILDPLATFORM\b/, '') : line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, buildWithoutPlatform)).toContain(
			'Dockerfile build stage must set --platform=$BUILDPLATFORM',
		);

		const prodDepsWithoutPlatform = dockerfileLines.map((line) =>
			/\bAS\s+prod-deps$/i.test(line)
				? line.replace(/\s+--platform=\$BUILDPLATFORM\b/, '')
				: line,
		);
		expect(validateWebDockerConfig(dockerignoreRules, prodDepsWithoutPlatform)).toContain(
			'Dockerfile prod-deps stage must set --platform=$BUILDPLATFORM',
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

	it('keeps non-dev dependencies in package-lock.json free of platform constraints, install scripts, gypfiles, and optional flags', () => {
		const lockfile = JSON.parse(readFileSync(packageLockPath, 'utf8')) as PackageLock;
		const prodPackages = Object.entries(lockfile.packages ?? {}).filter(
			([pkgPath, entry]) => Boolean(pkgPath) && entry.dev !== true,
		);
		expect(prodPackages.length).toBeGreaterThan(0);
		expect(findPlatformSpecificProdDependencies(lockfile)).toEqual([]);

		expect(
			findPlatformSpecificProdDependencies({
				packages: {
					'': {},
					'node_modules/dev-native': {
						dev: true,
						os: ['linux'],
						cpu: ['arm64'],
						libc: ['glibc'],
						hasInstallScript: true,
						gypfile: true,
						optional: true,
					},
					'node_modules/prod-os': { os: ['linux'] },
					'node_modules/prod-cpu': { cpu: ['x64'] },
					'node_modules/prod-libc': { libc: ['glibc'] },
					'node_modules/prod-script': { hasInstallScript: true },
					'node_modules/prod-gyp': { gypfile: true },
					'node_modules/prod-opt': { optional: true },
				},
			}),
		).toEqual([
			'node_modules/prod-os declares os',
			'node_modules/prod-cpu declares cpu',
			'node_modules/prod-libc declares libc',
			'node_modules/prod-script declares hasInstallScript',
			'node_modules/prod-gyp declares gypfile',
			'node_modules/prod-opt declares optional',
		]);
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
		expect(exportStage).not.toContain('COPY . .');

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
		expect(buildStage).not.toContain('COPY . .');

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
		expect(runtimeStage).not.toContain('COPY . .');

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

	it('passes AFTERWORD_PUBLIC_URL=http://127.0.0.1:3000 to bookward-smoke-web in ci.yml', () => {
		const ciWorkflowSource = readFileSync(ciWorkflowPath, 'utf8');
		expect(validateCiSmokeWebConfig(ciWorkflowSource)).toEqual([]);

		const withoutWebPublicUrl = ciWorkflowSource.replace(
			'            -e AFTERWORD_PUBLIC_URL=http://127.0.0.1:3000 \\\n            -e ENGINE_URL=http://engine:8000 \\',
			'            -e ENGINE_URL=http://engine:8000 \\',
		);
		expect(withoutWebPublicUrl).not.toBe(ciWorkflowSource);
		expect(validateCiSmokeWebConfig(withoutWebPublicUrl)).toContain(
			'ci.yml bookward-smoke-web must pass -e AFTERWORD_PUBLIC_URL=http://127.0.0.1:3000',
		);
	});
});
