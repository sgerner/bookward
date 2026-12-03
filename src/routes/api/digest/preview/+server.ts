import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";

export type DigestPreviewItem = {
  id: number;
  title: string;
  author: string;
  score: number;
  source_name?: string | null;
};

export type DigestPreviewResponse = {
  period: string;
  items: DigestPreviewItem[];
  count: number;
  channels: Array<"discord" | "email">;
  minimum_score: number;
  maximum_books: number;
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Could not load digest preview.";

export const GET: RequestHandler = async () => {
  try {
    const preview = await engine<DigestPreviewResponse>("/api/digest/preview");
    const items = Array.isArray(preview.items)
      ? preview.items.map((item) => ({
          id: Number(item.id),
          title: String(item.title ?? ""),
          author: String(item.author ?? ""),
          score: Number(item.score ?? 0),
          ...(item.source_name ? { source_name: String(item.source_name) } : {}),
        }))
      : [];
    return Response.json({
      period: String(preview.period ?? ""),
      items,
      count: typeof preview.count === "number" ? preview.count : items.length,
      channels: Array.isArray(preview.channels) ? preview.channels : [],
      minimum_score: Number(preview.minimum_score ?? 80),
      maximum_books: Number(preview.maximum_books ?? 5),
    });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
