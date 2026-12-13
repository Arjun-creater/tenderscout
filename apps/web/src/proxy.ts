/**
 * Runs before every page request (Next.js 16 renamed "middleware" to
 * "proxy"). An optimistic check only: no cookie, no page; it sends the person
 * to /login and remembers where they were going.
 *
 * It doesn't check the token with the API (that would add a call to every
 * request, prefetches included). The API checks every request itself, and
 * lib/api/server.ts sends a stale cookie to /login too.
 */
import { NextResponse, type NextRequest } from "next/server";
import { isPublicPath, SESSION_COOKIE } from "@/lib/auth-paths";

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (isPublicPath(pathname) || request.cookies.has(SESSION_COOKIE)) return NextResponse.next();
  const login = new URL("/login", request.url);
  if (pathname !== "/") login.searchParams.set("next", `${pathname}${search}`);
  return NextResponse.redirect(login);
}

export const config = {
  // Not for /api (the API checks its own requests), build files or the favicon.
  matcher: ["/((?!api/|_next/static|_next/image|favicon.ico).*)"],
};
