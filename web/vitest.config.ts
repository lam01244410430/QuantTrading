import { defineConfig } from "vitest/config";
import path from "node:path";

export default defineConfig({
  test: {
    environment: "node",
    include: [
      "tests/**/*.test.ts", "src/components/knowledge-panel.test.tsx",
      "src/components/ops-alerts-panel.test.tsx", "src/components/stream-health-panel.test.tsx",
    ],
    exclude: ["e2e/**", "node_modules/**"],
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
