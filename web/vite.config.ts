// Two pages: the public landing (index.html) and the operator console (console.html).
// FastAPI serves the built HTML (injecting a CSP nonce and the page config) and /assets.
// Leaflet stays on its pinned CDN with SRI (spec): code uses window.L, types come from @types/leaflet.
import { resolve } from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const here = import.meta.dirname;
const BACKEND = "http://127.0.0.1:8000";

/** Dev only: fill <!--rs:head--> like app/web.py does, from the running backend's /api/config. */
function devHead(): Plugin {
  return {
    name: "reliefswarm-dev-head",
    apply: "serve",
    async transformIndexHtml(html, ctx) {
      const res = await fetch(`${BACKEND}/api/config`).catch(() => null);
      if (!res?.ok) throw new Error(`start the API first: uv run uvicorn app.api:create_app --factory (${BACKEND})`);
      const { leaflet, ...config } = await res.json();
      const tags = [`<script type="application/json" id="config">${JSON.stringify(config).replace(/</g, "\\u003c")}</script>`];
      if (ctx.path.startsWith("/console")) {
        tags.push(`<link rel="stylesheet" href="${leaflet.css}" integrity="${leaflet.cssSri}" crossorigin="anonymous">`);
        tags.push(`<script src="${leaflet.js}" integrity="${leaflet.jsSri}" crossorigin="anonymous" defer></script>`);
      }
      return html.replace("<!--rs:head-->", tags.join("\n"));
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), devHead()],
  resolve: { alias: { "@": resolve(here, "src") } },
  input: {
    landing: resolve(here, "index.html"),
    console: resolve(here, "console.html"),
  },
  build: {
    outDir: "dist",
    assetsDir: "assets",
    sourcemap: false,
  },
  server: {
    // `npm run dev` proxies the API to a local `uvicorn app.api:create_app --factory`.
    proxy: { "/api": BACKEND, "/healthz": BACKEND },
  },
});
