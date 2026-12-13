/**
 * The login cookie. Server-side only: page JavaScript never sees the token.
 *
 * - httpOnly: scripts can't read it, so an XSS bug can't steal the session.
 * - SameSite=Lax: other sites can't make the browser send it with a POST,
 *   which is what protects the cookie-authenticated API from CSRF.
 * - Secure in production (HTTPS only); plain HTTP is allowed on localhost.
 * - "Keep me logged in": a 30-day cookie. Otherwise a session cookie that
 *   the browser drops when it closes (and the API ends after 12 hours).
 *
 * The token itself is random; the API stores only its SHA-256 hash.
 */
import { cookies } from "next/headers";
import { SESSION_COOKIE } from "./auth-paths";

export async function sessionToken(): Promise<string | undefined> {
  return (await cookies()).get(SESSION_COOKIE)?.value;
}

export async function saveSession(token: string, expiresAt: string, remember: boolean): Promise<void> {
  (await cookies()).set(SESSION_COOKIE, token, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    ...(remember ? { expires: new Date(expiresAt) } : {}),
  });
}

export async function clearSession(): Promise<void> {
  (await cookies()).delete(SESSION_COOKIE);
}
