import { timingSafeEqual } from "node:crypto";
import { backend } from "../cbt-app/server/firebase-admin.mjs";

function respond(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "private, no-store, max-age=0",
      "x-content-type-options": "nosniff",
    },
  });
}

function authorized(request) {
  const expected = process.env.CBT_TRANSFER_EXPORT_SECRET;
  const presented = request.headers.get("x-cbt-transfer-secret") || "";
  if (!expected || expected.length !== 64 || presented.length !== 64)
    return false;
  const a = Buffer.from(expected, "utf8");
  const b = Buffer.from(presented, "utf8");
  return a.length === b.length && timingSafeEqual(a, b);
}

function validPath(path, collection) {
  if (typeof path !== "string" || path.length > 1200) return false;
  const parts = path.split("/");
  if (parts.length === 0 || parts.length > 20 ||
      parts.length % 2 !== (collection ? 1 : 0)) return false;
  return parts.every((part) => /^[a-zA-Z0-9_\-]{1,200}$/.test(part));
}

// Temporary, strictly read-only historical export route.
// Never send the export credential to any student or browser bundle.
// Do not add any Firebase mutations or access this route from a page.
export async function GET(request) {
  if (!authorized(request)) return respond({ error: "Not found" }, 404);
  if (process.env.CBT_HISTORY_EXPORT_DISABLED === "true")
    return respond({ error: "History export disabled" }, 403);
  try {
    const url = new URL(request.url);
    const mode = url.searchParams.get("mode");
    const { db } = backend();

    if (mode === "roots") {
      const collections = await db.listCollections();
      return respond({ collections: collections.map((c) => c.id).sort() });
    }

    if (mode === "children") {
      const path = url.searchParams.get("path") || "";
      if (!validPath(path, false)) return respond({ error: "Invalid document path" }, 400);
      const collections = await db.doc(path).listCollections();
      return respond({ collections: collections.map((c) => c.path).sort() });
    }

    if (mode === "page") {
      const path = url.searchParams.get("path") || "";
      const cursor = url.searchParams.get("after") || "";
      if (!validPath(path, true) ||
          (cursor && !/^[a-zA-Z0-9_\-]{1,200}$/.test(cursor)))
        return respond({ error: "Invalid page path or cursor" }, 400);
      const limit = 12;
      let query = db.collection(path).orderBy("__name__").limit(limit);
      if (cursor) query = query.startAfter(cursor);
      const snapshot = await query.get();
      const documents = snapshot.docs.map((doc) => ({
        id: doc.id, data: JSON.parse(JSON.stringify(doc.data())),
      }));
      const last = snapshot.docs.at(-1)?.id || null;
      const childCollections = url.searchParams.get("children") === "yes"
        ? (await Promise.all(snapshot.docs.map(async (doc) =>
            (await doc.ref.listCollections()).map((child) => child.path),
          ))).flat()
        : [];
      return respond({
        collectionPath: path,
        documents,
        childCollections,
        nextCursor: snapshot.size === limit ? last : null,
      });
    }

    return respond({ error: "Unknown mode" }, 400);
  } catch (err) {
    // Never log or return sensitive Firestore documents or credentials.
    console.error("CBT history transfer export failure", err?.code || err?.name || "unknown");
    return respond({ error: "Historical export unavailable" }, 503);
  }
}