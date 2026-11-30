/**
 * Edge-safe Auth.js config (Phase 11, block B).
 *
 * Middleware runs on every request and only needs to read the session: its
 * shape, the callbacks and the sign-in page live here. The credentials
 * provider, which asks the API to check a password, is added in auth.ts and
 * runs only when someone actually signs in.
 */
import type { NextAuthConfig } from "next-auth";

export const authConfig = {
  session: { strategy: "jwt" },
  providers: [], // added in auth.ts (Node runtime only)
  pages: { signIn: "/login" },
  callbacks: {
    jwt({ token, user }) {
      if (user) {
        token.orgId = (user as { orgId: string }).orgId;
        token.role = (user as { role: string }).role;
      }
      return token;
    },
    session({ session, token }) {
      if (session.user) {
        (session.user as { orgId?: string }).orgId = token.orgId as string;
        (session.user as { role?: string }).role = token.role as string;
      }
      return session;
    },
    authorized({ auth }) {
      return !!auth?.user; // middleware: signed-in users only
    },
  },
} satisfies NextAuthConfig;
