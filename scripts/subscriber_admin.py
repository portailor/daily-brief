"""구독자 관리 도구 — VIP 열쇠 발급·열쇠 끊기·VAPID 키 생성.

⚠ 로컬 터미널에서만 실행, CI/Actions 에서 실행 금지 (출력에 비밀값).
  열쇠와 VAPID 개인키가 화면에 그대로 찍힌다. 실행 로그가 남는 곳에서 돌리면 새어 나간다.

사용법
  python scripts/subscriber_admin.py vip <이름>   운영자·친구용 무제한 열쇠 발급 (화면에 한 번만)
  python scripts/subscriber_admin.py revoke <id>  그 사람 열쇠를 새로 바꾸고 기기를 모두 끊는다
  python scripts/subscriber_admin.py vapid        웹 푸시용 VAPID 키 쌍 생성

관리 API 주소·토큰은 config/.env 의 SITE_ADMIN_URL / SITE_ADMIN_TOKEN 을 쓴다.
"""
from __future__ import annotations

import argparse
import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brief.deliver import subscribers as sub          # noqa: E402
from brief.deliver.subscribers import SubscriberApiError  # noqa: E402

WARNING = "로컬 터미널에서만 실행, CI/Actions 에서 실행 금지 (출력에 비밀값)"


def vip(name: str) -> dict:
    """POST /admin/vip → {id, key}. 무제한(unlimited=1) 구독자를 만든다."""
    token = sub._need_token()
    res = sub._check(sub._request("POST", "/admin/vip", json_body={"name": name}, token=token),
                     "VIP 발급")
    body = sub._json(res, "VIP 발급", dict)
    if not isinstance(body.get("id"), str) or not isinstance(body.get("key"), str):
        raise SubscriberApiError("VIP 발급 실패: 예상과 다른 응답 모양")
    return body


def revoke(sid: str) -> str | None:
    """POST /admin/revoke → 새 열쇠. 없는 id 면 None."""
    token = sub._need_token()
    res = sub._request("POST", "/admin/revoke", json_body={"id": sid}, token=token)
    if res.status_code == 404:
        return None
    key = sub._json(sub._check(res, "열쇠 끊기"), "열쇠 끊기", dict).get("key")
    if not isinstance(key, str):
        raise SubscriberApiError("열쇠 끊기 실패: 예상과 다른 응답 모양")
    return key


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def vapid_keys() -> tuple[str, str]:
    """(개인키, 공개키). 개인키는 pywebpush(Vapid.from_string)가 읽는 32바이트 raw base64url,
    공개키는 브라우저 applicationServerKey 에 넣는 65바이트 비압축 점 base64url."""
    from cryptography.hazmat.primitives import serialization   # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec   # noqa: PLC0415

    key = ec.generate_private_key(ec.SECP256R1())
    priv = key.private_numbers().private_value.to_bytes(32, "big")
    pub = key.public_key().public_bytes(serialization.Encoding.X962,
                                        serialization.PublicFormat.UncompressedPoint)
    return _b64url(priv), _b64url(pub)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="subscriber_admin.py",
        description=f"구독자 관리 도구. ⚠ {WARNING}.")
    cmds = ap.add_subparsers(dest="cmd", required=True)
    p = cmds.add_parser("vip", help="운영자·친구용 무제한 열쇠 발급 (열쇠는 화면에 한 번만)")
    p.add_argument("name", help="이름 (예: 동화)")
    p = cmds.add_parser("revoke", help="열쇠를 새로 바꾸고 그 사람 기기를 모두 끊기")
    p.add_argument("id", help="구독자 id (vip 발급 때 나온 값)")
    cmds.add_parser("vapid", help="웹 푸시용 VAPID 키 쌍 생성")
    args = ap.parse_args(argv)

    try:
        if args.cmd == "vip":
            got = vip(args.name)
            print(f"✓ {args.name} 열쇠를 만들었습니다 (id: {got['id']})")
            print(f"  열쇠: {got['key']}")
            print("  이 열쇠는 다시 볼 수 없습니다. 지금 옮겨 두세요.")
            print(f"  - 친구라면: GitHub Secret KAKAO_FRIENDS 에서 {args.name} 항목에 "
                  f'"key": "<위 열쇠>" 를 추가')
            print("  - 운영자이라면: GitHub Secret 과 config/.env 에 OWNER_KEY=<위 열쇠>")
        elif args.cmd == "revoke":
            key = revoke(args.id)
            if key is None:
                print(f"✗ 그런 구독자가 없습니다: {args.id}", file=sys.stderr)
                return 1
            print(f"✓ 열쇠를 바꾸고 기기를 모두 끊었습니다 (id: {args.id})")
            print(f"  새 열쇠: {key}")
            print("  VIP 라면 KAKAO_FRIENDS 의 \"key\" 또는 OWNER_KEY 를 이 값으로 바꾸세요.")
        else:
            priv, pub = vapid_keys()
            print("✓ VAPID 키 쌍")
            print(f"  VAPID_PRIVATE_KEY={priv}")
            print("    → config/.env 와 GitHub Secret VAPID_PRIVATE_KEY 에")
            print(f"  공개키 (applicationServerKey): {pub}")
            print("    → Worker 설정(VAPID_PUBLIC_KEY)에")
    except SubscriberApiError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
