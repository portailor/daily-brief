// 문지기가 내주는 최소 HTML 화면. 열쇠(?k=)는 어떤 화면에도 되돌려 쓰지 않는다.

const STYLE =
  "body{font-family:system-ui,sans-serif;max-width:480px;margin:15vh auto;padding:0 20px;line-height:1.6}" +
  "a.b,button{display:inline-block;margin:6px 6px 0 0;padding:10px 16px;border:1px solid #333;" +
  "border-radius:8px;background:#fff;color:#111;font-size:16px;text-decoration:none;cursor:pointer}";

function shell(title: string, body: string, head = ""): string {
  return `<!doctype html><html lang="ko"><head><meta charset="utf-8">` +
    `<meta name="viewport" content="width=device-width,initial-scale=1">` +
    `<meta name="robots" content="noindex"><title>${title}</title>${head}` +
    `<style>${STYLE}</style></head><body>${body}</body></html>`;
}

// 소개 화면 + 구독 칸. 알림 버튼은 스크립트가 상태에 따라 바꾼다:
// 이미 이 브라우저에 푸시 구독이 있으면 [알림 끄기], 아이폰이면서 홈 화면 앱이 아니면 /ios 안내.
const INTRO_SCRIPT = `(function(){
var on=document.getElementById("push-on"),off=document.getElementById("push-off"),
ios=document.getElementById("ios-help"),msg=document.getElementById("push-msg");
function say(t){msg.textContent=t;}
function key(b){var p="=".repeat((4-b.length%4)%4),r=atob((b+p).replace(/-/g,"+").replace(/_/g,"/")),
o=new Uint8Array(r.length);for(var i=0;i<r.length;i++)o[i]=r.charCodeAt(i);return o;}
var isIos=/iphone|ipad|ipod/i.test(navigator.userAgent)||(navigator.platform==="MacIntel"&&navigator.maxTouchPoints>1);
if(isIos&&navigator.standalone!==true){on.hidden=true;ios.hidden=false;return;}
if(!("serviceWorker" in navigator)||!("PushManager" in window)){on.hidden=true;say("이 브라우저는 알림을 지원하지 않아요. 메일로 받아 보세요.");return;}
navigator.serviceWorker.register("/sw.js").then(function(reg){
return reg.pushManager.getSubscription().then(function(sub){
if(sub){on.hidden=true;off.hidden=false;}
off.onclick=function(){
sub.unsubscribe().then(function(){return fetch("/api/push/unsubscribe",{method:"POST"});})
.then(function(r){if(!r.ok&&r.status!==401)throw new Error("x");off.hidden=true;on.hidden=false;say("알림을 껐어요.");sub=null;})
.catch(function(){say("알림을 끄지 못했어요. 잠시 후 다시 해 주세요.");});};
on.onclick=function(){
Notification.requestPermission().then(function(p){
if(p!=="granted"){say("알림이 허락되지 않았어요. 브라우저 설정에서 허락해 주세요.");return;}
return fetch("/vapid").then(function(r){return r.json();}).then(function(v){
return reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key(v.key)});})
.then(function(s){return fetch("/api/push/subscribe",{method:"POST",
headers:{"content-type":"application/json"},body:JSON.stringify({subscription:s.toJSON()})}).then(function(r){
if(!r.ok)throw new Error("x");sub=s;on.hidden=true;off.hidden=false;say("알림을 켰어요. 다음 브리핑부터 받아요.");});});
}).catch(function(){say("알림을 켜지 못했어요. 잠시 후 다시 해 주세요.");});};
});}).catch(function(){say("알림을 준비하지 못했어요.");});
})();`;

export function introPage(): string {
  return shell("경제 브리핑",
    `<h1>경제 브리핑</h1>` +
    `<p>월~토 아침 7시 반쯤, 경제 3줄 브리핑</p>` +
    `<p><a class="b" href="/sample">샘플 보기</a></p>` +
    `<button id="push-on" type="button">🔔 휴대폰 알림으로 받기</button>` +
    `<button id="push-off" type="button" hidden>알림 끄기</button>` +
    `<p id="ios-help" hidden>아이폰은 먼저 홈 화면에 추가해야 해요. <a href="/ios">설치 방법 보기</a></p>` +
    `<p id="push-msg" role="status"></p>` +
    `<form method="POST" action="/api/email/subscribe">` +
    `<input type="email" name="email" placeholder="메일 주소" required autocomplete="email" ` +
    `style="padding:10px;font-size:16px;margin:6px 6px 0 0">` +
    `<button type="submit">✉ 메일로 받기</button></form>` +
    `<p><a href="/ios">아이폰에서는 이렇게 설치해요</a></p>` +
    `<p style="font-size:14px;margin-top:40px"><a href="/privacy">개인정보처리방침</a></p>` +
    `<script>${INTRO_SCRIPT}</script>`,
    `<link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#1a3a5c">`);
}

// 신청을 열기 전 첫 화면. 시험 코드는 이 화면에 넣는다
// (아이폰 홈 화면 앱은 Safari 와 쿠키를 따로 써서, 링크로는 열어 줄 수 없다).
export function closedPage(wrong = false): string {
  return shell("세줄브리프",
    `<h1>세줄브리프</h1>` +
    `<p>월~토 아침 7시 반쯤, 경제 3줄 브리핑</p>` +
    `<p>아직 준비 중이에요. 곧 신청을 열게요.</p>` +
    `<form method="POST" action="/test" style="margin-top:40px">` +
    `<input name="code" placeholder="시험 코드" aria-label="시험 코드" required autocomplete="off" autocapitalize="none" ` +
    `style="padding:10px;font-size:16px;margin:6px 6px 0 0"><button type="submit">확인</button></form>` +
    (wrong ? `<p role="alert">코드가 맞지 않아요.</p>` : "") +
    `<p style="font-size:14px;margin-top:40px"><a href="/privacy">개인정보처리방침</a></p>`,
    `<link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#1a3a5c">`);
}

// 아이폰 안내: 홈 화면에 추가해야 알림을 받을 수 있다. (그림 없이 글로만)
export function iosPage(): string {
  return shell("아이폰에서 알림 받기",
    `<h1>아이폰에서 알림 받기</h1>` +
    `<p>아이폰은 홈 화면에 추가한 앱에서만 알림을 받을 수 있어요.</p>` +
    `<ol><li>Safari 로 이 사이트를 열고 아래쪽 공유 버튼을 눌러요.</li>` +
    `<li>'홈 화면에 추가'를 눌러요.</li>` +
    `<li>홈 화면에 생긴 아이콘으로 앱을 열어요.</li>` +
    `<li>첫 화면에서 '알림 받기'(🔔 휴대폰 알림으로 받기)를 눌러요.</li></ol>` +
    `<a class="b" href="/">처음으로</a>`,
    `<link rel="manifest" href="/manifest.webmanifest">`);
}

// 개인정보처리방침 (설계 6.6). 항목은 개인정보 보호법 제30조·시행령 제31조·법 제28조의8제2항을 따른다.
// 실제 동작과 맞춘 글이라, 저장 항목·보관 기간·맡기는 곳을 바꾸면 여기도 같이 고친다.
// 담당자는 실명 대신 담당 명칭으로 적는다.
export function privacyPage(): string {
  const mail = `<a href="mailto:contact@sejulbrief.com">contact@sejulbrief.com</a>`;
  const list = (items: string[]) => `<ul>${items.map((i) => `<li>${i}</li>`).join("")}</ul>`;
  return shell("개인정보처리방침",
    `<h1>개인정보처리방침</h1>` +
    `<h2>모으는 것</h2>` + list([
      "메일로 받을 때: 메일 주소",
      "알림으로 받을 때: 푸시 구독 주소",
      "공통: 구독자마다 다른 열쇠, 기기 식별값, 신청한 시각, 리포트를 마지막으로 연 시각",
      "허용된 2대를 넘는 기기에서 링크를 연 횟수",
      "메일 신청이 몰리는 것을 막기 위한 신청 횟수",
    ]) +
    `<h2>쓰는 목적</h2><p>아침 브리핑 발송, 구독자 전용 리포트 열람 확인, 링크 공유와 신청 남용 막기.</p>` +
    `<h2>보관과 삭제</h2>` + list([
      "구독을 취소하면 구독 정보와 기기 정보를 바로 지워요.",
      "확인하지 않은 신청과 신청 횟수 기록은 며칠 안에 지워요.",
      "다른 기기에서 연 횟수는 30일쯤 지나면 지워요.",
      "지운 내용은 데이터베이스 자동 백업에 최대 7일 남았다가 사라져요.",
      "보낸 메일의 기록은 메일 발송 회사(Resend)에 30일 동안 남아요.",
    ]) +
    `<p>전자 파일이라 데이터베이스에서 삭제하는 방법으로 지워요. 모은 정보를 팔거나 광고에 쓰지 않아요.</p>` +
    `<h2>맡기는 곳과 해외 이전</h2>` +
    `<p>서비스를 하려면 필요해서, 아래 해외 회사에 정보를 맡겨요. 신청하거나 리포트를 열 때, 그리고 브리핑을 보낼 때 암호화된 인터넷 연결로 전달돼요.</p>` + list([
      `<b>Cloudflare, Inc.</b> (미국 회사, 아시아·태평양을 포함한 여러 나라의 데이터센터) — 위의 모든 항목. 사이트 운영과 저장. 위의 보관 기간까지. privacyquestions@cloudflare.com`,
      `<b>Resend</b> (미국에 보관, 발송은 일본 도쿄) — 메일 주소와 메일 내용. 메일 발송. 발송 뒤 30일. privacy@resend.com`,
      `<b>GitHub, Inc.</b> (미국 등) — 메일 주소, 푸시 구독 주소, 열쇠. 발송 작업 실행. 작업이 끝날 때까지. dpo@github.com`,
      `<b>브라우저 회사의 푸시 서비스</b> (미국. 쓰는 브라우저에 따라 Google, Apple, Mozilla, Microsoft) — 푸시 구독 주소와 암호화된 알림 내용. 알림 전달. 알림을 끌 때까지.`,
    ]) +
    `<p>해외 이전을 원하지 않으면 신청하지 않거나 구독을 취소하면 돼요. 그러면 브리핑을 받을 수 없어요.</p>` +
    `<h2>쿠키</h2><p>등록한 기기인지 알아보려고 쿠키를 하나 써요. 광고나 방문 분석 쿠키는 없어요. ` +
    `브라우저 설정에서 쿠키를 막을 수 있지만, 그러면 구독자 전용 리포트를 열 수 없어요.</p>` +
    `<h2>안전하게 지키는 방법</h2>` + list([
      "사이트와 주고받는 내용은 암호화해요(HTTPS).",
      "구독자 정보를 보는 기능은 비밀 열쇠가 있어야만 쓸 수 있어요.",
      "공개되는 발송 기록에는 메일 주소와 열쇠를 남기지 않아요.",
    ]) +
    `<h2>내 정보에 대한 권리</h2><p>내 정보를 보거나, 고치거나, 지우거나, 그만 쓰게 해 달라고 요청할 수 있어요. ` +
    `메일의 '구독 취소'나 첫 화면의 '알림 끄기'로 직접 지울 수 있고, 그 밖의 요청은 ${mail}로 보내 주세요. 법정대리인도 요청할 수 있어요.</p>` +
    `<h2>개인정보 담당</h2><p>세줄브리프 개인정보 담당<br>${mail}</p>` +
    `<a class="b" href="/">처음으로</a>`);
}

export function notFoundPage(): string {
  return shell("찾을 수 없어요",
    `<h1>찾을 수 없어요</h1><p>없는 날짜이거나 잘못된 주소예요.</p><a class="b" href="/">처음으로</a>`);
}

// 거절 화면. 메일이 없는 구독자는 메일 확인 버튼을 숨긴다.
// 열쇠는 HTML 에 넣지 않고, 눌렀을 때 주소창의 ?k= 를 브라우저에서 읽어 보낸다.
export function rejectionPage(showRecover: boolean): string {
  const recover = showRecover
    ? `<form method="POST" action="/api/device/recover" style="display:inline" ` +
      `onsubmit="this.k.value=new URLSearchParams(location.search).get('k')||''">` +
      `<input type="hidden" name="k" value=""><button type="submit">내 기기예요 → 메일로 확인</button></form>`
    : "";
  return shell("이 링크는 쓸 수 없어요",
    `<h1>이 링크는 이미 다른 기기에서 쓰이고 있어요.</h1>` +
    `<a class="b" href="/">구독하기</a><a class="b" href="/sample">샘플 보기</a>${recover}`);
}

// 열쇠 링크를 처음 열 때 거치는 중간 화면. 열쇠는 HTML 에 없고, 스크립트가 주소창에서 읽어
// 같은 주소로 POST 한다. 주소(?k 포함)를 그대로 쓰므로 거절 화면에서도 열쇠를 다시 읽을 수 있다.
export function interstitialPage(date: string): string {
  return shell("리포트를 여는 중",
    `<p>리포트를 여는 중이에요…</p>` +
    `<form method="POST" action="/r/${date}"><input type="hidden" name="k" value=""></form>` +
    `<noscript><p>리포트를 열려면 자바스크립트를 켜 주세요.</p></noscript>` +
    `<script>var f=document.forms[0];f.k.value=new URLSearchParams(location.search).get("k")||"";` +
    `f.action=location.pathname+location.search;f.submit();</script>`);
}

// HTML 에 넣는 동적 값은 모두 이 함수를 거친다.
export function esc(v: string): string {
  return v.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// 안내 한 장. 처음으로 가는 링크가 항상 붙는다.
export function messagePage(title: string, message: string): string {
  return shell(esc(title), `<h1>${esc(title)}</h1><p>${esc(message)}</p><a class="b" href="/">처음으로</a>`);
}

// 메일 링크(GET)용 중간 화면. 메일 검사기가 GET 을 미리 열어도 아무것도 바뀌지 않게,
// 실제 처리는 POST 가 한다. 스크립트가 자동으로 보내고, 스크립트가 꺼져 있으면 버튼을 누른다.
// 토큰은 이 메일을 받은 사람이 이미 가지고 있으므로 HTML 에 넣어도 된다.
export function actionPage(title: string, action: string, token: string, button: string, auto: boolean): string {
  return shell(esc(title),
    `<h1>${esc(title)}</h1>` +
    `<form method="POST" action="${esc(action)}"><input type="hidden" name="t" value="${esc(token)}">` +
    `<button type="submit">${esc(button)}</button></form>` +
    (auto ? `<script>document.forms[0].submit();</script>` : ""));
}

// 메일을 보냈다는 안내. 주소가 이미 있는지 드러내지 않게 어느 경우에나 같은 문구를 쓴다.
export function mailSentPage(): string {
  return messagePage("메일을 확인해 주세요", "입력한 주소로 안내 메일을 보냈어요. 메일이 오지 않으면 스팸함을 확인해 주세요.");
}

// 쓸 수 없는 링크(만료·이미 사용). 다시 시작할 수 있게 처음으로 가는 링크를 둔다.
export function invalidLinkPage(): string {
  return messagePage("링크를 쓸 수 없어요", "만료되었거나 이미 사용한 링크예요. 처음 화면에서 다시 시도해 주세요.");
}
