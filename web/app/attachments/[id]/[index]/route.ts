/**
 * One attachment of a review item, for the signed-in reviewer.
 *
 * The browser cannot call the API (it holds no API token), so this handler
 * fetches the bytes with the session's org-scoped token and passes them on.
 * The API decides who may see the item; a file from another org is a 404.
 * Attachments are untrusted: the type is the one the API sniffed from the
 * bytes, the browser is told not to second-guess it, and only PDFs and images
 * are shown in place -- anything else is a download, never a page.
 */
import { fetchAttachment } from "@/lib/api-server";

export async function GET(
  _request: Request,
  { params }: { params: Promise<{ id: string; index: string }> }
) {
  const { id, index } = await params;
  const upstream = await fetchAttachment(id, index);
  if (!upstream.ok) return new Response("not found", { status: 404 });
  const type = upstream.headers.get("content-type") ?? "application/octet-stream";
  const headers: Record<string, string> = {
    "Content-Type": type,
    "Content-Disposition": upstream.headers.get("content-disposition") ?? "attachment",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
  };
  // a browser's built-in PDF viewer does not run inside a sandbox; a PDF is
  // not a page, so it is shown as it is and everything else stays sandboxed
  if (type !== "application/pdf") {
    headers["Content-Security-Policy"] = "sandbox; default-src 'none'";
  }
  return new Response(upstream.body, { headers });
}
