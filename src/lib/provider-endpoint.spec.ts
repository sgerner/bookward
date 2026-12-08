import { describe, expect, it } from "vitest";
import {
  canonicalizeEndpointKey,
  hasUnsafeQueryValue,
  isLocalOrPrivateHostname,
  parseNormalizedChoice,
} from "./provider-endpoint.js";

describe("provider-endpoint primitives", () => {
  describe("parseNormalizedChoice", () => {
    const allowed: ReadonlySet<string> = new Set(["alpha", "beta", "gamma"]);

    it("normalizes matching strings and applies optional fallbacks", () => {
      expect(parseNormalizedChoice("alpha", allowed)).toBe("alpha");
      expect(parseNormalizedChoice("  BeTa  ", allowed)).toBe("beta");
      expect(parseNormalizedChoice("GAMMA", allowed, "alpha")).toBe("gamma");

      expect(parseNormalizedChoice(undefined, allowed)).toBeNull();
      expect(parseNormalizedChoice(null, allowed)).toBeNull();
      expect(parseNormalizedChoice("", allowed)).toBeNull();
      expect(parseNormalizedChoice("   ", allowed)).toBeNull();

      expect(parseNormalizedChoice(undefined, allowed, "alpha")).toBe("alpha");
      expect(parseNormalizedChoice(null, allowed, "beta")).toBe("beta");
      expect(parseNormalizedChoice("", allowed, "gamma")).toBe("gamma");
      expect(parseNormalizedChoice("   ", allowed, "alpha")).toBe("alpha");
    });

    it("rejects unknown strings and non-string values even with fallback", () => {
      expect(parseNormalizedChoice("delta", allowed)).toBeNull();
      expect(parseNormalizedChoice("delta", allowed, "alpha")).toBeNull();
      expect(parseNormalizedChoice(123, allowed, "alpha")).toBeNull();
      expect(parseNormalizedChoice(true, allowed, "alpha")).toBeNull();
      expect(parseNormalizedChoice({}, allowed, "alpha")).toBeNull();
    });
  });

  describe("hasUnsafeQueryValue", () => {
    it("detects scheme injections, encoded slashes, backslashes, and control chars", () => {
      expect(hasUnsafeQueryValue("?api-version=2024-10-21")).toBe(false);
      expect(hasUnsafeQueryValue("?redirect=http://127.0.0.1")).toBe(true);
      expect(hasUnsafeQueryValue("?path=%2Fadmin")).toBe(true);
      expect(hasUnsafeQueryValue("?path=%5cadmin")).toBe(true);
      expect(hasUnsafeQueryValue("?path=a\\b")).toBe(true);
      expect(hasUnsafeQueryValue("?x=a\nb")).toBe(true);
      expect(hasUnsafeQueryValue("?x=a\x7fb")).toBe(true);
    });
  });

  describe("canonicalizeEndpointKey", () => {
    it("enforces http/https schemes and blocks credentials, hashes, backslashes, and traversal", () => {
      expect(canonicalizeEndpointKey("http://example.com")).toBe(
        "http://example.com:80",
      );
      expect(canonicalizeEndpointKey("https://EXAMPLE.COM.")).toBe(
        "https://example.com:443",
      );
      expect(canonicalizeEndpointKey("  https://api.example.com:8443/v1/  ")).toBe(
        "https://api.example.com:8443/v1",
      );

      expect(canonicalizeEndpointKey("")).toBeNull();
      expect(canonicalizeEndpointKey("example.com")).toBeNull();
      expect(canonicalizeEndpointKey("ftp://example.com")).toBeNull();
      expect(canonicalizeEndpointKey("http://example.com\\path")).toBeNull();
      expect(canonicalizeEndpointKey("https://user:pass@example.com")).toBeNull();
      expect(canonicalizeEndpointKey("https://user@example.com")).toBeNull();
      expect(canonicalizeEndpointKey("https://example.com/v1#frag")).toBeNull();
      expect(canonicalizeEndpointKey("https://example.com/a/../b")).toBeNull();
      expect(canonicalizeEndpointKey("https://example.com/a/./b")).toBeNull();
      expect(canonicalizeEndpointKey("https://example.com/%2e%2e/admin")).toBeNull();
    });

    it("supports allowQuery, rejectRawQueryOrHash, and rejectUnsafeQuery flags", () => {
      expect(canonicalizeEndpointKey("https://example.com/v1?x=1")).toBeNull();
      expect(
        canonicalizeEndpointKey("https://example.com/v1?api-version=1", {
          allowQuery: true,
        }),
      ).toBe("https://example.com:443/v1?api-version=1");

      expect(
        canonicalizeEndpointKey("https://example.com/v1?redirect=http://127.0.0.1", {
          allowQuery: true,
          rejectUnsafeQuery: true,
        }),
      ).toBeNull();
      expect(
        canonicalizeEndpointKey("https://example.com/v1?redirect=http://127.0.0.1", {
          allowQuery: true,
          rejectUnsafeQuery: false,
        }),
      ).toBe("https://example.com:443/v1?redirect=http://127.0.0.1");

      // Bare ? or # without content
      expect(
        canonicalizeEndpointKey("https://example.com/v1?", {
          allowQuery: false,
          rejectRawQueryOrHash: false,
        }),
      ).toBe("https://example.com:443/v1");
      expect(
        canonicalizeEndpointKey("https://example.com/v1?", {
          allowQuery: false,
          rejectRawQueryOrHash: true,
        }),
      ).toBeNull();
      expect(
        canonicalizeEndpointKey("https://example.com/v1#", {
          allowQuery: false,
          rejectRawQueryOrHash: true,
        }),
      ).toBeNull();
    });

    it("supports rejectPortZero, rejectEmptyHost, and safePathPattern flags", () => {
      expect(
        canonicalizeEndpointKey("http://ollama:0", { rejectPortZero: false }),
      ).toBe("http://ollama:0");
      expect(
        canonicalizeEndpointKey("http://ollama:0", { rejectPortZero: true }),
      ).toBeNull();

      expect(
        canonicalizeEndpointKey("http://.:11434", { rejectEmptyHost: false }),
      ).toBe("http://:11434");
      expect(
        canonicalizeEndpointKey("http://.:11434", { rejectEmptyHost: true }),
      ).toBeNull();

      const safeRe = /^\/[A-Za-z0-9._~/%+:@-]*$/;
      expect(
        canonicalizeEndpointKey("https://example.com/v1/ok", {
          safePathPattern: safeRe,
        }),
      ).toBe("https://example.com:443/v1/ok");
      expect(
        canonicalizeEndpointKey("https://example.com/v1/bad!path", {
          safePathPattern: safeRe,
        }),
      ).toBeNull();
      expect(
        canonicalizeEndpointKey("https://example.com/v1/bad!path"),
      ).toBe("https://example.com:443/v1/bad!path");
    });

    it("supports stripSuffixes, defaultPath, and appendPathWhenEndsWith", () => {
      expect(
        canonicalizeEndpointKey("http://ollama:11434/proxy/api/embed/", {
          stripSuffixes: ["/api/embed", "/api"],
        }),
      ).toBe("http://ollama:11434/proxy");

      expect(
        canonicalizeEndpointKey("http://vllm:8000", {
          defaultPath: "/v1/chat/completions",
          appendPathWhenEndsWith: {
            suffixes: ["/v1", "/openai"],
            append: "/chat/completions",
          },
        }),
      ).toBe("http://vllm:8000/v1/chat/completions");

      expect(
        canonicalizeEndpointKey("http://vllm:8000/openai/", {
          defaultPath: "/v1/chat/completions",
          appendPathWhenEndsWith: {
            suffixes: ["/v1", "/openai"],
            append: "/chat/completions",
          },
        }),
      ).toBe("http://vllm:8000/openai/chat/completions");

      expect(
        canonicalizeEndpointKey("http://vllm:8000/custom/route", {
          defaultPath: "/v1/chat/completions",
          appendPathWhenEndsWith: {
            suffixes: ["/v1", "/openai"],
            append: "/chat/completions",
          },
        }),
      ).toBe("http://vllm:8000/custom/route");
    });
  });

  describe("isLocalOrPrivateHostname", () => {
    it("classifies empty, single-label, localhost, and configurable domain suffixes", () => {
      expect(isLocalOrPrivateHostname("")).toBe(false);
      expect(isLocalOrPrivateHostname("   ")).toBe(false);
      expect(isLocalOrPrivateHostname(".")).toBe(false);

      expect(isLocalOrPrivateHostname("localhost")).toBe(true);
      expect(isLocalOrPrivateHostname("LOCALHOST.")).toBe(true);
      expect(isLocalOrPrivateHostname("ollama")).toBe(true);
      expect(isLocalOrPrivateHostname("app.localhost")).toBe(true);
      expect(isLocalOrPrivateHostname("printer.local")).toBe(true);

      // Default suffixes do not include .internal, .lan, .home.arpa
      expect(isLocalOrPrivateHostname("host.docker.internal")).toBe(false);
      expect(isLocalOrPrivateHostname("box.lan")).toBe(false);
      expect(isLocalOrPrivateHostname("nas.home.arpa")).toBe(false);

      // Custom suffix list enables them
      const extended = {
        localDomainSuffixes: [
          ".localhost",
          ".local",
          ".internal",
          ".lan",
          ".home.arpa",
        ],
      };
      expect(isLocalOrPrivateHostname("host.docker.internal", extended)).toBe(
        true,
      );
      expect(isLocalOrPrivateHostname("box.lan", extended)).toBe(true);
      expect(isLocalOrPrivateHostname("nas.home.arpa", extended)).toBe(true);
      expect(isLocalOrPrivateHostname("api.openai.com", extended)).toBe(false);
    });

    it("classifies IPv6 and IPv4 private/special ranges and rejects public or invalid IPs", () => {
      // IPv6
      expect(isLocalOrPrivateHostname("[::1]")).toBe(true);
      expect(isLocalOrPrivateHostname("::1")).toBe(true);
      expect(isLocalOrPrivateHostname("::")).toBe(true);
      expect(isLocalOrPrivateHostname("fc00::1")).toBe(true);
      expect(isLocalOrPrivateHostname("fd12:3456::1")).toBe(true);
      expect(isLocalOrPrivateHostname("fe80::1")).toBe(true);
      expect(isLocalOrPrivateHostname("::ffff:192.0.2.1")).toBe(false);

      // IPv4 private/special ranges
      expect(isLocalOrPrivateHostname("0.0.0.0")).toBe(true);
      expect(isLocalOrPrivateHostname("10.0.0.1")).toBe(true);
      expect(isLocalOrPrivateHostname("127.0.0.1")).toBe(true);
      expect(isLocalOrPrivateHostname("169.254.1.1")).toBe(true);
      expect(isLocalOrPrivateHostname("172.16.0.1")).toBe(true);
      expect(isLocalOrPrivateHostname("172.31.255.254")).toBe(true);
      expect(isLocalOrPrivateHostname("192.168.1.1")).toBe(true);
      expect(isLocalOrPrivateHostname("100.64.0.1")).toBe(true);
      expect(isLocalOrPrivateHostname("100.127.255.254")).toBe(true);

      // IPv4 public and out-of-range
      expect(isLocalOrPrivateHostname("172.15.0.1")).toBe(false);
      expect(isLocalOrPrivateHostname("172.32.0.1")).toBe(false);
      expect(isLocalOrPrivateHostname("100.63.0.1")).toBe(false);
      expect(isLocalOrPrivateHostname("100.128.0.1")).toBe(false);
      expect(isLocalOrPrivateHostname("8.8.8.8")).toBe(false);
      expect(isLocalOrPrivateHostname("999.0.0.1")).toBe(false);
    });
  });
});
