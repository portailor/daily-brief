// 메일 발송 어댑터 (Resend). 확인·복구 메일에 쓴다.
import type { Env } from "./index";

// 실패(2xx 아님·네트워크 오류)는 false. 던지지 않고, 주소·토큰·키는 로그에 남기지 않는다.
export async function sendMail(env: Env, to: string, subject: string, html: string): Promise<boolean> {
  try {
    const r = await fetch("https://api.resend.com/emails", {
      method: "POST",
      headers: { authorization: `Bearer ${env.RESEND_API_KEY}`, "content-type": "application/json" },
      body: JSON.stringify({ from: "세줄브리프 <contact@sejulbrief.com>", to: [to], subject, html }),
    });
    return r.status >= 200 && r.status < 300;
  } catch {
    return false;
  }
}
