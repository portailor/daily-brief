import { describe, it, expect, beforeEach } from "vitest";
import { env } from "cloudflare:workers";
import worker from "../src/index";
import { handleSample, handleReport, kstToday } from "../src/gate";

const e = env as any;
const REPORT = "<html>REPORT-BODY-1217</html>";
const KEY = "K".repeat(43);

async function seed(opts: { unlimited?: number; email?: string | null; status?: string | null } = {}) {
  await e.DB.batch([
    e.DB.prepare("DELETE FROM subscribers"), e.DB.prepare("DELETE FROM devices"),
    e.DB.prepare("DELETE FROM rejections"),
  ]);
  await e.DB.prepare(
    "INSERT INTO subscribers (id, key, email, email_status, unlimited, active, created_at) VALUES (?,?,?,?,?,1,?)")
    .bind("s1", KEY, opts.email ?? null, opts.status ?? null, opts.unlimited ?? 0, "2026-12-17").run();
  await e.REPORTS.put("report:2026-12-17", REPORT);
  await e.REPORTS.put("index", JSON.stringify(["2026-12-17"]));
}
const get = (path: string, cookie?: string) =>
  worker.fetch(new Request("https://sejulbrief.com" + path, cookie ? { headers: { cookie } } : {}), e, {} as any);
const post = (path: string, k: string, cookie?: string) =>
  worker.fetch(new Request("https://sejulbrief.com" + path, {
    method: "POST", body: new URLSearchParams({ k }),
    headers: cookie ? { cookie } : {},
  }), e, {} as any);
const reg = (k = KEY) => post(`/r/2026-12-17?k=${k}`, k);
const cookieOf = (r: Response) => r.headers.get("set-cookie")!.split(";")[0];

beforeEach(async () => { await seed(); });

describe("gate", () => {
  it("test_first_two_devices_register", async () => {
    for (let i = 0; i < 2; i++) {
      const r = await reg();
      expect(r.status).toBe(303);
      expect(r.headers.get("location")).toBe("/r/2026-12-17");
      const sc = r.headers.get("set-cookie")!;
      expect(sc).toMatch(/^db3_dev=/);
      expect(sc).toContain("HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=34560000");
    }
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM devices").first()).n).toBe(2);
  });

  it("test_get_with_key_does_not_register", async () => {
    for (let i = 0; i < 2; i++) {
      const r = await get(`/r/2026-12-17?k=${KEY}`);
      expect(r.status).toBe(200);
      expect(r.headers.get("set-cookie")).toBeNull();
      const t = await r.text();
      expect(t).toContain("리포트를 여는 중이에요");
      expect(t).toContain("noscript");
      expect(t).not.toContain(KEY);
      expect(t).not.toContain("REPORT-BODY");
    }
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM devices").first()).n).toBe(0);
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM rejections").first()).n).toBe(0);
  });

  it("test_post_registers_and_redirects_303", async () => {
    const r = await reg();
    expect(r.status).toBe(303);
    expect(r.headers.get("location")).toBe("/r/2026-12-17");
    expect(r.headers.get("cache-control")).toBe("private, no-store");
    expect(r.headers.get("referrer-policy")).toBe("no-referrer");
    const rep = await get("/r/2026-12-17", cookieOf(r));
    expect(await rep.text()).toBe(REPORT);
  });

  it("test_third_device_rejected", async () => {
    await reg(); await reg();
    const r = await reg();
    expect(r.status).toBe(200);
    const t = await r.text();
    expect(t).toContain("이 링크는 이미 다른 기기에서 쓰이고 있어요.");
    expect(t).not.toContain(KEY);
    expect(t).not.toContain("REPORT-BODY");
    const c = await e.DB.prepare("SELECT day, count FROM rejections WHERE subscriber_id='s1'").first();
    expect(c.count).toBe(1);
    expect(c.day).toBe(kstToday());
  });

  it("rejection_hides_mail_button_without_email, shows with active email", async () => {
    await reg(); await reg();
    expect(await (await reg()).text()).not.toContain("메일로 확인");
    await seed({ email: "a@b.c", status: "active" });
    await reg(); await reg();
    expect(await (await reg()).text()).toContain("메일로 확인");
  });

  it("test_unlimited_key_never_blocks", async () => {
    await seed({ unlimited: 1 });
    for (let i = 0; i < 5; i++) expect((await reg()).status).toBe(303);
  });

  it("test_concurrent_registration_never_exceeds_two", async () => {
    await reg();
    await Promise.all([reg(), reg(), reg()]);
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM devices").first()).n).toBe(2);
  });

  it("post_with_bad_key_or_date", async () => {
    expect(await (await post("/r/2026-12-17", "x".repeat(43))).text()).not.toContain("REPORT-BODY");
    expect((await post("/r/2026-12-20", KEY)).status).toBe(404);
    await e.DB.prepare("UPDATE subscribers SET active=0").run();
    expect((await reg()).status).toBe(200);
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM devices").first()).n).toBe(0);
  });

  it("test_registered_cookie_opens_without_key", async () => {
    const c = cookieOf(await reg());
    const r = await get("/r/2026-12-17", c);
    expect(r.status).toBe(200);
    expect(await r.text()).toBe(REPORT);
    expect(r.headers.get("x-robots-tag")).toBe("noindex");
    expect(r.headers.get("cache-control")).toBe("private, no-store");
  });

  it("test_cookie_holder_with_key_redirected_to_clean_url", async () => {
    const c = cookieOf(await reg());
    const r = await get(`/r/2026-12-17?k=${KEY}&v=b1`, c);
    expect(r.status).toBe(303);
    expect(r.headers.get("location")).toBe("/r/2026-12-17");
    expect(r.headers.get("cache-control")).toBe("private, no-store");
    expect(r.headers.get("referrer-policy")).toBe("no-referrer");
    expect(await r.text()).not.toContain("REPORT-BODY");
    // 열쇠 없는 주소는 그대로 리포트
    expect(await (await get("/r/2026-12-17?v=b1", c)).text()).toBe(REPORT);
  });

  it("test_last_seen_write_failure_still_serves_report", async () => {
    const c = cookieOf(await reg());
    const db = {
      prepare: (sql: string) => sql.startsWith("UPDATE devices")
        ? { bind: () => ({ run: async () => { throw new Error("d1 write down"); } }) }
        : e.DB.prepare(sql),
    };
    const r = await worker.fetch(new Request("https://sejulbrief.com/r/2026-12-17", { headers: { cookie: c } }),
      { ...e, DB: db } as any, {} as any);
    expect(r.status).toBe(200);
    expect(await r.text()).toBe(REPORT);
  });

  it("test_rejection_page_links_sample", async () => {
    await reg(); await reg();
    expect(await (await reg()).text()).toContain('href="/sample">샘플 보기</a>');
  });

  it("test_inactive_subscriber_cookie_rejected", async () => {
    const c = cookieOf(await reg());
    await e.DB.prepare("UPDATE subscribers SET active=0").run();
    const r = await get("/r/2026-12-17", c);
    expect(r.status).toBe(200);
    const t = await r.text();
    expect(t).not.toContain("REPORT-BODY");
    expect(t).toContain("경제 브리핑");
  });

  it("test_bad_dates_404", async () => {
    for (const p of ["/r/2026-13-40", "/r/2026-12-20", "/r/..%2Fadmin", "/r/%E0%A4%A", "/r/../admin"]) {
      const r = await get(p); // 503 이면 처리기가 던진 것이라 여기서 실패한다
      expect(r.status).toBe(404);
      expect(await r.text()).not.toContain("REPORT-BODY");
    }
    for (const d of ["2026-13-40", "../admin", "", "%zz"]) {
      expect((await handleReport(new Request("https://sejulbrief.com/r/x"), e, d)).status).toBe(404);
    }
  });

  it("handler_failure_is_503", async () => {
    const broken = { ...e, REPORTS: { get: () => { throw new Error("kv down"); } } };
    const r = await worker.fetch(new Request("https://sejulbrief.com/r/2026-12-17"), broken as any, {} as any);
    expect(r.status).toBe(503);
  });

  it("test_no_key_no_cookie_shows_intro", async () => {
    const r = await get("/r/2026-12-17");
    expect(r.status).toBe(200);
    const t = await r.text();
    expect(t).toContain("경제 브리핑");
    expect(t).not.toContain("REPORT-BODY");
  });

  it("test_sample_is_7_days_back", async () => {
    for (const d of ["12-08", "12-09", "12-10", "12-17"]) await e.REPORTS.put(`report:2026-${d}`, `R-${d}`);
    await e.REPORTS.put("index", JSON.stringify(["2026-12-08", "2026-12-09", "2026-12-10", "2026-12-17"]));
    const r = await handleSample(new Request("https://sejulbrief.com/sample"), e, "2026-12-17");
    expect(await r.text()).toBe("R-12-10");
    expect(r.headers.get("x-robots-tag")).toBe("noindex");
  });

  it("test_tampered_cookie_ignored", async () => {
    const c = cookieOf(await reg());
    const bad = c.slice(0, -1) + (c.endsWith("A") ? "B" : "A");
    expect(await (await get("/r/2026-12-17", bad)).text()).not.toContain("REPORT-BODY");
  });

  it("latest redirects keeping k, empty index 404, archive needs device", async () => {
    expect((await get(`/r/latest?k=${KEY}`)).headers.get("location")).toBe(`/r/2026-12-17?k=${KEY}`);
    expect(await (await get("/archive")).text()).not.toContain("2026-12-17");
    const c = cookieOf(await reg());
    expect(await (await get("/archive", c)).text()).toContain("2026-12-17");
    await e.REPORTS.put("index", "[]");
    expect((await get("/r/latest")).status).toBe(404);
    await e.REPORTS.put("index", JSON.stringify(["../x"]));
    expect((await get("/r/latest")).status).toBe(404);
  });

  it("test_kst_today_boundary", () => {
    expect(kstToday(new Date("2026-12-17T15:30:00Z"))).toBe("2026-12-18");
    expect(kstToday(new Date("2026-12-17T14:30:00Z"))).toBe("2026-12-17");
  });
});
