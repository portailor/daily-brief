/// <reference types="vite/client" />
import { describe, it, expect, beforeEach } from "vitest";
import { env } from "cloudflare:workers";
import worker from "../src/index";

const e = env as any;
const SUB = { endpoint: "https://push.example.com/abc", keys: { p256dh: "P".repeat(20), auth: "A".repeat(10) } };

const call = (path: string, init: RequestInit = {}) =>
  worker.fetch(new Request("https://sejulbrief.com" + path, init), e, {} as any);
const postSub = (body: unknown, cookie?: string) =>
  call("/api/push/subscribe", {
    method: "POST", body: typeof body === "string" ? body : JSON.stringify({ subscription: body }),
    headers: { "content-type": "application/json", ...(cookie ? { cookie } : {}) },
  });
const cookieOf = (r: Response) => r.headers.get("set-cookie")!.split(";")[0];
const count = async (t: string) => (await e.DB.prepare(`SELECT COUNT(*) n FROM ${t}`).first()).n;

beforeEach(async () => {
  await e.DB.batch([e.DB.prepare("DELETE FROM subscribers"), e.DB.prepare("DELETE FROM devices")]);
});

describe("push", () => {
  it("test_push_subscribe_creates_subscriber_and_device", async () => {
    const r = await postSub(SUB);
    expect(r.status).toBe(200);
    expect(await r.json()).toEqual({ ok: true });
    expect(r.headers.get("set-cookie")).toMatch(/^db3_dev=/);
    const s = await e.DB.prepare("SELECT * FROM subscribers").first();
    expect(s.email).toBeNull();
    expect(s.unlimited).toBe(0);
    expect(s.active).toBe(1);
    expect(s.key).toHaveLength(43);
    expect(JSON.parse(s.push_json)).toEqual(SUB);
    expect(await count("devices")).toBe(1);
  });

  it("test_push_subscribe_with_cookie_updates_same_subscriber", async () => {
    const c = cookieOf(await postSub(SUB));
    const next = { ...SUB, endpoint: "https://push.example.com/new" };
    const r = await postSub(next, c);
    expect(r.status).toBe(200);
    expect(await count("subscribers")).toBe(1);
    expect(await count("devices")).toBe(1);
    const s = await e.DB.prepare("SELECT push_json FROM subscribers").first();
    expect(JSON.parse(s.push_json).endpoint).toBe("https://push.example.com/new");
  });

  it("test_push_unsubscribe_deletes_push_only_subscriber", async () => {
    const c = cookieOf(await postSub(SUB));
    const r = await call("/api/push/unsubscribe", { method: "POST", headers: { cookie: c } });
    expect(r.status).toBe(200);
    expect(await count("subscribers")).toBe(0);
    expect(await count("devices")).toBe(0);
  });

  it("test_push_unsubscribe_deletes_rejections", async () => {
    const c = cookieOf(await postSub(SUB));
    const s = await e.DB.prepare("SELECT id FROM subscribers").first();
    await e.DB.prepare("DELETE FROM rejections").run();
    await e.DB.prepare("INSERT INTO rejections VALUES (?, '2026-12-17', 4)").bind(s.id).run();
    await e.DB.prepare("INSERT INTO rejections VALUES ('other', '2026-12-17', 4)").run();
    await call("/api/push/unsubscribe", { method: "POST", headers: { cookie: c } });
    expect((await e.DB.prepare("SELECT subscriber_id FROM rejections").all()).results).toEqual([{ subscriber_id: "other" }]);
  });

  it("test_push_unsubscribe_keeps_email_subscriber", async () => {
    const c = cookieOf(await postSub(SUB));
    await e.DB.prepare("UPDATE subscribers SET email='a@b.c', email_status='active'").run();
    const r = await call("/api/push/unsubscribe", { method: "POST", headers: { cookie: c } });
    expect(r.status).toBe(200);
    const s = await e.DB.prepare("SELECT push_json FROM subscribers").first();
    expect(s.push_json).toBeNull();
    expect(await count("devices")).toBe(1);
  });

  it("test_push_unsubscribe_keeps_unlimited_subscriber", async () => {
    const c = cookieOf(await postSub(SUB));
    await e.DB.prepare("UPDATE subscribers SET unlimited=1, name='친구'").run();
    const r = await call("/api/push/unsubscribe", { method: "POST", headers: { cookie: c } });
    expect(r.status).toBe(200);
    expect(await count("subscribers")).toBe(1);
    expect(await count("devices")).toBe(1);
    expect((await e.DB.prepare("SELECT push_json FROM subscribers").first()).push_json).toBeNull();
  });

  it("test_push_unsubscribe_without_cookie_401", async () => {
    await postSub(SUB);
    const r = await call("/api/push/unsubscribe", { method: "POST" });
    expect(r.status).toBe(401);
    expect(await count("subscribers")).toBe(1);
    expect((await e.DB.prepare("SELECT push_json FROM subscribers").first()).push_json).not.toBeNull();
  });

  it("test_push_subscribe_rejects_malformed_json", async () => {
    const bad: unknown[] = [
      "not json{", "null", "[]", JSON.stringify({}), JSON.stringify({ subscription: "x" }),
      { keys: SUB.keys }, { endpoint: "http://push.example.com/a", keys: SUB.keys },
      { endpoint: "not a url", keys: SUB.keys }, { endpoint: SUB.endpoint },
      { endpoint: SUB.endpoint, keys: { p256dh: "x" } }, { endpoint: SUB.endpoint, keys: { p256dh: 1, auth: "a" } },
    ];
    for (const b of bad) {
      const r = await postSub(b);
      expect(r.status, JSON.stringify(b)).toBe(400);
    }
    expect(await count("subscribers")).toBe(0);
    expect(await count("devices")).toBe(0);
  });

  it("test_vapid_returns_public_key", async () => {
    const r = await call("/vapid");
    expect(await r.json()).toEqual({ key: "test-vapid-public" });
  });

  // vitest 플러그인은 [assets] 를 서빙하지 않아(ASSETS 바인딩 없음) 파일 내용을 직접 읽어 확인한다.
  // 실제 Content-Type 은 wrangler dev 로 따로 확인한다 (보고서 참고).
  it("test_manifest_and_sw_served", async () => {
    const files = import.meta.glob("../public/*", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
    const names = Object.keys(files).map((k) => k.split("/").pop());
    expect(names).toEqual(expect.arrayContaining(["manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png"]));
    const j = JSON.parse(files["../public/manifest.webmanifest"]);
    expect(j.display).toBe("standalone");
    expect(j.name).toBe("세줄브리프");
    expect(j.short_name).toBe("브리프3");
    expect(j.start_url).toBe("/");
    expect(j.icons.map((i: any) => i.sizes)).toEqual(["192x192", "512x512"]);
    const sw = files["../public/sw.js"];
    expect(sw).toContain('addEventListener("push"');
    expect(sw).toContain('addEventListener("notificationclick"');
  });

  it("test_intro_and_ios_pages", async () => {
    const t = await (await call("/")).text();
    expect(t).toContain("월~토 아침 7시 반쯤, 경제 3줄 브리핑");
    expect(t).toContain('href="/sample">샘플 보기</a>');
    expect(t).toContain("다음 브리핑부터 받아요");
    expect(t).not.toContain("내일 아침부터");
    expect(t).toContain("🔔 휴대폰 알림으로 받기");
    expect(t).toContain("✉ 메일로 받기");
    expect(t).toContain('action="/api/email/subscribe"');
    expect(t).toContain("알림 끄기");
    expect(t).toContain("/ios");
    expect(t).toContain("manifest.webmanifest");
    const ios = await call("/ios");
    expect(ios.status).toBe(200);
    expect(await ios.text()).toContain("홈 화면에 추가");
  });
});
