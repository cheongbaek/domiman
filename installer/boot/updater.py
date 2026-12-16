# -*- coding: utf-8 -*-
"""domiman 설치·갱신기 (구현 명세 4절) — 표준 라이브러리만.

    python updater.py install [--home DIR] [--manifest-url URL] [--offline-dir DIR] [--yes]
    python updater.py check   [--home DIR] [--manifest-url URL] [--json]
    python updater.py apply   [--home DIR] [--manifest-url URL] [--offline-dir DIR] [--yes]
    python updater.py status  [--home DIR] [--json]

- 서명(boot\\pubkey.txt, Ed25519)을 맞춰 보기 전에는 매니페스트의 어떤 값도 믿지 않는다
- 모든 층을 새 폴더에 만들고 state\\current.json 을 원자적으로 바꾼다(직전 조합 = prev, 새 조합 = trial)
- apply/install 의 마지막 줄: RESULT ok <판> / RESULT uptodate <판> / RESULT fail <까닭>(종료 코드 1)
- check --json: stdout 에 JSON 한 줄만 {"current","latest","update","notes","error"}
- 시험용: 환경 변수 DOMIMAN_UV 로 uv.exe 위치를 바꿀 수 있다
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import ed25519  # noqa: E402

UPDATER_VERSION = "1"
DEFAULT_MANIFEST_URL = "https://github.com/cheongbaek/domiman/releases/latest/download/manifest.json"
SCHEMA = 1
UA = "domiman-updater/" + UPDATER_VERSION

# 크기 상한
MAX_MANIFEST = 64 * 1024
MAX_SIG = 1024
CAPS = {"app": 64 << 20, "lock": 8 << 20, "models": (2 << 30) - 1, "helper": 1 << 30}
MAX_UNZIP = 4 << 30
MAX_ZIP_FILES = 20000

RE_VER = re.compile(r"^\d{6}[a-z]{0,3}$")
RE_PY = re.compile(r"^3\.\d{1,2}\.\d{1,3}$")
RE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RE_EXE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.exe$", re.I)
RE_SHA = re.compile(r"^[0-9a-f]{64}$")
RE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$")
RE_MOD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | \
    {"COM%d" % i for i in range(10)} | {"LPT%d" % i for i in range(10)}

OK_MARK = ".domiman-ok"          # 다 만든 폴더 표시(없으면 반쯤 만든 것 → 지운다)
DEFAULT_IMPORTS = ["tkinter", "ssl"]
APP_FILES = ("domiman.py", "app.ico", "VERSION")
MODEL_FILES = ("craft_mlt_25k.pth", "korean_g2.pth")

_JSON_MODE = False


class Fail(Exception):
    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail) if detail else code)
        self.code = code
        self.detail = detail


# ── 출력 ─────────────────────────────────────────────
_LOG_FP = None      # install/apply 때 {home}\\state\\install.log (설치 창이 닫혀도 까닭을 볼 수 있게)


def out(msg="", end="\n"):
    """사람이 볼 줄. check --json 일 때는 stdout 을 JSON 한 줄만 쓰도록 stderr 로. install/apply 는 로그 파일에도."""
    st = sys.stderr if _JSON_MODE else sys.stdout
    try:
        st.write(msg + end)
        st.flush()
    except Exception:
        pass
    if _LOG_FP is not None:
        try:
            _LOG_FP.write(msg + end)
            _LOG_FP.flush()
        except Exception:
            pass


def _fix_streams():
    """콘솔이면 그대로(유니코드), 파이프·파일이면 UTF-8 — 부르는 쪽이 늘 UTF-8 로 읽으면 된다."""
    for st in (sys.stdout, sys.stderr):
        try:
            if st.isatty():
                st.reconfigure(errors="replace")
            else:
                st.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _mb(n):
    return "%.1f MB" % (n / 1048576.0)


# ── 경로 ─────────────────────────────────────────────
class Home:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.uv = Path(os.environ.get("DOMIMAN_UV") or (self.root / "uv" / "uv.exe"))
        self.python_dir = self.root / "python"
        self.env = self.root / "env"
        self.app = self.root / "app"
        self.models = self.root / "models"
        self.helper = self.root / "helper"
        self.state = self.root / "state"
        self.health = self.state / "health"
        self.cache_uv = self.root / "cache" / "uv"
        self.cache_dl = self.root / "cache" / "dl"
        self.current = self.state / "current.json"
        self.python_txt = self.state / "python.txt"


def _norm(p):
    return os.path.normcase(os.path.realpath(str(p)))


def read_current(h):
    """(current dict 또는 None, 깨졌는가)."""
    if not h.current.exists():
        return None, False
    try:
        cur = json.loads(h.current.read_text(encoding="utf-8"))
        if not isinstance(cur, dict) or not RE_VER.match(str(cur.get("version", ""))):
            raise ValueError("형식")
        for k in ("python", "pythonw", "app_dir", "env_dir", "models_dir"):
            if not isinstance(cur.get(k), str):
                raise ValueError(k)
        if cur.get("prev") is not None and not isinstance(cur.get("prev"), dict):
            raise ValueError("prev")
        return cur, False
    except Exception:
        return None, True


def write_json_atomic(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.tmp%d" % (path.name, os.getpid()))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _rmtree(p):
    def onerr(func, path, exc):
        try:
            os.chmod(path, stat.S_IWRITE)   # 읽기 전용 파일
            func(path)
        except Exception:
            raise
    if sys.version_info >= (3, 12):
        shutil.rmtree(p, onexc=onerr)
    else:
        shutil.rmtree(p, onerror=lambda f, pth, ei: onerr(f, pth, ei[1]))


def read_mark(d):
    try:
        m = json.loads((Path(d) / OK_MARK).read_text(encoding="utf-8"))
        return m if isinstance(m, dict) else None
    except Exception:
        return None


def write_mark(d, **kw):
    kw["at"] = _iso(_now())
    (Path(d) / OK_MARK).write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")


# ── 잠금(갱신기 하나만) ───────────────────────────────
class UpdateLock:
    def __init__(self, h):
        self.path = h.state / "updater.lock"
        self.f = None

    def __enter__(self):
        import msvcrt
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+b")
        self.f.seek(0)
        try:
            msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.f.close()
            raise Fail("busy", "다른 갱신기가 실행 중")
        return self

    def __exit__(self, *a):
        try:
            import msvcrt
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        self.f.close()


# ── 받기 ─────────────────────────────────────────────
def url_name(url):
    name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
    if not RE_FILE.match(name) or name.upper().split(".")[0] in WIN_RESERVED:
        raise Fail("bad-url", "파일 이름이 이상함: %r" % name)
    return name


def sig_url_for(url):
    return url[:-5] + ".sig" if url.endswith(".json") else url + ".sig"


def _http_open(url, timeout=30):
    if not url.lower().startswith("https://"):
        raise Fail("bad-url", "https 만 받는다: %s" % url)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=timeout)


def _retry(fn, what):
    last = None
    for i, wait in enumerate((0, 2, 5)):
        if wait:
            out("  (%s 다시 시도 %d — %s)" % (what, i, last))
            time.sleep(wait)
        try:
            return fn()
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise Fail("http-%d" % e.code, what)
            last = "HTTP %d" % e.code
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            last = str(getattr(e, "reason", e))
    raise Fail("network", "%s: %s" % (what, last))


def fetch_small(url, offline_dir, limit):
    """매니페스트·서명처럼 작은 파일 → bytes."""
    if offline_dir:
        p = Path(offline_dir) / url_name(url)
        if not p.is_file():
            raise Fail("not-found", str(p))
        if p.stat().st_size > limit:
            raise Fail("too-big", p.name)
        return p.read_bytes()

    def go():
        with _http_open(url) as r:
            data = r.read(limit + 1)
        if len(data) > limit:
            raise Fail("too-big", url)
        return data
    return _retry(go, url_name(url))


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


class _Progress:
    def __init__(self, label, total):
        self.label, self.total, self.done = label, total, 0
        self.tty = bool(getattr(sys.stdout, "isatty", lambda: False)()) and not _JSON_MODE
        self.last_t, self.last_q = 0.0, -1

    def add(self, n):
        self.done += n
        now = time.monotonic()
        pct = int(self.done * 100 / self.total) if self.total else 100
        if self.tty:
            if now - self.last_t >= 0.5 or self.done >= self.total:
                self.last_t = now
                out("\r  %-7s %s / %s  %3d%%" % (self.label, _mb(self.done), _mb(self.total), pct), end="")
        elif pct // 25 != self.last_q:
            self.last_q = pct // 25
            out("  %-7s %s / %s  %3d%%" % (self.label, _mb(self.done), _mb(self.total), pct))

    def end(self):
        if self.tty:
            out("")


def fetch_asset(h, key, item, offline_dir):
    """cache\\dl 로 받고 크기·sha256 확인 → 경로. 이미 맞는 파일이 있으면 그대로."""
    name = url_name(item["url"])
    h.cache_dl.mkdir(parents=True, exist_ok=True)
    dest = h.cache_dl / name
    size, want = item["size"], item["sha256"]
    if dest.is_file() and dest.stat().st_size == size and sha256_file(dest) == want:
        out("  %-7s 이미 받아 둠 (%s)" % (key, _mb(size)))
        return dest
    part = h.cache_dl / (name + ".part")

    def go():
        hs = hashlib.sha256()
        got = 0
        pr = _Progress(key, size)
        if offline_dir:
            src_path = Path(offline_dir) / name
            if not src_path.is_file():
                raise Fail("not-found", str(src_path))
            src = open(src_path, "rb")
        else:
            src = _http_open(item["url"], timeout=60)
            cl = src.headers.get("Content-Length")
            if cl and cl.isdigit() and int(cl) > size:
                src.close()
                raise Fail("too-big", "%s: %s > %d" % (name, cl, size))
        try:
            with src, open(part, "wb") as f:
                while True:
                    b = src.read(1 << 20)
                    if not b:
                        break
                    got += len(b)
                    if got > size:
                        raise Fail("too-big", "%s: 적힌 크기 %d 를 넘음" % (name, size))
                    hs.update(b)
                    f.write(b)
                    pr.add(len(b))
        finally:
            pr.end()
        if got != size:
            raise Fail("bad-size", "%s: %d != %d" % (name, got, size))
        if hs.hexdigest() != want:
            raise Fail("bad-sha256", name)
        os.replace(part, dest)
        return dest
    try:
        return _retry(go, name) if not offline_dir else go()
    finally:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass


# ── 매니페스트 ────────────────────────────────────────
def load_pubkey():
    try:
        return ed25519.load_hex((HERE / "pubkey.txt").read_text(encoding="ascii"), 32)
    except Exception as e:
        raise Fail("no-pubkey", str(e))


def _item(m, key, required):
    it = m.get(key)
    if it is None:
        if required:
            raise Fail("bad-manifest", "%s 없음" % key)
        return None
    if not isinstance(it, dict):
        raise Fail("bad-manifest", key)
    url, sha, size = it.get("url"), it.get("sha256"), it.get("size")
    if not isinstance(url, str) or not url.lower().startswith("https://"):
        raise Fail("bad-manifest", "%s.url" % key)
    url_name(url)
    if not isinstance(sha, str) or not RE_SHA.match(sha):
        raise Fail("bad-manifest", "%s.sha256" % key)
    if not isinstance(size, int) or isinstance(size, bool) or not (0 < size <= CAPS[key]):
        raise Fail("bad-manifest", "%s.size" % key)
    if key in ("models", "helper"):
        if not isinstance(it.get("id"), str) or not RE_ID.match(it["id"]) or it["id"].endswith("."):
            raise Fail("bad-manifest", "%s.id" % key)
    if key == "helper":
        if not isinstance(it.get("exe"), str) or not RE_EXE.match(it["exe"]):
            raise Fail("bad-manifest", "helper.exe")
    return it


def get_manifest(url, offline_dir):
    """받기 → 서명 검증 → 형식 검사. (manifest dict, 기한 지남?)"""
    data = fetch_small(url, offline_dir, MAX_MANIFEST)
    sig_txt = fetch_small(sig_url_for(url), offline_dir, MAX_SIG)
    try:
        sig = ed25519.load_hex(sig_txt.decode("ascii"), 64)
    except Exception:
        raise Fail("bad-signature", "서명 파일 형식")
    if not ed25519.verify(load_pubkey(), data, sig):
        raise Fail("bad-signature", "서명이 맞지 않음")
    # ↓ 여기부터 서명된 내용
    try:
        m = json.loads(data.decode("utf-8"))
    except Exception:
        raise Fail("bad-manifest", "JSON")
    if not isinstance(m, dict) or m.get("schema") != SCHEMA:
        raise Fail("bad-manifest", "schema")
    if not isinstance(m.get("version"), str) or not RE_VER.match(m["version"]):
        raise Fail("bad-manifest", "version")
    if not isinstance(m.get("python"), str) or not RE_PY.match(m["python"]):
        raise Fail("bad-manifest", "python")
    try:
        exp = datetime.datetime.fromisoformat(str(m.get("expires")).replace("Z", "+00:00"))
        if exp.tzinfo is None:
            raise ValueError
    except Exception:
        raise Fail("bad-manifest", "expires")
    for k, req in (("app", True), ("lock", True), ("models", True), ("helper", False)):
        m[k] = _item(m, k, req)
    imps = m.get("imports", DEFAULT_IMPORTS)
    if not isinstance(imps, list) or len(imps) > 64 or \
            not all(isinstance(x, str) and RE_MOD.match(x) for x in imps):
        raise Fail("bad-manifest", "imports")
    m["imports"] = imps
    if not isinstance(m.get("notes", ""), str):
        m["notes"] = ""
    return m, _now() >= exp


# ── uv ───────────────────────────────────────────────
def uv_env(h, downloads):
    drop = ("UV_", "VIRTUAL_ENV", "CONDA_", "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(drop)}
    env["UV_PYTHON_INSTALL_DIR"] = str(h.python_dir)
    env["UV_CACHE_DIR"] = str(h.cache_uv)
    env["UV_NO_CONFIG"] = "1"
    if not downloads:
        env["UV_PYTHON_DOWNLOADS"] = "never"   # 시스템·다른 파이썬을 줍거나 받지 않게
    return env


def run_uv(h, args, downloads=False):
    if not h.uv.is_file():
        raise Fail("no-uv", str(h.uv))
    out("  > uv " + " ".join(args))
    sys.stdout.flush()
    r = subprocess.run([str(h.uv)] + args, env=uv_env(h, downloads), cwd=str(h.root),
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise Fail("uv", "uv %s 실패(종료 코드 %d)" % (args[0] + " " + args[1] if len(args) > 1 else args[0],
                                                   r.returncode))


def find_python(h, ver):
    """python\\cpython-<판>-windows-*\\ (부 판 링크 폴더는 빼고) → 폴더 또는 None."""
    exact = h.python_dir / ("cpython-%s-windows-x86_64-none" % ver)
    cands = [exact] + sorted(h.python_dir.glob("cpython-%s-windows-*" % ver)) if h.python_dir.is_dir() else [exact]
    for d in cands:
        if d.is_dir() and not d.is_symlink() and (d / "python.exe").is_file() and (d / "pythonw.exe").is_file():
            return d
    return None


def ensure_python(h, ver):
    d = find_python(h, ver)
    if d is None:
        out("[파이썬] %s 설치" % ver)
        run_uv(h, ["python", "install", ver, "--no-bin", "--no-registry"], downloads=True)
        d = find_python(h, ver)
        if d is None:
            raise Fail("python", "설치 뒤에도 cpython-%s 폴더가 없음" % ver)
    py, pyw = d / "python.exe", d / "pythonw.exe"
    r = subprocess.run([str(py), "-I", "-c", "import tkinter, ssl, sqlite3, ctypes"],
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise Fail("python", "파이썬 %s 시험 실패: %s" % (ver, (r.stderr or "").strip()[-300:]))
    h.state.mkdir(parents=True, exist_ok=True)
    h.python_txt.write_text(str(py), encoding="utf-8")   # 한 줄, 줄바꿈 없음
    return py, pyw


# ── 계획 ─────────────────────────────────────────────
def _refs(cur):
    """current·prev 가 가리키는 폴더(정규화)."""
    keep = set()
    for c in (cur, (cur or {}).get("prev")):
        if not isinstance(c, dict):
            continue
        for k in ("app_dir", "env_dir", "models_dir"):
            if isinstance(c.get(k), str):
                keep.add(_norm(c[k]))
        if isinstance(c.get("helper_exe"), str) and c["helper_exe"]:
            keep.add(_norm(Path(c["helper_exe"]).parent))
    return keep


def _complete(d, **want):
    m = read_mark(d)
    return bool(m) and all(m.get(k) == v for k, v in want.items())


def pick_env_dir(h, m, cur):
    """잠금 해시12 폴더. 같은 잠금이 다른 파이썬 판으로 이미 쓰이고 있으면 <해시12>-py<판>."""
    lock_sha, pyver = m["lock"]["sha256"], m["python"]
    base = lock_sha[:12]
    names = [base, "%s-py%s" % (base, pyver)]
    for n in names:
        if _complete(h.env / n, sha256=lock_sha, python=pyver):
            return h.env / n, False
    refs = _refs(cur)
    for n in names:
        if _norm(h.env / n) not in refs:
            return h.env / n, True
    raise Fail("env", "환경 폴더 이름이 모두 쓰이고 있음")


def make_plan(h, m, cur):
    pyver = m["python"]
    p = {"python_missing": find_python(h, pyver) is None}
    p["env_dir"], p["env_new"] = pick_env_dir(h, m, cur)
    p["app_dir"] = h.app / m["version"]
    p["app_new"] = not _complete(p["app_dir"], sha256=m["app"]["sha256"])
    p["models_dir"] = h.models / m["models"]["id"]
    p["models_new"] = not _complete(p["models_dir"], sha256=m["models"]["sha256"])
    hp = m.get("helper")
    if hp:
        p["helper_dir"] = h.helper / hp["id"]
        p["helper_new"] = not _complete(p["helper_dir"], sha256=hp["sha256"])
        p["driver"] = p["helper_new"] or not cur or cur.get("helper_id") != hp["id"]
    else:
        p["helper_dir"], p["helper_new"], p["driver"] = None, False, False
    p["fetch"] = [k for k, new in (("lock", p["env_new"]), ("app", p["app_new"]),
                                   ("models", p["models_new"]), ("helper", p["helper_new"])) if new]
    p["bytes"] = sum(m[k]["size"] for k in p["fetch"])
    p["work"] = bool(p["fetch"] or p["python_missing"] or p["driver"])
    return p


def show_plan(m, cur, p):
    out("바꿀 것: 판 %s → %s" % ((cur or {}).get("version", "(없음)"), m["version"]))
    if p["python_missing"]:
        out("  - 파이썬 %s 설치" % m["python"])
    for k in p["fetch"]:
        out("  - %-7s 받기 %s" % (k, _mb(m[k]["size"])))
    if p["env_new"]:
        out("  - 패키지 환경 새로 만들기 (env\\%s)" % p["env_dir"].name)
    if p["driver"]:
        out("  - 가상 마우스 드라이버 설치·갱신")
    out("  받을 양 %s (패키지 내려받기는 따로)" % _mb(p["bytes"]))
    if m.get("notes"):
        out("  바뀐 점: %s" % m["notes"])


# ── 풀기 ─────────────────────────────────────────────
def _safe_parts(name):
    n = name.replace("\\", "/")
    if not n or n.startswith("/") or ":" in n or "\x00" in n:
        raise Fail("zip-slip", repr(name))
    parts = [x for x in n.split("/") if x]
    for x in parts:
        if x in (".", "..") or x.endswith((".", " ")) or x.split(".")[0].upper() in WIN_RESERVED:
            raise Fail("zip-slip", repr(name))
    return parts


def safe_extract(zpath, dest, must_have, sha):
    """zip 을 dest.tmp 에 풀고(밖으로 나가는 경로·링크 거부) dest 로 옮긴 뒤 완료 표시."""
    tmp = dest.with_name(dest.name + ".tmp")
    for d in (tmp, dest):
        if d.exists():
            _rmtree(d)
    tmp.mkdir(parents=True)
    root = os.path.realpath(str(tmp))
    total = 0
    try:
        with zipfile.ZipFile(zpath) as z:
            infos = z.infolist()
            if len(infos) > MAX_ZIP_FILES:
                raise Fail("bad-zip", "파일이 너무 많음")
            for zi in infos:
                parts = _safe_parts(zi.filename)
                if not parts:
                    continue
                if (zi.external_attr >> 16) & 0o170000 == 0o120000:
                    raise Fail("zip-slip", "링크 %r" % zi.filename)
                total += zi.file_size
                if total > MAX_UNZIP:
                    raise Fail("bad-zip", "풀린 크기가 너무 큼")
                target = os.path.realpath(os.path.join(root, *parts))
                if os.path.commonpath([root, target]) != root or target == root:
                    raise Fail("zip-slip", repr(zi.filename))
                if zi.is_dir():
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                left = zi.file_size
                with z.open(zi) as src, open(target, "xb") as dst:   # 같은 이름 두 번 = 거부
                    while True:
                        b = src.read(1 << 20)
                        if not b:
                            break
                        left -= len(b)
                        if left < 0:
                            raise Fail("bad-zip", "적힌 크기를 넘음 %r" % zi.filename)
                        dst.write(b)
    except zipfile.BadZipFile as e:
        raise Fail("bad-zip", str(e))
    for f in must_have:
        if not (tmp / f).is_file():
            raise Fail("bad-zip", "%s 없음: %s" % (dest.name, f))
    os.replace(tmp, dest)
    write_mark(dest, sha256=sha)


# ── 적용 ─────────────────────────────────────────────
def cleanup(h, cur, broken, extra=()):
    """current·prev(+이번에 쓸 extra)가 가리키지 않는 app·env·models·helper 폴더와 지난 건강 표시를 지운다."""
    if broken:
        out("  (current.json 이 깨져 정리는 건너뜀)")
        return
    keep = _refs(cur) | {_norm(d) for d in extra if d}
    for base in (h.app, h.env, h.models, h.helper):
        if not base.is_dir():
            continue
        for d in base.iterdir():
            if _norm(d) in keep:
                continue
            try:
                if d.is_dir() and not d.is_symlink():
                    _rmtree(d)
                else:
                    d.unlink()
                out("  정리: %s\\%s" % (base.name, d.name))
            except OSError as e:
                out("  정리 못 함(사용 중?): %s — %s" % (d, e))
    vers = {c.get("version") for c in (cur, (cur or {}).get("prev")) if isinstance(c, dict)}
    if h.health.is_dir():
        for f in h.health.glob("*.ok"):
            if f.stem not in vers:
                try:
                    f.unlink()
                except OSError:
                    pass


def build_env(h, m, env_dir, py, lock_path):
    out("[환경] env\\%s 만들기" % env_dir.name)
    if env_dir.exists():
        _rmtree(env_dir)
    h.env.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    run_uv(h, ["venv", str(env_dir), "--python", str(py), "--no-project"])
    run_uv(h, ["pip", "sync", "--python", str(env_dir / "Scripts" / "python.exe"),
               "--require-hashes", "--compile-bytecode", str(lock_path)])
    imps = m["imports"]
    out("  가져오기 시험: %s" % ", ".join(imps))
    r = subprocess.run([str(env_dir / "Scripts" / "python.exe"), "-I", "-c", "import " + ", ".join(imps)],
                       capture_output=True, text=True, timeout=600, cwd=str(h.state),
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise Fail("env", "가져오기 시험 실패: %s" % (r.stderr or "").strip()[-400:])
    write_mark(env_dir, sha256=m["lock"]["sha256"], python=m["python"])
    out("  환경 완료 (%.0f초)" % (time.monotonic() - t0))


def run_driver(exe):
    out("[드라이버] %s --install-driver" % exe.name)
    sys.stdout.flush()
    try:
        r = subprocess.run([str(exe), "--install-driver"], cwd=str(exe.parent),
                           stdin=subprocess.DEVNULL, timeout=600)
    except subprocess.TimeoutExpired:
        raise Fail("driver", "시간 초과")
    except OSError as e:
        raise Fail("driver", str(e))
    if r.returncode != 0:
        raise Fail("driver", "종료 코드 %d" % r.returncode)


def _strip(c):
    c = dict(c)
    c.pop("prev", None)
    c.pop("trial", None)
    return c


def do_apply(h, a, install):
    h.state.mkdir(parents=True, exist_ok=True)
    with UpdateLock(h):
        cur, broken = read_current(h)
        if broken:
            out("※ state\\current.json 이 깨져 있다 — 새로 설치한다")
        m, expired = get_manifest(a.manifest_url, a.offline_dir)
        out("매니페스트 %s (서명 확인됨, 만든 때 %s, 기한 %s)" % (m["version"], m.get("created", "?"), m.get("expires")))
        if cur:
            if m["version"] < cur["version"]:
                raise Fail("rollback", "매니페스트 판 %s 이 설치된 판 %s 보다 낮음" % (m["version"], cur["version"]))
            if expired:
                out("매니페스트 기한이 지났다 — 갱신 없음으로 본다")
                return "uptodate", cur["version"]
            if m["version"] == cur["version"] and not install:
                return "uptodate", cur["version"]
        elif expired:
            raise Fail("expired", "매니페스트 기한 지남(%s)" % m.get("expires"))

        p = make_plan(h, m, cur)
        # 지난번에 반쯤 만든 폴더 등 — 이번에 쓸(또는 다시 만들) 폴더는 남긴다
        cleanup(h, cur, broken, (p["env_dir"], p["app_dir"], p["models_dir"], p["helper_dir"]))
        same = cur and m["version"] == cur["version"]
        if same and not p["work"]:
            ensure_python(h, m["python"])           # python.txt 는 늘 맞춰 둔다
            return "uptodate", cur["version"]
        show_plan(m, cur, p)
        if not a.yes:
            if not sys.stdin or not sys.stdin.isatty():
                raise Fail("need-yes", "확인할 수 없는 실행 — --yes 를 줄 것")
            try:
                ans = input("계속할까요? [y/N] ")
            except EOFError:                         # NUL 입력도 isatty()=True 로 보인다
                out("")                              # RESULT 가 줄 맨 앞에 오게
                raise Fail("need-yes", "확인할 수 없는 실행 — --yes 를 줄 것")
            if ans.strip().lower() not in ("y", "yes", "ㅛ"):
                raise Fail("cancelled", "사용자가 취소")

        # 2. 받기
        out("[받기]")
        files = {k: fetch_asset(h, k, m[k], a.offline_dir) for k in p["fetch"]}
        # 3. 파이썬
        py, pyw = ensure_python(h, m["python"])
        # 4. 환경
        if p["env_new"]:
            build_env(h, m, p["env_dir"], py, files["lock"])
        # 5. 풀기
        if p["app_new"]:
            out("[앱] app\\%s" % m["version"])
            safe_extract(files["app"], p["app_dir"], APP_FILES, m["app"]["sha256"])
            v = (p["app_dir"] / "VERSION").read_text(encoding="utf-8").strip()
            if v != m["version"]:
                _rmtree(p["app_dir"])
                raise Fail("bad-app", "VERSION %r 이 매니페스트 판과 다름" % v)
        if p["models_new"]:
            out("[모델] models\\%s" % m["models"]["id"])
            safe_extract(files["models"], p["models_dir"], MODEL_FILES, m["models"]["sha256"])
        helper_exe = None
        if m.get("helper"):
            if p["helper_new"]:
                out("[도우미] helper\\%s" % m["helper"]["id"])
                safe_extract(files["helper"], p["helper_dir"], (m["helper"]["exe"],), m["helper"]["sha256"])
            helper_exe = p["helper_dir"] / m["helper"]["exe"]
            # 6. 드라이버
            if p["driver"]:
                run_driver(helper_exe)

        # 7. current.json
        if cur and same:
            prev = cur.get("prev")
        elif cur and cur.get("trial") and isinstance(cur.get("prev"), dict):
            prev = cur["prev"]                       # 한 번도 건강 확인 안 된 판보다 마지막으로 성공한 판
        else:
            prev = _strip(cur) if cur else None
        new = {
            "version": m["version"], "python": str(py), "pythonw": str(pyw), "python_version": m["python"],
            "app_dir": str(p["app_dir"]), "env_dir": str(p["env_dir"]),
            "models_dir": str(p["models_dir"]), "models_id": m["models"]["id"],
            "helper_exe": str(helper_exe) if helper_exe else None,
            "helper_id": m["helper"]["id"] if m.get("helper") else None,
            "lock_sha256": m["lock"]["sha256"], "applied": _iso(_now()),
            "trial": True, "prev": prev,
        }
        write_json_atomic(h.current, new)
        out("current.json → %s (trial, 직전 %s)" % (m["version"], (prev or {}).get("version", "없음")))
        # 정리: 이제 안 쓰는 폴더와 내려받은 파일
        cleanup(h, new, False)
        for f in h.cache_dl.glob("*") if h.cache_dl.is_dir() else []:
            try:
                f.unlink()
            except OSError:
                pass
        return "ok", m["version"]


def cmd_apply(h, a, install):
    t0 = time.monotonic()
    try:
        res, ver = do_apply(h, a, install)
        out("(%.0f초)" % (time.monotonic() - t0))
        out("RESULT %s %s" % (res, ver))
        return 0
    except Fail as e:
        out("RESULT fail %s" % e)
        return 1
    except KeyboardInterrupt:
        out("RESULT fail interrupted")
        return 1
    except Exception as e:
        import traceback
        out(traceback.format_exc().rstrip())
        out("RESULT fail error: %s: %s" % (type(e).__name__, e))
        return 1


def cmd_check(h, a):
    cur, broken = read_current(h)
    res = {"current": cur["version"] if cur else None, "latest": None, "update": False,
           "notes": "", "error": None}
    code = 0
    try:
        m, expired = get_manifest(a.manifest_url, a.offline_dir)
        res["latest"], res["notes"] = m["version"], m.get("notes", "")
        if cur and m["version"] < cur["version"]:
            raise Fail("rollback", "매니페스트 판이 설치된 판보다 낮음")
        res["update"] = (not expired) and (not cur or m["version"] > cur["version"])
    except Fail as e:
        res["update"], res["error"], code = False, str(e), 1
    except Exception as e:
        res["update"], res["error"], code = False, "error: %s: %s" % (type(e).__name__, e), 1
    if a.json:
        sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
        sys.stdout.flush()
    else:
        out("설치된 판: %s%s" % (res["current"] or "(없음)", " (current.json 깨짐)" if broken else ""))
        out("최신 판:   %s" % (res["latest"] or "?"))
        if res["error"]:
            out("오류: %s" % res["error"])
        elif res["update"]:
            out("새 판이 있다." + ("  바뀐 점: " + res["notes"] if res["notes"] else ""))
        else:
            out("새 판 없음.")
    return code


def cmd_status(h, a):
    cur, broken = read_current(h)
    if a.json:
        sys.stdout.write(json.dumps({"current": cur, "broken": broken}, ensure_ascii=True) + "\n")
        return 0 if cur else 1
    out("설치 폴더: %s" % h.root)
    out("uv: %s%s" % (h.uv, "" if h.uv.is_file() else " (없음)"))
    if h.python_txt.is_file():
        out("python.txt: %s" % h.python_txt.read_text(encoding="utf-8").strip())
    if broken:
        out("current.json: 깨짐 — 설치 프로그램을 다시 실행할 것")
        return 1
    if not cur:
        out("current.json: 없음(설치 안 됨)")
        return 1
    for title, c in (("지금", cur), ("직전", cur.get("prev"))):
        if not c:
            out("%s: 없음" % title)
            continue
        out("%s: %s%s (파이썬 %s)" % (title, c.get("version"), " [trial]" if c.get("trial") else "",
                                    c.get("python_version", "?")))
        for k in ("app_dir", "env_dir", "models_dir", "helper_exe"):
            v = c.get(k)
            if v:
                out("    %-10s %s%s" % (k, v, "" if Path(v).exists() else "  (없음!)"))
    return 0


def main(argv=None):
    global _JSON_MODE
    _fix_streams()
    ap = argparse.ArgumentParser(prog="updater.py", description="domiman 설치·갱신기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("install", "check", "apply", "status"):
        sp = sub.add_parser(name)
        sp.add_argument("--home", default=str(HERE.parent))
        if name != "status":
            sp.add_argument("--manifest-url", default=DEFAULT_MANIFEST_URL)
            sp.add_argument("--offline-dir", default=None)
        if name in ("install", "apply"):
            sp.add_argument("--yes", action="store_true")
            sp.add_argument("--pause-on-fail", action="store_true",
                            help="실패하면 콘솔에서 Enter 를 기다린다(설치 창이 바로 닫혀 까닭을 못 보는 일 방지)")
        if name in ("check", "status"):
            sp.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    h = Home(a.home)
    if a.cmd == "check":
        _JSON_MODE = bool(a.json)
        return cmd_check(h, a)
    if a.cmd == "status":
        return cmd_status(h, a)
    global _LOG_FP
    try:
        h.state.mkdir(parents=True, exist_ok=True)
        _LOG_FP = open(h.state / "install.log", "a", encoding="utf-8")
        _LOG_FP.write("\n==== %s %s ====\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(sys.argv[1:])))
    except OSError:
        _LOG_FP = None
    rc = cmd_apply(h, a, install=(a.cmd == "install"))
    if rc != 0 and getattr(a, "pause_on_fail", False):
        try:
            if sys.stdin and sys.stdin.isatty():
                input("\n설치가 끝나지 않았습니다. 위 메시지를 확인한 뒤 Enter 를 누르면 창이 닫힙니다… ")
        except Exception:
            pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
