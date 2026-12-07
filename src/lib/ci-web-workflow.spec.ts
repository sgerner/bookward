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

interface WorkflowStep {
  name?: string;
  id?: string;
  uses?: string;
  with: Record<string, string>;
  env: Record<string, string>;
  run?: string;
}

interface WorkflowJob {
  name?: string;
  uses?: string;
  steps: WorkflowStep[];
}

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
const VITEST_CLI_PATH = join(REPO_ROOT, "node_modules/vitest/vitest.mjs");
const CLIENT_MANIFEST_ENV_VAR = "BOOKWARD_REQUIRE_CLIENT_MANIFEST";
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

function stripYamlInlineComment(value: string): string {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < value.length; i += 1) {
    const ch = value[i];
    if (ch === "'" && !inDouble) {
      if (inSingle && value[i + 1] === "'") {
        i += 1;
        continue;
      }
      inSingle = !inSingle;
      continue;
    }
    if (ch === '"' && !inSingle && value[i - 1] !== "\\") {
      inDouble = !inDouble;
      continue;
    }
    if (ch === "#" && !inSingle && !inDouble && (i === 0 || /\s/.test(value[i - 1]))) {
      return value.slice(0, i).trim();
    }
  }
  return value.trim();
}

function unquoteYamlScalar(raw: string): string {
  const cleaned = stripYamlInlineComment(raw);
  if (
    (cleaned.startsWith('"') && cleaned.endsWith('"')) ||
    (cleaned.startsWith("'") && cleaned.endsWith("'"))
  ) {
    return cleaned.slice(1, -1);
  }
  return cleaned;
}

function parseWorkflowJobs(workflowSource: string): Map<string, string> {
  const lines = workflowSource.split(/\r?\n/);
  const jobs = new Map<string, string>();
  let inJobs = false;
  let currentJob: string | null = null;
  let currentLines: string[] = [];

  for (const line of lines) {
    if (!inJobs) {
      if (stripYamlInlineComment(line) === "jobs:" && /^\S/.test(line)) {
        inJobs = true;
      }
      continue;
    }
    if (/^\S/.test(line) && !line.startsWith("#")) {
      break;
    }
    if (line.startsWith("  ") && !line.startsWith("   ")) {
      const cleaned = stripYamlInlineComment(line);
      const jobMatch = /^([A-Za-z0-9_-]+):$/.exec(cleaned);
      if (jobMatch) {
        if (currentJob) jobs.set(currentJob, currentLines.join("\n"));
        currentJob = jobMatch[1];
        currentLines = [];
        continue;
      }
    }
    if (currentJob) currentLines.push(line);
  }

  if (currentJob) {
    jobs.set(currentJob, currentLines.join("\n"));
  }

  return jobs;
}

function parseJobSteps(jobBody: string): WorkflowStep[] {
  const lines = jobBody.split(/\r?\n/);
  const steps: WorkflowStep[] = [];
  let inSteps = false;
  let currentStep: WorkflowStep | null = null;
  let section: "with" | "env" | null = null;

  const consumeBlockScalar = (startIndex: number, parentIndent: number): [string, number] => {
    const blockLines: string[] = [];
    let blockIndent: number | null = null;
    let idx = startIndex;
    while (idx < lines.length) {
      const candidate = lines[idx];
      if (candidate.trim() === "") {
        blockLines.push("");
        idx += 1;
        continue;
      }
      const indent = /^(\s*)/.exec(candidate)?.[1].length ?? 0;
      if (blockIndent === null) {
        if (indent <= parentIndent) break;
        blockIndent = indent;
      } else if (indent < blockIndent) {
        break;
      }
      blockLines.push(candidate.slice(blockIndent));
      idx += 1;
    }
    while (blockLines.length > 0 && blockLines[blockLines.length - 1] === "") {
      blockLines.pop();
    }
    return [`${blockLines.join("\n")}\n`, idx - 1];
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!inSteps) {
      if (
        line.startsWith("    ") &&
        !line.startsWith("     ") &&
        stripYamlInlineComment(line) === "steps:"
      ) {
        inSteps = true;
      }
      continue;
    }
    if (/^    [A-Za-z0-9_-]+:/.test(line)) {
      break;
    }
    if (!line.trim() || line.trim().startsWith("#")) {
      continue;
    }

    const stepStart = /^      -\s+([A-Za-z0-9_-]+):\s*(.*)$/.exec(line);
    if (stepStart) {
      if (currentStep) steps.push(currentStep);
      currentStep = { with: {}, env: {} };
      section = null;
      const [, key, rawVal] = stepStart;
      if (key === "name" || key === "id" || key === "uses") {
        currentStep[key] = unquoteYamlScalar(rawVal);
      } else if (key === "run") {
        if (/^[|>][-+]?$/.test(stripYamlInlineComment(rawVal))) {
          const [block, nextIndex] = consumeBlockScalar(i + 1, 6);
          currentStep.run = block;
          i = nextIndex;
        } else {
          currentStep.run = unquoteYamlScalar(rawVal);
        }
      }
      continue;
    }

    if (!currentStep) continue;

    const stepProp = /^        ([A-Za-z0-9_-]+):\s*(.*)$/.exec(line);
    if (stepProp) {
      const [, key, rawVal] = stepProp;
      const cleanedVal = stripYamlInlineComment(rawVal);
      if ((key === "with" || key === "env") && cleanedVal === "") {
        section = key;
        continue;
      }
      section = null;
      if (key === "name" || key === "id" || key === "uses") {
        currentStep[key] = unquoteYamlScalar(rawVal);
      } else if (key === "run") {
        if (/^[|>][-+]?$/.test(cleanedVal)) {
          const [block, nextIndex] = consumeBlockScalar(i + 1, 8);
          currentStep.run = block;
          i = nextIndex;
        } else {
          currentStep.run = unquoteYamlScalar(rawVal);
        }
      }
      continue;
    }

    if (section) {
      const nestedProp = /^          ([A-Za-z0-9_-]+):\s*(.*)$/.exec(line);
      if (nestedProp) {
        const [, nestedKey, rawVal] = nestedProp;
        if (/^[|>][-+]?$/.test(stripYamlInlineComment(rawVal))) {
          const [block, nextIndex] = consumeBlockScalar(i + 1, 10);
          currentStep[section][nestedKey] = block;
          i = nextIndex;
        } else {
          currentStep[section][nestedKey] = unquoteYamlScalar(rawVal);
        }
      }
    }
  }

  if (currentStep) {
    steps.push(currentStep);
  }

  return steps;
}

function parseJobConfig(jobBody: string): WorkflowJob {
  const lines = jobBody.split(/\r?\n/);
  const job: WorkflowJob = {
    steps: parseJobSteps(jobBody),
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line.trim() || line.trim().startsWith("#")) continue;
    const indent = /^(\s*)/.exec(line)?.[1].length ?? 0;
    if (indent !== 4) continue;

    const trimmed = line.slice(4);
    const colonIdx = trimmed.indexOf(":");
    if (colonIdx === -1) continue;
    const key = trimmed.slice(0, colonIdx).trim();
    const rawVal = trimmed.slice(colonIdx + 1);

    if (key === "steps") {
      i += 1;
      while (i < lines.length) {
        const nextLine = lines[i];
        if (nextLine.trim() && !nextLine.trim().startsWith("#")) {
          const nextIndent = /^(\s*)/.exec(nextLine)?.[1].length ?? 0;
          if (nextIndent <= 4) {
            i -= 1;
            break;
          }
        }
        i += 1;
      }
      continue;
    }

    if (key === "name") {
      job.name = unquoteYamlScalar(rawVal);
    } else if (key === "uses") {
      job.uses = unquoteYamlScalar(rawVal);
    }
  }

  return job;
}

function parseWorkflow(workflowSource: string): Map<string, WorkflowJob> {
  const jobs = new Map<string, WorkflowJob>();
  for (const [jobId, jobBody] of parseWorkflowJobs(workflowSource).entries()) {
    jobs.set(jobId, parseJobConfig(jobBody));
  }
  return jobs;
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
    if (line.startsWith("~~~")) {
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
  readmeSource: string;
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
    const checkIdx = steps.findIndex((step) => step.run?.trim() === "npm run check");
    const buildIdx = steps.findIndex((step) => step.run?.trim() === "npm run build");
    const testIdx = steps.findIndex((step) => step.run?.trim() === "npm test");
    const uploadIdx = steps.findIndex((step) =>
      step.uses?.startsWith("actions/upload-artifact@"),
    );

    if (installIdx < 0) {
      errors.push("ci.yml jobs.web must run npm ci --ignore-scripts");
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
    if (uploadIdx < 0) {
      errors.push("ci.yml jobs.web must upload the web-build artifact");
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

  const readmeFence = extractFirstTildeFence(
    options.readmeSource,
    "## Testing and quality checks",
  );
  if (readmeFence === null) {
    errors.push("README.md missing fenced block under ## Testing and quality checks");
  } else {
    const readmeCommands = extractFrontendChecklistCommands(readmeFence);
    const expectedReadmeCommands = [
      "npm run check",
      "npm run build",
      "BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test",
    ];
    if (
      readmeCommands.length !== expectedReadmeCommands.length ||
      readmeCommands.some((cmd, idx) => cmd !== expectedReadmeCommands[idx])
    ) {
      errors.push(
        `README.md frontend checklist must be ${JSON.stringify(expectedReadmeCommands)}, got ${JSON.stringify(readmeCommands)}`,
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
      "export function resolveChromeBinary(): string { return '/stub/chrome'; }\n",
    "src/lib/components/svelte-dom-test-harness.ts": [
      "export class CdpBrowserSession {}",
      "export async function compileSvelteClientBundle(): Promise<string> { return ''; }",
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
  it("runs npm run build ahead of BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test in ci.yml, publish.yml, AGENTS.md, and README.md", () => {
    const ciSource = readRepoFile(".github/workflows/ci.yml");
    const publishSource = readRepoFile(".github/workflows/publish.yml");
    const agentsSource = readRepoFile("AGENTS.md");
    const readmeSource = readRepoFile("README.md");
    const dockerfileSource = readRepoFile("Dockerfile");
    const pageLoadSpecSource = readRepoFile("src/routes/page-load.spec.ts");

    expect(
      validateCiWebWorkflowPolicy({
        ciSource,
        publishSource,
        agentsSource,
        readmeSource,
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
      "Type and Svelte checks",
      "Production build",
      "Unit tests",
      "Save production build for integration smoke",
    ]);

    const unitTestsStep = webJob?.steps.find((step) => step.name === "Unit tests");
    expect(unitTestsStep?.env).toEqual({
      BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1",
      DBUS_SESSION_BUS_ADDRESS: "/dev/null",
      DBUS_SYSTEM_BUS_ADDRESS: "/dev/null",
    });
  });

  it("rejects regressed workflow, checklist, Dockerfile, and page-load manifest-gate fixtures", () => {
    const live = {
      ciSource: readRepoFile(".github/workflows/ci.yml"),
      publishSource: readRepoFile(".github/workflows/publish.yml"),
      agentsSource: readRepoFile("AGENTS.md"),
      readmeSource: readRepoFile("README.md"),
      dockerfileSource: readRepoFile("Dockerfile"),
      pageLoadSpecSource: readRepoFile("src/routes/page-load.spec.ts"),
    };

    const regressedPreBuildTestOrder = live.ciSource.replace(
      [
        "      - name: Production build",
        "        run: npm run build",
        "",
        "      - name: Unit tests",
        "        env:",
        '          BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1"',
        "          DBUS_SESSION_BUS_ADDRESS: /dev/null",
        "          DBUS_SYSTEM_BUS_ADDRESS: /dev/null",
        "        run: npm test",
      ].join("\n"),
      [
        "      - name: Unit tests",
        "        env:",
        '          BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1"',
        "          DBUS_SESSION_BUS_ADDRESS: /dev/null",
        "          DBUS_SYSTEM_BUS_ADDRESS: /dev/null",
        "        run: npm test",
        "",
        "      - name: Production build",
        "        run: npm run build",
      ].join("\n"),
    );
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

    const regressedUploadBeforeTests = live.ciSource.replace(
      [
        "      - name: Unit tests",
        "        env:",
        '          BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1"',
        "          DBUS_SESSION_BUS_ADDRESS: /dev/null",
        "          DBUS_SYSTEM_BUS_ADDRESS: /dev/null",
        "        run: npm test",
        "",
        "      - name: Save production build for integration smoke",
        "        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2",
        "        with:",
        "          name: web-build",
        "          path: build/",
        "          if-no-files-found: error",
        "          retention-days: 1",
      ].join("\n"),
      [
        "      - name: Save production build for integration smoke",
        "        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2",
        "        with:",
        "          name: web-build",
        "          path: build/",
        "          if-no-files-found: error",
        "          retention-days: 1",
        "",
        "      - name: Unit tests",
        "        env:",
        '          BOOKWARD_REQUIRE_CLIENT_MANIFEST: "1"',
        "          DBUS_SESSION_BUS_ADDRESS: /dev/null",
        "          DBUS_SYSTEM_BUS_ADDRESS: /dev/null",
        "        run: npm test",
      ].join("\n"),
    );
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

    const regressedReadmeUnguardedTest = live.readmeSource.replace(
      "BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test",
      "npm test",
    );
    expect(
      validateCiWebWorkflowPolicy({ ...live, readmeSource: regressedReadmeUnguardedTest }),
    ).toContain(
      'README.md frontend checklist must be ["npm run check","npm run build","BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test"], got ["npm run check","npm run build","npm test"]',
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
