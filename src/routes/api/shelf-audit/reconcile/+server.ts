import type { RequestHandler } from "./$types";
import {
  parseLastVerifiedAtPayload,
  parseShelfLocationPath,
  parseShelfLocationPayload,
  SHELF_PATH_JOINER,
} from "#lib/shelf-acquisition.js";
import {
  MAX_SHELF_AUDIT_ITEMS,
  type ShelfAuditReconcileItem,
  type ShelfAuditReconcileResult,
} from "#lib/shelf-audit.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const reconcileErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Shelf audit changes could not be saved.";

export const POST: RequestHandler = async ({ request }) => {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }

  const record = body as Record<string, unknown>;
  const parsedPath = parseShelfLocationPayload(record.shelf_path);
  if (!parsedPath.ok) {
    return Response.json({ message: parsedPath.message }, { status: 400 });
  }
  const segments = parseShelfLocationPath(parsedPath.value);
  if (segments.length === 0) {
    return Response.json(
      { message: "shelf_path must be a non-empty shelf path." },
      { status: 400 },
    );
  }
  const normalizedPath = segments.join(SHELF_PATH_JOINER);

  let verifiedAt: string | null = null;
  if (record.verified_at !== undefined && record.verified_at !== null) {
    const parsedDate = parseLastVerifiedAtPayload(record.verified_at);
    if (!parsedDate.ok) {
      return Response.json({ message: parsedDate.message }, { status: 400 });
    }
    verifiedAt = parsedDate.value;
  }

  if (!Array.isArray(record.items)) {
    return Response.json(
      { message: "items must be an array." },
      { status: 400 },
    );
  }
  if (record.items.length > MAX_SHELF_AUDIT_ITEMS) {
    return Response.json(
      {
        message: `A single shelf audit cannot update more than ${MAX_SHELF_AUDIT_ITEMS} copies.`,
      },
      { status: 400 },
    );
  }

  const normalizedItems: ShelfAuditReconcileItem[] = [];
  for (const rawItem of record.items) {
    if (!rawItem || typeof rawItem !== "object" || Array.isArray(rawItem)) {
      return Response.json(
        { message: "Each audit item must be an object." },
        { status: 400 },
      );
    }
    const item = rawItem as Record<string, unknown>;
    if (item.target_type !== "read" && item.target_type !== "candidate") {
      return Response.json(
        { message: "target_type must be 'read' or 'candidate'." },
        { status: 400 },
      );
    }
    const targetId = item.target_id;
    if (
      typeof targetId !== "number" ||
      !Number.isInteger(targetId) ||
      targetId <= 0
    ) {
      return Response.json(
        { message: "target_id must be a positive integer." },
        { status: 400 },
      );
    }
    let copyId: number | null = null;
    if (item.copy_id !== undefined && item.copy_id !== null) {
      if (
        typeof item.copy_id !== "number" ||
        !Number.isInteger(item.copy_id) ||
        item.copy_id <= 0
      ) {
        return Response.json(
          { message: "copy_id must be a positive integer or null." },
          { status: 400 },
        );
      }
      copyId = item.copy_id;
    }
    if (
      item.inventory_status !== "present" &&
      item.inventory_status !== "missing"
    ) {
      return Response.json(
        { message: "inventory_status must be 'present' or 'missing'." },
        { status: 400 },
      );
    }
    let moveToShelf = false;
    if (item.move_to_shelf !== undefined) {
      if (typeof item.move_to_shelf !== "boolean") {
        return Response.json(
          { message: "move_to_shelf must be a boolean." },
          { status: 400 },
        );
      }
      moveToShelf = item.move_to_shelf;
    }
    normalizedItems.push({
      target_type: item.target_type,
      target_id: targetId,
      copy_id: copyId,
      inventory_status: item.inventory_status,
      move_to_shelf: moveToShelf,
    });
  }

  try {
    const result = await engine<ShelfAuditReconcileResult>(
      "/api/shelf-audit/reconcile",
      {
        method: "POST",
        body: JSON.stringify({
          shelf_path: normalizedPath,
          verified_at: verifiedAt,
          items: normalizedItems,
        }),
      },
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: reconcileErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
