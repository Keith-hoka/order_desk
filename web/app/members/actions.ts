"use server";

import { revalidatePath } from "next/cache";
import { auth } from "@/auth";
import { addMember, removeMember } from "@/lib/api-server";

export interface MemberActionResult {
  error?: string;
  ok?: string;
}

async function isAdmin(): Promise<boolean> {
  const session = await auth();
  const actor = session?.user as { orgId?: string; role?: string } | undefined;
  return Boolean(actor?.orgId && actor.role === "admin");
}

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/**
 * Add a reviewer to the signed-in admin's org.
 *
 * The API decides everything that matters: the org comes from the caller's
 * token (never the form, which a client can tamper with), the role is fixed to
 * reviewer (granting admin is a privilege escalation that deserves a real
 * flow), and the caller must hold org:admin. The check here only spares a
 * non-admin a round trip.
 *
 * Honest scope: a simplified invite. Production would email a single-use
 * invitation and let the invitee set their own password.
 */
export async function createUserAction(
  _prev: MemberActionResult,
  formData: FormData
): Promise<MemberActionResult> {
  if (!(await isAdmin())) return { error: "Only an admin can add members." };

  const email = String(formData.get("email") ?? "").trim().toLowerCase();
  const password = String(formData.get("password") ?? "");
  if (!email || !password) return { error: "Email and password are required." };

  try {
    await addMember(email, password);
  } catch (e) {
    return { error: message(e) };
  }
  revalidatePath("/members");
  return { ok: `Added ${email} as a reviewer.` };
}

/**
 * Remove a member from the admin's own org.
 *
 * The API holds the guards: the target must belong to the caller's org (another
 * tenant's user is reported as missing), must not be the caller, and must not
 * be an admin -- an org keeps at least one admin by only ever removing
 * reviewers.
 */
export async function removeUserAction(
  _prev: MemberActionResult,
  formData: FormData
): Promise<MemberActionResult> {
  if (!(await isAdmin())) return { error: "Only an admin can remove members." };

  const email = String(formData.get("email") ?? "").trim().toLowerCase();
  try {
    await removeMember(email);
  } catch (e) {
    return { error: message(e) };
  }
  revalidatePath("/members");
  return { ok: `Removed ${email}.` };
}
