import { execFileSync } from "node:child_process";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  parseJobSteps,
  parsePermissionsBlock,
  parseWorkflow,
  parseWorkflowJobs,
  type ParsedPermissions,
  type WorkflowJob,
} from "./test-workflow-yaml";

interface ParsedPublishWorkflow {
  permissions?: ParsedPermissions;
  jobs: Map<string, WorkflowJob>;
}

const GHA_EXPRESSION_RE = /\$\{\{[\s\S]*?\}\}/;
const PINNED_EXTERNAL_ACTION_RE = /^[a-z0-9-]+\/[a-z0-9._-]+@[0-9a-f]{40}$/;
const POSITIVE_INTEGER_RE = /^[1-9][0-9]*$/;
const MIN_PUBLISH_TIMEOUT_MINUTES = 45;
const MAX_JOB_TIMEOUT_MINUTES = 60;
const REQUIRED_BUILD_PLATFORMS = ["linux/amd64", "linux/arm64"] as const;
const SAMPLE_WEB_DIGEST = `sha256:${"a".repeat(64)}`;
const SAMPLE_ENGINE_DIGEST = `sha256:${"b".repeat(64)}`;

function readRepoFile(relativePathFromLib: string): string {
  return readFileSync(fileURLToPath(new URL(relativePathFromLib, import.meta.url)), "utf8");
}

function parsePublishWorkflow(workflowSource: string): ParsedPublishWorkflow {
  const lines = workflowSource.split(/\r?\n/);
  let permissions: ParsedPermissions | undefined;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line.trim() || line.startsWith(" ") || line.startsWith("\t") || line.startsWith("#")) {
      continue;
    }
    const colonIdx = line.indexOf(":");
    if (colonIdx === -1) continue;
    const key = line.slice(0, colonIdx).trim();
    const rawVal = line.slice(colonIdx + 1);
    if (key === "permissions") {
      const [perms, nextIdx] = parsePermissionsBlock(lines, i + 1, 0, rawVal);
      permissions = perms;
      i = nextIdx;
    }
  }

  return { permissions, jobs: parseWorkflow(workflowSource) };
}

function isExactPermissionScopes(
  perms: ParsedPermissions | undefined,
  expected: Record<string, string>,
): boolean {
  if (!perms || perms.kind !== "map") return false;
  const keys = Object.keys(perms.scopes);
  const expectedKeys = Object.keys(expected);
  if (keys.length !== expectedKeys.length) return false;
  return expectedKeys.every((key) => perms.scopes[key] === expected[key]);
}

function grantsPackagesWrite(perms: ParsedPermissions | undefined): boolean {
  if (!perms) return false;
  if (perms.kind === "scalar") return perms.value === "write-all";
  return perms.scopes.packages === "write";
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
  const workflow = parsePublishWorkflow(workflowSource);

  if (grantsPackagesWrite(workflow.permissions)) {
    errors.push("packages: write permission must be restricted to the publish job");
  }
  if (!isExactPermissionScopes(workflow.permissions, { contents: "read" })) {
    errors.push("top-level permissions must be { contents: read }");
  }

  for (const requiredJob of ["release-ref", "checks", "publish", "attest"]) {
    if (!workflow.jobs.has(requiredJob)) {
      errors.push(`publish.yml must define the ${requiredJob} job`);
    }
  }

  for (const [jobId, job] of workflow.jobs.entries()) {
    if (job.uses !== undefined) {
      if (job.timeoutMinutes !== undefined) {
        errors.push(`${jobId} reusable workflow caller job must not set timeout-minutes`);
      }
    } else {
      const rawTimeout = job.timeoutMinutes ?? "";
      const parsedTimeout = Number(rawTimeout);
      if (
        !POSITIVE_INTEGER_RE.test(rawTimeout) ||
        !Number.isInteger(parsedTimeout) ||
        parsedTimeout < 1 ||
        parsedTimeout > MAX_JOB_TIMEOUT_MINUTES
      ) {
        errors.push(
          `${jobId} job must set a positive integer timeout-minutes up to ${MAX_JOB_TIMEOUT_MINUTES}`,
        );
      } else if (jobId === "publish" && parsedTimeout < MIN_PUBLISH_TIMEOUT_MINUTES) {
        errors.push(
          `publish job timeout-minutes must be at least ${MIN_PUBLISH_TIMEOUT_MINUTES} for multi-platform QEMU builds`,
        );
      }
    }

    const effectivePermissions = job.permissions ?? workflow.permissions;
    if (jobId === "publish") {
      if (
        !isExactPermissionScopes(job.permissions, {
          contents: "read",
          packages: "write",
        })
      ) {
        errors.push("publish job permissions must be { contents: read, packages: write }");
      }
    } else if (jobId === "attest") {
      if (grantsPackagesWrite(job.permissions)) {
        errors.push(
          `packages: write permission must be restricted to the publish job (found on ${jobId})`,
        );
      }
      if (
        !isExactPermissionScopes(job.permissions, {
          "id-token": "write",
          attestations: "write",
          packages: "read",
        })
      ) {
        errors.push(
          "attest job permissions must be { id-token: write, attestations: write, packages: read }",
        );
      }
    } else {
      if (grantsPackagesWrite(job.permissions)) {
        errors.push(
          `packages: write permission must be restricted to the publish job (found on ${jobId})`,
        );
      }
      if (!isExactPermissionScopes(effectivePermissions, { contents: "read" })) {
        errors.push(`${jobId} job must have effective { contents: read } permissions`);
      }
    }

    job.steps.forEach((step, idx) => {
      if (step.uses !== undefined && !step.uses.startsWith("./")) {
        if (!PINNED_EXTERNAL_ACTION_RE.test(step.uses)) {
          errors.push(
            `external action "${step.uses}" in ${jobId} must be pinned to a full 40-char commit SHA`,
          );
        }
      }

      if (step.run !== undefined && GHA_EXPRESSION_RE.test(step.run)) {
        if (jobId === "publish" && step.id === "promote-tags") {
          errors.push("promote-tags run script must not interpolate ${{ ... }} expressions directly");
        } else if (jobId === "publish" && step.id === "release") {
          errors.push("release step run script must not interpolate ${{ ... }} expressions directly");
        } else {
          const label = step.id ?? step.name ?? `#${idx + 1}`;
          errors.push(
            `${jobId} step "${label}" run script must not interpolate \${{ ... }} expressions directly`,
          );
        }
      }
    });
  }

  const releaseRefJob = workflow.jobs.get("release-ref");
  if (releaseRefJob) {
    if (releaseRefJob.uses !== undefined) {
      errors.push("release-ref job must run tag validation steps directly");
    }
    const tagGuardStep = releaseRefJob.steps.find((step) => step.run !== undefined);
    if (!tagGuardStep || !tagGuardStep.run) {
      errors.push("release-ref job must define a tag validation run step");
    } else {
      if (tagGuardStep.env.REF_TYPE !== "${{ github.ref_type }}") {
        errors.push("release-ref must bind github.ref_type via env.REF_TYPE");
      }
      if (tagGuardStep.env.REF_NAME !== "${{ github.ref_name }}") {
        errors.push("release-ref must bind github.ref_name via env.REF_NAME");
      }
      if (!tagGuardStep.run.includes("^v[0-9]+\\.[0-9]+\\.[0-9]+$")) {
        errors.push("release-ref run script must validate ^v[0-9]+\\.[0-9]+\\.[0-9]+$ tags");
      }
    }
  }

  const checksJob = workflow.jobs.get("checks");
  if (checksJob && checksJob.uses !== "./.github/workflows/ci.yml") {
    errors.push("checks job must invoke ./.github/workflows/ci.yml");
  }

  const attestJob = workflow.jobs.get("attest");
  if (attestJob) {
    if (attestJob.uses !== undefined) {
      errors.push("attest job must run attestation steps directly");
    }
    if (attestJob.runsOn !== "ubuntu-latest") {
      errors.push("attest job must set runs-on: ubuntu-latest");
    }
    if (!attestJob.needs || attestJob.needs.length !== 1 || attestJob.needs[0] !== "publish") {
      errors.push("attest job must set needs: publish");
    }
    for (const step of attestJob.steps) {
      if (step.uses?.startsWith("actions/checkout@")) {
        errors.push("attest job must not run actions/checkout");
      }
      if (step.run !== undefined) {
        errors.push("attest job must not define shell run steps");
      }
    }

    const attestSteps = attestJob.steps.filter((step) =>
      step.uses?.startsWith("actions/attest-build-provenance@"),
    );
    if (attestJob.steps.length !== 2 || attestSteps.length !== 2) {
      errors.push("attest job must define exactly 2 actions/attest-build-provenance steps");
    }
    for (const step of attestSteps) {
      if ("push-to-registry" in step.with) {
        errors.push(`attest step "${step.name ?? step.uses}" must leave push-to-registry unset`);
      }
    }

    const expectedAttestTargets = [
      {
        label: "bookward",
        subjectName: "ghcr.io/${{ needs.publish.outputs.owner }}/bookward",
        subjectDigest: "${{ needs.publish.outputs.web_digest }}",
      },
      {
        label: "bookward-engine",
        subjectName: "ghcr.io/${{ needs.publish.outputs.owner }}/bookward-engine",
        subjectDigest: "${{ needs.publish.outputs.engine_digest }}",
      },
    ] as const;

    for (const target of expectedAttestTargets) {
      const matchingStep = attestSteps.find(
        (step) => step.with["subject-name"] === target.subjectName,
      );
      if (!matchingStep) {
        errors.push(`attest job must attest subject-name ${target.subjectName}`);
      } else if (matchingStep.with["subject-digest"] !== target.subjectDigest) {
        errors.push(
          `attest step for ${target.label} must set subject-digest to ${target.subjectDigest}`,
        );
      }
    }
  }

  const publishJob = workflow.jobs.get("publish");
  if (!publishJob) {
    return errors;
  }
  if (publishJob.uses !== undefined) {
    errors.push("publish job must run image build and promotion steps directly");
  }

  const expectedPublishOutputs: Record<string, string> = {
    owner: "${{ steps.release.outputs.owner }}",
    web_digest: "${{ steps.web-build.outputs.digest }}",
    engine_digest: "${{ steps.engine-build.outputs.digest }}",
  };
  for (const [outputKey, expectedExpr] of Object.entries(expectedPublishOutputs)) {
    if (publishJob.outputs?.[outputKey] !== expectedExpr) {
      errors.push(`publish job outputs.${outputKey} must be ${expectedExpr}`);
    }
  }

  const steps = publishJob.steps;
  const stepIndexById = new Map<string, number>();
  steps.forEach((step, idx) => {
    if (step.id) stepIndexById.set(step.id, idx);
  });

  let missingRequiredStepId = false;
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
      missingRequiredStepId = true;
    }
  }
  if (missingRequiredStepId) return errors;

  const releaseIdx = stepIndexById.get("release")!;
  const webMetaIdx = stepIndexById.get("web-metadata")!;
  const engineMetaIdx = stepIndexById.get("engine-metadata")!;
  const webBuildIdx = stepIndexById.get("web-build")!;
  const engineBuildIdx = stepIndexById.get("engine-build")!;
  const promoteIdx = stepIndexById.get("promote-tags")!;

  const qemuIdx = steps.findIndex((step) => step.uses?.startsWith("docker/setup-qemu-action@"));
  const buildxIdx = steps.findIndex((step) => step.uses?.startsWith("docker/setup-buildx-action@"));
  if (qemuIdx === -1) {
    errors.push("publish job must register QEMU with docker/setup-qemu-action");
  }
  if (buildxIdx === -1) {
    errors.push("publish job must initialize Buildx with docker/setup-buildx-action");
  }
  if (qemuIdx !== -1 && buildxIdx !== -1 && !(qemuIdx < buildxIdx)) {
    errors.push("docker/setup-qemu-action must run before docker/setup-buildx-action");
  }
  if (buildxIdx !== -1 && !(buildxIdx < webBuildIdx && buildxIdx < engineBuildIdx)) {
    errors.push("docker/setup-buildx-action must run before web-build and engine-build");
  }
  if (qemuIdx !== -1) {
    const rawQemuPlatforms = steps[qemuIdx].with.platforms;
    const qemuPlatforms = (rawQemuPlatforms ?? "all")
      .split(",")
      .map((entry) => entry.trim())
      .filter(Boolean);
    if (
      (rawQemuPlatforms !== undefined && qemuPlatforms.length === 0) ||
      !qemuPlatforms.some(
        (entry) => entry === "all" || entry === "arm64" || entry === "linux/arm64",
      )
    ) {
      errors.push("docker/setup-qemu-action must enable arm64 emulation");
    }
  }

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
  if (!releaseStep.run) {
    errors.push("release step run script must not interpolate ${{ ... }} expressions directly");
  }
  if (!releaseStep.run?.includes("owner=")) {
    errors.push("release step must write lowercase owner output to GITHUB_OUTPUT");
  }

  const expectedBuilds: Array<{
    id: string;
    idx: number;
    metaId: string;
    metaIdx: number;
    context: string;
    repoPath: string;
    ciCacheScope: string;
    releaseCacheScope: string;
  }> = [
    {
      id: "web-build",
      idx: webBuildIdx,
      metaId: "web-metadata",
      metaIdx: webMetaIdx,
      context: ".",
      repoPath: "bookward",
      ciCacheScope: "bookward",
      releaseCacheScope: "bookward-release",
    },
    {
      id: "engine-build",
      idx: engineBuildIdx,
      metaId: "engine-metadata",
      metaIdx: engineMetaIdx,
      context: "./engine",
      repoPath: "bookward-engine",
      ciCacheScope: "bookward-engine",
      releaseCacheScope: "bookward-engine-release",
    },
  ];

  for (const spec of expectedBuilds) {
    const metaStep = steps[spec.metaIdx];
    const expectedImageName = `ghcr.io/\${{ steps.release.outputs.owner }}/${spec.repoPath}`;
    if (!metaStep.uses?.startsWith("docker/metadata-action@")) {
      errors.push(`${spec.metaId} must use docker/metadata-action`);
    }
    if (metaStep.with.images !== expectedImageName) {
      errors.push(`${spec.metaId} must set images to ${expectedImageName}`);
    }
    const annotationLevels = (metaStep.env.DOCKER_METADATA_ANNOTATIONS_LEVELS ?? "")
      .split(",")
      .map((level) => level.trim())
      .filter(Boolean);
    if (
      annotationLevels.length !== 2 ||
      !annotationLevels.includes("manifest") ||
      !annotationLevels.includes("index")
    ) {
      errors.push(
        `${spec.metaId} must set env.DOCKER_METADATA_ANNOTATIONS_LEVELS to manifest,index`,
      );
    }
    const expectedTitleEntry = `org.opencontainers.image.title=${spec.repoPath}`;
    const labelLines = (metaStep.with.labels ?? "")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    if (!labelLines.includes(expectedTitleEntry)) {
      errors.push(`${spec.metaId} with.labels must include ${expectedTitleEntry}`);
    }
    const annotationLines = (metaStep.with.annotations ?? "")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    if (!annotationLines.includes(expectedTitleEntry)) {
      errors.push(`${spec.metaId} with.annotations must include ${expectedTitleEntry}`);
    }

    const step = steps[spec.idx];
    if (!step.uses?.startsWith("docker/build-push-action@")) {
      errors.push(`${spec.id} must use docker/build-push-action`);
    }
    if (step.with.context !== spec.context) {
      errors.push(`${spec.id} must set context to "${spec.context}"`);
    }
    const buildPlatforms = (step.with.platforms ?? "")
      .split(",")
      .map((platform) => platform.trim())
      .filter(Boolean);
    if (
      buildPlatforms.length !== REQUIRED_BUILD_PLATFORMS.length ||
      !REQUIRED_BUILD_PLATFORMS.every((platform) => buildPlatforms.includes(platform))
    ) {
      errors.push(`${spec.id} must set platforms to linux/amd64,linux/arm64`);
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
    const expectedLabelsExpr = `\${{ steps.${spec.metaId}.outputs.labels }}`;
    if (step.with.labels !== expectedLabelsExpr) {
      errors.push(`${spec.id} must set labels to ${expectedLabelsExpr}`);
    }
    const expectedAnnotationsExpr = `\${{ steps.${spec.metaId}.outputs.annotations }}`;
    if (step.with.annotations !== expectedAnnotationsExpr) {
      errors.push(`${spec.id} must set annotations to ${expectedAnnotationsExpr}`);
    }

    const outputs = parseCsvMap(step.with.outputs ?? "");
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

    const cacheFromEntries = (step.with["cache-from"] ?? "")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => parseCsvMap(line));
    const hasWarmCiCache = cacheFromEntries.some(
      (entry) => entry.get("type") === "gha" && entry.get("scope") === spec.ciCacheScope,
    );
    const hasReleaseCache = cacheFromEntries.some(
      (entry) => entry.get("type") === "gha" && entry.get("scope") === spec.releaseCacheScope,
    );
    if (!hasWarmCiCache || !hasReleaseCache) {
      errors.push(
        `${spec.id} cache-from must read type=gha scopes "${spec.ciCacheScope}" and "${spec.releaseCacheScope}"`,
      );
    }

    const cacheTo = parseCsvMap(step.with["cache-to"] ?? "");
    if (
      cacheTo.get("type") !== "gha" ||
      cacheTo.get("mode") !== "max" ||
      cacheTo.get("scope") !== spec.releaseCacheScope
    ) {
      errors.push(
        `${spec.id} cache-to must export type=gha,mode=max,scope=${spec.releaseCacheScope}`,
      );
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

function runReleaseRefScript(
  releaseRefScript: string,
  envVars: { REF_TYPE: string; REF_NAME: string },
): { exitCode: number; stderr: string } {
  try {
    execFileSync("bash", ["-euo", "pipefail", "-c", releaseRefScript], {
      cwd: tmpdir(),
      env: {
        ...process.env,
        REF_TYPE: envVars.REF_TYPE,
        REF_NAME: envVars.REF_NAME,
      },
      stdio: ["ignore", "pipe", "pipe"],
    });
    return { exitCode: 0, stderr: "" };
  } catch (error) {
    const execErr = error as { status?: number; stderr?: Buffer | string };
    const stderr =
      typeof execErr.stderr === "string"
        ? execErr.stderr
        : (execErr.stderr?.toString("utf8") ?? "");
    return { exitCode: execErr.status ?? 1, stderr };
  }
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

    const workflow = parsePublishWorkflow(publishSource);
    expect(workflow.permissions).toEqual({
      kind: "map",
      scopes: { contents: "read" },
    });

    const releaseRefJob = workflow.jobs.get("release-ref");
    expect(releaseRefJob?.timeoutMinutes).toBe("5");
    expect(releaseRefJob?.permissions).toBeUndefined();

    const checksJob = workflow.jobs.get("checks");
    expect(checksJob?.uses).toBe("./.github/workflows/ci.yml");
    expect(checksJob?.timeoutMinutes).toBeUndefined();
    expect(checksJob?.permissions).toEqual({
      kind: "map",
      scopes: { contents: "read" },
    });

    const publishJob = workflow.jobs.get("publish");
    expect(publishJob?.timeoutMinutes).toBe("45");
    expect(publishJob?.permissions).toEqual({
      kind: "map",
      scopes: { contents: "read", packages: "write" },
    });
    expect(publishJob?.outputs).toEqual({
      owner: "${{ steps.release.outputs.owner }}",
      web_digest: "${{ steps.web-build.outputs.digest }}",
      engine_digest: "${{ steps.engine-build.outputs.digest }}",
    });

    const attestJob = workflow.jobs.get("attest");
    expect(attestJob?.needs).toEqual(["publish"]);
    expect(attestJob?.runsOn).toBe("ubuntu-latest");
    expect(attestJob?.timeoutMinutes).toBe("10");
    expect(attestJob?.permissions).toEqual({
      kind: "map",
      scopes: { "id-token": "write", attestations: "write", packages: "read" },
    });
    expect(attestJob?.steps).toHaveLength(2);
    for (const step of attestJob?.steps ?? []) {
      expect(step.uses).toMatch(PINNED_EXTERNAL_ACTION_RE);
      expect(step.uses?.startsWith("actions/attest-build-provenance@")).toBe(true);
      expect(step.with["push-to-registry"]).toBeUndefined();
      expect(step.run).toBeUndefined();
    }

    const externalActionSteps = (publishJob?.steps ?? []).filter(
      (step) => step.uses !== undefined && !step.uses.startsWith("./"),
    );
    expect(externalActionSteps.length).toBe(8);
    for (const step of externalActionSteps) {
      expect(step.uses).toMatch(PINNED_EXTERNAL_ACTION_RE);
    }

    const steps = publishJob?.steps ?? [];
    const qemuIdx = steps.findIndex((step) => step.uses?.startsWith("docker/setup-qemu-action@"));
    const buildxIdx = steps.findIndex((step) =>
      step.uses?.startsWith("docker/setup-buildx-action@"),
    );
    const webBuildIdx = steps.findIndex((step) => step.id === "web-build");
    expect(qemuIdx).toBeGreaterThanOrEqual(0);
    expect(buildxIdx).toBeGreaterThan(qemuIdx);
    expect(webBuildIdx).toBeGreaterThan(buildxIdx);
    expect(steps[qemuIdx]?.with.platforms).toBe("arm64");

    const webMeta = steps.find((step) => step.id === "web-metadata");
    const engineMeta = steps.find((step) => step.id === "engine-metadata");
    const webBuild = steps.find((step) => step.id === "web-build");
    const engineBuild = steps.find((step) => step.id === "engine-build");
    expect(webMeta?.with.images).toBe("ghcr.io/${{ steps.release.outputs.owner }}/bookward");
    expect(engineMeta?.with.images).toBe(
      "ghcr.io/${{ steps.release.outputs.owner }}/bookward-engine",
    );
    expect(webMeta?.env.DOCKER_METADATA_ANNOTATIONS_LEVELS).toBe("manifest,index");
    expect(engineMeta?.env.DOCKER_METADATA_ANNOTATIONS_LEVELS).toBe("manifest,index");
    expect(webMeta?.with.annotations?.trim()).toBe("org.opencontainers.image.title=bookward");
    expect(engineMeta?.with.annotations?.trim()).toBe(
      "org.opencontainers.image.title=bookward-engine",
    );
    expect(webBuild?.with.platforms).toBe("linux/amd64,linux/arm64");
    expect(engineBuild?.with.platforms).toBe("linux/amd64,linux/arm64");
    expect(webBuild?.with["cache-to"]).toBe("type=gha,mode=max,scope=bookward-release");
    expect(engineBuild?.with["cache-to"]).toBe("type=gha,mode=max,scope=bookward-engine-release");
    expect(webBuild?.with.annotations).toBe("${{ steps.web-metadata.outputs.annotations }}");
    expect(engineBuild?.with.annotations).toBe("${{ steps.engine-metadata.outputs.annotations }}");
    expect(webBuild?.with.provenance).toBeUndefined();
    expect(engineBuild?.with.provenance).toBeUndefined();
  });

  it("enforces vMAJOR.MINOR.PATCH tag refs in release-ref and rejects branches or non-release tags", () => {
    const publishSource = readRepoFile("../../.github/workflows/publish.yml");
    const workflow = parsePublishWorkflow(publishSource);
    const releaseRefScript =
      workflow.jobs.get("release-ref")?.steps.find((step) => step.run !== undefined)?.run ?? "";
    expect(releaseRefScript).not.toBe("");

    for (const validTag of ["v0.0.1", "v1.2.3", "v10.20.30"]) {
      const accepted = runReleaseRefScript(releaseRefScript, {
        REF_TYPE: "tag",
        REF_NAME: validTag,
      });
      expect(accepted).toEqual({ exitCode: 0, stderr: "" });
    }

    for (const rejectedCase of [
      { REF_TYPE: "branch", REF_NAME: "main" },
      { REF_TYPE: "branch", REF_NAME: "v1.2.3" },
      { REF_TYPE: "", REF_NAME: "v1.2.3" },
      { REF_TYPE: "tag", REF_NAME: "v1.2.3-rc.1" },
      { REF_TYPE: "tag", REF_NAME: "1.2.3" },
      { REF_TYPE: "tag", REF_NAME: "v1.2" },
      { REF_TYPE: "tag", REF_NAME: "v1.2.3+build1" },
      { REF_TYPE: "tag", REF_NAME: "v1.2.3.4" },
      { REF_TYPE: "tag", REF_NAME: "latest" },
    ]) {
      const rejected = runReleaseRefScript(releaseRefScript, rejectedCase);
      expect(rejected.exitCode).not.toBe(0);
      expect(rejected.stderr).toContain("Select a vMAJOR.MINOR.PATCH tag to publish a release.");
    }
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

    const regressedMissingAnnotationLevels = publishSource.replace(
      "        env:\n          DOCKER_METADATA_ANNOTATIONS_LEVELS: manifest,index\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingAnnotationLevels)).toContain(
      "web-metadata must set env.DOCKER_METADATA_ANNOTATIONS_LEVELS to manifest,index",
    );

    const regressedManifestOnlyAnnotationLevels = publishSource.replace(
      "DOCKER_METADATA_ANNOTATIONS_LEVELS: manifest,index",
      "DOCKER_METADATA_ANNOTATIONS_LEVELS: manifest",
    );
    expect(validatePublishWorkflowPolicy(regressedManifestOnlyAnnotationLevels)).toContain(
      "web-metadata must set env.DOCKER_METADATA_ANNOTATIONS_LEVELS to manifest,index",
    );

    const regressedMissingMetaTitleAnnotation = publishSource.replace(
      "          annotations: |\n            org.opencontainers.image.title=bookward\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingMetaTitleAnnotation)).toContain(
      "web-metadata with.annotations must include org.opencontainers.image.title=bookward",
    );

    const regressedMismatchedEngineTitleAnnotation = publishSource.replace(
      "          annotations: |\n            org.opencontainers.image.title=bookward-engine",
      "          annotations: |\n            org.opencontainers.image.title=bookward",
    );
    expect(validatePublishWorkflowPolicy(regressedMismatchedEngineTitleAnnotation)).toContain(
      "engine-metadata with.annotations must include org.opencontainers.image.title=bookward-engine",
    );

    const regressedMissingBuildAnnotations = publishSource.replace(
      "          annotations: ${{ steps.web-metadata.outputs.annotations }}\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingBuildAnnotations)).toContain(
      "web-build must set annotations to ${{ steps.web-metadata.outputs.annotations }}",
    );

    const regressedCrossWiredEngineBuildAnnotations = publishSource.replace(
      "          annotations: ${{ steps.engine-metadata.outputs.annotations }}",
      "          annotations: ${{ steps.web-metadata.outputs.annotations }}",
    );
    expect(validatePublishWorkflowPolicy(regressedCrossWiredEngineBuildAnnotations)).toContain(
      "engine-build must set annotations to ${{ steps.engine-metadata.outputs.annotations }}",
    );

    const regressedScriptInterpolation = publishSource.replace(
      'web_repo="ghcr.io/${OWNER}/bookward"',
      'web_repo="ghcr.io/${{ steps.release.outputs.owner }}/bookward"',
    );
    expect(validatePublishWorkflowPolicy(regressedScriptInterpolation)).toContain(
      "promote-tags run script must not interpolate ${{ ... }} expressions directly",
    );

    const regressedReleaseRefInterpolation = publishSource.replace(
      '"$REF_NAME"',
      '"${{ github.ref_name }}"',
    );
    expect(validatePublishWorkflowPolicy(regressedReleaseRefInterpolation)).toContain(
      'release-ref step "Require a version tag for publishing" run script must not interpolate ${{ ... }} expressions directly',
    );

    const regressedMissingReleaseRefEnv = publishSource.replace(
      "          REF_TYPE: ${{ github.ref_type }}\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingReleaseRefEnv)).toContain(
      "release-ref must bind github.ref_type via env.REF_TYPE",
    );

    const regressedMissingReleaseRefTimeout = publishSource.replace(
      "    timeout-minutes: 5\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingReleaseRefTimeout)).toContain(
      "release-ref job must set a positive integer timeout-minutes up to 60",
    );

    const regressedExcessivePublishTimeout = publishSource.replace(
      "    timeout-minutes: 45",
      "    timeout-minutes: 61",
    );
    expect(validatePublishWorkflowPolicy(regressedExcessivePublishTimeout)).toContain(
      "publish job must set a positive integer timeout-minutes up to 60",
    );

    const regressedZeroPublishTimeout = publishSource.replace(
      "    timeout-minutes: 45",
      "    timeout-minutes: 0",
    );
    expect(validatePublishWorkflowPolicy(regressedZeroPublishTimeout)).toContain(
      "publish job must set a positive integer timeout-minutes up to 60",
    );

    const regressedTightPublishTimeout = publishSource.replace(
      "    timeout-minutes: 45",
      "    timeout-minutes: 30",
    );
    expect(validatePublishWorkflowPolicy(regressedTightPublishTimeout)).toContain(
      "publish job timeout-minutes must be at least 45 for multi-platform QEMU builds",
    );

    const regressedMissingQemu = publishSource.replace(
      /      - name: Set up QEMU\n        uses: docker\/setup-qemu-action@[0-9a-f]{40} # v4\n        with:\n          platforms: arm64\n\n/,
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingQemu)).toContain(
      "publish job must register QEMU with docker/setup-qemu-action",
    );

    const regressedQemuAfterBuildx = publishSource.replace(
      /      - name: Set up QEMU\n        uses: (docker\/setup-qemu-action@[0-9a-f]{40} # v4)\n        with:\n          platforms: arm64\n\n      - name: Set up Buildx\n        uses: (docker\/setup-buildx-action@[0-9a-f]{40} # v4)/,
      "      - name: Set up Buildx\n        uses: $2\n\n      - name: Set up QEMU\n        uses: $1\n        with:\n          platforms: arm64",
    );
    expect(validatePublishWorkflowPolicy(regressedQemuAfterBuildx)).toContain(
      "docker/setup-qemu-action must run before docker/setup-buildx-action",
    );

    const regressedQemuMissingArm64 = publishSource.replace(
      "          platforms: arm64",
      "          platforms: amd64",
    );
    expect(validatePublishWorkflowPolicy(regressedQemuMissingArm64)).toContain(
      "docker/setup-qemu-action must enable arm64 emulation",
    );

    const regressedWebMissingArm64 = publishSource.replace(
      "          context: .\n          platforms: linux/amd64,linux/arm64",
      "          context: .\n          platforms: linux/amd64",
    );
    expect(validatePublishWorkflowPolicy(regressedWebMissingArm64)).toContain(
      "web-build must set platforms to linux/amd64,linux/arm64",
    );

    const regressedEngineMissingPlatforms = publishSource.replace(
      "          context: ./engine\n          platforms: linux/amd64,linux/arm64",
      "          context: ./engine",
    );
    expect(validatePublishWorkflowPolicy(regressedEngineMissingPlatforms)).toContain(
      "engine-build must set platforms to linux/amd64,linux/arm64",
    );

    const regressedMissingCacheTo = publishSource.replace(
      "          cache-to: type=gha,mode=max,scope=bookward-release\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingCacheTo)).toContain(
      "web-build cache-to must export type=gha,mode=max,scope=bookward-release",
    );

    const regressedMissingCiCacheFrom = publishSource.replace(
      "            type=gha,scope=bookward\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingCiCacheFrom)).toContain(
      'web-build cache-from must read type=gha scopes "bookward" and "bookward-release"',
    );

    const rotatedShasSource = publishSource.replace(/@([0-9a-f]{40})/g, (_, sha: string) =>
      `@${[...sha].map((ch) => (ch === "a" ? "b" : "a")).join("")}`,
    );
    expect(rotatedShasSource).not.toBe(publishSource);
    expect(validatePublishWorkflowPolicy(rotatedShasSource)).toEqual([]);

    const regressedReusableCallerTimeout = publishSource.replace(
      "    uses: ./.github/workflows/ci.yml",
      "    uses: ./.github/workflows/ci.yml\n    timeout-minutes: 15",
    );
    expect(validatePublishWorkflowPolicy(regressedReusableCallerTimeout)).toContain(
      "checks reusable workflow caller job must not set timeout-minutes",
    );

    const regressedMutableActionTag = publishSource.replace(
      /actions\/checkout@[0-9a-f]{40}/,
      "actions/checkout@v7",
    );
    expect(validatePublishWorkflowPolicy(regressedMutableActionTag)).toContain(
      'external action "actions/checkout@v7" in publish must be pinned to a full 40-char commit SHA',
    );

    const regressedTopLevelPackagesWrite = publishSource.replace(
      "permissions:\n  contents: read",
      "permissions:\n  contents: read\n  packages: write",
    );
    const topLevelPermErrors = validatePublishWorkflowPolicy(regressedTopLevelPackagesWrite);
    expect(topLevelPermErrors).toContain(
      "packages: write permission must be restricted to the publish job",
    );
    expect(topLevelPermErrors).toContain("top-level permissions must be { contents: read }");
    expect(topLevelPermErrors).toContain(
      "release-ref job must have effective { contents: read } permissions",
    );

    const regressedReleaseRefPackagesWrite = publishSource.replace(
      "    timeout-minutes: 5\n    steps:",
      "    timeout-minutes: 5\n    permissions:\n      contents: read\n      packages: write\n    steps:",
    );
    const releaseRefPermErrors = validatePublishWorkflowPolicy(regressedReleaseRefPackagesWrite);
    expect(releaseRefPermErrors).toContain(
      "packages: write permission must be restricted to the publish job (found on release-ref)",
    );
    expect(releaseRefPermErrors).toContain(
      "release-ref job must have effective { contents: read } permissions",
    );

    const regressedChecksWrite = publishSource.replace(
      "    uses: ./.github/workflows/ci.yml\n    permissions:\n      contents: read",
      "    uses: ./.github/workflows/ci.yml\n    permissions:\n      contents: write",
    );
    expect(validatePublishWorkflowPolicy(regressedChecksWrite)).toContain(
      "checks job must have effective { contents: read } permissions",
    );

    const regressedPublishContentsWrite = publishSource.replace(
      "    permissions:\n      contents: read\n      packages: write",
      "    permissions:\n      contents: write\n      packages: write",
    );
    expect(validatePublishWorkflowPolicy(regressedPublishContentsWrite)).toContain(
      "publish job permissions must be { contents: read, packages: write }",
    );
  });

  it("rejects regressed attest job fixtures with missing job, broadened scopes, unpinned actions, or wrong wiring", () => {
    const publishSource = readRepoFile("../../.github/workflows/publish.yml");

    const regressedMissingAttestJob = publishSource.replace(/\n  attest:[\s\S]*$/, "\n");
    expect(validatePublishWorkflowPolicy(regressedMissingAttestJob)).toContain(
      "publish.yml must define the attest job",
    );

    const regressedMissingWebDigestOutput = publishSource.replace(
      "      web_digest: ${{ steps.web-build.outputs.digest }}\n",
      "",
    );
    expect(validatePublishWorkflowPolicy(regressedMissingWebDigestOutput)).toContain(
      "publish job outputs.web_digest must be ${{ steps.web-build.outputs.digest }}",
    );

    const regressedWrongAttestNeeds = publishSource.replace(
      "  attest:\n    name: Attest GHCR images\n    needs: publish",
      "  attest:\n    name: Attest GHCR images\n    needs: checks",
    );
    expect(validatePublishWorkflowPolicy(regressedWrongAttestNeeds)).toContain(
      "attest job must set needs: publish",
    );

    const regressedMissingAttestTimeout = publishSource.replace("    timeout-minutes: 10\n", "");
    expect(validatePublishWorkflowPolicy(regressedMissingAttestTimeout)).toContain(
      "attest job must set a positive integer timeout-minutes up to 60",
    );

    const regressedAttestPackagesWrite = publishSource.replace(
      "      id-token: write\n      attestations: write\n      packages: read",
      "      id-token: write\n      attestations: write\n      packages: write",
    );
    const attestPackagesWriteErrors = validatePublishWorkflowPolicy(regressedAttestPackagesWrite);
    expect(attestPackagesWriteErrors).toContain(
      "packages: write permission must be restricted to the publish job (found on attest)",
    );
    expect(attestPackagesWriteErrors).toContain(
      "attest job permissions must be { id-token: write, attestations: write, packages: read }",
    );

    const regressedAttestContentsWrite = publishSource.replace(
      "      id-token: write\n      attestations: write\n      packages: read",
      "      id-token: write\n      attestations: write\n      packages: read\n      contents: write",
    );
    expect(validatePublishWorkflowPolicy(regressedAttestContentsWrite)).toContain(
      "attest job permissions must be { id-token: write, attestations: write, packages: read }",
    );

    const regressedUnpinnedAttestAction = publishSource.replace(
      /actions\/attest-build-provenance@[0-9a-f]{40}/,
      "actions/attest-build-provenance@v4",
    );
    expect(validatePublishWorkflowPolicy(regressedUnpinnedAttestAction)).toContain(
      'external action "actions/attest-build-provenance@v4" in attest must be pinned to a full 40-char commit SHA',
    );

    const regressedSwappedDigest = publishSource.replace(
      "          subject-digest: ${{ needs.publish.outputs.engine_digest }}",
      "          subject-digest: ${{ needs.publish.outputs.web_digest }}",
    );
    expect(validatePublishWorkflowPolicy(regressedSwappedDigest)).toContain(
      "attest step for bookward-engine must set subject-digest to ${{ needs.publish.outputs.engine_digest }}",
    );

    const regressedWrongSubjectName = publishSource.replace(
      "          subject-name: ghcr.io/${{ needs.publish.outputs.owner }}/bookward\n",
      "          subject-name: ghcr.io/${{ github.repository_owner }}/bookward\n",
    );
    expect(validatePublishWorkflowPolicy(regressedWrongSubjectName)).toContain(
      "attest job must attest subject-name ghcr.io/${{ needs.publish.outputs.owner }}/bookward",
    );

    const regressedPushToRegistry = publishSource.replace(
      "          subject-digest: ${{ needs.publish.outputs.web_digest }}\n",
      "          subject-digest: ${{ needs.publish.outputs.web_digest }}\n          push-to-registry: true\n",
    );
    expect(validatePublishWorkflowPolicy(regressedPushToRegistry)).toContain(
      'attest step "Attest Bookward image" must leave push-to-registry unset',
    );

    const regressedAttestCheckout = publishSource.replace(
      "    steps:\n      - name: Attest Bookward image",
      "    steps:\n      - name: Check out source\n        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7\n\n      - name: Attest Bookward image",
    );
    const attestCheckoutErrors = validatePublishWorkflowPolicy(regressedAttestCheckout);
    expect(attestCheckoutErrors).toContain("attest job must not run actions/checkout");
    expect(attestCheckoutErrors).toContain(
      "attest job must define exactly 2 actions/attest-build-provenance steps",
    );

    const regressedAttestRunStep = publishSource.replace(
      "    steps:\n      - name: Attest Bookward image",
      '    steps:\n      - name: Debug\n        run: echo "${{ needs.publish.outputs.owner }}"\n\n      - name: Attest Bookward image',
    );
    const attestRunErrors = validatePublishWorkflowPolicy(regressedAttestRunStep);
    expect(attestRunErrors).toContain("attest job must not define shell run steps");
    expect(attestRunErrors).toContain(
      'attest step "Debug" run script must not interpolate ${{ ... }} expressions directly',
    );
  });
});
