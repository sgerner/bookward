import { spawnSync } from "node:child_process";
import {
  cpSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { parseWorkflow } from "./test-workflow-yaml";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
const VITEST_CLI_PATH = join(REPO_ROOT, "node_modules/vitest/vitest.mjs");
const CLIENT_MANIFEST_ENV_VAR = "BOOKWARD_REQUIRE_CLIENT_MANIFEST";
const VITEST_CACHE_MANIFEST_ENV_VAR = "BOOKWARD_VITEST_CACHE_MANIFEST";
const VITEST_BUNDLE_CACHE_PATH = "node_modules/.cache/bookward-vitest-bundles";
const PINNED_ACTIONS_CACHE_RE = /^actions\/cache@[0-9a-f]{40}$/;
const LAZY_SURFACE_PATHS = [
  "src/lib/components/reader/SourcesView.svelte",
  "src/lib/components/reader/SettingsView.svelte",
  "src/lib/components/reader/ReadingHistoryPanel.svelte",
  "src/lib/components/reader/MarkReadModal.svelte",
  "src/lib/components/reader/LibrarrModal.svelte",
] as const;

function readRepoFile(relativePathFromRepoRoot: string): string {
  return readFileSync(join(REPO_ROOT, relativePathFromRepoRoot), "utf8");
}

function extractFirstTildeFence(markdownSource: string, sectionHeading: string): string | null {
  const lines = markdownSource.split(/\r?\n/);
  let inSection = false;
  let inFence = false;
  const fenceLines: string[] = [];

  for (const line of lines) {
    if (!inSection) {
      if (line.trim() === sectionHeading) {
        inSection = true;
      }
      continue;
    }
    if (!inFence && line.startsWith("## ") && line.trim() !== sectionHeading) {
      break;
    }
    if (line.startsWith("~~~") || line.startsWith("```")) {
      if (!inFence) {
        inFence = true;
        continue;
      }
      return fenceLines.join("\n");
    }
    if (inFence) {
      fenceLines.push(line);
    }
  }

  return null;
}

function extractFrontendChecklistCommands(fenceBody: string): string[] {
  const commands: string[] = [];
  for (const rawLine of fenceBody.split(/\r?\n/)) {
    const trimmed = rawLine.trim();
    if (trimmed === "# Engine") break;
    if (!trimmed || trimmed.startsWith("#")) continue;
    commands.push(trimmed);
  }
  return commands;
}

function validateCiWebWorkflowPolicy(options: {
  ciSource: string;
  publishSource: string;
  agentsSource: string;
  guideSource: string;
  dockerfileSource: string;
  pageLoadSpecSource: string;
}): string[] {
  const errors: string[] = [];
  const ciJobs = parseWorkflow(options.ciSource);
  const publishJobs = parseWorkflow(options.publishSource);

  const checksJob = publishJobs.get("checks");
  if (!checksJob || checksJob.uses !== "./.github/workflows/ci.yml") {
    errors.push("publish.yml checks job must invoke ./.github/workflows/ci.yml");
  }

  const webJob = ciJobs.get("web");
  if (!webJob) {
    errors.push("ci.yml must define the web job");
  } else {
    const steps = webJob.steps;
    const installIdx = steps.findIndex(
      (step) => step.run?.trim() === "npm ci --ignore-scripts",
    );
    const cacheIdx = steps.findIndex((step) => step.uses?.startsWith("actions/cache@"));
    const checkIdx = steps.findIndex((step) => step.run?.trim() === "npm run check");
    const buildIdx = steps.findIndex((step) => step.run?.trim() === "npm run build");
    const testIdx = steps.findIndex((step) => step.run?.trim() === "npm test");
    const pruneIdx = steps.findIndex((step) =>
      step.run?.includes("pruneVitestBundleCache"),
    );
    const uploadIdx = steps.findIndex((step) =>
      step.uses?.startsWith("actions/upload-artifact@"),
    );

    if (installIdx < 0) {
      errors.push("ci.yml jobs.web must run npm ci --ignore-scripts");
    }
    if (cacheIdx < 0) {
      errors.push(
        `ci.yml jobs.web must cache ${VITEST_BUNDLE_CACHE_PATH} with actions/cache`,
      );
    }
    if (checkIdx < 0) {
      errors.push("ci.yml jobs.web must run npm run check");
    }
    if (buildIdx < 0) {
      errors.push("ci.yml jobs.web must run npm run build");
    }
    if (testIdx < 0) {
      errors.push("ci.yml jobs.web must run npm test");
    }
    if (pruneIdx < 0) {
      errors.push(
        "ci.yml jobs.web must prune unreferenced Vitest cache entries after npm test",
      );
    }
    if (uploadIdx < 0) {
      errors.push("ci.yml jobs.web must upload the web-build artifact");
    }

    if (installIdx >= 0 && cacheIdx >= 0 && !(installIdx < cacheIdx)) {
      errors.push(
        "ci.yml jobs.web must run actions/cache after npm ci --ignore-scripts",
      );
    }
    if (cacheIdx >= 0 && testIdx >= 0 && !(cacheIdx < testIdx)) {
      errors.push("ci.yml jobs.web must run actions/cache before npm test");
    }
    if (cacheIdx >= 0) {
      const cacheStep = steps[cacheIdx];
      if (!cacheStep.uses || !PINNED_ACTIONS_CACHE_RE.test(cacheStep.uses)) {
        errors.push(
          "ci.yml jobs.web actions/cache step must be pinned to a 40-char commit SHA",
        );
      }
      if (cacheStep.with.path !== VITEST_BUNDLE_CACHE_PATH) {
        errors.push(
          `ci.yml jobs.web actions/cache step must set path: ${VITEST_BUNDLE_CACHE_PATH}`,
        );
      }
      const cacheKey = cacheStep.with.key ?? "";
      for (const requiredToken of [
        "${{ runner.os }}",
        "node24",
        "hashFiles('package-lock.json')",
        "hashFiles('src/**', 'vite.config.ts')",
      ]) {
        if (!cacheKey.includes(requiredToken)) {
          errors.push(
            `ci.yml jobs.web actions/cache key must include ${requiredToken}`,
          );
        }
      }
      const restoreKeys = cacheStep.with["restore-keys"] ?? "";
      for (const requiredToken of [
        "${{ runner.os }}",
        "node24",
        "hashFiles('package-lock.json')",
      ]) {
        if (!restoreKeys.includes(requiredToken)) {
          errors.push(
            `ci.yml jobs.web actions/cache restore-keys must include ${requiredToken}`,
          );
        }
      }
    }

    if (installIdx >= 0 && checkIdx >= 0 && !(installIdx < checkIdx)) {
      errors.push("ci.yml jobs.web must run npm ci --ignore-scripts before npm run check");
    }
    if (checkIdx >= 0 && buildIdx >= 0 && !(checkIdx < buildIdx)) {
      errors.push("ci.yml jobs.web must run npm run check before npm run build");
    }
    if (buildIdx >= 0 && testIdx >= 0 && !(buildIdx < testIdx)) {
      errors.push("ci.yml jobs.web must run npm run build before npm test");
    }
    if (testIdx >= 0 && pruneIdx >= 0 && !(testIdx < pruneIdx)) {
      errors.push(
        "ci.yml jobs.web must prune unreferenced Vitest cache entries after npm test",
      );
    }
    if (pruneIdx >= 0 && uploadIdx >= 0 && !(pruneIdx < uploadIdx)) {
      errors.push(
        "ci.yml jobs.web must prune unreferenced Vitest cache entries before actions/upload-artifact",
      );
    }
    if (uploadIdx >= 0) {
      if (uploadIdx !== steps.length - 1) {
        errors.push("ci.yml jobs.web must keep actions/upload-artifact as the final step");
      }
      if (testIdx >= 0 && !(testIdx < uploadIdx)) {
        errors.push("ci.yml jobs.web must run npm test before actions/upload-artifact");
      }
      const uploadStep = steps[uploadIdx];
      if (uploadStep.with.name !== "web-build") {
        errors.push("ci.yml jobs.web upload-artifact step must set name: web-build");
      }
      if (uploadStep.with.path !== "build/") {
        errors.push("ci.yml jobs.web upload-artifact step must set path: build/");
      }
      if (uploadStep.with["if-no-files-found"] !== "error") {
        errors.push("ci.yml jobs.web upload-artifact step must set if-no-files-found: error");
      }
    }

    if (buildIdx >= 0 && CLIENT_MANIFEST_ENV_VAR in steps[buildIdx].env) {
      errors.push(
        `ci.yml jobs.web must set ${CLIENT_MANIFEST_ENV_VAR} on Unit tests rather than Production build`,
      );
    }

    if (testIdx >= 0) {
      const testStep = steps[testIdx];
      if (testStep.env[CLIENT_MANIFEST_ENV_VAR] !== "1") {
        errors.push(
          `ci.yml jobs.web Unit tests step must set env.${CLIENT_MANIFEST_ENV_VAR} to "1"`,
        );
      }
      if (!testStep.env[VITEST_CACHE_MANIFEST_ENV_VAR]?.trim()) {
        errors.push(
          `ci.yml jobs.web Unit tests step must set env.${VITEST_CACHE_MANIFEST_ENV_VAR}`,
        );
      }
      if (testStep.env.DBUS_SESSION_BUS_ADDRESS !== "/dev/null") {
        errors.push(
          "ci.yml jobs.web Unit tests step must set env.DBUS_SESSION_BUS_ADDRESS to /dev/null",
        );
      }
      if (testStep.env.DBUS_SYSTEM_BUS_ADDRESS !== "/dev/null") {
        errors.push(
          "ci.yml jobs.web Unit tests step must set env.DBUS_SYSTEM_BUS_ADDRESS to /dev/null",
        );
      }
    }
    if (pruneIdx >= 0) {
      const pruneStep = steps[pruneIdx];
      const pruneManifest = pruneStep.env[VITEST_CACHE_MANIFEST_ENV_VAR]?.trim() ?? "";
      if (!pruneManifest) {
        errors.push(
          `ci.yml jobs.web prune step must set env.${VITEST_CACHE_MANIFEST_ENV_VAR}`,
        );
      } else if (testIdx >= 0) {
        const testManifest = steps[testIdx].env[VITEST_CACHE_MANIFEST_ENV_VAR]?.trim() ?? "";
        if (testManifest && testManifest !== pruneManifest) {
          errors.push(
            `ci.yml jobs.web Unit tests and prune steps must share the same env.${VITEST_CACHE_MANIFEST_ENV_VAR} path`,
          );
        }
      }
    }
  }

  const agentsFence = extractFirstTildeFence(
    options.agentsSource,
    "## Local verification checks",
  );
  if (agentsFence === null) {
    errors.push("AGENTS.md missing fenced block under ## Local verification checks");
  } else {
    if (!agentsFence.includes("npx vitest run --project")) {
      errors.push("AGENTS.md must preserve targeted local npx vitest run instructions");
    }
    const agentsCommands = extractFrontendChecklistCommands(agentsFence);
    const expectedAgentsCommands = [
      "npm ci",
      "npm run check",
      "npm run build",
      "BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test",
    ];
    if (
      agentsCommands.length !== expectedAgentsCommands.length ||
      agentsCommands.some((cmd, idx) => cmd !== expectedAgentsCommands[idx])
    ) {
      errors.push(
        `AGENTS.md frontend checklist must be ${JSON.stringify(expectedAgentsCommands)}, got ${JSON.stringify(agentsCommands)}`,
      );
    }
  }

  const guideFence = extractFirstTildeFence(
    options.guideSource,
    "## Testing and quality checks",
  );
  if (guideFence === null) {
    errors.push("docs/development.md missing fenced block under ## Testing and quality checks");
  } else {
    const guideCommands = extractFrontendChecklistCommands(guideFence);
    const expectedDevelopmentCommands = [
      "npm run check",
      "npm run build",
      "BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test",
    ];
    if (
      guideCommands.length !== expectedDevelopmentCommands.length ||
      guideCommands.some((cmd, idx) => cmd !== expectedDevelopmentCommands[idx])
    ) {
      errors.push(
        `docs/development.md frontend checklist must be ${JSON.stringify(expectedDevelopmentCommands)}, got ${JSON.stringify(guideCommands)}`,
      );
    }
  }

  const dockerfileLines = options.dockerfileSource
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !line.startsWith("#"));
  if (!dockerfileLines.includes("RUN npm run check && npm run build")) {
    errors.push("Dockerfile must preserve RUN npm run check && npm run build");
  }
  if (dockerfileLines.some((line) => /\bnpm\s+(?:run\s+)?test\b/.test(line))) {
    errors.push("Dockerfile must not run npm test during image builds");
  }

  const envReadIndex = options.pageLoadSpecSource.indexOf(
    "process.env.BOOKWARD_REQUIRE_CLIENT_MANIFEST",
  );
  const manifestExistsIndex = options.pageLoadSpecSource.indexOf("existsSync(manifestPath)");
  if (envReadIndex < 0) {
    errors.push(
      "src/routes/page-load.spec.ts must read process.env.BOOKWARD_REQUIRE_CLIENT_MANIFEST",
    );
  }
  if (manifestExistsIndex < 0) {
    errors.push("src/routes/page-load.spec.ts must check existsSync(manifestPath)");
  }
  if (envReadIndex >= 0 && manifestExistsIndex >= 0 && !(envReadIndex < manifestExistsIndex)) {
    errors.push(
      "src/routes/page-load.spec.ts must read process.env.BOOKWARD_REQUIRE_CLIENT_MANIFEST before existsSync(manifestPath)",
    );
  }
  if (options.pageLoadSpecSource.includes("if (!existsSync(manifestPath)) return;")) {
    errors.push(
      "src/routes/page-load.spec.ts must not unconditionally return early when manifest.json is missing",
    );
  }

  return errors;
}

function writeWorkspaceFiles(rootDir: string, files: Record<string, string>): void {
  for (const [relPath, contents] of Object.entries(files)) {
    const fullPath = join(rootDir, relPath);
    mkdirSync(dirname(fullPath), { recursive: true });
    writeFileSync(fullPath, contents, "utf8");
  }
}

function createPageLoadManifestWorkspace(extraFiles: Record<string, string> = {}): string {
  const sandbox = mkdtempSync(join(tmpdir(), "bookward-ci-web-manifest-"));
  symlinkSync(join(REPO_ROOT, "node_modules"), join(sandbox, "node_modules"), "dir");
  for (const relPath of [
    "package.json",
    "tsconfig.json",
    "vite.config.ts",
    "src/app.html",
    "src/lib/server/theme-contrast.ts",
    "src/lib/components/svelte-dom-test-harness.ts",
    "src/routes/page-load.spec.ts",
  ]) {
    const dest = join(sandbox, relPath);
    mkdirSync(dirname(dest), { recursive: true });
    cpSync(join(REPO_ROOT, relPath), dest);
  }

  const lazyImports = LAZY_SURFACE_PATHS.map(
    (surfacePath) => `import(${JSON.stringify(`../../${surfacePath}`)}).catch(() => null)`,
  ).join(",\n    ");

  const stubFiles: Record<string, string> = {
    "src/lib/test-chrome.ts":
      [
        "export function resolveChromeBinary(): string { return '/stub/chrome'; }",
        "export function spawnIsolatedChrome(): never { throw new Error('chrome stubbed'); }",
        "",
      ].join("\n"),
    "src/routes/+layout.svelte": [
      "<script lang=\"ts\">",
      "  let { children }: { children?: () => unknown } = $props();",
      "</script>",
      "{@render children?.()}",
      "",
    ].join("\n"),
    "src/routes/+page.ts": [
      "export async function load({ data }: { data: Record<string, unknown> }) {",
      "  return { ...data, initialSourcesView: null, initialSettingsView: null };",
      "}",
      "",
    ].join("\n"),
    "src/routes/+page.svelte": [
      "<script lang=\"ts\">",
      "  export function preloadLazySurfaces() {",
      `    return [\n    ${lazyImports}\n    ];`,
      "  }",
      "</script>",
      "<p>Browse recommendations</p>",
      "",
    ].join("\n"),
  };

  for (const surfacePath of LAZY_SURFACE_PATHS) {
    stubFiles[surfacePath] = "<p>Lazy surface</p>\n";
  }

  writeWorkspaceFiles(sandbox, {
    ...stubFiles,
    ...extraFiles,
  });
  return sandbox;
}

function runPageLoadClosureSpec(
  workspaceDir: string,
  requireClientManifest: string | undefined,
): { status: number | null; output: string } {
  const childEnv: NodeJS.ProcessEnv = {
    ...process.env,
    CI: "true",
    NO_COLOR: "1",
    DBUS_SESSION_BUS_ADDRESS: "/dev/null",
    DBUS_SYSTEM_BUS_ADDRESS: "/dev/null",
  };
  if (requireClientManifest === undefined) {
    delete childEnv[CLIENT_MANIFEST_ENV_VAR];
  } else {
    childEnv[CLIENT_MANIFEST_ENV_VAR] = requireClientManifest;
  }

  const result = spawnSync(
    process.execPath,
    [
      VITEST_CLI_PATH,
      "run",
      "--root",
      workspaceDir,
      "--project",
      "chromium",
      "src/routes/page-load.spec.ts",
      "-t",
      "excludes inactive views, modals, and their helpers from the initial / static JS closure",
    ],
    {
      cwd: workspaceDir,
      encoding: "utf8",
      env: childEnv,
    },
  );

  return {
    status: result.status,
    output: `${result.stdout}\n${result.stderr}`,
  };
}

describe("CI web build-before-test workflow and client manifest guardrails", () => {
  it("runs npm run build ahead of BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test in ci.yml, publish.yml, AGENTS.md, and docs/development.md", () => {
    const ciSource = readRepoFile(".github/workflows/ci.yml");
    const publishSource = readRepoFile(".github/workflows/publish.yml");
    const agentsSource = readRepoFile("docs/agent-verification.md");
    const guideSource = readRepoFile("docs/development.md");
    const dockerfileSource = readRepoFile("Dockerfile");
    const pageLoadSpecSource = readRepoFile("src/routes/page-load.spec.ts");

    expect(
      validateCiWebWorkflowPolicy({
        ciSource,
        publishSource,
        agentsSource,
        guideSource,
        dockerfileSource,
        pageLoadSpecSource,
      }),
    ).toEqual([]);

    const webJob = parseWorkflow(ciSource).get("web");
    expect(webJob?.name).toBe("Web checks");
    expect(webJob?.steps.map((step) => step.name)).toEqual([
      "Check out source",
      "Set up Node",
      "Install dependencies",
      "Cache Vitest Chromium bundles",
      "Type and Svelte checks",
      "Production build",
      "Unit tests",
      "Prune unreferenced Vitest cache entries",
      "Save production build for integration smoke",
    ]);

    const unitTestsStep = webJob?.steps.find((step) => step.name === "Unit tests");
    expect(unitTestsStep?.env).toEqual({
      BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1",
      BOOKWARD_VITEST_CACHE_MANIFEST: "${{ runner.temp }}/bookward-vitest-cache-manifest.txt",
      DBUS_SESSION_BUS_ADDRESS: "/dev/null",
      DBUS_SYSTEM_BUS_ADDRESS: "/dev/null",
    });
  });

  it("rejects regressed workflow, checklist, Dockerfile, and page-load manifest-gate fixtures", () => {
    const live = {
      ciSource: readRepoFile(".github/workflows/ci.yml"),
      publishSource: readRepoFile(".github/workflows/publish.yml"),
      agentsSource: readRepoFile("docs/agent-verification.md"),
      guideSource: readRepoFile("docs/development.md"),
      dockerfileSource: readRepoFile("Dockerfile"),
      pageLoadSpecSource: readRepoFile("src/routes/page-load.spec.ts"),
    };

    const cacheStepBlock = [
      "      - name: Cache Vitest Chromium bundles",
      "        uses: actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0",
      "        with:",
      "          path: node_modules/.cache/bookward-vitest-bundles",
      "          key: vitest-bundles-${{ runner.os }}-node24-${{ hashFiles('package-lock.json') }}-${{ hashFiles('src/**', 'vite.config.ts') }}",
      "          restore-keys: |",
      "            vitest-bundles-${{ runner.os }}-node24-${{ hashFiles('package-lock.json') }}-",
    ].join("\n");

    const regressedMissingCacheStep = live.ciSource.replace(`${cacheStepBlock}\n\n`, "");
    expect(regressedMissingCacheStep).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedMissingCacheStep }),
    ).toContain(
      `ci.yml jobs.web must cache ${VITEST_BUNDLE_CACHE_PATH} with actions/cache`,
    );

    const regressedCacheBeforeInstall = live.ciSource.replace(
      [
        "      - name: Install dependencies",
        "        run: npm ci --ignore-scripts",
        "",
        cacheStepBlock,
      ].join("\n"),
      [
        cacheStepBlock,
        "",
        "      - name: Install dependencies",
        "        run: npm ci --ignore-scripts",
      ].join("\n"),
    );
    expect(regressedCacheBeforeInstall).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedCacheBeforeInstall }),
    ).toContain("ci.yml jobs.web must run actions/cache after npm ci --ignore-scripts");

    const regressedCacheAfterTests = live.ciSource
      .replace(`${cacheStepBlock}\n\n`, "")
      .replace(
        "        run: npm test\n",
        `        run: npm test\n\n${cacheStepBlock}\n`,
      );
    expect(regressedCacheAfterTests).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedCacheAfterTests }),
    ).toContain("ci.yml jobs.web must run actions/cache before npm test");

    const regressedWrongCachePath = live.ciSource.replace(
      "          path: node_modules/.cache/bookward-vitest-bundles",
      "          path: node_modules/.cache/wrong-dir",
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedWrongCachePath }),
    ).toContain(
      `ci.yml jobs.web actions/cache step must set path: ${VITEST_BUNDLE_CACHE_PATH}`,
    );

    const unitTestsStepBlock = [
      "      - name: Unit tests",
      "        env:",
      '          BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1"',
      "          BOOKWARD_VITEST_CACHE_MANIFEST: ${{ runner.temp }}/bookward-vitest-cache-manifest.txt",
      "          DBUS_SESSION_BUS_ADDRESS: /dev/null",
      "          DBUS_SYSTEM_BUS_ADDRESS: /dev/null",
      "        run: npm test",
    ].join("\n");

    const pruneStepBlock = [
      "      - name: Prune unreferenced Vitest cache entries",
      "        env:",
      "          BOOKWARD_VITEST_CACHE_MANIFEST: ${{ runner.temp }}/bookward-vitest-cache-manifest.txt",
      '        run: node -e "import(\'./src/lib/components/svelte-dom-test-harness.ts\').then(({ pruneVitestBundleCache }) => pruneVitestBundleCache())"',
    ].join("\n");

    const uploadStepBlock = [
      "      - name: Save production build for integration smoke",
      "        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2",
      "        with:",
      "          name: web-build",
      "          path: build/",
      "          if-no-files-found: error",
      "          retention-days: 1",
    ].join("\n");

    const regressedPreBuildTestOrder = live.ciSource.replace(
      [
        "      - name: Production build",
        "        run: npm run build",
        "",
        unitTestsStepBlock,
      ].join("\n"),
      [
        unitTestsStepBlock,
        "",
        "      - name: Production build",
        "        run: npm run build",
      ].join("\n"),
    );
    expect(regressedPreBuildTestOrder).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedPreBuildTestOrder }),
    ).toContain("ci.yml jobs.web must run npm run build before npm test");

    const regressedMissingManifestEnv = live.ciSource.replace(
      '          BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1"\n',
      "",
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedMissingManifestEnv }),
    ).toContain('ci.yml jobs.web Unit tests step must set env.BOOKWARD_REQUIRE_CLIENT_MANIFEST to "1"');

    const regressedDisabledManifestEnv = live.ciSource.replace(
      'BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1"',
      'BOOKWARD_REQUIRE_CLIENT_MANIFEST: "0"',
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedDisabledManifestEnv }),
    ).toContain('ci.yml jobs.web Unit tests step must set env.BOOKWARD_REQUIRE_CLIENT_MANIFEST to "1"');

    const regressedMissingCacheManifestEnv = live.ciSource.replace(
      unitTestsStepBlock,
      unitTestsStepBlock.replace(
        "          BOOKWARD_VITEST_CACHE_MANIFEST: ${{ runner.temp }}/bookward-vitest-cache-manifest.txt\n",
        "",
      ),
    );
    expect(regressedMissingCacheManifestEnv).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedMissingCacheManifestEnv }),
    ).toContain(`ci.yml jobs.web Unit tests step must set env.${VITEST_CACHE_MANIFEST_ENV_VAR}`);

    const regressedMissingPruneStep = live.ciSource.replace(`${pruneStepBlock}\n\n`, "");
    expect(regressedMissingPruneStep).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedMissingPruneStep }),
    ).toContain("ci.yml jobs.web must prune unreferenced Vitest cache entries after npm test");

    const regressedPruneBeforeTests = live.ciSource.replace(
      `${unitTestsStepBlock}\n\n${pruneStepBlock}`,
      `${pruneStepBlock}\n\n${unitTestsStepBlock}`,
    );
    expect(regressedPruneBeforeTests).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedPruneBeforeTests }),
    ).toContain("ci.yml jobs.web must prune unreferenced Vitest cache entries after npm test");

    const regressedPruneAfterUpload = live.ciSource.replace(
      `${pruneStepBlock}\n\n${uploadStepBlock}`,
      `${uploadStepBlock}\n\n${pruneStepBlock}`,
    );
    expect(regressedPruneAfterUpload).not.toBe(live.ciSource);
    const pruneAfterUploadErrors = validateCiWebWorkflowPolicy({
      ...live,
      ciSource: regressedPruneAfterUpload,
    });
    expect(pruneAfterUploadErrors).toContain(
      "ci.yml jobs.web must keep actions/upload-artifact as the final step",
    );
    expect(pruneAfterUploadErrors).toContain(
      "ci.yml jobs.web must prune unreferenced Vitest cache entries before actions/upload-artifact",
    );

    const regressedMismatchedCacheManifest = live.ciSource.replace(
      pruneStepBlock,
      pruneStepBlock.replace(
        "bookward-vitest-cache-manifest.txt",
        "different-manifest.txt",
      ),
    );
    expect(regressedMismatchedCacheManifest).not.toBe(live.ciSource);
    expect(
      validateCiWebWorkflowPolicy({ ...live, ciSource: regressedMismatchedCacheManifest }),
    ).toContain(
      `ci.yml jobs.web Unit tests and prune steps must share the same env.${VITEST_CACHE_MANIFEST_ENV_VAR} path`,
    );

    const regressedUploadBeforeTests = live.ciSource.replace(
      `${unitTestsStepBlock}\n\n${pruneStepBlock}\n\n${uploadStepBlock}`,
      `${uploadStepBlock}\n\n${unitTestsStepBlock}\n\n${pruneStepBlock}`,
    );
    expect(regressedUploadBeforeTests).not.toBe(live.ciSource);
    const uploadOrderErrors = validateCiWebWorkflowPolicy({
      ...live,
      ciSource: regressedUploadBeforeTests,
    });
    expect(uploadOrderErrors).toContain(
      "ci.yml jobs.web must keep actions/upload-artifact as the final step",
    );
    expect(uploadOrderErrors).toContain(
      "ci.yml jobs.web must run npm test before actions/upload-artifact",
    );

    const regressedPublishGate = live.publishSource.replace(
      "    uses: ./.github/workflows/ci.yml",
      "    uses: ./.github/workflows/other.yml",
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, publishSource: regressedPublishGate }),
    ).toContain("publish.yml checks job must invoke ./.github/workflows/ci.yml");

    const regressedAgentsOrder = live.agentsSource.replace(
      "npm run build\nBOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test",
      "npm test\nnpm run build",
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, agentsSource: regressedAgentsOrder }),
    ).toContain(
      'AGENTS.md frontend checklist must be ["npm ci","npm run check","npm run build","BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test"], got ["npm ci","npm run check","npm test","npm run build"]',
    );

    const regressedDevelopmentUnguardedTest = live.guideSource.replace(
      "BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test",
      "npm test",
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, guideSource: regressedDevelopmentUnguardedTest }),
    ).toContain(
      'docs/development.md frontend checklist must be ["npm run check","npm run build","BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test"], got ["npm run check","npm run build","npm test"]',
    );

    const regressedDockerfileTests = live.dockerfileSource.replace(
      "RUN npm run check && npm run build",
      "RUN npm run check && npm run build && npm test",
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, dockerfileSource: regressedDockerfileTests }),
    ).toContain("Dockerfile must not run npm test during image builds");

    const regressedUnconditionalSkip = [
      'const manifestPath = join(clientDir, ".vite/manifest.json");',
      "if (!existsSync(manifestPath)) return;",
    ].join("\n");
    const skipErrors = validateCiWebWorkflowPolicy({
      ...live,
      pageLoadSpecSource: regressedUnconditionalSkip,
    });
    expect(skipErrors).toContain(
      "src/routes/page-load.spec.ts must read process.env.BOOKWARD_REQUIRE_CLIENT_MANIFEST",
    );
    expect(skipErrors).toContain(
      "src/routes/page-load.spec.ts must not unconditionally return early when manifest.json is missing",
    );
  });

  it(
    "fails page-load.spec.ts when BOOKWARD_REQUIRE_CLIENT_MANIFEST is 1 or invalid without a manifest while keeping unset pre-build runs passing",
    { timeout: 45_000 },
    () => {
      const workspace = createPageLoadManifestWorkspace();
      try {
        const unsetWithoutManifest = runPageLoadClosureSpec(workspace, undefined);
        expect(unsetWithoutManifest.status, unsetWithoutManifest.output).toBe(0);

        const strictWithoutManifest = runPageLoadClosureSpec(workspace, "1");
        expect(strictWithoutManifest.status).not.toBe(0);
        expect(strictWithoutManifest.output).toContain(
          "Expected .svelte-kit/output/client/.vite/manifest.json to exist when BOOKWARD_REQUIRE_CLIENT_MANIFEST=1",
        );

        const malformedEnvValue = runPageLoadClosureSpec(workspace, "0");
        expect(malformedEnvValue.status).not.toBe(0);
        expect(malformedEnvValue.output).toContain(
          'BOOKWARD_REQUIRE_CLIENT_MANIFEST must be unset or "1"',
        );
      } finally {
        rmSync(workspace, { recursive: true, force: true });
      }
    },
  );

  it(
    "enforces client manifest static-closure checks in page-load.spec.ts when BOOKWARD_REQUIRE_CLIENT_MANIFEST=1",
    { timeout: 45_000 },
    () => {
      const workspace = createPageLoadManifestWorkspace();
      try {
        const clientDir = join(workspace, ".svelte-kit/output/client");
        const manifestFile = join(clientDir, ".vite/manifest.json");
        writeWorkspaceFiles(workspace, {
          ".svelte-kit/output/client/_app/immutable/nodes/0.js": "export const layout = true;\n",
          ".svelte-kit/output/client/_app/immutable/nodes/2.js":
            'import "../chunks/leaked-settings.js";\nexport const page = "Browse recommendations";\n',
          ".svelte-kit/output/client/_app/immutable/chunks/leaked-settings.js":
            'export const settingsHeading = "Backup & recovery";\n',
          ".svelte-kit/output/client/.vite/manifest.json": JSON.stringify({
            ".svelte-kit/generated/client-optimized/nodes/0.js": {
              file: "_app/immutable/nodes/0.js",
              isEntry: true,
            },
            ".svelte-kit/generated/client-optimized/nodes/2.js": {
              file: "_app/immutable/nodes/2.js",
              isEntry: true,
              imports: ["_leaked.js"],
              dynamicImports: [...LAZY_SURFACE_PATHS],
            },
            "_leaked.js": {
              file: "_app/immutable/chunks/leaked-settings.js",
            },
          }),
        });
        const strictWithLeakedStaticChunk = runPageLoadClosureSpec(workspace, "1");
        expect(strictWithLeakedStaticChunk.status).not.toBe(0);
        expect(strictWithLeakedStaticChunk.output).toContain("Backup & recovery");

        writeFileSync(
          manifestFile,
          JSON.stringify({
            ".svelte-kit/generated/client-optimized/nodes/0.js": {
              file: "_app/immutable/nodes/0.js",
              isEntry: true,
            },
            ".svelte-kit/generated/client-optimized/nodes/2.js": {
              file: "_app/immutable/nodes/2.js",
              isEntry: true,
              imports: [],
              dynamicImports: [...LAZY_SURFACE_PATHS],
            },
          }),
          "utf8",
        );
        writeFileSync(
          join(clientDir, "_app/immutable/nodes/2.js"),
          'export const page = "Browse recommendations";\n',
          "utf8",
        );
        const strictWithCleanManifest = runPageLoadClosureSpec(workspace, "1");
        expect(strictWithCleanManifest.status, strictWithCleanManifest.output).toBe(0);
      } finally {
        rmSync(workspace, { recursive: true, force: true });
      }
    },
  );
});
