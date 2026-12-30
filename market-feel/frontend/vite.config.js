import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5176,
    strictPort: true,
    proxy: {
      "/api": {
        target: process.env.VITE_DEV_BACKEND_URL || "http://127.0.0.1:8012",
        changeOrigin: true,
      },
      "/healthz": {
        target: process.env.VITE_DEV_BACKEND_URL || "http://127.0.0.1:8012",
        changeOrigin: true,
      },
    },
  },
});
