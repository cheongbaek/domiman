# -*- coding: utf-8 -*-
"""domiman 릴리스 만들기 (구현 명세 3·9절).

    python installer\\release\\make_release.py --version 261216f [--models DIR|ZIP] [--helper ZIP]
        [--reuse KEY=URL,sha256,size[,id[,exe]]] [--reuse-json 지난manifest.json] --sign [--out DIR] [--publish]

만드는 것(--out, 기본 installer\\release\\out\\<판>):
  domiman-app-<판>.zip            domiman.py + app.ico + VERSION
  requirements-<해시12>.lock.txt   requirements.lock.txt 사본
  <모델 id>.zip                    --models 를 줬을 때(craft_mlt_25k.pth, korean_g2.pth)
  <도우미 zip>                     --helper 를 줬을 때
  manifest.json (+ manifest.sig)   주소 = https://github.com/cheongbaek/domiman/releases/download/v<판>/<파일>
지난 릴리스에 이미 있는 자산(모델·도우미 등)은 --reuse / --reuse-json 으로 그 주소를 그대로 가리킨다.
--publish 는 gh release create v<판> 로 이번에 새로 만든 파일만 올린다(Public 리포 — 개인 키는 절대 넣지 않는다).
"""
import argparse
import datetime
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent              # installer\release
REPO = HERE.parent.parent                           # 리포 루트
BOOT = HERE.parent / "boot"
sys.path.insert(0, str(BOOT))
import ed25519  # noqa: E402

REPO_SLUG = "cheongbaek/domiman"
DEFAULT_KEY = Path.home() / ".domiman-release" / "ed25519_private.hex"
DEFAULT_MODELS_SRC = Path(r"C:\Program Files\domiman\_internal\ocr_model")
MODEL_FILES = ("craft_mlt_25k.pth", "korean_g2.pth")
DEFAULT_PYTHON = "3.14.11"
# domiman.py 최상위 import(잠금 파일의 패키지) — 갱신기가 환경을 만든 뒤 가져오기 시험을 한다
DEFAULT_IMPORTS = ["tkinter", "torch", "torchvision", "easyocr", "cv2", "numpy", "windows_capture",
                   "win32gui", "win32con", "win32api", "win32process", "pyautogui", "requests"]
ZIP_TIME = (2026, 1, 1, 0, 0, 0)                    # 같은 입력 → 같은 zip
RE_VER = re.compile(r"^\d{6}[a-z]{0,3}$")
RE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def die(msg):
    print("오류: " + msg, file=sys.stderr)
    sys.exit(2)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def entry(path, url):
    return {"url": url, "sha256": sha256_file(path), "size": path.stat().st_size}


def app_version_of(src):
    m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', src.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def zip_files(dest, items, compress=True):
    """items: [(zip 안 이름, 경로 또는 bytes)] — 시각 고정."""
    with zipfile.ZipFile(dest, "w") as z:
        for name, data in items:
            zi = zipfile.ZipInfo(name, ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
            zi.external_attr = 0o644 << 16
            if isinstance(data, (bytes, bytearray)):
                z.writestr(zi, data)
            else:
                with open(data, "rb") as src, z.open(zi, "w") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)


def parse_reuse(spec):
    """KEY=URL,sha256,size[,id[,exe]] → (key, entry)."""
    if "=" not in spec:
        die("--reuse 형식: KEY=URL,sha256,size[,id[,exe]]")
    key, rest = spec.split("=", 1)
    parts = rest.split(",")
    if len(parts) < 3:
        die("--reuse 형식: KEY=URL,sha256,size[,id[,exe]]")
    e = {"url": parts[0], "sha256": parts[1].lower(), "size": int(parts[2])}
    if len(parts) > 3:
        e["id"] = parts[3]
    if len(parts) > 4:
        e["exe"] = parts[4]
    return key.strip(), e


def check_entry(key, e):
    if not str(e.get("url", "")).startswith("https://"):
        die("%s: url 은 https" % key)
    if not re.fullmatch(r"[0-9a-f]{64}", str(e.get("sha256", ""))):
        die("%s: sha256" % key)
    if not isinstance(e.get("size"), int) or e["size"] <= 0:
        die("%s: size" % key)
    if key in ("models", "helper") and not RE_ID.match(str(e.get("id", ""))):
        die("%s: id 가 필요하다" % key)
    if key == "helper" and not str(e.get("exe", "")).lower().endswith(".exe"):
        die("helper: exe 가 필요하다")


def main():
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="domiman 릴리스 자산·매니페스트 만들기")
    ap.add_argument("--version", help="판(기본: domiman.py 의 APP_VERSION)")
    ap.add_argument("--app-src", default=str(REPO / "domiman.py"), help="앱 파일(기본: 리포 domiman.py)")
    ap.add_argument("--icon", default=str(REPO / "app.ico"))
    ap.add_argument("--lock", default=str(HERE / "requirements.lock.txt"))
    ap.add_argument("--python", default=DEFAULT_PYTHON)
    ap.add_argument("--models", help="ocr_model 폴더 또는 만들어 둔 zip (기본 소스 %s)" % DEFAULT_MODELS_SRC)
    ap.add_argument("--models-id", default="easyocr-ko-1")
    ap.add_argument("--helper", help="도우미 zip (예: hmmouse-1.0.0.zip — id = 파일 이름)")
    ap.add_argument("--helper-id")
    ap.add_argument("--helper-exe", default="HmMouse.exe")
    ap.add_argument("--reuse", action="append", default=[], help="KEY=URL,sha256,size[,id[,exe]] (KEY: app|lock|models|helper)")
    ap.add_argument("--reuse-json", help="지난 manifest.json(또는 같은 모양의 작은 JSON) — models·helper 를 그대로 쓴다")
    ap.add_argument("--imports", help="가져오기 시험 모듈(쉼표). 기본: domiman 최상위 import")
    ap.add_argument("--expires-days", type=int, default=180)
    ap.add_argument("--notes", default="")
    ap.add_argument("--base-url", help="자산 주소 앞부분(기본 GitHub releases/download/v<판>)")
    ap.add_argument("--out")
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--key", default=str(DEFAULT_KEY), help="개인 키 파일(내용은 찍지 않는다)")
    ap.add_argument("--pubkey", default=str(BOOT / "pubkey.txt"), help="서명 뒤 대조할 공개 키")
    ap.add_argument("--publish", action="store_true", help="gh release create 로 올린다(--sign 필요)")
    a = ap.parse_args()

    app_src = Path(a.app_src)
    if not app_src.is_file():
        die("앱 파일 없음: %s" % app_src)
    src_ver = app_version_of(app_src)
    ver = a.version or src_ver
    if not ver or not RE_VER.match(ver):
        die("판이 이상하다: %r" % ver)
    if src_ver != ver:
        die("--version %s 과 %s 의 APP_VERSION %r 이 다르다(건강 표시 이름이 어긋나 되돌리기가 일어난다)"
            % (ver, app_src.name, src_ver))
    if a.publish and not a.sign:
        die("--publish 에는 --sign 이 필요하다")
    base = (a.base_url or "https://github.com/%s/releases/download/v%s" % (REPO_SLUG, ver)).rstrip("/")
    out = Path(a.out) if a.out else HERE / "out" / ver
    out.mkdir(parents=True, exist_ok=True)
    for old in ("manifest.json", "manifest.sig"):
        if (out / old).exists():
            (out / old).unlink()
    new_files = []

    reuse = {}
    if a.reuse_json:
        j = json.loads(Path(a.reuse_json).read_text(encoding="utf-8"))
        for k in ("models", "helper"):
            if isinstance(j.get(k), dict):
                reuse[k] = {kk: j[k][kk] for kk in ("url", "sha256", "size", "id", "exe") if kk in j[k]}
    for spec in a.reuse:
        k, e = parse_reuse(spec)
        if k not in ("app", "lock", "models", "helper"):
            die("--reuse KEY 는 app|lock|models|helper")
        reuse[k] = e

    man = {"schema": 1, "version": ver}
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    man["created"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    man["expires"] = (now + datetime.timedelta(days=a.expires_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    man["python"] = a.python

    # 앱
    if "app" in reuse:
        man["app"] = reuse.pop("app")
    else:
        icon = Path(a.icon)
        if not icon.is_file():
            die("아이콘 없음: %s" % icon)
        name = "domiman-app-%s.zip" % ver
        zip_files(out / name, [("domiman.py", app_src), ("app.ico", icon), ("VERSION", ver.encode("ascii"))])
        man["app"] = entry(out / name, "%s/%s" % (base, name))
        new_files.append(name)

    # 잠금
    if "lock" in reuse:
        man["lock"] = reuse.pop("lock")
    else:
        lock = Path(a.lock)
        h12 = sha256_file(lock)[:12]
        name = "requirements-%s.lock.txt" % h12
        shutil.copyfile(lock, out / name)
        man["lock"] = entry(out / name, "%s/%s" % (base, name))
        new_files.append(name)

    # 모델
    if a.models:
        src = Path(a.models)
        name = "%s.zip" % a.models_id
        if src.is_dir():
            items = []
            for f in MODEL_FILES:
                if not (src / f).is_file():
                    die("모델 파일 없음: %s" % (src / f))
                items.append((f, src / f))
            print("모델 zip 만드는 중 (%s)…" % src)
            zip_files(out / name, items, compress=False)      # .pth 는 이미 압축돼 있다
        else:
            with zipfile.ZipFile(src) as z:
                names = set(z.namelist())
            if not set(MODEL_FILES) <= names:
                die("모델 zip 에 %s 가 없다" % ", ".join(MODEL_FILES))
            if src.resolve() != (out / name).resolve():
                shutil.copyfile(src, out / name)
        man["models"] = dict(id=a.models_id, **entry(out / name, "%s/%s" % (base, name)))
        new_files.append(name)
    elif "models" in reuse:
        man["models"] = reuse.pop("models")
    else:
        die("모델이 없다 — --models %s 또는 --reuse/--reuse-json" % DEFAULT_MODELS_SRC)

    # 도우미(없어도 된다)
    if a.helper:
        src = Path(a.helper)
        hid = a.helper_id or src.stem
        with zipfile.ZipFile(src) as z:
            if a.helper_exe not in z.namelist():
                die("도우미 zip 맨 위에 %s 가 없다" % a.helper_exe)
        name = "%s.zip" % hid
        if src.resolve() != (out / name).resolve():
            shutil.copyfile(src, out / name)
        man["helper"] = dict(id=hid, exe=a.helper_exe, **entry(out / name, "%s/%s" % (base, name)))
        new_files.append(name)
    elif "helper" in reuse:
        man["helper"] = reuse.pop("helper")

    for k in ("app", "lock", "models", "helper"):
        if k in man:
            check_entry(k, man[k])
    man["imports"] = [x.strip() for x in a.imports.split(",")] if a.imports else DEFAULT_IMPORTS
    man["notes"] = a.notes
    data = (json.dumps(man, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (out / "manifest.json").write_bytes(data)
    new_files.append("manifest.json")

    if a.sign:
        kp = Path(a.key)
        if str(kp.resolve()).lower().startswith("c:\\web\\"):
            die("개인 키가 C:\\web 안에 있다 — 쓰지 않는다")
        seed = ed25519.load_hex(kp.read_text(encoding="ascii"), 32)
        pub = ed25519.public_key(seed)
        want = ed25519.load_hex(Path(a.pubkey).read_text(encoding="ascii"), 32)
        if pub != want:
            die("개인 키가 %s 의 공개 키와 짝이 아니다" % a.pubkey)
        sig = ed25519.sign(seed, data)
        del seed
        if not ed25519.verify(want, data, sig):
            die("서명 자체 검증 실패")
        (out / "manifest.sig").write_text(sig.hex() + "\n", encoding="ascii")
        new_files.append("manifest.sig")
        print("서명 완료 (공개 키 %s…)" % want.hex()[:8])
    else:
        print("※ 서명 안 함(--sign 없음) — 갱신기는 서명 없는 매니페스트를 받지 않는다")

    print("결과: %s" % out)
    for k in ("app", "lock", "models", "helper"):
        if k in man:
            e = man[k]
            print("  %-7s %10d  %s  %s" % (k, e["size"], e["sha256"][:12], e["url"]))
    print("  새 파일: %s" % ", ".join(new_files))

    if a.publish:
        # 태그는 지금 커밋(브랜치 installer)에 단다 — --target 이 없으면 gh 가 기본 브랜치(main = 옛 exe 채널)에 태그를 단다
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True)
        if head.returncode != 0:
            die("git rev-parse HEAD 실패 — 리포 안에서 실행할 것")
        cmd = ["gh", "release", "create", "v%s" % ver] + [str(out / f) for f in new_files] + \
              ["--repo", REPO_SLUG, "--target", head.stdout.strip(), "--title", "domiman %s" % ver,
               "--notes", a.notes or ver, "--latest"]
        print("올리기: " + " ".join(cmd[:4]) + " …")
        r = subprocess.run(cmd)
        if r.returncode != 0:
            die("gh release create 실패(%d)" % r.returncode)
        print("올림 완료: https://github.com/%s/releases/tag/v%s" % (REPO_SLUG, ver))


if __name__ == "__main__":
    main()
