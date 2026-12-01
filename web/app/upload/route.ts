/**
 * Documents dropped on the review screen: PDFs, photos, chat screenshots,
 * spreadsheets. They are sent on to the API as one message for the caller's
 * org and extracted like any inbound email. A route handler rather than a
 * server action because files are larger than an action's body allowance.
 */
import { uploadDocuments } from "@/lib/api-server";

export async function POST(request: Request) {
  try {
    const form = await request.formData();
    const files = form.getAll("files").filter((f): f is File => f instanceof File);
    const note = String(form.get("note") ?? "");
    const encoded = await Promise.all(
      files.map(async (file) => ({
        name: file.name,
        content_base64: Buffer.from(await file.arrayBuffer()).toString("base64"),
      }))
    );
    return Response.json({ job: await uploadDocuments(encoded, note) });
  } catch (e) {
    return Response.json({ error: e instanceof Error ? e.message : String(e) }, { status: 400 });
  }
}
