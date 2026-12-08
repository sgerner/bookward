import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  isWorkflowFilename,
  parseJobConfig,
  parseJobSteps,
  parsePermissionsBlock,
  parseWorkflow,
  parseWorkflowJobs,
  readWorkflowFiles,
  stripYamlInlineComment,
  unquoteYamlScalar,
} from "./test-workflow-yaml";

describe("shared workflow YAML test helpers", () => {
  it("recognizes workflow filenames and reads sorted YAML files only", () => {
    expect(isWorkflowFilename("ci.yml")).toBe(true);
    expect(isWorkflowFilename("RELEASE.YAML")).toBe(true);
    expect(isWorkflowFilename("README.md")).toBe(false);
    expect(isWorkflowFilename("ci.yml.bak")).toBe(false);

    const tempDir = mkdtempSync(join(tmpdir(), "bookward-workflow-yaml-"));
    try {
      writeFileSync(join(tempDir, "z-last.yaml"), "name: Z\n", "utf8");
      writeFileSync(join(tempDir, "a-first.yml"), "name: A\n", "utf8");
      writeFileSync(join(tempDir, "notes.txt"), "ignored\n", "utf8");
      mkdirSync(join(tempDir, "nested.yml"));

      const files = readWorkflowFiles(tempDir);
      expect([...files.keys()]).toEqual(["a-first.yml", "z-last.yaml"]);
      expect(files.get("a-first.yml")).toBe("name: A\n");
      expect(files.get("z-last.yaml")).toBe("name: Z\n");
    } finally {
      rmSync(tempDir, { recursive: true, force: true });
    }
  });

  it("strips inline comments while respecting escaped quotes, doubled apostrophes, and bare quotes", () => {
    expect(stripYamlInlineComment('"foo\\\\" # comment')).toBe('"foo\\\\"');
    expect(stripYamlInlineComment("'it''s' # comment")).toBe("'it''s'");
    expect(stripYamlInlineComment('"')).toBe('"');
    expect(stripYamlInlineComment("'")).toBe("'");
    expect(stripYamlInlineComment("jobs: # CI")).toBe("jobs:");
    expect(stripYamlInlineComment("  web: # web checks")).toBe("web:");
    expect(stripYamlInlineComment('"hello # not a comment" # trailing')).toBe(
      '"hello # not a comment"',
    );
    expect(stripYamlInlineComment("value#inline # comment")).toBe("value#inline");
    expect(stripYamlInlineComment("   # full-line comment")).toBe("");
  });

  it("unquotes scalars, decodes escapes, preserves bare quotes, and enforces strict leading '@' when requested", () => {
    expect(unquoteYamlScalar('"foo\\\\" # comment')).toBe("foo\\");
    expect(unquoteYamlScalar("'it''s' # comment")).toBe("it's");
    expect(unquoteYamlScalar('"')).toBe('"');
    expect(unquoteYamlScalar("'")).toBe("'");
    expect(unquoteYamlScalar('""')).toBe("");
    expect(unquoteYamlScalar("''")).toBe("");
    expect(unquoteYamlScalar('"line1\\nline2\\t\\"quoted\\"\\\\n"')).toBe(
      'line1\nline2\t"quoted"\\n',
    );
    expect(unquoteYamlScalar('"@types/node" # scoped package', { rejectUnquotedLeadingAt: true })).toBe(
      "@types/node",
    );
    expect(unquoteYamlScalar("'@types/node'", { rejectUnquotedLeadingAt: true })).toBe(
      "@types/node",
    );
    expect(() =>
      unquoteYamlScalar("@types/node", { rejectUnquotedLeadingAt: true }),
    ).toThrowError("Unquoted leading '@' is invalid YAML scalar syntax: @types/node");
    expect(unquoteYamlScalar("@types/node")).toBe("@types/node");
  });

  it("parses workflow jobs even when jobs: and job headers carry inline comments", () => {
    const workflowSource = [
      "name: CI",
      "jobs: # CI",
      "  web: # web checks",
      "    name: Web checks",
      "    timeout-minutes: 20 # bounded",
      "    steps: # ordered",
      "      - name: Install",
      "        run: npm ci --ignore-scripts",
      "  publish: # release job",
      "    uses: ./.github/workflows/ci.yml # reusable",
      "env:",
      "  IGNORED: true",
    ].join("\n");

    const rawJobs = parseWorkflowJobs(workflowSource);
    expect([...rawJobs.keys()]).toEqual(["web", "publish"]);
    expect(rawJobs.get("web")).toContain("timeout-minutes: 20 # bounded");
    expect(rawJobs.get("publish")).not.toContain("IGNORED");
  });

  it("parses scalar, flow-map, and block-map permissions blocks", () => {
    expect(parsePermissionsBlock(["permissions: read-all"], 1, 0, " read-all")).toEqual([
      { kind: "scalar", value: "read-all" },
      0,
    ]);
    expect(parsePermissionsBlock(["permissions: {}"], 1, 0, " {} # none")).toEqual([
      { kind: "map", scopes: {} },
      0,
    ]);
    expect(
      parsePermissionsBlock(
        ["permissions: { contents: read, packages: write }"],
        1,
        0,
        " { contents: read, packages: write }",
      ),
    ).toEqual([{ kind: "map", scopes: { contents: "read", packages: "write" } }, 0]);

    const blockLines = [
      "permissions:",
      "  # comment inside block",
      "  contents: read # checkout",
      "  packages: write",
      "jobs:",
    ];
    expect(parsePermissionsBlock(blockLines, 1, 0, "")).toEqual([
      { kind: "map", scopes: { contents: "read", packages: "write" } },
      3,
    ]);
  });

  it("parses job config, steps, block scalars, with/env maps, permissions, timeoutMinutes, and rawBody", () => {
    const workflowSource = [
      "name: Release",
      "jobs: # CI",
      "  build: # main build",
      '    name: "Build & Test" # display name',
      "    timeout-minutes: 45",
      "    permissions:",
      "      contents: read",
      "      packages: write",
      "    steps:",
      "      - id: checkout",
      "        uses: actions/checkout@0123456789abcdef0123456789abcdef01234567 # v4",
      "        with:",
      "          fetch-depth: 0",
      "          notes: |-",
      "            first line",
      "",
      "            third line",
      "      - name: Run script",
      "        env:",
      '          GREETING: "it\'s \\"ready\\"\\\\" # inline comment',
      "          SINGLE: 'it''s fine' # comment",
      "        run: |",
      '          echo "hello"',
      "          npm test",
      "      - run: >",
      "          echo folded",
    ].join("\n");

    const parsed = parseWorkflow(workflowSource);
    const buildJob = parsed.get("build");
    expect(buildJob).toBeDefined();
    expect(buildJob?.name).toBe("Build & Test");
    expect(buildJob?.timeoutMinutes).toBe("45");
    expect(buildJob?.permissions).toEqual({
      kind: "map",
      scopes: { contents: "read", packages: "write" },
    });
    expect(buildJob?.rawBody).toBe(parseWorkflowJobs(workflowSource).get("build"));
    expect(buildJob?.steps).toEqual([
      {
        id: "checkout",
        uses: "actions/checkout@0123456789abcdef0123456789abcdef01234567",
        with: {
          "fetch-depth": "0",
          notes: "first line\n\nthird line\n",
        },
        env: {},
      },
      {
        name: "Run script",
        with: {},
        env: {
          GREETING: 'it\'s "ready"\\',
          SINGLE: "it's fine",
        },
        run: 'echo "hello"\nnpm test\n',
      },
      {
        with: {},
        env: {},
        run: "echo folded\n",
      },
    ]);

    expect(parseJobSteps(buildJob!.rawBody)).toEqual(buildJob?.steps);
    expect(parseJobConfig(buildJob!.rawBody)).toEqual(buildJob);
  });

  it("parses job needs (scalar, flow, and block sequences), runs-on, and outputs", () => {
    const workflowSource = [
      "name: Release",
      "jobs:",
      "  publish:",
      "    needs: checks",
      "    runs-on: ubuntu-latest",
      "    outputs:",
      "      owner: ${{ steps.release.outputs.owner }}",
      "      web_digest: ${{ steps.web-build.outputs.digest }}",
      "    steps:",
      "      - run: echo ok",
      "  attest:",
      "    needs: [publish, verify]",
      "    runs-on: ubuntu-latest",
      "    steps:",
      "      - run: echo attest",
      "  notify:",
      "    needs:",
      "      - publish",
      "      - attest",
      "    outputs: { status: ok }",
      "    steps:",
      "      - run: echo done",
    ].join("\n");

    const parsed = parseWorkflow(workflowSource);
    expect(parsed.get("publish")?.needs).toEqual(["checks"]);
    expect(parsed.get("publish")?.runsOn).toBe("ubuntu-latest");
    expect(parsed.get("publish")?.outputs).toEqual({
      owner: "${{ steps.release.outputs.owner }}",
      web_digest: "${{ steps.web-build.outputs.digest }}",
    });
    expect(parsed.get("attest")?.needs).toEqual(["publish", "verify"]);
    expect(parsed.get("notify")?.needs).toEqual(["publish", "attest"]);
    expect(parsed.get("notify")?.outputs).toEqual({ status: "ok" });
  });
});
