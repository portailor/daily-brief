"""구독 서비스 비밀값을 한 번에 넣는다 — 시험 코드 말고는 화면에 찍지 않는다. 로컬 터미널에서만 실행.

  python scripts/setup_service.py

직접 넣는 값은 Resend API 키 하나(입력해도 화면에 안 보인다). 나머지는 여기서 만든다.
넣는 곳: config/.env(깃 제외) · Cloudflare Worker · GitHub Secrets.
이미 .env 에 있는 값은 다시 만들지 않는다 — 여러 번 돌려도 기기 등록과 알림 구독이 끊기지 않는다.
"""
from __future__ import annotations

import base64
import getpass
import json
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.subscriber_admin import _b64url, vapid_keys   # noqa: E402

ENV_FILE = ROOT / "config" / ".env"
SUBJECT = "mailto:contact@sejulbrief.com"
CODE_CHARS = "abcdefghjkmnpqrstuvwxyz23456789"   # 헷갈리는 l·i·o·0·1 은 뺀다
GITHUB_NAMES = ("SITE_ADMIN_TOKEN", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT", "RESEND_API_KEY")


def read_env(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def save_env(path: Path, new: dict[str, str]) -> None:
    """빈 칸으로 있던 이름은 그 줄을 채우고, 없던 이름은 끝에 붙인다. 다른 줄은 건드리지 않는다."""
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    left = dict(new)
    for i, line in enumerate(lines):
        name = line.split("=", 1)[0].strip()
        if "=" in line and name in left:
            lines[i] = f"{name}={left.pop(name)}"
    lines += [f"{k}={v}" for k, v in left.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def public_key(private: str) -> str:
    from cryptography.hazmat.primitives import serialization   # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec   # noqa: PLC0415
    raw = base64.urlsafe_b64decode(private + "=" * (-len(private) % 4))
    key = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    return _b64url(key.public_key().public_bytes(serialization.Encoding.X962,
                                                 serialization.PublicFormat.UncompressedPoint))


def fill(env: dict[str, str], resend_key: str) -> dict[str, str]:
    """있는 값은 그대로, 없는 값만 새로 만든다."""
    return {
        "SITE_ADMIN_TOKEN": env.get("SITE_ADMIN_TOKEN") or secrets.token_urlsafe(32),
        "WORKER_COOKIE_SECRET": env.get("WORKER_COOKIE_SECRET") or secrets.token_urlsafe(32),
        "VAPID_PRIVATE_KEY": env.get("VAPID_PRIVATE_KEY") or vapid_keys()[0],
        "VAPID_SUBJECT": env.get("VAPID_SUBJECT") or SUBJECT,
        "RESEND_API_KEY": resend_key,
        "TEST_CODE": env.get("TEST_CODE") or "".join(secrets.choice(CODE_CHARS) for _ in range(10)),
    }


def _run(cmd: list[str], stdin: str, cwd: Path) -> bool:
    exe = shutil.which(cmd[0])
    if not exe:
        print(f"  ✗ {cmd[0]} 을(를) 찾지 못했습니다")
        return False
    # 값은 표준입력으로만 넘긴다 (명령줄에 두면 프로세스 목록에 보인다).
    r = subprocess.run([exe, *cmd[1:]], input=stdin.encode(), cwd=cwd, capture_output=True, timeout=120)
    return r.returncode == 0


def main() -> int:
    env = read_env(ENV_FILE)
    resend = env.get("RESEND_API_KEY", "")
    if not resend:
        print("Resend API 키를 붙여 넣고 Enter 를 누르세요. (붙여 넣어도 화면에는 안 보입니다)")
        resend = getpass.getpass("Resend API 키: ").strip()
        if not re.fullmatch(r"re_[A-Za-z0-9_]{10,}", resend):
            print("✗ Resend 키 모양이 아닙니다 (re_ 로 시작해야 합니다). 아무것도 저장하지 않았습니다.")
            return 1

    vals = fill(env, resend)
    save_env(ENV_FILE, vals)
    print("✓ 이 컴퓨터(config/.env)에 저장")

    worker = {"ADMIN_TOKEN": vals["SITE_ADMIN_TOKEN"], "COOKIE_SECRET": vals["WORKER_COOKIE_SECRET"],
              "VAPID_PUBLIC_KEY": public_key(vals["VAPID_PRIVATE_KEY"]), "RESEND_API_KEY": resend,
              "TEST_CODE": vals["TEST_CODE"]}
    ok = _run(["npx", "wrangler", "secret", "bulk"], json.dumps(worker), ROOT / "worker")
    print("✓ Cloudflare 에 저장" if ok else "✗ Cloudflare 저장 실패")
    for name in GITHUB_NAMES:
        done = _run(["gh", "secret", "set", name], vals[name], ROOT)
        print(f"✓ GitHub 에 저장: {name}" if done else f"✗ GitHub 저장 실패: {name}")
        ok = ok and done
    print("\n모두 끝났습니다." if ok else "\n실패한 것이 있습니다. 같은 명령을 다시 실행해도 됩니다.")
    if ok:
        print(f"시험 코드: {vals['TEST_CODE']}   (sejulbrief.com 첫 화면에 넣으세요. 남에게 알려 주지 마세요)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
