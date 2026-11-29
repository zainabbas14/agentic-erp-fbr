import type { NextConfig } from "next";

// The browser only ever talks to this origin. /api/* is proxied to FastAPI, so the
// refresh-token cookie is first-party and httpOnly, and there is no CORS in the hot path.
const API = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

const config: NextConfig = {
  output: "standalone",
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API}/:path*` }];
  },
};

export default config;
