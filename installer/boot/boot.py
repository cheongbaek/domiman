# -*- coding: utf-8 -*-
"""domiman 시작기 (구현 명세 5절) — 표준 라이브러리만, pythonw 로 실행(바로가기 대상).

1) 관리자가 아니면 ShellExecuteW "runas" 로 자기 자신을 다시 띄우고 끝
2) state\\current.json 의 조합으로 env\\…\\Scripts\\pythonw.exe app\\…\\domiman.py 를 띄운다
3) trial 이면 state\\health\\<판>.ok 를 기다린다(120초). 그 전에 죽거나 시간이 넘으면 한 번 더,
   또 실패하면 prev 로 되돌려 띄우고 알린다. ok 가 오면 trial 을 지운다
   (앱이 ok 없이 종료 코드 0 으로 끝나면 = 사람이 닫음 → trial 을 남겨 다음 시작 때 다시 시험)

시험용 환경 변수: DOMIMAN_BOOT_HEALTH_SEC(기다림 초) DOMIMAN_BOOT_POLL_SEC DOMIMAN_BOOT_NO_ELEVATE=1
DOMIMAN_BOOT_NO_MSGBOX=1(메시지 상자 대신 로그만)
"""
import ctypes
import datetime
import json
import os
import subprocess
import sys
import time
import traceback
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = HERE.parent                       # {app}
STATE = HOME / "state"
CURRENT = STATE / "current.json"
HEALTH = STATE / "health"
LOG = STATE / "boot.log"


def _env_num(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


HEALTH_SEC = _env_num("DOMIMAN_BOOT_HEALTH_SEC", 120)
POLL_SEC = _env_num("DOMIMAN_BOOT_POLL_SEC", 0.5)
NO_ELEVATE = os.environ.get("DOMIMAN_BOOT_NO_ELEVATE") == "1"
NO_MSGBOX = os.environ.get("DOMIMAN_BOOT_NO_MSGBOX") == "1"
CREATE_NO_WINDOW = 0x08000000
APP_ENV_KEYS = ("DOMIMAN_HOME", "DOMIMAN_MODELS", "DOMIMAN_HELPER", "DOMIMAN_BOOT",
                "DOMIMAN_UPDATER", "DOMIMAN_TRIAL")
REQUIRED = ("version", "python", "pythonw", "app_dir", "env_dir", "models_dir")


def _iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 256 * 1024:
            os.replace(LOG, LOG.with_name("boot.log.1"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s [%d] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), msg))
    except Exception:
        pass


def msgbox(text, error=False):
    log("[알림] " + text.replace("\n", " / "))
    if NO_MSGBOX:
        return
    flags = (0x10 if error else 0x30) | 0x40000 | 0x10000   # 아이콘 | MB_TOPMOST | MB_SETFOREGROUND
    try:
        ctypes.windll.user32.MessageBoxW(None, text, "domiman", flags)
    except Exception:
        pass


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _pythonw(p):
    """python.exe 를 받으면 옆의 pythonw.exe(콘솔 창 없음)."""
    p = Path(p)
    if p.name.lower() == "python.exe" and (p.parent / "pythonw.exe").is_file():
        return p.parent / "pythonw.exe"
    return p


def elevate():
    exe = str(_pythonw(sys.executable))
    params = subprocess.list2cmdline([str(Path(__file__).resolve())] + sys.argv[1:])
    fn = ctypes.windll.shell32.ShellExecuteW
    fn.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                   wintypes.LPCWSTR, ctypes.c_int]
    fn.restype = ctypes.c_void_p
    r = fn(None, "runas", exe, params, str(HOME), 1) or 0
    if r <= 32:
        log("권한 상승 안 됨(취소 또는 실패, 코드 %d)" % r)


# ── current.json ─────────────────────────────────────
def _valid(c):
    return isinstance(c, dict) and all(isinstance(c.get(k), str) and c.get(k) for k in REQUIRED)


def read_current():
    try:
        c = json.loads(CURRENT.read_text(encoding="utf-8"))
        return c if _valid(c) else None
    except Exception:
        return None


def write_current(c):
    tmp = CURRENT.with_name("current.json.tmp%d" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, CURRENT)


class _Lock:
    """updater.py 와 같은 잠금 파일 — 갱신기가 쓰는 중이면 기다린다(최대 wait 초)."""
    def __init__(self, wait=10.0):
        self.wait, self.f = wait, None

    def __enter__(self):
        import msvcrt
        STATE.mkdir(parents=True, exist_ok=True)
        self.f = open(STATE / "updater.lock", "a+b")
        self.f.seek(0)
        end = time.monotonic() + self.wait
        while True:
            try:
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                if time.monotonic() > end:
                    self.f.close()
                    raise TimeoutError("갱신기가 잠금을 쥐고 있음")
                time.sleep(0.2)

    def __exit__(self, *a):
        try:
            import msvcrt
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        self.f.close()


# ── 띄우기 ───────────────────────────────────────────
def _q(*parts):
    """domiman.py 가 정규식 "([^"]+)" 로 나눈다 — 모든 원소를 큰따옴표로, 빈칸 하나로."""
    return " ".join('"%s"' % p for p in parts)


def launch(c, trial):
    pyw = Path(c["env_dir"]) / "Scripts" / "pythonw.exe"
    script = Path(c["app_dir"]) / "domiman.py"
    for f in (pyw, script):
        if not f.is_file():
            raise FileNotFoundError(str(f))
    base_pyw = c["pythonw"] if Path(c["pythonw"]).is_file() else str(_pythonw(sys.executable))
    base_py = c["python"] if Path(c["python"]).is_file() else str(Path(base_pyw).with_name("python.exe"))
    env = os.environ.copy()
    for k in APP_ENV_KEYS + ("PYTHONHOME", "PYTHONPATH"):
        env.pop(k, None)
    env["DOMIMAN_HOME"] = str(HOME)
    env["DOMIMAN_MODELS"] = c["models_dir"]
    if c.get("helper_exe") and Path(c["helper_exe"]).is_file():
        env["DOMIMAN_HELPER"] = c["helper_exe"]
    env["DOMIMAN_BOOT"] = _q(base_pyw, Path(__file__).resolve())
    env["DOMIMAN_UPDATER"] = _q(base_py, HERE / "updater.py")
    if trial:
        env["DOMIMAN_TRIAL"] = "1"
    log("시작 %s%s: %s" % (c["version"], " [trial]" if trial else "", script))
    # pythonw 는 stderr 가 없어 시작 중 예외가 사라진다 → state\app-stderr.log 에 남긴다(2 MB 넘으면 새로)
    err = STATE / "app-stderr.log"
    try:
        if err.exists() and err.stat().st_size > 2 * 1024 * 1024:
            err.unlink()
    except OSError:
        pass
    with open(err, "ab") as ef:
        ef.write(("\n--- %s 시작 %s%s ---\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), c["version"],
                                              " [trial]" if trial else "")).encode("utf-8"))
        ef.flush()
        return subprocess.Popen([str(pyw), str(script)] + sys.argv[1:], env=env, cwd=str(HOME),
                                stdin=subprocess.DEVNULL, stderr=ef, close_fds=True)


def _kill_tree(p):
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True,
                       timeout=30, creationflags=CREATE_NO_WINDOW)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def wait_health(p, ok_file):
    end = time.monotonic() + HEALTH_SEC
    while time.monotonic() < end:
        if ok_file.exists():
            return "ok"
        rc = p.poll()
        if rc is not None:
            if ok_file.exists():
                return "ok"
            return "closed" if rc == 0 else "crash(%d)" % rc
        time.sleep(POLL_SEC)
    return "ok" if ok_file.exists() else "timeout"


def clear_trial(ver):
    try:
        with _Lock():
            c = read_current()
            if c and c.get("version") == ver and c.get("trial"):
                c["trial"] = False
                c["healthy_at"] = _iso()
                write_current(c)
                log("건강 확인 %s — trial 지움" % ver)
    except Exception as e:
        log("trial 지우기 실패: %s" % e)


def rollback(c):
    ver = c["version"]
    prev = c.get("prev")
    if not _valid(prev) or not (Path(prev["env_dir"]) / "Scripts" / "pythonw.exe").is_file() \
            or not (Path(prev["app_dir"]) / "domiman.py").is_file():
        msgbox("새 판 %s 이 시작하지 못했고 되돌릴 이전 판이 없습니다.\n"
               "설치 프로그램을 다시 실행해 주세요.\n(기록: %s, app-stderr.log)" % (ver, LOG), error=True)
        return 1
    new = dict(prev)
    new.update({"trial": False, "prev": None, "rolled_back_from": ver, "rolled_back_at": _iso()})
    try:
        with _Lock():
            write_current(new)
    except Exception as e:
        msgbox("되돌리기 실패: %s\n설치 프로그램을 다시 실행해 주세요." % e, error=True)
        return 1
    log("되돌림 %s → %s" % (ver, new["version"]))
    try:
        launch(new, False)
    except Exception as e:
        msgbox("이전 판 %s 도 시작하지 못했습니다: %s\n설치 프로그램을 다시 실행해 주세요." % (new["version"], e),
               error=True)
        return 1
    msgbox("새 판 %s 이 시작하지 못해 이전 판 %s 으로 되돌렸습니다.\n(기록: %s, app-stderr.log)" % (ver, new["version"], LOG))
    return 0


def run():
    if not NO_ELEVATE and not is_admin():
        elevate()
        return 0
    c = read_current()
    if c is None:
        msgbox("설치가 손상되었습니다 — 설치 프로그램을 다시 실행해 주세요.\n"
               "(state\\current.json 이 없거나 깨짐: %s)" % CURRENT, error=True)
        return 1
    if not c.get("trial"):
        try:
            launch(c, False)
            return 0
        except Exception as e:
            msgbox("domiman %s 을 시작하지 못했습니다: %s\n설치가 손상되었을 수 있습니다 — 설치 프로그램을 다시 실행해 주세요."
                   % (c["version"], e), error=True)
            return 1

    ver = c["version"]
    ok = HEALTH / ("%s.ok" % ver)
    HEALTH.mkdir(parents=True, exist_ok=True)
    try:
        ok.unlink()                     # 지난 시험의 표시는 믿지 않는다
    except FileNotFoundError:
        pass
    for attempt in (1, 2):
        try:
            p = launch(c, True)
        except Exception as e:
            log("시험 시작 %s %d회: 띄우지 못함 — %s" % (ver, attempt, e))
            continue
        r = wait_health(p, ok)
        log("시험 시작 %s %d회: %s" % (ver, attempt, r))
        if r == "ok":
            clear_trial(ver)
            return 0
        if r == "closed":
            log("건강 표시 전에 정상 종료(사람이 닫음) — trial 은 남긴다")
            return 0
        if r == "timeout":
            _kill_tree(p)
    return rollback(c)


def main():
    try:
        return run()
    except Exception:
        log("오류:\n" + traceback.format_exc())
        msgbox("domiman 시작기 오류 — 기록: %s" % LOG, error=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
