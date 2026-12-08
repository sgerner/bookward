import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

export interface WorkflowStep {
  name?: string;
  id?: string;
  uses?: string;
  with: Record<string, string>;
  env: Record<string, string>;
  run?: string;
}

export type ParsedPermissions =
  | { kind: "scalar"; value: string }
  | { kind: "map"; scopes: Record<string, string> };

export interface WorkflowJob {
  name?: string;
  uses?: string;
  needs?: string[];
  runsOn?: string;
  timeoutMinutes?: string;
  permissions?: ParsedPermissions;
  outputs?: Record<string, string>;
  steps: WorkflowStep[];
  rawBody: string;
}

export interface UnquoteYamlScalarOptions {
  rejectUnquotedLeadingAt?: boolean;
}

const DEFAULT_WORKFLOWS_DIR = fileURLToPath(new URL("../../.github/workflows", import.meta.url));

export function isWorkflowFilename(fileName: string): boolean {
  const lower = fileName.toLowerCase();
  return lower.endsWith(".yml") || lower.endsWith(".yaml");
}

export function readWorkflowFiles(workflowsDirPath = DEFAULT_WORKFLOWS_DIR): Map<string, string> {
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

export function stripYamlInlineComment(input: string): string {
  let quote: '"' | "'" | null = null;
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i];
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
        if (input[i + 1] === "'") {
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
    if (ch === "#" && (i === 0 || /\s/.test(input[i - 1]))) {
      return input.slice(0, i).trim();
    }
  }
  return input.trim();
}

function decodeDoubleQuotedYamlScalar(content: string): string {
  return content.replace(/\\([nrt"\\])/g, (_, escaped: string) => {
    switch (escaped) {
      case "n":
        return "\n";
      case "r":
        return "\r";
      case "t":
        return "\t";
      case '"':
        return '"';
      case "\\":
        return "\\";
      default:
        return `\\${escaped}`;
    }
  });
}

export function unquoteYamlScalar(raw: string, options?: UnquoteYamlScalarOptions): string {
  const cleaned = stripYamlInlineComment(raw);
  if (cleaned.length >= 2 && cleaned.startsWith('"') && cleaned.endsWith('"')) {
    return decodeDoubleQuotedYamlScalar(cleaned.slice(1, -1));
  }
  if (cleaned.length >= 2 && cleaned.startsWith("'") && cleaned.endsWith("'")) {
    return cleaned.slice(1, -1).replace(/''/g, "'");
  }
  if (options?.rejectUnquotedLeadingAt && cleaned.startsWith("@")) {
    throw new Error(`Unquoted leading '@' is invalid YAML scalar syntax: ${cleaned}`);
  }
  return cleaned;
}

export function parsePermissionsBlock(
  lines: string[],
  startIndex: number,
  parentIndent: number,
  rawScalar: string,
): [ParsedPermissions, number] {
  const scalar = unquoteYamlScalar(rawScalar);
  if (scalar.length > 0) {
    if (scalar === "{}") {
      return [{ kind: "map", scopes: {} }, startIndex - 1];
    }
    if (scalar.startsWith("{") && scalar.endsWith("}")) {
      const scopes: Record<string, string> = {};
      for (const entry of scalar.slice(1, -1).split(",")) {
        const trimmed = entry.trim();
        if (!trimmed) continue;
        const colonIdx = trimmed.indexOf(":");
        if (colonIdx === -1) continue;
        const key = trimmed.slice(0, colonIdx).trim();
        const val = unquoteYamlScalar(trimmed.slice(colonIdx + 1));
        if (key) scopes[key] = val;
      }
      return [{ kind: "map", scopes }, startIndex - 1];
    }
    return [{ kind: "scalar", value: scalar }, startIndex - 1];
  }

  const scopes: Record<string, string> = {};
  let idx = startIndex;
  while (idx < lines.length) {
    const candidate = lines[idx];
    const trimmed = stripYamlInlineComment(candidate);
    if (!trimmed) {
      idx += 1;
      continue;
    }
    const indent = /^(\s*)/.exec(candidate)?.[1].length ?? 0;
    if (indent <= parentIndent) {
      break;
    }
    const colonIdx = trimmed.indexOf(":");
    if (colonIdx !== -1) {
      const key = trimmed.slice(0, colonIdx).trim();
      const val = unquoteYamlScalar(trimmed.slice(colonIdx + 1));
      if (key) scopes[key] = val;
    }
    idx += 1;
  }
  return [{ kind: "map", scopes }, idx - 1];
}

export function parseWorkflowJobs(workflowSource: string): Map<string, string> {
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

export function parseJobSteps(jobBody: string): WorkflowStep[] {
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

function parseStringSequenceBlock(
  lines: string[],
  startIndex: number,
  parentIndent: number,
  rawScalar: string,
): [string[], number] {
  const scalar = unquoteYamlScalar(rawScalar);
  if (scalar.length > 0) {
    if (scalar === "[]") {
      return [[], startIndex - 1];
    }
    if (scalar.startsWith("[") && scalar.endsWith("]")) {
      const items = scalar
        .slice(1, -1)
        .split(",")
        .map((entry) => unquoteYamlScalar(entry))
        .filter(Boolean);
      return [items, startIndex - 1];
    }
    return [[scalar], startIndex - 1];
  }

  const items: string[] = [];
  let idx = startIndex;
  while (idx < lines.length) {
    const candidate = lines[idx];
    const trimmed = stripYamlInlineComment(candidate);
    if (!trimmed) {
      idx += 1;
      continue;
    }
    const indent = /^(\s*)/.exec(candidate)?.[1].length ?? 0;
    if (indent <= parentIndent) {
      break;
    }
    const itemMatch = /^-\s+(.*)$/.exec(trimmed);
    if (itemMatch) {
      const item = unquoteYamlScalar(itemMatch[1]);
      if (item) items.push(item);
    }
    idx += 1;
  }
  return [items, idx - 1];
}

function parseKeyValueMapBlock(
  lines: string[],
  startIndex: number,
  parentIndent: number,
  rawScalar: string,
): [Record<string, string>, number] {
  const scalar = unquoteYamlScalar(rawScalar);
  if (scalar.length > 0) {
    if (scalar === "{}") {
      return [{}, startIndex - 1];
    }
    if (scalar.startsWith("{") && scalar.endsWith("}")) {
      const entries: Record<string, string> = {};
      for (const entry of scalar.slice(1, -1).split(",")) {
        const trimmed = entry.trim();
        if (!trimmed) continue;
        const colonIdx = trimmed.indexOf(":");
        if (colonIdx === -1) continue;
        const key = trimmed.slice(0, colonIdx).trim();
        const val = unquoteYamlScalar(trimmed.slice(colonIdx + 1));
        if (key) entries[key] = val;
      }
      return [entries, startIndex - 1];
    }
    return [{}, startIndex - 1];
  }

  const entries: Record<string, string> = {};
  let idx = startIndex;
  while (idx < lines.length) {
    const candidate = lines[idx];
    const trimmed = stripYamlInlineComment(candidate);
    if (!trimmed) {
      idx += 1;
      continue;
    }
    const indent = /^(\s*)/.exec(candidate)?.[1].length ?? 0;
    if (indent <= parentIndent) {
      break;
    }
    const colonIdx = trimmed.indexOf(":");
    if (colonIdx !== -1) {
      const key = trimmed.slice(0, colonIdx).trim();
      const val = unquoteYamlScalar(trimmed.slice(colonIdx + 1));
      if (key) entries[key] = val;
    }
    idx += 1;
  }
  return [entries, idx - 1];
}

export function parseJobConfig(jobBody: string): WorkflowJob {
  const lines = jobBody.split(/\r?\n/);
  const job: WorkflowJob = {
    steps: parseJobSteps(jobBody),
    rawBody: jobBody,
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
    } else if (key === "needs") {
      const [needs, nextIdx] = parseStringSequenceBlock(lines, i + 1, 4, rawVal);
      job.needs = needs;
      i = nextIdx;
    } else if (key === "runs-on") {
      job.runsOn = unquoteYamlScalar(rawVal);
    } else if (key === "timeout-minutes") {
      job.timeoutMinutes = unquoteYamlScalar(rawVal);
    } else if (key === "permissions") {
      const [perms, nextIdx] = parsePermissionsBlock(lines, i + 1, 4, rawVal);
      job.permissions = perms;
      i = nextIdx;
    } else if (key === "outputs") {
      const [outputs, nextIdx] = parseKeyValueMapBlock(lines, i + 1, 4, rawVal);
      job.outputs = outputs;
      i = nextIdx;
    }
  }

  return job;
}

export function parseWorkflow(workflowSource: string): Map<string, WorkflowJob> {
  const jobs = new Map<string, WorkflowJob>();
  for (const [jobId, jobBody] of parseWorkflowJobs(workflowSource).entries()) {
    jobs.set(jobId, parseJobConfig(jobBody));
  }
  return jobs;
}
