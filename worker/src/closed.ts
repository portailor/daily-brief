// 신청을 열기 전 시험 기간. SIGNUP 이 "open" 이 아니면(빠져 있어도) 닫힌 것으로 본다.
// 시험 코드를 넣은 기기만 쿠키로 열어 준다. 코드를 바꾸면 예전 쿠키는 못 쓴다.
import type { Env } from "./index";
import { readCookie, safeEqual, signCookie } from "./crypto";
import { getCookie, html, redirect } from "./gate";
import { bodyField } from "./subscribe";
import { closedPage, introPage } from "./pages";

const NAME = "db3_test";
const secretOf = (env: Env) => `${env.COOKIE_SECRET}:test:${env.TEST_CODE}`;

export async function signupAllowed(req: Request, env: Env): Promise<boolean> {
  if (env.SIGNUP === "open") return true;
  if (!env.TEST_CODE) return false;
  return (await readCookie(getCookie(req, NAME), secretOf(env))) === "tester";
}

// 첫 화면이자, 열쇠 없이 리포트에 온 사람에게 보여 주는 화면.
export async function frontPage(req: Request, env: Env): Promise<string> {
  return (await signupAllowed(req, env)) ? introPage() : closedPage();
}

export async function handleTestCode(req: Request, env: Env): Promise<Response> {
  const code = (await bodyField(req, "code")).trim().toLowerCase();
  if (!env.TEST_CODE || !safeEqual(code, env.TEST_CODE)) return html(closedPage(true), 403);
  const signed = await signCookie("tester", secretOf(env));
  return redirect(303, "/", { "set-cookie": `${NAME}=${signed}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=2592000` });
}
