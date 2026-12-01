import NextAuth from "next-auth";
import { authConfig } from "./auth.config";

// authConfig has no providers and no database imports: only the session check.
const { auth } = NextAuth(authConfig);

// Next.js finds the proxy by this name; a destructured export is not seen.
export { auth as proxy };

export const config = {
  matcher: ["/((?!api/auth|login|signup|_next/static|_next/image|favicon.ico).*)"],
};
