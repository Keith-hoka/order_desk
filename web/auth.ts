/**
 * Full Auth.js config: the edge-safe base plus the providers.
 *
 * Both providers ask the API (which owns accounts) who the person is, so this
 * module is for the Node runtime -- route handlers, server components, server
 * actions -- never middleware. Middleware imports auth.config.ts.
 *
 * Single sign-on is one generic OIDC provider for the deployment, on when
 * AUTH_OIDC_ISSUER, AUTH_OIDC_ID and AUTH_OIDC_SECRET are all set. Password
 * sign-in stays either way.
 */
import NextAuth from "next-auth";
import type { Provider } from "next-auth/providers";
import Credentials from "next-auth/providers/credentials";
import { authConfig } from "./auth.config";
import { clientAddress, ssoUser, verifyUser } from "@/lib/users";

const { AUTH_OIDC_ISSUER, AUTH_OIDC_ID, AUTH_OIDC_SECRET } = process.env;

export const ssoEnabled = Boolean(AUTH_OIDC_ISSUER && AUTH_OIDC_ID && AUTH_OIDC_SECRET);
export const ssoName = process.env.AUTH_OIDC_NAME ?? "single sign-on";

const providers: Provider[] = [
  Credentials({
    credentials: {
      email: { label: "Email", type: "email" },
      password: { label: "Password", type: "password" },
    },
    authorize: async (credentials, request) => {
      const email = credentials?.email as string | undefined;
      const password = credentials?.password as string | undefined;
      if (!email || !password) return null;
      // the API counts wrong passwords per source as well as per address
      const client = clientAddress(request.headers.get("x-forwarded-for"));
      const user = await verifyUser(email, password, client);
      if (!user) return null;
      return { id: user.email, email: user.email, orgId: user.orgId, role: user.role };
    },
  }),
];

if (ssoEnabled) {
  providers.push({
    id: "oidc",
    name: ssoName,
    type: "oidc",
    issuer: AUTH_OIDC_ISSUER,
    clientId: AUTH_OIDC_ID,
    clientSecret: AUTH_OIDC_SECRET,
  });
}

export const { handlers, auth, signIn, signOut } = NextAuth({
  ...authConfig,
  providers,
  callbacks: {
    ...authConfig.callbacks,
    /**
     * A single-sign-on identity becomes one of our users here, or is turned
     * away with the API's reason. The org and role are put on the user object
     * the jwt callback reads, exactly as the password path does.
     */
    async signIn({ user, account, profile }) {
      if (account?.provider !== "oidc") return true;
      const result = await ssoUser({
        issuer: AUTH_OIDC_ISSUER as string,
        subject: account.providerAccountId,
        email: String(profile?.email ?? ""),
        emailVerified: profile?.email_verified === true,
      });
      if ("error" in result) {
        return `/login?error=sso&reason=${encodeURIComponent(result.error)}`;
      }
      Object.assign(user, {
        email: result.user.email,
        orgId: result.user.orgId,
        role: result.user.role,
      });
      return true;
    },
  },
});
