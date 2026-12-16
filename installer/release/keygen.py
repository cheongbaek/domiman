# -*- coding: utf-8 -*-
"""domiman 배포 서명 키 만들기 (구현 명세 1절).

    python installer\\release\\keygen.py                 새 키 쌍(이미 있으면 거절)
    python installer\\release\\keygen.py --pubkey-only   있는 개인 키에서 boot\\pubkey.txt 만 다시 쓰기

- 개인 키: %USERPROFILE%\\.domiman-release\\ed25519_private.hex (C:\\web 밖 — C:\\web 은 비공개 리포로 통째 백업된다)
  권한은 지금 사용자·Administrators·SYSTEM 만(icacls). 덮어쓰지 않는다
- 공개 키: installer\\boot\\pubkey.txt (32바이트 hex 한 줄)
- 개인 키는 화면·로그에 절대 찍지 않는다
"""
import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "boot"))
import ed25519  # noqa: E402

KEY_DIR = Path.home() / ".domiman-release"
KEY_FILE = KEY_DIR / "ed25519_private.hex"
PUB_FILE = HERE.parent / "boot" / "pubkey.txt"


def _current_sid():
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True,
                         text=True, check=True).stdout.strip()
    sid = out.rsplit(",", 1)[-1].strip().strip('"')
    if not sid.startswith("S-1-"):
        raise RuntimeError("현재 사용자 SID 를 못 읽음: %r" % out)
    return sid


def _lock_down(path, inherit):
    """상속을 끊고 지금 사용자·Administrators(S-1-5-32-544)·SYSTEM(S-1-5-18)만 모든 권한."""
    flag = "(OI)(CI)F" if inherit else "F"
    cmd = ["icacls", str(path), "/inheritance:r",
           "/grant:r", "*%s:%s" % (_current_sid(), flag),
           "/grant:r", "*S-1-5-32-544:%s" % flag,
           "/grant:r", "*S-1-5-18:%s" % flag]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("icacls 실패(%d): %s" % (r.returncode, (r.stdout + r.stderr).strip()))


def _check_outside_web(path):
    p = str(path.resolve()).lower()
    if p.startswith("c:\\web\\") or p == "c:\\web":
        raise SystemExit("개인 키를 C:\\web 안에 둘 수 없다: %s" % path)


def write_pub(pub):
    PUB_FILE.write_text(pub.hex() + "\n", encoding="ascii")
    print("공개 키 → %s" % PUB_FILE)
    print("공개 키: %s (앞 8자 %s)" % (pub.hex(), pub.hex()[:8]))


def read_private():
    return ed25519.load_hex(KEY_FILE.read_text(encoding="ascii"), 32)


def main():
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(errors="replace")  # cp949 콘솔·파이프에서 죽지 않게
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="domiman 배포 서명 키 만들기")
    ap.add_argument("--pubkey-only", action="store_true",
                    help="있는 개인 키에서 공개 키 파일만 다시 쓴다")
    a = ap.parse_args()
    _check_outside_web(KEY_FILE)

    if a.pubkey_only:
        if not KEY_FILE.exists():
            raise SystemExit("개인 키가 없다: %s" % KEY_FILE)
        write_pub(ed25519.public_key(read_private()))
        return

    if KEY_FILE.exists():
        raise SystemExit("이미 개인 키가 있다 — 덮어쓰지 않는다: %s\n"
                         "(공개 키만 다시 쓰려면 --pubkey-only)" % KEY_FILE)
    # 폴더부터 잠그고(상속) 그 안에 파일을 만든다 — 잠깐이라도 넓은 권한으로 존재하지 않게
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    _lock_down(KEY_DIR, inherit=True)
    seed = secrets.token_bytes(32)
    fd = os.open(str(KEY_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(seed.hex().encode("ascii") + b"\n")
    _lock_down(KEY_FILE, inherit=False)
    print("개인 키 → %s (권한: 지금 사용자·Administrators·SYSTEM)" % KEY_FILE)

    # 다시 읽어 서명·검증 한 번(파일이 온전한지)
    seed2 = read_private()
    pub = ed25519.public_key(seed2)
    probe = b"domiman keygen self-test"
    if seed2 != seed or not ed25519.verify(pub, probe, ed25519.sign(seed2, probe)):
        raise SystemExit("자체 시험 실패 — 키 파일을 확인할 것")
    write_pub(pub)
    print("※ 개인 키 파일을 USB 등에 오프라인 사본으로 따로 보관할 것(잃으면 갱신으로는 키를 바꿀 수 없다)")


if __name__ == "__main__":
    main()
