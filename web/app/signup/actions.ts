"use server";

import { signIn } from "@/auth";
import { signupUser } from "@/lib/users";

export interface SignupResult {
  error?: string;
}

/**
 * Register a new account.
 *
 * A registering user founds their own organisation and becomes its admin, so
 * they start with an empty review queue -- they see their own org's exceptions,
 * never anyone else's. (The sample queue belongs to the demo org; sign in with a
 * demo account to explore it.) The API creates the account and enforces the
 * rules -- a taken email, a password it cannot accept -- and its message is
 * what the form shows.
 *
 * Honest scope: no email verification, no password reset, no org naming. Those
 * are production flows this skeleton leaves out.
 */
export async function signupAction(
  _prev: SignupResult,
  formData: FormData
): Promise<SignupResult> {
  const email = String(formData.get("email") ?? "").trim().toLowerCase();
  const password = String(formData.get("password") ?? "");

  if (!email || !password) return { error: "Email and password are required." };

  const result = await signupUser(email, password);
  if ("error" in result) return { error: result.error };

  await signIn("credentials", { email, password, redirectTo: "/" });
  return {};
}
