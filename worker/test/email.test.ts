import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { env } from "cloudflare:workers";
import worker from "../src/index";
import { sendMail } from "../src/email";
import { GLOBAL_MAIL_CAP_PER_HOUR } from "../src/subscribe";

const e = env as any;
const SUB = { endpoint: "https://push.example.com/abc", keys: { p256dh: "P".repeat(20), auth: "A".repeat(10) } };
const KEY = "K".repeat(43);

type Mail = { to: string[]; subject: string; html: string; from: string };
let mails: Mail[] = [];
let resendStatus = 200;

const call = (path: string, init: RequestInit = {}) =>
  worker.fetch(new Request("https://sejulbrief.com" + path, init), e, {} as any);
const form = (path: string, fields: Record<string, string>, cookie?: string) =>
  call(path, { method: "POST", body: new URLSearchParams(fields), headers: cookie ? { cookie } : {} });
const subscribe = (email: string, cookie?: string) => form("/api/email/subscribe", { email }, cookie);
const cookieOf = (r: Response) => r.headers.get("set-cookie")!.split(";")[0];
const count = async (t: string) => (await e.DB.prepare(`SELECT COUNT(*) n FROM ${t}`).first()).n;
const tokenIn = (m: Mail, path: string) => new RegExp(`${path}\\?t=([A-Za-z0-9_-]+)`).exec(m.html)![1];

beforeEach(async () => {
  mails = [];
  resendStatus = 200;
  await e.DB.batch(["subscribers", "devices", "tokens", "rate_limits"].map((t: string) => e.DB.prepare(`DELETE FROM ${t}`)));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input: any, init?: any) => {
    expect(String(input)).toBe("https://api.resend.com/emails");
    expect(init.headers.authorization ?? init.headers.Authorization).toBe("Bearer test-resend-key");
    mails.push(JSON.parse(init.body));
    return new Response("{}", { status: resendStatus });
  });
});
afterEach(() => { vi.restoreAllMocks(); });

async function seedEmailSub(opts: { id?: string; email?: string; unlimited?: number; name?: string | null } = {}) {
  await e.DB.prepare(
    "INSERT INTO subscribers (id, key, email, email_status, name, unlimited, active, created_at) VALUES (?,?,?,?,?,?,1,?)")
    .bind(opts.id ?? "s1", KEY, opts.email ?? "a@b.com", "active", opts.name ?? null, opts.unlimited ?? 0, "2026-12-17").run();
}

describe("email subscribe", () => {
  it("test_subscribe_sends_confirm_and_pending", async () => {
    const r = await subscribe("A@B.com");
    expect(r.status).toBe(200);
    expect(mails).toHaveLength(1);
    expect(mails[0].to).toEqual(["a@b.com"]);
    expect(mails[0].from).toBe("세줄브리프 <contact@sejulbrief.com>");
    expect(mails[0].html).toContain("https://sejulbrief.com/confirm?t=");
    expect(mails[0].html).toContain("48시간");
    const s = await e.DB.prepare("SELECT * FROM subscribers").first();
    expect(s.email).toBe("a@b.com");
    expect(s.email_status).toBe("pending");
    expect(s.active).toBe(0);
    const t = await e.DB.prepare("SELECT * FROM tokens").first();
    expect(t.purpose).toBe("confirm");
    expect(t.token).toBe(tokenIn(mails[0], "/confirm"));
    expect(await count("devices")).toBe(0);
  });

  it("test_confirm_activates_and_sets_cookie", async () => {
    await subscribe("a@b.com");
    const t = tokenIn(mails[0], "/confirm");
    // R11: 메일 검사기가 GET 을 미리 열어도 아무것도 바뀌지 않는다.
    const g = await call(`/confirm?t=${t}`);
    expect(g.status).toBe(200);
    expect(g.headers.get("set-cookie")).toBeNull();
    expect(await g.text()).toContain('method="POST"');
    expect((await e.DB.prepare("SELECT * FROM subscribers").first()).email_status).toBe("pending");
    expect(await count("devices")).toBe(0);
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM tokens WHERE purpose='confirm'").first()).n).toBe(1);

    const r = await form("/confirm", { t });
    expect(r.status).toBe(303);
    expect(r.headers.get("location")).toBe("/r/latest");
    expect(r.headers.get("set-cookie")).toMatch(/^db3_dev=/);
    const s = await e.DB.prepare("SELECT * FROM subscribers").first();
    expect(s.email_status).toBe("active");
    expect(s.active).toBe(1);
    expect(await count("devices")).toBe(1);
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM tokens WHERE purpose='confirm'").first()).n).toBe(0);
    const u = await e.DB.prepare("SELECT * FROM tokens WHERE purpose='unsubscribe'").first();
    expect(u.subscriber_id).toBe(s.id);
    expect(u.expires_at).toBe("9999-12-31T00:00:00Z");

    // 한 번 쓴 링크는 다시 쓸 수 없고, 구독 취소 토큰도 늘지 않는다.
    const again = await form("/confirm", { t });
    expect(again.status).toBe(410);
    expect(again.headers.get("set-cookie")).toBeNull();
    expect(await count("devices")).toBe(1);
  });

  it("test_confirm_when_full_replaces_least_recently_used", async () => {
    await seedEmailSub();
    await e.DB.batch([
      e.DB.prepare("INSERT INTO devices VALUES ('dA','s1','2026-01-01','2026-01-01T00:00:00Z')"),
      e.DB.prepare("INSERT INTO devices VALUES ('dB','s1','2026-01-02','2026-12-01T00:00:00Z')"),
      e.DB.prepare("INSERT INTO tokens VALUES ('tok1','s1','confirm','2999-01-01T00:00:00Z')"),
    ]);
    const r = await form("/confirm", { t: "tok1" });
    expect(r.status).toBe(303);
    const ids = (await e.DB.prepare("SELECT id FROM devices").all()).results.map((x: any) => x.id);
    expect(ids).toHaveLength(2);
    expect(ids).toContain("dB");
    expect(ids).not.toContain("dA");
  });

  it("test_expired_confirm_token_rejected", async () => {
    await subscribe("a@b.com");
    const t = tokenIn(mails[0], "/confirm");
    await e.DB.prepare("UPDATE tokens SET expires_at='2020-01-01T00:00:00Z'").run();
    const r = await form("/confirm", { t });
    expect(r.status).toBe(410);
    expect(r.headers.get("set-cookie")).toBeNull();
    expect(await r.text()).toContain('href="/"');
    expect((await e.DB.prepare("SELECT * FROM subscribers").first()).email_status).toBe("pending");
    expect(await count("devices")).toBe(0);
  });

  it("test_duplicate_email_single_subscriber", async () => {
    await subscribe("Dup@Example.com");
    await subscribe("dup@EXAMPLE.com");
    expect(await count("subscribers")).toBe(1);
    expect(mails).toHaveLength(2);
    // 예전 확인 링크는 새 링크가 나가면 쓸 수 없다.
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM tokens WHERE purpose='confirm'").first()).n).toBe(1);
    expect((await form("/confirm", { t: tokenIn(mails[0], "/confirm") })).status).toBe(410);
    expect((await form("/confirm", { t: tokenIn(mails[1], "/confirm") })).status).toBe(303);
  });

  it("test_resubscribe_after_unsubscribe", async () => {
    await subscribe("a@b.com");
    await form("/confirm", { t: tokenIn(mails[0], "/confirm") });
    const u = (await e.DB.prepare("SELECT token FROM tokens WHERE purpose='unsubscribe'").first()).token;
    await form(`/unsubscribe?t=${u}`, {});
    expect(await count("subscribers")).toBe(0);
    const r = await subscribe("a@b.com");
    expect(r.status).toBe(200);
    expect(mails).toHaveLength(2);
    expect(await count("subscribers")).toBe(1);
    expect((await e.DB.prepare("SELECT email_status FROM subscribers").first()).email_status).toBe("pending");
  });

  it("test_active_email_resubscribe_no_mail", async () => {
    await seedEmailSub();
    const first = await subscribe("a@b.com");
    expect(mails).toHaveLength(0);
    await subscribe("other@b.com");
    mails = [];
    const again = await subscribe("A@b.com");
    expect(mails).toHaveLength(0);
    expect(again.status).toBe(first.status);
    expect(await again.text()).toBe(await first.text());
    expect(await count("tokens")).toBe(1); // 다른 주소(other)의 확인 토큰뿐
  });

  it("test_email_subscribe_with_push_cookie_merges", async () => {
    const p = await call("/api/push/subscribe", {
      method: "POST", body: JSON.stringify({ subscription: SUB }), headers: { "content-type": "application/json" },
    });
    const c = cookieOf(p);
    await subscribe("a@b.com", c);
    expect(await count("subscribers")).toBe(1);
    const r = await form("/confirm", { t: tokenIn(mails[0], "/confirm") }, c);
    expect(r.status).toBe(303);
    const s = await e.DB.prepare("SELECT * FROM subscribers").first();
    expect(s.email).toBe("a@b.com");
    expect(s.email_status).toBe("active");
    expect(JSON.parse(s.push_json)).toEqual(SUB);
    expect(await count("subscribers")).toBe(1);
    expect(await count("devices")).toBe(1);
  });

  it("test_merge_skips_vip_and_foreign_address", async () => {
    // VIP 쿠키는 합치지 않는다.
    await seedEmailSub({ id: "vip", email: undefined as any, name: "친구", unlimited: 1 });
    await e.DB.prepare("UPDATE subscribers SET email=NULL, email_status=NULL").run();
    await e.DB.prepare("INSERT INTO devices VALUES ('dv','vip','2026-01-01','2026-01-01T00:00:00Z')").run();
    const { signCookie } = await import("../src/crypto");
    const c = `db3_dev=${await signCookie("dv", e.COOKIE_SECRET)}`;
    await subscribe("new@b.com", c);
    expect(await count("subscribers")).toBe(2);
    expect((await e.DB.prepare("SELECT email FROM subscribers WHERE id='vip'").first()).email).toBeNull();
  });

  it("test_bad_email_400_and_rate_limit_429", async () => {
    for (const bad of ["", "nope", "a@b", "a b@c.com", "x".repeat(260) + "@b.com"]) {
      expect((await subscribe(bad)).status).toBe(400);
    }
    expect(mails).toHaveLength(0);
    for (let i = 0; i < 3; i++) expect((await subscribe("r@b.com")).status).toBe(200);
    expect((await subscribe("R@b.com")).status).toBe(429);
    expect(mails).toHaveLength(3);
    expect((await subscribe("other@b.com")).status).toBe(200);
  });

  it("test_mail_failure_same_response_as_success", async () => {
    const okRes = await subscribe("x@b.com");
    resendStatus = 500;
    const r = await subscribe("a@b.com");
    expect(r.status).toBe(200);
    expect(await r.text()).toBe(await okRes.text());
  });

  it("test_rejects_display_name_and_odd_addresses", async () => {
    for (const bad of ["x<v@x.com>", '"a"@x.com', "a@x", "a b@x.com", "a@x.com,b@y.com"]) {
      expect((await subscribe(bad)).status).toBe(400);
    }
    expect(mails).toHaveLength(0);
    expect(await count("subscribers")).toBe(0);
  });

  it("test_pending_address_not_captured_by_other_subscriber", async () => {
    const p = await call("/api/push/subscribe", {
      method: "POST", body: JSON.stringify({ subscription: SUB }), headers: { "content-type": "application/json" },
    });
    const c = cookieOf(p);
    await subscribe("victim@x.com", c); // 남의 주소를 푸시 구독자 P 에 붙임 (pending)
    const pId = (await e.DB.prepare("SELECT id FROM subscribers").first()).id;
    await subscribe("victim@x.com"); // 진짜 주인이 쿠키 없이 신청
    expect(mails).toHaveLength(2);
    const pRow = await e.DB.prepare("SELECT * FROM subscribers WHERE id = ?").bind(pId).first();
    expect(pRow.email).toBeNull();
    expect(pRow.email_status).toBeNull();
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM tokens WHERE subscriber_id = ?").bind(pId).first()).n).toBe(0);
    const r = await form("/confirm", { t: tokenIn(mails[1], "/confirm") });
    expect(r.status).toBe(303);
    const owner = await e.DB.prepare("SELECT * FROM subscribers WHERE email = 'victim@x.com'").first();
    expect(owner.id).not.toBe(pId);
    expect(owner.key).not.toBe(pRow.key);
    expect(owner.email_status).toBe("active");
    // P 의 옛 확인 링크는 쓸 수 없다.
    expect((await form("/confirm", { t: tokenIn(mails[0], "/confirm") })).status).toBe(410);
  });

  it("test_address_of_other_subscriber_leaves_cookie_subscriber_untouched", async () => {
    await subscribe("q@b.com"); // 쿠키 없는 다른 신청자 Q (pending)
    const c = cookieOf(await call("/api/push/subscribe", {
      method: "POST", body: JSON.stringify({ subscription: SUB }), headers: { "content-type": "application/json" },
    }));
    await subscribe("q@b.com", c);
    const p = await e.DB.prepare("SELECT * FROM subscribers WHERE push_json IS NOT NULL").first();
    expect(p.email).toBeNull();
    expect(p.email_status).toBeNull();
    expect(p.active).toBe(1);
    expect(await count("devices")).toBe(1);
  });

  it("test_global_mail_cap_per_hour", async () => {
    for (let i = 0; i < GLOBAL_MAIL_CAP_PER_HOUR; i++) expect((await subscribe(`u${i}@b.com`)).status).toBe(200);
    expect(mails).toHaveLength(GLOBAL_MAIL_CAP_PER_HOUR);
    const over = await subscribe("over@b.com");
    expect(over.status).toBe(200);
    expect(mails).toHaveLength(GLOBAL_MAIL_CAP_PER_HOUR);
  });

  it("test_unsubscribe_token_rejected_at_confirm", async () => {
    await seedEmailSub();
    await e.DB.prepare("INSERT INTO tokens VALUES ('unsub1','s1','unsubscribe','9999-12-31T00:00:00Z')").run();
    const r = await form("/confirm", { t: "unsub1" });
    expect(r.status).toBe(410);
    expect(await count("devices")).toBe(0);
    expect(await count("tokens")).toBe(1);
  });
});

describe("recover", () => {
  it("test_recover_replaces_least_recently_used", async () => {
    await seedEmailSub();
    await e.DB.batch([
      e.DB.prepare("INSERT INTO devices VALUES ('dA','s1','2026-01-01','2026-01-01T00:00:00Z')"),
      e.DB.prepare("INSERT INTO devices VALUES ('dB','s1','2026-01-02','2026-12-01T00:00:00Z')"),
    ]);
    const r = await form("/api/device/recover", { k: KEY });
    expect(r.status).toBe(200);
    expect(mails).toHaveLength(1);
    expect(mails[0].to).toEqual(["a@b.com"]);
    expect(mails[0].html).toContain("1시간");
    const t = tokenIn(mails[0], "/recover");

    // GET 은 아무것도 바꾸지 않는다.
    const g = await call(`/recover?t=${t}`);
    expect(g.status).toBe(200);
    expect(await g.text()).not.toContain("submit();");
    expect(await count("devices")).toBe(2);
    expect((await e.DB.prepare("SELECT COUNT(*) n FROM tokens WHERE purpose='recover'").first()).n).toBe(1);

    const p = await form("/recover", { t });
    expect(p.status).toBe(303);
    expect(p.headers.get("location")).toBe("/r/latest");
    expect(p.headers.get("set-cookie")).toMatch(/^db3_dev=/);
    const ids = (await e.DB.prepare("SELECT id FROM devices").all()).results.map((x: any) => x.id);
    expect(ids).toHaveLength(2);
    expect(ids).toContain("dB");
    expect(ids).not.toContain("dA");
    expect((await form("/recover", { t })).status).toBe(410);
  });

  it("test_recover_unknown_key_same_response_no_mail", async () => {
    await seedEmailSub();
    const ok = await form("/api/device/recover", { k: KEY });
    mails = [];
    const bad = await form("/api/device/recover", { k: "Z".repeat(43) });
    expect(mails).toHaveLength(0);
    expect(bad.status).toBe(ok.status);
    expect(await bad.text()).toBe(await ok.text());
  });

  it("test_recover_empty_k_is_friendly_400", async () => {
    for (const init of [{ k: "" }, {}] as Record<string, string>[]) {
      const r = await form("/api/device/recover", init);
      expect(r.status).toBe(400);
      expect(await r.text()).toContain("링크를 다시 눌러 주세요");
    }
    const raw = await call("/api/device/recover", { method: "POST" });
    expect(raw.status).toBe(400);
  });
});

describe("unsubscribe", () => {
  it("test_unsubscribe_deletes_everything", async () => {
    await seedEmailSub();
    await e.DB.batch([
      e.DB.prepare("INSERT INTO devices VALUES ('dA','s1','2026-01-01','2026-01-01T00:00:00Z')"),
      e.DB.prepare("INSERT INTO tokens VALUES ('unsub1','s1','unsubscribe','9999-12-31T00:00:00Z')"),
      e.DB.prepare("INSERT INTO tokens VALUES ('rec1','s1','recover','2999-01-01T00:00:00Z')"),
    ]);
    const g = await call("/unsubscribe?t=unsub1");
    expect(g.status).toBe(200);
    expect(await g.text()).toContain('method="POST"');
    expect(await count("subscribers")).toBe(1);
    expect(await count("devices")).toBe(1);

    await e.DB.prepare("DELETE FROM rejections").run();
    await e.DB.prepare("INSERT INTO rejections VALUES ('s1', '2026-12-17', 5)").run();
    await e.DB.prepare("INSERT INTO rejections VALUES ('other', '2026-12-17', 5)").run();
    const r = await call("/unsubscribe?t=unsub1", { method: "POST" });
    expect(r.status).toBe(200);
    expect(await count("subscribers")).toBe(0);
    expect(await count("devices")).toBe(0);
    expect(await count("tokens")).toBe(0);
    // 개인정보 안내 "구독을 취소하면 바로 지워요": 거절 기록도 같이 지운다 (남의 기록은 그대로)
    expect((await e.DB.prepare("SELECT subscriber_id FROM rejections").all()).results).toEqual([{ subscriber_id: "other" }]);
    // 같은 링크를 다시 눌러도 오류가 아니다.
    expect((await call("/unsubscribe?t=unsub1", { method: "POST" })).status).toBe(200);
  });

  it("test_unsubscribe_keeps_vip_key", async () => {
    await seedEmailSub({ name: "친구", unlimited: 1 });
    await e.DB.prepare("INSERT INTO tokens VALUES ('unsub1','s1','unsubscribe','9999-12-31T00:00:00Z')").run();
    await call("/unsubscribe?t=unsub1", { method: "POST" });
    const s = await e.DB.prepare("SELECT * FROM subscribers").first();
    expect(s.email).toBeNull();
    expect(s.name).toBe("친구");
    expect(await count("tokens")).toBe(0);
  });
});

describe("sendMail", () => {
  it("test_sendmail_never_throws", async () => {
    expect(await sendMail(e, "a@b.com", "s", "<p>x</p>")).toBe(true);
    resendStatus = 422;
    expect(await sendMail(e, "a@b.com", "s", "<p>x</p>")).toBe(false);
    vi.mocked(globalThis.fetch).mockImplementation(async () => { throw new Error("net"); });
    expect(await sendMail(e, "a@b.com", "s", "<p>x</p>")).toBe(false);
  });
});
