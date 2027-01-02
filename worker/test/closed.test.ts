// 시험 기간: SIGNUP 이 "open" 이 아니면 시험 코드를 넣은 기기만 신청할 수 있다.
import { describe, it, expect, beforeEach } from "vitest";
import { env } from "cloudflare:workers";
import worker from "../src/index";

const e = env as any;
const CODE = "abcd2345";
const shut = { ...e, SIGNUP: "closed", TEST_CODE: CODE };
const call = (path: string, init: RequestInit = {}, en: any = shut) =>
  worker.fetch(new Request("https://sejulbrief.com" + path, init), en, {} as any);
const form = (path: string, body: string, en: any = shut, cookie = "") =>
  call(path, { method: "POST", body, headers: { "content-type": "application/x-www-form-urlencoded", cookie } }, en);
const push = (cookie = "", en: any = shut) => call("/api/push/subscribe", {
  method: "POST", headers: { "content-type": "application/json", cookie },
  body: JSON.stringify({ subscription: { endpoint: "https://push.example.com/a", keys: { p256dh: "P", auth: "A" } } }),
}, en);
const count = async () => (await e.DB.prepare("SELECT COUNT(*) n FROM subscribers").first()).n;

beforeEach(async () => {
  await e.DB.batch([e.DB.prepare("DELETE FROM subscribers"), e.DB.prepare("DELETE FROM devices")]);
});

describe("closed signup", () => {
  it("test_closed_blocks_push_and_email", async () => {
    expect((await push()).status).toBe(403);
    expect((await form("/api/email/subscribe", "email=a%40b.com")).status).toBe(403);
    expect(await count()).toBe(0);
  });

  it("test_closed_front_page_has_no_signup_but_other_pages_open", async () => {
    const t = await (await call("/")).text();
    expect(t).toContain("준비 중");
    expect(t).not.toContain("push-on");
    expect(t).not.toContain("/api/email/subscribe");
    expect((await call("/privacy")).status).toBe(200);
  });

  it("test_missing_setting_means_closed_and_empty_code_never_matches", async () => {
    const none = { ...e, SIGNUP: undefined, TEST_CODE: undefined };
    expect((await push("", none)).status).toBe(403);
    expect((await form("/test", "code=", none)).status).toBe(403);
    expect((await form("/test", "code=undefined", none)).status).toBe(403);
  });

  it("test_right_code_opens_signup_for_that_device", async () => {
    expect((await form("/test", "code=wrong")).status).toBe(403);
    const r = await form("/test", "code=+ABCD2345+"); // 휴대폰 자판의 대문자·빈칸은 봐준다
    expect(r.status).toBe(303);
    const cookie = r.headers.get("set-cookie")!.split(";")[0];
    expect(cookie).not.toContain(CODE);
    expect(await (await call("/", { headers: { cookie } })).text()).toContain("push-on");
    expect((await push(cookie)).status).toBe(200);
    expect(await count()).toBe(1);
    // 코드를 바꾸면 예전 시험 쿠키는 못 쓴다.
    expect((await push(cookie, { ...shut, TEST_CODE: "zzzz9999" })).status).toBe(403);
  });

  it("test_report_without_key_shows_closed_page", async () => {
    await e.REPORTS.put("report:2026-12-30", "<p>본문</p>");
    for (const path of ["/r/2026-12-30", "/archive"]) {
      const t = await (await call(path)).text();
      expect(t).toContain("준비 중");
      expect(t).not.toContain("push-on");
      expect(t).not.toContain("본문");
    }
  });

  it("test_http_goes_to_https", async () => {
    const r = await worker.fetch(new Request("http://sejulbrief.com/privacy?a=1"), shut, {} as any);
    expect(r.status).toBe(308);
    expect(r.headers.get("location")).toBe("https://sejulbrief.com/privacy?a=1");
  });

  it("test_open_needs_no_code", async () => {
    expect((await push("", { ...shut, SIGNUP: "open" })).status).toBe(200);
  });
});
