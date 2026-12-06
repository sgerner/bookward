import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import {
  INVALID_EMBEDDING_BACKEND_MESSAGE,
  type EmbeddingBackend,
  parseEmbeddingBackend,
} from "#lib/embeddings.js";

type EmbeddingModelEntry = {
  id: string;
  name: string;
  dimensions?: number;
};

type EmbeddingModelsResponse = {
  backend?: EmbeddingBackend;
  url?: string;
  models?: EmbeddingModelEntry[];
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Could not load available models.";

export const GET: RequestHandler = async ({ url }) => {
  try {
    const backend = parseEmbeddingBackend(
      url.searchParams.get("backend"),
      "ollama",
    );
    if (!backend) {
      return Response.json(
        { message: INVALID_EMBEDDING_BACKEND_MESSAGE },
        { status: 400 },
      );
    }
    const endpointUrl = (url.searchParams.get("url") || "").trim();
    const params = new URLSearchParams({ backend });
    if (endpointUrl) params.set("url", endpointUrl);
    const catalog = await engine<EmbeddingModelsResponse>(
      `/api/embeddings/models?${params.toString()}`,
    );
    return Response.json(catalog);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const POST: RequestHandler = async ({ request }) => {
  try {
    const payload = (await request.json().catch(() => ({}))) as {
      backend?: unknown;
      url?: unknown;
      api_key?: unknown;
      use_saved_key?: unknown;
    };
    const backend = parseEmbeddingBackend(payload.backend, "ollama");
    if (!backend) {
      return Response.json(
        { message: INVALID_EMBEDDING_BACKEND_MESSAGE },
        { status: 400 },
      );
    }
    const catalog = await engine<EmbeddingModelsResponse>(
      "/api/embeddings/models",
      {
        method: "POST",
        body: JSON.stringify({
          backend,
          url: typeof payload.url === "string" ? payload.url : "",
          api_key: typeof payload.api_key === "string" ? payload.api_key : "",
          use_saved_key: payload.use_saved_key === true,
        }),
      },
    );
    return Response.json(catalog);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
