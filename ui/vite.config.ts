import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../council/web", emptyOutDir: true, assetsInlineLimit: 0 },
});
