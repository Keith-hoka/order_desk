/**
 * A product or customer list (.xlsx or .csv) uploaded from /settings. Passed
 * on to the API, which decides who may import (an org admin) and into which
 * org (the caller's). A route handler because a file is larger than a server
 * action's body allowance.
 */
import { importMaster } from "@/lib/api-server";

export async function POST(request: Request) {
  const form = await request.formData();
  const file = form.get("file");
  const kind = form.get("kind") === "customers" ? "customers" : "products";
  if (!(file instanceof File)) return Response.json({ error: "no file" }, { status: 400 });
  try {
    const content = Buffer.from(await file.arrayBuffer()).toString("base64");
    return Response.json(await importMaster(kind, file.name, content));
  } catch (e) {
    return Response.json({ error: e instanceof Error ? e.message : String(e) }, { status: 400 });
  }
}
