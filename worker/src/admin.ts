// 관리 API (/admin/*). 모든 요청은 Authorization: Bearer ADMIN_TOKEN 이 있어야 한다.
// 열쇠·메일 주소·토큰은 로그에 남기지 않는다.
import type { Env } from "./index";
import { newId, newKey, safeEqual } from "./crypto";
import { DATE_RE, jsonResponse } from "./gate";
import { dropPush } from "./subscribe";

const MAX_REPORT_BYTES = 5 * 1024 * 1024;
const BUILD_ID_RE = /^[A-Za-z0-9._-]{1,100}$/;
const MAX_GONE_IDS = 1000;
const NEVER = "9999-12-31T00:00:00Z";

const NO_STORE = { "cache-control": "no-store" };
const json = (obj: unknown, status = 200) => jsonResponse(obj, status, NO_STORE);
const unauthorized = () => new Response(null, { status: 401, headers: NO_STORE });
const bad = () => json({ ok: false }, 400);

// 토큰이 비어 있으면(설정 누락) 아무 요청도 받지 않는다. 비교는 길이와 무관하게 끝까지 한다.
function authorized(req: Request, env: Env): boolean {
  const token = env.ADMIN_TOKEN;
  if (!token) return false;
  const m = /^Bearer (.+)$/.exec(req.headers.get("authorization") ?? "");
  if (!m) return false;
  const enc = new TextEncoder();
  const a = enc.encode(m[1]), b = enc.encode(token);
  // 길이가 달라도 같은 시간을 쓰도록 고정 길이로 맞춰 비교한다.
  const n = Math.max(a.length, b.length, 1);
  const pad = (x: Uint8Array) => { const o = new Uint8Array(n); o.set(x); return String.fromCharCode(...o); };
  return safeEqual(pad(a), pad(b)) && a.length === b.length;
}

async function readJson(req: Request): Promise<Record<string, unknown> | null> {
  try {
    const v = await req.json();
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

async function putReport(req: Request, env: Env, date: string): Promise<Response> {
  const build = req.headers.get("x-build-id") ?? "";
  if (!DATE_RE.test(date) || !BUILD_ID_RE.test(build)) return bad();
  const declared = Number(req.headers.get("content-length"));
  if (declared > MAX_REPORT_BYTES) return json({ ok: false }, 413);
  const buf = await req.arrayBuffer();
  if (buf.byteLength > MAX_REPORT_BYTES) return json({ ok: false }, 413);

  let index: string[] = [];
  try {
    const v = JSON.parse((await env.REPORTS.get("index")) ?? "[]");
    if (Array.isArray(v)) index = v.filter((d) => typeof d === "string");
  } catch { /* 깨진 index 는 새로 만든다 */ }
  const next = [...new Set([...index, date])].sort();
  await env.REPORTS.put(`report:${date}`, new TextDecoder().decode(buf));
  await env.REPORTS.put(`build:${date}`, build);
  await env.REPORTS.put("index", JSON.stringify(next));
  return json({ ok: true });
}

async function recipients(env: Env): Promise<Response> {
  // VIP(name 있음)는 카톡으로 받으므로 뺀다. 메일은 확인된 것만.
  const rows = await env.DB.prepare(
    "SELECT s.id, s.key, s.email, s.email_status, s.push_json, " +
    "(SELECT token FROM tokens t WHERE t.subscriber_id = s.id AND t.purpose = 'unsubscribe' LIMIT 1) AS unsub " +
    "FROM subscribers s WHERE s.active = 1 AND s.name IS NULL").all<{
      id: string; key: string; email: string | null; email_status: string | null; push_json: string | null; unsub: string | null;
    }>();
  const out = [];
  for (const r of rows.results) {
    const email = r.email_status === "active" ? r.email : null;
    let push: unknown = null;
    if (r.push_json) { try { push = JSON.parse(r.push_json); } catch { push = null; } }
    if (!email && !push) continue;
    out.push({ id: r.id, key: r.key, email, push, unsubscribe_token: r.unsub });
  }
  return json(out);
}

// 발송 기록 + 정리: 48시간 지난 미확인 가입, 만료 토큰, 하루 지난 횟수 제한, 30일 지난 거절 기록,
// 알림 구독자에 붙은 채 확인 링크가 끝난 메일 주소. 발송일에만 돌아서 개인정보 안내는 "며칠 안에"라고 쓴다.
async function recordSent(env: Env, day: string): Promise<Response> {
  const now = Date.now();
  const iso = (ms: number) => new Date(ms).toISOString();
  const pendingCut = iso(now - 48 * 3600 * 1000);
  const oldPending = "(SELECT id FROM subscribers WHERE active = 0 AND created_at < ?)";
  await env.DB.batch([
    env.DB.prepare("INSERT OR IGNORE INTO sends (day, sent_at) VALUES (?, ?)").bind(day, iso(now)),
    env.DB.prepare(`DELETE FROM devices WHERE subscriber_id IN ${oldPending}`).bind(pendingCut),
    env.DB.prepare(`DELETE FROM tokens WHERE subscriber_id IN ${oldPending}`).bind(pendingCut),
    env.DB.prepare("DELETE FROM subscribers WHERE active = 0 AND created_at < ?").bind(pendingCut),
    // 확인 링크가 살아 있지 않은 미확인 주소는 떼어 낸다 (구독자와 알림은 그대로).
    env.DB.prepare(
      "UPDATE subscribers SET email = NULL, email_status = NULL WHERE active = 1 AND email_status = 'pending' " +
      "AND NOT EXISTS (SELECT 1 FROM tokens t WHERE t.subscriber_id = subscribers.id " +
      "AND t.purpose = 'confirm' AND t.expires_at > ?)").bind(iso(now)),
    env.DB.prepare("DELETE FROM tokens WHERE expires_at < ? AND expires_at <> ?").bind(iso(now), NEVER),
    env.DB.prepare("DELETE FROM rate_limits WHERE window_start < ?").bind(iso(now - 24 * 3600 * 1000)),
    env.DB.prepare("DELETE FROM rejections WHERE day < ?").bind(iso(now - 30 * 24 * 3600 * 1000).slice(0, 10)),
  ]);
  return json({ ok: true });
}

export async function handleAdmin(req: Request, env: Env, path: string): Promise<Response> {
  if (!authorized(req, env)) return unauthorized();
  const m = req.method;
  let r: RegExpExecArray | null;

  if ((r = /^\/admin\/report\/([^/]+)$/.exec(path)) && m === "PUT") return putReport(req, env, r[1]);
  if ((r = /^\/admin\/report\/([^/]+)\/build$/.exec(path)) && m === "GET") {
    if (!DATE_RE.test(r[1])) return bad();
    const b = await env.REPORTS.get(`build:${r[1]}`);
    return b === null ? json({ ok: false }, 404) : json({ build_id: b });
  }
  if (path === "/admin/recipients" && m === "GET") return recipients(env);
  if ((r = /^\/admin\/sent\/([^/]+)$/.exec(path))) {
    if (!DATE_RE.test(r[1])) return bad();
    if (m === "GET") {
      const row = await env.DB.prepare("SELECT 1 AS x FROM sends WHERE day = ?").bind(r[1]).first();
      return json({ sent: !!row });
    }
    if (m === "POST") return recordSent(env, r[1]);
  }
  if (path === "/admin/push-gone" && m === "POST") {
    const body = await readJson(req);
    const ids = body?.ids;
    if (!Array.isArray(ids) || ids.length > MAX_GONE_IDS || !ids.every((x) => typeof x === "string")) return bad();
    for (const id of ids as string[]) await dropPush(env, id);
    return json({ ok: true });
  }
  if (path === "/admin/vip" && m === "POST") {
    const name = (await readJson(req))?.name;
    if (typeof name !== "string" || name.length < 1 || name.length > 40) return bad();
    const id = newId(), key = newKey();
    await env.DB.prepare(
      "INSERT INTO subscribers (id, key, name, unlimited, active, created_at) VALUES (?, ?, ?, 1, 1, ?)")
      .bind(id, key, name, new Date().toISOString()).run();
    return json({ id, key });
  }
  if (path === "/admin/revoke" && m === "POST") {
    const id = (await readJson(req))?.id;
    if (typeof id !== "string" || !id) return bad();
    const key = newKey();
    // 열쇠 교체와 기기 삭제는 한 번에: 하나만 되면 옛 기기가 남거나 새 열쇠 없이 기기만 빠진다.
    const [up] = await env.DB.batch([
      env.DB.prepare("UPDATE subscribers SET key = ? WHERE id = ?").bind(key, id),
      env.DB.prepare("DELETE FROM devices WHERE subscriber_id = ?").bind(id),
    ]);
    if (!up.meta.changes) return json({ ok: false }, 404);
    return json({ key });
  }
  if ((r = /^\/admin\/alerts\/([^/]+)$/.exec(path)) && m === "GET") {
    if (!DATE_RE.test(r[1])) return bad();
    const rows = await env.DB.prepare(
      "SELECT r.subscriber_id AS id, s.name AS name, r.count AS count FROM rejections r " +
      "LEFT JOIN subscribers s ON s.id = r.subscriber_id WHERE r.day = ? AND r.count >= 3 ORDER BY r.count DESC")
      .bind(r[1]).all();
    return json(rows.results);
  }
  return json({ ok: false }, 404);
}
