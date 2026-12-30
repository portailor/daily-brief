import { env } from "cloudflare:workers";

// 테스트마다 격리된 저장소에 스키마를 한 번 적용한다. 이후 테스트에서 env.DB 를 바로 쓴다.
const e = env as unknown as { DB: D1Database; SCHEMA_QUERIES: string[] };
const existing = await e.DB.prepare("SELECT name FROM sqlite_master WHERE name='subscribers'").first();
if (!existing) {
  await e.DB.batch(e.SCHEMA_QUERIES.map((q) => e.DB.prepare(q)));
}
