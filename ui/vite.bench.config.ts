import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Configuração dedicada para compilar benches isolados de ui/bench/<lote>/ (F6.3, sondas da Onda 0)
export default defineConfig({
  plugins: [react(), tailwindcss()],
  clearScreen: false,
  resolve: {
    alias: {
      "@src": path.resolve(__dirname, "src"),
      "@bench": path.resolve(__dirname, "bench"),
      "react-dom/client": "react-dom/profiling",
    },
  },
  build: {
    sourcemap: false,
    minify: false,
  },
});
