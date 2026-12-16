"""HmMouse 규약 시험 — 장치를 만들지 않는 --dry-run 으로만 돈다.

    python test_protocol.py [--exe publish\\HmMouse.exe] [--burst 2000] [--startup-runs 10] [--with-install-driver]

★실제 가상 마우스는 만들지 않는다★ — 이 스크립트가 HmMouse 를 --stdio / --port 로 띄울 때는 반드시 --dry-run 을 붙인다
(아래 spawn() 이 확인한다). 이 PC 는 Interception 필터가 마우스가 붙을 때마다 장치 번호를 하나씩 써서 생성 횟수를 아껴야 한다.
--with-install-driver 는 `HmMouse.exe --install-driver` 를 돌려 시간을 잰다(드라이버 설치·확인만 — 장치는 만들지 않는다, 관리자 필요).

종료 코드: 모두 통과 0, 하나라도 실패 1.
"""
import argparse
import os
import re
import socket
import statistics
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_EXE = os.path.join(HERE, "publish", "HmMouse.exe")
CREATE_NO_WINDOW = 0x08000000
# 규약 줄: 머리말 + (빈칸 + 출력 가능한 ASCII). 그 밖의 글자·\r·빈 줄은 위반
PROTO_RE = re.compile(r"^(ready|fail|ok|err)( [\x21-\x7e][\x20-\x7e]*)?$")

EXE = DEFAULT_EXE
VIOLATIONS = []          # stdout 에서 본 규약 밖의 줄
RESULTS = []             # (이름, 통과?, 설명)
STATS = {}


def spawn(args, timeout=30.0, stderr=subprocess.PIPE, drain=True):
    """HmMouse 를 띄운다. --stdio/--port 면 --dry-run 이 꼭 있어야 한다.
    stderr: PIPE(기본, drain=True 면 읽어 모은다 / False 면 아무도 안 읽는다) 또는 열린 파일."""
    if ("--stdio" in args or "--port" in args) and "--dry-run" not in args:
        raise SystemExit("안전장치: --stdio/--port 는 --dry-run 없이 띄우지 않는다")
    return Proc([EXE, *args], timeout, stderr, drain)


class Proc:
    def __init__(self, argv, timeout, stderr=subprocess.PIPE, drain=True):
        self.t0 = time.perf_counter()
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                  creationflags=CREATE_NO_WINDOW)
        self.err = bytearray()
        self._err_thread = threading.Thread(target=self._drain_err, daemon=True)
        if stderr is subprocess.PIPE and drain:
            self._err_thread.start()
        self.killed = False
        self._wd = threading.Timer(timeout, self._kill)
        self._wd.daemon = True
        self._wd.start()

    def _drain_err(self):
        for chunk in iter(lambda: self.p.stderr.read1(4096), b""):
            self.err += chunk

    def _kill(self):
        self.killed = True
        try:
            self.p.kill()
        except OSError:
            pass

    def recv(self):
        raw = self.p.stdout.readline()
        if not raw:
            return None
        check_line(raw)
        return raw.decode("ascii", "replace").rstrip("\n")

    def send(self, s):
        self.p.stdin.write((s + "\n").encode("utf-8"))
        self.p.stdin.flush()

    def cmd(self, s):
        self.send(s)
        return self.recv()

    def close_stdin(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass

    def wait(self, timeout):
        """(종료 코드, 걸린 초) — 시간 안에 안 끝나면 (None, timeout)"""
        t = time.perf_counter()
        try:
            code = self.p.wait(timeout)
        except subprocess.TimeoutExpired:
            return None, timeout
        return code, time.perf_counter() - t

    def rest(self):
        """남은 stdout 을 EOF 까지(프로세스가 끝난 뒤에 부른다)"""
        lines = []
        for raw in self.p.stdout:
            check_line(raw)
            lines.append(raw.decode("ascii", "replace").rstrip("\n"))
        return lines

    def stderr_text(self):
        if self._err_thread.is_alive():
            self._err_thread.join(2)
        return self.err.decode("utf-8", "replace")

    def done(self):
        self._wd.cancel()
        if self.p.poll() is None:
            self._kill()
            self.p.wait(5)


def check_line(raw):
    try:
        s = raw.decode("ascii")
    except UnicodeDecodeError:
        VIOLATIONS.append(repr(raw[:80]))
        return
    if not s.endswith("\n") or "\r" in s or not PROTO_RE.match(s[:-1]):
        VIOLATIONS.append(repr(raw[:80]))


def record(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'통과' if ok else '실패'}] {name}" + (f" - {detail}" if detail else ""), flush=True)


def kv(line):
    return dict(tok.split("=", 1) for tok in line.split()[1:] if "=" in tok)


def pct(values, q):
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


# ── 시험 ────────────────────────────────────────────────────────────────────────────────

def t_ready_first():
    h = spawn(["--stdio", "--dry-run"])
    try:
        first = h.recv()
        info = kv(first or "")
        ok = bool(first) and first.startswith("ready ") and info.get("dry") == "1" and info.get("hmcore") == "0"
        record("ready 줄이 맨 먼저", ok, first or "(없음)")
        record("dry-run 은 HIDMaestro.Core 를 싣지 않음", info.get("hmcore") == "0", f"hmcore={info.get('hmcore')}")
        h.close_stdin()
        h.wait(5)
    finally:
        h.done()


def t_one_reply_each():
    h = spawn(["--stdio", "--dry-run"])
    try:
        h.recv()
        plan = [("m 3 -2", "ok"), ("d", "ok"), ("m 5 5", "ok"), ("u", "ok"), ("rd", "ok"), ("ru", "ok"),
                ("d", "ok"), ("rd", "ok"), ("r", "ok"), ("ping", "ok pong")]
        bad = []
        for c, want in plan:
            got = h.cmd(c)
            if got != want:
                bad.append(f"{c!r} → {got!r}")
        info = h.cmd("info")
        d = kv(info or "")
        if not (info or "").startswith("ok ver=") or d.get("moves") != "2" or d.get("presses") != "4" or d.get("buttons") != "0":
            bad.append(f"info → {info!r}")
        record("명령마다 답 한 줄(차례대로)", not bad, "; ".join(bad) or f"{len(plan) + 1}개 명령, info: moves=2 presses=4 buttons=0")

        # 한꺼번에 보낸 명령도 줄 수·순서 그대로
        cmds = []
        for i in range(50):
            cmds += [f"m {i} -{i}", "ping", "nope"]
        h.p.stdin.write(("\n".join(cmds) + "\n").encode())
        h.p.stdin.flush()
        replies = [h.recv() for _ in cmds]
        want = ["ok", "ok pong", "err unknown nope"] * 50
        tail = h.cmd("ping")
        record("몰아 보낸 150개 명령 → 답 150줄, 순서 그대로, 남는 줄 없음", replies == want and tail == "ok pong",
               "" if replies == want else f"처음 어긋난 곳 {next(i for i, (a, b) in enumerate(zip(replies, want)) if a != b)}")
        h.close_stdin()
        h.wait(5)
    finally:
        h.done()


def t_errors():
    h = spawn(["--stdio", "--dry-run"])
    try:
        h.recv()
        cases = [
            ("foo", "err unknown foo"), ("M 1 1", "err unknown M"), ("quit now", "err usage quit"),
            ("m 1", "err usage m <dx> <dy>"), ("m a b", "err usage m <dx> <dy>"), ("m 1 2 3", "err usage m <dx> <dy>"),
            ("m 1.5 0", "err usage m <dx> <dy>"), ("m 40000 0", "err range"), ("m 0 -32768", "err range"),
            ("m 99999999999 0", "err usage m <dx> <dy>"), ("m 32767 -32767", "ok"), ("m +4 -4", "ok"),
            ("d x", "err usage d"), ("ping 1", "err usage ping"), ("info x", "err usage info"),
            ("", "err empty"), ("   \t ", "err empty"), ("x" * 300, "err too-long"),
            ("ㅁ 1 1", "err unknown ?"), ("m 1 0\r", "ok"), ("  ping  ", "ok pong"),
        ]
        bad = []
        for c, want in cases:
            got = h.cmd(c)
            if got != want:
                bad.append(f"{c[:20]!r} → {got!r} (기대 {want!r})")
        alive = h.cmd("ping")
        record("모르는 명령·틀린 인자 → err (그 뒤에도 정상)", not bad and alive == "ok pong",
               "; ".join(bad) or f"{len(cases)}가지 모두 기대대로")
        h.close_stdin()
        h.wait(5)
    finally:
        h.done()


def t_burst_lockstep(n):
    h = spawn(["--stdio", "--dry-run"], timeout=120)
    try:
        h.recv()
        lat = []
        bad = 0
        line = b"m 1 0\n"
        w, r = h.p.stdin, h.p.stdout
        t_all = time.perf_counter()
        for _ in range(n):
            t = time.perf_counter_ns()
            w.write(line)
            w.flush()
            raw = r.readline()
            lat.append((time.perf_counter_ns() - t) / 1000.0)
            check_line(raw)
            if raw != b"ok\n":
                bad += 1
        total = time.perf_counter() - t_all
        d = kv(h.cmd("info") or "")
        ok = bad == 0 and d.get("moves") == str(n) and max(lat) < 3_000_000
        STATS["lockstep"] = dict(n=n, total_s=total, mean=statistics.fmean(lat), p50=pct(lat, .5), p95=pct(lat, .95),
                                 p99=pct(lat, .99), max=max(lat), min=min(lat))
        s = STATS["lockstep"]
        record(f"{n}회 m 1 0 왕복(하나 보내고 답 받고)", ok,
               f"잘못된 답 {bad}, moves={d.get('moves')}, 평균 {s['mean']:.1f} us, p50 {s['p50']:.1f}, p95 {s['p95']:.1f}, "
               f"p99 {s['p99']:.1f}, 최대 {s['max']:.1f} us, 전체 {total * 1000:.0f} ms")
        h.close_stdin()
        h.wait(5)
    finally:
        h.done()


def t_burst_pipelined(n):
    h = spawn(["--stdio", "--dry-run"], timeout=120)
    try:
        h.recv()
        payload = b"m 1 0\n" * n
        t = time.perf_counter()
        wt = threading.Thread(target=lambda: (h.p.stdin.write(payload), h.p.stdin.flush()), daemon=True)
        wt.start()
        replies = [h.p.stdout.readline() for _ in range(n)]
        total = time.perf_counter() - t
        wt.join(5)
        for raw in replies:
            check_line(raw)
        d = kv(h.cmd("info") or "")
        ok = all(x == b"ok\n" for x in replies) and d.get("moves") == str(n)
        STATS["pipelined"] = dict(n=n, total_s=total)
        record(f"{n}회 m 1 0 몰아 보내기", ok, f"전체 {total * 1000:.0f} ms = 명령당 {total / n * 1e6:.1f} us, moves={d.get('moves')}")
        h.close_stdin()
        h.wait(5)
    finally:
        h.done()


def t_eof_exit():
    h = spawn(["--stdio", "--dry-run"])
    try:
        h.recv()
        h.cmd("d")                       # 누른 채로 stdin 을 닫는다
        h.close_stdin()
        code, el = h.wait(2.0)
        rest = h.rest() if code is not None else ["(안 끝남)"]
        err = h.stderr_text()
        ok = code == 0 and el <= 2.0 and not rest and "stdin EOF" in err and "눌린 버튼을 떼고" in err
        STATS["eof_exit_ms"] = el * 1000
        record("stdin 닫힘 → 2초 안에 종료 코드 0(눌린 버튼 뗌)", ok,
               f"종료 코드 {code}, {el * 1000:.0f} ms, 남은 stdout {rest!r}")
    finally:
        h.done()


def t_quit():
    h = spawn(["--stdio", "--dry-run"])
    try:
        h.recv()
        bye = h.cmd("quit")
        code, el = h.wait(2.0)
        rest = h.rest() if code is not None else ["(안 끝남)"]
        record("quit → ok bye, 종료 코드 0", bye == "ok bye" and code == 0 and not rest,
               f"{bye!r}, 종료 코드 {code}, {el * 1000:.0f} ms")
    finally:
        h.done()


def t_parent_pid():
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=CREATE_NO_WINDOW)
    h = spawn(["--stdio", "--dry-run", "--parent-pid", str(parent.pid)])
    try:
        first = h.recv()
        alive = h.cmd("ping")
        parent.kill()
        parent.wait(5)
        code, el = h.wait(2.0)          # stdin 은 열어 둔 채
        record("--parent-pid: 부모가 끝나면 2초 안에 종료 코드 0(stdin 은 열린 채)",
               (first or "").startswith("ready ") and alive == "ok pong" and code == 0,
               f"종료 코드 {code}, {el * 1000:.0f} ms")
    finally:
        h.done()
        if parent.poll() is None:
            parent.kill()


def t_parent_gone():
    dead = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=CREATE_NO_WINDOW)
    dead.wait(10)
    h = spawn(["--stdio", "--dry-run", "--parent-pid", str(dead.pid)])
    try:
        first = h.recv()
        code, _ = h.wait(5)
        record("--parent-pid 가 이미 없는 프로세스 → fail, 종료 코드 2",
               first == f"fail parent-gone {dead.pid}" and code == 2, f"{first!r}, 종료 코드 {code}")
    finally:
        h.done()


def t_usage():
    bad = []
    h = spawn(["--stdio", "--dry-run", "--bogus"])
    first = h.recv()
    code, _ = h.wait(5)
    h.done()
    if not ((first or "").startswith("fail usage ") and code == 2):
        bad.append(f"--bogus → {first!r}/{code}")
    h = spawn(["--stdio", "--dry-run", "--profile", "has space"])
    first = h.recv()
    code, _ = h.wait(5)
    h.done()
    if not ((first or "").startswith("fail usage ") and code == 2):
        bad.append(f"--profile 'has space' → {first!r}/{code}")
    h = spawn(["--stdio", "--port", "5", "--dry-run"])
    first = h.recv()
    code, _ = h.wait(5)
    h.done()
    if not ((first or "").startswith("fail usage ") and code == 2):
        bad.append(f"두 모드 → {first!r}/{code}")
    for argv, want in ((["--install-driver", "--dry-run"], 2), ([], 2)):
        p = subprocess.run([EXE, *argv], capture_output=True, timeout=10, creationflags=CREATE_NO_WINDOW)
        if p.returncode != want or p.stdout:
            bad.append(f"{argv} → 종료 코드 {p.returncode}, stdout {p.stdout[:60]!r}")
    p = subprocess.run([EXE, "--help"], capture_output=True, timeout=10, creationflags=CREATE_NO_WINDOW)
    helptext = p.stdout.decode("utf-8", "replace")
    if p.returncode != 0 or "--stdio" not in helptext or "시험 전용" not in helptext:
        bad.append(f"--help → 종료 코드 {p.returncode}")
    record("인자 오류 → fail usage/종료 코드 2, --help 종료 코드 0", not bad, "; ".join(bad))


def t_tcp():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    h = spawn(["--port", str(port), "--dry-run"])
    try:
        first = h.recv()
        bad = []
        if not ((first or "").startswith("ready ") and f"port={port}" in first and kv(first).get("dry") == "1"):
            bad.append(f"ready → {first!r}")

        def session(cmds):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
                f = c.makefile("rwb")
                out = []
                for x in cmds:
                    f.write((x + "\n").encode())
                    f.flush()
                    out.append(f.readline().decode().rstrip("\n"))
                return out

        a = session(["ping", "d", "m 1 1"])            # 누른 채로 끊는다
        b = session(["info"])
        c = session(["quit"])
        if a != ["ok pong", "ok", "ok"]:
            bad.append(f"첫 연결 {a!r}")
        if kv(b[0]).get("buttons") != "0":
            bad.append(f"끊긴 뒤 버튼이 안 떼짐: {b[0]!r}")
        if c != ["ok bye"]:
            bad.append(f"quit {c!r}")
        code, el = h.wait(2.0)
        if code != 0:
            bad.append(f"종료 코드 {code}")
        record("--port --dry-run(시험용 TCP): 연결·끊김 때 버튼 뗌·quit", not bad, "; ".join(bad) or f"포트 {port}, 종료 {el * 1000:.0f} ms")
    finally:
        h.done()


def t_domiman_launch():
    """domiman 이 띄우는 모양 그대로(+ --dry-run): stdin·stdout 파이프, stderr 는 로그 파일에 덧붙이기.
    ready 30초 안, 명령마다 3초 안, stdin 닫으면 끝, 로그 파일은 앞 내용을 지우지 않고 UTF-8 로 덧붙는다."""
    import tempfile
    fd, path = tempfile.mkstemp(prefix="hmmouse_", suffix=".log")
    os.close(fd)
    head = "이전 로그 한 줄\n".encode("utf-8")
    with open(path, "wb") as f:
        f.write(head)
    try:
        with open(path, "ab") as log:
            h = spawn(["--stdio", "--profile", "logitech-usb-optical-mouse", "--dry-run"], stderr=log)
        try:
            first = h.recv()
            t_ready = time.perf_counter() - h.t0
            worst = 0.0
            bad = []
            for c, want in (("ping", "ok pong"), ("m 10 -3", "ok"), ("d", "ok"), ("m 1 1", "ok"), ("u", "ok"), ("info", None)):
                t = time.perf_counter()
                got = h.cmd(c)
                worst = max(worst, time.perf_counter() - t)
                if (want is not None and got != want) or (want is None and not (got or "").startswith("ok ver=")):
                    bad.append(f"{c!r} → {got!r}")
            h.close_stdin()
            code, el = h.wait(2.0)
            rest = h.rest() if code is not None else ["(안 끝남)"]
        finally:
            h.done()
        data = open(path, "rb").read()
        text = data.decode("utf-8", "strict")
        ok = ((first or "").startswith("ready ") and t_ready < 30 and worst < 3 and not bad and code == 0
              and not rest and data.startswith(head) and "시작" in text and "끝(stdin EOF)" in text)
        record("domiman 실행 모양(stderr → 로그 파일 덧붙이기)", ok,
               "; ".join(bad) or f"ready {t_ready * 1000:.0f} ms, 가장 느린 답 {worst * 1e6:.0f} us, 종료 코드 {code} {el * 1000:.0f} ms, "
               f"로그 {len(data) - len(head)} 바이트 덧붙음(앞 줄 보존, UTF-8)")
    finally:
        os.remove(path)


def t_stderr_blocked(n):
    """stderr 파이프를 아무도 읽지 않아도(--verbose 로 명령마다 로그) 답이 막히지 않아야 한다."""
    h = spawn(["--stdio", "--dry-run", "--verbose"], timeout=120, drain=False)
    try:
        first = h.recv()
        lat = []
        bad = 0
        w, r = h.p.stdin, h.p.stdout
        for i in range(n):
            t = time.perf_counter_ns()
            w.write(b"m 1 0\n")
            w.flush()
            raw = r.readline()
            lat.append((time.perf_counter_ns() - t) / 1000.0)
            check_line(raw)
            if raw != b"ok\n":
                bad += 1
                if not raw:
                    break
        h.close_stdin()
        code, el = h.wait(2.0)
        ok = (first or "").startswith("ready ") and bad == 0 and max(lat) < 3_000_000 and code == 0
        STATS["stderr_blocked"] = dict(n=n, max=max(lat), p99=pct(lat, .99))
        record(f"stderr 를 아무도 안 읽어도 답이 안 막힘(--verbose, {n}회)", ok,
               f"잘못된 답 {bad}, p50 {pct(lat, .5):.1f} us, p99 {pct(lat, .99):.1f} us, 최대 {max(lat):.1f} us, "
               f"stdin 닫고 종료 코드 {code} {el * 1000:.0f} ms")
    finally:
        h.done()


def t_startup(runs):
    ready_ms, exit_ms = [], []
    for _ in range(runs):
        h = spawn(["--stdio", "--dry-run"])
        try:
            first = h.recv()
            ready_ms.append((time.perf_counter() - h.t0) * 1000)
            if not (first or "").startswith("ready "):
                record("시작 시간", False, f"ready 아님: {first!r}")
                return
            h.close_stdin()
            code, el = h.wait(5)
            exit_ms.append(el * 1000)
        finally:
            h.done()
    STATS["startup"] = dict(runs=runs, min=min(ready_ms), median=statistics.median(ready_ms), max=max(ready_ms),
                            exit_median=statistics.median(exit_ms))
    s = STATS["startup"]
    record(f"시작 → ready 시간({runs}회, dry-run)", True,
           f"최소 {s['min']:.0f} ms, 중앙 {s['median']:.0f} ms, 최대 {s['max']:.0f} ms / stdin 닫고 종료까지 중앙 {s['exit_median']:.0f} ms")


def t_install_driver(runs):
    times, outs = [], []
    ok = True
    for _ in range(runs):
        t = time.perf_counter()
        p = subprocess.run([EXE, "--install-driver"], capture_output=True, timeout=120, creationflags=CREATE_NO_WINDOW)
        times.append((time.perf_counter() - t) * 1000)
        out = p.stdout.decode("utf-8", "replace").splitlines()
        outs.append(out)
        ok = ok and p.returncode == 0 and out and out[-1] == "RESULT AlreadyCurrent" and any(
            l.startswith("profiles 344 ") for l in out)
    STATS["install_driver"] = dict(runs=runs, median=statistics.median(times), min=min(times), max=max(times))
    record(f"--install-driver({runs}회, 장치 안 만듦)", ok,
           f"{' / '.join(outs[-1])} - 중앙 {statistics.median(times):.0f} ms (최소 {min(times):.0f}, 최대 {max(times):.0f})")


def main():
    global EXE
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", default=DEFAULT_EXE)
    ap.add_argument("--burst", type=int, default=2000)
    ap.add_argument("--startup-runs", type=int, default=10)
    ap.add_argument("--with-install-driver", type=int, nargs="?", const=3, default=0, metavar="N",
                    help="HmMouse.exe --install-driver 를 N번(기본 3) 돌려 시간을 잰다(장치는 안 만든다)")
    a = ap.parse_args()
    EXE = os.path.abspath(a.exe)
    if not os.path.isfile(EXE):
        raise SystemExit(f"exe 가 없다: {EXE} - build.ps1 로 먼저 빌드")
    print(f"exe: {EXE} ({os.path.getsize(EXE):,} 바이트)\n", flush=True)

    t_ready_first()
    t_one_reply_each()
    t_errors()
    t_burst_lockstep(a.burst)
    t_burst_pipelined(a.burst)
    t_eof_exit()
    t_quit()
    t_parent_pid()
    t_parent_gone()
    t_usage()
    t_tcp()
    t_domiman_launch()
    t_stderr_blocked(20000)
    t_startup(a.startup_runs)
    if a.with_install_driver:
        t_install_driver(a.with_install_driver)
    record("stdout 에는 규약 줄만(ready/fail/ok/err, ASCII, \\n)", not VIOLATIONS,
           f"위반 {len(VIOLATIONS)}줄: {VIOLATIONS[:3]}" if VIOLATIONS else "모든 시험의 stdout 전체 검사")

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n결과: {len(RESULTS) - len(failed)}/{len(RESULTS)} 통과", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
