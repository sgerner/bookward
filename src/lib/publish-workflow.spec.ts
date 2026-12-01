import { execFileSync } from "node:child_process";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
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

const GHA_EXPRESSION_RE = /\$\{\{[\s\S]*?\}\}/;
const SAMPLE_WEB_DIGEST = `sha256:${"a".repeat(64)}`;
const SAMPLE_ENGINE_DIGEST = `sha256:${"b".repeat(64)}`;

function readRepoFile(relativePathFromLib: string): string {
  return readFileSync(fileURLToPath(new URL(relativePathFromLib, import.meta.url)), "utf8");
}

function stripYamlInlineComment(value: string): string {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < value.length; i += 1) {
    const ch = value[i];
    if (ch === "'" && !inDouble) {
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
      if (/^jobs:\s*$/.test(line)) inJobs = true;
      continue;
    }
    if (/^\S/.test(line) && !line.startsWith("#")) {
      break;
    }
    const jobMatch = /^  ([A-Za-z0-9_-]+):\s*$/.exec(line);
    if (jobMatch) {
      if (currentJob) jobs.set(currentJob, currentLines.join("\n"));
      currentJob = jobMatch[1];
      currentLines = [];
      continue;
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

  const consumeBlockScalar = (startIndex: number, minIndent: number): [string, number] => {
    const blockLines: string[] = [];
    let idx = startIndex;
    while (idx < lines.length) {
      const candidate = lines[idx];
      if (candidate.trim() === "") {
        blockLines.push("");
        idx += 1;
        continue;
      }
      const indent = /^(\s*)/.exec(candidate)?.[1].length ?? 0;
      if (indent < minIndent) break;
      blockLines.push(candidate.slice(minIndent));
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
      if (/^    steps:\s*$/.test(line)) inSteps = true;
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
        if (/^[|>][-+]?$/.test(rawVal.trim())) {
          const [block, nextIndex] = consumeBlockScalar(i + 1, 10);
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
      if ((key === "with" || key === "env") && rawVal.trim() === "") {
        section = key;
        continue;
      }
      section = null;
      if (key === "name" || key === "id" || key === "uses") {
        currentStep[key] = unquoteYamlScalar(rawVal);
      } else if (key === "run") {
        if (/^[|>][-+]?$/.test(rawVal.trim())) {
          const [block, nextIndex] = consumeBlockScalar(i + 1, 10);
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
        if (/^[|>][-+]?$/.test(rawVal.trim())) {
          const [block, nextIndex] = consumeBlockScalar(i + 1, 12);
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

function parseCsvMap(spec: string): Map<string, string> {
  const entries = new Map<string, string>();
  for (const part of spec.split(",")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const eqIndex = trimmed.indexOf("=");
    if (eqIndex === -1) {
      entries.set(trimmed, "");
      continue;
    }
    entries.set(trimmed.slice(0, eqIndex).trim(), trimmed.slice(eqIndex + 1).trim());
  }
  return entries;
}

function validatePublishWorkflowPolicy(workflowSource: string): string[] {
  const errors: string[] = [];
  const jobs = parseWorkflowJobs(workflowSource);
  const publishJob = jobs.get("publish");
  if (!publishJob) {
    return ["publish.yml must define the publish job"];
  }

  const steps = parseJobSteps(publishJob);
  const stepIndexById = new Map<string, number>();
  steps.forEach((step, idx) => {
    if (step.id) stepIndexById.set(step.id, idx);
  });

  for (const requiredId of [
    "release",
    "web-metadata",
    "engine-metadata",
    "web-build",
    "engine-build",
    "promote-tags",
  ]) {
    if (!stepIndexById.has(requiredId)) {
      errors.push(`publish job is missing step id "${requiredId}"`);
    }
  }
  if (errors.length > 0) return errors;

  const releaseIdx = stepIndexById.get("release")!;
  const webMetaIdx = stepIndexById.get("web-metadata")!;
  const engineMetaIdx = stepIndexById.get("engine-metadata")!;
  const webBuildIdx = stepIndexById.get("web-build")!;
  const engineBuildIdx = stepIndexById.get("engine-build")!;
  const promoteIdx = stepIndexById.get("promote-tags")!;

  if (!(releaseIdx < webMetaIdx && webMetaIdx < webBuildIdx)) {
    errors.push("release and web-metadata must run before web-build");
  }
  if (!(releaseIdx < engineMetaIdx && engineMetaIdx < engineBuildIdx)) {
    errors.push("release and engine-metadata must run before engine-build");
  }
  if (!(webBuildIdx < engineBuildIdx && engineBuildIdx < promoteIdx)) {
    errors.push("web-build and engine-build must both finish before promote-tags");
  }

  const releaseStep = steps[releaseIdx];
  if (releaseStep.env.OWNER !== "${{ github.repository_owner }}") {
    errors.push("release step must bind github.repository_owner via env.OWNER");
  }
  if (!releaseStep.run || GHA_EXPRESSION_RE.test(releaseStep.run)) {
    errors.push("release step run script must not interpolate ${{ ... }} expressions directly");
  }
  if (!releaseStep.run?.includes("owner=")) {
    errors.push("release step must write lowercase owner output to GITHUB_OUTPUT");
  }

  const expectedBuilds: Array<{ id: string; idx: number; context: string; repoPath: string }> = [
    { id: "web-build", idx: webBuildIdx, context: ".", repoPath: "bookward" },
    { id: "engine-build", idx: engineBuildIdx, context: "./engine", repoPath: "bookward-engine" },
  ];

  for (const spec of expectedBuilds) {
    const step = steps[spec.idx];
    if (!step.uses?.startsWith("docker/build-push-action@")) {
      errors.push(`${spec.id} must use docker/build-push-action`);
    }
    if (step.with.context !== spec.context) {
      errors.push(`${spec.id} must set context to "${spec.context}"`);
    }
    if ("push" in step.with) {
      errors.push(`${spec.id} must omit top-level push input when pushing by digest via outputs`);
    }
    if ("tags" in step.with) {
      errors.push(`${spec.id} must omit tags so image tags are not mutated during build`);
    }
    if (step.with.sbom !== "true") {
      errors.push(`${spec.id} must keep sbom: true`);
    }
    if (step.with.provenance === "false") {
      errors.push(`${spec.id} must not disable default provenance attestations`);
    }

    const outputs = parseCsvMap(step.with.outputs ?? "");
    const expectedImageName = `ghcr.io/\${{ steps.release.outputs.owner }}/${spec.repoPath}`;
    if (outputs.get("type") !== "image") {
      errors.push(`${spec.id} outputs must set type=image`);
    }
    if (outputs.get("name") !== expectedImageName) {
      errors.push(`${spec.id} outputs must set name=${expectedImageName}`);
    }
    if (outputs.get("push-by-digest") !== "true") {
      errors.push(`${spec.id} outputs must set push-by-digest=true`);
    }
    if (outputs.get("name-canonical") !== "true") {
      errors.push(`${spec.id} outputs must set name-canonical=true`);
    }
    if (outputs.get("push") !== "true") {
      errors.push(`${spec.id} outputs must set push=true`);
    }
  }

  for (const step of steps) {
    if (step.uses?.startsWith("docker/build-push-action@") && "tags" in step.with) {
      errors.push(`build-push-action step "${step.id ?? step.name}" must not push tags directly`);
    }
  }

  const promoteStep = steps[promoteIdx];
  const expectedEnv: Record<string, string> = {
    OWNER: "${{ steps.release.outputs.owner }}",
    WEB_DIGEST: "${{ steps.web-build.outputs.digest }}",
    WEB_TAGS: "${{ steps.web-metadata.outputs.tags }}",
    ENGINE_DIGEST: "${{ steps.engine-build.outputs.digest }}",
    ENGINE_TAGS: "${{ steps.engine-metadata.outputs.tags }}",
  };
  for (const [envName, envValue] of Object.entries(expectedEnv)) {
    if (promoteStep.env[envName] !== envValue) {
      errors.push(`promote-tags must bind env.${envName} to ${envValue}`);
    }
  }
  if (!promoteStep.run) {
    errors.push("promote-tags must define a run script");
  } else {
    if (GHA_EXPRESSION_RE.test(promoteStep.run)) {
      errors.push("promote-tags run script must not interpolate ${{ ... }} expressions directly");
    }
    if (!promoteStep.run.includes("sha256:") || !promoteStep.run.includes("{64}")) {
      errors.push("promote-tags run script must validate 64-hex sha256 digests");
    }
    const imagetoolsMatches = promoteStep.run.match(/docker\s+buildx\s+imagetools\s+create\b/g) ?? [];
    if (imagetoolsMatches.length !== 2) {
      errors.push("promote-tags run script must run docker buildx imagetools create for both images");
    }
  }

  return errors;
}

function runReleaseScript(
  releaseScript: string,
  options: { owner: string; releaseTag: string; existingTags: string[] },
): Record<string, string> {
  const workDir = mkdtempSync(join(tmpdir(), "bookward-publish-release-"));
  try {
    execFileSync("git", ["init", "-q"], { cwd: workDir });
    execFileSync(
      "git",
      [
        "-c",
        "user.name=Bookward Test",
        "-c",
        "user.email=test@bookward.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "-q",
        "-m",
        "init",
      ],
      { cwd: workDir },
    );
    for (const tag of options.existingTags) {
      execFileSync("git", ["-c", "tag.gpgsign=false", "tag", tag], { cwd: workDir });
    }

    const outputPath = join(workDir, "github-output.txt");
    writeFileSync(outputPath, "", { encoding: "utf8", mode: 0o600 });

    execFileSync("bash", ["-euo", "pipefail", "-c", releaseScript], {
      cwd: workDir,
      env: {
        ...process.env,
        OWNER: options.owner,
        RELEASE: options.releaseTag,
        GITHUB_OUTPUT: outputPath,
      },
    });

    const outputs: Record<string, string> = {};
    for (const line of readFileSync(outputPath, "utf8").split(/\r?\n/)) {
      const eq = line.indexOf("=");
      if (eq === -1) continue;
      outputs[line.slice(0, eq)] = line.slice(eq + 1);
    }
    return outputs;
  } finally {
    rmSync(workDir, { recursive: true, force: true });
  }
}

function runPromoteScript(
  promoteScript: string,
  envVars: {
    OWNER: string;
    WEB_DIGEST: string;
    WEB_TAGS: string;
    ENGINE_DIGEST: string;
    ENGINE_TAGS: string;
  },
): { exitCode: number; dockerCalls: string[][]; stderr: string } {
  const workDir = mkdtempSync(join(tmpdir(), "bookward-publish-promote-"));
  try {
    const binDir = join(workDir, "bin");
    const callsLog = join(workDir, "docker-calls.jsonl");
    execFileSync("mkdir", ["-m", "700", binDir]);
    writeFileSync(callsLog, "", { encoding: "utf8", mode: 0o600 });

    const stubDocker = join(binDir, "docker");
    writeFileSync(
      stubDocker,
      [
        "#!/usr/bin/env node",
        'const { appendFileSync } = require("node:fs");',
        'appendFileSync(process.env.DOCKER_CALLS_LOG, JSON.stringify(process.argv.slice(2)) + "\\n");',
      ].join("\n"),
      { encoding: "utf8", mode: 0o700 },
    );
    chmodSync(stubDocker, 0o700);

    let exitCode = 0;
    let stderr = "";
    try {
      execFileSync("bash", ["-euo", "pipefail", "-c", promoteScript], {
        cwd: workDir,
        env: {
          ...process.env,
          PATH: `${binDir}:${process.env.PATH ?? ""}`,
          DOCKER_CALLS_LOG: callsLog,
          ...envVars,
        },
        stdio: ["ignore", "pipe", "pipe"],
      });
    } catch (error) {
      const execErr = error as { status?: number; stderr?: Buffer | string };
      exitCode = execErr.status ?? 1;
      stderr =
        typeof execErr.stderr === "string"
          ? execErr.stderr
          : (execErr.stderr?.toString("utf8") ?? "");
    }

    const dockerCalls = readFileSync(callsLog, "utf8")
      .split(/\r?\n/)
      .filter(Boolean)
      .map((line) => JSON.parse(line) as string[]);

    return { exitCode, dockerCalls, stderr };
  } finally {
    rmSync(workDir, { recursive: true, force: true });
  }
}

describe("GHCR publish workflow digest-before-tag guardrails", () => {
  it("pushes untagged attested digests for both images before promoting paired GHCR tags", () => {
    const publishSource = readRepoFile("../../.github/workflows/publish.yml");
    expect(validatePublishWorkflowPolicy(publishSource)).toEqual([]);

    const jobs = parseWorkflowJobs(publishSource);
    const steps = parseJobSteps(jobs.get("publish") ?? "");
    const webMeta = steps.find((step) => step.id === "web-metadata");
    const engineMeta = steps.find((step) => step.id === "engine-metadata");
    expect(webMeta?.with.images).toBe("ghcr.io/${{ steps.release.outputs.owner }}/bookward");
    expect(engineMeta?.with.images).toBe(
      "ghcr.io/${{ steps.release.outputs.owner }}/bookward-engine",
    );
  });

  it("promotes both release and latest tags for the highest release and normalizes uppercase fork owners", () => {
    const publishSource = readRepoFile("../../.github/workflows/publish.yml");
    const steps = parseJobSteps(parseWorkflowJobs(publishSource).get("publish") ?? "");
    const releaseScript = steps.find((step) => step.id === "release")?.run ?? "";
    const promoteScript = steps.find((step) => step.id === "promote-tags")?.run ?? "";

    const releaseOutputs = runReleaseScript(releaseScript, {
      owner: "BookwardForkOwner",
      releaseTag: "v1.2.0",
      existingTags: ["v1.0.0", "v1.1.1", "v1.2.0"],
    });
    expect(releaseOutputs).toEqual({
      owner: "bookwardforkowner",
      latest: "true",
    });

    const promoted = runPromoteScript(promoteScript, {
      OWNER: releaseOutputs.owner,
      WEB_DIGEST: SAMPLE_WEB_DIGEST,
      WEB_TAGS: [
        `ghcr.io/${releaseOutputs.owner}/bookward:v1.2.0`,
        `ghcr.io/${releaseOutputs.owner}/bookward:latest`,
      ].join("\n"),
      ENGINE_DIGEST: SAMPLE_ENGINE_DIGEST,
      ENGINE_TAGS: [
        `ghcr.io/${releaseOutputs.owner}/bookward-engine:v1.2.0`,
        `ghcr.io/${releaseOutputs.owner}/bookward-engine:latest`,
      ].join("\n"),
    });

    expect(promoted.exitCode).toBe(0);
    expect(promoted.dockerCalls).toEqual([
      [
        "buildx",
        "imagetools",
        "create",
        "-t",
        "ghcr.io/bookwardforkowner/bookward:v1.2.0",
        "-t",
        "ghcr.io/bookwardforkowner/bookward:latest",
        `ghcr.io/bookwardforkowner/bookward@${SAMPLE_WEB_DIGEST}`,
      ],
      [
        "buildx",
        "imagetools",
        "create",
        "-t",
        "ghcr.io/bookwardforkowner/bookward-engine:v1.2.0",
        "-t",
        "ghcr.io/bookwardforkowner/bookward-engine:latest",
        `ghcr.io/bookwardforkowner/bookward-engine@${SAMPLE_ENGINE_DIGEST}`,
      ],
    ]);
  });

  it("promotes only the version tag on maintenance releases where latest=false", () => {
    const publishSource = readRepoFile("../../.github/workflows/publish.yml");
    const steps = parseJobSteps(parseWorkflowJobs(publishSource).get("publish") ?? "");
    const releaseScript = steps.find((step) => step.id === "release")?.run ?? "";
    const promoteScript = steps.find((step) => step.id === "promote-tags")?.run ?? "";

    const releaseOutputs = runReleaseScript(releaseScript, {
      owner: "sgerner",
      releaseTag: "v1.1.2",
      existingTags: ["v1.1.2", "v1.2.0"],
    });
    expect(releaseOutputs).toEqual({
      owner: "sgerner",
      latest: "false",
    });

    const promoted = runPromoteScript(promoteScript, {
      OWNER: releaseOutputs.owner,
      WEB_DIGEST: SAMPLE_WEB_DIGEST,
      WEB_TAGS: "ghcr.io/sgerner/bookward:v1.1.2",
      ENGINE_DIGEST: SAMPLE_ENGINE_DIGEST,
      ENGINE_TAGS: "ghcr.io/sgerner/bookward-engine:v1.1.2",
    });

    expect(promoted.exitCode).toBe(0);
    expect(promoted.dockerCalls).toEqual([
      [
        "buildx",
        "imagetools",
        "create",
        "-t",
        "ghcr.io/sgerner/bookward:v1.1.2",
        `ghcr.io/sgerner/bookward@${SAMPLE_WEB_DIGEST}`,
      ],
      [
        "buildx",
        "imagetools",
        "create",
        "-t",
        "ghcr.io/sgerner/bookward-engine:v1.1.2",
        `ghcr.io/sgerner/bookward-engine@${SAMPLE_ENGINE_DIGEST}`,
      ],
    ]);
  });

  it("fails closed without mutating any tag when digests, owners, or metadata tags are invalid", () => {
    const publishSource = readRepoFile("../../.github/workflows/publish.yml");
    const steps = parseJobSteps(parseWorkflowJobs(publishSource).get("publish") ?? "");
    const promoteScript = steps.find((step) => step.id === "promote-tags")?.run ?? "";

    const missingEngineDigest = runPromoteScript(promoteScript, {
      OWNER: "sgerner",
      WEB_DIGEST: SAMPLE_WEB_DIGEST,
      WEB_TAGS: "ghcr.io/sgerner/bookward:v1.2.0",
      ENGINE_DIGEST: "",
      ENGINE_TAGS: "ghcr.io/sgerner/bookward-engine:v1.2.0",
    });
    expect(missingEngineDigest.exitCode).not.toBe(0);
    expect(missingEngineDigest.dockerCalls).toEqual([]);

    const malformedWebDigest = runPromoteScript(promoteScript, {
      OWNER: "sgerner",
      WEB_DIGEST: "sha256:not-a-valid-hex-digest",
      WEB_TAGS: "ghcr.io/sgerner/bookward:v1.2.0",
      ENGINE_DIGEST: SAMPLE_ENGINE_DIGEST,
      ENGINE_TAGS: "ghcr.io/sgerner/bookward-engine:v1.2.0",
    });
    expect(malformedWebDigest.exitCode).not.toBe(0);
    expect(malformedWebDigest.dockerCalls).toEqual([]);

    const uppercaseOwner = runPromoteScript(promoteScript, {
      OWNER: "MixedCaseOwner",
      WEB_DIGEST: SAMPLE_WEB_DIGEST,
      WEB_TAGS: "ghcr.io/mixedcaseowner/bookward:v1.2.0",
      ENGINE_DIGEST: SAMPLE_ENGINE_DIGEST,
      ENGINE_TAGS: "ghcr.io/mixedcaseowner/bookward-engine:v1.2.0",
    });
    expect(uppercaseOwner.exitCode).not.toBe(0);
    expect(uppercaseOwner.dockerCalls).toEqual([]);

    const mismatchedEngineTag = runPromoteScript(promoteScript, {
      OWNER: "sgerner",
      WEB_DIGEST: SAMPLE_WEB_DIGEST,
      WEB_TAGS: "ghcr.io/sgerner/bookward:v1.2.0",
      ENGINE_DIGEST: SAMPLE_ENGINE_DIGEST,
      ENGINE_TAGS: "ghcr.io/sgerner/bookward:v1.2.0",
    });
    expect(mismatchedEngineTag.exitCode).not.toBe(0);
    expect(mismatchedEngineTag.dockerCalls).toEqual([]);

    const injectedTagPayload = runPromoteScript(promoteScript, {
      OWNER: "sgerner",
      WEB_DIGEST: SAMPLE_WEB_DIGEST,
      WEB_TAGS: "ghcr.io/sgerner/bookward:v1.2.0 --append",
      ENGINE_DIGEST: SAMPLE_ENGINE_DIGEST,
      ENGINE_TAGS: "ghcr.io/sgerner/bookward-engine:v1.2.0",
    });
    expect(injectedTagPayload.exitCode).not.toBe(0);
    expect(injectedTagPayload.dockerCalls).toEqual([]);
  });

  it("rejects regressed workflow fixtures that push tags during build, drop sbom, or inline expressions", () => {
    const publishSource = readRepoFile("../../.github/workflows/publish.yml");

    const regressedDirectTagPush = publishSource.replace(
      "          sbom: true\n          labels: ${{ steps.web-metadata.outputs.labels }}",
      "          push: true\n          sbom: true\n          tags: ${{ steps.web-metadata.outputs.tags }}\n          labels: ${{ steps.web-metadata.outputs.labels }}",
    );
    const directPushErrors = validatePublishWorkflowPolicy(regressedDirectTagPush);
    expect(directPushErrors).toContain(
      "web-build must omit top-level push input when pushing by digest via outputs",
    );
    expect(directPushErrors).toContain(
      "web-build must omit tags so image tags are not mutated during build",
    );

    const regressedMissingSbom = publishSource.replace("          sbom: true\n", "");
    expect(validatePublishWorkflowPolicy(regressedMissingSbom)).toContain(
      "web-build must keep sbom: true",
    );

    const regressedDisabledProvenance = publishSource.replace(
      "          sbom: true\n",
      "          sbom: true\n          provenance: false\n",
    );
    expect(validatePublishWorkflowPolicy(regressedDisabledProvenance)).toContain(
      "web-build must not disable default provenance attestations",
    );

    const regressedMissingDigestFlag = publishSource.replace(",push-by-digest=true", "");
    expect(validatePublishWorkflowPolicy(regressedMissingDigestFlag)).toContain(
      "web-build outputs must set push-by-digest=true",
    );

    const regressedScriptInterpolation = publishSource.replace(
      'web_repo="ghcr.io/${OWNER}/bookward"',
      'web_repo="ghcr.io/${{ steps.release.outputs.owner }}/bookward"',
    );
    expect(validatePublishWorkflowPolicy(regressedScriptInterpolation)).toContain(
      "promote-tags run script must not interpolate ${{ ... }} expressions directly",
    );
  });
});
