import { defineConfig } from "vitest/config";
import { svelte } from "@sveltejs/vite-plugin-svelte";

export default defineConfig({
  plugins: [svelte()],
  resolve: { conditions: ["browser"] },   // Svelte's client build, as in the app
  test: { environment: "jsdom", include: ["test/**/*.test.js"] },
});
