// 웹 푸시·메일 구독, 확인, 기기 복구, 구독 취소.
import type { Env } from "./index";
import { newId, newKey } from "./crypto";
import { deviceSubscriber, registerDevice, jsonResponse, html, redirect } from "./gate";
import { sendMail } from "./email";
import { actionPage, invalidLinkPage, mailSentPage, messagePage, esc } from "./pages";
const MAX_BODY = 8192;

// {endpoint(https URL), keys:{p256dh, auth}} 만 통과. 값은 로그에 남기지 않는다.
function validSubscription(v: unknown): v is { endpoint: string; keys: { p256dh: string; auth: string } } {
  if (!v || typeof v !== "object") return false;
  const s = v as Record<string, unknown>;
  if (typeof s.endpoint !== "string") return false;
  try {
    if (new URL(s.endpoint).protocol !== "https:") return false;
  } catch { return false; }
  const k = s.keys as Record<string, unknown> | null | undefined;
  return !!k && typeof k === "object" && typeof k.p256dh === "string" && !!k.p256dh &&
    typeof k.auth === "string" && !!k.auth;
}

export async function handlePushSubscribe(req: Request, env: Env): Promise<Response> {
  let sub: unknown;
  try {
    const text = await req.text();
    if (text.length > MAX_BODY) return jsonResponse({ ok: false }, 400);
    sub = (JSON.parse(text) as { subscription?: unknown } | null)?.subscription;
  } catch { return jsonResponse({ ok: false }, 400); }
  if (!validSubscription(sub)) return jsonResponse({ ok: false }, 400);
  const pushJson = JSON.stringify({ endpoint: sub.endpoint, keys: { p256dh: sub.keys.p256dh, auth: sub.keys.auth } });

  const known = await deviceSubscriber(req, env);
  if (known) {
    await env.DB.prepare("UPDATE subscribers SET push_json = ? WHERE id = ?").bind(pushJson, known.subscriberId).run();
    return jsonResponse({ ok: true });
  }

  const id = newId();
  await env.DB.prepare(
    "INSERT INTO subscribers (id, key, email, email_status, push_json, name, unlimited, active, created_at) " +
    "VALUES (?, ?, NULL, NULL, ?, NULL, 0, 1, ?)")
    .bind(id, newKey(), pushJson, new Date().toISOString()).run();
  const reg = await registerDevice(env, id);
  if (!reg) {
    await env.DB.prepare("DELETE FROM subscribers WHERE id = ?").bind(id).run();
    return jsonResponse({ ok: false }, 503);
  }
  return jsonResponse({ ok: true }, 200, { "set-cookie": reg.setCookie });
}

// 푸시만 해지한다. 메일·이름이 없고 제한 있는 일반 구독자만 구독자와 기기·토큰을 지운다(VIP 열쇠 보존).
// 쿠키 해지와 관리 API(만료 주소 정리)가 같이 쓴다.
export async function dropPush(env: Env, subscriberId: string): Promise<void> {
  const row = await env.DB.prepare("SELECT email, unlimited, name FROM subscribers WHERE id = ?")
    .bind(subscriberId).first<{ email: string | null; unlimited: number; name: string | null }>();
  if (!row) return;
  if (row.email === null && row.unlimited === 0 && row.name === null) {
    await env.DB.batch([
      env.DB.prepare("DELETE FROM devices WHERE subscriber_id = ?").bind(subscriberId),
      env.DB.prepare("DELETE FROM tokens WHERE subscriber_id = ?").bind(subscriberId),
      // 거절 기록도 지운다: 개인정보 안내의 "구독을 취소하면 바로 지워요"
      env.DB.prepare("DELETE FROM rejections WHERE subscriber_id = ?").bind(subscriberId),
      env.DB.prepare("DELETE FROM subscribers WHERE id = ?").bind(subscriberId),
    ]);
  } else {
    await env.DB.prepare("UPDATE subscribers SET push_json = NULL WHERE id = ?").bind(subscriberId).run();
  }
}

// 쿠키가 있는 기기만 해지할 수 있다.
export async function handlePushUnsubscribe(req: Request, env: Env): Promise<Response> {
  const who = await deviceSubscriber(req, env);
  if (!who) return jsonResponse({ ok: false }, 401);
  await dropPush(env, who.subscriberId);
  return jsonResponse({ ok: true });
}

// ---------------------------------------------------------------------------
// 메일 구독 · 확인 · 기기 복구 · 구독 취소

const MAX_DEVICES = 2;
const CONFIRM_HOURS = 48;
const RECOVER_HOURS = 1;
const NEVER = "9999-12-31T00:00:00Z"; // 구독 취소 토큰은 만료가 없다.
// 표시 이름(x<v@x.com>)·따옴표·쉼표 목록 같은 변형은 받지 않는다 (중복·횟수 제한 우회 방지).
const EMAIL_RE = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;
// 확인·복구 메일 전체 상한(시간당). Resend 무료 한도는 하루 100통이고 아침 발송과 나눠 쓴다.
export const GLOBAL_MAIL_CAP_PER_HOUR = 30;

const hoursLater = (h: number) => new Date(Date.now() + h * 3600 * 1000).toISOString();

// 폼(urlencoded)이나 JSON 본문에서 문자열 필드 하나를 읽는다. 본문이 크거나 이상하면 "".
export async function bodyField(req: Request, name: string): Promise<string> {
  try {
    const text = await req.text();
    if (text.length > MAX_BODY) return "";
    if ((req.headers.get("content-type") ?? "").includes("application/json")) {
      const v = (JSON.parse(text) as Record<string, unknown> | null)?.[name];
      return typeof v === "string" ? v : "";
    }
    return new URLSearchParams(text).get(name) ?? "";
  } catch { return ""; }
}

// D1 고정 창 카운터. 창이 지났으면 1부터 다시 센다. 허용이면 true. (KV 쓰기 한도를 아끼려고 D1 에 둔다.)
async function allow(env: Env, key: string, max: number, windowSec: number): Promise<boolean> {
  const now = new Date();
  const cutoff = new Date(now.getTime() - windowSec * 1000).toISOString();
  const row = await env.DB.prepare(
    "INSERT INTO rate_limits (key, count, window_start) VALUES (?, 1, ?) " +
    "ON CONFLICT(key) DO UPDATE SET " +
    "count = CASE WHEN window_start <= ? THEN 1 ELSE count + 1 END, " +
    "window_start = CASE WHEN window_start <= ? THEN ? ELSE window_start END RETURNING count")
    .bind(key, now.toISOString(), cutoff, cutoff, now.toISOString()).first<{ count: number }>();
  return !!row && row.count <= max;
}

const rateLimited = async (env: Env, email: string) => !(await allow(env, `addr:${email}`, 3, 60));
const globalCapReached = async (env: Env) =>
  !(await allow(env, `global:${new Date().toISOString().slice(0, 13)}`, GLOBAL_MAIL_CAP_PER_HOUR, 3600));

// 같은 목적의 옛 토큰은 지우고 새 토큰 하나만 남긴다 (옛 링크는 못 쓰게).
async function issueToken(env: Env, subscriberId: string, purpose: string, hours: number): Promise<string> {
  const token = newKey();
  await env.DB.batch([
    env.DB.prepare("DELETE FROM tokens WHERE subscriber_id = ? AND purpose = ?").bind(subscriberId, purpose),
    env.DB.prepare("INSERT INTO tokens (token, subscriber_id, purpose, expires_at) VALUES (?, ?, ?, ?)")
      .bind(token, subscriberId, purpose, hoursLater(hours)),
  ]);
  return token;
}

// 일회용 토큰 소비. 삭제가 한 행일 때만 통과해서 동시에 두 번 눌러도 한 번만 처리된다.
async function consumeToken(env: Env, token: string, purpose: string): Promise<string | null> {
  if (!token) return null;
  const row = await env.DB.prepare("SELECT subscriber_id AS sid FROM tokens WHERE token = ? AND purpose = ? AND expires_at > ?")
    .bind(token, purpose, new Date().toISOString()).first<{ sid: string }>();
  if (!row) return null;
  const r = await env.DB.prepare("DELETE FROM tokens WHERE token = ? AND purpose = ? AND expires_at > ?")
    .bind(token, purpose, new Date().toISOString()).run();
  return r.meta.changes ? row.sid : null;
}

// 토큰은 주소(?t=)나 폼 필드(t)에서 읽는다.
async function tokenOf(req: Request): Promise<string> {
  return new URL(req.url).searchParams.get("t") || (await bodyField(req, "t"));
}

// 기기 등록. 한도가 찼으면 가장 오래 안 쓴 기기를 지우고 다시 등록한다.
// 삭제는 "한도 이상일 때만" 하고, 등록은 항상 한도 확인이 붙은 한 문장이라 3대가 되지 않는다.
async function registerOrReplace(env: Env, subscriberId: string, limit: number | null) {
  for (let i = 0; i < 3; i++) {
    const reg = await registerDevice(env, subscriberId, { limit });
    if (reg || limit === null) return reg;
    await env.DB.prepare(
      "DELETE FROM devices WHERE id = (SELECT id FROM devices WHERE subscriber_id = ? " +
      "ORDER BY last_seen ASC, created_at ASC LIMIT 1) AND (SELECT COUNT(*) FROM devices WHERE subscriber_id = ?) >= ?")
      .bind(subscriberId, subscriberId, limit).run();
  }
  return null;
}

// 등록하고 /r/latest 로 보낸다. 이 기기가 이미 이 구독자 기기면 새로 만들지 않는다.
async function enroll(req: Request, env: Env, subscriberId: string, unlimited: boolean): Promise<Response> {
  const known = await deviceSubscriber(req, env);
  if (known?.subscriberId === subscriberId) return redirect(303, "/r/latest");
  const reg = await registerOrReplace(env, subscriberId, unlimited ? null : MAX_DEVICES);
  if (!reg) return html(messagePage("잠시 후 다시 시도해 주세요", "기기를 등록하지 못했어요."), 503);
  return redirect(303, "/r/latest", { "set-cookie": reg.setCookie });
}

const confirmMail = (link: string) =>
  `<p>아래 링크를 누르면 메일 구독이 완료돼요. 링크는 ${CONFIRM_HOURS}시간 동안 쓸 수 있어요.</p>` +
  `<p><a href="${esc(link)}">구독 완료하기</a></p>` +
  `<p>신청한 적이 없다면 이 메일은 무시해 주세요.</p>`;

const recoverMail = (link: string) =>
  `<p>아래 링크를 누르면 지금 보고 있는 기기가 등록돼요. 가장 오래 쓰지 않은 기기는 목록에서 빠져요. 링크는 ${RECOVER_HOURS}시간 동안 쓸 수 있어요.</p>` +
  `<p><a href="${esc(link)}">이 기기 등록하기</a></p>` +
  `<p>요청한 적이 없다면 이 메일은 무시해 주세요.</p>`;

function wantsJson(req: Request): boolean {
  return (req.headers.get("content-type") ?? "").includes("application/json");
}

// POST /api/email/subscribe {email}. 주소가 이미 있는지는 응답으로 알 수 없다.
export async function handleEmailSubscribe(req: Request, env: Env): Promise<Response> {
  const json = wantsJson(req);
  const fail = (status: number, msg: string) =>
    json ? jsonResponse({ ok: false }, status) : html(messagePage(msg, "주소를 확인하고 다시 시도해 주세요."), status);
  const ok = () => (json ? jsonResponse({ ok: true }) : html(mailSentPage()));

  const email = (await bodyField(req, "email")).trim().toLowerCase();
  if (!email || email.length > 254 || !EMAIL_RE.test(email)) return fail(400, "메일 주소를 확인해 주세요");
  if (await rateLimited(env, email)) return fail(429, "잠시 후 다시 시도해 주세요");

  let sid: string;
  const known = await deviceSubscriber(req, env);
  const existing = await env.DB.prepare("SELECT id, email_status, active FROM subscribers WHERE email = ?")
    .bind(email).first<{ id: string; email_status: string | null; active: number }>();
  const fresh = () => env.DB.prepare(
    "INSERT INTO subscribers (id, key, email, email_status, push_json, name, unlimited, active, created_at) " +
    "VALUES (?, ?, ?, 'pending', NULL, NULL, 0, 0, ?)"); // 확인 전에는 active=0: 확인 링크를 눌러야 시작
  try {
    if (existing && existing.email_status === "active") return ok(); // 메일을 보내지 않고 같은 응답
    if (existing && known?.subscriberId === existing.id) {
      sid = existing.id; // 이 기기 주인이 다시 신청
    } else if (existing) {
      // 확인 전(pending) 주소가 다른 구독자에 붙어 있으면 떼어 낸다: 남의 주소를 먼저 붙여
      // 진짜 주인의 확인이 그 구독자(열쇠를 공유)로 들어가는 것을 막는다. 한 번에(배치) 처리.
      sid = newId();
      await env.DB.batch([
        env.DB.prepare("DELETE FROM tokens WHERE subscriber_id = ? AND purpose = 'confirm'").bind(existing.id),
        existing.active === 0
          ? env.DB.prepare("DELETE FROM subscribers WHERE id = ?").bind(existing.id)
          : env.DB.prepare("UPDATE subscribers SET email = NULL, email_status = NULL WHERE id = ?").bind(existing.id),
        fresh().bind(sid, newKey(), email, new Date().toISOString()),
      ]);
    } else {
      // 알림만 구독한 일반 구독자의 기기에서 신청하면 그 구독자에 메일을 붙인다.
      const mine = known && await env.DB.prepare("SELECT id FROM subscribers WHERE id = ? AND email IS NULL AND name IS NULL")
        .bind(known.subscriberId).first<{ id: string }>();
      if (mine) {
        const r = await env.DB.prepare("UPDATE subscribers SET email = ?, email_status = 'pending' WHERE id = ? AND email IS NULL")
          .bind(email, mine.id).run();
        if (!r.meta.changes) return ok();
        sid = mine.id;
      } else {
        sid = newId();
        await fresh().bind(sid, newKey(), email, new Date().toISOString()).run();
      }
    }
  } catch (err) {
    // 같은 주소가 동시에 들어온 경쟁(UNIQUE)만 삼키고, 나머지는 라우터가 503 으로 처리한다.
    if (err instanceof Error && /UNIQUE/i.test(err.message)) return ok();
    throw err;
  }
  if (await globalCapReached(env)) return ok(); // 상한 초과: 메일 없이 같은 응답
  const token = await issueToken(env, sid, "confirm", CONFIRM_HOURS);
  // 보내기에 실패해도 같은 응답 (응답으로 아무것도 알 수 없게). 사용자는 다시 신청하면 된다.
  await sendMail(env, email, "메일 구독을 완료해 주세요", confirmMail(`${env.SITE}/confirm?t=${token}`));
  return ok();
}

// GET /confirm?t= 는 아무것도 바꾸지 않는다 (메일 검사기가 먼저 열 수 있다). POST 가 처리한다.
export async function handleConfirm(req: Request, env: Env): Promise<Response> {
  const t = await tokenOf(req);
  if (req.method !== "POST") {
    return html(actionPage("메일 구독 완료", "/confirm", t, "구독 완료하기", true));
  }
  const sid = await consumeToken(env, t, "confirm");
  if (!sid) return html(invalidLinkPage(), 410);
  const sub = await env.DB.prepare("SELECT unlimited FROM subscribers WHERE id = ?").bind(sid).first<{ unlimited: number }>();
  if (!sub) return html(invalidLinkPage(), 410);
  await env.DB.batch([
    env.DB.prepare("UPDATE subscribers SET active = 1, email_status = 'active' WHERE id = ?").bind(sid),
    // 구독 취소 토큰은 구독자당 하나 (다시 확인해도 늘지 않는다).
    env.DB.prepare(
      "INSERT INTO tokens (token, subscriber_id, purpose, expires_at) SELECT ?, ?, 'unsubscribe', ? " +
      "WHERE NOT EXISTS (SELECT 1 FROM tokens WHERE subscriber_id = ? AND purpose = 'unsubscribe')")
      .bind(newKey(), sid, NEVER, sid),
  ]);
  return enroll(req, env, sid, sub.unlimited === 1);
}

// POST /api/device/recover {k}: 메일이 확인된 활성 구독자면 복구 메일. 아니어도 같은 응답.
export async function handleRecoverRequest(req: Request, env: Env): Promise<Response> {
  const k = await bodyField(req, "k");
  if (!k) {
    return html(messagePage("링크를 다시 눌러 주세요", "메일로 확인하려면 받은 링크를 다시 눌러 주세요."), 400);
  }
  const sub = await env.DB.prepare(
    "SELECT id, email FROM subscribers WHERE key = ? AND active = 1 AND email_status = 'active' AND email IS NOT NULL")
    .bind(k).first<{ id: string; email: string }>();
  if (sub && !(await rateLimited(env, sub.email)) && !(await globalCapReached(env))) {
    const token = await issueToken(env, sub.id, "recover", RECOVER_HOURS);
    await sendMail(env, sub.email, "이 기기를 등록해 주세요", recoverMail(`${env.SITE}/recover?t=${token}`));
  }
  return html(mailSentPage());
}

// GET /recover?t= 는 아무것도 바꾸지 않고 자동으로 보내지도 않는다 (기기를 쫓아내는 링크라 버튼을 눌러야 한다). POST 가 가장 오래 안 쓴 기기를 지우고 이 기기를 등록한다.
export async function handleRecover(req: Request, env: Env): Promise<Response> {
  const t = await tokenOf(req);
  if (req.method !== "POST") {
    return html(actionPage("기기 등록", "/recover", t, "이 기기 등록하기", false));
  }
  const sid = await consumeToken(env, t, "recover");
  if (!sid) return html(invalidLinkPage(), 410);
  const sub = await env.DB.prepare("SELECT unlimited FROM subscribers WHERE id = ? AND active = 1")
    .bind(sid).first<{ unlimited: number }>();
  if (!sub) return html(invalidLinkPage(), 410);
  return enroll(req, env, sid, sub.unlimited === 1);
}

// GET /unsubscribe?t= 는 확인 화면만 (자동으로 보내지 않는다). POST 가 지운다.
// POST 는 메일 앱의 원클릭 해지(List-Unsubscribe-Post)도 받는다.
export async function handleUnsubscribe(req: Request, env: Env): Promise<Response> {
  const t = await tokenOf(req);
  if (req.method !== "POST") {
    return html(actionPage("메일 구독을 취소할까요?", "/unsubscribe", t, "구독 취소", false));
  }
  const row = t ? await env.DB.prepare("SELECT subscriber_id AS sid FROM tokens WHERE token = ? AND purpose = 'unsubscribe'")
    .bind(t).first<{ sid: string }>() : null;
  if (row) {
    const sub = await env.DB.prepare("SELECT unlimited, name FROM subscribers WHERE id = ?")
      .bind(row.sid).first<{ unlimited: number; name: string | null }>();
    if (sub && (sub.unlimited === 1 || sub.name !== null)) {
      // 운영자·친구의 열쇠와 기기는 지키고 메일 정보만 지운다.
      await env.DB.batch([
        env.DB.prepare("UPDATE subscribers SET email = NULL, email_status = NULL WHERE id = ?").bind(row.sid),
        env.DB.prepare("DELETE FROM tokens WHERE subscriber_id = ?").bind(row.sid),
      ]);
    } else {
      await env.DB.batch([
        env.DB.prepare("DELETE FROM devices WHERE subscriber_id = ?").bind(row.sid),
        env.DB.prepare("DELETE FROM tokens WHERE subscriber_id = ?").bind(row.sid),
        env.DB.prepare("DELETE FROM rejections WHERE subscriber_id = ?").bind(row.sid), // "바로 지워요"
        env.DB.prepare("DELETE FROM subscribers WHERE id = ?").bind(row.sid),
      ]);
    }
  }
  // 이미 취소했거나 모르는 링크여도 같은 안내 (메일 앱 원클릭이 오류로 보이지 않게).
  return html(messagePage("구독을 취소했어요", "메일 주소와 기기 정보를 지웠어요."));
}
