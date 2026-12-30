import { readFileSync } from "node:fs";
import { defineConfig } from "vitest/config";
import { cloudflareTest } from "@cloudflare/vitest-plugin";

// schema.sql 을 그대로 테스트 D1 에 적용한다 (스키마 사본을 따로 두지 않으려고).
// 주석(-- ...)을 걷어 낸 뒤 ';' 로 문장을 나눈다.
const queries = readFileSync(new URL("./schema.sql", import.meta.url), "utf8")
  .replace(/--.*$/gm, "")
  .split(";")
  .map((s) => s.replace(/\s+/g, " ").trim())
  .filter(Boolean);

export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.toml" },
      miniflare: {
        // 비밀값은 wrangler.toml 에 없으므로 테스트용 값을 여기서 넣는다.
        bindings: {
          COOKIE_SECRET: "test-cookie-secret",
          ADMIN_TOKEN: "test-admin-token",
          VAPID_PUBLIC_KEY: "test-vapid-public",
          RESEND_API_KEY: "test-resend-key",
          SCHEMA_QUERIES: queries,
          SIGNUP: "open", // 닫힌 상태는 closed.test.ts 에서 따로 본다
        },
      },
    }),
  ],
  test: { setupFiles: ["./test/setup.ts"] },
});
