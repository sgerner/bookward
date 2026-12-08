import { spawnSync } from 'node:child_process';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const REPO_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const VITEST_CLI_PATH = join(REPO_ROOT, 'node_modules/vitest/vitest.mjs');
const SUBPROCESS_GUARD_ENV = 'BOOKWARD_DOCKER_CONFIG_SUBPROCESS_GUARD';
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

function parseStageInstructions(dockerfileLines: string[], stageName: string): string[] {
	const stages = new Map<string, string[]>();
	let currentStage: string | null = null;

	for (const line of dockerfileLines) {
		const fromMatch = /^FROM\s+\S+(?:\s+AS\s+(\S+))?$/i.exec(line);
		if (fromMatch) {
			currentStage = fromMatch[1] ?? '';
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
	for (const line of joinedLines) {
		const fromMatch = /^FROM\s+\S+(?:\s+AS\s+(\S+))?$/i.exec(line);
		if (!fromMatch) continue;
		const stageName = fromMatch[1] ?? '';
		if (!stageName) {
			errors.push('engine/Dockerfile must name every FROM stage');
		} else if (seenStages.has(stageName)) {
			errors.push(`engine/Dockerfile defines duplicate stage ${stageName}`);
		}
		if (!seenStages.has(stageName)) {
			seenStages.add(stageName);
			stageNames.push(stageName);
		}
	}

	for (const requiredStage of ['export', 'build', 'runtime']) {
		if (parseStageInstructions(joinedLines, requiredStage).length === 0) {
			errors.push(`engine/Dockerfile missing ${requiredStage} stage`);
		}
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

const REQUIRED_DOCKERIGNORE_RULES = [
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
	'.git',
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
];

const REQUIRED_BUILD_INPUTS = ['tsconfig.json', 'vite.config.ts', 'server.js', 'static', 'src'];
const RUNTIME_BUILD_COPY = 'COPY --chown=node:node --from=build /app/build ./build';
const RUNTIME_SERVER_COPY = 'COPY --chown=node:node --from=build /app/server.js ./server.js';
const RUNTIME_CMD = 'CMD ["node", "server.js"]';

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

	const buildStage = parseStageInstructions(dockerfileLines, 'build');
	if (buildStage.length === 0) {
		errors.push('Dockerfile missing build stage');
	} else {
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

	const runtimeStage = parseStageInstructions(dockerfileLines, 'runtime');
	if (runtimeStage.length === 0) {
		errors.push('Dockerfile missing runtime stage');
	} else {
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
			'scripts',
			'.git',
			'.gitignore',
			'.env*',
			'**/.env*',
			'**/*.db*',
			'**/*.sqlite*',
			'**/secret.key',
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
			'afterword_engine/.env',
			'afterword.db',
			'afterword.db-wal',
			'afterword_engine/local.db',
			'afterword_engine/auth.sqlite3',
			'secret.key',
			'afterword_engine/secret.key',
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

const ISOLATED_WORKSPACE_FILES = [
	'package.json',
	'tsconfig.json',
	'vite.config.ts',
	'src/app.html',
	'src/lib/server/theme-contrast.ts',
	'src/lib/docker-config.spec.ts',
	'Dockerfile',
	'.dockerignore',
	'engine/Dockerfile',
	'engine/.dockerignore',
	'.github/workflows/ci.yml',
] as const;

function createIsolatedDockerGuardrailWorkspace(): string {
	const sandbox = mkdtempSync(join(tmpdir(), 'bookward-docker-config-'));
	symlinkSync(join(REPO_ROOT, 'node_modules'), join(sandbox, 'node_modules'), 'dir');
	for (const relPath of ISOLATED_WORKSPACE_FILES) {
		const dest = join(sandbox, relPath);
		mkdirSync(dirname(dest), { recursive: true });
		cpSync(join(REPO_ROOT, relPath), dest);
	}
	return sandbox;
}

function runDockerConfigSpecInWorkspace(workspaceDir: string, reportPath: string) {
	return spawnSync(
		process.execPath,
		[
			VITEST_CLI_PATH,
			'run',
			'--root',
			workspaceDir,
			'--project',
			'server',
			'src/lib/docker-config.spec.ts',
			'--reporter=json',
			`--outputFile=${reportPath}`,
		],
		{
			cwd: tmpdir(),
			encoding: 'utf8',
			env: {
				...process.env,
				CI: 'true',
				NO_COLOR: '1',
				DBUS_SESSION_BUS_ADDRESS: '/dev/null',
				DBUS_SYSTEM_BUS_ADDRESS: '/dev/null',
				[SUBPROCESS_GUARD_ENV]: '1',
			},
		},
	);
}

describe('Docker guardrail path anchoring and missing-file enforcement', () => {
	it('throws ENOENT when readConfigLines reads a missing config file', () => {
		const missingPath = join(REPO_ROOT, '__missing_docker_guardrail_config__');
		expect(() => readConfigLines(missingPath)).toThrow(/ENOENT/);
	});

	if (process.env[SUBPROCESS_GUARD_ENV] !== '1') {
		it(
			'runs all Docker guardrail tests without skips from a non-root cwd and fails when an audited file is missing',
			{ timeout: 45_000 },
			() => {
				const workspace = createIsolatedDockerGuardrailWorkspace();
				try {
					const okReportPath = join(workspace, 'vitest-ok.json');
					const okResult = runDockerConfigSpecInWorkspace(workspace, okReportPath);
					expect(
						okResult.status,
						`stdout:\n${okResult.stdout}\nstderr:\n${okResult.stderr}`,
					).toBe(0);
					const okReport = JSON.parse(readFileSync(okReportPath, 'utf8')) as {
						success: boolean;
						numTotalTests: number;
						numPassedTests: number;
						numFailedTests: number;
						numPendingTests: number;
						numTodoTests: number;
					};
					expect(okReport.success).toBe(true);
					expect(okReport.numPendingTests).toBe(0);
					expect(okReport.numTodoTests).toBe(0);
					expect(okReport.numFailedTests).toBe(0);
					expect(okReport.numPassedTests).toBe(12);
					expect(okReport.numTotalTests).toBe(12);

					rmSync(join(workspace, 'Dockerfile'));
					const missingDockerfileReportPath = join(workspace, 'vitest-missing-dockerfile.json');
					const missingDockerfileResult = runDockerConfigSpecInWorkspace(
						workspace,
						missingDockerfileReportPath,
					);
					expect(missingDockerfileResult.status).not.toBe(0);
					const missingDockerfileReportRaw = readFileSync(missingDockerfileReportPath, 'utf8');
					const missingDockerfileReport = JSON.parse(missingDockerfileReportRaw) as {
						success: boolean;
						numPendingTests: number;
					};
					expect(missingDockerfileReport.success).toBe(false);
					expect(missingDockerfileReport.numPendingTests).toBe(0);
					expect(missingDockerfileReportRaw).toContain('ENOENT');
					expect(missingDockerfileReportRaw).toContain('Dockerfile');

					cpSync(join(REPO_ROOT, 'Dockerfile'), join(workspace, 'Dockerfile'));
					rmSync(join(workspace, '.github', 'workflows', 'ci.yml'));
					const missingCiReportPath = join(workspace, 'vitest-missing-ci.json');
					const missingCiResult = runDockerConfigSpecInWorkspace(workspace, missingCiReportPath);
					expect(missingCiResult.status).not.toBe(0);
					const missingCiReportRaw = readFileSync(missingCiReportPath, 'utf8');
					const missingCiReport = JSON.parse(missingCiReportRaw) as {
						success: boolean;
						numFailedTests: number;
						numPendingTests: number;
					};
					expect(missingCiReport.success).toBe(false);
					expect(missingCiReport.numFailedTests).toBe(1);
					expect(missingCiReport.numPendingTests).toBe(0);
					expect(missingCiReportRaw).toContain('ENOENT');
					expect(missingCiReportRaw).toContain('ci.yml');
				} finally {
					rmSync(workspace, { recursive: true, force: true });
				}
			},
		);
	}
});
