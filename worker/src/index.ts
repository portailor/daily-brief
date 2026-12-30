import { jsonResponse, handleReport, handleReportPost, handleArchive, handleSample } from "./gate";
import { introPage, iosPage, notFoundPage, privacyPage, closedPage } from "./pages";
import { signupAllowed, handleTestCode } from "./closed";
import { handleAdmin } from "./admin";
import {
  handlePushSubscribe, handlePushUnsubscribe, handleEmailSubscribe, handleRecoverRequest,
  handleConfirm, handleRecover, handleUnsubscribe,
} from "./subscribe";

export interface Env {
  DB: D1Database;
  REPORTS: KVNamespace;
  COOKIE_SECRET: string;
  ADMIN_TOKEN: string;
  VAPID_PUBLIC_KEY: string;
  RESEND_API_KEY: string;
  SITE: string;
  SIGNUP?: string;    // "open" 일 때만 누구나 신청할 수 있다
  TEST_CODE?: string; // 닫혀 있을 때 시험하는 기기를 여는 코드
}

const HTML = { "content-type": "text/html; charset=utf-8" };

// 라우터만. 경로 해석이 이상하면 404, 처리기가 던지면 (D1·KV 장애 등) 503.
export default {
  async fetch(req: Request, env: Env, _ctx: ExecutionContext): Promise<Response> {
    let path: string;
    let date = "";
    try {
      const url = new URL(req.url);
      // 암호화 안 된 주소(http)로 오면 https 로 돌린다. 메일 주소·코드가 그대로 오가지 않게.
      if (url.protocol === "http:") {
        url.protocol = "https:";
        return new Response(null, { status: 308, headers: { location: url.toString(), "cache-control": "no-store" } });
      }
      path = url.pathname;
      const m = /^\/r\/([^/]+)$/.exec(path);
      if (m) {
        try { date = decodeURIComponent(m[1]); } catch { date = ""; }
      }
    } catch {
      return new Response(notFoundPage(), { status: 404, headers: HTML });
    }
    try {
      if (path === "/") {
        const page = (await signupAllowed(req, env)) ? introPage() : closedPage();
        return new Response(page, { headers: { ...HTML, "cache-control": "no-store" } });
      }
      if (req.method === "POST" && path === "/test") return await handleTestCode(req, env);
      if (req.method === "POST" && (path === "/api/push/subscribe" || path === "/api/email/subscribe") &&
          !(await signupAllowed(req, env))) {
        return new Response(closedPage(), { status: 403, headers: { ...HTML, "cache-control": "no-store" } });
      }
      if (/^\/r\/[^/]+$/.test(path)) {
        if (req.method === "GET") return await handleReport(req, env, date);
        if (req.method === "POST") return await handleReportPost(req, env, date);
      }
      if (path.startsWith("/admin/")) return await handleAdmin(req, env, path);
      if (path === "/privacy") return new Response(privacyPage(), { headers: HTML });
      if (path === "/ios") return new Response(iosPage(), { headers: HTML });
      if (path === "/vapid") return jsonResponse({ key: env.VAPID_PUBLIC_KEY });
      if (req.method === "POST" && path === "/api/push/subscribe") return await handlePushSubscribe(req, env);
      if (req.method === "POST" && path === "/api/push/unsubscribe") return await handlePushUnsubscribe(req, env);
      if (req.method === "POST" && path === "/api/email/subscribe") return await handleEmailSubscribe(req, env);
      if (req.method === "POST" && path === "/api/device/recover") return await handleRecoverRequest(req, env);
      if (req.method === "GET" || req.method === "POST") {
        if (path === "/confirm") return await handleConfirm(req, env);
        if (path === "/recover") return await handleRecover(req, env);
        if (path === "/unsubscribe") return await handleUnsubscribe(req, env);
      }
      if (path === "/archive") return await handleArchive(req, env);
      if (path === "/sample") return await handleSample(req, env);
    } catch {
      // URL·열쇠가 로그에 남지 않게 고정 문구만 쓴다.
      console.error("gate handler failed");
      return new Response("잠시 후 다시 시도해 주세요", {
        status: 503, headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
      });
    }
    return new Response(notFoundPage(), { status: 404, headers: HTML });
  },
};
