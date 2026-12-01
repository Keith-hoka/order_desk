import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  experimental: {
    // uploads (documents, product lists) pass through the auth proxy, which
    // buffers only this much of a body; the API caps an upload at 25 MB
    proxyClientMaxBodySize: "30mb",
  },
};

export default nextConfig;
