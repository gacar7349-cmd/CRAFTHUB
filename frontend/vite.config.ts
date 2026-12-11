import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

function originsToHosts(rawOrigins: string): string[] {
  return rawOrigins
    .split(",")
    .map((origin) => origin.trim())
    .filter(Boolean)
    .flatMap((origin) => {
      try {
        return [new URL(origin).hostname];
      } catch {
        return [];
      }
    });
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const configuredHosts = originsToHosts(env.ALLOWED_ORIGINS ?? "");

  return {
    plugins: [react()],
    server: {
      // The leading dot allows changing Cloudflare Quick-Tunnel subdomains
      // without weakening Vite with allowedHosts: true.
      allowedHosts: ["localhost", "127.0.0.1", ".trycloudflare.com", ...configuredHosts],
      proxy: { "/api": { target: "http://localhost:8000", ws: true }, "/health": "http://localhost:8000" },
    },
  };
});
