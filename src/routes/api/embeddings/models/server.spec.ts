import { afterEach, describe, expect, it, vi } from "vitest";
import { GET, POST } from "./+server";

afterEach(() => vi.unstubAllGlobals());

describe("/api/embeddings/models route", () => {
  it("strips use_saved_key from GET model discovery and preserves HTTP 400 allowlist rejections", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            backend: "ollama",
            url: "http://ollama:11434",
            models: [{ id: "qwen3-embedding:0.6b", name: "qwen3-embedding:0.6b" }],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail:
              "Local addresses are not allowed; add trusted local runtime hosts to AFTERWORD_EMBEDDING_ALLOWED_HOSTS",
          }),
          { status: 400, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const okRes = await GET({
      url: new URL(
        "http://afterword.test/api/embeddings/models?backend=ollama&url=http%3A%2F%2Follama%3A11434&use_saved_key=true",
      ),
    } as never);
    expect(okRes.status).toBe(200);
    await expect(okRes.json()).resolves.toMatchObject({
      backend: "ollama",
      models: [{ id: "qwen3-embedding:0.6b", name: "qwen3-embedding:0.6b" }],
    });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/embeddings/models?backend=ollama&url=http%3A%2F%2Follama%3A11434",
    );

    const blockedRes = await GET({
      url: new URL(
        "http://afterword.test/api/embeddings/models?backend=ollama&url=http%3A%2F%2Flocalhost%3A11434",
      ),
    } as never);
    expect(blockedRes.status).toBe(400);
    await expect(blockedRes.json()).resolves.toEqual({
      message:
        "Local addresses are not allowed; add trusted local runtime hosts to AFTERWORD_EMBEDDING_ALLOWED_HOSTS",
    });
  });

  it("defaults use_saved_key to false on POST /api/embeddings/models unless explicitly true", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            backend: "openai-compatible",
            models: [{ id: "BAAI/bge-m3", name: "BAAI/bge-m3" }],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            backend: "openai-compatible",
            models: [{ id: "BAAI/bge-m3", name: "BAAI/bge-m3" }],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const discRes = await POST({
      request: new Request("http://afterword.test/api/embeddings/models", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          backend: "openai-compatible",
          url: "http://vllm:8000/v1",
          api_key: "secret-key",
        }),
      }),
    } as never);
    expect(discRes.status).toBe(200);
    expect(
      JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)),
    ).toEqual({
      backend: "openai-compatible",
      url: "http://vllm:8000/v1",
      api_key: "secret-key",
      use_saved_key: false,
    });

    const explicitSavedKeyRes = await POST({
      request: new Request("http://afterword.test/api/embeddings/models", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          backend: "openai-compatible",
          url: "http://vllm:8000/v1",
          use_saved_key: true,
        }),
      }),
    } as never);
    expect(explicitSavedKeyRes.status).toBe(200);
    expect(
      JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body)),
    ).toEqual({
      backend: "openai-compatible",
      url: "http://vllm:8000/v1",
      api_key: "",
      use_saved_key: true,
    });
  });

  it("rejects unknown backend values with HTTP 400 without contacting the engine", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const badGet = await GET({
      url: new URL("http://afterword.test/api/embeddings/models?backend=bogus"),
    } as never);
    expect(badGet.status).toBe(400);
    await expect(badGet.json()).resolves.toEqual({
      message: "Choose a valid embedding provider.",
    });

    const badPost = await POST({
      request: new Request("http://afterword.test/api/embeddings/models", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ backend: "bogus", url: "http://ollama:11434" }),
      }),
    } as never);
    expect(badPost.status).toBe(400);
    await expect(badPost.json()).resolves.toEqual({
      message: "Choose a valid embedding provider.",
    });

    expect(fetchMock).not.toHaveBeenCalled();
  });
});
