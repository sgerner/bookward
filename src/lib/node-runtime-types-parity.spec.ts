import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

function readRepoFile(pathFromRepoRoot: string): string {
  return readFileSync(
    fileURLToPath(new URL(`../../${pathFromRepoRoot}`, import.meta.url)),
    "utf8",
  );
}

function parseMajor(versionSpec: string | undefined): number {
  const match = versionSpec?.trim().match(/^[~^]?(\d+)\.\d+\.\d+/);
  return match ? Number(match[1]) : Number.NaN;
}

function parseNodeEngineMajor(rangeSpec: string | undefined): number {
  const match = rangeSpec?.trim().match(/^(?:\^([1-9]\d*)\.0\.0|([1-9]\d*)\.x(?:\.x)?)$/);
  return match ? Number(match[1] ?? match[2]) : Number.NaN;
}

function parseYamlScalar(rawValue: string): string {
  const trimmed = rawValue.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1);
  }
  if (trimmed.startsWith("@")) {
    throw new Error(`Unquoted leading '@' is invalid YAML scalar syntax: ${trimmed}`);
  }
  return trimmed;
}

function findNpmUpdateBlock(dependabotSource: string): string | undefined {
  const ecosystems = dependabotSource.split(/\n(?=\s{2}-\s+package-ecosystem:)/);
  return ecosystems.find(
    (block) =>
      /^\s{2}-\s+package-ecosystem:\s*["']?npm["']?\s*$/m.test(block) &&
      /^\s{4}directory:\s*["']?\/["']?\s*$/m.test(block),
  );
}

function parseIgnoreRules(ecosystemBlock: string): Map<string, string[]> {
  const rules = new Map<string, string[]>();
  const lines = ecosystemBlock.split(/\r?\n/);
  let inIgnore = false;
  let currentDependency: string | null = null;
  let inVersions = false;

  for (const line of lines) {
    if (/^\s*(?:#.*)?$/.test(line)) continue;

    if (!inIgnore) {
      if (/^ {4}ignore:\s*$/.test(line)) {
        inIgnore = true;
      }
      continue;
    }

    if (/^ {0,4}\S/.test(line)) {
      break;
    }

    const depMatch = line.match(/^ {6}-\s+dependency-name:\s*(.+)$/);
    if (depMatch) {
      currentDependency = parseYamlScalar(depMatch[1]);
      rules.set(currentDependency, []);
      inVersions = false;
      continue;
    }

    if (/^ {8}versions:\s*$/.test(line)) {
      inVersions = true;
      continue;
    }

    if (/^ {6,8}\S/.test(line)) {
      inVersions = false;
      continue;
    }

    if (inVersions && currentDependency) {
      const versionMatch = line.match(/^ {10}-\s+(.+)$/);
      if (versionMatch) {
        rules.get(currentDependency)?.push(parseYamlScalar(versionMatch[1]));
      }
    }
  }

  return rules;
}

function isWorkflowFilename(fileName: string): boolean {
  const lower = fileName.toLowerCase();
  return lower.endsWith(".yml") || lower.endsWith(".yaml");
}

function readWorkflowFiles(
  workflowsDirPath = fileURLToPath(new URL("../../.github/workflows", import.meta.url)),
): Map<string, string> {
  const names = readdirSync(workflowsDirPath, { withFileTypes: true })
    .filter((entry) => entry.isFile() && isWorkflowFilename(entry.name))
    .map((entry) => entry.name)
    .sort();
  const workflows = new Map<string, string>();
  for (const name of names) {
    workflows.set(name, readFileSync(join(workflowsDirPath, name), "utf8"));
  }
  return workflows;
}

function stripYamlCommentOutsideQuotes(raw: string): string {
  let quote: '"' | "'" | null = null;
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (quote === '"') {
      if (ch === "\\") {
        i += 1;
      } else if (ch === '"') {
        quote = null;
      }
      continue;
    }
    if (quote === "'") {
      if (ch === "'") {
        if (raw[i + 1] === "'") {
          i += 1;
        } else {
          quote = null;
        }
      }
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (ch === "#" && (i === 0 || /\s/.test(raw[i - 1]))) {
      return raw.slice(0, i).trimEnd();
    }
  }
  return raw.trim();
}

function parseWorkflowScalar(rawValue: string): string {
  const cleaned = stripYamlCommentOutsideQuotes(rawValue);
  if (cleaned.startsWith('"') || cleaned.startsWith("'")) {
    const quote = cleaned[0];
    if (cleaned.length < 2 || !cleaned.endsWith(quote)) {
      return cleaned;
    }
    return cleaned.slice(1, -1);
  }
  return cleaned;
}

function extractWorkflowNodeVersions(workflowSource: string): string[] {
  const lines = workflowSource.split(/\r?\n/);
  const specs: string[] = [];

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;

    const withoutDash = trimmed.startsWith("-") ? trimmed.slice(1).trimStart() : trimmed;
    if (!withoutDash.startsWith("node-version:")) continue;

    const keyIndent = line.length - line.trimStart().length;
    const rawValue = withoutDash.slice("node-version:".length);
    const parsed = parseWorkflowScalar(rawValue);
    if (parsed.length > 0) {
      specs.push(parsed);
      continue;
    }

    const sequenceItems: string[] = [];
    for (let j = i + 1; j < lines.length; j += 1) {
      const nextLine = lines[j];
      const nextTrimmed = nextLine.trim();
      if (!nextTrimmed || nextTrimmed.startsWith("#")) continue;
      const nextIndent = nextLine.length - nextLine.trimStart().length;
      if (nextIndent <= keyIndent || !nextTrimmed.startsWith("-")) {
        break;
      }
      sequenceItems.push(parseWorkflowScalar(nextTrimmed.slice(1)));
      i = j;
    }

    if (sequenceItems.length > 0) {
      specs.push(...sequenceItems);
    } else {
      specs.push("");
    }
  }

  return specs;
}

function isPinnedToNodeMajor(versionSpec: string, expectedMajor: number): boolean {
  const match = /^(\d+)(?:\.\d+){0,2}$/.exec(versionSpec);
  return match !== null && Number(match[1]) === expectedMajor;
}

function findWorkflowNodeVersionMismatches(
  workflows: ReadonlyMap<string, string>,
  expectedMajor: number,
): string[] {
  const mismatches: string[] = [];
  for (const [workflowName, workflowSource] of workflows) {
    for (const spec of extractWorkflowNodeVersions(workflowSource)) {
      if (!isPinnedToNodeMajor(spec, expectedMajor)) {
        mismatches.push(
          `${workflowName}: node-version=${JSON.stringify(spec)} (expected major ${expectedMajor})`,
        );
      }
    }
  }
  return mismatches;
}

function validateServerStartParity(params: {
  packageStartScript: string | undefined;
  dockerfileSource: string;
  smokeScriptSource: string;
  reflowAuditScriptSource: string;
}): string[] {
  const errors: string[] = [];
  if (params.packageStartScript !== "node server.js") {
    errors.push(
      `package.json scripts.start must be "node server.js", got ${JSON.stringify(params.packageStartScript)}`,
    );
  }

  const dockerfileLines = params.dockerfileSource
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !line.startsWith("#"));
  const lastInstruction = dockerfileLines[dockerfileLines.length - 1];
  if (lastInstruction !== 'CMD ["node", "server.js"]') {
    errors.push(
      `Dockerfile must end with CMD ["node", "server.js"], got ${JSON.stringify(lastInstruction)}`,
    );
  }

  if (
    !params.smokeScriptSource.includes('("web", web_cmd, ["node", str(root / "server.js")])')
  ) {
    errors.push(
      'scripts/community_smoke.py must launch the default web service with ["node", str(root / "server.js")]',
    );
  }

  if (
    !params.reflowAuditScriptSource.includes('["node", str(root / "server.js")]') ||
    params.reflowAuditScriptSource.includes('["node", "build"]')
  ) {
    errors.push(
      'scripts/reflow_overlay_audit.py must launch the web service with ["node", str(root / "server.js")]',
    );
  }

  if (
    !params.reflowAuditScriptSource.includes('env.pop("PROTOCOL_HEADER", None)') ||
    !params.reflowAuditScriptSource.includes('env.pop("HOST_HEADER", None)') ||
    params.reflowAuditScriptSource.includes("x-forwarded-proto")
  ) {
    errors.push(
      "scripts/reflow_overlay_audit.py must clear PROTOCOL_HEADER and HOST_HEADER without x-forwarded-proto overrides",
    );
  }

  return errors;
}

describe("Node runtime and @types/node parity", () => {
  it("keeps engines.node, @types/node, workflows, launch entrypoints, and Dependabot aligned with Node 24", () => {
    const dockerfile = readRepoFile("Dockerfile");
    const dockerfileNodeMajors = [...dockerfile.matchAll(/^FROM\s+node:(\d+)\b/gm)].map((match) =>
      Number(match[1]),
    );
    expect(dockerfileNodeMajors).toEqual([24, 24]);
    const runtimeNodeMajor = dockerfileNodeMajors[0];

    const workflows = readWorkflowFiles();
    expect([...workflows.keys()]).toEqual(
      expect.arrayContaining([
        "ci.yml",
        "publish.yml",
        "codeql.yml",
        "dependency-review.yml",
      ]),
    );

    const ciNodeSpecs = extractWorkflowNodeVersions(workflows.get("ci.yml") ?? "");
    expect(ciNodeSpecs.length).toBeGreaterThanOrEqual(2);
    expect(findWorkflowNodeVersionMismatches(workflows, runtimeNodeMajor)).toEqual([]);

    const packageJson = JSON.parse(readRepoFile("package.json")) as {
      scripts?: Record<string, string>;
      engines?: { node?: string };
      devDependencies?: Record<string, string>;
    };
    const smokeScript = readRepoFile("scripts/community_smoke.py");
    const reflowAuditScript = readRepoFile("scripts/reflow_overlay_audit.py");
    expect(packageJson.scripts?.start).toBe("node server.js");
    expect(
      validateServerStartParity({
        packageStartScript: packageJson.scripts?.start,
        dockerfileSource: dockerfile,
        smokeScriptSource: smokeScript,
        reflowAuditScriptSource: reflowAuditScript,
      }),
    ).toEqual([]);

    const packageLock = JSON.parse(readRepoFile("package-lock.json")) as {
      packages?: Record<
        string,
        {
          version?: string;
          engines?: { node?: string };
          devDependencies?: Record<string, string>;
        }
      >;
    };

    const declaredNodeEngine = packageJson.engines?.node;
    const rootLockedNodeEngine = packageLock.packages?.[""]?.engines?.node;

    expect(declaredNodeEngine).toBeDefined();
    expect(rootLockedNodeEngine).toBe(declaredNodeEngine);
    expect(parseNodeEngineMajor(declaredNodeEngine)).toBe(runtimeNodeMajor);
    expect(parseNodeEngineMajor(rootLockedNodeEngine)).toBe(runtimeNodeMajor);

    const declaredTypesNode = packageJson.devDependencies?.["@types/node"];
    const rootLockedTypesNode = packageLock.packages?.[""]?.devDependencies?.["@types/node"];
    const resolvedTypesNode = packageLock.packages?.["node_modules/@types/node"]?.version;

    expect(declaredTypesNode).toBeDefined();
    expect(rootLockedTypesNode).toBe(declaredTypesNode);
    expect(parseMajor(declaredTypesNode)).toBe(runtimeNodeMajor);
    expect(parseMajor(resolvedTypesNode)).toBe(runtimeNodeMajor);

    const dependabotConfig = readRepoFile(".github/dependabot.yml");
    const npmUpdateBlock = findNpmUpdateBlock(dependabotConfig);
    expect(npmUpdateBlock, ".github/dependabot.yml should configure root npm updates").toBeDefined();
    expect(npmUpdateBlock).toMatch(/^\s{6}interval:\s*["']?weekly["']?\s*$/m);
    expect(npmUpdateBlock).toMatch(
      /^\s{6}frontend-tooling:\s*\n\s{8}dependency-type:\s*["']?development["']?\s*$/m,
    );

    const ignoreRules = parseIgnoreRules(npmUpdateBlock!);
    expect(ignoreRules.get("@types/node")).toEqual([`>=${runtimeNodeMajor + 1}.0.0`]);
  });

  it("rejects mismatched node-version pins, floating tags, and server.js start drift", () => {
    const validWorkflows = new Map([
      ["ci.yml", 'jobs:\n  web:\n    steps:\n      - with:\n          node-version: "24.19.2"\n'],
      ["codeql.yml", "jobs:\n  analyze:\n    runs-on: ubuntu-latest\n"],
    ]);
    expect(findWorkflowNodeVersionMismatches(validWorkflows, 24)).toEqual([]);

    const driftedWorkflows = new Map([
      ["publish.yml", "jobs:\n  web:\n    steps:\n      - with:\n          node-version: 22\n"],
      ["lts-tag.yml", 'jobs:\n  web:\n    steps:\n      - with:\n          node-version: "lts/*"\n'],
      ["codename.yaml", "jobs:\n  web:\n    steps:\n      - with:\n          node-version: 'lts/jod'\n"],
      ["wildcard.yml", "jobs:\n  web:\n    steps:\n      - with:\n          node-version: 24.x\n"],
      ["range.yaml", 'jobs:\n  web:\n    steps:\n      - with:\n          node-version: ">=24"\n'],
    ]);
    expect(findWorkflowNodeVersionMismatches(driftedWorkflows, 24)).toEqual([
      'publish.yml: node-version="22" (expected major 24)',
      'lts-tag.yml: node-version="lts/*" (expected major 24)',
      'codename.yaml: node-version="lts/jod" (expected major 24)',
      'wildcard.yml: node-version="24.x" (expected major 24)',
      'range.yaml: node-version=">=24" (expected major 24)',
    ]);

    const tempWorkflowsDir = mkdtempSync(join(tmpdir(), "bookward-node-parity-"));
    try {
      writeFileSync(
        join(tempWorkflowsDir, "ci.yml"),
        "jobs:\n  web:\n    steps:\n      - with:\n          node-version: 24\n",
        "utf8",
      );
      writeFileSync(
        join(tempWorkflowsDir, "preview.yaml"),
        "jobs:\n  preview:\n    steps:\n      - with:\n          node-version: lts/*\n",
        "utf8",
      );
      writeFileSync(join(tempWorkflowsDir, "README.txt"), "node-version: 18\n", "utf8");

      const discovered = readWorkflowFiles(tempWorkflowsDir);
      expect([...discovered.keys()]).toEqual(["ci.yml", "preview.yaml"]);
      expect(findWorkflowNodeVersionMismatches(discovered, 24)).toEqual([
        'preview.yaml: node-version="lts/*" (expected major 24)',
      ]);
    } finally {
      rmSync(tempWorkflowsDir, { recursive: true, force: true });
    }

    const dockerfile = readRepoFile("Dockerfile");
    const smokeScript = readRepoFile("scripts/community_smoke.py");
    const reflowAuditScript = readRepoFile("scripts/reflow_overlay_audit.py");

    expect(
      validateServerStartParity({
        packageStartScript: "node build",
        dockerfileSource: dockerfile,
        smokeScriptSource: smokeScript,
        reflowAuditScriptSource: reflowAuditScript,
      }),
    ).toEqual(['package.json scripts.start must be "node server.js", got "node build"']);

    expect(
      validateServerStartParity({
        packageStartScript: "node server.js",
        dockerfileSource: dockerfile.replace(
          'CMD ["node", "server.js"]',
          'CMD ["node", "build"]',
        ),
        smokeScriptSource: smokeScript,
        reflowAuditScriptSource: reflowAuditScript,
      }),
    ).toEqual(['Dockerfile must end with CMD ["node", "server.js"], got "CMD [\\"node\\", \\"build\\"]"']);

    expect(
      validateServerStartParity({
        packageStartScript: "node server.js",
        dockerfileSource: dockerfile,
        smokeScriptSource: smokeScript.replace('root / "server.js"', 'root / "build/index.js"'),
        reflowAuditScriptSource: reflowAuditScript,
      }),
    ).toEqual([
      'scripts/community_smoke.py must launch the default web service with ["node", str(root / "server.js")]',
    ]);

    expect(
      validateServerStartParity({
        packageStartScript: "node server.js",
        dockerfileSource: dockerfile,
        smokeScriptSource: smokeScript,
        reflowAuditScriptSource: reflowAuditScript.replace(
          '["node", str(root / "server.js")]',
          '["node", "build"]',
        ),
      }),
    ).toEqual([
      'scripts/reflow_overlay_audit.py must launch the web service with ["node", str(root / "server.js")]',
    ]);

    expect(
      validateServerStartParity({
        packageStartScript: "node server.js",
        dockerfileSource: dockerfile,
        smokeScriptSource: smokeScript,
        reflowAuditScriptSource: reflowAuditScript.replace(
          'env.pop("PROTOCOL_HEADER", None)',
          'env["PROTOCOL_HEADER"] = "x-forwarded-proto"',
        ),
      }),
    ).toEqual([
      "scripts/reflow_overlay_audit.py must clear PROTOCOL_HEADER and HOST_HEADER without x-forwarded-proto overrides",
    ]);
  });

  it("accepts single-major engines.node ranges and rejects open, patch-locked, or multi-major ranges", () => {
    expect(parseNodeEngineMajor("^24.0.0")).toBe(24);
    expect(parseNodeEngineMajor("24.x")).toBe(24);
    expect(parseNodeEngineMajor("24.x.x")).toBe(24);
    expect(parseNodeEngineMajor(" ^26.0.0 ")).toBe(26);

    for (const invalidRange of [
      undefined,
      "",
      "*",
      "24",
      "24.0.0",
      "24.0.x",
      "~24.0.0",
      "^24.19.2",
      ">=24.0.0",
      ">24.0.0",
      ">=24.0.0 <26.0.0",
      "^22.0.0 || ^24.0.0",
      "22.x || 24.x",
      "24.x || 25.x",
      "22 - 24",
      "^0.24.0",
    ]) {
      expect(
        Number.isNaN(parseNodeEngineMajor(invalidRange)),
        `expected "${String(invalidRange)}" to be rejected`,
      ).toBe(true);
    }
  });
});
