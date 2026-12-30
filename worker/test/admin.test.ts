/// <reference types="vite/client" />
import { describe, it, expect, beforeEach } from "vitest";
import { env } from "cloudflare:workers";
import worker from "../src/index";

const e = env as any;
const AUTH = { authorization: `Bearer ${e.ADMIN_TOKEN}` };
const call = (path: string, init: RequestInit = {}, env2: any = e) =>
  worker.fetch(new Request("https://sejulbrief.com" + path, init), env2, {} as any);
const admin = (path: string, method = "GET", body?: unknown, headers: Record<string, string> = {}) =>
  call(path, {
    method, headers: { ...AUTH, ...headers },
    body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
  });
const put = (date: string, html: string, build = "b1") =>
  admin(`/admin/report/${date}`, "PUT", html, { "x-build-id": build });
const count = async (t: string) => (await e.DB.prepare(`SELECT COUNT(*) n FROM ${t}`).first()).n;
const iso = (msAgo: number) => new Date(Date.now() - msAgo).toISOString();
const H = 3600 * 1000;

async function sub(o: Record<string, unknown>) {
  const s = { id: crypto.randomUUID(), key: crypto.randomUUID().replace(/-/g, "").padEnd(43, "x"),
    email: null, email_status: null, push_json: null, name: null, unlimited: 0, active: 1,
    created_at: new Date().toISOString(), ...o };
  await e.DB.prepare("INSERT INTO subscribers (id,key,email,email_status,push_json,name,unlimited,active,created_at) VALUES (?,?,?,?,?,?,?,?,?)")
    .bind(s.id, s.key, s.email, s.email_status, s.push_json, s.name, s.unlimited, s.active, s.created_at).run();
  return s as any;
}

beforeEach(async () => {
  await e.DB.batch(["subscribers", "devices", "tokens", "rejections", "sends", "rate_limits"]
    .map((t) => e.DB.prepare(`DELETE FROM ${t}`)));
  for (const k of (await e.REPORTS.list()).keys) await e.REPORTS.delete(k.name);
});

describe("admin auth", () => {
  it("test_admin_requires_token", async () => {
    for (const h of [{} as Record<string, string>, { authorization: "Bearer wrong" }, { authorization: "Basic test-admin-token" }]) {
      const r = await call("/admin/recipients", { headers: h });
      expect(r.status).toBe(401);
      expect(await r.text()).toBe("");
    }
    expect((await admin("/admin/recipients")).status).toBe(200);
    expect((await admin("/admin/recipients")).headers.get("cache-control")).toBe("no-store");
  });

  it("test_empty_admin_token_refuses_everything", async () => {
    const e2 = { ...e, ADMIN_TOKEN: "" };
    for (const h of [{} as Record<string, string>, { authorization: "Bearer " }, { authorization: "Bearer test-admin-token" }]) {
      expect((await call("/admin/recipients", { headers: h }, e2)).status).toBe(401);
    }
  });
});

describe("admin report upload", () => {
  it("test_upload_report_updates_index_sorted_unique", async () => {
    expect((await put("2026-12-17", "<p>17</p>", "b17")).status).toBe(200);
    expect((await put("2026-12-15", "<p>15</p>")).status).toBe(200);
    expect((await put("2026-12-17", "<p>17b</p>", "b17b")).status).toBe(200);
    expect(JSON.parse((await e.REPORTS.get("index"))!)).toEqual(["2026-12-15", "2026-12-17"]);
    expect(await e.REPORTS.get("report:2026-12-17")).toBe("<p>17b</p>");
    const b = await admin("/admin/report/2026-12-17/build");
    expect(await b.json()).toEqual({ build_id: "b17b" });
    expect((await admin("/admin/report/2026-12-01/build")).status).toBe(404);
  });

  it("test_upload_validates_input", async () => {
    expect((await put("2026-13-40x", "x")).status).toBe(400);
    expect((await put("2026-12-17", "x", "")).status).toBe(400);
    expect((await put("2026-12-17", "x", "a b/c")).status).toBe(400);
    expect((await put("2026-12-17", "x", "a".repeat(101))).status).toBe(400);
    expect((await admin("/admin/report/2026-12-17", "PUT", "x")).status).toBe(400); // 헤더 없음
    expect(await e.REPORTS.get("report:2026-12-17")).toBeNull();
  });

  it("test_upload_over_5mb_is_413", async () => {
    const big = "a".repeat(5 * 1024 * 1024 + 1);
    expect((await put("2026-12-17", big)).status).toBe(413);
    const lie = await call("/admin/report/2026-12-17", {
      method: "PUT", headers: { ...AUTH, "x-build-id": "b", "content-length": String(6 * 1024 * 1024) }, body: "x",
    });
    expect(lie.status).toBe(413);
    expect(await e.REPORTS.get("report:2026-12-17")).toBeNull();
    expect((await put("2026-12-17", "a".repeat(5 * 1024 * 1024))).status).toBe(200);
  });
});

describe("admin recipients", () => {
  it("test_recipients_excludes_pending_and_vip", async () => {
    const push = { endpoint: "https://p.example/1" };
    const a = await sub({ push_json: JSON.stringify(push) });
    const b = await sub({ email: "b@x.com", email_status: "active" });
    const c = await sub({ email: "c@x.com", email_status: "pending", active: 0 });
    const d = await sub({ email: "d@x.com", email_status: "pending", push_json: JSON.stringify(push) });
    await sub({ name: "친구", unlimited: 1, push_json: JSON.stringify(push), email: "v@x.com", email_status: "active" });
    await sub({}); // 보낼 곳 없음
    await sub({ email: "e@x.com", email_status: "active", active: 0 });
    await e.DB.prepare("INSERT INTO tokens VALUES (?,?,?,?)").bind("unsub-b", b.id, "unsubscribe", "9999-12-31T00:00:00Z").run();
    const list = (await (await admin("/admin/recipients")).json()) as any[];
    const by = Object.fromEntries(list.map((x) => [x.id, x]));
    expect(Object.keys(by).sort()).toEqual([a.id, b.id, d.id].sort());
    expect(by[a.id]).toEqual({ id: a.id, key: a.key, email: null, push, unsubscribe_token: null });
    expect(by[b.id]).toEqual({ id: b.id, key: b.key, email: "b@x.com", push: null, unsubscribe_token: "unsub-b" });
    expect(by[d.id].email).toBeNull(); // 메일 확인 전이면 메일 없음
    expect(by[d.id].push).toEqual(push);
    expect(by[c.id]).toBeUndefined();
  });
});

describe("admin sent", () => {
  it("test_sent_guard_roundtrip", async () => {
    expect(await (await admin("/admin/sent/2026-12-18")).json()).toEqual({ sent: false });
    expect((await admin("/admin/sent/2026-12-18", "POST")).status).toBe(200);
    expect((await admin("/admin/sent/2026-12-18", "POST")).status).toBe(200); // 두 번째도 오류 없음
    expect(await (await admin("/admin/sent/2026-12-18")).json()).toEqual({ sent: true });
    expect((await admin("/admin/sent/nope", "POST")).status).toBe(400);
  });

  it("test_sent_runs_housekeeping", async () => {
    const oldPending = await sub({ email: "o@x.com", email_status: "pending", active: 0, created_at: iso(49 * H) });
    const newPending = await sub({ email: "n@x.com", email_status: "pending", active: 0, created_at: iso(1 * H) });
    const live = await sub({ email: "l@x.com", email_status: "active", created_at: iso(900 * H) });
    for (const s of [oldPending, newPending, live]) {
      await e.DB.prepare("INSERT INTO devices VALUES (?,?,?,?)").bind(crypto.randomUUID(), s.id, iso(0), iso(0)).run();
    }
    const ins = (t: string, s: any, p: string, exp: string) =>
      e.DB.prepare("INSERT INTO tokens VALUES (?,?,?,?)").bind(t, s.id, p, exp).run();
    await ins("t-old", oldPending, "confirm", iso(-H));
    await ins("t-new", newPending, "confirm", iso(-H));
    await ins("t-expired", live, "recover", iso(1000));
    await ins("t-never", live, "unsubscribe", "9999-12-31T00:00:00Z");
    for (const [k, ago] of [["old", 25 * H], ["fresh", 1 * H]] as const) {
      await e.DB.prepare("INSERT INTO rate_limits VALUES (?,?,?)").bind(k, 1, iso(ago)).run();
    }
    const day = (ago: number) => iso(ago).slice(0, 10);
    for (const [d, ago] of [["old", 31 * 24 * H], ["new", 2 * 24 * H]] as const) {
      await e.DB.prepare("INSERT INTO rejections VALUES (?,?,?)").bind("r-" + d, day(ago), 3).run();
    }
    expect((await admin("/admin/sent/2026-12-18", "POST")).status).toBe(200);

    const ids = async (q: string) => (await e.DB.prepare(q).all()).results.map((r: any) => Object.values(r)[0]).sort();
    expect(await ids("SELECT id FROM subscribers")).toEqual([newPending.id, live.id].sort());
    expect(await ids("SELECT subscriber_id FROM devices")).toEqual([newPending.id, live.id].sort());
    expect(await ids("SELECT token FROM tokens")).toEqual(["t-never", "t-new"]);
    expect(await ids("SELECT key FROM rate_limits")).toEqual(["fresh"]);
    expect(await ids("SELECT subscriber_id FROM rejections")).toEqual(["r-new"]);
    expect(await count("sends")).toBe(1);
  });

  it("test_sent_clears_stale_pending_email_on_push_subscriber", async () => {
    const push = JSON.stringify({ endpoint: "https://p.example/1" });
    const stale = await sub({ push_json: push, email: "s@x.com", email_status: "pending" });
    const waiting = await sub({ push_json: push, email: "w@x.com", email_status: "pending" });
    const expired = await sub({ push_json: push, email: "e@x.com", email_status: "pending" });
    const confirmed = await sub({ push_json: push, email: "c@x.com", email_status: "active" });
    const ins = (t: string, s: any, exp: string) =>
      e.DB.prepare("INSERT INTO tokens VALUES (?,?,?,?)").bind(t, s.id, "confirm", exp).run();
    await ins("t-live", waiting, iso(-H));
    await ins("t-dead", expired, iso(H));
    expect((await admin("/admin/sent/2026-12-18", "POST")).status).toBe(200);
    const row = (s: any) => e.DB.prepare("SELECT email, email_status, push_json, active FROM subscribers WHERE id = ?")
      .bind(s.id).first();
    for (const s of [stale, expired]) {
      expect(await row(s)).toEqual({ email: null, email_status: null, push_json: push, active: 1 });
    }
    expect(await row(waiting)).toMatchObject({ email: "w@x.com", email_status: "pending" });
    expect(await row(confirmed)).toMatchObject({ email: "c@x.com", email_status: "active" });
  });
});

describe("admin vip / revoke / push-gone / alerts", () => {
  it("test_vip_creates_unlimited_subscriber", async () => {
    const r = await admin("/admin/vip", "POST", { name: "친구A" });
    const { id, key } = (await r.json()) as any;
    expect(key).toHaveLength(43);
    const s = await e.DB.prepare("SELECT * FROM subscribers WHERE id = ?").bind(id).first();
    expect(s).toMatchObject({ key, name: "친구A", unlimited: 1, active: 1, email: null, push_json: null });
    for (const bad of [{}, { name: "" }, { name: 5 }, { name: "a".repeat(41) }]) {
      expect((await admin("/admin/vip", "POST", bad)).status).toBe(400);
    }
    expect((await admin("/admin/vip", "POST", "not json")).status).toBe(400);
  });

  it("test_revoke_rotates_key_and_drops_devices", async () => {
    const s = await sub({ email: "a@x.com", email_status: "active" });
    for (let i = 0; i < 2; i++) {
      await e.DB.prepare("INSERT INTO devices VALUES (?,?,?,?)").bind(crypto.randomUUID(), s.id, iso(0), iso(0)).run();
    }
    const r = await admin("/admin/revoke", "POST", { id: s.id });
    const { key } = (await r.json()) as any;
    expect(key).toHaveLength(43);
    expect(key).not.toBe(s.key);
    expect((await e.DB.prepare("SELECT key FROM subscribers WHERE id = ?").bind(s.id).first()).key).toBe(key);
    expect(await count("devices")).toBe(0);
    expect((await admin("/admin/revoke", "POST", { id: "nope" })).status).toBe(404);
    expect((await admin("/admin/revoke", "POST", {})).status).toBe(400);
  });

  it("test_alerts_threshold_3", async () => {
    const vip = await sub({ name: "친구", unlimited: 1 });
    const gen = await sub({});
    const low = await sub({});
    const ins = (s: any, day: string, n: number) =>
      e.DB.prepare("INSERT INTO rejections VALUES (?,?,?)").bind(s.id, day, n).run();
    await ins(vip, "2026-12-18", 3); await ins(gen, "2026-12-18", 7); await ins(low, "2026-12-18", 2);
    await ins(gen, "2026-12-17", 9);
    const list = (await (await admin("/admin/alerts/2026-12-18")).json()) as any[];
    expect(list.sort((a, b) => a.count - b.count)).toEqual([
      { id: vip.id, name: "친구", count: 3 }, { id: gen.id, name: null, count: 7 },
    ]);
    expect((await admin("/admin/alerts/bad")).status).toBe(400);
  });

  it("test_push_gone_deletes_plain_keeps_vip_and_email", async () => {
    const push = JSON.stringify({ endpoint: "https://p.example/1" });
    const plain = await sub({ push_json: push });
    const mailed = await sub({ push_json: push, email: "m@x.com", email_status: "active" });
    const vip = await sub({ push_json: push, name: "친구", unlimited: 1 });
    for (const s of [plain, mailed, vip]) {
      await e.DB.prepare("INSERT INTO devices VALUES (?,?,?,?)").bind(crypto.randomUUID(), s.id, iso(0), iso(0)).run();
    }
    await e.DB.prepare("INSERT INTO tokens VALUES (?,?,?,?)").bind("tp", plain.id, "recover", iso(-H)).run();
    const r = await admin("/admin/push-gone", "POST", { ids: [plain.id, mailed.id, vip.id, "unknown"] });
    expect(r.status).toBe(200);
    expect(await e.DB.prepare("SELECT 1 FROM subscribers WHERE id = ?").bind(plain.id).first()).toBeNull();
    expect(await count("tokens")).toBe(0);
    expect(await count("devices")).toBe(2);
    for (const s of [mailed, vip]) {
      const row = await e.DB.prepare("SELECT push_json, key FROM subscribers WHERE id = ?").bind(s.id).first();
      expect(row.push_json).toBeNull();
      expect(row.key).toBe(s.key);
    }
    expect((await admin("/admin/push-gone", "POST", { ids: "x" })).status).toBe(400);
    expect((await admin("/admin/push-gone", "POST", { ids: [1] })).status).toBe(400);
    expect((await admin("/admin/push-gone", "POST", { ids: Array(1001).fill("a") })).status).toBe(400);
  });
});

describe("privacy page", () => {
  it("test_privacy_page_public_and_mentions_contact", async () => {
    const r = await call("/privacy");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toMatch(/text\/html/);
    const t = await r.text();
    for (const w of ["contact@sejulbrief.com", "Cloudflare", "Resend", "메일 주소", "푸시 구독 주소", "기기 식별값",
      "확인하지 않은 신청과 신청 횟수 기록은 며칠 안에 지워요", "GitHub", "브라우저 회사의 푸시 서비스", "viewport",
      // 법 제30조·시행령 제31조가 요구하는 항목
      "보관과 삭제", "해외 이전", "해외 이전을 원하지 않으면", "쿠키", "안전하게 지키는 방법", "내 정보에 대한 권리",
      "세줄브리프 개인정보 담당"]) {
      expect(t).toContain(w);
    }
    expect(t).not.toContain("48시간"); // 정리는 발송일에만 돌아 정확한 시간을 약속할 수 없다
    expect(t).not.toContain("매일");
  });

  it("test_intro_footer_links_privacy", async () => {
    expect(await (await call("/")).text()).toContain('href="/privacy"');
  });
});
