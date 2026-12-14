import type { NextConfig } from "next";

// Where the FastAPI app is, from this server. Read when the config loads: at
// `next dev` start, and at build time for the standalone Docker image.
const API_URL = process.env.API_URL ?? "http://localhost:8000";

// Sent with every page. A full script CSP would need per-request nonces for
// Next.js's inline scripts; these directives are the ones that are safe with
// it and still stop clickjacking, plugin content and form or <base> hijacks.
// HSTS is set by the HTTPS proxy (deploy/Caddyfile), which owns TLS.
const SECURITY_HEADERS = [
  {
    key: "Content-Security-Policy",
    value: "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'",
  },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
];

const nextConfig: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: SECURITY_HEADERS }];
  },
  // A self-contained server in .next/standalone, for the Docker image.
  output: "standalone",
  // The browser calls the API as /api/... on this same origin, and Next.js
  // forwards the request. Same origin means the httpOnly session cookie set
  // at login goes along with every browser call (including the SSE stream),
  // with no CORS credentials and no token in page JavaScript.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/:path*` }];
  },
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
