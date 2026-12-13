import type { NextConfig } from "next";

// Where the FastAPI app is, from this server. Read when the config loads: at
// `next dev` start, and at build time for the standalone Docker image.
const API_URL = process.env.API_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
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
