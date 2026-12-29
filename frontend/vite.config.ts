// Vite builds the window UI into frontend/dist, which the Python server serves.
// No dev server is used: the app always runs behind MAGPIE's own server
// (it needs the session cookie and the preview proxy).
import { defineConfig } from "vite";

export default defineConfig({
  // Vite 8 compiles TSX itself (Oxc); no React plugin needed for a production build.
  oxc: { jsx: { runtime: "automatic" } },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022", // Edge WebView2 is evergreen Chromium
    chunkSizeWarningLimit: 1200, // hls.js is ~500 kB on its own
  },
});
