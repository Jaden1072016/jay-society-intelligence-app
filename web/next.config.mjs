/** Static export: FastAPI serves web/out. No server runtime, no secrets in the frontend. */
const config = {
  output: "export",
  images: { unoptimized: true },
  poweredByHeader: false,
  reactStrictMode: true,
};
export default config;
