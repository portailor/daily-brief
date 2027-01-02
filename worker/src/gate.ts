// 리포트 문지기: 열쇠·쿠키·기기 2대 제한·거절 집계.
import type { Env } from "./index";
import { newId, signCookie, readCookie } from "./crypto";
import { interstitialPage, notFoundPage, rejectionPage } from "./pages";
import { frontPage } from "./closed";

export const COOKIE_NAME = "db3_dev";
export const COOKIE_ATTRS = "HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=34560000";
const MAX_DEVICES = 2;
export const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

// 한국시간(UTC+9) 오늘 YYYY-MM-DD. 테스트에서는 인자로 넘겨 대체한다.
export function kstToday(now: Date = new Date()): string {
  return new Date(now.getTime() + 9 * 3600 * 1000).toISOString().slice(0, 10);
}

// 리포트·열쇠가 오가는 응답이라 캐시와 Referer 전달을 막는다.
const BASE_HEADERS = {
  "x-robots-tag": "noindex",
  "cache-control": "private, no-store",
  "referrer-policy": "no-referrer",
};

export function html(body: string, status = 200, extra: Record<string, string> = {}): Response {
  return new Response(body, {
    status,
    headers: { "content-type": "text/html; charset=utf-8", ...BASE_HEADERS, ...extra },
  });
}

// JSON 응답 (구독 API 용). 같은 캐시·Referer 규칙을 쓴다.
export function jsonResponse(obj: unknown, status = 200, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...BASE_HEADERS, ...extra },
  });
}

export function redirect(status: number, location: string, extra: Record<string, string> = {}): Response {
  return new Response(null, { status, headers: { location, ...BASE_HEADERS, ...extra } });
}

export function getCookie(req: Request, name: string): string | null {
  for (const part of (req.headers.get("cookie") ?? "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === name) return part.slice(i + 1).trim();
  }
  return null;
}

// 기기 등록 + 쿠키 값. Task 3·4 가 같이 쓴다. (오래된 기기 교체는 Task 4)
// 한도 확인과 INSERT 를 한 문장으로 해서 동시 요청에도 한도를 넘지 않는다.
// limit 이 null 이면 제한 없음, 한도가 찼으면 null 을 돌려준다.
export async function registerDevice(
  env: Env, subscriberId: string, opts: { limit?: number | null } = {},
): Promise<{ deviceId: string; setCookie: string } | null> {
  const limit = opts.limit === undefined ? MAX_DEVICES : opts.limit;
  const deviceId = newId();
  const now = new Date().toISOString();
  const r = await env.DB.prepare(
    "INSERT INTO devices (id, subscriber_id, created_at, last_seen) SELECT ?, ?, ?, ? " +
    "WHERE ? IS NULL OR (SELECT COUNT(*) FROM devices WHERE subscriber_id = ?) < ?")
    .bind(deviceId, subscriberId, now, now, limit, subscriberId, limit).run();
  if (!r.meta.changes) return null;
  const signed = await signCookie(deviceId, env.COOKIE_SECRET);
  return { deviceId, setCookie: `${COOKIE_NAME}=${signed}; ${COOKIE_ATTRS}` };
}

// 서명이 맞고, 기기가 있고, 구독자가 활성일 때만 통과. 통과하면 last_seen 갱신.
export async function deviceSubscriber(
  req: Request, env: Env,
): Promise<{ subscriberId: string; deviceId: string } | null> {
  const deviceId = await readCookie(getCookie(req, COOKIE_NAME), env.COOKIE_SECRET);
  if (!deviceId) return null;
  const row = await env.DB.prepare(
    "SELECT d.subscriber_id AS sid FROM devices d JOIN subscribers s ON s.id = d.subscriber_id " +
    "WHERE d.id = ? AND s.active = 1").bind(deviceId).first<{ sid: string }>();
  if (!row) return null;
  // last_seen 은 오래된 기기 교체에만 쓰는 덤이다. 쓰기가 실패해도 리포트는 열어 준다.
  try {
    await env.DB.prepare("UPDATE devices SET last_seen = ? WHERE id = ?")
      .bind(new Date().toISOString(), deviceId).run();
  } catch {
    console.warn("last_seen update failed");
  }
  return { subscriberId: row.sid, deviceId };
}

async function reportIndex(env: Env): Promise<string[]> {
  try {
    const v = JSON.parse((await env.REPORTS.get("index")) ?? "[]");
    return Array.isArray(v) ? v.filter((d) => typeof d === "string") : [];
  } catch {
    return [];
  }
}

export async function handleReport(
  req: Request, env: Env, date: string,
): Promise<Response> {
  if (date === "latest") {
    const last = (await reportIndex(env)).filter((d) => DATE_RE.test(d)).at(-1);
    if (!last) return html(notFoundPage(), 404);
    // ?k 는 중간 화면이 받아야 하므로 그대로 넘긴다.
    return redirect(302, `/r/${last}${new URL(req.url).search}`);
  }
  if (!DATE_RE.test(date)) return html(notFoundPage(), 404);
  const body = await env.REPORTS.get(`report:${date}`);
  if (body === null) return html(notFoundPage(), 404);

  if (await deviceSubscriber(req, env)) {
    // 이미 등록된 기기가 열쇠 링크를 다시 열면 열쇠를 주소창에서 지운다 (설계 6.2). k 외 값도 버린다.
    if (new URL(req.url).searchParams.has("k")) return redirect(303, `/r/${date}`);
    return html(body);
  }
  // 열쇠가 있어도 GET 은 등록하지 않는다: 메일 검사기·미리보기 봇이 자리를 먹지 못하게.
  // 열쇠는 HTML 에 넣지 않고 브라우저가 주소창에서 읽어 POST 로 보낸다.
  if (new URL(req.url).searchParams.get("k")) return html(interstitialPage(date));
  return html(await frontPage(req, env));
}

// POST /r/<date> (body: k): 열쇠 판정과 기기 등록.
export async function handleReportPost(
  req: Request, env: Env, date: string, today: string = kstToday(),
): Promise<Response> {
  if (!DATE_RE.test(date)) return html(notFoundPage(), 404);
  if ((await env.REPORTS.get(`report:${date}`)) === null) return html(notFoundPage(), 404);

  let k: string | null = null;
  try {
    const v = (await req.formData()).get("k");
    if (typeof v === "string") k = v;
  } catch { /* 본문이 이상하면 열쇠 없음으로 */ }
  if (!k) return html(await frontPage(req, env));

  const sub = await env.DB.prepare(
    "SELECT id, unlimited, email, email_status FROM subscribers WHERE key = ? AND active = 1")
    .bind(k).first<{ id: string; unlimited: number; email: string | null; email_status: string | null }>();
  if (!sub) return html(await frontPage(req, env));

  const reg = await registerDevice(env, sub.id, { limit: sub.unlimited === 1 ? null : MAX_DEVICES });
  if (reg) return redirect(303, `/r/${date}`, { "set-cookie": reg.setCookie });

  await env.DB.prepare(
    "INSERT INTO rejections (subscriber_id, day, count) VALUES (?, ?, 1) " +
    "ON CONFLICT(subscriber_id, day) DO UPDATE SET count = count + 1").bind(sub.id, today).run();
  return html(rejectionPage(!!sub.email && sub.email_status === "active"));
}

export async function handleArchive(req: Request, env: Env): Promise<Response> {
  if (!(await deviceSubscriber(req, env))) return html(await frontPage(req, env));
  const dates = (await reportIndex(env)).filter((d) => DATE_RE.test(d)).reverse();
  const items = dates.map((d) => `<li><a href="/r/${d}">${d}</a></li>`).join("");
  return html(`<!doctype html><html lang="ko"><head><meta charset="utf-8">` +
    `<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">` +
    `<title>지난 브리핑</title></head><body><h1>지난 브리핑</h1><ul>${items}</ul></body></html>`);
}

// 샘플 = 오늘로부터 7일 전 이전의 가장 최근 리포트.
export async function handleSample(
  _req: Request, env: Env, today: string = kstToday(),
): Promise<Response> {
  const cutoff = new Date(Date.parse(`${today}T00:00:00Z`) - 7 * 86400000).toISOString().slice(0, 10);
  const pick = (await reportIndex(env)).filter((d) => DATE_RE.test(d) && d <= cutoff).at(-1);
  const body = pick ? await env.REPORTS.get(`report:${pick}`) : null;
  return body === null ? html(notFoundPage(), 404) : html(body);
}
