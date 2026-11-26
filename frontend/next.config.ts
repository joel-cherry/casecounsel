import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The browser talks to the FastAPI backend directly (NEXT_PUBLIC_API_URL); Next.js only serves the pages.
  reactStrictMode: true,
  devIndicators: false, // the floating Next.js badge covers page content
};

export default nextConfig;
