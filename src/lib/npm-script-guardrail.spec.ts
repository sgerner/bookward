import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

interface LockfilePackageEntry {
  name?: string;
  version?: string;
  resolved?: string;
  optional?: boolean;
  os?: string[];
  cpu?: string[];
  libc?: string[];
  inBundle?: boolean;
  link?: boolean;
  hasInstallScript?: boolean;
  scripts?: Record<string, string>;
  dependencies?: Record<string, string>;
  devDependencies?: Record<string, string>;
  optionalDependencies?: Record<string, string>;
  peerDependencies?: Record<string, string>;
  peerDependenciesMeta?: Record<string, { optional?: boolean }>;
}

interface Semver {
  major: number;
  minor: number;
  patch: number;
  prerelease: (number | string)[];
}

interface SemverComparator {
  op: "=" | ">" | ">=" | "<" | "<=";
  target: Semver;
}

interface PackageLockfile {
  packages?: Record<string, LockfilePackageEntry>;
}

interface DockerfileStage {
  name: string;
  lines: string[];
}

const EXACT_SEMVER_RE =
  /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;
const PACKAGE_NAME_RE = /^(?:@[a-z0-9-~][a-z0-9-._~]*\/)?[a-z0-9-~][a-z0-9-._~]*$/;

function readRepoFile(relativePathFromLib: string): string {
  return readFileSync(fileURLToPath(new URL(relativePathFromLib, import.meta.url)), "utf8");
}

function parseNpmrc(source: string): Map<string, string> {
  const entries = new Map<string, string>();
  for (const rawLine of source.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#") || line.startsWith(";")) continue;
    const eqIndex = line.indexOf("=");
    if (eqIndex === -1) continue;
    const key = line.slice(0, eqIndex).trim();
    const value = line.slice(eqIndex + 1).trim();
    entries.set(key, value);
  }
  return entries;
}

function parseAllowScriptsKey(
  rawKey: string,
): { name: string; versions: Set<string> | null } | null {
  const key = rawKey.trim();
  if (!key || key !== rawKey || /^\d+$/.test(key) || key.startsWith("npm:")) {
    return null;
  }

  const specSeparator = key.startsWith("@") ? key.indexOf("@", 1) : key.indexOf("@");
  if (specSeparator === -1) {
    return PACKAGE_NAME_RE.test(key) ? { name: key, versions: null } : null;
  }

  const name = key.slice(0, specSeparator);
  const rawVersionSpec = key.slice(specSeparator + 1).trim();
  if (!PACKAGE_NAME_RE.test(name) || !rawVersionSpec) {
    return null;
  }

  if (rawVersionSpec === "*") {
    return { name, versions: null };
  }

  const parts = rawVersionSpec.split("||").map((part) => part.trim());
  if (parts.length === 0 || parts.some((part) => !EXACT_SEMVER_RE.test(part))) {
    return null;
  }

  return { name, versions: new Set(parts) };
}

function validateAllowScriptsPolicy(allowScripts: unknown): string[] {
  if (!allowScripts || typeof allowScripts !== "object" || Array.isArray(allowScripts)) {
    return ["package.json allowScripts must be a plain object mapping package specs to booleans"];
  }

  const errors: string[] = [];
  for (const [key, value] of Object.entries(allowScripts as Record<string, unknown>)) {
    if (typeof value !== "boolean") {
      errors.push(`allowScripts["${key}"] must be a boolean, got ${typeof value}`);
    }
    if (!parseAllowScriptsKey(key)) {
      errors.push(
        `allowScripts["${key}"] must be a bare package name or exact version pin(s) per npm RFC 868`,
      );
    }
  }
  return errors;
}

function parsePrereleaseIdentifiers(raw: string | undefined): (number | string)[] {
  if (!raw) return [];
  return raw.split(".").map((part) => (/^(?:0|[1-9]\d*)$/.test(part) ? Number(part) : part));
}

function parseSemver(raw: string, allowLoosePrefix = false): Semver | null {
  const trimmed = raw.trim();
  const normalized = allowLoosePrefix ? trimmed.replace(/^[=v]+/, "") : trimmed;
  const match = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$/.exec(
    normalized,
  );
  if (!match) return null;
  return {
    major: Number(match[1]),
    minor: Number(match[2]),
    patch: Number(match[3]),
    prerelease: parsePrereleaseIdentifiers(match[4]),
  };
}

function formatSemver(v: Semver): string {
  const base = `${v.major}.${v.minor}.${v.patch}`;
  return v.prerelease.length > 0 ? `${base}-${v.prerelease.join(".")}` : base;
}

function compareSemver(a: Semver, b: Semver): number {
  if (a.major !== b.major) return a.major - b.major;
  if (a.minor !== b.minor) return a.minor - b.minor;
  if (a.patch !== b.patch) return a.patch - b.patch;
  if (a.prerelease.length === 0 && b.prerelease.length === 0) return 0;
  if (a.prerelease.length === 0) return 1;
  if (b.prerelease.length === 0) return -1;

  const limit = Math.min(a.prerelease.length, b.prerelease.length);
  for (let i = 0; i < limit; i++) {
    const idA = a.prerelease[i];
    const idB = b.prerelease[i];
    if (idA === idB) continue;
    const numA = typeof idA === "number";
    const numB = typeof idB === "number";
    if (numA && numB) return idA - idB;
    if (numA) return -1;
    if (numB) return 1;
    return idA < idB ? -1 : 1;
  }
  return a.prerelease.length - b.prerelease.length;
}

function zeroPrereleaseFloor(major: number, minor: number, patch: number): Semver {
  return { major, minor, patch, prerelease: [0] };
}

function parsePartialVersion(raw: string): {
  major: number | null;
  minor: number | null;
  patch: number | null;
  prerelease: (number | string)[];
} | null {
  const cleaned = raw.trim().replace(/^[=v]+/, "");
  if (!cleaned || cleaned === "*" || cleaned === "x" || cleaned === "X") {
    return { major: null, minor: null, patch: null, prerelease: [] };
  }
  const match =
    /^(\d+|x|X|\*)(?:\.(\d+|x|X|\*)(?:\.(\d+|x|X|\*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?)?)?$/.exec(
      cleaned,
    );
  if (!match) return null;
  const toPart = (val: string | undefined): number | null =>
    val === undefined || val === "*" || val === "x" || val === "X" ? null : Number(val);
  const major = toPart(match[1]);
  const minor = major === null ? null : toPart(match[2]);
  const patch = minor === null ? null : toPart(match[3]);
  return {
    major,
    minor,
    patch,
    prerelease: patch !== null ? parsePrereleaseIdentifiers(match[4]) : [],
  };
}

function expandTokenComparators(token: string): SemverComparator[] | null {
  if (!token || token === "*" || token === "x" || token === "X") {
    return [];
  }

  if (token.startsWith("~")) {
    const p = parsePartialVersion(token.slice(1));
    if (!p) return null;
    if (p.major === null) return [];
    if (p.minor === null) {
      return [
        { op: ">=", target: { major: p.major, minor: 0, patch: 0, prerelease: [] } },
        { op: "<", target: zeroPrereleaseFloor(p.major + 1, 0, 0) },
      ];
    }
    return [
      {
        op: ">=",
        target: {
          major: p.major,
          minor: p.minor,
          patch: p.patch ?? 0,
          prerelease: p.prerelease,
        },
      },
      { op: "<", target: zeroPrereleaseFloor(p.major, p.minor + 1, 0) },
    ];
  }

  if (token.startsWith("^")) {
    const p = parsePartialVersion(token.slice(1));
    if (!p) return null;
    if (p.major === null) return [];
    const lower: Semver = {
      major: p.major,
      minor: p.minor ?? 0,
      patch: p.patch ?? 0,
      prerelease: p.prerelease,
    };
    let upper: Semver;
    if (p.major > 0 || p.minor === null) {
      upper = zeroPrereleaseFloor(p.major + 1, 0, 0);
    } else if (p.minor > 0 || p.patch === null) {
      upper = zeroPrereleaseFloor(0, p.minor + 1, 0);
    } else {
      upper = zeroPrereleaseFloor(0, 0, p.patch + 1);
    }
    return [
      { op: ">=", target: lower },
      { op: "<", target: upper },
    ];
  }

  const opMatch = /^(>=|<=|>|<|=)?(.*)$/.exec(token);
  if (!opMatch) return null;
  const op = (opMatch[1] ?? "") as "" | "=" | ">" | ">=" | "<" | "<=";
  const p = parsePartialVersion(opMatch[2]);
  if (!p) return null;

  if (p.major === null) {
    if (op === "<" || op === ">") return [{ op: "<", target: zeroPrereleaseFloor(0, 0, 0) }];
    return [];
  }

  if (p.minor === null) {
    if (op === "" || op === "=") {
      return [
        { op: ">=", target: { major: p.major, minor: 0, patch: 0, prerelease: [] } },
        { op: "<", target: zeroPrereleaseFloor(p.major + 1, 0, 0) },
      ];
    }
    if (op === ">=") {
      return [{ op: ">=", target: { major: p.major, minor: 0, patch: 0, prerelease: [] } }];
    }
    if (op === ">") {
      return [{ op: ">=", target: { major: p.major + 1, minor: 0, patch: 0, prerelease: [] } }];
    }
    if (op === "<") {
      return [{ op: "<", target: zeroPrereleaseFloor(p.major, 0, 0) }];
    }
    return [{ op: "<", target: zeroPrereleaseFloor(p.major + 1, 0, 0) }];
  }

  if (p.patch === null) {
    if (op === "" || op === "=") {
      return [
        { op: ">=", target: { major: p.major, minor: p.minor, patch: 0, prerelease: [] } },
        { op: "<", target: zeroPrereleaseFloor(p.major, p.minor + 1, 0) },
      ];
    }
    if (op === ">=") {
      return [{ op: ">=", target: { major: p.major, minor: p.minor, patch: 0, prerelease: [] } }];
    }
    if (op === ">") {
      return [
        { op: ">=", target: { major: p.major, minor: p.minor + 1, patch: 0, prerelease: [] } },
      ];
    }
    if (op === "<") {
      return [{ op: "<", target: zeroPrereleaseFloor(p.major, p.minor, 0) }];
    }
    return [{ op: "<", target: zeroPrereleaseFloor(p.major, p.minor + 1, 0) }];
  }

  const exactTarget: Semver = {
    major: p.major,
    minor: p.minor,
    patch: p.patch,
    prerelease: p.prerelease,
  };
  return [{ op: op === "" ? "=" : op, target: exactTarget }];
}

function expandHyphenRange(leftRaw: string, rightRaw: string): string | null {
  const left = parsePartialVersion(leftRaw);
  const right = parsePartialVersion(rightRaw);
  if (!left || !right) return null;

  const lowerPart =
    left.major === null
      ? "*"
      : `>=${left.major}.${left.minor ?? 0}.${left.patch ?? 0}${
          left.prerelease.length > 0 ? `-${left.prerelease.join(".")}` : ""
        }`;

  let upperPart: string;
  if (right.major === null) {
    upperPart = "*";
  } else if (right.minor === null) {
    upperPart = `<${right.major + 1}.0.0-0`;
  } else if (right.patch === null) {
    upperPart = `<${right.major}.${right.minor + 1}.0-0`;
  } else {
    upperPart = `<=${right.major}.${right.minor}.${right.patch}${
      right.prerelease.length > 0 ? `-${right.prerelease.join(".")}` : ""
    }`;
  }

  return `${lowerPart} ${upperPart}`.trim();
}

function satisfiesComparatorSet(version: Semver, rawSet: string): boolean {
  let InvalidHyphen = false;
  const hyphenExpanded = rawSet.replace(/(\S+)\s+-\s+(\S+)/g, (_, left: string, right: string) => {
    const expanded = expandHyphenRange(left, right);
    if (expanded === null) {
      InvalidHyphen = true;
      return "";
    }
    return expanded;
  });
  if (InvalidHyphen) return false;

  const normalized = hyphenExpanded.replace(/([~^]|>=|<=|>|<|=)\s+/g, "$1").trim();
  const tokens = normalized ? normalized.split(/\s+/) : [];
  const comparators: SemverComparator[] = [];

  for (const token of tokens) {
    const expanded = expandTokenComparators(token);
    if (!expanded) return false;
    comparators.push(...expanded);
  }

  for (const comp of comparators) {
    const cmp = compareSemver(version, comp.target);
    if (comp.op === "=" && cmp !== 0) return false;
    if (comp.op === ">" && cmp <= 0) return false;
    if (comp.op === ">=" && cmp < 0) return false;
    if (comp.op === "<" && cmp >= 0) return false;
    if (comp.op === "<=" && cmp > 0) return false;
  }

  if (version.prerelease.length > 0) {
    const allowsPre = comparators.some(
      (comp) =>
        comp.target.prerelease.length > 0 &&
        !(comp.target.prerelease.length === 1 && comp.target.prerelease[0] === 0 && comp.op === "<") &&
        comp.target.major === version.major &&
        comp.target.minor === version.minor &&
        comp.target.patch === version.patch,
    );
    if (!allowsPre) return false;
  }

  return true;
}

function semverSatisfiesRange(version: Semver, rawRange: string): boolean {
  const trimmed = rawRange.trim();
  if (
    /^(?:npm:|file:|link:|git\+|git:|github:|https?:|workspace:)/i.test(trimmed) ||
    trimmed.startsWith("$")
  ) {
    return false;
  }
  const branches = trimmed.split("||");
  return branches.some((branch) => satisfiesComparatorSet(version, branch.trim()));
}

function parseOverrideSelectorPackageName(rawSelector: string): string | null {
  const key = rawSelector.trim();
  if (!key || key !== rawSelector) return null;
  const specSeparator = key.startsWith("@") ? key.indexOf("@", 1) : key.indexOf("@");
  const name = specSeparator === -1 ? key : key.slice(0, specSeparator);
  return PACKAGE_NAME_RE.test(name) ? name : null;
}

function parseLowerBoundOverrideSpec(rawSpec: unknown): Semver | null {
  if (typeof rawSpec !== "string") return null;
  const match = /^>=\s*(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)$/.exec(
    rawSpec.trim(),
  );
  if (!match) return null;
  return parseSemver(match[1]);
}

function validateNpmOverridesPolicy(overrides: unknown, lockfile: PackageLockfile): string[] {
  if (overrides === undefined) return [];
  if (!overrides || typeof overrides !== "object" || Array.isArray(overrides)) {
    return ["package.json overrides must be omitted or a non-empty plain object"];
  }

  const topEntries = Object.entries(overrides as Record<string, unknown>);
  if (topEntries.length === 0) {
    return ["package.json overrides is empty and should be removed"];
  }

  const errors: string[] = [];
  const installedEntries = Object.entries(lockfile.packages ?? {}).filter(
    ([pkgPath, entry]) =>
      pkgPath !== "" &&
      !entry.link &&
      !entry.inBundle &&
      !(entry.optional && !matchesCurrentLinuxPlatform(entry)),
  );

  const resolveEntryIdentity = (
    pkgPath: string,
    entry: LockfilePackageEntry,
  ): { name: string; version: string | null } => {
    const trusted = parseTrustedRegistryIdentity(entry.resolved);
    return {
      name: trusted?.name ?? entry.name ?? packageNameFromLockPath(pkgPath),
      version: trusted?.version ?? entry.version ?? null,
    };
  };

  const visitObject = (
    obj: Record<string, unknown>,
    parentName: string | null,
    keyPrefix: string,
  ): void => {
    for (const [rawKey, value] of Object.entries(obj)) {
      const displayPath = keyPrefix ? `${keyPrefix}.${rawKey}` : rawKey;
      let targetName: string | null;
      let scopeParent: string | null = parentName;

      if (rawKey === ".") {
        if (!parentName) {
          errors.push(`overrides["${displayPath}"] cannot use "." at the top level`);
          continue;
        }
        targetName = parentName;
        scopeParent = null;
      } else {
        targetName = parseOverrideSelectorPackageName(rawKey);
        if (!targetName) {
          errors.push(`overrides["${displayPath}"] has an invalid package selector`);
          continue;
        }
      }

      if (value && typeof value === "object" && !Array.isArray(value)) {
        const nested = value as Record<string, unknown>;
        if (Object.keys(nested).length === 0) {
          errors.push(`overrides["${displayPath}"] is empty and should be removed`);
          continue;
        }
        visitObject(nested, targetName, displayPath);
        continue;
      }

      const patchedVersion = parseLowerBoundOverrideSpec(value);
      if (!patchedVersion) {
        errors.push(
          `overrides["${displayPath}"] must use a lower-bound ">=X.Y.Z" range instead of an exact or upper-bounded pin, got ${JSON.stringify(value)}`,
        );
        continue;
      }

      const formattedMin = formatSemver(patchedVersion);
      const matchingTargets = installedEntries.filter(([pkgPath, entry]) => {
        const identity = resolveEntryIdentity(pkgPath, entry);
        return identity.name === targetName;
      });

      if (matchingTargets.length === 0) {
        errors.push(
          `overrides["${displayPath}"] targets "${targetName}", which is not installed in package-lock.json`,
        );
        continue;
      }

      for (const [pkgPath, entry] of matchingTargets) {
        const identity = resolveEntryIdentity(pkgPath, entry);
        const parsedLocked = identity.version ? parseSemver(identity.version, true) : null;
        if (!parsedLocked || compareSemver(parsedLocked, patchedVersion) < 0) {
          errors.push(
            `overrides["${displayPath}"] requires ${targetName}>=${formattedMin}, but ${pkgPath} resolves ${identity.version ?? "unknown"}`,
          );
        }
      }

      const blockingConsumers: string[] = [];
      for (const [consumerPath, consumerEntry] of installedEntries) {
        const consumerIdentity = resolveEntryIdentity(consumerPath, consumerEntry);
        if (consumerIdentity.name === targetName) continue;
        if (
          scopeParent !== null &&
          consumerIdentity.name !== scopeParent &&
          !consumerPath.includes(`node_modules/${scopeParent}/`)
        ) {
          continue;
        }

        const declaredRanges: string[] = [];
        if (consumerEntry.dependencies?.[targetName]) {
          declaredRanges.push(consumerEntry.dependencies[targetName]);
        }
        if (consumerEntry.optionalDependencies?.[targetName]) {
          declaredRanges.push(consumerEntry.optionalDependencies[targetName]);
        }
        if (
          consumerEntry.peerDependencies?.[targetName] &&
          consumerEntry.peerDependenciesMeta?.[targetName]?.optional !== true
        ) {
          declaredRanges.push(consumerEntry.peerDependencies[targetName]);
        }

        for (const declaredRange of declaredRanges) {
          if (!semverSatisfiesRange(patchedVersion, declaredRange)) {
            blockingConsumers.push(`${consumerPath} (${targetName}@${declaredRange})`);
          }
        }
      }

      if (blockingConsumers.length === 0) {
        errors.push(
          `overrides["${displayPath}"] (${targetName}>=${formattedMin}) is stale or unused: no installed consumer blocks ${formattedMin}`,
        );
      }
    }
  };

  visitObject(overrides as Record<string, unknown>, null, "");
  return errors;
}

function matchesPlatformList(list: string[] | undefined, target: string): boolean {
  if (!Array.isArray(list) || list.length === 0) return true;
  if (list.includes(`!${target}`)) return false;
  const positives = list.filter((entry) => !entry.startsWith("!"));
  return positives.length === 0 || positives.includes(target) || positives.includes("any");
}

const TARGET_LINUX_CPUS = ["x64", "arm64"] as const;

function matchesCurrentLinuxPlatform(entry: LockfilePackageEntry): boolean {
  return (
    matchesPlatformList(entry.os, "linux") &&
    TARGET_LINUX_CPUS.some((cpu) => matchesPlatformList(entry.cpu, cpu)) &&
    matchesPlatformList(entry.libc, "glibc")
  );
}

function parseTrustedRegistryIdentity(
  resolved: string | undefined,
): { name: string; version: string } | null {
  if (typeof resolved !== "string" || !/^https?:\/\//.test(resolved)) return null;
  let pathname: string;
  try {
    pathname = decodeURIComponent(new URL(resolved).pathname);
  } catch {
    return null;
  }
  const sepIndex = pathname.indexOf("/-/");
  if (sepIndex <= 1) return null;

  const prefixSegments = pathname.slice(1, sepIndex).split("/").filter(Boolean);
  if (prefixSegments.length === 0) return null;

  const shortName = prefixSegments[prefixSegments.length - 1];
  const maybeScope = prefixSegments.length >= 2 ? prefixSegments[prefixSegments.length - 2] : null;
  const name = maybeScope?.startsWith("@") ? `${maybeScope}/${shortName}` : shortName;

  const tarball = pathname.slice(sepIndex + 3);
  if (!tarball.endsWith(".tgz") || tarball.includes("/")) return null;
  const stem = tarball.slice(0, -4);
  const versionPrefix = `${shortName}-`;
  if (!stem.startsWith(versionPrefix)) return null;

  const version = stem.slice(versionPrefix.length);
  return version ? { name, version } : null;
}

function isRegistryTarball(resolved: string | undefined): boolean {
  return parseTrustedRegistryIdentity(resolved) !== null;
}

function packageNameFromLockPath(pkgPath: string): string {
  const marker = "node_modules/";
  const index = pkgPath.lastIndexOf(marker);
  return index === -1 ? pkgPath : pkgPath.slice(index + marker.length);
}

function hasInstallLifecycleScript(entry: LockfilePackageEntry): boolean {
  if (entry.hasInstallScript === true) return true;
  const scripts = entry.scripts;
  if (!scripts) return false;
  if (scripts.preinstall || scripts.install || scripts.postinstall) return true;
  if (scripts.prepare && entry.resolved && !isRegistryTarball(entry.resolved)) return true;
  return false;
}

function resolveAllowScriptsVerdict(
  entry: LockfilePackageEntry,
  pkgPath: string,
  allowScripts: Record<string, boolean>,
): boolean | null {
  const trusted = parseTrustedRegistryIdentity(entry.resolved);
  // Only registry packages with verifiable tarball identity (or omitted resolved URL) can match registry specs.
  if (entry.resolved && !trusted) {
    return null;
  }

  const name = trusted?.name ?? entry.name ?? packageNameFromLockPath(pkgPath);
  const version = trusted?.version ?? (entry.resolved ? null : (entry.version ?? null));

  let anyAllow = false;
  let anyDeny = false;

  for (const [key, decision] of Object.entries(allowScripts)) {
    const parsed = parseAllowScriptsKey(key);
    if (!parsed || parsed.name !== name) continue;

    if (parsed.versions === null) {
      if (decision === false) anyDeny = true;
      else if (decision === true) anyAllow = true;
      continue;
    }

    if (!version) {
      if (decision === false) anyDeny = true;
      continue;
    }

    if (parsed.versions.has(version)) {
      if (decision === false) anyDeny = true;
      else if (decision === true) anyAllow = true;
    }
  }

  if (anyDeny) return false;
  if (anyAllow) return true;
  return null;
}

function findUnreviewedLinuxInstallScripts(
  lockfile: PackageLockfile,
  allowScripts: Record<string, boolean>,
): string[] {
  const unreviewed: string[] = [];

  for (const [pkgPath, entry] of Object.entries(lockfile.packages ?? {})) {
    if (pkgPath === "" || entry.link || entry.inBundle) continue;
    if (entry.optional && !matchesCurrentLinuxPlatform(entry)) continue;
    if (!hasInstallLifecycleScript(entry)) continue;

    const verdict = resolveAllowScriptsVerdict(entry, pkgPath, allowScripts);
    if (verdict === true || verdict === false) continue;

    const trusted = parseTrustedRegistryIdentity(entry.resolved);
    const name = trusted?.name ?? entry.name ?? packageNameFromLockPath(pkgPath);
    const version = trusted?.version ?? entry.version ?? "unknown";
    unreviewed.push(`${pkgPath} (${name}@${version})`);
  }

  return unreviewed;
}

function findStaleAllowScriptsEntries(
  lockfile: PackageLockfile,
  allowScripts: Record<string, boolean>,
): string[] {
  const stale: string[] = [];
  const entries = Object.entries(lockfile.packages ?? {}).filter(
    ([pkgPath, entry]) => pkgPath !== "" && !entry.link && !entry.inBundle,
  );

  for (const key of Object.keys(allowScripts)) {
    const parsed = parseAllowScriptsKey(key);
    if (!parsed) continue;
    const matched = entries.some(([pkgPath, entry]) => {
      const trusted = parseTrustedRegistryIdentity(entry.resolved);
      const name = trusted?.name ?? entry.name ?? packageNameFromLockPath(pkgPath);
      const version = trusted?.version ?? entry.version ?? null;
      if (name !== parsed.name) return false;
      return parsed.versions === null || (version !== null && parsed.versions.has(version));
    });
    if (!matched) {
      stale.push(key);
    }
  }

  return stale;
}

function parseDockerfileStages(source: string): DockerfileStage[] {
  const normalized = source.replace(/\\\r?\n/g, " ");
  const stages: DockerfileStage[] = [];
  let current: DockerfileStage | null = null;

  for (const rawLine of normalized.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const fromMatch = /^FROM\s+\S+(?:\s+AS\s+([A-Za-z0-9._-]+))?/i.exec(line);
    if (fromMatch) {
      current = { name: fromMatch[1] ?? `stage-${stages.length}`, lines: [] };
      stages.push(current);
      continue;
    }
    current?.lines.push(line);
  }

  return stages;
}

const NPM_INSTALL_SUBCOMMANDS = new Set([
  "ci",
  "install",
  "i",
  "add",
  "install-clean",
  "ic",
  "install-test",
  "it",
  "cit",
]);

const NPM_VALUE_FLAGS = new Set([
  "--prefix",
  "-C",
  "--cache",
  "--userconfig",
  "--globalconfig",
  "--loglevel",
  "--registry",
  "--workspace",
  "-w",
]);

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

function stripInlineCommentOutsideQuotes(input: string): string {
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
      return input.slice(0, i).trimEnd();
    }
  }
  return input.trim();
}

function unquoteYamlFlowScalar(raw: string): string {
  const withoutComment = stripInlineCommentOutsideQuotes(raw);
  if (withoutComment.length >= 2 && withoutComment.startsWith('"') && withoutComment.endsWith('"')) {
    return withoutComment
      .slice(1, -1)
      .replace(/\\n/g, "\n")
      .replace(/\\r/g, "\r")
      .replace(/\\t/g, "\t")
      .replace(/\\"/g, '"')
      .replace(/\\\\/g, "\\");
  }
  if (withoutComment.length >= 2 && withoutComment.startsWith("'") && withoutComment.endsWith("'")) {
    return withoutComment.slice(1, -1).replace(/''/g, "'");
  }
  return withoutComment;
}

function splitShellSegments(line: string): string[] {
  const segments: string[] = [];
  let current = "";
  let quote: '"' | "'" | null = null;

  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (quote === '"') {
      current += ch;
      if (ch === "\\" && i + 1 < line.length) {
        current += line[i + 1];
        i += 1;
      } else if (ch === '"') {
        quote = null;
      }
      continue;
    }
    if (quote === "'") {
      current += ch;
      if (ch === "'") {
        quote = null;
      }
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      current += ch;
      continue;
    }
    if ((ch === "&" && line[i + 1] === "&") || (ch === "|" && line[i + 1] === "|")) {
      segments.push(current);
      current = "";
      i += 1;
      continue;
    }
    if (ch === ";" || ch === "|") {
      segments.push(current);
      current = "";
      continue;
    }
    current += ch;
  }

  segments.push(current);
  return segments;
}

function tokenizeShellWords(segment: string): string[] {
  const tokens: string[] = [];
  let current = "";
  let quote: '"' | "'" | null = null;
  let hasTokenChars = false;

  for (let i = 0; i < segment.length; i += 1) {
    const ch = segment[i];
    if (quote === '"') {
      if (ch === "\\" && i + 1 < segment.length) {
        current += segment[i + 1];
        i += 1;
      } else if (ch === '"') {
        quote = null;
      } else {
        current += ch;
      }
      hasTokenChars = true;
      continue;
    }
    if (quote === "'") {
      if (ch === "'") {
        quote = null;
      } else {
        current += ch;
      }
      hasTokenChars = true;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      hasTokenChars = true;
      continue;
    }
    if (/\s/.test(ch)) {
      if (hasTokenChars) {
        tokens.push(current);
        current = "";
        hasTokenChars = false;
      }
      continue;
    }
    current += ch;
    hasTokenChars = true;
  }

  if (hasTokenChars) {
    tokens.push(current);
  }
  return tokens;
}

function isEnvAssignmentToken(token: string): boolean {
  const eqIndex = token.indexOf("=");
  if (eqIndex <= 0) return false;
  return /^[A-Za-z_][A-Za-z0-9_]*$/.test(token.slice(0, eqIndex));
}

function findNpmSubcommand(args: string[]): string | null {
  for (let i = 0; i < args.length; i += 1) {
    const token = args[i];
    if (NPM_VALUE_FLAGS.has(token)) {
      i += 1;
      continue;
    }
    if (token.startsWith("-")) {
      continue;
    }
    return token;
  }
  return null;
}

function extractNpmInstallCommands(source: string): string[] {
  const commands: string[] = [];
  const normalizedLines = source.replace(/\\\r?\n/g, " ").split(/\r?\n/);
  const candidateLines: string[] = [];

  for (const rawLine of normalizedLines) {
    const trimmed = rawLine.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;

    const withoutListDash = trimmed.startsWith("-") ? trimmed.slice(1).trimStart() : trimmed;
    if (/^run:\s*/i.test(withoutListDash)) {
      const rhs = withoutListDash.slice(withoutListDash.indexOf(":") + 1).trim();
      if (!rhs || /^[|>][-+]?(?:\s+#.*)?$/.test(rhs)) {
        continue;
      }
      for (const unfoldedLine of unquoteYamlFlowScalar(rhs).split(/\r?\n/)) {
        const cleanUnfolded = stripInlineCommentOutsideQuotes(unfoldedLine.trim());
        if (cleanUnfolded) candidateLines.push(cleanUnfolded);
      }
      continue;
    }

    const withoutDockerfileRun = /^RUN\s+/i.test(trimmed) ? trimmed.slice(4).trim() : trimmed;
    const withoutComment = stripInlineCommentOutsideQuotes(withoutDockerfileRun);
    if (withoutComment) {
      candidateLines.push(withoutComment);
    }
  }

  for (const line of candidateLines) {
    for (const rawSegment of splitShellSegments(line)) {
      let cleaned = rawSegment.trim();
      while (cleaned.startsWith("(") && cleaned.endsWith(")")) {
        cleaned = cleaned.slice(1, -1).trim();
      }
      if (
        cleaned.length >= 2 &&
        ((cleaned.startsWith('"') && cleaned.endsWith('"')) ||
          (cleaned.startsWith("'") && cleaned.endsWith("'")))
      ) {
        const inner = unquoteYamlFlowScalar(cleaned);
        if (inner !== cleaned) {
          commands.push(...extractNpmInstallCommands(inner));
          continue;
        }
      }

      const tokens = tokenizeShellWords(cleaned);
      let index = 0;
      while (
        index < tokens.length &&
        (isEnvAssignmentToken(tokens[index]) ||
          tokens[index] === "env" ||
          tokens[index] === "command")
      ) {
        index += 1;
      }
      const executable = tokens[index];
      if (!executable || (executable !== "npm" && !executable.endsWith("/npm"))) {
        continue;
      }
      const npmArgs = tokens.slice(index + 1);
      const subcommand = findNpmSubcommand(npmArgs);
      if (subcommand && NPM_INSTALL_SUBCOMMANDS.has(subcommand)) {
        commands.push(["npm", ...npmArgs].join(" "));
      }
    }
  }

  return commands;
}

function findUnguardedWorkflowNpmCommands(workflows: ReadonlyMap<string, string>): string[] {
  const violations: string[] = [];
  for (const [workflowName, workflowSource] of workflows) {
    for (const command of extractNpmInstallCommands(workflowSource)) {
      if (!hasStrictIgnoreScriptsFlag(command)) {
        violations.push(`${workflowName}: ${command}`);
      }
    }
  }
  return violations;
}

function hasStrictIgnoreScriptsFlag(command: string): boolean {
  const tokens = command.split(/\s+/);
  const hasIgnoreScripts = tokens.includes("--ignore-scripts") || tokens.includes("--ignore-scripts=true");
  const disablesIgnoreScripts = tokens.some(
    (token) =>
      token === "--ignore-scripts=false" ||
      token === "--no-ignore-scripts" ||
      token === "--foreground-scripts" ||
      token.startsWith("--allow-scripts"),
  );
  return hasIgnoreScripts && !disablesIgnoreScripts;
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

describe("npm install-script policy guardrails", () => {
  it("enforces engine-strict, ignore-scripts, and strict-allow-scripts in .npmrc", () => {
    const npmrc = parseNpmrc(readRepoFile("../../.npmrc"));
    expect(npmrc.get("engine-strict")).toBe("true");
    expect(npmrc.get("ignore-scripts")).toBe("true");
    expect(npmrc.get("strict-allow-scripts")).toBe("true");

    const dockerignore = readRepoFile("../../.dockerignore")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith("#"));
    expect(dockerignore).not.toContain(".npmrc");
    expect(dockerignore).not.toContain(".*");
  });

  it("enforces an RFC 868 boolean allowScripts map and zero stale or exact overrides in package.json", () => {
    const pkg = JSON.parse(readRepoFile("../../package.json")) as {
      allowScripts?: unknown;
      overrides?: unknown;
    };
    const lockfile = JSON.parse(readRepoFile("../../package-lock.json")) as PackageLockfile;

    expect(validateAllowScriptsPolicy(pkg.allowScripts)).toEqual([]);
    expect(validateNpmOverridesPolicy(pkg.overrides, lockfile)).toEqual([]);
    expect(pkg.overrides).toBeUndefined();

    const cookieVersion = lockfile.packages?.["node_modules/cookie"]?.version;
    expect(cookieVersion).toBeDefined();
    const parsedCookie = parseSemver(cookieVersion!);
    expect(parsedCookie).not.toBeNull();
    expect(compareSemver(parsedCookie!, parseSemver("2.0.2")!)).toBeGreaterThanOrEqual(0);

    const allowScripts = pkg.allowScripts as Record<string, boolean>;
    expect(findStaleAllowScriptsEntries(lockfile, allowScripts)).toEqual([]);
    expect(findUnreviewedLinuxInstallScripts(lockfile, allowScripts)).toEqual([]);
  });

  it("copies .npmrc and passes --ignore-scripts in every Dockerfile npm ci stage", () => {
    const stages = parseDockerfileStages(readRepoFile("../../Dockerfile"));
    const stageNames = stages.map((stage) => stage.name);
    expect(stageNames).toContain("build");
    expect(stageNames).toContain("runtime");

    for (const stage of stages) {
      let copiedNpmrc = false;
      const stageInstallCommands: string[] = [];

      for (const line of stage.lines) {
        if (/^COPY\b/i.test(line) && /(?:^|\s|\/)\.npmrc(?:\s|$)/.test(line)) {
          copiedNpmrc = true;
        }
        const commands = extractNpmInstallCommands(line);
        if (commands.length > 0) {
          expect(
            copiedNpmrc,
            `Dockerfile stage "${stage.name}" runs npm install/ci before copying .npmrc`,
          ).toBe(true);
          stageInstallCommands.push(...commands);
        }
      }

      expect(
        stageInstallCommands.length,
        `Dockerfile stage "${stage.name}" should run npm ci`,
      ).toBeGreaterThan(0);
      for (const command of stageInstallCommands) {
        expect(
          hasStrictIgnoreScriptsFlag(command),
          `Dockerfile stage "${stage.name}" command "${command}" must pass --ignore-scripts`,
        ).toBe(true);
      }
    }
  });

  it("passes --ignore-scripts for every npm install command across all GitHub Actions workflows", () => {
    const workflows = readWorkflowFiles();
    expect([...workflows.keys()]).toEqual(
      expect.arrayContaining([
        "ci.yml",
        "publish.yml",
        "codeql.yml",
        "dependency-review.yml",
      ]),
    );

    const ciSource = workflows.get("ci.yml") ?? "";
    const jobs = parseWorkflowJobs(ciSource);

    for (const requiredJob of ["web", "smoke"]) {
      const jobBody = jobs.get(requiredJob);
      expect(jobBody, `ci.yml should define the "${requiredJob}" job`).toBeDefined();
      const commands = extractNpmInstallCommands(jobBody ?? "");
      expect(
        commands.length,
        `ci.yml job "${requiredJob}" should run npm ci`,
      ).toBeGreaterThan(0);
      for (const command of commands) {
        expect(
          hasStrictIgnoreScriptsFlag(command),
          `ci.yml job "${requiredJob}" command "${command}" must pass --ignore-scripts`,
        ).toBe(true);
      }
    }

    expect(findUnguardedWorkflowNpmCommands(workflows)).toEqual([]);
  });

  it("rejects malformed allowScripts policies, regressed flags, quoted workflow installs, and unreviewed Linux scripts", () => {
    expect(validateAllowScriptsPolicy(["esbuild"])).toEqual([
      "package.json allowScripts must be a plain object mapping package specs to booleans",
    ]);
    expect(
      validateAllowScriptsPolicy({
        esbuild: "true",
        "bad-range@^1.2.0": false,
        "bad-tag@latest": true,
      }),
    ).toEqual([
      'allowScripts["esbuild"] must be a boolean, got string',
      'allowScripts["bad-range@^1.2.0"] must be a bare package name or exact version pin(s) per npm RFC 868',
      'allowScripts["bad-tag@latest"] must be a bare package name or exact version pin(s) per npm RFC 868',
    ]);

    const fixtureLockfile: PackageLockfile = {
      packages: {
        "": { name: "bookward", version: "0.0.1", scripts: { prepare: "svelte-kit sync" } },
        "node_modules/fsevents": {
          version: "2.3.3",
          resolved: "https://registry.npmjs.org/fsevents/-/fsevents-2.3.3.tgz",
          os: ["darwin"],
          optional: true,
          hasInstallScript: true,
        },
        "node_modules/arm64-native-addon": {
          version: "1.4.2",
          resolved: "https://registry.npmjs.org/arm64-native-addon/-/arm64-native-addon-1.4.2.tgz",
          optional: true,
          os: ["linux"],
          cpu: ["arm64"],
          hasInstallScript: true,
        },
        "node_modules/musl-native-addon": {
          version: "1.4.2",
          resolved: "https://registry.npmjs.org/musl-native-addon/-/musl-native-addon-1.4.2.tgz",
          optional: true,
          os: ["linux"],
          cpu: ["x64"],
          libc: ["musl"],
          hasInstallScript: true,
        },
        "node_modules/s390x-native-addon": {
          version: "1.4.2",
          resolved: "https://registry.npmjs.org/s390x-native-addon/-/s390x-native-addon-1.4.2.tgz",
          optional: true,
          os: ["linux"],
          cpu: ["s390x"],
          hasInstallScript: true,
        },
        "node_modules/@scope/native-addon": {
          version: "1.4.2",
          resolved: "https://registry.npmjs.org/@scope/native-addon/-/native-addon-1.4.2.tgz",
          hasInstallScript: true,
        },
      },
    };

    expect(findUnreviewedLinuxInstallScripts(fixtureLockfile, {})).toEqual([
      "node_modules/arm64-native-addon (arm64-native-addon@1.4.2)",
      "node_modules/@scope/native-addon (@scope/native-addon@1.4.2)",
    ]);
    expect(
      findUnreviewedLinuxInstallScripts(fixtureLockfile, {
        "arm64-native-addon@1.4.2": false,
        "@scope/native-addon@1.4.1": false,
      }),
    ).toEqual(["node_modules/@scope/native-addon (@scope/native-addon@1.4.2)"]);
    expect(
      findUnreviewedLinuxInstallScripts(fixtureLockfile, {
        "arm64-native-addon@1.4.2": false,
        "@scope/native-addon@1.4.2": false,
      }),
    ).toEqual([]);
    expect(
      findUnreviewedLinuxInstallScripts(fixtureLockfile, {
        "arm64-native-addon": true,
        "@scope/native-addon": true,
      }),
    ).toEqual([]);
    expect(findStaleAllowScriptsEntries(fixtureLockfile, { esbuild: false })).toEqual([
      "esbuild",
    ]);

    expect(hasStrictIgnoreScriptsFlag("npm ci")).toBe(false);
    expect(hasStrictIgnoreScriptsFlag("npm ci --ignore-scripts")).toBe(true);
    expect(hasStrictIgnoreScriptsFlag("npm ci --omit=dev --ignore-scripts")).toBe(true);
    expect(hasStrictIgnoreScriptsFlag("npm ci --ignore-scripts --ignore-scripts=false")).toBe(
      false,
    );

    const zeroNpmWorkflow = new Map([
      [
        "dependency-review.yml",
        "name: Dependency review\njobs:\n  review:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/dependency-review-action@v5\n",
      ],
    ]);
    expect(findUnguardedWorkflowNpmCommands(zeroNpmWorkflow)).toEqual([]);

    const quotedAndUnguardedWorkflows = new Map([
      ["publish.yml", 'jobs:\n  publish:\n    steps:\n      - run: "npm ci"\n'],
      ["audit.yaml", "jobs:\n  audit:\n    steps:\n      - run: 'npm install --no-audit'\n"],
      [
        "chained.yml",
        'jobs:\n  build:\n    steps:\n      - name: Prep\n        run: "echo ready && npm i"\n',
      ],
      [
        "commented.yml",
        "jobs:\n  build:\n    steps:\n      - run: npm ci # --ignore-scripts\n",
      ],
      [
        "guarded-quoted.yaml",
        'jobs:\n  ok:\n    steps:\n      - run: "npm ci --ignore-scripts"\n',
      ],
    ]);
    expect(findUnguardedWorkflowNpmCommands(quotedAndUnguardedWorkflows)).toEqual([
      "publish.yml: npm ci",
      "audit.yaml: npm install --no-audit",
      "chained.yml: npm i",
      "commented.yml: npm ci",
    ]);

    const tempWorkflowsDir = mkdtempSync(join(tmpdir(), "bookward-workflows-"));
    try {
      writeFileSync(
        join(tempWorkflowsDir, "ci.yml"),
        "jobs:\n  web:\n    steps:\n      - run: npm ci --ignore-scripts\n",
        "utf8",
      );
      writeFileSync(
        join(tempWorkflowsDir, "release-check.yaml"),
        'jobs:\n  release:\n    steps:\n      - run: "npm ci"\n',
        "utf8",
      );
      writeFileSync(join(tempWorkflowsDir, "NOTES.md"), "run: npm ci\n", "utf8");

      const discovered = readWorkflowFiles(tempWorkflowsDir);
      expect([...discovered.keys()]).toEqual(["ci.yml", "release-check.yaml"]);
      expect(findUnguardedWorkflowNpmCommands(discovered)).toEqual([
        "release-check.yaml: npm ci",
      ]);
    } finally {
      rmSync(tempWorkflowsDir, { recursive: true, force: true });
    }
  });

  it("rejects exact, upper-bounded, or satisfied npm overrides while allowing active lower-bound security ranges", () => {
    const blockingLockfile: PackageLockfile = {
      packages: {
        "": {
          name: "bookward",
          version: "0.0.1",
          devDependencies: { "@sveltejs/kit": "2.70.3" },
        },
        "node_modules/@sveltejs/kit": {
          version: "2.70.3",
          resolved: "https://registry.npmjs.org/@sveltejs/kit/-/kit-2.70.3.tgz",
          dependencies: { cookie: "^0.6.0" },
        },
        "node_modules/cookie": {
          version: "0.7.2",
          resolved: "https://registry.npmjs.org/cookie/-/cookie-0.7.2.tgz",
        },
      },
    };

    const satisfiedLockfile: PackageLockfile = {
      packages: {
        "": {
          name: "bookward",
          version: "0.0.1",
          devDependencies: { "@sveltejs/kit": "3.4.0" },
        },
        "node_modules/@sveltejs/kit": {
          version: "3.4.0",
          resolved: "https://registry.npmjs.org/@sveltejs/kit/-/kit-3.4.0.tgz",
          dependencies: { cookie: "^2.0.1" },
        },
        "node_modules/cookie": {
          version: "2.0.2",
          resolved: "https://registry.npmjs.org/cookie/-/cookie-2.0.2.tgz",
        },
      },
    };

    expect(validateNpmOverridesPolicy(undefined, satisfiedLockfile)).toEqual([]);
    expect(validateNpmOverridesPolicy({}, satisfiedLockfile)).toEqual([
      "package.json overrides is empty and should be removed",
    ]);

    // Active security override (>=0.7.2) is allowed while @sveltejs/kit caps cookie at ^0.6.0.
    expect(validateNpmOverridesPolicy({ cookie: ">=0.7.2" }, blockingLockfile)).toEqual([]);
    expect(
      validateNpmOverridesPolicy({ "@sveltejs/kit": { cookie: ">=0.7.2" } }, blockingLockfile),
    ).toEqual([]);

    // Optional linux/arm64 glibc packages are included in override validation too.
    const arm64BlockingLockfile: PackageLockfile = {
      packages: {
        "": { name: "bookward", version: "0.0.1" },
        "node_modules/arm64-bundler": {
          version: "1.0.0",
          resolved: "https://registry.npmjs.org/arm64-bundler/-/arm64-bundler-1.0.0.tgz",
          optional: true,
          os: ["linux"],
          cpu: ["arm64"],
          dependencies: { cookie: "^0.6.0" },
        },
        "node_modules/cookie": {
          version: "0.7.2",
          resolved: "https://registry.npmjs.org/cookie/-/cookie-0.7.2.tgz",
        },
      },
    };
    expect(validateNpmOverridesPolicy({ cookie: ">=0.7.2" }, arm64BlockingLockfile)).toEqual([]);

    // Exact pins and upper-bounded ranges are rejected because they block Dependabot updates.
    expect(validateNpmOverridesPolicy({ cookie: "0.7.2" }, blockingLockfile)[0]).toContain(
      'must use a lower-bound ">=X.Y.Z" range',
    );
    expect(validateNpmOverridesPolicy({ cookie: "^0.7.2" }, blockingLockfile)[0]).toContain(
      'must use a lower-bound ">=X.Y.Z" range',
    );
    expect(
      validateNpmOverridesPolicy({ cookie: ">=0.7.2 <1.0.0" }, blockingLockfile)[0],
    ).toContain('must use a lower-bound ">=X.Y.Z" range');

    // Once @sveltejs/kit allows ^2.0.1, >=2.0.1 and >=2.0.2 are already satisfied and rejected.
    expect(validateNpmOverridesPolicy({ cookie: ">=2.0.1" }, satisfiedLockfile)[0]).toContain(
      "stale or unused",
    );
    expect(validateNpmOverridesPolicy({ cookie: ">=2.0.2" }, satisfiedLockfile)[0]).toContain(
      "stale or unused",
    );

    // Unrefreshed lockfiles where the locked version is below the override floor are rejected.
    const unrefreshedLockfile: PackageLockfile = {
      packages: {
        ...blockingLockfile.packages,
        "node_modules/cookie": {
          version: "0.6.0",
          resolved: "https://registry.npmjs.org/cookie/-/cookie-0.6.0.tgz",
        },
      },
    };
    expect(validateNpmOverridesPolicy({ cookie: ">=0.7.2" }, unrefreshedLockfile)[0]).toContain(
      "requires cookie>=0.7.2, but node_modules/cookie resolves 0.6.0",
    );
  });
});
