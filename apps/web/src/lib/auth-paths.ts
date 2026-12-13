/** The login cookie's name; the API reads the same name (apps/api/auth.py). */
export const SESSION_COOKIE = "ts_session";

/** Pages anyone can open, logged in or not. Everything else needs a login. */
export const PUBLIC_PATHS = ["/login", "/signup", "/forgot-password", "/reset-password"];

export function isPublicPath(path: string): boolean {
  return PUBLIC_PATHS.some((p) => path === p || path.startsWith(`${p}/`));
}

/**
 * Where to go after logging in: the page the person first asked for, if it
 * is a path on this site. "//evil.example" or "https://..." would send them
 * to another site (an open redirect), so those fall back to the dashboard.
 */
export function safeNext(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return "/";
  return isPublicPath(next.split("?")[0]) ? "/" : next;
}
