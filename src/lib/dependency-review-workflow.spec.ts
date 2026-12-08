import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const EXPECTED_SCOPES = ["runtime", "development", "unknown"] as const;
const PINNED_ACTION_RE = /^actions\/dependency-review-action@[0-9a-f]{40}$/;
const PINNED_EXTERNAL_ACTION_RE =
  /^[a-z0-9-]+\/[a-z0-9._-]+(?:\/[a-z0-9._-]+)*@[0-9a-f]{40}$/;
const GHA_EXPRESSION_RE = /\$\{\{[\s\S]*?\}\}/;
const POSITIVE_INTEGER_RE = /^[1-9][0-9]*$/;
const YAML_BLOCK_SCALAR_RE = /^[|>](?:[1-9][+-]?|[+-][1-9]?)?$/;
const MAX_JOB_TIMEOUT_MINUTES = 60;
const GHSA_ID_RE =
  /^GHSA-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}$/;
const MIN_HEADROOM_SECONDS = 60;

type WithValue =
  | { kind: "scalar"; value: string }
  | { kind: "sequence" }
  | { kind: "mapping" }
  | { kind: "empty" };

interface ParsedStep {
  id?: string;
  name?: string;
  uses?: string;
  run?: string;
  withInputs: Map<string, WithValue>;
}

interface ParsedJob {
  id: string;
  name?: string;
  uses?: string;
  runsOn?: string;
  timeoutMinutes?: string;
  hasPermissions: boolean;
  permissions: Map<string, string>;
  steps: ParsedStep[];
}

interface ParsedWorkflow {
  name?: string;
  triggers: string[];
  permissions: Map<string, string>;
  permissionsScalar?: string;
  concurrency: Map<string, string>;
  jobs: Map<string, ParsedJob>;
}

function readRepoFile(pathFromRepoRoot: string): string {
  return readFileSync(
    fileURLToPath(new URL(`../../${pathFromRepoRoot}`, import.meta.url)),
    "utf8",
  );
}

function stripYamlComment(rawLine: string): string {
  let inSingle = false;
  let inDouble = false;

  for (let i = 0; i < rawLine.length; i += 1) {
    const ch = rawLine[i];
    if (ch === "'" && !inDouble) {
      if (inSingle && rawLine[i + 1] === "'") {
        i += 1;
        continue;
      }
      inSingle = !inSingle;
      continue;
    }
    if (ch === '"' && !inSingle) {
      if (inDouble && rawLine[i - 1] === "\\") {
        continue;
      }
      inDouble = !inDouble;
      continue;
    }
    if (ch === "#" && !inSingle && !inDouble) {
      if (i === 0 || /\s/.test(rawLine[i - 1] ?? "")) {
        return rawLine.slice(0, i).trimEnd();
      }
    }
  }

  return rawLine.trimEnd();
}

function parseYamlScalar(rawValue: string): string {
  const trimmed = rawValue.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function lineIndent(line: string): number {
  const match = /^(\s*)/.exec(line);
  return match ? match[1].length : 0;
}

function parseList(raw: string): string[] {
  return raw
    .split(",")
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0);
}

function parseSimpleMapping(lines: string[], baseIndent: number): Map<string, string> {
  const result = new Map<string, string>();
  for (const line of lines) {
    if (!line.trim()) continue;
    const indent = lineIndent(line);
    if (indent !== baseIndent) continue;
    const kv = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line.trim());
    if (kv && kv[2]) {
      result.set(kv[1], parseYamlScalar(kv[2]));
    }
  }
  return result;
}

function parseWithBlock(lines: string[], withIndent: number): Map<string, WithValue> {
  const inputs = new Map<string, WithValue>();
  let entryIndent: number | null = null;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line.trim()) continue;
    const indent = lineIndent(line);
    if (indent <= withIndent) break;
    if (entryIndent === null) {
      entryIndent = indent;
    }
    if (indent !== entryIndent) continue;

    const kv = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line.trim());
    if (!kv) continue;
    const key = kv[1];
    const rawVal = kv[2].trim();

    if (rawVal.startsWith("[")) {
      inputs.set(key, { kind: "sequence" });
      continue;
    }
    if (rawVal.startsWith("{")) {
      inputs.set(key, { kind: "mapping" });
      continue;
    }
    if (rawVal.length > 0 && !YAML_BLOCK_SCALAR_RE.test(rawVal)) {
      inputs.set(key, { kind: "scalar", value: parseYamlScalar(rawVal) });
      continue;
    }

    const childLines: string[] = [];
    for (let j = i + 1; j < lines.length; j += 1) {
      const child = lines[j];
      if (!child.trim()) continue;
      if (lineIndent(child) <= entryIndent) break;
      childLines.push(child);
    }

    if (childLines.length === 0) {
      inputs.set(key, { kind: "empty" });
    } else if (YAML_BLOCK_SCALAR_RE.test(rawVal)) {
      const joined = childLines
        .map((child) => child.trim())
        .join(rawVal.startsWith("|") ? "\n" : " ")
        .trim();
      inputs.set(key, { kind: "scalar", value: joined });
    } else if (childLines[0].trim().startsWith("-")) {
      inputs.set(key, { kind: "sequence" });
    } else {
      inputs.set(key, { kind: "mapping" });
    }
  }

  return inputs;
}

function parseSteps(lines: string[], stepsIndent: number): ParsedStep[] {
  const steps: ParsedStep[] = [];
  let itemDashIndent: number | null = null;
  const stepBlocks: string[][] = [];
  let currentBlock: string[] | null = null;

  for (const line of lines) {
    if (!line.trim()) continue;
    const indent = lineIndent(line);
    if (indent < stepsIndent) break;
    const dashMatch = /^(\s*)-\s*(.*)$/.exec(line);
    if (dashMatch && (itemDashIndent === null || dashMatch[1].length === itemDashIndent)) {
      itemDashIndent = dashMatch[1].length;
      currentBlock = [];
      stepBlocks.push(currentBlock);
      const rest = dashMatch[2].trim();
      if (rest) {
        currentBlock.push(`${" ".repeat(itemDashIndent + 2)}${rest}`);
      }
      continue;
    }
    if (currentBlock) {
      currentBlock.push(line);
    }
  }

  for (const block of stepBlocks) {
    const step: ParsedStep = { withInputs: new Map() };
    if (block.length === 0) {
      steps.push(step);
      continue;
    }
    const propIndent = lineIndent(block[0]);
    for (let i = 0; i < block.length; i += 1) {
      const line = block[i];
      if (lineIndent(line) !== propIndent) continue;
      const kv = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line.trim());
      if (!kv) continue;
      const [, key, rawVal] = kv;
      if (key === "id" && rawVal) step.id = parseYamlScalar(rawVal);
      else if (key === "name" && rawVal) step.name = parseYamlScalar(rawVal);
      else if (key === "uses") step.uses = parseYamlScalar(rawVal);
      else if (key === "run") {
        const trimmedVal = rawVal.trim();
        if (YAML_BLOCK_SCALAR_RE.test(trimmedVal)) {
          const bodyLines: string[] = [];
          let blockIndent: number | null = null;
          let j = i + 1;
          for (; j < block.length; j += 1) {
            const child = block[j];
            if (!child.trim()) {
              bodyLines.push("");
              continue;
            }
            const childIndent = lineIndent(child);
            if (blockIndent === null) {
              if (childIndent <= propIndent) break;
              blockIndent = childIndent;
            } else if (childIndent < blockIndent) {
              break;
            }
            bodyLines.push(child.slice(blockIndent));
          }
          step.run = bodyLines.join("\n").trim();
          i = j - 1;
        } else {
          step.run = parseYamlScalar(rawVal);
        }
      } else if (key === "with") {
        step.withInputs = parseWithBlock(block.slice(i + 1), propIndent);
      }
    }
    steps.push(step);
  }

  return steps;
}

function parseJob(jobId: string, lines: string[], jobIndent: number): ParsedJob {
  const job: ParsedJob = {
    id: jobId,
    hasPermissions: false,
    permissions: new Map(),
    steps: [],
  };
  let propIndent: number | null = null;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line.trim()) continue;
    const indent = lineIndent(line);
    if (indent <= jobIndent) break;
    if (propIndent === null) propIndent = indent;
    if (indent !== propIndent) continue;

    const kv = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line.trim());
    if (!kv) continue;
    const [, key, rawVal] = kv;
    if (key === "name" && rawVal) job.name = parseYamlScalar(rawVal);
    else if (key === "uses") job.uses = parseYamlScalar(rawVal);
    else if (key === "runs-on" && rawVal) job.runsOn = parseYamlScalar(rawVal);
    else if (key === "timeout-minutes" && rawVal) job.timeoutMinutes = parseYamlScalar(rawVal);
    else if (key === "permissions") {
      job.hasPermissions = true;
      if (rawVal) {
        job.permissions.set("__scalar__", parseYamlScalar(rawVal));
      } else {
        const subLines: string[] = [];
        for (let j = i + 1; j < lines.length; j += 1) {
          if (lines[j].trim() && lineIndent(lines[j]) <= propIndent) break;
          subLines.push(lines[j]);
        }
        const subIndent = subLines.find((l) => l.trim());
        if (subIndent) {
          job.permissions = parseSimpleMapping(subLines, lineIndent(subIndent));
        }
      }
    } else if (key === "steps") {
      const subLines: string[] = [];
      for (let j = i + 1; j < lines.length; j += 1) {
        if (lines[j].trim() && lineIndent(lines[j]) < propIndent) break;
        if (lines[j].trim() && lineIndent(lines[j]) === propIndent && !lines[j].trim().startsWith("-")) {
          break;
        }
        subLines.push(lines[j]);
      }
      job.steps = parseSteps(subLines, propIndent);
    }
  }

  return job;
}

function cleanYamlLines(source: string): string[] {
  const rawLines = source.split(/\r?\n/);
  const cleaned: string[] = [];
  let blockScalarParentIndent: number | null = null;

  for (const rawLine of rawLines) {
    if (blockScalarParentIndent !== null) {
      if (!rawLine.trim()) {
        cleaned.push(rawLine);
        continue;
      }
      if (lineIndent(rawLine) > blockScalarParentIndent) {
        cleaned.push(rawLine);
        continue;
      }
      blockScalarParentIndent = null;
    }

    const line = stripYamlComment(rawLine);
    cleaned.push(line);

    const kv = /^(?:-\s*)?[A-Za-z0-9_-]+:\s*(.*)$/.exec(line.trim());
    if (kv && YAML_BLOCK_SCALAR_RE.test(kv[1].trim())) {
      blockScalarParentIndent = lineIndent(line);
    }
  }

  return cleaned;
}

function parseWorkflow(source: string): ParsedWorkflow {
  const cleanedLines = cleanYamlLines(source);
  const sections = new Map<string, { scalar: string; lines: string[] }>();
  let currentKey: string | null = null;

  for (const line of cleanedLines) {
    if (!line.trim()) continue;
    if (lineIndent(line) === 0) {
      const topMatch = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line);
      if (topMatch) {
        currentKey = topMatch[1];
        sections.set(currentKey, { scalar: topMatch[2].trim(), lines: [] });
        continue;
      }
    }
    if (currentKey) {
      sections.get(currentKey)?.lines.push(line);
    }
  }

  const workflow: ParsedWorkflow = {
    triggers: [],
    permissions: new Map(),
    concurrency: new Map(),
    jobs: new Map(),
  };

  const nameSection = sections.get("name");
  if (nameSection?.scalar) {
    workflow.name = parseYamlScalar(nameSection.scalar);
  }

  const onSection = sections.get("on");
  if (onSection) {
    if (onSection.scalar) {
      const scalar = onSection.scalar;
      if (scalar.startsWith("[") && scalar.endsWith("]")) {
        workflow.triggers = parseList(scalar.slice(1, -1)).map(parseYamlScalar);
      } else {
        workflow.triggers = [parseYamlScalar(scalar)];
      }
    } else {
      const firstNonEmpty = onSection.lines.find((line) => line.trim());
      if (firstNonEmpty) {
        const triggerIndent = lineIndent(firstNonEmpty);
        for (const line of onSection.lines) {
          if (lineIndent(line) !== triggerIndent) continue;
          const seqMatch = /^-\s+(.+)$/.exec(line.trim());
          if (seqMatch) {
            workflow.triggers.push(parseYamlScalar(seqMatch[1]));
            continue;
          }
          const keyMatch = /^([A-Za-z0-9_-]+):/.exec(line.trim());
          if (keyMatch) {
            workflow.triggers.push(keyMatch[1]);
          }
        }
      }
    }
  }

  const permSection = sections.get("permissions");
  if (permSection) {
    if (permSection.scalar) {
      workflow.permissionsScalar = parseYamlScalar(permSection.scalar);
    } else {
      const firstLine = permSection.lines.find((line) => line.trim());
      if (firstLine) {
        workflow.permissions = parseSimpleMapping(permSection.lines, lineIndent(firstLine));
      }
    }
  }

  const concurrencySection = sections.get("concurrency");
  if (concurrencySection) {
    const firstLine = concurrencySection.lines.find((line) => line.trim());
    if (firstLine) {
      workflow.concurrency = parseSimpleMapping(concurrencySection.lines, lineIndent(firstLine));
    }
  }

  const jobsSection = sections.get("jobs");
  if (jobsSection) {
    const firstLine = jobsSection.lines.find((line) => line.trim());
    if (firstLine) {
      const jobIndent = lineIndent(firstLine);
      let activeJobId: string | null = null;
      let activeJobLines: string[] = [];

      for (const line of jobsSection.lines) {
        if (line.trim() && lineIndent(line) === jobIndent) {
          const jobMatch = /^([A-Za-z0-9_-]+):\s*$/.exec(line.trim());
          if (jobMatch) {
            if (activeJobId) {
              workflow.jobs.set(activeJobId, parseJob(activeJobId, activeJobLines, jobIndent));
            }
            activeJobId = jobMatch[1];
            activeJobLines = [];
            continue;
          }
        }
        if (activeJobId) {
          activeJobLines.push(line);
        }
      }

      if (activeJobId) {
        workflow.jobs.set(activeJobId, parseJob(activeJobId, activeJobLines, jobIndent));
      }
    }
  }

  return workflow;
}

function cancelsOnPullRequest(cancelExpr: string | undefined): boolean {
  if (!cancelExpr) return false;
  if (cancelExpr === "true") return true;
  const exprMatch = /^\$\{\{\s*(.*?)\s*\}\}$/.exec(cancelExpr);
  if (!exprMatch) return false;
  const inner = exprMatch[1];
  if (/^github\.event_name\s*==\s*['"]pull_request['"]$/.test(inner)) {
    return true;
  }
  return false;
}

function validateDependencyReviewWorkflow(source: string): string[] {
  const errors: string[] = [];
  const workflow = parseWorkflow(source);

  if (!workflow.triggers.includes("pull_request")) {
    errors.push("workflow must trigger on pull_request");
  }
  if (workflow.triggers.includes("pull_request_target")) {
    errors.push("workflow must not use privileged pull_request_target trigger");
  }

  if (
    workflow.permissionsScalar ||
    workflow.permissions.size !== 1 ||
    workflow.permissions.get("contents") !== "read"
  ) {
    errors.push("top-level permissions must be strictly { contents: read }");
  }

  const group = workflow.concurrency.get("group");
  if (!group || !group.includes("${{ github.ref }}")) {
    errors.push("concurrency.group must isolate runs by ${{ github.ref }}");
  }
  if (!cancelsOnPullRequest(workflow.concurrency.get("cancel-in-progress"))) {
    errors.push("concurrency.cancel-in-progress must cancel superseded pull request runs");
  }

  for (const [jobId, jobEntry] of workflow.jobs.entries()) {
    if (jobEntry.hasPermissions) {
      const onlyContentsRead =
        jobEntry.permissions.size === 1 && jobEntry.permissions.get("contents") === "read";
      if (!onlyContentsRead) {
        errors.push(`${jobId} job must not escalate permissions beyond contents: read`);
      }
    }

    if (jobEntry.uses !== undefined) {
      errors.push(
        `${jobId} job must run steps directly rather than calling a reusable workflow`,
      );
    }

    const rawTimeout = jobEntry.timeoutMinutes ?? "";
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
    }

    if (jobEntry.uses === undefined && jobEntry.steps.length === 0) {
      errors.push(`${jobId} job must define at least one step`);
    }

    jobEntry.steps.forEach((step, idx) => {
      const stepLabel = step.id ?? step.name ?? `#${idx + 1}`;
      if (step.uses !== undefined && !step.uses.startsWith("./")) {
        if (
          jobId === "dependency-review" &&
          step.uses.startsWith("actions/dependency-review-action")
        ) {
          if (!PINNED_ACTION_RE.test(step.uses)) {
            errors.push(
              "actions/dependency-review-action must be pinned to a full 40-char commit SHA",
            );
          }
        } else if (!PINNED_EXTERNAL_ACTION_RE.test(step.uses)) {
          errors.push(
            `external action "${step.uses}" in ${jobId} step "${stepLabel}" must be pinned to a full 40-char commit SHA`,
          );
        }
      }

      if (step.run !== undefined) {
        if (!step.run.trim()) {
          errors.push(`${jobId} step "${stepLabel}" run script must not be empty`);
        } else if (GHA_EXPRESSION_RE.test(step.run)) {
          errors.push(
            `${jobId} step "${stepLabel}" run script must not interpolate \${{ ... }} expressions directly`,
          );
        }
      }
    });
  }

  const job = workflow.jobs.get("dependency-review");
  if (!job) {
    errors.push('jobs must define "dependency-review" to preserve the check name');
    return errors;
  }

  if (job.name && job.name !== "dependency-review") {
    errors.push('dependency-review job must not override its check name with a different "name"');
  }

  const timeoutMinutes = Number(job.timeoutMinutes);

  if (job.steps.some((step) => step.uses?.startsWith("actions/checkout@"))) {
    errors.push("dependency-review job should remain checkout-free");
  }

  const reviewSteps = job.steps.filter((step) =>
    step.uses?.startsWith("actions/dependency-review-action"),
  );
  if (reviewSteps.length !== 1) {
    errors.push("dependency-review job must have exactly one actions/dependency-review-action step");
    return errors;
  }

  const reviewStep = reviewSteps[0];

  for (const [inputKey, inputVal] of reviewStep.withInputs.entries()) {
    if (inputVal.kind !== "scalar") {
      errors.push(
        `with.${inputKey} must be a YAML scalar string (GitHub Actions rejects ${inputVal.kind} values)`,
      );
    }
  }

  const severity = reviewStep.withInputs.get("fail-on-severity");
  if (severity?.kind !== "scalar" || severity.value !== "high") {
    errors.push('with.fail-on-severity must be "high"');
  }

  const scopesInput = reviewStep.withInputs.get("fail-on-scopes");
  if (!scopesInput) {
    errors.push("with.fail-on-scopes must be configured");
  } else if (scopesInput.kind === "scalar") {
    const scopes = parseList(scopesInput.value);
    const uniqueScopes = new Set(scopes);
    if (scopes.length !== uniqueScopes.size) {
      errors.push("with.fail-on-scopes must not contain duplicate scopes");
    }
    for (const scope of scopes) {
      if (!(EXPECTED_SCOPES as readonly string[]).includes(scope)) {
        errors.push(`with.fail-on-scopes contains unsupported scope "${scope}"`);
      }
    }
    for (const requiredScope of EXPECTED_SCOPES) {
      if (!uniqueScopes.has(requiredScope)) {
        errors.push(`with.fail-on-scopes must include "${requiredScope}"`);
      }
    }
  }

  const retryWarnings = reviewStep.withInputs.get("retry-on-snapshot-warnings");
  if (retryWarnings?.kind !== "scalar" || retryWarnings.value !== "true") {
    errors.push("with.retry-on-snapshot-warnings must be true");
  }

  const retryTimeoutInput = reviewStep.withInputs.get("retry-on-snapshot-warnings-timeout");
  if (!retryTimeoutInput || retryTimeoutInput.kind !== "scalar") {
    errors.push("with.retry-on-snapshot-warnings-timeout must be configured as an integer scalar");
  } else {
    const retryTimeoutSeconds = Number(retryTimeoutInput.value);
    if (!Number.isInteger(retryTimeoutSeconds) || retryTimeoutSeconds <= 0) {
      errors.push("with.retry-on-snapshot-warnings-timeout must be a positive integer");
    } else if (Number.isInteger(timeoutMinutes) && timeoutMinutes > 0) {
      const jobTimeoutSeconds = timeoutMinutes * 60;
      if (jobTimeoutSeconds - retryTimeoutSeconds < MIN_HEADROOM_SECONDS) {
        errors.push(
          `job timeout-minutes (${timeoutMinutes}m = ${jobTimeoutSeconds}s) must leave at least ${MIN_HEADROOM_SECONDS}s headroom above retry-on-snapshot-warnings-timeout (${retryTimeoutSeconds}s)`,
        );
      }
    }
  }

  const allowGhsas = reviewStep.withInputs.get("allow-ghsas");
  if (allowGhsas?.kind === "scalar") {
    const ghsas = parseList(allowGhsas.value);
    if (ghsas.length === 0 || ghsas.some((id) => !GHSA_ID_RE.test(id))) {
      errors.push("with.allow-ghsas must be a comma-separated list of valid GHSA IDs");
    }
  }

  return errors;
}

describe("dependency-review workflow guardrails", () => {
  it("enforces read-only permissions, PR concurrency cancellation, bounded timeout headroom, all scopes, and snapshot retries", () => {
    const source = readRepoFile(".github/workflows/dependency-review.yml");
    expect(validateDependencyReviewWorkflow(source)).toEqual([]);

    const workflow = parseWorkflow(source);
    expect(workflow.triggers).toEqual(["pull_request"]);
    expect(Object.fromEntries(workflow.permissions)).toEqual({ contents: "read" });
    expect(workflow.concurrency.get("cancel-in-progress")).toBe("true");

    const depReviewGroup = workflow.concurrency.get("group");
    expect(depReviewGroup).toBe("dependency-review-${{ github.ref }}");

    // Ensure concurrency group does not collide with CI, CodeQL, or Publish workflows.
    for (const otherWorkflowPath of [
      ".github/workflows/ci.yml",
      ".github/workflows/codeql.yml",
      ".github/workflows/publish.yml",
    ]) {
      const otherWorkflow = parseWorkflow(readRepoFile(otherWorkflowPath));
      const otherGroup = otherWorkflow.concurrency.get("group");
      expect(otherGroup, `${otherWorkflowPath} should define concurrency.group`).toBeDefined();
      expect(depReviewGroup).not.toBe(otherGroup);
    }

    const job = workflow.jobs.get("dependency-review");
    expect(job).toBeDefined();
    expect(Number(job?.timeoutMinutes)).toBe(5);

    const step = job?.steps[0];
    expect(step?.uses).toMatch(PINNED_ACTION_RE);
    expect(step?.withInputs.get("fail-on-severity")).toEqual({ kind: "scalar", value: "high" });
    expect(step?.withInputs.get("fail-on-scopes")).toEqual({
      kind: "scalar",
      value: "runtime, development, unknown",
    });
    expect(step?.withInputs.get("retry-on-snapshot-warnings")).toEqual({
      kind: "scalar",
      value: "true",
    });
    expect(step?.withInputs.get("retry-on-snapshot-warnings-timeout")).toEqual({
      kind: "scalar",
      value: "120",
    });
  });

  it("rejects YAML sequence scopes, missing scopes, disabled retries, tight timeouts, and broadened permissions", () => {
    const validSource = readRepoFile(".github/workflows/dependency-review.yml");

    const flowSequenceScopes = validSource.replace(
      "fail-on-scopes: runtime, development, unknown",
      "fail-on-scopes: [runtime, development, unknown]",
    );
    expect(validateDependencyReviewWorkflow(flowSequenceScopes)).toContain(
      "with.fail-on-scopes must be a YAML scalar string (GitHub Actions rejects sequence values)",
    );

    const blockSequenceScopes = validSource.replace(
      "fail-on-scopes: runtime, development, unknown",
      "fail-on-scopes:\n            - runtime\n            - development\n            - unknown",
    );
    expect(validateDependencyReviewWorkflow(blockSequenceScopes)).toContain(
      "with.fail-on-scopes must be a YAML scalar string (GitHub Actions rejects sequence values)",
    );

    const runtimeOnlyScopes = validSource.replace(
      "fail-on-scopes: runtime, development, unknown",
      "fail-on-scopes: runtime",
    );
    expect(validateDependencyReviewWorkflow(runtimeOnlyScopes)).toEqual([
      'with.fail-on-scopes must include "development"',
      'with.fail-on-scopes must include "unknown"',
    ]);

    const typoScope = validSource.replace(
      "fail-on-scopes: runtime, development, unknown",
      "fail-on-scopes: runtime, dev, unknown",
    );
    expect(validateDependencyReviewWorkflow(typoScope)).toEqual([
      'with.fail-on-scopes contains unsupported scope "dev"',
      'with.fail-on-scopes must include "development"',
    ]);

    const disabledRetries = validSource.replace(
      "retry-on-snapshot-warnings: true",
      "retry-on-snapshot-warnings: false",
    );
    expect(validateDependencyReviewWorkflow(disabledRetries)).toEqual([
      "with.retry-on-snapshot-warnings must be true",
    ]);

    const noHeadroomTimeout = validSource.replace("timeout-minutes: 5", "timeout-minutes: 2");
    expect(validateDependencyReviewWorkflow(noHeadroomTimeout)).toEqual([
      "job timeout-minutes (2m = 120s) must leave at least 60s headroom above retry-on-snapshot-warnings-timeout (120s)",
    ]);

    const disabledCancel = validSource.replace(
      "cancel-in-progress: true",
      "cancel-in-progress: false",
    );
    expect(validateDependencyReviewWorkflow(disabledCancel)).toEqual([
      "concurrency.cancel-in-progress must cancel superseded pull request runs",
    ]);

    const writePermissions = validSource.replace("contents: read", "contents: write");
    expect(validateDependencyReviewWorkflow(writePermissions)).toEqual([
      "top-level permissions must be strictly { contents: read }",
    ]);

    const rotatedHex = validSource.includes(`@${"a".repeat(40)}`)
      ? "b".repeat(40)
      : "a".repeat(40);
    const rotatedSha = validSource.replace(
      /actions\/dependency-review-action@[0-9a-f]{40}/,
      `actions/dependency-review-action@${rotatedHex}`,
    );
    expect(rotatedSha).not.toBe(validSource);
    expect(validateDependencyReviewWorkflow(rotatedSha)).toEqual([]);

    const mutableTag = validSource.replace(
      /actions\/dependency-review-action@[0-9a-f]{40}/,
      "actions/dependency-review-action@v5",
    );
    expect(mutableTag).not.toBe(validSource);
    expect(validateDependencyReviewWorkflow(mutableTag)).toEqual([
      "actions/dependency-review-action must be pinned to a full 40-char commit SHA",
    ]);

    const truncatedSha = validSource.replace(
      /actions\/dependency-review-action@[0-9a-f]{40}/,
      `actions/dependency-review-action@${rotatedHex.slice(0, 12)}`,
    );
    expect(truncatedSha).not.toBe(validSource);
    expect(validateDependencyReviewWorkflow(truncatedSha)).toEqual([
      "actions/dependency-review-action must be pinned to a full 40-char commit SHA",
    ]);

    const uppercaseSha = validSource.replace(
      /actions\/dependency-review-action@[0-9a-f]{40}/,
      `actions/dependency-review-action@${rotatedHex.toUpperCase()}`,
    );
    expect(uppercaseSha).not.toBe(validSource);
    expect(validateDependencyReviewWorkflow(uppercaseSha)).toEqual([
      "actions/dependency-review-action must be pinned to a full 40-char commit SHA",
    ]);
  });

  it("audits all jobs and steps for permissions, reusable uses, bounded timeouts, SHA pinning, and multiline run injection", () => {
    const validSource = readRepoFile(".github/workflows/dependency-review.yml");

    // Local ./ actions and boundary 60-minute timeout remain allowed.
    const withLocalAction = `${validSource.replace("timeout-minutes: 5", "timeout-minutes: 60")}      - name: Local helper\n        uses: ./.github/actions/local-helper\n`;
    expect(validateDependencyReviewWorkflow(withLocalAction)).toEqual([]);

    // Reject over-60-minute timeout on dependency-review job.
    const overLimitTimeout = validSource.replace("timeout-minutes: 5", "timeout-minutes: 61");
    expect(validateDependencyReviewWorkflow(overLimitTimeout)).toContain(
      "dependency-review job must set a positive integer timeout-minutes up to 60",
    );

    // Reject unpinned additional action step in dependency-review job.
    const unpinnedExtraStep = `${validSource}      - id: extra-action\n        uses: actions/setup-node@v7\n`;
    expect(validateDependencyReviewWorkflow(unpinnedExtraStep)).toEqual([
      'external action "actions/setup-node@v7" in dependency-review step "extra-action" must be pinned to a full 40-char commit SHA',
    ]);

    // Reject extra jobs that violate permissions, timeout, reusable uses, SHA pinning, or run script injection.
    const extraJobEscalated = `${validSource}\n  extra:\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n    permissions:\n      contents: write\n    steps:\n      - name: Safe step\n        run: echo ok\n`;
    expect(validateDependencyReviewWorkflow(extraJobEscalated)).toEqual([
      "extra job must not escalate permissions beyond contents: read",
    ]);

    const extraJobReusable = `${validSource}\n  extra:\n    uses: org/repo/.github/workflows/reusable.yml@main\n    timeout-minutes: 5\n`;
    expect(validateDependencyReviewWorkflow(extraJobReusable)).toEqual([
      "extra job must run steps directly rather than calling a reusable workflow",
    ]);

    const extraJobBadTimeout = `${validSource}\n  extra:\n    runs-on: ubuntu-latest\n    timeout-minutes: 61\n    steps:\n      - name: Safe step\n        run: echo ok\n`;
    expect(validateDependencyReviewWorkflow(extraJobBadTimeout)).toEqual([
      "extra job must set a positive integer timeout-minutes up to 60",
    ]);

    const extraJobUnpinned = `${validSource}\n  extra:\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n    steps:\n      - name: Unpinned extra\n        uses: github/codeql-action/init@v4\n`;
    expect(validateDependencyReviewWorkflow(extraJobUnpinned)).toEqual([
      'external action "github/codeql-action/init@v4" in extra step "Unpinned extra" must be pinned to a full 40-char commit SHA',
    ]);

    // Reject single-line and multiline run scripts with ${{ ... }} across block chomping indicators.
    for (const indicator of ["|", "|-", "|+", ">", ">-"]) {
      const multilineInjection = `${validSource}      - id: unsafe-script\n        run: ${indicator}\n          echo "starting"\n          echo "\${{ github.event.pull_request.title }}"\n`;
      expect(validateDependencyReviewWorkflow(multilineInjection)).toEqual([
        'dependency-review step "unsafe-script" run script must not interpolate ${{ ... }} expressions directly',
      ]);
    }

    const commentLineInjection = `${validSource}\n  extra:\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n    steps:\n      - name: Comment injection\n        run: |\n          # \${{ github.head_ref }}\n          echo ok\n`;
    expect(validateDependencyReviewWorkflow(commentLineInjection)).toEqual([
      'extra step "Comment injection" run script must not interpolate ${{ ... }} expressions directly',
    ]);
  });
});
