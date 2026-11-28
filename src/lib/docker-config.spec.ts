import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const rootDir = process.cwd();
const dockerfilePath = join(rootDir, 'Dockerfile');
const dockerignorePath = join(rootDir, '.dockerignore');
const hasDockerConfig = existsSync(dockerfilePath) && existsSync(dockerignorePath);

function readConfigLines(filePath: string): string[] {
	if (!existsSync(filePath)) return [];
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

describe.skipIf(!hasDockerConfig)('root Docker web build configuration', () => {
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
	});
});
