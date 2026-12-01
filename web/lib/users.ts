/**
 * Sign-in and sign-up against the API's identity store (Phase 12).
 *
 * The web used to keep its own SQLite of users and hash passwords itself. The
 * API owns accounts now, so the org a person belongs to, their role and the
 * audit trail that names them come from one place. This module holds no
 * database and no hashing: it forwards credentials to /auth/* under a
 * service-scoped token that only this server can mint.
 */
import "server-only";
import { CredentialsSignin } from "next-auth";
import { mintServiceToken } from "./api-token";
import type { Role, User } from "./types";

const API_BASE = process.env.API_BASE ?? "http://localhost:8000";

interface ApiUser {
  email: string;
  org_id: string;
  role: Role;
}

function toUser(u: ApiUser): User {
  return { email: u.email, orgId: u.org_id, role: u.role };
}

async function servicePost(path: string, body: unknown): Promise<Response> {
  return fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${await mintServiceToken()}`,
    },
    body: JSON.stringify(body),
    cache: "no-store",
  });
}

/** The user for a correct email and password; null for a wrong one. Throws
 *  when the API cannot answer, so the page can say so. */
/** The address has had too many wrong passwords and must wait. */
export class TooManyAttempts extends CredentialsSignin {
  code = "locked";
}

/** The address the proxy saw the visitor come from: the last hop it added to
 *  X-Forwarded-For. Whatever the visitor put in that header comes before it. */
export function clientAddress(forwardedFor: string | null): string {
  return forwardedFor?.split(",").pop()?.trim() ?? "";
}

export async function verifyUser(
  email: string,
  password: string,
  client = ""
): Promise<User | null> {
  const res = await servicePost("/auth/login", { email, password, client });
  if (res.ok) return toUser(await res.json());
  const detail = await res.json().then((d) => d.detail).catch(() => null);
  // only the API's own "wrong email or password" is a wrong password; a
  // rejected service token or an API error is the service being unavailable
  if (res.status === 401 && detail === "invalid credentials") return null;
  if (res.status === 429) throw new TooManyAttempts();
  throw new Error(`sign-in service failed (${res.status})`);
}

/** Register an account that founds its own org and is its admin. */
export async function signupUser(
  email: string,
  password: string
): Promise<{ user: User } | { error: string }> {
  const res = await servicePost("/auth/signup", { email, password });
  if (res.ok) return { user: toUser(await res.json()) };
  const detail = await res.json().then((d) => d.detail).catch(() => null);
  return { error: typeof detail === "string" ? detail : `sign-up failed (${res.status})` };
}

export interface SsoIdentity {
  issuer: string;
  subject: string;
  email: string;
  emailVerified: boolean;
}

/** Who a single-sign-on identity is in the API. A first sign-in creates the
 *  account in the org that claimed the email's domain; a refusal carries the
 *  API's reason. */
export async function ssoUser(
  identity: SsoIdentity
): Promise<{ user: User } | { error: string }> {
  const res = await servicePost("/auth/sso", {
    issuer: identity.issuer,
    subject: identity.subject,
    email: identity.email,
    email_verified: identity.emailVerified,
  });
  if (res.ok) return { user: toUser(await res.json()) };
  const detail = await res.json().then((d) => d.detail).catch(() => null);
  return { error: typeof detail === "string" ? detail : `sign-in failed (${res.status})` };
}
