# -*- coding: utf-8 -*-
"""
domiman.py — 테일즈러너 낚시 자동화 GUI (낚시.py의 GUI 재구성판)
====================================================================
- Windows 전용. tkinter 기반 단일 창 GUI.
- 이 파일 + ocr_model 폴더만으로 동작한다 (낚시.py 불필요).
- 자동화 로직은 낚시.py에서 이식: FHD=pyautogui / QHD=WGC 캡처,
  윤곽선 매칭 퀴즈 풀이, 살림망 감시 모드, 미끼/낚싯대 자동 교체,
  접속 끊김 감지(GUI에서는 종료하지 않고 대기).
- domichat 원격 제어: 피제어 PC마다 채팅방 하나(domi_fishing_{ID})를 쓰고,
  최상단 제어PC 버튼으로 그 방에 들어가 간접 제어한다. 프로토콜 규격은
  [2. 설정 · 자격 + domichat 통신] 섹션 주석 참고. 서버 IP·ID·PC 리스트는
  domiman_config.json, 비밀번호는 domiman_secrets.dat(DPAPI 암호화)에 보존.
- exe 패키징(콘솔 창 없이 GUI만):
    pyinstaller --noconsole --onedir --add-data "ocr_model;ocr_model" domiman.py
"""
import base64
import ctypes
import hashlib
import time
import sys
import os
import re
import random
import json
import math
import queue
import socket
import ssl
import struct
import subprocess
import threading
import traceback
import warnings

# ── [0-1. 덧붙인 패키지 폴더 ext (261216b)] ─────────────────────────────
# exe 에는 빌드 때 묶은 패키지만 들어 있다(domiman.spec). ⟳ 업데이트는 이 파일만 바꾸므로
# 그 밖의 패키지·DLL 은 실행 파일 옆 **ext 폴더**에 두면 재빌드 없이 쓸 수 있다.
#   설치본  = C:\Program Files\domiman\ext   (설치 프로그램이 빌드 PC 의 ext\ 를 그대로 깐다)
#   스크립트 = domiman.py 옆 ext
#  - 순수 파이썬 패키지는 폴더째, 컴파일된 것(.pyd)은 exe 의 파이썬과 같은 판(cp314·win_amd64)이어야 한다.
#    `pip install --target ext --python-version 3.14 --only-binary=:all: <패키지>` 로 받으면 된다.
#  - sys.path **맨 뒤**에 붙인다 → 묶인 패키지를 덮지 않는다(같은 이름이면 묶인 것이 이긴다).
#  - ext 에만 있는 패키지는 최상위가 아니라 쓰는 자리에서 try/import 한다 — 없는 PC 에서도 시작은 되게.
#  - DLL 은 그대로 두면 된다(LoadLibrary 검색 경로에 넣는다).
#  - 폴더가 없으면(대부분의 PC) 아무 일도 하지 않는다.
EXT_DIR = os.path.join(os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                       else os.path.dirname(os.path.abspath(__file__)), "ext")
_EXT_DLL_HANDLE = None
if os.path.isdir(EXT_DIR):
    if EXT_DIR not in sys.path:
        sys.path.append(EXT_DIR)
    try:
        _EXT_DLL_HANDLE = os.add_dll_directory(EXT_DIR)
    except (AttributeError, OSError):
        pass

import tkinter as tk
from tkinter import font as tkfont

import cv2
import numpy as np
import pyautogui
import win32gui
import win32con
import win32api
import win32process
import requests

# WGC는 QHD 모드에서만 필수. FHD 전용 사용자는 설치 없이도 동작.
try:
    from windows_capture import WindowsCapture
    _WGC_AVAILABLE = True
except Exception:
    WindowsCapture = None
    _WGC_AVAILABLE = False

warnings.filterwarnings("ignore", message=".*pin_memory.*")
pyautogui.FAILSAFE = False

# ============================================================
# [0. 경로/DPI/윈도우 API 상수]
# ============================================================
if getattr(sys, 'frozen', False):
    # PyInstaller: 번들 데이터(ocr_model)는 _MEIPASS 아래. 로그는 exe 옆에.
    SCRIPT_DIR = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    LOG_DIR = os.path.dirname(sys.executable)
else:
    SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
    LOG_DIR = SCRIPT_DIR

# 261216f — 새 설치 구조(boot.py 가 띄운다, C:\web\design\domiman 설치 구현 명세 §5·§7):
#   DOMIMAN_HOME   = 설치 폴더 → 설정·자격·로그·ocr_dump 는 여기(앱 폴더 app\<판>\ 은 판마다 바뀌므로)
#   DOMIMAN_MODELS = easyocr 모델 폴더(models\<id>)
#   DOMIMAN_HELPER = HIDMaestro 가상 마우스 도우미 HmMouse.exe(6-1절)
#   DOMIMAN_BOOT / DOMIMAN_UPDATER = 다시 띄우기·갱신 명령(큰따옴표로 싼 경로들), DOMIMAN_TRIAL = 시험 시작
DOMIMAN_HOME = os.environ.get("DOMIMAN_HOME") or None
if DOMIMAN_HOME:
    LOG_DIR = DOMIMAN_HOME
OCR_MODEL_DIR = os.environ.get("DOMIMAN_MODELS") or os.path.join(SCRIPT_DIR, "ocr_model")

ICON_PATH = os.path.join(SCRIPT_DIR, "app.ico")   # GUI 창(제목표시줄/작업표시줄) 아이콘

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
VK_ESCAPE = 0x1B
VK_RETURN = 0x0D
KEYEVENTF_KEYUP = 0x0002


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# ============================================================
# [1. 로그 시스템 — 콘솔 없이 GUI 로그 창 + 내부 버퍼로 기록]
# ============================================================
class LogWriter:
    """sys.stdout/stderr 대체. print()가 그대로 GUI 로그로 흘러든다.
    - queue: GUI(Text 위젯)가 100ms 주기로 비움
    - buffer: 내보내기/종료 시 저장용 (x 버튼으로 지우면 저장 대상에서도 제외)
    - 콘솔(VS Code 등)이 있으면 그쪽에도 에코"""

    def __init__(self):
        self.q = queue.Queue()
        self.buffer = []
        self.lock = threading.Lock()
        self._console = sys.__stdout__   # pythonw/exe에서는 None

    def write(self, data):
        if not data:
            return
        with self.lock:
            self.buffer.append(data)
        self.q.put(data)
        if self._console:
            try:
                self._console.write(data)
                self._console.flush()   # 파이프/파일 리다이렉트 시 블록 버퍼링 방지
            except Exception:
                pass

    def flush(self):
        if self._console:
            try:
                self._console.flush()
            except Exception:
                pass

    def clear(self):
        with self.lock:
            self.buffer.clear()

    def dump(self):
        with self.lock:
            return "".join(self.buffer)


_log = LogWriter()
sys.stdout = _log
sys.stderr = _log


def _unhandled_exception_hook(exc_type, exc_value, exc_tb):
    msg = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    print(f"\n{'=' * 60}\n[치명적 오류] {time.strftime('%Y-%m-%d %H:%M:%S')}\n{msg}{'=' * 60}\n")


sys.excepthook = _unhandled_exception_hook


# ============================================================
# [2. 설정 · 자격 + domichat 프로토콜 통신 (양방향 원격 제어)]
# ------------------------------------------------------------
# 메시지 규격은 ntfy 시절과 **글자 하나 다르지 않다**:
#   명령:   "(대상PC),(명령)[,인자...]"   예) GOD3,S / GOD3,T,30
#   응답:   "(요청자PC),Z,..."            예) BGOD,Z,0,1080,a,f,t,t
#   보고:   ",Z,F,(코드)[,(서브)]"        예) ,Z,F,y,b (미끼 교체 성공)
#
# 바뀐 것은 전송 계층뿐이다. ntfy 채널 하나를 여러 PC가 공유하던 방식에서,
# **피제어 PC마다 domichat 채팅방 하나**를 쓰는 방식으로 옮겼다:
#   - 방 이름 = domi_fishing_{피제어 PC의 로그인 ID}
#   - 방 유형 = 비밀번호 방(고정 비번). 일반 domichat 사용자의 오진입만 막는 용도로,
#     방장(피제어 PC)이 없어도 제어 PC가 바로 들어갈 수 있어 승인 왕복이 없다.
#   - 피제어 PC가 실행되면 자기 방을 만들고(있으면 입장) 방장이 된다.
#   - 제어 PC는 대상 ID로 방 이름을 계산해 들어가 구독하고, 예전처럼 S 질의부터 보낸다.
#   - 피제어 PC가 꺼지면 방장이 방에서 빠지고(member in=false) 제어가 자동 종료된다.
#
# **PC 이름 설정 항목은 없앴다.** 발신자 식별은 domichat 로그인 ID이며(서버가 찍어
# 주므로 위조 불가), 예전 ntfy 이름 설정은 무시한다.
# ============================================================
# 설정·자격 저장 위치. DOMIMAN_DIR 환경변수로 바꿀 수 있다(테스트·다중 프로필용).
_CFG_DIR = os.environ.get("DOMIMAN_DIR") or LOG_DIR
os.makedirs(_CFG_DIR, exist_ok=True)
CONFIG_PATH = os.path.join(_CFG_DIR, "domiman_config.json")
SECRETS_PATH = os.path.join(_CFG_DIR, "domiman_secrets.dat")

CHAT_PORT = 47821                       # domiserver 기본 포트
ROOM_PREFIX = "domi_fishing_"
ROOM_PW = "domi_fishing_9714"           # 고정(오진입 방지용)
FRAME_HEAD = struct.Struct(">IB")       # [길이 4][종류 1] — domichat.md 참고
FILE_HEAD = struct.Struct(">16sI")      # 'B'(이미지 청크) 머리: fid 16B + seq 4B
MAX_FRAME = 1024 * 1024
IMG_CHUNK = 64 * 1024                   # 청크 크기(서버 상한과 같음)
IMG_MAX_BYTES = 32 * 1024 * 1024        # 이미지 최대 크기(서버 기본값과 같음)
CONNECT_TIMEOUT = 6.0
READ_TIMEOUT = 60.0                     # 서버 ping 15초 → 60초 침묵이면 죽은 연결
RECONNECT_BACKOFF = (1, 2, 5, 10, 30)

# --- 스크린샷(원격 'I' 명령) ---
# 대기 시간은 세 단계다. 요청 응답(ack)은 다른 명령과 똑같이 15초(pending)를 쓰고,
# 그 뒤 **전송 시작(file_begin)까지 15초**, 시작된 뒤에는 청크가 흐르는 동안 계속
# 기다리다 **10초간 멈추면** 포기한다. 고정 시간 하나로 두면 안 되는 이유: 사진은
# 2MB 남짓이라 느린 회선에서 15초를 넘길 수 있는데(다 받아놓고 잘리는 게 최악),
# 진행이 있으면 기다리고 멈추면 접는 방식은 두 경우를 다 만족한다.
SHOT_START_TIMEOUT = 15.0
SHOT_STALL_TIMEOUT = 10.0
SHOT_PNG_LEVEL = 3          # cv2 PNG 압축 레벨. 실측(1920x1080 게임 화면):
                            # lv1 2.31MB/98ms · lv3 2.18MB/166ms · lv6 2.01MB/512ms
                            # · lv9 1.94MB/3756ms → 크기 이득이 꺾이기 전 지점.

# --- 미끼 교체 순서(원격 'L'·'O', 261217a — 옛 'BGOD 켜기' 버튼 자리) ---
# '미끼 교체' 버튼 = 피제어 PC가 낚시를 끊지 않고 미끼 창을 열어 끝 쪽까지 읽고(BAIT_ALLOWED 17종만)
# 닫은 뒤, 저장된 순서와 합친 목록을 돌려준다 → 제어 쪽이 순서 창을 띄우고 '저장'하면 순서를 보낸다.
#   목록 요청: "(대상),L"                → ack "(요청자),Z,L"  (읽기 시작 — 10~20초 걸린다)
#                                        → 결과 "(요청자),Z,L,ok,(항목);(항목)…"  항목 = 이름:수량:체크:사용중
#                                          (수량을 못 읽으면 '?', 체크·사용중은 1/0, 목록이 비면 'L,ok,')
#                                        → 실패 "(요청자),Z,L,fail,(사유)"  사유 off|busy|notready|nowindow|noopen|aborted|error
#   순서 저장: "(대상),O,(항목);…"       항목 = 이름:체크:사용중(1/0) — 위 목록을 사람이 끌어 바꾼 순서 그대로
#                                        → "(요청자),Z,O,ok,(체크된 수)" / "(요청자),Z,O,fail"
# 이름에는 ',' ';' ':' 가 없다(17종 고정 목록). 옛 판(261216f 이하)은 L·O 를 모르고 무시한다 → 제어 쪽은 15초 뒤 '응답 없음'.
BAIT_LIST_TIMEOUT = 90.0    # ack 뒤 결과가 올 때까지(5쪽 읽기 ≈ 10~20초 + 다른 루틴이 끝나기를 기다리는 시간)

chat_enabled = False                    # 'domichat 메시지' 체크박스와 연동
MY_ID = ""                              # 로그인 ID(예전 PC 이름 자리)
MY_ROOM = ""                            # domi_fishing_{MY_ID}


def room_of(uid):
    return f"{ROOM_PREFIX}{uid}"


def load_config():
    """설정 파일 로드. 없거나 깨졌으면 빈 dict(기본값 사용)."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fp:
            cfg = json.load(fp)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


_cfg_lock = threading.Lock()     # 설정 파일 쓰기(메인 스레드·워커 스레드가 함께 쓴다)


def save_config_keys(**kw):
    """설정 파일의 **주어진 키만** 바꿔 저장한다(나머지 키는 그대로).
    261217a: 미끼 우선순위(bait_order·bait_pos)가 설정에 들어오면서 save_config 도 이 길을 탄다 —
    예전 save_config 는 ip·id·pc_list 셋만 남기고 파일을 통째로 덮어써, 다른 키가 로그인할 때마다 지워졌다."""
    with _cfg_lock:
        cfg = load_config()
        cfg.update(kw)
        tmp = CONFIG_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fp:
                json.dump(cfg, fp, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_PATH)
        except Exception as e:
            print(f"[경고] 설정 저장 실패: {e}")


def save_config(ip, uid, pc_list):
    """서버 IP·로그인 ID·제어 대상 PC 리스트를 보존(다른 키는 그대로 — save_config_keys)."""
    save_config_keys(ip=ip, id=uid, pc_list=pc_list)


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    """Windows DPAPI 암·복호화(같은 PC·같은 사용자만 복호화된다). 실패하면 None."""
    try:
        src = _BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data),
                                           ctypes.POINTER(ctypes.c_char)))
        out = _BLOB()
        fn = (ctypes.windll.crypt32.CryptProtectData if protect
              else ctypes.windll.crypt32.CryptUnprotectData)
        if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
            return None
        res = ctypes.string_at(out.pbData, out.cbData)
        ctypes.windll.kernel32.LocalFree(out.pbData)
        return res
    except Exception:
        return None


def load_secret_pw():
    """저장된 로그인 비밀번호. 없으면 빈 문자열.
    평문으로 두지 않는다 — 파일이 복사돼도 다른 PC·사용자는 못 푼다."""
    try:
        with open(SECRETS_PATH, "rb") as fp:
            raw = fp.read()
    except Exception:
        return ""
    plain = _dpapi(raw, protect=False)
    try:
        return json.loads((plain or raw).decode("utf-8")).get("pw", "")
    except Exception:
        return ""


def save_secret_pw(pw):
    raw = json.dumps({"pw": pw}, ensure_ascii=False).encode("utf-8")
    enc = _dpapi(raw, protect=True)
    try:
        with open(SECRETS_PATH, "wb") as fp:
            fp.write(enc if enc is not None else raw)
    except Exception as e:
        print(f"[경고] 자격 저장 실패: {e}")


def clear_secret_pw():
    try:
        os.remove(SECRETS_PATH)
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"[경고] 자격 삭제 실패: {e}")


# ---------- 소켓 · TLS (domichat.py와 같은 규격 — domichat.md가 기준) ----------
# 클라이언트 계층은 domichat.py에서 **복제**했다. import 하지 않는 이유: 두 앱은
# 각자 자기 .py 하나만 교체하는 방식으로 업데이트되므로, 공용 모듈을 만들면 그
# 규약이 깨진다(자세한 것은 domichat.md '구현 시 주의').


class CertChanged(Exception):
    def __init__(self, host, old, new):
        super().__init__(f"{host}: {old[:16]}… → {new[:16]}…")
        self.host, self.old, self.new = host, old, new


def _local_addrs():
    addrs = {"127.0.0.1", "localhost", "::1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            addrs.add(info[4][0])
    except Exception:
        pass
    return addrs


def connect_any(ip, port, timeout=CONNECT_TIMEOUT):
    """서버가 도는 PC에서 자기 IP를 적어도 붙도록 로컬 폴백을 둔다."""
    try:
        return socket.create_connection((ip, port), timeout)
    except OSError:
        if ip in _local_addrs():
            return socket.create_connection(("127.0.0.1", port), timeout)
        raise


def _tls_context():
    """자체 서명 인증서를 쓰므로 검증은 끄고 지문 고정으로 신뢰한다.
    **TLS 1.2로 고정**한다 — 수신·송신 스레드가 한 소켓을 나눠 쓰는 구조라
    1.3의 핸드셰이크 후 메시지 때문에 record layer가 깨진다(domichat.md 참고)."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    no_reneg = getattr(ssl, "OP_NO_RENEGOTIATION", 0)
    if no_reneg:
        ctx.options |= no_reneg
    return ctx


def connect_secure(ip, port, pinned):
    """(소켓, 지문|None). 서버가 TLS를 안 쓰면 평문으로 다시 붙는다."""
    raw = connect_any(ip, port)
    try:
        sock = _tls_context().wrap_socket(raw)
        fp = hashlib.sha256(sock.getpeercert(binary_form=True)).hexdigest()
    except (ssl.SSLError, OSError) as e:
        try:
            raw.close()
        except Exception:
            pass
        print(f"[TLS] 서버가 TLS를 쓰지 않는 것 같습니다({e}) — 평문으로 접속합니다.")
        return connect_any(ip, port), None
    if pinned and pinned != fp:
        try:
            sock.close()
        except Exception:
            pass
        raise CertChanged(f"{ip}:{port}", pinned, fp)
    return sock, fp


class ChatClient:
    """domiserver 세션 하나(접속 유지 + 자동 재연결).
    수신 프레임과 내부 사건을 전부 self.q로 넘긴다(GUI는 메인 스레드에서만 처리)."""

    def __init__(self):
        self.q = queue.Queue()
        self.txq = queue.Queue()
        self.sock = None
        self.ip = self.uid = self.pw = None
        self.port = CHAT_PORT
        self.pinned = None
        self.want = False
        self.first_try = True
        self.logged_in = threading.Event()
        self.server_ver = 1       # welcome의 ver (1=텍스트만, 2=이미지 지원)
        self._send_lock = threading.Lock()

    # ---------- 저수준 ----------
    def _raw_send(self, sock, obj):
        if isinstance(obj, tuple):          # ("B", fid, 프레임바이트) = 이미지 청크
            obj = obj[2]
        if isinstance(obj, bytes):          # 이미 프레임으로 만들어진 것
            with self._send_lock:
                sock.sendall(obj)
            return
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        with self._send_lock:
            sock.sendall(FRAME_HEAD.pack(len(data), ord("T")) + data)

    @staticmethod
    def _recv_exact(sock, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return bytes(buf)

    def _recv_obj(self, sock):
        head = self._recv_exact(sock, FRAME_HEAD.size)
        if head is None:
            return None
        ln, typ = FRAME_HEAD.unpack(head)
        if ln > MAX_FRAME:
            raise OSError("프레임 과대")
        body = self._recv_exact(sock, ln) if ln else b""
        if body is None:
            return None
        kind = chr(typ)
        if kind == "B":                    # 이미지 청크 — 내부 이벤트 dict로 넘긴다
            if len(body) < FILE_HEAD.size:
                return {}
            raw_fid, seq = FILE_HEAD.unpack(body[:FILE_HEAD.size])
            return {"t": "bin", "fid": raw_fid.hex(), "seq": seq,
                    "data": body[FILE_HEAD.size:]}
        if kind != "T":
            return {}
        return json.loads(body.decode("utf-8"))

    # ---------- 세션 ----------
    def start(self, ip, port, uid, pw, pinned=None):
        self.ip, self.port, self.uid, self.pw = ip, port, uid, pw
        self.pinned = pinned
        self.want = True
        self.first_try = True
        threading.Thread(target=self._session_loop, daemon=True).start()

    def _session_loop(self):
        idx = 0
        while self.want:
            try:
                sock, fp = connect_secure(self.ip, self.port, self.pinned)
                if fp and not self.pinned:
                    self.pinned = fp
                    self.q.put({"_ev": "cert_pinned", "fp": fp})
            except CertChanged as e:
                self.want = False
                self.q.put({"_ev": "cert_changed", "old": e.old, "new": e.new})
                return
            except OSError as e:
                if self.first_try:
                    self.want = False
                    self.q.put({"_ev": "connect_fail", "msg": str(e)})
                    return
                self.q.put({"_ev": "disconnected", "msg": str(e)})
                time.sleep(RECONNECT_BACKOFF[min(idx, len(RECONNECT_BACKOFF) - 1)])
                idx += 1
                continue

            # 접속 타임아웃이 소켓에 남으면 조용할 때마다 끊긴다 → 읽기 타임아웃으로 교체
            sock.settimeout(READ_TIMEOUT)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except OSError:
                pass
            self.sock = sock
            threading.Thread(target=self._tx_loop, args=(sock,), daemon=True).start()
            logged = False
            try:
                self._raw_send(sock, {"t": "login", "id": self.uid, "pw": self.pw})
                while self.want:
                    d = self._recv_obj(sock)
                    if d is None:
                        break
                    t = d.get("t")
                    if t == "ping":
                        self._raw_send(sock, {"t": "pong"})
                        continue
                    if t == "welcome":
                        try:
                            self.server_ver = int(d.get("ver") or 1)
                        except (TypeError, ValueError):
                            self.server_ver = 1
                        self.logged_in.set()
                        logged = True
                    self.q.put(d)
            except Exception:
                pass
            finally:
                self.logged_in.clear()
                try:
                    sock.close()
                except Exception:
                    pass
                self.sock = None

            # 세션이 끝났으면 보내다 만 이미지 청크는 버린다(재접속 고리 방지)
            self._drop_pending_chunks()

            if not self.want:
                break
            self.first_try = False
            if logged:
                idx = 0            # 한 번이라도 붙었으면 백오프를 되돌린다
            self.q.put({"_ev": "disconnected", "msg": "연결이 끊겼습니다"})
            time.sleep(RECONNECT_BACKOFF[min(idx, len(RECONNECT_BACKOFF) - 1)])
            idx += 1

    def _tx_loop(self, sock):
        while self.want and self.sock is sock:
            if not self.logged_in.wait(0.2):
                continue
            try:
                obj = self.txq.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._raw_send(sock, obj)
            except Exception:
                # 메시지는 되돌려 넣어 재연결 후 보내지만 **이미지 청크는 버린다**
                # (이어 보낼 수 없고, 재접속 고리의 원인이 된다 — 아래 참고)
                if not (isinstance(obj, tuple) and obj[0] == "B"):
                    self.txq.put(obj)
                return

    def send(self, obj, wait=False):
        """wait=True면 지금 소켓으로 바로 보낸다(종료 직전 응답처럼 순서가 중요한 것)."""
        if wait:
            sock = self.sock
            if sock is None or not self.logged_in.is_set():
                return False
            try:
                self._raw_send(sock, obj)
                return True
            except Exception:
                return False
        self.txq.put(obj)
        return True

    def send_chunk(self, fid_hex, seq, data):
        """이미지 청크를 프레임으로 만들어 송신 큐에 넣는다(순서 보장).
        **fid를 함께 실어 둔다** — 연결이 끊기면 이 청크들은 버려야 한다."""
        body = FILE_HEAD.pack(bytes.fromhex(fid_hex), seq) + data
        self.txq.put(("B", fid_hex, FRAME_HEAD.pack(len(body), ord("B")) + body))

    def _drop_pending_chunks(self):
        """큐에 남은 이미지 청크를 전부 버린다.

        **끊긴 뒤 다시 보내면 안 된다(domichat.md의 실제 사고):** 전송 중 연결이
        끊기면 서버 쪽 전송 상태가 사라져 이어 보내도 의미가 없고, 상대가 이미지를
        모르는 옛 서버면 'B' 프레임을 받는 즉시 연결을 끊는다. 큐에 청크가 남아
        있으면 재접속할 때마다 그걸 다시 보내 **1초 간격 재접속 고리**에 빠진다."""
        kept = []
        while True:
            try:
                item = self.txq.get_nowait()
            except queue.Empty:
                break
            if not (isinstance(item, tuple) and item[0] == "B"):
                kept.append(item)
        for item in kept:
            self.txq.put(item)

    def logout(self):
        self.want = False
        self.logged_in.clear()
        sock = self.sock
        if sock:
            try:
                self._raw_send(sock, {"t": "logout"})
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass
        self.sock = None
        with self.txq.mutex:
            self.txq.queue.clear()


CHAT = ChatClient()


def chat_send(body, room=None, wait=False, quiet=False):
    """프로토콜 메시지 발신. room 을 안 주면 **내 방**(피제어 역할)으로 보낸다.
    ntfy 시절 발신 함수 자리를 그대로 대신한다.

    `quiet=True`는 로그를 남기지 않는다 — 살림망 수량 상시 방송처럼 **감시
    사이클마다 나가는** 발신용이다(사이클마다 '[발신]' 한 줄이면 로그가 그것만
    으로 가득 찬다). 명령·응답·보고는 몇 초에 한 번이 아니므로 그대로 찍는다."""
    if not chat_enabled or not CHAT.logged_in.is_set():
        return False
    target = room or MY_ROOM
    if not target:
        return False
    ok = CHAT.send({"t": "msg", "room": target, "body": body}, wait=wait)
    if not quiet:
        print(f"[발신] {body}" if ok else f"[발신 보류] {body} (연결 없음)")
    return ok


def chat_send_image(png, size, name, room=None):
    """PNG 한 장을 방에 올린다(domichat 이미지 규격 그대로:
    file_begin → 'B' 청크 × N → file_end). room을 안 주면 **내 방**(상태 보고용)으로
    보낸다. 성공하면 fid, 못 보내면 None.

    **서버 프로토콜 버전을 먼저 본다(함정):** 이미지를 모르는 옛 서버(ver 1)는 'B'
    프레임을 받는 즉시 연결을 끊고, 그러면 큐에 남은 청크가 재접속마다 다시 나가
    1초 간격 재접속 고리에 빠진다(domichat.md의 실제 사고)."""
    if not chat_enabled or not CHAT.logged_in.is_set():
        return None
    if CHAT.server_ver < 2:
        print("[발신 실패] 이 서버는 이미지 전송을 지원하지 않습니다(서버 업데이트 필요).")
        return None
    if not png or len(png) > IMG_MAX_BYTES:
        print(f"[발신 실패] 이미지 크기가 규격을 벗어났습니다({len(png or b'')}바이트).")
        return None
    target = room or MY_ROOM
    if not target:
        return None
    fid = os.urandom(16).hex()
    CHAT.send({"t": "file_begin", "room": target, "fid": fid, "name": name,
               "size": len(png), "sha256": hashlib.sha256(png).hexdigest(),
               "w": size[0], "h": size[1]})
    for i in range(0, len(png), IMG_CHUNK):
        CHAT.send_chunk(fid, i // IMG_CHUNK, png[i:i + IMG_CHUNK])
    CHAT.send({"t": "file_end", "room": target, "fid": fid})
    print(f"[발신] 이미지 {name} ({len(png) // 1024}KB)")
    return fid


def send_report(code):
    """상황 보고 ',Z,F,(코드)' 발신 — 낚시 루틴(워커 스레드)에서 동기 호출.
    코드: s(루틴 시작) g(회수 성공) f(회수 실패)
          rs/bs(낚싯대/미끼 교체 시작) y,r/y,b(낚싯대/미끼 교체 성공)
          x,d/x,r/x,b(튕김/낚싯대/미끼 실패)"""
    chat_send(f",Z,F,{code}")


# ============================================================
# [2-1. 버전 확인 + 수동 업데이트 (GitHub raw 파일)]
# ------------------------------------------------------------
# 버전 문자열 = "YYMMDD" + 알파벳 1글자(a,b,c...), 예) "260725a" < "260725b"
# < "260726a". 자릿수가 고정이라 문자열 비교 그대로가 날짜순+알파벳순과 같다.
# 리포(cheongbaek/domiman)의 version.txt가 APP_VERSION보다 "크면" 업데이트
# 대상. 업데이트는 항상 사용자가 버튼을 눌러야만 확인/적용된다(자동 없음).
# exe 배포판은 launcher.py(빌드되는 domiman.exe 본체)가 이 파일(domiman.py)을
# 매 실행마다 runpy로 그대로 읽어서 돌리는 구조라, 업데이트는 domiman.py만
# 통째로 교체하면 된다(실행 중인 exe 자체는 덮어쓸 수 없는 Windows 제약을
# 이렇게 피한다). frozen 상태에서 재시작은 exe(launcher) 자신을 다시 띄우는
# 것으로 충분 — 재시작된 launcher가 방금 교체된 새 domiman.py를 다시 읽는다.
# ============================================================
APP_VERSION = "261229b"
# 261229b = ① 살림망 수량을 OCR 대신 글자 그림 대조로 읽는다(_tank_read_glyphs — easyocr 은 못 읽을 때의 폴백) ② 낚시 패널이 없는
#   화면(다른 콘텐츠)에서는 '판독 실패 대비 자동 회수'의 카운트를 멈춘다(fishing_panel_visible). 최소화 중에는 그대로 센다.
# 261229a = 수량 오인식(110/470 → 710/470)에 회수 루틴이 헛도는 것 고침: 최대치를 넘게 읽혔는데 버튼이 '낚시 취소'(진행 중)면
#   교체만 막고 회수는 그대로 돌던 것을, 그 판독 자체를 버리게(판독 실패와 같게) 했다 — _drop_overflow_misread.
# 261218a = 미끼 교체 고침(2026-12-18 잔디 섬 낚시터에서 재현): ① 미끼 창 열림 판정을 머리줄 '보유 미끼' 글자 그림으로
#   (예전 '버튼 자리 초록'은 잔디를 열린 창으로 봐 미끼 버튼을 안 누르고 빈 화면을 읽었다) ② 미끼를 하나도 못 알아보면 '후보 없음'이
#   아니라 판독 실패 — 자리를 그대로 두고 다음 사이클에 다시 ③ '낚시 정지 감지'의 재개 전에 게임 창을 앞으로 ④ 감시 캡처 그림이
#   15초 넘게 안 오면(창 최소화 등) 판독 실패로 본다 + 정지 구간의 첫 재개 때 팝업 자리 그림을 ocr_dump 에.
# 261217a = 미끼 교체 순서(사용자 지정): 'BGOD 켜기' 버튼 → '미끼 교체'(미끼 창을 낚시를 끊지 않고 읽어 17종·수량을 보여 주고
#   끌어서 순서·체크를 정해 저장 — [8-2] 절), 자동 교체는 저장한 순서의 다음 미끼로(끝까지 쓰면 멈춤), 원격 L·O(머리말 [2]).
#   이름은 이름 칸 그림 대조(OCR 아님), 게임 조작 잠금(_game_lock), 설정 저장은 키 합치기(save_config_keys).
# 261216f = 새 설치 프로그램용 첫 판: HIDMaestro 가상 마우스(살림망 회수에만) + 설치 폴더 경로(DOMIMAN_HOME) + ⟳ = 서명된
#   GitHub Releases 매니페스트(boot\\updater.py). ★리포의 version.txt 는 옛 exe 설치본 채널이라 261216e 에 고정 — 이 판부터
#   배포는 GitHub Releases 로 한다(C:\\web\\design\\domiman 설치 구현 명세 §3·§9).★


def _quoted_cmd(name):
    """boot.py 가 준 명령(환경 변수 — 큰따옴표로 싼 경로들)을 목록으로. 없으면 None."""
    v = os.environ.get(name) or ""
    parts = re.findall(r'"([^"]+)"', v)
    return parts or None


UPDATER_CMD = _quoted_cmd("DOMIMAN_UPDATER")
BOOT_CMD = _quoted_cmd("DOMIMAN_BOOT")


def mark_healthy():
    """새 판 시험 시작(DOMIMAN_TRIAL)이면 창·OCR 이 다 떴다고 boot.py 에 알린다 — 안 오면 boot.py 가 직전 판으로 되돌린다."""
    if not (os.environ.get("DOMIMAN_TRIAL") and DOMIMAN_HOME):
        return
    try:
        d = os.path.join(DOMIMAN_HOME, "state", "health")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{APP_VERSION}.ok"), "w", encoding="utf-8") as fp:
            fp.write(time.strftime("%Y-%m-%d %H:%M:%S"))
        print(f"[시스템] 새 판 {APP_VERSION} 시작 확인 표시를 남겼습니다.")
    except Exception as e:
        print(f"[시스템] 시작 확인 표시를 못 남김: {e}")


def fetch_latest_version():
    """updater.py check --json → (최신 판 | None, 오류 문구 | None, 안내 문구)."""
    if not UPDATER_CMD:
        return None, "새 설치 프로그램으로 설치한 경우에만 ⟳ 갱신이 됩니다", ""
    try:
        r = subprocess.run(UPDATER_CMD + ["check", "--json"], capture_output=True, timeout=60,
                           creationflags=0x08000000)
        line = (r.stdout.decode("utf-8", "replace").strip().splitlines() or [""])[-1]
        info = json.loads(line)
    except Exception as e:
        return None, f"갱신 확인 실패({e})", ""
    if info.get("error"):
        return None, f"갱신 확인 실패({info['error']})", ""
    latest = info.get("latest")
    return (latest if info.get("update") else APP_VERSION), None, info.get("notes") or ""


def apply_update_and_restart():
    """updater.py apply --yes 를 콘솔 창으로 돌리고(진행률이 보인다) 끝나기를 기다린다.
    성공하면 boot.py 로 다시 띄우고 끝낸다(boot 가 새 판을 시험 시작). 실패면 False 를 돌려준다 — 지금 판은 그대로."""
    try:
        r = subprocess.run(UPDATER_CMD + ["apply", "--yes"], creationflags=0x00000010)    # CREATE_NEW_CONSOLE
    except Exception as e:
        print(f"[업데이트] 갱신 도구를 못 띄움: {e}")
        return False
    if r.returncode != 0:
        print(f"[업데이트] 갱신 실패(종료 코드 {r.returncode}) — 지금 판을 그대로 씁니다.")
        return False
    _vm_shutdown()
    subprocess.Popen(BOOT_CMD)
    os._exit(0)


# ============================================================
# [3. 좌표 및 설정 — 전부 FHD(1920x1080) 기준 (낚시.py와 동일)]
# ============================================================
# **좌표는 지금도 전부 FHD 기준으로 적는다.** 게임이 다른 해상도로 렌더해도
# `layout_point`/`layout_region`이 아래 '앵커 계열'에 따라 그 해상도의 좌표로
# 옮겨 준다(260925a 실측). 계열은 둘뿐이다:
#
#   "popup" = 살림망·퀴즈·확인·미끼/낚싯대 리스트 등 **팝업 창**.
#             크기가 고정이고 **화면 중앙**에 붙는다. UI 배율의 영향을 안 받는다.
#   "hud"   = 하단 낚시 패널처럼 **화면 가장자리**에 붙는 것.
#             화면 하단중앙 기준이며 위치·크기 모두 UI 배율 s배가 된다.
#
# 근거·실측표는 CLAUDE.md `## 🖥 다해상도 지원` 절 참고(권위 문서).
# **새 좌표를 추가할 때 anchor를 빼먹지 말 것** — 기본값 "popup"이라
# HUD 좌표를 그냥 적으면 1080이 아닌 높이에서 조용히 어긋난다.


class _Anchored(tuple):
    """FHD 좌표/영역 + 앵커 계열. 값 자체는 평범한 튜플이라 인덱싱·언패킹 등
    기존 코드는 손대지 않아도 그대로 동작한다."""

    anchor = "popup"

    def __new__(cls, *vals, **kw):
        obj = tuple.__new__(cls, vals)
        obj.anchor = kw.get("anchor", "popup")
        return obj


def Pt(x, y, anchor="popup"):
    """클릭 좌표(FHD 기준) + 앵커."""
    return _Anchored(x, y, anchor=anchor)


def Rg(x, y, w, h, anchor="popup"):
    """인식 영역(FHD 기준) + 앵커."""
    return _Anchored(x, y, w, h, anchor=anchor)


def anchor_of(t):
    """튜플에 붙은 앵커. 안 붙어 있으면 "popup"(팝업이 압도적으로 많다)."""
    return getattr(t, "anchor", "popup")


COORD_FISHING_BTN = Pt(1086, 988, "hud")   # 낚시 취소/시작 토글
COORD_TANK_BTN = Pt(1007, 1006, "hud")     # 살림망 확인
COORD_MYROOM_BTN = Pt(1138, 245)           # 마이룸 보내기
# 확인(팝업). **지금은 클릭하지 않는다** — 회수 성공 뒤에는 Enter 한 번으로
# 대신한다(260925c). 좌표 자체는 되돌릴 때를 위해 남겨 둔다(5해상도 실측 완료).
COORD_CONFIRM_BTN = Pt(958, 575)
REGION_FISHING_BTN = Rg(1040, 983, 88, 40, "hud")   # 위 버튼 글자('취소'/'시작' 부분매칭, 실측+여유)

REGION_Q_LEFT = Rg(742, 406, 78, 69)
REGION_Q_RIGHT = Rg(830, 407, 78, 69)
REGION_ANSWERS = Rg(972, 433, 226, 296)
REGION_VERIFY_TEXT = Rg(832, 503, 255, 38)

REGION_TANK_QTY = Rg(825, 989, 130, 36, "hud")   # 살림망 수량 'cur/max'
REGION_MIN_TIME = Rg(940, 916, 72, 34, "hud")    # 최소 획득 시간 'n초'
REGION_MAX_TIME = Rg(1035, 916, 80, 34, "hud")   # 최대 획득 시간 'n초' (만료 교차 확인용)
TANK_COLLECT_MARGIN = 5                 # 회수 조건: cur >= max - 5 (가득차기 5칸 전)
# 판독 실패 대비 자동 회수(261216c — 감시 모드 `_watch_loop`): 창 최소화 등으로 살림망을 못 읽어도
# **마지막 판독 성공** 기준으로 (회수 조건 − 그때 수량) × 최소 획득 시간 뒤에 회수 루틴을 돌린다.
# 예) 최소 30초, 71/320 → 회수 조건 315개까지 244마리 × 30초 = 7320초 뒤. 그 사이 한 번이라도
# 다시 읽히면 그 예정은 버리고 새 값으로 간다(사용자 확정). 회수가 '완료 확인'에 실패하면 아래
# 간격으로 다시 시도한다(5분 → 10분 → 20분 → 30분 … — 클릭이 끝없이 되풀이되지 않게).
ESTIMATE_RETRY_SEC = 300
ESTIMATE_RETRY_MAX = 1800

# --- 미끼 자동 교체 ---
REGION_NO_BAIT = Rg(890, 499, 142, 36)      # '미끼가 부족합니다' 팝업
COORD_BAIT_LIST_BTN = Pt(903, 913, "hud")   # 보유 미끼 리스트 열기(직접 진입, 실측)
# **261216d — 2026-12-16 게임 업데이트로 보유 미끼 창이 바뀌었다(실측, 서버 PC FHD 전체화면):**
# 창 위쪽에 '등록된 미끼' 10칸 줄이 새로 붙어 '보유 미끼' 칸이 **아래로 96~97px** 내려갔고, 카드마다
# 버튼이 '사용하기'·'등록하기' **둘**이 되어 '사용하기'가 왼쪽(x −31)으로 갔다. 픽셀로 잰 값:
#   이름 바 134x18 중심 x 716/879/1042/1205 · y 599/756   (옛 715.. · 503/660)
#   '사용하기' 60x23 중심 x 683/846/1009/1172 · y 639.5/796.5 (열 간격 163, 행 간격 157)
#   다음 ▶ 삼각형 x 1288~1308 · y 648~675 / 이전 ◀ 은 화면 가운데 기준 좌우 대칭(613~633, 1쪽에선 흐림)
# 창 전체가 화면 가운데라 계열은 예전처럼 popup. **보유 낚싯대 창은 그대로**라 아래 ROD_* 로 갈라 뒀다.
# (옛 값 — ▶ (1296,565) · ◀ (620,565) · 이름 영역 (640,483,640,202) — 은 지금 ROD_* 와 같다.)
COORD_BAIT_NEXT_BTN = Pt(1296, 662)
COORD_BAIT_PREV_BTN = Pt(624, 662)          # 미끼 교체가 앞 쪽의 미끼로 돌아갈 때(261217a)
REGION_BAIT_NAMES = Rg(640, 579, 640, 202)  # 카드 이름 바 8칸(2행x4열) — 수량 줄('7333 개')도 들어오나 패턴에 안 걸린다
BAIT_USE_BTNS = [
    [Pt(683, 640), Pt(846, 640), Pt(1009, 640), Pt(1172, 640)],
    [Pt(683, 797), Pt(846, 797), Pt(1009, 797), Pt(1172, 797)],
]
BAIT_COL_X = (716, 879, 1042, 1205)
BAIT_NAME_ROW_Y = (599, 756)
# --- 미끼 교체 순서(261217a — 사용자 지정 우선순위) ---
# 예전(261216d)엔 이름에 '갯지렁이'가 든 미끼를 OCR 패턴으로 찾았다. 이제는 **사용자가 정한 순서**대로 바꾼다:
# '미끼 교체' 버튼 → 미끼 창을 끝 쪽까지 읽어 아래 17종과 수량을 보여 주고 → 사람이 체크·순서를 정해 '저장'.
# 교체 대상은 이 17종뿐이다(사용자: "나머지 지렁이도 많지만 최적화를 위해 이것만"). 표기는 사용자가 준 그대로
# ('유기농 밭지렁이' — 화면 글자는 '발지렁이'처럼 보인다. 그림으로 찾으므로 표기는 이름표일 뿐이다).
BAIT_ALLOWED = ("삼각 주먹떡밥", "크릴 새우 필라프", "갯지렁이 훈제 구이", "황제 지렁이", "장군 지렁이",
                "여왕 지렁이", "승리의 지렁이", "별빛 지렁이", "선샤인 지렁이", "황금 갯지렁이",
                "해왕강림 지렁이", "무지개 왕관 지렁이", "다이아 갯지렁이", "유기농 밭지렁이",
                "오션 헤븐 지렁이", "아우로라 지렁이", "프로페서 지렁이")
# **이름은 OCR 이 아니라 이름 칸 그림으로 가린다(261217a 실측):** 이름 칸은 고정 글꼴·단색 바탕이라 같은 미끼면
# 픽셀까지 같다. 기준 그림 = 아래 _BAIT_NAME_TPL(124x14 회색 PNG) — 17종 **+ 구별용 19종**(그날 가진 목록 밖 미끼).
# 구별용을 넣는 이유: 화면을 늘려 그린 PC(QHD 늘림·고배율)에서는 잘라 FHD 로 되돌린 그림이 반 픽셀쯤 어긋나 정답 점수가
# 0.81 까지 내려가는데, 목록 밖 미끼(챔피언 → 선샤인 0.848)가 그보다 높을 수 있다. 목록 밖 미끼도 자기 그림이 있으면 거기에
# 1위로 붙어 17종으로 새지 않는다. 판정 = **1위가 17종 + 점수 ≥ 문턱(1배 0.93 / 늘린 화면 0.77) + 2위와 차 ≥ 0.05.**
# 실측(오늘 36칸 + 하루 전 27칸, 1·1.1·1.2·1.25·1.33·1.5·2배): 1위 31/31 전부 정답, 정답 점수 최저 1배 1.000 / 늘린 화면 0.808,
# 2위와 차 최저 0.088, 처음 보는 미끼(VIP 갯지렁이 → 황금 0.64~0.73)는 문턱에서 걸러져 오판 0·놓침 0.
# 같은 화면을 easyocr 로 읽으면 33/36 만 가려지고 3칸은 1·2위가 동점이었다('핑계지렇미'=황제처럼 글자가 하나도 안 겹친다).
# 수량도 고정 글꼴(숫자 5x8, 1픽셀 간격)이라 비트 무늬로 읽는다(_BAIT_DIGIT_PAT) — 36칸 모두 정확. 늘린 화면이라 무늬가
# 어긋나면 가장 가까운 무늬, 그래도 안 되면 그 칸만 easyocr. 시험·만든 도구: C:\web\tools\domiman-quiztest\work\bait261217\
REGION_BAIT_SCAN = Rg(632, 586, 656, 224)     # 카드 8칸의 이름 바·수량 줄·버튼 줄(y 586~810)
BAIT_CNT_ROW_Y = (618, 775)                   # 수량 줄('232 개') 중심 y — 이름 바 아래 19px
# 미끼 창 열림 판정(261218a) = 창 머리줄의 '보유 미끼' 글자 그림 대조. **배경색으로 판정하지 말 것(실제 사고):**
# 261217a 는 첫 줄 '사용하기' 버튼 자리에 초록이 30% 넘게 보이면 '열림'으로 봤는데(바다엔 그 색이 없다는 전제), 2026-12-18
# 낚시터가 잔디 섬이라 닫힌 화면의 1열 자리가 초록 54% → '이미 열려 있다'며 미끼 버튼을 누르지 않고 빈 화면을 읽어
# '다음 후보가 없습니다'로 교체를 영구히 멈췄다(재현함). 글자 그림은 배경과 무관하다 — 실측(어제 5쪽·261216d 4쪽, 1·1.1·1.25·
# 1.33·1.5·2배 늘린 화면 흉내): 열림 0.950~1.000 / 잔디·바다·낚싯대 창·바탕화면 ≤0.125. 문턱은 그 사이 0.6.
# 기준 그림 = 2026-12-17 스캔 1쪽의 (608,466) 84x26 회색. 탐색 영역은 그 둘레 ±8px.
REGION_BAIT_TITLE = Rg(600, 458, 100, 42)
BAIT_TITLE_MIN = 0.6
_BAIT_TITLE_TPL = "iVBORw0KGgoAAAANSUhEUgAAAFQAAAAaCAAAAAAMUiQBAAAD20lEQVRIDa3BP3DbVADA4d+zLDdxQqqmiRVyl0aFuw545m2Ad+/dQJg7Bk4doYuGF4+UNTomLmjt7rnpKuYsXLi+QBqKTeP8s2s7lh92bdSGo1u+T4RcPxFy/UTI9RMh10+EvNNoMDBWwRb8x6jbY66YY8b0esYuWrwhQqZMr2fsooXp9YxdtDDd454xIKwlx2ZiNBiMAGH3Ti+xbxUHQyxhRlZ6NjD5xeUcGREy1T3um/zicq573Df5xWVOXo4olkDDjfdvAGn7/NIAImdGFXZt+5VBCGNEblQuJf31OTIiZOrFWXk16d20z3rl1WSwPnyRlr8sMfbkcXd+Q8DZ34VVJjotYnysOwa0B5pAqoO1JTIiZOrZIJBKMxZIdbDWOfv4AY0mVEv44s4cNNuVGhNJRIxP/idA1UHpQCrtOmREyNR+GsjtFmM1T2n3pB/IR3uMBfLRnuvA84tKLdmjVE0iYnysT6jxjayWlA6k0q5DRoRM7aeBZEZp9/gykEozVr2//cvKbTjsVGo7u3j1JCLGpzAgxieQSgdSadchI0Km9tNANpqMVUtKu+fd+1W93YLyQ75trb8Hh51KbWcXr55ExPisHxHjE0ilA6m065ARIVP7aSCVZiyQSrs0Td3jtZ+f2Bs2HHYqtZ1dvHoSEeOzfkSMTyCVDqTSrkNGhEz9Ngxko8lYtaT0Un9gKJdXYS/pIhZXChx2KrWdXbx6EhHjY6Xlh1oR4xNIpV2HjAiZOugFkhl1YKcjw7+EyC2scdip1HZ28epJRIwPxR95tOfVm98RSKVdh4wIeW3UPL+9ADVvuwXayn32OW/5OrfJ84tKrZGw+iCJiPERW17jMT+UdnYJpNKuQ0aETKTt09QAgVQaEHywOSpVmw1K1WYD62lhgxenlRoTSUSMz9r3jcfcr2oFgVTadciIkInzY3vFADVvuwVCPMPg1ZMIr55EUFi+SfvlhsdEa48YH2v+Aq+OjzCBVNp1yIiQiXb70y94y1cUXnn1JMKrJ5FwisUc/fZFykRuRIzP4gCTftRs2qM0kEq7DhkRMnF6vLFpDDNCPC0s/eXVkwivnkT5Dxkzg24/NZAvtIjxuWc4Oxkwv3I0DKTSrkNGhEz02xcpbwh72TrytpJIeFtJNLfJFb+aGF/cAzMYCjv/ey+QW3p9kYwImTCDbj81zAi7WBz+2b/baeZGdzstZ5Ur/ujeNbq4wUzrZHXhWWG9QEaE/D9zdnpJ0e5esnDrBld0jl8xf7vITL/dwb65JMiIkHcwl6mwrGEqrLzgCnN5iW0LZsxwiGUL3hAh10+EXL9/AHMpuqgIdifjAAAAAElFTkSuQmCC"
BAIT_NAME_MIN_1X = 0.93                       # 이름 칸 문턱 — 늘리지 않은 화면(정답 1.000 / 다른 미끼 ≤0.848)
BAIT_NAME_MIN_SCALED = 0.77                   # 이름 칸 문턱 — 늘린 화면(정답 ≥0.808 / 처음 보는 미끼 ≤0.73)
BAIT_NAME_GAP = 0.05                          # 1·2위 점수 차 하한(정답은 ≥0.088)
BAIT_NAME_MIN_OCR = 0.66                      # 늘린 화면에서 0.66~0.77 이면 그 칸만 easyocr 로 읽어 그림 1위와 같을 때만 받는다
                                              # (반 픽셀 넘게 어긋난 흉내에서 정답이 0.72~0.77 로 떨어진 칸이 있었다)
BAIT_SCAN_MAX_PAGES = 10                      # 안전 상한(2026-12-17 목록은 5쪽)
# --- 자동 생성: tools\domiman-quiztest\work\bait261217\build_tpl.py (2026-12-17 서버 PC FHD 스캔) ---
# 17종(BAIT_ALLOWED) + 구별용 19종(그날 가진 목록 밖 미끼 — 목록 밖 칸이 17종으로 잘못 붙지 않게)
_BAIT_NAME_TPL = {
    "삼각 주먹떡밥": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAu0lEQVQ4y91UWw6EIAxEs7eds/g59xWxhW6DqQubmOiH0AdMmQ4sW3ruWx/ETp8gDsoPeaTYJXAOEsmjZiIRkgi2/BHw+mkRxlaTtZQI7VfaYY7pSTFuwC3Jnuul98BBCt+1BaYhBp3fpBQPmzFC+wFHJRJ2M5QJYTj/t+AEjhXNne6swHgh9ZRpitq/bHHHe7vAVXFxT+bUTic6dsQPl6kSmb7nnujeSUyEXh2YemSGny8iEnvU8xe/7TtLFEXLKQMAIAAAAABJRU5ErkJggg==",
    "크릴 새우 필라프": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAuElEQVQ4y+WUQQ6AIAwE0fDbfYvH/a8BAhQoUOPBgx4MdKkts+Bxue+e88PazuthxDfziA4sUpikKfIikRIUpDBKfl1lKc5cJ42g5qLRiNIiZfj5zjsIfMEWnDW/xj7ftJqCB6sN2CNNBV72V0psdRoa32PX6hKKBNXvCGTSht+4Jb9ZD1ZrDftDuujdXJyyfaoyOEB57bncVPCPkgaxAtUdBqwI+K3PhLxtrI4PSdUgmqi747f/9hv2hkaZe2OyZwAAAABJRU5ErkJggg==",
    "갯지렁이 훈제 구이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAyElEQVQ4y+WUwRKDMAhEsdO/5Vt6fP+rDaaBFDra6YyHeogxLLsJWVwect1zu1Bb7vOCiiCK0qbb85o+X3SETXsOPbXj/bekOam4wzDQOInIon3A8BqoHH5WzsT9pqeCaIakYv6m7DvlJNTIEa2wlLs+abhxCuUQFzCVOmU7ZDjKSvDpgigiOWFpODNPtC5SqDsr7k2SRU7c+b7ZkFkfnd/1udGNHnMNZmPwV6j4Fi1MkuTk4u3YaC89b5dO2hhYoFJPV5e//bev4nRU1FnspA0AAAAASUVORK5CYII=",
    "황제 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAn0lEQVQ4y+VUQQ6AIAwbxt/2LR77XzNEHCTIjBAPkoAbkHWlm2GT78byIbasrltgmtGjmnH7ctVMl9Q+zdfgiDOGooZEPuGFQMlw8CH7wJVZP5jSxYRnJwpiTWGEgvEFR7MKC0hMLjij+e3rVIkN0tx8wEr97FOeo7tarcWqSARzwEHTQbXKNA12rIQ3CWe1J1KUoqFoVUG90x/ht//2HVTeO5c3dhedAAAAAElFTkSuQmCC",
    "장군 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAmklEQVQ4y91UQQrAIAzT4W/zlh3z36FS1OlcRYewHaRqSWITZk+z7zs2chv33oKwEkx1fYN4LE1STpMzw4mF7LMbpmPomHXkAtsH9M/F+rF7Vk/MQkpLHg2We05xXLAhQkDdfGc8DwtLZ+9NyJO4cOymA8wUvnF2p41bK3TFDt+QN1yon54UEloR9hwbOxoCsjDyYSwT5L/8t18UoDqOeWf3HgAAAABJRU5ErkJggg==",
    "여왕 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAm0lEQVQ4y+WUSw6AIAxER8Nt5ywu575+QGkNRIwSF7IgNDR9nbYwTPhujR+yERp8CGjZ5Y/RWpZWcz2WnZ7BmSPRB1U2hJrTQ+VZ5EV52KHsSSRieKPxVJ7k1G3gtLGhA8neA+dqy4x2WdEm9TKcKAfX3gHhPv1ez1MSso126b0OF884C5V5YHEXW5MITaorrbXDZ26a5Q+//dtnm/A4Aol1K5cAAAAASUVORK5CYII=",
    "승리의 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAn0lEQVQ4y+VUWw6AIAwD4217Fj97X3kpAqKDYPhwCc7JspayqTc1z5aJ2Gp9zQC9M4shQnwNO+aDDetJXeAwVW0Rtw4eaVHGoJ7UAe5w6Z3I7HExSHYmTsmuiApDwHFhgcgFKR8Q/KDhWPTdsxJeco7qdlm18+hsuqZVMmeZqridxRay4jkvFWXJgZcB88+8MTrAS8hKY1CeH03/9t++A7aCPO1K9zr5AAAAAElFTkSuQmCC",
    "별빛 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAApUlEQVQ4y+VUWw6AIAwbhtvuLH72vgoDHeJjBI0mLlErM+s6im6k92Kgb5OzXFzCmIkhqwGkjILn4cnMTlVFEGOBlF/CY1nvJpdinOFhh+DGsXvjd1d1o1QQ300eBCXFCSpK23z7xr4D6w5P0n2GWwvPWnU3WTqond2qnGVXk/GhNrpoEU8oB9bDVW4z1AGT+9YYx+HGprmzWA+10yvlBiu63/7bJ+RnOqu1Ep0HAAAAAElFTkSuQmCC",
    "선샤인 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAo0lEQVQ4y+WUawrEIAyE49Lbzln687vv4tq61ke1RejCBtRogpNJom615+RlPwyuOCWqpHj62fkDbWrdqSrLjYBFGJvw3WDRkjndBVeBfOqLhlksPZKCAzy9nBimWQ0XiahJSRfIXmDumVAk2mNxEilzwDncxd5ElKCkRWFWzbMmTnRqLaiJ4A2CTUtYQrX6Qbh15J2RpUKV7CYWBl+m+9u//Q01Kz+SKYjE5AAAAABJRU5ErkJggg==",
    "황금 갯지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAArElEQVQ4y+VUWwqAMAyb4m1zFj9zX7FjW9zEDin4oTDs2tI0fWzZ03ff+iF22jwHMJ8Eu7KoTxE0azYUUfyL+A4cdiiwJRhVrAhsHvCQXfCTzlME3CiIqLITymbg0gOZmQlBPc/ha2drEzSP3PrwgZOes7fwKdUIcMoPo4r1BlVPo3tlRxcSI/tLzREIDt6MWbO1HQM7f8JPYpuct2GvjLYtg46E+E/QX377th9ZcklYn++YNQAAAABJRU5ErkJggg==",
    "해왕강림 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAvUlEQVQ4y+VUSQ6EMAwLaH7rt3D0f2EKVdyWdBhA4gAno7hxFrfDZM9944Pa9okCMBoIJrhg+8IFKUyUTE//FUmO/iXufPhxWgElq5ehJHSUY3H8nhmKCqsIcWHsLGap3WCDcUMpwiP1h4YDpBJWg+aeJG4z3Nobtv6RpV2WCKroRA4bzvNQt+GJWflytfpu5Jy42k+mnm+RaBQWwEVxyoTBJr1XY23rzs9etdP3XJeo+0RDZ8vvdj689m2fAcBOUoCHBlU3AAAAAElFTkSuQmCC",
    "무지개 왕관 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAuklEQVQ4y+VUMRLDMAgjvfxWb+mo/+YaFxticMOUoV4MjoSMzGV7y3Pr9aC27NMJ2kaNiBZScIYK+pwqiKJfPEdBBr8WF2qRUfLKxMipuQItRxMEyrF4dQVVhz2o2X5nETcaO08oKInD0H1JGHV2z9vGhFPrnLm53UToCLkwsCctF4vDXSJpg6u7dg7lh/oe1TVPmU0VLpPOCIeqeNzGpM3FnNNdXt+LNXHm3pn3/A4CJ44DhQLb3/7bDwh/VwCnhLqxAAAAAElFTkSuQmCC",
    "다이아 갯지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAo0lEQVQ4y+VUWxKAIAikptvuWfrc+/YwhcyMxmn8iBkNEMVdoWGWfjJ2zC3T3QLWQQGDun5yNVrgZmJ3JLUc701u4qHbcT7JWFQ/5S7ejdwvKDiIJtr9kifaoVLQXnCoe5VT+MC+Qs6aF8XlcAt+TTvDFGtOi8+ZfWovN2bdcbxKQ3LDHSEKLj8UtsdMg4X5Gu9Dzic1wSYi9bxevIp8+O2/fQF8D0Lr7wpT4QAAAABJRU5ErkJggg==",
    "유기농 밭지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAs0lEQVQ4y+VUyw7DIAyjU//W37Kj/7crMJIoIdropB7GgUTgxnmYbs9y33rcyF326Q3Ojd15WVSfBtKOq6kHfLsDL+435O2Dc/ekNsFGKxCFR8KcVh4uYsTvFj41DNxy2yfsUSX0PWPBBXLCh40wHJTg7wRHJ4A+Y8glV9POyRG2lHPFdakLiuvk1EpVDbVVIfAc6JLgoOLIA9SV05auXinSJPZPBD6dJ+106EB5+dvf/tsPW1VG7Tv2P8IAAAAASUVORK5CYII=",
    "오션 헤븐 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAv0lEQVQ4y+VUQQ6DMAwLE7/1W3b0fxmUrA5Nq4GQOCyHqiSpY+zC9Lbn4vXgbJs7eawLy5a+lAI/D5LzynbCtgrK2dJUt78Oj7g7sFVCTdo2TtKDyjyfPHjzGPQ5OKSb1LeNuC67ioAKRKVAHKVQ3Wi4ODzgrj7CxPPMAvObcMOFo5omqMIDOYeRJGdlZ4uzu8BELyod3uF5DyiqDOZf6unh8CVTdIBJ8codG5CY+1rnIrNXYbiiHcdiTH/7b18A6ZVL7cBV9KsAAAAASUVORK5CYII=",
    "아우로라 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAq0lEQVQ4y+WUQQ7DIAwEnaq/3bf0OP9tgxJiq0DcUimHckA2Xlh7MSwPu27cLuS2ey8gM14zm128zSqmzAFqYHV9RAGUJZc/mDpTF7BwKIfjIhowjyrvC7KnMMKgKdn7gqQwmObJi8LNchWlF5nEPiMn8lI7bqd6ZyRzNVnZ5ROhrzwxH35CTuauA0CT5Ki1XVZfeENc3AM7uoUvKudskW5vuLzG5S9/+7c/Ab2JQ0EfOB/QAAAAAElFTkSuQmCC",
    "프로페서 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAr0lEQVQ4y+WUzRLCIAyEU4e33WfxuO/r2J+wREyp1enBHmgyCXwJLEx3u+67Xci28i6A5Uc3xQLnDG5DG8GSjHUCa9IwnNF8rkApK6Y7QWpCQs7gOhFeApisJZtGnNr2UEZ6Np10Gn4hODgDRgoS3xQcvAuoCnYhRNDMcTj7amop7Lq0QXr59I6GchoXJ+GQrjef81lgt/X6DBBpEWX0mldTFMA2wpdDz9uf/vZtfwDzZ0RtE0twVgAAAABJRU5ErkJggg==",
    "혼돈의 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAoUlEQVQ4y+VUQQ6AIAybxt/2LR77X6OAbEYcEBIOepiDLetoB8su8751IrZsbgaYnMsyeMyBuH8uITlikzrAkYwpA1uUecHcLDxkF5xVNWy3xDDaGdiTuyhdiSgYpTkVp+CjoQTZwE2X5lp+fvHkkNOi+Zv7QQ+lBX2rvGdm2os5McZh97zIB16OHn6nfQ5GB7ga8eK0U20r0SuOv/z2bT8AwoE+w3XSy5EAAAAASUVORK5CYII=",
    "범생이 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAApElEQVQ4y+WUawqEMAyEo3jbOcv+nPvu1qbtWiOjIigYiORFvjQtDh+7T0Z7LBxZURxkE/CEuZcCcLNklkWhTCbp6yCzurA5tJrpis7AUwcU5K8XTA5L7F77pEv+kaLzfFQ94j54YrH23SLPOzkjeu3+daUcVtUcfnCsNjeg7Ie94s4bNvcPFrwI4Uq4eAn90duEQdFhOKL75Ho5FEWhDK/9t38BFyo9dZv4SakAAAAASUVORK5CYII=",
    "탐험가 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAp0lEQVQ4y+VUUQ6FIAxD4217lvfZ+zqzYTZAMcqLH5ooHasrG4Ppl9575he103LuhrxMoEIZNqiTOmscmSg9CKQb4v5XBgRv7obzoKd8NXOJgnIFh/xMfV525mFLr5eIpcqE0Q0ncQmgLIu68I+G06jMkLugpXjCH1Z2FrAhyoo/5qjlLnbhw+5HY6C4aUWIOjrdAdOvbdMjcTQgG+tj3ST9zKfP3u0rtvNCLJxZ9XsAAAAASUVORK5CYII=",
    "무당 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAlUlEQVQ4y+WUQQ6AIAwEi+G3fYvH/a+RGmiomBJQDnKRpqSzuxHCTuvWtpBN0XGG5YNrC2LoBs5SGtLhsh2HJ2waXw0sMkSZFOwje+E2C9zFA34h9kYUVg6I58PzSPEGhfTlOwDHk+WGrFlw1uSaka2D+unRZzxfLpCptEZ88MORtV5kgb0iYi9K+4MqVMdtP/z2bT8AFlAxmTc1Bh4AAAAASUVORK5CYII=",
    "선무당 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAApklEQVQ4y+VUWxKAIAikxttylj73vtUQCqVpZdNHfvhgHRZYcZjouzF+yE2hgjPiJAbdQqwRwHoUIN7X7V1yM6BMO4cpDEJCucbcRs6nVTncBfcqOy/VRIke+XBA3Elz0dJXQHKDi/CFB7c6Vc84S7kQ1iNyJF9sbXuOmDroCnto6DSCf8jb6k9WG/TSvLENTYOpWvUgQs1pro5eWqONRRrSH377t8+rFD+C8m2GSQAAAABJRU5ErkJggg==",
    "페스티벌 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAuElEQVQ4y+WUURKDIAxEY8fb7ln6ufe1AiVJCailM35URxQSfMkSWJ5y3/W4kS1rZxypJVi61GGmXnmsofhnn2yBfl6AU/9oQ6IPD8a/2qiOGJAH8NccM8t1lLFnHqtGzMj+mXBDJ4o8EsoTh3UBjveLGabrWRdG+ZE4M/CinYWxKcneNP5K9n5J2nKqqVNO0r+Hi0vQaY5JONItbsPRKRrUP6xlb/tVeXafs9H6oCJMiOP0l7892zelLUnDElK0ngAAAABJRU5ErkJggg==",
    "언더월드 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAuklEQVQ4y91UWw7EIAikm73tnKWfc99tNSi+0KZNmqxJDSI4zBTddnlvfF7Elu9oAyI8ZkbzsNVUb3CHpVmcOzG8jV8HR84xqdGL2p2L03JM6gjZY57pWIjAhPDVhExDFsBZwyN8nGCzl3oZvBGBerIkckyQ4FMNFwVuRIC2k8hQgFgV78hOx9vnmKj7tS1dNXZPGLEq6sFd8L6MGQOtRCzu5jnXP68a2z5rsZIbfElNEAeyLIH/+9v+A8hcR89T08TaAAAAAElFTkSuQmCC",
    "감수성이 풍부한 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAA4UlEQVQ4y+VUQRKEIAzDnf62b9lj/rtIWZpC0b15WGcErWkKafB4l+eu14O1i7RR6406wYLf2R5sCICWYDk9loAMg/OV+QkkE8nmUkQAKKAeDTnwDOJnJkkKVeoyNNBb8dBXoNkKXKmEScqkcKvbJ4VFMjJdxDrBmmvYIiuT8GerG4RC3o3QAcI3uDvmspVuOOwq7FR0CO5t7QtMivN2mVc35dlAHoMunlOwUshld7Nw0+gUJXvXse/g6tjooNWm+LDshW5YiG/9MLbueGaSuYubVuGXJvbThNUyOdPxt//2D1kgbn72WkLVAAAAAElFTkSuQmCC",
    "은하수 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAqElEQVQ4y+VUQRKAIAjEpt/uWzruf9OyjCLJxpkOedBmwRZYMEzy3Ro+5JbRsSNtzF/xBDNO7SJMCKQ4af835OvdZb/9CwsDS1jwmB9krtPbIkBM1IwmpYteZedWdiqGBTDoc4nQSXMlLRXGQunV9xU5tK6ujoTUuqONnCaEi3lPndLC/qjbjZCOo0ZzNDtorirKipWn0az7N3S7OHN+aEKckdoKv33bZ+ZTPkHBZiwfAAAAAElFTkSuQmCC",
    "어둠에 물든 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAwklEQVQ4y+VUSQ4DIQzLVP2t39Kj/1tmUTZCVVClOZTDiIRMTByH7SX3rceN2PLsPBBh+/Lay2G2HZvv9OqBpCAz9kCIZfJJP4DDBVkwmP402OxXm3aIArms/HdrLxdztPsyAqMhLbSicRBPJmbB4cnNzshohnXCWBCc6H0RGhwoxKXBLqjjjYu0U0qZWMqD9aJZDHde7Dl0SOrGsFd7sDALTo+mA0XIGGNUOuhFyW8qZ6kxDucgqp1+j+xJa/vbt/0NhilOw5ZdA6cAAAAASUVORK5CYII=",
    "레볼루션 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAwklEQVQ4y+WUSw7DIAxEnaq3nbN0OfdNIfIvH2qVSlk0C0SMyRuPIctL7nseN7LleRGHCAUE25yiI/oixQO0/LbQXrFlaD49qQpPWxDDgZgWLBg0YUAewJMQBK5PN+SFa5ixfWeDuetltJ6cInrOuawqHKYeOtAqonUYUcvPDtyelJpuCfzQpXnbXQNcA4+6VAqlSC8duI7tpcbLlfDJA0zCifDh95SlWxFvojaOX1TOJATHUvKJiDaEpo81L3/7b18BfchRF4WIZhgAAAAASUVORK5CYII=",
    "혼이 나간 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAp0lEQVQ4y+WUQQ6EMAhF0XhbzuLy3VdnOirFFjuNiQtZQOqXfPjQDrM8Z+OD3DJVEeUXRTAn9rACGfL1eCRPbyHXzZFoiqlIhnAccFXyV+fESZf2aVf7ZSfJdUXiurefEe1eOGJuPRaAnVJvWTgz82ptK04gW4twtZk3GAVSLETnzJt2zavupaP/npc3L1YUc8GSDxd3iqYmnIko/rQFTiVG7Q+vfdsX9SZDqnYXTu8AAAAASUVORK5CYII=",
    "우주 여행자 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAzElEQVQ4y+VUSRLEIAg0U/623zLH/u9oVASDpswlh/FggTZbgx7f8N76vBg7xOsR8kaRqlzUJIJVAquYIaAyDnJT8cp0Hbwgzt3i0VXlhNalUinOtOlN5TaTwQaWm7VxpuB5z1PkwZyFEQZhfGGcwORWcCKvk7PCPTDJqVEKNR9NfTpwHAQ6+V1PfdS6O9Gd9To6jmP0A0p2di5EZbiJHr261UyPM9pSwgRgVOwGny9NtnqP89I7yOvTXnDzuqUo2hutqqb75R9/+7f/AE4WXbvEPqcJAAAAAElFTkSuQmCC",
    "데저트 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAn0lEQVQ4y+VUQQ6AIAybxt/2LR77XxVUNhRQAvEgJmSlsGZlOMzy3Rg/1JYpT0OEWD8XiQP78gbOPQcDv+o2IYR14uooFbAZFcNAoqRcrjxtSKj84lQr2xODOacoaNVwwJkYAUSS6NJwUR07YMp2T7CH7TSNdctQ3qg/Fk93rmHQTpwwmcwrNyJUD8zP0dGaymmjW1cVoy/9QfnDb//tC4fsO5eLluZkAAAAAElFTkSuQmCC",
    "라스트 카오스 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAx0lEQVQ4y+VUyxKEIAwrO/xtvsVj/nfVcUsfAurFwzrjiCVt2rRQFnnv+bzILbUtsb5cPzx+aez7TgLBbDS8emwWi4eL78npI0gOGkBHBtmFzWjwYATXniQgeFK5zPHBvkkwlz3W+4vGK+0z+KwbBVNyqErYF0QmhglK7XnE92QYDBy1TW2lohkTdEu8OCeExEC8Os+PwwnsOcElxKfk97kdBJfIjUIwh8YLYMYA7dwjq0RzwNqI+CTKIk9UvQGKlRvX8rd3+xcTEVg2AtY92AAAAABJRU5ErkJggg==",
    "애니빌 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAApElEQVQ4y+VUbQ6AIAil5m05Sz/ffZN0DfEjK1ttUZQS+HhgTgu9JzN9F5zZq79o0/iKyruPSLDKIH5Rw5q4Njbkzs3JTPkgxMTQYmw/eEVQZeTN4O513NAmblRBPBDcriXckEAe1fcGeFZItD3xaNnZprBTB51Bv7rh5AeEanSS1xhwX0YUKio9h3GESkSedmNcYI7yMBwputTIUuygP/32bF8BwFk3CorXjOoAAAAASUVORK5CYII=",
    "도슨트 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAoklEQVQ4y+VUWw6AIAwD4217Fj97XxXQMeShZokf+rG4DtO1bvjFffdMH3K7eVBHiEwJq2hM9iIiGs5BXl+S17/VKCWnFDFivqFcmUAktUp5YRRhZntOHUQGSvaMooMNOU+NdC21G+XI35fKzx8KQbKWqr3S3HY2k2PUpUBr8vboqgLsyHEEXndfocwWLEZi3IRfHqxaV1XiLc50R9H/9m5fAf7+OI5eNTGIAAAAAElFTkSuQmCC",
    "꽃기사 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAp0lEQVQ4y+VUWw6AIAybxtv2LH72voLyGCQwMCR+aCIK1JZ2yHbKd9f+obYc3Vm4m65heHUP3uOMTQB5WAWCwr8Sv/kYORtMzOMKBEvZFPffgxZHGRWxKPbHy4T2A8eymqfQyzh00Weymap57as5KxIj56rYG7um8pq6lBn1w9xA4Z9Rq0AnECwUZyoohAPW8zFA2IswndPTsCBi6U53VdEH7G+/PdsvGupEgo9eThIAAAAASUVORK5CYII=",
    "챔피언 지렁이": "iVBORw0KGgoAAAANSUhEUgAAAHwAAAAOCAAAAADInyeoAAAAp0lEQVQ4y+VUQQ6AMAhD42/7Fo/9r8p0YQo6lyUe1IyAnTR0sGGW757xQ26Z7mGIEOurnmiwf10t854D2dwDKTe1kNPxNCEskgNKRvDE/EgOa1kkQ6xUJ9mZKOFDDjcjpKXhUFMHXhT7RnZ6KhJFC5yQCGuQXRfDNsyktAi7jZqTLVGxiOwPnchTHujCzezQDFiy8dnUk8OTeu8DKzUvh15R/vDbu30BAllA2OmfQc4AAAAASUVORK5CYII=",
}
_BAIT_DIGIT_PAT = {
    ".###./#...#/#...#/#...#/#...#/#...#/#...#/.###.": "0",
    "..#/###/..#/..#/..#/..#/..#/..#": "1",
    ".###./#...#/#...#/...#./..#../.#.../#..../#####": "2",
    ".###./#...#/....#/.###./....#/....#/#...#/.###.": "3",
    "..##./..##./.#.#./.#.#./#..#./#####/...#./...#.": "4",
    "#####/#..../#..../####./....#/....#/#...#/.###.": "5",
    ".###./#...#/#..../####./#...#/#...#/#...#/.###.": "6",
    "#####/....#/...#./...#./...#./..#../..#../..#..": "7",
    ".###./#...#/#...#/.###./#...#/#...#/#...#/.###.": "8",
    ".###./#...#/#...#/#...#/.####/....#/#...#/.###.": "9",
}

# --- 낚싯대 자동 교체 ---
COORD_ROD_LIST_BTN = Pt(814, 917, "hud")    # 보유 낚싯대 리스트 열기(직접 진입, 실측)
# '매직 스타 낚싯대'/'푸른 장미검 낚싯대'를 찾는 패턴. 조각 중 하나라도 걸리면
# 채택한다. 260909a에 보유 낚싯대 7종을 전처리 12가지로 읽어 오인식을 전수
# 수집해 OR을 넓혔다(적중 12/12·12/12, 오검출 0/60):
#   매직 -> 매직 · 미적            (앞 두 글자가 통째로 깨진다)
#   스타 -> 스타                   (12/12, 한 번도 깨지지 않은 축)
#   장미 -> 장미 · 잠미
#   푸른 -> 푸른·푸튼·푸름·무릎·무른·꾸슨·꾸촌  (5/12만 생존 — 가장 약하다)
#   검   -> 경·검·겉·거            (그래서 '검'은 축으로 쓰지 않는다)
# **단음절 OR로 되돌리지 말 것:** 옛 패턴의 `푸` 한 글자는 '푸른'이 '무/꾸'로
# 깨지면 무력하면서, 앞으로 '푸'가 들어간 다른 낚싯대가 생기면 그대로
# 오검출이 된다. 두 글자 묶음이 더 넓고 동시에 더 안전하다.
# **'낚싯대'(낚시대/낚셋대/낚컷대/낚짓대)는 절대 축으로 쓰지 말 것** —
# 모든 낚싯대에 들어 있어 아무 칸이나 걸린다.
ROD_TARGET_PATTERN = (r"스타"
                      r"|[장잠][미며]"
                      r"|[매메미민][직적졕]"
                      r"|[푸무꾸][른튼름슨촌릎]")
# 보유 낚싯대 창 — 2026-12-16 업데이트 뒤에도 **예전 배치 그대로**(실측: 이름 y≈501, '사용하기' (714,542) 하나).
# 예전엔 미끼 창과 그리드가 같아 BAIT_* 를 같이 썼는데, 미끼 창이 바뀌어 갈라 뒀다(261216d). 값은 260925b 실측 그대로.
REGION_ROD_NAMES = Rg(640, 483, 640, 202)
ROD_USE_BTNS = [
    [Pt(714, 542), Pt(877, 542), Pt(1040, 542), Pt(1203, 542)],
    [Pt(714, 699), Pt(877, 699), Pt(1040, 699), Pt(1203, 699)],
]
ROD_COL_X = (715, 878, 1041, 1204)
ROD_NAME_ROW_Y = (503, 660)

# 카드 창 배치 묶음 — (이름 영역, 열 x, 행 y, '사용하기' 좌표). `_find_cards_by_pattern`·`_use_card` 가 받는다.
BAIT_CARDS = (REGION_BAIT_NAMES, BAIT_COL_X, BAIT_NAME_ROW_Y, BAIT_USE_BTNS)
ROD_CARDS = (REGION_ROD_NAMES, ROD_COL_X, ROD_NAME_ROW_Y, ROD_USE_BTNS)

# --- 접속 끊김 감지 ---
# ⚠️ **다른 해상도에서 실제로 찍어 보지 못한 유일한 영역이다(260925c).**
# 해상도마다 인터넷을 끊어 가며 띄울 수가 없어, 같은 엔진의 다른 시스템
# 다이얼로그('확인' 팝업 — 5해상도 실측 완료)와 같은 팝업 계열로 간주하고
# FHD 실측값을 그대로 둔다. 판정이 부분매칭('서버와')이라 조금 어긋나도
# 읽히긴 하지만, **접속 끊김을 못 잡는 증상이 보이면 여기부터 의심할 것.**
REGION_DISCONNECT = Rg(769, 386, 258, 40)   # '서버와 접속이 끊어졌습니다.'

GAME_KEYWORD = "tales runner"
WGC_WINDOW_NAME = "Tales Runner"
GAME_HWND = None

# --- 지원 해상도 ---
# 게임 '화면 설정'에서 고르는 **렌더 해상도**가 좌표 레이아웃을 정한다.
# key: 원격 프로토콜(V)·상태 문자열에 실려 나가는 값. 옛 "1080"/"1440"은
#      그대로 둔다 — 안드로이드 앱이 이 두 값을 알고 있어서다(바꾸면 앱도
#      같이 고쳐 다시 빌드해야 한다).
# force_capture: None이면 캡처 방식은 모니터를 보고 자동으로 정한다.
#      "1440"(늘린 FHD)만 WGC를 강제한다 — 옛 동작 그대로.
RES_PRESETS = [
    # key,          label,                    render_w, render_h, force_capture
    ("1080",      "1920 x 1080",              1920, 1080, None),
    ("1440",      "2560 x 1440 (늘린 FHD)",   1920, 1080, "wgc"),
    ("1760x990",  "1760 x 990",               1760,  990, None),
    ("1680x1050", "1680 x 1050",              1680, 1050, None),
    ("1280x1024", "1280 x 1024",              1280, 1024, None),
    ("1280x960",  "1280 x 960",               1280,  960, None),
    ("1024x768",  "1024 x 768",               1024,  768, None),
]
RES_BY_KEY = {p[0]: p for p in RES_PRESETS}
# 자동 감지가 후보로 삼는 **렌더** 해상도들(2560x1440은 게임의 렌더 해상도가
# 아니라 '늘린 FHD'라 여기 넣지 않는다 — 넣으면 늘린 FHD를 네이티브 QHD로
# 오인해 레이아웃이 통째로 어긋난다).
RENDER_CANDIDATES = [(1920, 1080), (1760, 990), (1680, 1050),
                     (1280, 1024), (1280, 960), (1024, 768)]

CURRENT_RESOLUTION = None    # RES_PRESETS의 key. None이면 미설정
CAPTURE_MODE = "wgc"         # "direct"(pyautogui 화면 캡처) | "wgc"(창 직접 캡처)

reader = None                # easyocr Reader (백그라운드 로드)


# ============================================================
# [4. 상태 문구 (엑셀 J8:K18 그대로)]
# ============================================================
STATUS_TEXT = {
    "loading":    "강태공이 낚시터에 들어오고 있습니다.",
    "idle":       "강태공이 낚시를 준비합니다.",
    "fishing":    "강태공이 낚시를 시작했습니다.",
    "collect":    "강태공이 월척을 낚았습니다.",
    "collect3":   "강태공이 3초 후에 낚싯대를 올리기 시작합니다.",
    "rod":        "강태공이 낚싯대를 재정비합니다.",
    "bait":       "강태공이 미끼를 바꿉니다.",
    "parsefail":  "강태공이 볼일을 보러 나갔습니다.",
    "ocrfail":    "강태공이 오던 중 교통사고를 당했습니다.",
    "nowindow":   "강태공이 낚싯대를 잃어버렸습니다.",
    "disconnect": "강태공이 물에 빠졌습니다.",
    "noresp":     "강태공이 의식을 잃었습니다.",
    # 엑셀에 없는 추가분 — 원격 스크린샷을 기다리는 동안 표시(제어 PC 전용)
    "shot":       "강태공이 사진을 찍고 있습니다.",
    # 261217a — '미끼 교체' 버튼으로 미끼 창을 읽는 동안(로컬)·목록을 기다리는 동안(제어 PC)
    "baitscan":   "강태공이 미끼 상자를 살펴봅니다.",
}

# 미끼 목록 읽기 실패 사유(원격 'L,fail,사유'와 같은 낱말) -> 안내 문구
BAIT_FAIL_TEXT = {
    "off": "'미끼 자동교체'가 꺼져 있습니다",
    "busy": "이미 미끼 창을 읽는 중입니다",
    "notready": "OCR·해상도가 아직 준비되지 않았습니다",
    "nowindow": "게임 창을 찾지 못했습니다",
    "noopen": "미끼 창이 열리지 않았습니다",
    "aborted": "중지 요청으로 멈췄습니다",
    "error": "오류가 났습니다(로그 참고)",
}

# 원격 보고(,Z,F,*) -> 로그 문구/상태 변환표. {name}=제어 중인 PC 이름.
REPORT_TEXT = {
    ("s",):      "{name}의 낚시 루틴이 시작되었습니다.",
    ("g",):      "{name}의 살림망 회수가 완료되었습니다.",
    ("f",):      "{name}의 살림망 회수가 실패하였습니다.",
    ("rs",):     "{name}이(가) 낚싯대 교체를 시작합니다.",
    ("y", "r"):  "{name}의 낚싯대 교체가 성공하였습니다.",
    ("x", "r"):  "{name}의 낚싯대 교체가 실패하였습니다.",
    ("bs",):     "{name}이(가) 미끼 교체를 시작합니다.",
    ("y", "b"):  "{name}의 미끼 교체가 성공하였습니다.",
    ("x", "b"):  "{name}의 미끼 교체가 실패하였습니다.",
    ("x", "d"):  "{name}의 게임 연결이 끊겼습니다.",
}
REPORT_STATUS = {
    ("s",): "collect", ("g",): "fishing", ("f",): "fishing",
    ("rs",): "rod", ("y", "r"): "fishing", ("x", "r"): "fishing",
    ("bs",): "bait", ("y", "b"): "fishing", ("x", "b"): "fishing",
    ("x", "d"): "disconnect",
}

_status_cb = None   # GUI가 등록하는 콜백(스레드 안전 처리 포함)


def set_status(key):
    if _status_cb:
        _status_cb(key)


# ============================================================
# [5. WGC 백그라운드 캡처 (낚시.py 이식)]
# ============================================================
class GameCapture:
    """WGC로 게임 창을 연속 캡처, 최신 프레임 보관. get_frame_render()가 축소본 반환.

    261218a: 마지막 프레임이 **언제** 왔는지 남긴다(frame_age). WGC 는 새 그림이 안 오면(창 최소화 등) 마지막 그림을
    그대로 두므로, 그것만 보면 몇 시간 전 화면을 지금 화면으로 읽는다 — 감시 루프가 오래된 그림을 판독 실패로 본다.
    세션이 닫히면(게임 창이 다시 만들어짐 등) is_running 이 False 가 되어 _ensure_watch_capture 가 다시 켠다.
    콜백은 세션 번호(_gen)를 보고 지난 세션의 늦은 호출을 버린다."""

    def __init__(self, window_name):
        self.window_name = window_name
        self._latest = None
        self._t = None             # 마지막 프레임이 온 시각(monotonic)
        self._lock = threading.Lock()
        self._control = None
        self._running = False
        self._closed = False
        self._gen = 0

    def start(self):
        if self._running and not self._closed:
            return
        if self._running:          # 세션이 닫혔다 — 정리하고 새로
            self.stop()
        if not _WGC_AVAILABLE:
            raise RuntimeError("windows-capture 패키지가 없습니다.")
        cap = WindowsCapture(cursor_capture=False, draw_border=False,
                             window_name=self.window_name)
        self._gen += 1
        gen = self._gen

        @cap.event
        def on_frame_arrived(frame, capture_control):
            bgr = cv2.cvtColor(frame.frame_buffer, cv2.COLOR_BGRA2BGR)
            with self._lock:
                if gen == self._gen:
                    self._latest = bgr
                    self._t = time.monotonic()

        @cap.event
        def on_closed():
            if gen == self._gen:
                self._closed = True

        self._closed = False
        self._control = cap.start_free_threaded()
        self._running = True

    def stop(self):
        self._gen += 1
        if self._control is not None:
            try:
                self._control.stop()
            except Exception:
                pass
        self._control = None
        self._running = False
        self._closed = False
        with self._lock:
            self._latest = None
            self._t = None

    @property
    def is_running(self):
        return self._running and not self._closed

    def frame_age(self):
        """마지막 프레임이 온 지 몇 초인가. 아직 한 장도 안 왔으면 None."""
        with self._lock:
            t = self._t
        return None if t is None else time.monotonic() - t

    def wait_ready(self, timeout=5.0):
        start = time.time()
        while time.time() - start < timeout:
            with self._lock:
                if self._latest is not None:
                    return True
            abort_sleep(0.1)
        return False

    def get_frame_render(self):
        """게임 **렌더 해상도**로 맞춘 프레임(BGR). 없으면 None.

        260925c 전에는 무조건 1920x1080으로 줄였다. 4:3·5:4·16:10 해상도에서는
        그 축소가 화면을 찌그러뜨려(예: 1280x1024 -> 1920x1080) 좌표가 통째로
        어긋난다. FHD·늘린 QHD에서는 결과가 예전과 같다(렌더가 1920x1080)."""
        with self._lock:
            raw = self._latest
        if raw is None:
            return None
        rw, rh = render_size()
        if raw.shape[1] == rw and raw.shape[0] == rh:
            return raw
        return cv2.resize(raw, (rw, rh), interpolation=cv2.INTER_AREA)

    def get_frame_raw(self):
        """축소하지 않은 원본 프레임(BGR). **작은 글자를 OCR할 때 쓴다** —
        1080p로 줄인 뒤 자르면 그만큼 정보를 버리고 시작하는 셈이라, 숫자처럼
        작은 글자는 원본에서 잘라 확대하는 편이 훨씬 잘 읽힌다."""
        with self._lock:
            return self._latest


game_capture = None
# 261218a: 감시 캡처의 마지막 그림이 이보다 오래되면(새 그림이 안 온다 — 창 최소화 등) 그 사이클은 판독 실패로 본다.
# 게임은 화면이 보이는 동안 계속 그려 그림이 끊임없이 온다(초당 수십 장). 2026-12-17 밤에 살림망을 86분 동안 246/420 으로만
# 읽으며(실제는 280 까지 찼다) 그 그림의 '낚시 시작'을 보고 재개 클릭을 1,280번 되풀이한 일이 있었다 — 오래된 그림으로 보인다.
WGC_STALE_SEC = 15.0


# ============================================================
# [6. 창 탐색 / 해상도 감지 / 좌표 변환 / 입력 (낚시.py 이식)]
# ============================================================
def _pick_game_hwnd(keyword=GAME_KEYWORD):
    """진짜 렌더링 창 선택(숨은 중복 창 제외, 최소화 아닌 창 우선)."""
    wins = []

    def cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            if keyword.lower() not in win32gui.GetWindowText(hwnd).lower():
                return
            ico = bool(win32gui.IsIconic(hwnd))
            cl, ct, cr, cbm = win32gui.GetClientRect(hwnd)
            wins.append((hwnd, ico, cr - cl, cbm - ct))
        except Exception:
            pass

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        return None
    if not wins:
        return None
    shown = [w for w in wins if not w[1]]
    pool = shown if shown else wins
    return max(pool, key=lambda x: x[2] * x[3])[0]


def _monitor_dpi(hmon):
    """모니터의 DPI(96=100%). 못 얻으면 96."""
    try:
        dpi_x = ctypes.c_uint()
        dpi_y = ctypes.c_uint()
        ctypes.windll.shcore.GetDpiForMonitor(
            int(hmon), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
        return int(dpi_x.value) or 96
    except Exception:
        return 96


def _estimate_render_resolution(cw, ch, dpi_scale):
    """클라이언트 크기 + 모니터 배율로 **게임 렌더 해상도**를 추정.
    ((w, h), 근거문자열) 또는 (None, 사유).

    **왜 배율로 나눠 보는가(중요):** 게임은 DPI-unaware라 고배율 모니터에서
    창이 OS에 의해 통째로 확대된다. 우리 프로세스는 Per-Monitor v2라
    `GetClientRect`가 **물리 픽셀**을 주므로, 1024x768로 렌더하는 게임이
    150% 모니터에서는 1536x1152로 잡힌다. 그래서 배율로 나눈 값도 후보에
    넣는다 — 이게 '작은 해상도 + 고배율' 조합을 살리는 핵심이다.
    배율이 1이 아니면 **배율 해석을 먼저** 본다(위 가상화가 기본 동작이라).

    크기로 못 맞추면 **화면비**로 고른다(전체화면에서 늘어난 경우).
    늘린 QHD(2560x1440)가 여기로 떨어져 1920x1080으로 잡히는 것이 노림수다."""
    if not cw or not ch:
        return None, "창 크기를 읽지 못했습니다"
    ks = ([(dpi_scale, 0), (1.0, 1)] if abs(dpi_scale - 1.0) > 0.01
          else [(1.0, 0)])
    best = None
    for rw, rh in RENDER_CANDIDATES:
        for k, rank in ks:
            err = abs(cw - rw * k) + abs(ch - rh * k)
            cand = (err, rank, -(rw * rh), rw, rh, k)
            if best is None or cand < best:
                best = cand
    err, _rank, _a, rw, rh, k = best
    if err <= max(6.0, 0.012 * (cw + ch)):
        note = f"창 {cw}x{ch} = {rw}x{rh} x{k:.2f}"
        return (rw, rh), note

    ar = cw / float(ch)
    group = [p for p in RENDER_CANDIDATES if abs(p[0] / float(p[1]) - ar) < 0.02]
    if group:
        rw, rh = min(group, key=lambda p: abs(p[0] - cw))
        return (rw, rh), f"창 {cw}x{ch} 화면비 {ar:.3f} -> {rw}x{rh}(늘림 추정)"
    return None, f"창 {cw}x{ch}(화면비 {ar:.3f})에 맞는 해상도가 없습니다"


def _monitor_env(keyword=GAME_KEYWORD):
    """게임 창이 놓인 모니터 정보 + 캡처 방식.
    (hwnd, mw, mh, is_primary, dpi, native_fhd, capture) 또는 None.

    **캡처 방식은 모니터로만 정한다** — 주 모니터 1920x1080 100%면 화면을
    pyautogui로 바로 찍어도 되고(옛 '1080p'), 그 밖이면 WGC로 창을 직접 잡는다
    (옛 '1440p'). 창 클라이언트 크기는 DPI 가상화 때문에 튀므로 여기 근거로
    쓰지 않는다(본문 [해상도 자동 감지] 절)."""
    hwnd = _pick_game_hwnd(keyword)
    if hwnd is None:
        return None
    try:
        hmon = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        mi = win32api.GetMonitorInfo(hmon)
        ml, mt, mr, mb = mi['Monitor']
        mw, mh = mr - ml, mb - mt
        is_primary = bool(mi['Flags'] & win32con.MONITORINFOF_PRIMARY)
        dpi = _monitor_dpi(hmon)
    except Exception:
        return None
    native_fhd = (is_primary and mw == 1920 and mh == 1080 and dpi == 96)
    capture = "direct" if native_fhd else ("wgc" if _WGC_AVAILABLE else "direct")
    return hwnd, mw, mh, is_primary, dpi, native_fhd, capture


def detect_capture_mode(keyword=GAME_KEYWORD):
    """캡처 방식만 감지("direct"|"wgc"). 창을 못 찾으면 None.
    해상도를 **수동으로** 고를 때도 이것만은 자동으로 맞춰 주기 위함이다 —
    사용자가 고르는 것은 게임 렌더 해상도이지 캡처 방식이 아니다."""
    env = _monitor_env(keyword)
    return env[6] if env else None


def detect_resolution(keyword=GAME_KEYWORD):
    """게임 창을 보고 (res_key, capture_mode, 설명) 추정. 실패하면 None.

    **두 가지를 따로 정한다(260925c — 예전엔 하나로 뭉쳐 있었다):**
      · `res_key`      = 게임 **렌더 해상도**. 좌표 레이아웃을 정한다.
                         창 크기와 모니터 배율로 추정한다.
      · `capture_mode` = 화면을 어떻게 읽을지. 예전 '1080p/1440p'가 실제로는
                         이것이었다. **모니터**로만 정한다 — 주 모니터
                         1920x1080 100%면 pyautogui로 화면을 바로 찍어도
                         되고(=옛 1080p), 그 밖이면 WGC로 창을 직접 잡는다.

    모니터 기반 판정을 유지하는 이유는 본문 [해상도 자동 감지] 절 그대로다 —
    창 클라이언트 크기는 DPI 가상화 때문에 튀므로 캡처 방식의 근거로 못 쓴다.
    (렌더 해상도 추정에는 쓰되, 배율 해석을 같이 넣어 그 흔들림을 흡수한다.)"""
    env = _monitor_env(keyword)
    if env is None:
        return None
    hwnd, mw, mh, is_primary, dpi, native_fhd, capture = env

    geo = _client_geometry_of(hwnd)
    cw, ch = (geo[2], geo[3]) if geo else (0, 0)
    size, note = _estimate_render_resolution(cw, ch, dpi / 96.0)
    if size is None:
        # 창 크기를 못 믿을 상황(최소화 등) — 모니터만으로 옛 판정을 따른다.
        key = "1080" if native_fhd else "1440"
        note = f"{note}; 모니터 기준 폴백"
    elif size == (1920, 1080):
        # FHD 렌더는 '그대로'와 '늘린 QHD' 둘 다 가능하다. 캡처 방식으로 가른다
        # (라벨·원격 프로토콜을 옛 두 값 그대로 유지하기 위함).
        key = "1080" if capture == "direct" else "1440"
    else:
        key = f"{size[0]}x{size[1]}"
        if key not in RES_BY_KEY:
            key = "1080"
    loc = "주 모니터" if is_primary else "보조 모니터"
    desc = f"{loc} {mw}x{mh} @{dpi * 100 // 96}% / {note}"
    return key, capture, desc


def _client_geometry_of(hwnd):
    """hwnd의 클라이언트 영역 (화면 원점x, 원점y, 폭, 높이). 못 얻으면 None.
    창이 죽었으면 GetClientRect가 예외를, 최소화 상태면 0x0을 주므로 둘 다
    None으로 떨어진다(호출부가 다른 창을 다시 찾을 수 있게)."""
    if not hwnd:
        return None
    try:
        cl, ct, cr, cb = win32gui.GetClientRect(hwnd)
        cw, ch = cr - cl, cb - ct
        if cw <= 0 or ch <= 0:
            return None
        ox, oy = win32gui.ClientToScreen(hwnd, (0, 0))
    except Exception:
        return None
    return int(ox), int(oy), int(cw), int(ch)


def _client_geometry():
    """게임 창 클라이언트 영역 (원점x, 원점y, 폭, 높이). 실패 시 None.

    **좌표 변환·화면 자르기의 유일한 근거이며 FHD/QHD 공통이다(260828a).**
    예전에는 1080p 모드에서 이 값을 아예 보지 않고 FHD 좌표를 화면 좌표로
    그대로 썼는데, 그건 '게임 클라이언트 영역이 화면 (0,0)에 1920x1080으로 딱
    붙어 있다'는 전제였다. 창이 조금이라도 움직이면 그 전제만 깨지므로 **판독은
    멀쩡한데 클릭만 어긋나는** 상태가 된다(실제 증상): 감시 모드 판독은 FHD에서도
    WGC로 창을 직접 잡아 창 기준이라 수량을 잘 읽는데, 클릭은 화면 절대좌표라
    엉뚱한 곳을 눌러 루틴이 진행되지 않았다. QHD가 창이 움직여도 정확했던 이유가
    바로 이 변환을 쓰고 있었기 때문이니, 두 모드가 같은 길을 쓰게 한다.

    창 선택은 반드시 '보이는 창 중 클라이언트가 가장 큰 것'(`_pick_game_hwnd`)
    이다 — 게임은 같은 제목의 **숨은 창**(1920x1080, (0,0))을 하나 더 만들고,
    그 창을 잡으면 변환이 무력화된다. 평소에는 `bring_game_to_front`가 그렇게
    골라 둔 `GAME_HWND`를 그대로 쓰고, 그것이 죽었거나 최소화됐을 때만 다시
    찾는다(매 클릭마다 EnumWindows를 돌지 않게)."""
    return (_client_geometry_of(GAME_HWND)
            or _client_geometry_of(_pick_game_hwnd()))


_last_client_geo = None


def _note_client_geometry(geo):
    """게임 창 클라이언트 영역이 바뀌면 그때 한 줄만 남긴다(진단용).
    창이 움직였다는 사실과, 좌표 변환이 그걸 따라가고 있다는 사실을 로그에서
    확인하려는 것 — 클릭마다 찍으면 로그가 그것만으로 가득 찬다."""
    global _last_client_geo
    if geo == _last_client_geo:
        return
    _last_client_geo = geo
    ox, oy, cw, ch = geo
    print(f"[좌표] 게임 창 클라이언트 ({ox},{oy}) {cw}x{ch} 기준으로 변환합니다.")


def render_size():
    """현재 설정된 게임 **렌더 해상도** (w, h). 미설정이면 FHD로 본다."""
    p = RES_BY_KEY.get(CURRENT_RESOLUTION)
    return (p[2], p[3]) if p else (1920, 1080)


def ui_scale(rw=None, rh=None):
    """게임 HUD의 UI 배율. 1280x960보다 작은 화면에서만 1 미만이 된다
    (실측: 1024x768 = 0.8, 나머지 지원 해상도는 전부 1.0 — 260925a).
    **800x600처럼 더 작은 해상도를 추가하면 반드시 다시 실측할 것** —
    관측 6개로는 W/1280·H/960 중 무엇이 지배하는지 가릴 수 없었다."""
    if rw is None or rh is None:
        rw, rh = render_size()
    return min(1.0, rw / 1280.0, rh / 960.0)


def layout_point(fx, fy, anchor="popup"):
    """FHD 기준 좌표 -> **렌더 해상도** 기준 좌표 (1단계).

    FHD 렌더면 항등이라 260828a까지 검증된 좌표·동작이 글자 그대로 보존된다.
    (늘린 QHD도 렌더는 FHD라 여기서는 아무 일도 하지 않는다.)"""
    rw, rh = render_size()
    if anchor == "hud":
        s = ui_scale(rw, rh)
        return (rw / 2.0 + (fx - 960.0) * s, rh - (1080.0 - fy) * s)
    return (rw / 2.0 + (fx - 960.0), rh / 2.0 + (fy - 540.0))


def layout_region(region, anchor=None):
    """FHD 기준 (x,y,w,h) -> 렌더 해상도 기준 (x,y,w,h). 크기는 HUD만 배율이 붙는다
    (팝업은 어느 해상도에서도 절대 픽셀 크기가 같다 — 260925a/b 실측)."""
    if anchor is None:
        anchor = anchor_of(region)
    x, y, w, h = region[0], region[1], region[2], region[3]
    rx, ry = layout_point(x, y, anchor)
    if anchor == "hud":
        s = ui_scale()
        return (rx, ry, w * s, h * s)
    return (rx, ry, float(w), float(h))


def _region_to_client(region):
    """FHD 기준 (x,y,w,h)를 실제 화면 기준 (x,y,w,h)로. 창을 못 찾으면 None.
    to_screen과 같은 2단 변환이라 클릭 자리와 자르는 자리가 항상 함께 움직인다."""
    geo = _client_geometry()
    if geo is None:
        return None
    ox, oy, cw, ch = geo
    rw, rh = render_size()
    rx, ry, rgw, rgh = layout_region(region)
    sx, sy = cw / float(rw), ch / float(rh)
    return (int(ox + rx * sx), int(oy + ry * sy),
            max(1, int(round(rgw * sx))), max(1, int(round(rgh * sy))))


def _crop_frame(frame, region):
    """캡처 원본 프레임에서 FHD 기준 region에 해당하는 조각을 잘라 낸다(BGR).
    프레임 크기가 렌더 해상도와 달라도(늘린 QHD 등) 비율로 환산한다."""
    if frame is None or not frame.size:
        return None
    rw, rh = render_size()
    fh, fw = frame.shape[:2]
    rx, ry, rgw, rgh = layout_region(region)
    sx, sy = fw / float(rw), fh / float(rh)
    x0, x1 = int(round(rx * sx)), int(round((rx + rgw) * sx))
    y0, y1 = int(round(ry * sy)), int(round((ry + rgh) * sy))
    crop = frame[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    return crop if crop.size else None


def _grab_full_client_rgb():
    """게임 창 클라이언트 전체를 화면에서 찍어 RGB로. 실패 시 None."""
    geo = _client_geometry()
    if geo is None:
        return None
    ox, oy, cw, ch = geo
    try:
        return np.array(pyautogui.screenshot(region=(ox, oy, cw, ch)))
    except Exception:
        return None


def grab_region_rgb(region):
    """FHD 좌표 region의 화면 조각을 RGB numpy로. 실패 시 None.

    direct 모드는 화면을 직접 찍는데(pyautogui), **찍을 자리도 창을 따라가야
    한다(260828a)** — 예전엔 FHD 좌표를 화면 좌표로 그대로 써서 창이 움직이면
    엉뚱한 자리를 잘랐다(퀴즈 인식·성공 판정이 조용히 실패하는 원인). 클릭과
    같은 변환을 쓰므로 창이 (0,0)에 1920x1080으로 있으면 예전과 완전히 같은
    영역이 나온다. 창을 못 찾으면 예전 동작(화면 절대좌표)으로 폴백.

    wgc 모드는 **원본 프레임에서 바로 자른다(260925c)** — 예전엔 1920x1080으로
    줄인 뒤 잘랐는데, 4:3·5:4·16:10 해상도에서는 그 축소가 화면을 찌그러뜨려
    좌표가 통째로 어긋난다. 감시 모드(`_watch_grab_region`)가 260815c부터
    쓰던 방식과 같아졌고, 덤으로 QHD에서 글자가 더 선명해진다.

    잘라낸 크기는 환산된 그대로 둔다(FHD 크기로 되돌리지 않는다) —
    호출부(윤곽선 매칭·OCR·잉크 폭)는 전부 크롭 실제 크기로 정규화한다."""
    if CAPTURE_MODE == "direct":
        box = _region_to_client(region)
        if box is None:
            rx, ry, rgw, rgh = layout_region(region)
            box = (int(rx), int(ry), max(1, int(rgw)), max(1, int(rgh)))
        try:
            return np.array(pyautogui.screenshot(region=box))
        except Exception:
            return None
    frame = game_capture.get_frame_raw() if game_capture else None
    crop = _crop_frame(frame, region)
    if crop is None:
        return None
    return cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)


def to_screen(coords):
    """FHD(1920x1080) 기준 좌표 -> 실제 화면 좌표. **모든 모드 공통 경로**.

    2단이다(260925c):
      ① 레이아웃  FHD -> 게임 렌더 해상도 (`layout_point`, 앵커 계열별 공식)
      ② 스트레치  렌더 해상도 -> 화면 (창 클라이언트 크기로 비례 환산)
    렌더가 FHD면 ①이 항등이라 260828a의 공식과 결과가 완전히 같다.

    260828a 전까지 1080p 모드는 ②마저 건너뛰고 FHD 좌표를 그대로 화면
    좌표로 썼다(= 창이 화면 (0,0)에 1920x1080으로 있다는 전제). 그래서 창이
    조금 움직이면 그만큼 전부 어긋난 자리를 눌러 루틴이 진행되지 않았다.

    `GetWindowRect`가 아니라 `GetClientRect`+`ClientToScreen`을 쓰는 이유는
    3px 테두리 오차를 없애기 위함(검증 기록 참고). top이 음수(창이 화면 위로
    삐져나감)여도 공식은 그대로 성립한다."""
    fx, fy = coords[0], coords[1]
    rx, ry = layout_point(fx, fy, anchor_of(coords))
    geo = _client_geometry()
    if geo is None:
        print("[경고] 게임 창을 찾지 못해 좌표 보정을 건너뜁니다.")
        return int(rx), int(ry)
    _note_client_geometry(geo)
    ox, oy, cw, ch = geo
    rw, rh = render_size()
    return int(ox + rx / float(rw) * cw), int(oy + ry / float(rh) * ch)


# --- 즉시 중지 (중지 요청이 오면 진행 중인 루틴을 그 자리에서 버린다) ---
class RoutineAborted(BaseException):
    """중지 요청으로 루틴을 도중에 버렸다는 신호.

    루틴을 부르는 쪽(워커 스레드·즉시 회수 스레드 등)에서 잡아 조용히 끝낸다.
    **Exception이 아니라 BaseException을 상속하는 이유(중요):** 루틴 곳곳에
    OCR·win32 호출을 감싼 `except Exception`이 있어서, 평범한 예외로 만들면
    그 블록들이 중단 신호를 삼켜 버린다(그 자리에서 '계속 진행'이 된다).
    KeyboardInterrupt와 같은 이유로 계열을 달리한다."""


_abort_event = threading.Event()


def request_abort():
    """진행 중인 루틴을 즉시 중단시킨다(중지 버튼·원격 P·종료가 호출)."""
    _abort_event.set()


def clear_abort():
    """새로 시작하기 전에 중단 요청을 푼다. 안 풀면 새 루틴이 바로 끊긴다."""
    _abort_event.clear()


def check_abort():
    """루틴 중간중간의 확인 지점. 중지 요청이 있으면 그 자리에서 빠져나간다."""
    if _abort_event.is_set():
        raise RoutineAborted()


def abort_sleep(sec):
    """루틴 안에서 쓰는 time.sleep 대체. 중지 요청이 오면 **기다리지 않고**
    즉시 RoutineAborted로 빠져나온다. 클릭·키 입력·OCR 재시도의 대기가 전부
    이 함수를 거치므로, 중지 지연은 길어야 OCR 한 번(1초 미만)이다.

    ※ 채팅 재연결 백오프처럼 낚시와 무관한 대기에는 쓰지 않는다."""
    if _abort_event.wait(sec):
        raise RoutineAborted()


# --- 게임 조작 잠금 (261217a) ---
# '미끼 교체' 버튼의 미끼 창 읽기는 감시 워커와 **따로 도는 스레드**다(낚시를 끊지 않고 누를 수 있어야 한다 — 사용자).
# 그 사이 워커가 회수·교체·재개 클릭을 넣으면 서로의 창을 닫거나 엉뚱한 칸을 누른다. 그래서 게임에 클릭·키를
# 넣는 루틴은 이 잠금을 잡고 돈다 — 한쪽이 끝나야 다른 쪽이 시작한다. RLock 인 이유: 낚싯대 교체가 회수 루틴을
# 부르는 것처럼 잠금을 잡은 루틴이 또 잠금 루틴을 부른다. **메인(tkinter) 스레드에서는 잡지 말 것**(창이 언다).
_game_lock = threading.RLock()


def _game_locked(fn):
    def wrapper(*args, **kwargs):
        with _game_lock:
            return fn(*args, **kwargs)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@_game_locked
def reset_to_base_state():
    """'시작'을 누를 때 화면을 기본 상태로 되돌린다.

    중지는 이제 루틴 도중(퀴즈 창·리스트 창이 열린 채)에도 걸리므로, 다시
    시작할 때 그 잔재를 이어받으면 안 된다. 종류를 알 수 없는 창들을 ESC 3번으로
    무조건 정리하는 것은 교체 루틴 진입·_resume_fishing과 같은 패턴이다.
    낚시 취소/시작 버튼은 **누르지 않는다** — 상태를 모르는 채 그 좌표를 누르면
    오히려 낚시가 새로 시작돼 버린다(run_fishing_routine의 함정과 같음)."""
    print("[시작] 이전 화면을 정리하고 기본 상태에서 시작합니다.")
    if not bring_game_to_front(GAME_KEYWORD):
        print("[경고] 게임 창을 찾지 못해 화면 정리를 건너뜁니다.")
        return
    press_esc(delay=0.5)
    press_esc(delay=0.5)
    press_esc(delay=0.5)


_input_guard_until = 0.0     # 이 시각까지 들어오는 입력은 '매크로 자신의 것'


def _mark_own_input(sec=0.15):
    """매크로가 지금 입력을 보낸다는 표시. 암막('취침 모드')이 자기 클릭·키로
    풀리지 않게 하는 **보조** 안전장치다.

    주 방어선은 저수준 훅의 INJECTED 플래그다(260909b 실측: `mouse_event`
    ±3px 이동 10건·`keybd_event` 6건 전부 플래그가 붙었고 해제되지 않았다).
    이 시간 창은 `SetCursorPos`처럼 플래그를 신뢰할 수 없는 경로를 위한 보조다.

    **0.15초로 짧게 잡는 이유(중요):** 훅은 입력을 주입하는 그 순간 동기로
    불리므로 창이 길 필요가 없다. 반대로 길게 잡으면 루틴이 도는 동안
    (클릭이 0.5초 간격이라) 창이 거의 항상 열려 있어, **사용자가 급히 키를
    눌러도 암막이 안 풀리는** 상태가 된다 — 해제 수단이 사실상 사라진다."""
    global _input_guard_until
    _input_guard_until = max(_input_guard_until, time.time() + sec)


def _own_input_recently():
    return time.time() < _input_guard_until


# ============================================================
# [6-1. 가상 마우스 — HIDMaestro 가상 USB(HID) 마우스로 끌어서 누른다 (261216f)]
# ============================================================
# 살림망 회수 루틴(run_fishing_routine) 안의 클릭만 이 길로 간다(사용자 2026-12-16 — "이 새로운 마우스 로직은
# 살림망 회수에만 사용한다"). 미끼·낚싯대 교체·낚시 재개 등 나머지 클릭과 키(Enter·ESC)는 예전 그대로.
# 장치: HIDMaestro(UMDF2 사용자 모드 드라이버 — 커널 드라이버·재부팅 없음)가 만든 가상 HID 마우스. Windows·게임에는
#   진짜 USB 마우스로 보인다(Raw Input 에 그 장치로, INJECTED 표시 없음). 도우미 HmMouse.exe(C#, 설치 폴더 helper\)를
#   처음 쓸 때 띄우고 stdin/stdout 으로 명령한다(m dx dy · d · u — 줄마다 ok). 이 프로세스가 끝나면 stdin 이 닫혀
#   도우미가 장치를 지우고 스스로 끝난다. 로컬 TCP 는 쓰지 않는다(다른 프로그램이 붙어 하드웨어 입력을 낼 수 있다).
# 움직임(261216b 와 같다): 8ms 마다 상대 이동 보고 하나, 굽은 3차 베지어 경로, 최소 저크 속도, 피츠 시간(0.12~0.8초 ±15%),
#   커서를 매번 읽어 오차의 35% 를 보탬(포인터 가속 대응), 끝 몇 px 은 작은 보고로. 누르기 직전 위치를 두 번 읽어 목표 ±1px,
#   맨 앞 창·커서 아래 창이 게임일 때만 누른다(이 입력은 진짜 장치 입력이라 UAC 창 위도 누를 수 있으므로). 뗌은 반드시 보낸다.
# 실게임 검증(2026-12-16 19:47~19:50, 서버 PC, 261216e 회수 루틴 + 이 움직임): 3회 모두 SUCCESS, 클릭 18개가 Raw Input 상
#   전부 HIDMaestro 장치의 눌림 1·뗌 1, 목표 픽셀 그대로, SendInput 마우스 입력 0건(apps\domiman\AGENTS.md 1-1절).
# ★쓸 수 있을 때만 쓴다★ — 도우미가 없거나(DOMIMAN_HELPER 없음·파일 없음) 안 뜨거나, 설정 virtual_mouse=false 면 예전
#   소프트웨어 클릭. 가상 클릭 한 번이 실패하면(사람이 마우스를 잡음·자리 어긋남·맨 앞 창이 게임 아님 등) 그 클릭만 예전
#   방식으로. 눌림이 나간 뒤의 실패(뗌이 안 나감)는 다시 누르지 않고 소프트웨어 뗌만. 장치 쪽 실패가 3번 거듭되면 이번 실행 동안 끈다.

VMOUSE_PROFILE = "logitech-usb-optical-mouse"     # HIDMaestro 내장 프로필(046D:C077 — 평범한 3버튼 마우스)
VMOUSE_READY_TIMEOUT = 30.0                       # 도우미가 장치를 만들고 'ready' 를 낼 때까지(처음엔 드라이버 설치 포함)
VMOUSE_REPLY_TIMEOUT = 3.0                        # 명령 하나의 답(보통 1~2ms)


class _VmStop(BaseException):
    """가상 클릭을 그만둔 이유(누르기 전). **BaseException 계열**이다 — RoutineAborted 와 같은 까닭으로,
    루틴 곳곳의 `except Exception` 이 삼키지 못하게. click_real 안에서 잡아 예전 방식으로 넘어간다."""


class _VmDevice(_VmStop):
    """장치 쪽 실패(보고가 장치로 안 나감·커서가 안 따라옴). 거듭되면 이번 실행 동안 가상 마우스를 끈다."""


class _VmStuck(_VmDevice):
    """눌림은 나갔는데 뗌이 안 나갔다 — 다시 누르지 말고 뗌만 보내야 한다."""


class _VmPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# domiman 의 ctypes.windll.user32 와 따로 연다(인자형 설정이 서로 번지지 않게)
_vm_u32 = ctypes.WinDLL("user32", use_last_error=True)
_vm_u32.GetCursorPos.argtypes = [ctypes.POINTER(_VmPoint)]
_vm_u32.GetCursorPos.restype = ctypes.c_int
_vm_u32.OpenInputDesktop.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
_vm_u32.OpenInputDesktop.restype = ctypes.c_void_p
_vm_u32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
                                              ctypes.POINTER(ctypes.c_uint32)]
_vm_u32.GetUserObjectInformationW.restype = ctypes.c_int
_vm_u32.CloseDesktop.argtypes = [ctypes.c_void_p]
_vm_u32.CloseDesktop.restype = ctypes.c_int
_vm_u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_vm_u32.GetAsyncKeyState.restype = ctypes.c_short
_vm_u32.GetForegroundWindow.argtypes = []
_vm_u32.GetForegroundWindow.restype = ctypes.c_void_p
_vm_u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
_vm_u32.GetWindowThreadProcessId.restype = ctypes.c_uint32
_vm_u32.WindowFromPoint.argtypes = [_VmPoint]
_vm_u32.WindowFromPoint.restype = ctypes.c_void_p
_vm_u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_vm_u32.GetAncestor.restype = ctypes.c_void_p
_vm_u32.IsWindow.argtypes = [ctypes.c_void_p]
_vm_u32.IsWindow.restype = ctypes.c_int


def _vm_cursor():
    p = _VmPoint()
    if not _vm_u32.GetCursorPos(ctypes.byref(p)):
        # 실패를 (0,0) 으로 읽으면 커서를 구석까지 끌고 가 누른다(검토 지적) — 반드시 멈춘다
        raise _VmStop(f"커서 위치를 못 읽음(오류 {ctypes.get_last_error()}) — 잠금 화면·UAC 등")
    return p.x, p.y


def _vm_desktop_ok():
    """입력 데스크톱이 기본 바탕화면인가(잠금 화면·UAC·Ctrl+Alt+Del 이면 False — 이 입력은 거기에도 들어간다)."""
    h = _vm_u32.OpenInputDesktop(0, 0, 0x0001)          # DESKTOP_READOBJECTS
    if not h:
        return False
    try:
        buf = ctypes.create_unicode_buffer(128)
        need = ctypes.c_uint32(0)
        if not _vm_u32.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(need)):   # UOI_NAME
            return False
        return buf.value == "Default"
    finally:
        _vm_u32.CloseDesktop(h)


def _vm_pid(h):
    p = ctypes.c_uint32(0)
    if h:
        _vm_u32.GetWindowThreadProcessId(h, ctypes.byref(p))
    return p.value


def _vm_guard(pos):
    """누르기 직전: 맨 앞 창과 커서 아래 창이 게임 프로세스의 것인지."""
    hwnd = GAME_HWND
    if not hwnd or not _vm_u32.IsWindow(hwnd):
        raise _VmStop("게임 창을 모름")
    gp = _vm_pid(hwnd)
    if _vm_pid(_vm_u32.GetForegroundWindow()) != gp:
        raise _VmStop("맨 앞 창이 게임이 아님")
    at = _vm_u32.WindowFromPoint(_VmPoint(int(pos[0]), int(pos[1])))
    root = _vm_u32.GetAncestor(at, 2) if at else None      # GA_ROOT
    if _vm_pid(root or at) != gp:
        raise _VmStop(f"커서 아래 창이 게임이 아님 {tuple(pos)}")


class _VmBackend:
    """HmMouse.exe(HIDMaestro) 도우미를 띄워 stdin/stdout 으로 명령한다. 이 객체가 살아 있는 동안 가상 마우스도 있다.
    답은 읽기 전용 스레드가 큐에 넣고, 명령은 VMOUSE_REPLY_TIMEOUT 안에 답이 없으면 장치 실패(_VmDevice)로 본다
    — 도우미가 멈춰도 domiman 이 같이 멈추지 않게."""

    def __init__(self, exe, profile=VMOUSE_PROFILE):
        self.warnings = []
        self.replies = queue.Queue()
        self.dead = False
        self.lock = threading.Lock()
        try:
            self.err = open(os.path.join(LOG_DIR, "hmmouse.log"), "ab")     # 도우미의 진단 로그(stderr)
        except OSError:
            self.err = subprocess.DEVNULL
        self.p = subprocess.Popen([exe, "--stdio", "--profile", profile],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err,
                                  creationflags=0x08000000)                 # CREATE_NO_WINDOW
        threading.Thread(target=self._reader, daemon=True).start()
        try:
            first = self.replies.get(timeout=VMOUSE_READY_TIMEOUT)
        except queue.Empty:
            first = None
        if not first or not first.startswith("ready"):
            self.close()
            raise OSError(f"도우미가 장치를 만들지 못함({first or '응답 없음'}) — {os.path.join(LOG_DIR, 'hmmouse.log')}")
        self.info = first[5:].strip()

    def _reader(self):
        try:
            for raw in self.p.stdout:
                self.replies.put(raw.decode("utf-8", "replace").strip())
        except Exception:
            pass
        self.dead = True
        self.replies.put(None)

    def _cmd(self, line):
        with self.lock:
            if self.dead or self.p.poll() is not None:
                raise _VmDevice("가상 마우스 도우미가 꺼져 있음")
            try:
                self.p.stdin.write((line + "\n").encode("ascii"))
                self.p.stdin.flush()
            except OSError as e:
                raise _VmDevice(f"도우미에 명령을 못 보냄({e})")
            try:
                r = self.replies.get(timeout=VMOUSE_REPLY_TIMEOUT)
            except queue.Empty:
                # 답이 늦게 오면 다음 명령의 답과 뒤섞인다 — 도우미를 끝내고 이번 실행 동안 가상 마우스를 끈다.
                # (HIDMaestro README: 실행 중 다른 프로그램이 드라이버·장치를 지우면 SubmitMouse 가 끝없이 기다릴 수 있다)
                self.dead = True
                try:
                    self.p.kill()
                except Exception:
                    pass
                _vm_disable(f"도우미가 {VMOUSE_REPLY_TIMEOUT:.0f}초 동안 답하지 않음('{line}')")
                raise _VmDevice(f"도우미가 {VMOUSE_REPLY_TIMEOUT:.0f}초 동안 답하지 않음('{line}') — 도우미를 끝냄")
            if r is None:
                raise _VmDevice("가상 마우스 도우미가 끝났음")
            if not r.startswith("ok"):
                raise _VmDevice(f"도우미가 '{line}' 에 '{r}' 로 답함")
            return r

    def describe(self):
        return f"HIDMaestro 가상 마우스({self.info})"

    def mouse_rel(self, dx, dy):
        self._cmd(f"m {int(dx)} {int(dy)}")

    def mouse_button(self, state):
        cmd = {0x001: "d", 0x002: "u"}.get(state)
        if cmd is None:
            return False
        try:
            self._cmd(cmd)
            return True
        except _VmDevice:
            return False

    def close(self):
        """stdin 을 닫으면 도우미가 버튼을 떼고 장치를 지우고 끝난다."""
        try:
            if self.p.stdin:
                self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=3)
        except Exception:
            try:
                self.p.kill()
            except Exception:
                pass


def _vm_bezier(p0, p1, p2, p3, s):
    u = 1.0 - s
    a, b, c, d = u * u * u, 3 * u * u * s, 3 * u * s * s, s * s * s
    return (a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
            a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1])


def _vm_minjerk(u):
    return u * u * u * (10.0 - 15.0 * u + 6.0 * u * u)


def _vm_clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class _VmInput:
    """끌어서 옮기기·확인·누르기. 시험 도구 tools\\domiman-quiztest\\work\\vmouse.VInput 과 같은 알고리즘(2026-12-16 실게임 검증판)."""
    STEP = 0.008          # 보고 간격(125Hz — 보통 마우스의 보고 주기)
    MAX_PACKET = 127      # 보고 하나의 최대 이동. 한 틱에 보고는 하나뿐
    K_FB = 0.35           # 피드백 몫(감쇠)
    PRESS_TOL = 1         # 누를 때 허용 오차(px)
    TRACK_MIN, TRACK_FRAC = 60.0, 0.25    # 계획 경로에서 이만큼 벗어나면 멈춤
    JUMP_MIN, JUMP_MULT = 25.0, 3.0       # 우리 보고로 설명 안 되는 한 틱 이동이 이만큼이면 '사람이 잡음'
    SETTLE_WAIT = 0.024

    def __init__(self, backend, check=None):
        self.b = backend
        self.rng = random.Random()
        self.check = check
        self.gain = 1.0
        self.last_move = {}
        self._mv = None

    def _chk(self):
        if self.check is not None:
            self.check()

    def _packet(self, mx, my):
        m = max(abs(mx), abs(my))
        if m > self.MAX_PACKET:
            s = self.MAX_PACKET / m
            mx, my = int(mx * s), int(my * s)
        if not (mx or my):
            return 0, 0
        mv = self._mv
        if mv is not None:
            tot = mv["mickeys"] + abs(mx) + abs(my)
            if tot > mv["budget"]:
                raise _VmDevice(f"한 번 옮기는 데 미키 {tot} — 상한 {mv['budget']} 초과(커서가 안 따라옴)")
            mv["mickeys"] = tot
            mv["packets"] += 1
        self.b.mouse_rel(mx, my)
        return mx, my

    def _glide(self, p3, T, bend_scale=1.0, on_step=None):
        rng = self.rng
        c0 = _vm_cursor()
        dx, dy = p3[0] - c0[0], p3[1] - c0[1]
        D = math.hypot(dx, dy)
        if D < 1:
            return
        nx, ny = -dy / D, dx / D
        lim = min(0.15 * D, 80.0)
        bend = _vm_clamp(rng.gauss(0, 0.07 * D), -lim, lim) * bend_scale
        a1, a2 = rng.uniform(0.2, 0.35), rng.uniform(0.6, 0.8)
        b1, b2 = bend * rng.uniform(0.6, 1.2), bend * rng.uniform(0.3, 0.9)
        p0 = (float(c0[0]), float(c0[1]))
        p1 = (p0[0] + dx * a1 + nx * b1, p0[1] + dy * a1 + ny * b1)
        p2 = (p0[0] + dx * a2 + nx * b2, p0[1] + dy * a2 + ny * b2)
        track_lim = max(self.TRACK_MIN, self.TRACK_FRAC * D)
        t0 = time.perf_counter()
        prev_want, prev_pos = p0, c0
        sent = []                   # 지난 두 틱에 보낸 보고(오래된 것 먼저)
        reads = [c0]                # 지난 세 번 읽은 위치
        last_mag, carry = 0.0, (0.0, 0.0)
        while True:
            self._chk()
            u = min(1.0, (time.perf_counter() - t0) / T)
            want = _vm_bezier(p0, p1, p2, p3, _vm_minjerk(u))
            pos = _vm_cursor()
            reads = (reads + [pos])[-3:]
            g = self.gain
            if sent:                # ① 우리 보고로 설명되지 않는 이동 = 사람이 마우스를 잡았다
                m1 = sent[-1]
                ux = pos[0] - prev_pos[0] - g * m1[0]
                uy = pos[1] - prev_pos[1] - g * m1[1]
                big = g * max(math.hypot(*s) for s in sent)
                if math.hypot(ux, uy) > self.JUMP_MIN + self.JUMP_MULT * big:
                    raise _VmStop(f"커서가 보고와 상관없이 {math.hypot(ux, uy):.0f}px 움직임(사람이 마우스를 잡음)")
            if len(sent) == 2 and len(reads) == 3:      # ② 이득 배우기(최근 두 틱 합)
                sm = math.hypot(sent[0][0] + sent[1][0], sent[0][1] + sent[1][1])
                if sm >= 4:
                    r = math.hypot(reads[2][0] - reads[0][0], reads[2][1] - reads[0][1]) / sm
                    self.gain = g = _vm_clamp(0.6 * g + 0.4 * _vm_clamp(r, 0.25, 4.0), 0.3, 4.0)
            ex, ey = prev_want[0] - pos[0], prev_want[1] - pos[1]       # ③ 계획 경로에서 크게 벗어남
            if math.hypot(ex, ey) > track_lim:
                raise _VmDevice(f"계획 경로에서 {math.hypot(ex, ey):.0f}px 벗어남(막힘·안 따라옴)")
            fx = want[0] - prev_want[0] + self.K_FB * ex                 # ④ 증분 + 감쇠 피드백
            fy = want[1] - prev_want[1] + self.K_FB * ey
            mx, my = fx / g + carry[0], fy / g + carry[1]
            mag = math.hypot(mx, my)
            cap = 1.5 * last_mag + 2.0                                   # 크기 변화율 제한
            if mag > cap:
                mx, my = mx * cap / mag, my * cap / mag
            rx, ry = int(round(mx)), int(round(my))
            carry = (_vm_clamp(mx - rx, -0.5, 0.5), _vm_clamp(my - ry, -0.5, 0.5))
            rx, ry = self._packet(rx, ry)
            sent = (sent + [(rx, ry)])[-2:]
            last_mag = math.hypot(rx, ry)
            prev_pos, prev_want = pos, want
            if on_step:
                on_step()
            if u >= 1.0:
                return
            time.sleep(self.STEP * rng.uniform(0.85, 1.15))

    def _settle(self, tx, ty, on_step=None, max_iter=40):
        """끝 몇 px 을 작은 보고로. 보고마다 커서에 반영될 때까지 기다린다. 반환 = 남은 오차."""
        gs = min(self.gain, 1.0)
        sign, stepn = [0, 0], [8, 8]
        prev = _vm_cursor()
        for i in range(max_iter):
            self._chk()
            ex, ey = tx - prev[0], ty - prev[1]
            tol = 0 if i < 25 else 1
            if abs(ex) <= tol and abs(ey) <= tol:
                return ex, ey
            cmd = []
            for ax, e in enumerate((ex, ey)):
                if e == 0:
                    cmd.append(0)
                    continue
                a = abs(e)
                n = 1 if a <= 2 else int(_vm_clamp(round(0.7 * a / gs), 1, 8))
                s = 1 if e > 0 else -1
                if sign[ax] and s != sign[ax]:
                    n = max(1, min(n, stepn[ax] // 2))
                sign[ax], stepn[ax] = s, n
                cmd.append(s * n)
            mx, my = self._packet(cmd[0], cmd[1])
            if on_step:
                on_step()
            t_end = time.perf_counter() + self.SETTLE_WAIT
            time.sleep(self.STEP)
            cur = _vm_cursor()
            while cur == prev and time.perf_counter() < t_end:
                time.sleep(0.002)
                cur = _vm_cursor()
            jump = math.hypot(cur[0] - prev[0], cur[1] - prev[1])
            if jump > self.JUMP_MIN + 4.0 * max(1.0, gs) * math.hypot(mx, my):
                raise _VmStop(f"끝맞춤 중 커서가 {jump:.0f}px 튐(사람이 마우스를 잡음)")
            if cur != prev and max(abs(mx), abs(my)) >= 2:
                gs = _vm_clamp(0.5 * gs + 0.5 * _vm_clamp(jump / math.hypot(mx, my), 0.25, 4.0), 0.3, 4.0)
            prev = cur
        return tx - prev[0], ty - prev[1]

    def move_to(self, tx, ty, on_step=None):
        self._chk()
        if not _vm_desktop_ok():
            raise _VmStop("입력 데스크톱이 기본 바탕화면이 아님(잠금 화면·UAC 등)")
        rng = self.rng
        t_start = time.perf_counter()
        cx, cy = _vm_cursor()
        D = math.hypot(tx - cx, ty - cy)
        self._mv = mv = {"packets": 0, "mickeys": 0, "budget": int(8 * D + 400)}
        err = None
        try:
            if D >= 1:
                T = _vm_clamp(0.10 + 0.09 * math.log2(1 + D / 30.0), 0.12, 0.8) * rng.uniform(0.85, 1.15)
                if D > 250 and rng.random() < 0.2:          # 사람 손처럼 살짝 지나쳤다가 돌아온다
                    k = min(0.04 * D, 14.0) * rng.uniform(0.5, 1.0)
                    aim = (tx + (tx - cx) / D * k + rng.gauss(0, 1.5), ty + (ty - cy) / D * k + rng.gauss(0, 1.5))
                    self._glide(aim, T, on_step=on_step)
                    time.sleep(rng.uniform(0.03, 0.07))
                    self._glide((tx, ty), rng.uniform(0.10, 0.16), bend_scale=0.3, on_step=on_step)
                else:
                    self._glide((tx, ty), T, on_step=on_step)
            err = self._settle(tx, ty, on_step=on_step)
        finally:
            self._mv = None
            self.last_move = {"dist": round(D, 1), "sec": round(time.perf_counter() - t_start, 3), "err": err,
                              "packets": mv["packets"]}
        return err

    def _release(self, up):
        for _ in range(4):
            if self.b.mouse_button(up):
                return True
            time.sleep(0.01)
        return False

    def press(self, tx, ty, on_step=None, guard=None, on_press=None):
        pre = self.rng.uniform(0.04, 0.10)
        hold = self.rng.uniform(0.06, 0.12)
        p2 = None
        for attempt in (1, 2):
            self._chk()
            p1 = _vm_cursor()
            time.sleep(pre if attempt == 1 else 0.04)
            p2 = _vm_cursor()
            off = max(abs(p2[0] - tx), abs(p2[1] - ty))
            if p1 == p2 and off <= self.PRESS_TOL:
                break
            if attempt == 2 or off > 40:
                raise _VmStop(f"누르기 직전 커서가 목표에 없음(목표 {tx},{ty} / 읽음 {p1}→{p2})")
            self._mv = {"packets": 0, "mickeys": 0, "budget": 400}
            try:
                self._settle(tx, ty, on_step=on_step)
            finally:
                self._mv = None
        self._chk()
        if not _vm_desktop_ok():
            raise _VmStop("입력 데스크톱이 기본 바탕화면이 아님(잠금 화면·UAC 등)")
        if guard is not None:
            guard(p2)
        down_ok = None
        try:
            if on_press is not None:
                on_press()
            down_ok = self.b.mouse_button(0x001)          # 왼쪽 누름
            if not down_ok:
                raise _VmDevice("누름 보고가 장치로 안 나감")
            time.sleep(hold)
        finally:
            if on_press is not None:
                try:
                    on_press()
                except BaseException:
                    pass
            up_ok = self._release(0x002)                  # 왼쪽 뗌 — 무슨 일이 있어도
            if not up_ok and down_ok is not False:
                raise _VmStuck("뗌 보고가 장치로 안 나감(버튼이 눌린 채일 수 있음)")
        return {"pos": p2, "hold": round(hold, 3), "move": dict(self.last_move)}

    def release_if_stuck(self):
        """이전 실행이 강제로 끝나 왼쪽 버튼이 눌린 채 남았으면 뗀다(눌려 있을 때만)."""
        if _vm_u32.GetAsyncKeyState(0x01) & 0x8000:
            return "뗌" if self._release(0x002) else "실패"
        return None


_vm = None            # _VmInput 또는 None
_vm_state = None      # None = 아직 안 봄, "on", "off"
_vm_fails = 0
_vm_lock = threading.Lock()


def _vm_find_helper():
    """도우미 HmMouse.exe 위치: DOMIMAN_HELPER(boot.py 가 준다) → domiman.py 옆 helper\\HmMouse.exe(개발용)."""
    for p in (os.environ.get("DOMIMAN_HELPER"),
              os.path.join(os.path.dirname(os.path.abspath(__file__)), "helper", "HmMouse.exe")):
        if p and os.path.isfile(p):
            return p
    return None


def _vm_get():
    """가상 마우스(처음 한 번만 준비). 쓸 수 없으면 None — 그때는 예전 소프트웨어 클릭."""
    global _vm, _vm_state
    if _vm_state is None:
        _vm_state = "off"
        if load_config().get("virtual_mouse", True) is False:
            print("[가상 마우스] 설정(virtual_mouse=false)으로 꺼 둠 — 예전 소프트웨어 클릭을 씁니다")
            return None
        exe = _vm_find_helper()
        if exe is None:
            print("[가상 마우스] 도우미(HmMouse.exe)가 없어 예전 소프트웨어 클릭을 씁니다 — 새 설치 프로그램으로 설치하면 생긴다")
            return None
        try:
            be = _VmBackend(exe)
        except Exception as e:
            print(f"[가상 마우스] 쓸 수 없음({e}) — 예전 소프트웨어 클릭을 씁니다")
            return None
        _vm = _VmInput(be, check=check_abort)
        st = _vm.release_if_stuck()
        _vm_state = "on"
        print(f"[가상 마우스] {be.describe()} 로 클릭합니다(살림망 회수 루틴에서만)"
              + (f" (눌린 채였던 왼쪽 버튼: {st})" if st else ""))
        for w in be.warnings:
            print(f"[가상 마우스] 경고: {w}")
    return _vm if _vm_state == "on" else None


def _vm_disable(why):
    """이번 실행 동안 가상 마우스를 끈다(그 뒤 클릭은 예전 소프트웨어 클릭)."""
    global _vm_state
    if _vm_state != "off":
        _vm_state = "off"
        print(f"[가상 마우스] {why} — 이번 실행 동안 끄고 예전 소프트웨어 클릭으로 누릅니다")


def _vm_shutdown():
    """프로그램 종료 때 — 도우미를 닫아 가상 마우스를 지운다(안 불러도 프로세스가 끝나면 도우미가 스스로 끝난다)."""
    global _vm_state
    if _vm is not None:
        try:
            _vm.b.close()
        except Exception:
            pass
    _vm_state = "off"


def _vm_failed():
    global _vm_fails, _vm_state
    _vm_fails += 1
    if _vm_fails >= 3:
        _vm_state = "off"
        try:
            _vm.b.close()
        except Exception:
            pass
        print("[가상 마우스] 장치 쪽 실패가 거듭돼 이번 실행 동안 끕니다 — 예전 소프트웨어 클릭으로")


# 가상 마우스를 쓰는 구간 표시(261216d~) — run_fishing_routine 이 자기 스레드에서만 켠다(click_real 이 본다).
_vm_tls = threading.local()


def _vm_click(x, y):
    """가상 마우스로 화면 (x, y) 를 누른다. 반환: 누름 기록(dict) | None(예전 방식으로 눌러야 함).
    중지 요청(RoutineAborted)은 그대로 올려 보낸다."""
    global _vm_fails
    with _vm_lock:
        vi = _vm_get()
        if vi is None:
            return None
        try:
            vi.move_to(x, y, on_step=_mark_own_input)
            rec = vi.press(x, y, on_step=_mark_own_input, guard=_vm_guard,
                           on_press=lambda: _mark_own_input(0.3))
        except _VmStuck as e:
            print(f"[가상 마우스] {e} — 소프트웨어 뗌을 보냅니다")
            ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            _vm_failed()
            return {"pos": (x, y), "hold": 0, "move": dict(vi.last_move)}     # 눌림은 나갔다 — 다시 누르지 않는다
        except _VmDevice as e:
            print(f"[가상 마우스] {e} — 이번 클릭은 예전 방식으로")
            _vm_failed()
            return None
        except _VmStop as e:
            print(f"[가상 마우스] {e} — 이번 클릭은 예전 방식으로")
            return None
        except Exception as e:
            print(f"[가상 마우스] 오류 {e!r} — 이번 클릭은 예전 방식으로")
            return None
        _vm_fails = 0
        return rec


def click_real(coords, delay=0.5):
    """coords는 항상 FHD 좌표. to_screen이 실제 화면 좌표로 변환.
    클릭 후 대기(delay)는 **전 호출부 0.5초로 통일**되어 있다 — 호출부에서
    delay를 따로 넘기지 말고 이 기본값을 쓸 것(값 대장 참고).

    261216f: 살림망 회수 루틴(run_fishing_routine) 안에서는 HIDMaestro 가상 마우스(끌어서 이동 → 확인 → 누름,
    위 6-1절)로 누르고, 쓸 수 없거나 그 클릭이 실패하면 예전 소프트웨어 클릭(SetCursorPos + mouse_event).
    루틴 밖의 클릭은 늘 예전 소프트웨어 클릭."""
    check_abort()
    _mark_own_input()
    x, y = to_screen(coords)
    rec = _vm_click(x, y) if getattr(_vm_tls, "on", False) else None
    if rec is not None:
        m = rec["move"]
        print(f"[Click] FHD({int(coords[0])},{int(coords[1])}) -> SCR({x},{y}) "
              f"[가상 마우스 {m.get('dist', 0):.0f}px {m.get('sec', 0):.2f}s]")
        abort_sleep(delay)
        return
    ctypes.windll.user32.SetCursorPos(x, y)
    time.sleep(0.1)
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.1)
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    print(f"[Click] FHD({int(coords[0])},{int(coords[1])}) -> SCR({x},{y})")
    # 누름/뗌 사이(0.1초)는 중단하지 않는다 — 버튼을 누른 채로 남을 수 있다.
    abort_sleep(delay)


def press_key(vk, delay=0.5, label=""):
    """키를 게임에 전송(클릭과 동일한 ctypes 채널) 후 delay초 대기."""
    check_abort()
    _mark_own_input()
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.05)        # 누름/뗌 사이 — 여기서 끊으면 키가 눌린 채 남는다
    ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    if label:
        print(f"[Key] {label}")
    abort_sleep(delay)


def press_esc(delay=0.5):
    """ESC 전송. 간격은 **0.5초로 통일**(260909a) — click_real·press_key의
    기본값과 같다. 호출부에서 delay를 따로 넘기지 말고 이 기본값을 쓸 것."""
    press_key(VK_ESCAPE, delay, "ESC")


def _force_foreground(hwnd, timeout=2.0):
    """창을 확실히 포그라운드로(AttachThreadInput + ALT 트릭). 이미 앞이면 무조작."""
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            abort_sleep(0.3)     # BaseException이라 아래 except Exception이 못 삼킨다
    except Exception:
        pass
    try:
        if win32gui.GetForegroundWindow() == hwnd:
            return True
    except Exception:
        pass

    cur = win32api.GetCurrentThreadId()
    fg_thread = tgt_thread = 0
    try:
        fg = win32gui.GetForegroundWindow()
        if fg:
            fg_thread = win32process.GetWindowThreadProcessId(fg)[0]
    except Exception:
        pass
    try:
        tgt_thread = win32process.GetWindowThreadProcessId(hwnd)[0]
    except Exception:
        pass

    attached = []
    for t in {fg_thread, tgt_thread}:
        if t and t != cur:
            try:
                win32process.AttachThreadInput(cur, t, True)
                attached.append(t)
            except Exception:
                pass
    try:
        try:
            _mark_own_input()        # ALT 주입도 매크로 자신의 입력이다
            ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
            ctypes.windll.user32.keybd_event(0x12, 0, 0x0002, 0)
        except Exception:
            pass
        try:
            win32gui.BringWindowToTop(hwnd)
        except Exception:
            pass
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
    finally:
        for t in attached:
            try:
                win32process.AttachThreadInput(cur, t, False)
            except Exception:
                pass

    end = time.time() + timeout
    while time.time() < end:
        try:
            if win32gui.GetForegroundWindow() == hwnd:
                return True
        except Exception:
            pass
        abort_sleep(0.1)
    return False


def bring_game_to_front(keyword=GAME_KEYWORD):
    global GAME_HWND
    candidates = []

    def callback(hwnd, extra):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            if keyword.lower() not in win32gui.GetWindowText(hwnd).lower():
                return
            cl, ct, cr, cbm = win32gui.GetClientRect(hwnd)
            candidates.append((hwnd, (cr - cl) * (cbm - ct)))
        except Exception:
            pass

    try:
        win32gui.EnumWindows(callback, None)
    except Exception as e:
        print(f"[경고] 창 목록 열거 실패: {e}")
        return False
    if not candidates:
        print(f"\n[경고] '{keyword}'(이)가 포함된 (보이는) 창을 찾을 수 없습니다.")
        return False

    candidates.sort(key=lambda c: c[1], reverse=True)
    target_hwnd = candidates[0][0]
    GAME_HWND = target_hwnd
    try:
        real_title = win32gui.GetWindowText(target_hwnd)
        print(f"\n[시스템] '{real_title}' 창을 찾았습니다! 화면 앞으로 불러옵니다.")
    except Exception:
        print("\n[시스템] 대상 창을 찾았습니다. 화면 앞으로 불러옵니다.")

    for _ in range(3):
        if _force_foreground(target_hwnd):
            abort_sleep(0.5)
            return True
        abort_sleep(0.4)
    print("[경고] 포커스 전환 실패 → 창 전환 없이 루틴 계속")
    return True


# ============================================================
# [7. 윤곽선 매칭 퀴즈 풀이 (낚시.py 이식)]
# ============================================================
def get_normalized_fish_mask(region):
    rgb = grab_region_rgb(region)
    if rgb is None:
        return None
    img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    h, w = img.shape[:2]
    if h == 0 or w == 0:
        return None
    margin_x = int(w * 0.15)
    margin_y = int(h * 0.15)
    img = img[margin_y:h - margin_y, margin_x:w - margin_x]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    largest = max(contours, key=cv2.contourArea)
    mask = np.zeros_like(binary)
    cv2.drawContours(mask, [largest], -1, 255, cv2.FILLED)
    x, y, bw, bh = cv2.boundingRect(largest)
    return cv2.resize(mask[y:y + bh, x:x + bw], (64, 64), interpolation=cv2.INTER_AREA)


def solve_quiz_step(region_q, answer_slots, side_label=""):
    print(f"  [{side_label}] 실루엣 분석 중... (윤곽선 매칭)")
    try:
        q_mask = get_normalized_fish_mask(region_q)
        if q_mask is None:
            print("    [실패] 실루엣 마스크 추출 실패")
            return False
        best_center, best_index, best_diff = None, -1, float('inf')
        for slot in answer_slots:
            ans_mask = get_normalized_fish_mask(slot["region"])
            if ans_mask is None:
                continue
            diff = np.mean(cv2.absdiff(q_mask, ans_mask))
            if diff < best_diff:
                best_diff, best_center, best_index = diff, slot["center"], slot["index"]
        if best_center and best_diff < 80.0:
            print(f"    매칭 답안: {best_index}번 칸 (유사도 오차: {best_diff:.1f})")
            click_real(best_center)
            return True
        elif best_center:
            print(f"    [경고] 오차가 높음 ({best_diff:.1f}), 그래도 최선: {best_index}번 칸")
            click_real(best_center)
            return True
        print("    [실패] 매칭 답안을 찾지 못함")
        return False
    except Exception:
        print(f"    [에러] {time.strftime('%Y-%m-%d %H:%M:%S')}")
        traceback.print_exc()
        return False


def get_answer_slot_regions(grid_region, rows=4, cols=3):
    gx, gy, gw, gh = grid_region
    anchor = anchor_of(grid_region)     # 보기 칸은 그리드와 같은 계열(팝업)
    cell_w, cell_h = gw / cols, gh / rows
    slots = []
    for r in range(rows):
        for c in range(cols):
            index = r * cols + c + 1
            if index > 10:
                break
            sx, sy = int(gx + c * cell_w), int(gy + r * cell_h)
            slots.append({
                "region": Rg(sx, sy, int(cell_w), int(cell_h), anchor),
                "center": Pt(int(sx + cell_w / 2), int(sy + cell_h / 2), anchor),
                "index": index,
            })
    return slots


def verify_fishing_success():
    start = time.time()
    while time.time() - start < 3.0:
        try:
            img_rgb = grab_region_rgb(REGION_VERIFY_TEXT)
            if img_rgb is None:
                abort_sleep(0.3)
                continue
            results = reader.readtext(img_rgb, detail=0)
            detected_text = " ".join(results)
            print(f" -> [OCR 판독 결과] : '{detected_text}'")
            if '림망' in detected_text.replace(" ", ""):
                return True
        except Exception:
            print(f" -> [OCR 에러] {time.strftime('%Y-%m-%d %H:%M:%S')}")
            traceback.print_exc()
        abort_sleep(0.3)
    return False


# ============================================================
# [8. 감시 모드 OCR 헬퍼 (낚시.py 이식)]
# ============================================================
def _ensure_watch_capture():
    """감시용 WGC 캡처 보장(FHD/QHD 공통 — 가림·포커스에 강함)."""
    global game_capture
    if not _WGC_AVAILABLE:
        return False
    if game_capture is None:
        game_capture = GameCapture(WGC_WINDOW_NAME)
    if not game_capture.is_running:
        try:
            game_capture.start()
            game_capture.wait_ready(timeout=5.0)
        except Exception:
            print("[경고] 감시용 WGC 캡처 시작 실패")
            traceback.print_exc()
            return False
    return True


def _stop_watch_capture():
    """감시용 WGC 캡처 정지. 회수 루틴(run_fishing_routine)은 1440p면 필요한
    캡처를 스스로 켰다가 끄므로, 넘기기 전에 소유권을 놓아준다."""
    if game_capture is not None and game_capture.is_running:
        game_capture.stop()


def _watch_grab_region(region):
    """FHD(1920x1080) 기준 영역을 잘라 RGB로 돌려준다.

    **원본 프레임에서 자른다(중요):** 예전에는 1080p로 축소한 프레임을 잘랐는데,
    QHD 화면이면 2560→1920으로 뭉갠 뒤 130x36짜리 숫자를 읽는 셈이라 정보를
    버리고 시작한다. 좌표만 원본 배율로 환산해 자르면 화면이 더 클수록 오히려
    더 선명한 글자를 얻는다(FHD면 배율 1이라 예전과 같다).

    260925c부터 환산은 `_crop_frame`이 한다 — `grab_region_rgb`의 WGC 경로와
    **같은 함수**라 두 길이 영원히 같은 자리를 자른다."""
    if game_capture is not None and game_capture.is_running:
        crop = _crop_frame(game_capture.get_frame_raw(), region)
        if crop is not None:
            return cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    return grab_region_rgb(region)


def capture_game_png():
    """게임 화면 전체를 1920x1080 PNG 바이트로. ((png, (w,h)), None) 또는 (None, 사유).

    감시 모드 읽기와 **같은 경로(WGC)** 를 쓴다 — 다른 창이 게임을 가려도, 포커스가
    없어도 찍히기 때문이다. WGC가 없으면 direct 모드에서만 pyautogui로 폴백한다
    (창 클라이언트 영역을 그대로 찍으므로 창 위치는 상관없다).

    **렌더 해상도로 고정하는 이유:** 매크로가 실제로 보는 그림과 같아 좌표
    어긋남을 눈으로 진단할 수 있고, 화면이 커도 전송량이 들쭉날쭉해지지 않는다
    (원본 QHD를 그대로 보내면 PNG가 2배 가까이 커진다). 260925c 전에는
    1920x1080 고정이었는데, 4:3·5:4 해상도에서는 그 그림이 찌그러져 있어
    진단용으로 쓸 수가 없었다."""
    rw, rh = render_size()
    frame = None
    if _ensure_watch_capture() and game_capture is not None:
        frame = game_capture.get_frame_render()
    if frame is None:
        if CAPTURE_MODE != "direct":
            return None, "게임 화면을 캡처하지 못했습니다(WGC 캡처 불가)."
        try:
            # 폴백도 창 기준으로 찍는다 — 창이 움직인 채로 화면 (0,0)을 찍으면
            # 진단용 사진이 밀려서 온다.
            rgb = _grab_full_client_rgb()
            if rgb is None:
                return None, "화면 캡처에 실패했습니다."
            frame = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            if frame.shape[:2] != (rh, rw):
                frame = cv2.resize(frame, (rw, rh), interpolation=cv2.INTER_AREA)
        except Exception as e:
            return None, f"화면 캡처에 실패했습니다({e})."
    try:
        ok, buf = cv2.imencode(".png", frame,
                               [int(cv2.IMWRITE_PNG_COMPRESSION), SHOT_PNG_LEVEL])
    except Exception as e:
        return None, f"PNG 변환에 실패했습니다({e})."
    if not ok:
        return None, "PNG 변환에 실패했습니다."
    h, w = frame.shape[:2]
    return (buf.tobytes(), (w, h)), None


OCR_NUM_SCALE = 3            # 숫자 영역 확대 배율(아래 실측 근거)


def _prep_number_ocr(img, scale=OCR_NUM_SCALE):
    """살림망 수량·획득 시간처럼 **작은 숫자**를 읽기 전 전처리: 3배 확대 + 흑백.

    실측(20260815121853.jpg의 세 영역을 1.0/0.8/0.6/0.5배로 흐리게 만들어
    10가지 전처리를 비교, 총 12케이스):
        x3+흑백 7 · x3+이진화 7 · 지금(그대로) 6 · x2 6 · 샤픈+x3 6 ·
        x3+CLAHE 6 · x3 5 · x4 4
    가장 나은 축에 속하면서 부작용이 없는 것으로 x3+흑백을 골랐다(이진화는
    배경이 밝은 화면에서 글자가 통째로 날아갈 위험이 있다).

    **숫자 화이트리스트(allowlist)는 쓰지 않는다 — 측정에서 오히려 나빴다**
    (같은 표본에서 9케이스 중 3→2로 감소: '414/480'을 '473480'으로 만드는 등
    슬래시를 잃고 숫자로 밀어붙이는 부작용). 논리적으로 좋아 보여도 실측이
    아니라고 하면 넣지 않는다.

    `scale=1`을 넘기면 **확대 없이 흑백만** 한다 — 확대가 오히려 글자를 뭉개는
    경우의 폴백 경로다(`_ocr_number_img` 주석의 실측표 참고)."""
    if img is None or not img.size:
        return img
    big = img if scale == 1 else cv2.resize(
        img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(cv2.cvtColor(big, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)


def _ocr_number_img(img, scale=1):
    r"""**이미 잘라 놓은** 크롭 하나를 읽어 공백 없는 문자열로 돌려준다.
    `scale`은 확대 배율(1=원본). 흑백 변환은 어느 배율에서도 한다.

    **왜 두 경로가 필요한가 (260822a 실측 — 전처리 4종을 표본 전부에 돌림):**
    획득 시간 16케이스(1·5·10·11·12·15·20·30·40·60·70초, QHD 원본 포함)와
    설치본 `ocr_dump/`에 '판독 실패'로 남아 있던 수량 크롭 13장.

        전처리        | 획득 시간 | 수량   | 혼자서 틀리는 것
        --------------+-----------+--------+-----------------------
        원본+컬러     |   15/16   | 12/13  | '11초' -> '1초'
        **원본+흑백** |   15/16   | 12/13  | '70초' -> '7초'
        x3+컬러       |   15/16   |  3/13  | '20초' -> '2초'
        **x3+흑백**   |   15/16   |  0/13  | '11초' -> '1초'

    **어느 하나도 혼자서는 안전하지 않다** — 전부 15/16이면서 서로 다른 곳에서
    깨진다. 그러니 "더 좋은 배율로 갈아치우기"는 답이 아니다. 대신 주 경로를
    x3+흑백(흐린 화면에 강함, 260815c)으로 두고, 결과가 수상하면 **같은 프레임을
    원본+흑백으로** 다시 읽는다. 이 조합이 두 경로의 실패를 서로 덮어
    **획득 시간 16/16 · 수량 12/13**이 된다(남은 1장은 게임 패널이 화면에 아예
    없던 프레임이라 사람도 못 읽는다).

    수량 쪽 x3 실패는 전부 같은 모양이다: **슬래시가 숫자 1로 바뀐다**
    (`244/470` -> `2441470`, `44/470` -> `441470`). 그러면 `(\d+)\D+(\d+)`가
    안 맞아 '판독 실패'가 된다. '수상한지'를 판정하는 방법은 값의 종류마다
    달라서 호출부가 정한다 — 수량은 위 정규식, 획득 시간은 글자 폭
    (`_span_agrees`)이다.

    **주 경로는 원본 배율(x1)이다 — 260822c에서 뒤집었다.** 260822a까지는 x3가
    주 경로였는데, x3가 유발한 실패가 셋이나 쌓였고 **세 번 모두 원본 배율은
    정확했다**:
        `'11초'`  -> x3 `'1초'`(확신도 0.99)   / 원본 `'11초'`
        `244/470` -> x3 `'2441470'`(슬래시→1) / 원본 `244/470`
        `112/570` -> x3 `'712/570'`(1→7 치환) / 원본 `112/570`(확신도 1.00)
    마지막 것이 실제로 `cur > mx`를 만들어 낚싯대 교체를 유발했다. x3를 고른
    260815c의 측정은 표본을 **인위적으로 0.5~0.6배로 흐리게 만들어** 비교한
    것이라, 실제 실패 모드(선명한 화면에서의 오인식)를 대변하지 못했다.
    x3는 흐린 화면용 **폴백**으로 남긴다."""
    if img is None or not img.size:
        return ""
    return " ".join(reader.readtext(_prep_number_ocr(img, scale),
                                   detail=0)).replace(" ", "")


def _ocr_region(region):
    """**한글 영역** OCR(팝업 문구·버튼 글자). 전처리 없이 원본 그대로 읽는다 —
    그쪽은 전부 부분매칭이라 이미 관대하고, 전처리를 바꿨을 때의 영향을
    측정하지 않았기 때문이다.

    숫자 영역은 이 함수를 쓰지 않는다: 배율 두 경로 + 자릿수 심판이 필요해
    `_read_tank_text`(수량) / `_read_gain_time`(획득 시간)이 직접 처리한다."""
    img = _watch_grab_region(region)
    if img is None:
        return ""
    return " ".join(reader.readtext(img, detail=0)).replace(" ", "")


# --- 자릿수 심판 (OCR을 믿지 않고 글자 폭을 직접 잰다) ---
INK_WHITE_MIN = 185         # 흰 글자만 남기는 밝기 임계
INK_WHITE_PIXELS_MIN = 30   # 이만큼도 안 밝으면 글자가 없는 것으로 본다
INK_DIGIT2_MIN = 26.0       # FHD 기준 잉크 폭이 이 이상이면 숫자가 두 자리 이상


def _ink_span_fhd(img, region_w):
    """크롭 안 '흰 글자'의 좌우 끝 거리를 **FHD(1920 폭) 기준 px**로. 없으면 None.

    게임 글꼴은 고정폭이라 이 폭이 자릿수를 그대로 알려준다. 실측(밝기 임계
    170~230을 훑어도 값이 흔들리지 않았다 — 230에서만 ±2):
        1초 21 · 5초 22  |  10·11·12·15초 29 · 20·30·60·70초 30~32
        (QHD 원본에서 정규화한 값도 30.1·32.0으로 같은 구간)
    **1자리 21~22 vs 2자리 29~32로 7px 이상 벌어져 완전히 분리된다.**
    그래서 경계는 그 중간(`INK_DIGIT2_MIN = 26`)에 둔다 — 양쪽으로 3px 이상
    여유가 있다. 화면 크기와 무관하도록 크롭 실제 폭으로 되돌려 잰다(QHD면
    크롭이 91px여도 FHD 72px 기준으로 환산)."""
    if img is None or not img.size:
        return None
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    ink = cv2.threshold(gray, INK_WHITE_MIN, 255, cv2.THRESH_BINARY)[1]
    if int(ink.sum() // 255) < INK_WHITE_PIXELS_MIN:
        return None
    cols = np.where(ink.sum(axis=0) > 0)[0]
    if not len(cols):
        return None
    return float(cols[-1] - cols[0] + 1) * region_w / img.shape[1]


def _span_digits(span):
    """잉크 폭 -> 화면에 있는 숫자의 자릿수. 1 또는 2(='둘 이상'), 모르면 None."""
    if span is None:
        return None
    return 2 if span >= INK_DIGIT2_MIN else 1


def _span_agrees(value, span):
    """판독값 value의 자릿수가 화면 글자 폭과 맞는가. 폭을 못 재면 판단을
    보류하고 True(수용) — 폭이 없다고 멀쩡한 판독을 버리면 진짜 만료를
    놓칠 수 있다. value가 None이면 애초에 맞을 것이 없으므로 False."""
    if value is None:
        return False
    want = _span_digits(span)
    if want is None:
        return True
    return (len(str(value)) >= 2) if want == 2 else (len(str(value)) == 1)


# --- 판독 실패 진단용 크롭 저장 ---
OCR_DUMP_DIR = os.path.join(LOG_DIR, "ocr_dump")
OCR_DUMP_MAX = 40            # 폴더가 무한정 커지지 않게 상한
_ocr_dump_count = 0


def _dump_ocr_crop(tag, region, text):
    """읽기에 실패했거나 수상한 값이 나온 **그 순간의 크롭**을 파일로 남긴다.
    화면을 볼 수 없는 상태에서 원인을 가리는 유일한 방법이다 — 영역이 어긋난
    것인지, 프레임이 튄 것인지, 정말 글자가 뭉개진 것인지는 그림을 봐야 안다."""
    global _ocr_dump_count
    if _ocr_dump_count >= OCR_DUMP_MAX:
        return
    try:
        img = _watch_grab_region(region)
        if img is None or not img.size:
            return
        os.makedirs(OCR_DUMP_DIR, exist_ok=True)
        name = f"{tag}_{time.strftime('%H%M%S')}_{_ocr_dump_count:02d}.png"
        path = os.path.join(OCR_DUMP_DIR, name)
        ok, buf = cv2.imencode(".png", cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
        if ok:
            buf.tofile(path)     # 한글 경로 대응(cv2.imwrite는 못 쓴다)
            _ocr_dump_count += 1
            print(f"    [진단] 판독 실패 크롭 저장: {path} (OCR='{text}')")
    except Exception:
        pass


# 마지막으로 파싱한 살림망 수량. (cur, mx)면 성공, None이면 직전 실패/미파싱.
# 원래 '실시간 수량확인'이 캐시로 읽었으나, 260728b에서 캐시 우선 분기를
# 없애며(항상 창을 불러 새로 읽음) 읽는 쪽이 사라졌다. 지금은 note_tank_qty가
# 여기에 기록하면서 방송까지 함께 처리한다.
_last_tank = None
_last_tank_ocr = ""   # 마지막으로 읽은 수량 OCR 원문(판독 실패 원인 추적용)
_last_tank_max = None # 마지막으로 받아들인 살림망 최대치(바뀌면 한 번 더 확인)


TANK_QTY_RE = r'(\d+)\D+(\d+)'      # 'cur/mx' — 구분자는 숫자가 아니어야 한다


def _tank_parse(txt):
    """'cur/mx' 꼴 문자열 -> (cur, mx) 또는 None.
    `mx > 0`만 본다 — 값 범위 가드가 아니라 구조적 무의미값 차단이다
    (max가 0이면 `cur >= mx-5`가 항상 참이라 회수가 무한 반복된다)."""
    m = re.search(TANK_QTY_RE, txt or "")
    if not m:
        return None
    cur, mx = int(m.group(1)), int(m.group(2))
    return (cur, mx) if mx > 0 else None


# --- 살림망 수량 전용 판독기 (261229b) — OCR 이 아니라 글자 그림 대조 ---
# 수량 'cur/max' 는 게임이 **항상 같은 비트맵 글꼴**로 그린다(FHD 에서 숫자 11행 x 5~9픽셀, 같은 숫자는 픽셀까지 같음).
# easyocr 의 실패는 화질이 아니라 이 글꼴의 '/' 를 1 로, 앞의 1 을 7 로 읽는 버릇이었다 — 배율을 바꿔도 못 고친다.
# 기준 그림 = 2026-12 FHD 스크린샷·덤프에서 떼어 낸 0~9, '/' (회색, 배경 0 · 글자 255, 14행, 왼쪽부터 폭이 _TQ_WIDTHS).
_TQ_CHARS = "0123456789/"
_TQ_WIDTHS = (8, 5, 7, 7, 9, 7, 8, 8, 7, 8, 6)
_TQ_PNG = "iVBORw0KGgoAAAANSUhEUgAAAFAAAAAOCAAAAACd/sT2AAACJElEQVQ4Ea3BraugRRTA4d9rsghjE4NOsJgcMGlYJhpHq8EjCFtPEevrV5+qIJ5thhUOBqMMbDGebjnIRRHLWIQVRd97wf/gPs/Bvar9AFrN4NJy00sklEZsygbaTkrlEsArL/790+807gStRnLpJZJbpx7UAKIzDE0HXPQExuIypQcyufTg0YNn/n36cC/utABc6A64cNlxEFVDRLWCTsbWMVq14hSg+zlBpiQE73/6zaPnH3xGA4r7FkkR8c3YQ8WhuxxtzRN2bkvXzKQtNcBGAXY2QGYPLje/vc7/ZA6n0JbGUoPtAqfWoy01sFFoSw04tUepxV3ARu9NkKllR/Dr43z12S+ecGtnO1X81LGXGmwX2NEPmWpgo9CWGnR3QSa0ZNg5bRSm4IPxhz/31+N3nn7yNdBdnKgwz5Ip9DMb3cWP7mpgo9CWGt2jQ2tIq2Q2bBR6cWrke9///Abc/PMyELVwqoW0sfTk4sKphaMtNbBRaEute3TudNcmGQzcFhcbrz35QeCrt95ddD8nOzpsF2rPtV3Yphwls1EyOm1penSgBXTX0oCBWyawKfnLm/DjC7KwUTc7OmwXLt3Vuo/FwZSMwVi0pZNIiDOtKHVzsVGqVw+pah8+vPnu7Zc+/5Ia84TVfGlVE/Ui1D2lwAF6ktOgnibcii0Nn8EtbVLr2chp8NEHx58ffwtjzABOJacxzkpIsk3h4N50HwsO7k0tAfwHU3oyjsYv1gIAAAAASUVORK5CYII="
_TQ_SCALE = 3                # 자리 맞춤 단위 = 1/3 픽셀(늘린 화면은 반 픽셀씩 어긋난다)
_TQ_ERR_MAX = 0.30           # 글자별 오차(차이 제곱합 / 기준 그림 제곱합) 상한
_TQ_GAP_MIN = 0.05           # 같은 자리의 2위 글자와 '이 값 + 자기 오차의 0.3배' 이상 벌어져야 한다(가장 닮은 5·6 이 0.10)
_tq_cache = None


def _tq_templates():
    """[(글자, 확대한 기준 그림(float32), 제곱합)] — 첫 호출 때 한 번 만든다."""
    global _tq_cache
    if _tq_cache is None:
        strip = cv2.imdecode(np.frombuffer(base64.b64decode(_TQ_PNG), np.uint8), cv2.IMREAD_GRAYSCALE)
        out, x = [], 0
        for ch, w in zip(_TQ_CHARS, _TQ_WIDTHS):
            g = strip[:, x:x + w].astype(np.float32) / 255.0
            x += w
            g = cv2.resize(g, None, fx=_TQ_SCALE, fy=_TQ_SCALE, interpolation=cv2.INTER_LINEAR)
            out.append((ch, g, float((g * g).sum())))
        _tq_cache = out
    return _tq_cache


def _tank_read_glyphs(img):
    """수량 크롭(RGB, REGION_TANK_QTY)을 글자 그림 대조로 읽는다. (cur, mx) 또는 None(확신 없음).

    왼쪽 끝에서 오른쪽 끝까지 글자를 빈틈·남는 획 없이 이어 붙이는 조합 중 오차가 가장 작은 것을 찾는다(동적 계획법).
    그래서 '/' 를 1 로 보거나 한 자리를 빠뜨리는 답은 획이 남거나 모자라 떨어진다. 글자마다 오차 상한과 2위와의
    차이를 함께 봐서 하나라도 애매하면 None — 틀린 값보다 값 없음이 안전하다."""
    if img is None or not img.size:
        return None
    S = _TQ_SCALE
    W, H = REGION_TANK_QTY[2], REGION_TANK_QTY[3]
    red = img[:, :, 0].astype(np.float32)         # 파란 판(R≈7) 위 흰 글자 — 빨강이 대비가 가장 크다
    ih, iw = red.shape
    mid = red[int(ih * .28):int(ih * .66), int(iw * .07):int(iw * .93)]
    if not mid.size:
        return None
    bg, top = float(np.median(mid)), float(np.percentile(mid, 99.5))
    if top - bg < 90:
        return None                               # 글자가 없다
    a = np.clip((red - bg) / (top - bg), 0, 1)
    a = cv2.resize(a, (W * S, H * S), interpolation=cv2.INTER_AREA if iw > W * S else cv2.INTER_LINEAR)
    y0, y1 = 7 * S, 27 * S                        # 글자는 y 10~23 — 창 위치에 따라 ±2~3픽셀
    band = a[y0:y1]
    tpl = _tq_templates()
    maps = [np.maximum(cv2.matchTemplate(band, g, cv2.TM_SQDIFF), 0) / e for _, g, e in tpl]
    # '/' 는 반드시 있고 위아래로 가장 길어 세로 자리를 정해 준다
    row = int(np.unravel_index(np.argmin(maps[-1]), maps[-1].shape)[0])
    best = None
    for r in range(max(0, row - 1), min(maps[0].shape[0], row + 2)):
        got = _tq_decode(band[r:r + 14 * S], [m[r] for m in maps], tpl)
        if got and (best is None or got[0] < best[0]):
            best = got
    if best is None or not best[2]:                # 가장 잘 맞는 줄이 애매하면 다른 줄로 넘어가지 않는다
        return None
    text = best[1]
    if not re.fullmatch(r"(0|[1-9]\d{0,3})/[1-9]\d{1,3}", text):
        return None
    cur, mx = text.split("/")
    return int(cur), int(mx)


def _tq_decode(ink, rows, tpl):
    """한 줄(세로 자리 고정)의 최소 오차 글자열. (총 오차, 글자열, 확신 여부) 또는 None."""
    S = _TQ_SCALE
    # 판의 테두리(양 끝 4픽셀)를 뺀 글자 범위
    cols = np.where(ink[2 * S:12 * S, 5 * S:-6 * S].max(axis=0) > 0.45)[0]
    if not len(cols):
        return None
    left, right = int(cols[0]) + 5 * S, int(cols[-1]) + 5 * S + 1
    if not 18 * S <= right - left <= 80 * S:
        return None
    lo, hi = max(0, left - 3 * S), min(ink.shape[1], right + 3 * S)
    INF = 1e9
    cost = np.full(hi + 1, INF)                   # cost[x] = 글자 조합이 x 에서 끝날 때의 최소 오차
    back = [None] * (hi + 1)
    for x in range(lo, hi + 1):
        for gi, (ch, g, _e) in enumerate(tpl):
            w = g.shape[1]
            s = x - w
            if s < lo or s >= len(rows[gi]):
                continue
            err = float(rows[gi][s])
            if err > _TQ_ERR_MAX:
                continue
            if abs(s - left) <= 2 * S:            # 첫 글자
                prev, pc = -1, 0.0
            else:                                 # 앞 글자의 끝은 여기서 -3~+2픽셀 안('1' 옆은 넓다)
                p0, p1 = max(lo, s - 3 * S), min(hi, s + 2 * S)
                if p1 >= x:
                    p1 = x - 1
                if p1 < p0:
                    continue
                prev = p0 + int(np.argmin(cost[p0:p1 + 1]))
                pc = float(cost[prev])
            if pc + err < cost[x]:
                cost[x], back[x] = pc + err, (prev, gi, s)
    e0, e1 = max(lo, right - 2 * S), hi
    end = e0 + int(np.argmin(cost[e0:e1 + 1]))
    if cost[end] >= INF:
        return None
    total, picks, x = float(cost[end]), [], end
    while x != -1:
        prev, gi, s = back[x]
        picks.append((gi, s))
        x = prev
    picks.reverse()
    sure = True
    covered = np.zeros(ink.shape[1], bool)
    for gi, s in picks:
        own, w = float(rows[gi][s]), tpl[gi][1].shape[1]
        covered[s:s + w] = True
        c = s + w / 2.0
        for gj, (_c, g2, _e) in enumerate(tpl):   # 같은 자리(가운데 ±1.5픽셀)의 다른 글자
            if gj == gi:
                continue
            a0 = max(0, int(round(c - g2.shape[1] / 2.0 - 1.5 * S)))
            seg = rows[gj][a0:a0 + 3 * S + 1]
            if len(seg) and float(seg.min()) - own < _TQ_GAP_MIN + 0.3 * own:
                sure = False
    if float((ink[2 * S:12 * S, left:right][:, ~covered[left:right]] ** 2).sum()) > 3.0 * S * S:
        sure = False                              # 어느 글자에도 안 들어간 획이 남았다
    return total, "".join(tpl[gi][0] for gi, _ in picks), sure


# --- 낚시 화면인가 (261229b) ---
# 낚시 패널의 고유한 파랑 세 가지(안쪽 판·바깥 판·테두리)가 차지하는 비율로 본다. 실측: 수량 칸 = 낚시 화면 ≥0.85 / 레이스·광장·
# 상점·로딩 등 328장 ≤0.26, 패널 전체 = ≥0.59 / ≤0.17. 문턱은 그 사이.
_PANEL_BLUES = ((7, 130, 221), (32, 149, 231), (57, 184, 255))      # RGB
REGION_FISH_PANEL = Rg(805, 894, 330, 120, "hud")


def _panel_blue_ratio(bgr):
    if bgr is None or not bgr.size:
        return 0.0
    px = bgr[:, :, ::-1].reshape(-1, 1, 3).astype(np.int16)
    near = (np.abs(px - np.array(_PANEL_BLUES, np.int16)[None]).max(axis=2) <= 22).any(axis=1)
    return float(near.mean())


def fishing_panel_visible():
    """게임이 **마지막으로 보여 준 화면**에 낚시 패널이 있는가. True / False(다른 콘텐츠) / None(모름).

    창이 최소화되면 WGC 가 새 그림을 안 주고 마지막 그림이 남는다 — 그래서 '낚시하다 최소화'는 True, '다른 콘텐츠를 하다
    최소화'는 False 로 자연히 갈린다. WGC 그림만 믿는다: 화면을 직접 찍은 그림은 게임을 가린 다른 창일 수 있다.
    화면 전체가 한 색(전환 중 암전 등)이면 판단하지 않는다."""
    if game_capture is None or not game_capture.is_running:
        return None
    frame = game_capture.get_frame_raw()
    if frame is None or not frame.size or float(frame[::16, ::16].std()) < 3.0:
        return None
    if _panel_blue_ratio(_crop_frame(frame, REGION_TANK_QTY)) >= 0.55:
        return True
    return _panel_blue_ratio(_crop_frame(frame, REGION_FISH_PANEL)) >= 0.38


def _read_tank_once():
    """**글자 그림 대조(_tank_read_glyphs)로 먼저 읽는다(261229b).** 거기서 확신이 없을 때만 아래의 OCR 합의로 간다
    (낚시 패널이 안 보이는 화면이면 OCR 도 하지 않는다 — 다른 콘텐츠의 글자를 수량으로 읽지 않게).

    OCR 폴백: 같은 프레임을 **서로 다른 배율로 읽어 값이 겹칠 때만** 받는다.
    (cur, mx) 또는 None. 판독 원문은 `_last_tank_ocr`에 남긴다.

    **왜 배율 합의인가 (260911a, 실측 — 프레임 재시도로는 절대 못 잡는다):**
    설치본 `ocr_dump/`에 쌓인 `tank_overflow_*` 8장이 **전부 같은 값
    `114/470`** 이었고 전부 `714/470`으로 읽혔다(1->7 치환). 수량이 114를
    지나는 사이클마다, 즉 **83분 간격으로 어김없이** 재현됐다 — 프레임이 튄
    것이 아니라 **그 글자 배열에 대한 결정적 오인식**이라 같은 전처리로 몇 번을
    다시 읽어도 같은 답이 나온다(기존 `retries=4` 다수결이 무력한 이유).

    그 8장을 전처리 12가지로 재보니 갈림이 선명했다:
        원본+컬러 **0/8** · 원본+흑백(당시 주 경로) **0/8**
        x2·x3·x4(흑백/컬러/이진 전부) **8/8**
    260822c의 `112/570`은 정반대로 x3가 틀리고 원본이 맞았다. 즉 **어느 한
    배율도 혼자서는 안전하지 않다** — 배율을 갈아치우는 것이 아니라 **서로
    다른 실패 모드를 가진 두 경로를 함께 읽고 일치할 때만 받는 것**이 답이다.

    순서: 원본 -> x3, 두 값이 같으면 채택(정상 경로, OCR 2회 0.28초).
    다르면 x2를 추가로 읽어 **2표 이상 모인 값**을 채택(0.40초). 아무 값도
    2표를 못 모으면 None(그 사이클은 버리고 다음에 다시 읽는다).

    **한 경로만으로 값을 내지 않는 것이 요점이다.** 판독 실패 크롭 80장에
    돌려 보면 원본 단독은 17장에서 값을 내지만 그 값들이 `44/330`·`4/1470`
    같은 오인식이고, 합의 방식은 그것들을 전부 거부한다(0/80). '틀린 값'보다
    '값 없음'이 안전하다 — 감시 루프는 직전 폴링 간격을 유지하고 다음 사이클에
    다시 읽으면 그만이다."""
    global _last_tank_ocr
    img = _watch_grab_region(REGION_TANK_QTY)
    v = _tank_read_glyphs(img)
    if v is not None:
        _last_tank_ocr = f"글자 대조 {v[0]}/{v[1]}"
        return v
    if fishing_panel_visible() is False:
        _last_tank_ocr = "(낚시 패널 없음)"
        return None
    t1 = _ocr_number_img(img, scale=1)
    _last_tank_ocr = t1
    v1 = _tank_parse(t1)
    t3 = _ocr_number_img(img, scale=OCR_NUM_SCALE)
    v3 = _tank_parse(t3)
    if v1 is not None and v1 == v3:
        return v1
    t2 = _ocr_number_img(img, scale=2)
    v2 = _tank_parse(t2)
    _last_tank_ocr = f"{t1} | x3='{t3}' | x2='{t2}'"
    for v in (v1, v3, v2):
        if v is not None and [v1, v3, v2].count(v) >= 2:
            return v
    return None


def read_tank_quantity(retries=4, delay=0.3):
    """살림망 수량 (current, max) 또는 None. 프레임 재시도 포함.

    **cur > mx인 초과 상태도 그대로 돌려준다(중요 — 260809c에서 고침):**
    최대 살림망이 더 작은 낚싯대로 바꾸면 이미 쌓인 물고기가 최대치를 넘은
    상태(예: 520/470)가 된다. 예전의 `0 <= cur <= mx` 가드는 이걸 OCR
    오인식으로 보고 버려서 None을 돌려줬는데, 그러면 감시 루프가 매 사이클
    '수량 파싱 실패'만 찍고 회수 조건 판정까지 가지 못했다. 게다가 초과
    상태에선 낚시 자체가 안 걸려 수량이 줄지도 않으므로 **스스로 빠져나올 수
    없는 영구 정체**가 된다(낚싯대 교체 직후 한순간이 아니라 계속 남는 상태라,
    교체 루틴 쪽에서만 열어주는 걸로는 부족했다).

    **값 범위로 오인식을 거르려는 가드는 두지 않는다(교훈):** 위 `cur <= mx`가
    바로 그런 가드였고, 예상 못 한 정상 값을 조용히 버려 이 버그를 만들었다.
    임의 상한(mx의 n배 따위)은 잡는 범위도 원리적이지 않다 — 앞자리가 빠진
    '52/470' 같은 더 흔한 오인식은 어차피 통과한다. 오인식은 아래 프레임
    재시도와 감시 루프의 매 사이클 재파싱으로 자연히 씻겨 나가므로 그쪽에
    맡긴다. `mx > 0`만 남기는데, 이건 오인식 휴리스틱이 아니라 구조적으로
    무의미한 값을 막는 것(max가 0이면 `cur >= mx-5`가 항상 참이라 회수가
    무한 반복된다)."""
    global _last_tank_ocr, _last_tank_max
    votes = []
    for i in range(retries):
        # 한 프레임을 읽는 일 자체가 **배율 합의**다(_read_tank_once).
        # 프레임을 여러 번 보는 아래 재시도는 '갱신 애니메이션·깜빡임'을
        # 건너뛰기 위한 것이지 오인식을 거르는 장치가 아니다 — 결정적 오인식은
        # 프레임을 아무리 바꿔도 똑같이 나오기 때문이다(260911a 참고).
        v = _read_tank_once()
        if v is not None:
            votes.append(v)
            # 최대치가 직전과 같으면 그대로 신뢰(가장 흔한 정상 경로)
            if _last_tank_max is not None and v[1] == _last_tank_max:
                return v
        elif fishing_panel_visible() is False and i >= 1:
            break                  # 낚시 화면이 아니다 — 두 번 봤으면 더 기다리지 않는다
        if i < retries - 1:
            abort_sleep(delay)

    if not votes:
        if fishing_panel_visible() is not False:      # 다른 콘텐츠 화면은 남길 것이 없다
            _dump_ocr_crop("tank_fail", REGION_TANK_QTY, _last_tank_ocr)
        return None

    # **최대치가 바뀌어 보이면 한 번 더 확인하고 받는다(260815c):**
    # 낚싯대를 갈면 최대치가 실제로 바뀌므로 값을 버리면 안 되지만, '417/480'이
    # '40/4'로 읽히는 식의 한 프레임 오인식도 최대치가 바뀐 것처럼 보인다.
    # 그래서 **버리지 않고 같은 값이 두 번 나오는지**만 본다 — 진짜 교체는
    # 계속 같은 값이 나오므로 통과하고, 한 번 튄 값은 걸러진다.
    best = max(set(votes), key=votes.count)
    if _last_tank_max is not None and best[1] != _last_tank_max \
            and votes.count(best) < 2:
        _dump_ocr_crop("tank_maxchange", REGION_TANK_QTY, _last_tank_ocr)
        print(f"    [수량 재확인] 최대치가 {_last_tank_max} → {best[1]} 로 바뀐 것처럼 "
              f"읽혔습니다(OCR='{_last_tank_ocr}'). 한 번 더 확인합니다.")
        abort_sleep(delay)
        # 재확인도 **같은 합의 경로**로 읽는다 — 여기만 다른 배율로 읽으면
        # 그 배율 고유의 오인식 때문에 멀쩡한 값을 버리게 된다.
        again = _read_tank_once()
        if again is None or again[1] != best[1]:
            return None            # 다음 사이클에 다시 읽는다
    _last_tank_max = best[1]
    return best


def note_tank_qty(qty):
    """살림망 수량을 **읽을 때마다** 한 곳으로 모은다((cur,mx) 또는 실패 None):
    최근값을 기록하고(_last_tank) 그대로 내 방으로 방송한다.

    방송이 260828a에 추가됐다. 예전에는 제어 측이 'N'을 물어볼 때만 수량이
    건너갔으므로 휴대폰·제어 PC는 **버튼을 누른 순간의 값**만 볼 수 있었다.
    감시 루프는 어차피 사이클마다(=최소 획득 시간마다) 수량을 읽으니, 읽은
    값을 그대로 흘려보내면 받는 쪽은 프로세스가 도는 동안 상시로 현재 수량을
    본다 — 요청 왕복이 없는 밀어내기라 폴링보다 싸고 즉시다.

    규격은 기존 N 응답과 같은 모양을 쓰되 **요청자 자리를 비운다**:
    `,Z,N,(cur),(mx)` / `,Z,N,fail`. 보고(`,Z,F,*`)와 같은 무명 방송이므로
    '누구 앞으로 온 응답인가'와 구분되고, 받는 쪽은 pending을 건드리지 않는다.

    발신은 `quiet=True`로 조용히 한다(사이클마다 '[발신]'을 찍으면 로그가
    그것만으로 가득 찬다). 서버는 메시지를 저장하지 않고 방에 뿌리기만 하므로
    사이클마다 보내도 쌓이는 것이 없고, 로그인 전이면 chat_send가 그대로
    무시한다.

    **PC는 보내는 것까지만 한다** — '항상 갱신되는 수량 표시'는 모바일 위젯의
    몫이다(사용자 확정). 그래서 이 방송을 받는 PC 쪽도 전용 표시 위젯을 두지
    않고, 상태가 바뀔 때만 로그 한 줄을 남긴다(_handle_remote_tank)."""
    global _last_tank
    _last_tank = qty
    chat_send(",Z,N," + (f"{qty[0]},{qty[1]}" if qty is not None else "fail"),
              quiet=True)


def _tank_needs_collect(qty):
    """(cur, mx)가 살림망 한계에 닿았는가. `cur + 5 >= mx`와 같은 식이다
    (가득차기 TANK_COLLECT_MARGIN칸 전부터 True, 최대치 초과 cur > mx도 포함).

    한 기준을 세 곳이 공유한다:
      1. 감시 루프의 회수 조건
      2. 낚싯대 교체 직후 재확인(_restart_or_collect_after_rod_swap)
      3. 실시간 수량확인(_tank_check_and_resume)의 재개 클릭 생략 판정
    낚싯대 교체 트리거(만료 확인 or `cur>mx`)는 이 함수를 쓰지 **않는다** —
    한때 이 조건 전체를 트리거로 썼다가 멀쩡한 낚싯대까지 갈아 끼워 뺐고,
    지금 남은 건 더 좁은 `cur > mx`(초과)뿐이다."""
    cur, mx = qty
    return cur >= mx - TANK_COLLECT_MARGIN


def _drop_overflow_misread(qty):
    """최대치 초과(cur > mx)로 읽혔는데 낚시가 **진행 중**이면 오인식이다 → None(판독 실패로 취급). 아니면 qty 그대로.

    초과 상태에선 낚시가 걸리지 않으므로 버튼은 '낚시 시작'이어야 한다(260822b 와 같은 논리). 260822b 는 이 판정으로 낚싯대
    교체만 막아, 초과가 회수 조건의 부분집합인 탓에 `110/470`→`710/470` 오인식마다 회수 루틴이 헛돌았다(2026-12-29 실제 로그,
    약 75분마다. 배율 셋이 모두 같은 값으로 틀려 _read_tank_once 의 합의로도 못 거른다).

    **값 범위 가드가 아니다:** 버튼이 '낚시 시작'이거나 못 읽었으면(None) 초과 값을 그대로 돌려줘 교체·회수가 예전처럼 돈다.
    버튼을 잘못 읽어 진짜 초과를 버려도 갇히지 않는다 — 판독 실패로 치므로 마지막 정상 판독 기준의 자동 회수(261216c)가 받는다.
    방송(note_tank_qty)·자동 회수 기준점(_est_base)보다 **먼저** 불러야 틀린 값이 그쪽으로 새지 않는다."""
    if qty is None or qty[0] <= qty[1] or is_fishing_active() is not True:
        return qty
    print(f"[{time.strftime('%H:%M:%S')}] 살림망이 최대치를 넘은 것처럼 읽혔지만({qty[0]}/{qty[1]}) 낚시가 진행 중입니다 — "
          f"오인식으로 보고 이 판독을 버립니다(교체·회수 안 함, OCR 원문='{_last_tank_ocr}').")
    _dump_ocr_crop("tank_overflow", REGION_TANK_QTY, _last_tank_ocr)
    return None


def _est_base(qty, minsec):
    """판독 실패 대비 자동 회수의 기준점(261216c): 지금 시각 + 그때의 (cur, mx) + 최소 획득 시간."""
    return {"t": time.monotonic(), "wall": time.time(),
            "cur": int(qty[0]), "mx": int(qty[1]), "minsec": minsec}


def _fmt_dur(sec):
    """초 → '2시간 2분 0초' 꼴."""
    sec = max(0, int(round(sec)))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h:
        return f"{h}시간 {m}분 {s}초"
    return f"{m}분 {s}초" if m else f"{s}초"


def _parse_gain_sec(txt):
    """'n초' 판독 문자열에서 초를 뽑는다. 값이 안 되면 None."""
    m = re.search(r'(\d+)', txt or "")
    if not m:
        return None
    sec = int(m.group(1))
    return sec if 0 < sec <= 600 else None


def _read_gain_time(region, retries=3, delay=0.2):
    """획득 시간 영역('n초')에서 초를 읽는다. 실패면 None.

    **먼저 읽힌 값을 그냥 쓰지 않고 여러 프레임의 다수결로 고른다(260815c):**
    '15초'가 한 프레임에서 '1초'로 튀는 사례가 있었는데, 첫 성공을 그대로
    쓰면 그 한 번에 낚싯대를 갈아 끼우게 된다. 같은 비용(재시도 횟수)으로
    가장 많이 나온 값을 고르는 편이 낫다.

    **그 위에 자릿수 심판을 얹었다(260822a — 오탐의 실제 원인):** easyocr은
    붙어 있는 같은 글자를 하나로 합쳐 '11초'를 **'1초'(확신도 0.99)** 로
    읽는다. 리포의 20260813001332.jpg(실제 11초/12초)에서 정적 이미지인데도
    100% 재현되며, **확신도로는 못 거른다**(오답 0.99 > 정답 0.47). 프레임 튐이
    아니므로 다시 읽어도 같은 답이 나와 `_confirm_rod_expiry`의 재판독마저
    통과해 버린다. 그래서 OCR 대신 **글자 폭을 직접 재서** 자릿수가 맞는지
    본다(`_ink_span_fhd`). 어긋나면 같은 프레임을 **다른 배율로** 한 번 더
    읽는다 — 이 오인식은 확대가 만드는 것이라 배율을 바꾸면 맞는다:
        '11초' -> 원본 '11초'(정답) / x3 '1초'(오답)
        '70초' -> 원본 '7초'(오답)  / x3 '70초'(정답)
    **양방향으로 깨지므로 어느 배율도 혼자서는 안전하지 않다** — 폭이 심판을
    봐야 두 경우가 다 맞는다(표본 16케이스 전부 정답, `_ocr_number_img` 참고).
    주 경로는 원본 배율이다(260822c에서 뒤집음 — 그쪽 주석의 실패 3건 참고).

    **동표면 값을 버린다:** 예전엔 `max(set(...), key=count)`가 1표씩 갈린
    경우(예: 1초와 15초가 각 1표)를 set 순서대로 임의로 골라, 튄 값 하나가
    낚싯대를 갈 수 있었다. 지금은 과반이 아니면 None을 돌려준다 — 획득 시간을
    못 읽으면 폴링 간격을 직전 값으로 유지하고 교체도 하지 않으므로, 조용히
    다음 사이클에 다시 읽는 것이 가장 안전하다."""
    votes = []
    for i in range(retries):
        img = _watch_grab_region(region)
        span = _ink_span_fhd(img, region[2])
        sec = _parse_gain_sec(_ocr_number_img(img, scale=1))
        if not _span_agrees(sec, span):
            alt = _parse_gain_sec(_ocr_number_img(img, scale=OCR_NUM_SCALE))
            sec = alt if _span_agrees(alt, span) else None
        if sec is not None:
            votes.append(sec)
        if i < retries - 1:
            abort_sleep(delay)
    if not votes:
        return None
    best = max(set(votes), key=votes.count)
    if votes.count(best) * 2 <= len(votes):
        return None            # 과반이 아니면 보류 (위 docstring 참고)
    return best


def read_min_gain_time(retries=3, delay=0.2):
    """최소 획득 시간(초) 또는 None. 폴링 간격 + 낚싯대 만료 신호로 쓴다."""
    return _read_gain_time(REGION_MIN_TIME, retries, delay)


def read_max_gain_time(retries=3, delay=0.2):
    """최대 획득 시간(초) 또는 None. **낚싯대 만료 교차 확인 전용**이라
    `minsec == 1`일 때만 읽는다(평시 사이클의 OCR 부담은 그대로).

    왜 필요한가(실측): easyocr이 **'11초'를 '1초'로 잘못 읽는다.** 리포의
    `20260813001332.jpg`(최소 11초 / 최대 12초인 정상 낚시 화면)에서 최소가
    '1초'로 읽혀 낚싯대 교체가 헛발동했다. **확신도로는 못 거른다** — 틀린
    '1초'가 0.57~0.95, 맞는 '11초'가 0.51~0.54로 오히려 뒤집힌다. 영역을
    넓혀도(잘림이 아니라 인식 오류라) 그대로이고, 확대 배율에 따라 답이
    오락가락한다(x2/x3는 '11초', x4는 '1초').

    대신 **낚싯대 기간이 만료되면 최소·최대가 둘 다 '1초'** 라는 성질을 쓴다.
    보유 표본 실측: `expire_20260719025713`은 최소 1초/최대 1초, 정상 화면은
    30/60·20/70·11/12로 **최대가 항상 더 크다.** 따라서 최대가 1이 아니면
    최소의 '1'은 오인식이다.

    영역 (1035,916,80,34)은 후보 3개를 위 표본 전부에 돌려 고른 것 —
    60초·1초·70초·12초를 모두 맞히면서 최저 확신도가 0.83으로 가장 높았다
    (다른 후보들은 특정 표본에서 0.39까지 떨어졌다)."""
    return _read_gain_time(REGION_MAX_TIME, retries, delay)


ROD_EXPIRY_CONFIRM_READS = 2     # '1초/1초'를 다시 읽어 확인하는 횟수


def _confirm_rod_expiry():
    """'최소·최대 획득 시간이 둘 다 1초'가 **진짜 만료인지** 확인한다.

    **낚싯대 교체 조건은 세 개의 AND다(260822a):**
        최소 = 1초  AND  최대 = 1초  AND  낚시 버튼 = '낚시 시작'(대기 중)

    세 번째가 핵심이다 — **낚싯대 기간이 만료되면 낚시가 멈추므로 버튼은
    반드시 '낚시 시작'이 된다.** 반대로 오인식은 대개 낚시가 **잘 돌고 있는**
    화면에서 나므로 버튼이 '낚시 취소'다. 보유 표본이 그대로 보여준다:

        expire_20260719025713 (진짜 만료 1초/1초) -> '낚시시작' 확신도 1.00  → 교체 O
        20260813001332        (실제 11초/12초)    -> '낚시취소' 확신도 0.99  → 교체 X
        20260815121853        (실제 15초/15초)    -> '낚시취소' 확신도 1.00  → 교체 X

    즉 **기록에 남은 헛교체 사고 두 건이 이 조건 하나로 다 막힌다.** 값을 읽는
    쪽을 아무리 조여도 완벽할 수 없으니, 원인이 다른 신호를 하나 더 요구해
    교차 확인하는 편이 훨씬 싸고 강하다.

    **`is_fishing_active()`가 None(판독 불가)이면 교체하지 않는다.** '모르겠다'를
    '대기 중'으로 취급하면 조건을 하나 잃는 셈이다.

    그 앞의 **재판독**(`ROD_EXPIRY_CONFIRM_READS`)은 남겨 둔다(260815b): 낚시가
    실제로 멈춰 있는 상태(미끼 소진 등)에서 획득 시간이 한 프레임 튀면 버튼
    조건만으로는 못 걸러지기 때문이다. 버튼 확인을 먼저 하는 이유는 OCR 한 번
    으로 끝나 재판독 4번보다 싸기 때문이다.

    ~~수량이 오래 멈춰 있으면 진행 중 표시를 무시하고 교체~~ 하던 예외
    (`ROD_EXPIRY_FROZEN_CYCLES`)는 **없앴다** — 그것이 바로 버튼 조건을
    우회하는 구멍이었다. 대신 버튼이 영구히 안 읽히는 사태를 대비한 통로는
    남아 있다: 최대치 초과(`cur > mx`) 트리거는 버튼을 보지 않는다."""
    active = is_fishing_active()
    if active is not False:
        state = "진행 중('낚시 취소')" if active else "판독 불가"
        print(f"[{time.strftime('%H:%M:%S')}] 획득 시간이 1초로 읽혔지만 낚시 "
              f"버튼이 {state} — 만료가 아니라고 보고 교체하지 않습니다.")
        return False
    for _ in range(ROD_EXPIRY_CONFIRM_READS):
        abort_sleep(0.4)
        again_min, again_max = read_min_gain_time(), read_max_gain_time()
        if again_min != 1 or again_max != 1:
            print(f"[{time.strftime('%H:%M:%S')}] 다시 읽으니 획득 시간이 "
                  f"{again_min}초/{again_max}초 — 한 프레임 오인식으로 보고 "
                  f"낚싯대를 교체하지 않습니다.")
            return False
    return True


def _detect_no_bait_popup():
    """'미끼가 부족합니다' 팝업 감지 ('미끼가'/'부족' 부분매칭)."""
    txt = _ocr_region(REGION_NO_BAIT)
    return ("미끼가" in txt) or ("부족" in txt)


def _detect_disconnect():
    """서버 접속 끊김 대화상자 감지 ('서버와' 부분매칭)."""
    return "서버와" in _ocr_region(REGION_DISCONNECT)


def is_fishing_active():
    """낚시 진행 여부. COORD_FISHING_BTN 글자가 '취소'면 진행 중(True),
    '시작'이면 대기 중(False). 둘 다 판독 안 되면 None(호출측이 무시).

    판정은 `_fishing_state_from_text`가 한다(그쪽 주석 참고)."""
    txt = _ocr_region(REGION_FISHING_BTN)
    state = _fishing_state_from_text(txt)
    if state is None:
        print(f"[낚시 상태 판독 실패] REGION_FISHING_BTN OCR 원문='{txt}'")
    return state


def _fishing_state_from_text(txt):
    """버튼 글자 → True(진행 중) / False(대기 중) / None(모르겠음).

    **완전일치로 보면 안 된다(실측):** 같은 버튼의 글자만 바뀌는 구조라 후보는
    '낚시 취소'와 '낚시 시작' **둘뿐인데**, easyocr이 '낚시 시작'을 '낚시시직'
    으로 읽는 일이 잦다('작'→'직'). 앞의 '낚시'를 떼고 **뒤 두 글자만** 두
    후보와 대조해, 겹치는 글자가 더 많은 쪽을 고른다:
      '시직' → 시작과 '시' 하나 겹침, 취소와는 0  → 대기 중
      '쥐소' → 취소와 '소' 하나 겹침, 시작과는 0  → 진행 중
    '시'는 '낚시'에도 들어가 그대로 세면 '시작' 쪽이 늘 유리해지므로 반드시
    앞부분을 떼고 본다. 오인식 종류를 나열하는 것보다 새 오인식에도 강하다."""
    t = (txt or "").replace(" ", "").strip("'\"`")
    tail = t.split("낚시")[-1] if "낚시" in t else t
    cancel = sum(1 for ch in "취소" if ch in tail)
    start = sum(1 for ch in "시작" if ch in tail)
    if cancel > start:
        return True
    if start > cancel:
        return False
    return None


def _find_cards_by_pattern(pattern, cards, exclude=None, prefer=None):
    """보유 미끼/낚싯대 창에서 이름 매칭 카드 탐색.
    [(row, col, 이름), ...] 좌상단 순(칸마다 하나). 없으면 [].

    261216d: 미끼 창이 바뀌어 두 창의 그리드가 갈렸다 — 배치를 `cards`(BAIT_CARDS / ROD_CARDS)로 받는다.
    `exclude` 에 걸리는 글자가 읽힌 칸은 버린다(같은 칸의 다른 상자가 pattern 에 걸려도).
    `prefer` 에 걸리는 칸을 앞으로 보낸다(나머지 순서는 그대로).

    **크롭 배율로 나눠야 한다(260909a, 실제 증상으로 고침 — 되돌리지 말 것):**
    `_watch_grab_region`은 260815c부터 1080p로 축소한 프레임이 아니라 **WGC
    원본 프레임에서** 자르므로, QHD에서는 크롭이 FHD 영역보다 크게 나온다
    (실측: 게임 클라이언트 2400x1350 -> 크롭 801x253, 배율 1.252). 그 크롭
    픽셀을 FHD 오프셋에 그대로 더하던 예전 코드는 아래 두 증상을 냈다:
      · **2행이 통째로 버려진다** — 행 오차가 (660-483)x0.252 = 44px로 아래
        `> 30` 가드에 걸린다. 목표가 2행에 있으면(매직 스타·푸른 장미검·황금
        갯지렁이 모두 2행) 영구 미발견 -> 좌상단 폴백으로 **엉뚱한 카드 사용**.
      · **1행도 열이 밀린다** — 3열이 4열로 잡혀 옆 칸의 '사용하기'를 누른다.
    FHD(배율 1.0)에서는 결과가 예전과 글자 그대로 같아, 검증된 좌표는 그대로
    유효하다. 라이브 검증: 보정 전 3/3 미발견 -> 보정 후 3/3 정확."""
    region, col_xs, row_ys, _btns = cards
    x0, y0, rw, rh = region
    for _ in range(2):
        img = _watch_grab_region(region)
        results = reader.readtext(img) if img is not None else []
        ch, cw = img.shape[:2] if img is not None else (rh, rw)
        hits, banned = {}, set()
        for box, text, _conf in results:
            ntext = text.replace(" ", "")
            cx = x0 + (sum(p[0] for p in box) / 4.0) * rw / float(cw)
            cy = y0 + (sum(p[1] for p in box) / 4.0) * rh / float(ch)
            row = min(range(len(row_ys)), key=lambda r: abs(cy - row_ys[r]))
            col = min(range(len(col_xs)), key=lambda c: abs(cx - col_xs[c]))
            if abs(cy - row_ys[row]) > 30:
                continue
            if exclude and re.search(exclude, ntext):
                banned.add((row, col))
                continue
            if re.search(pattern, ntext):
                hits.setdefault((row, col), ntext)
        found = sorted((r, c, t) for (r, c), t in hits.items() if (r, c) not in banned)
        if found:
            if prefer:
                found.sort(key=lambda f: 0 if re.search(prefer, f[2]) else 1)   # 안정 정렬 — 나머지 순서 유지
            return found
        if results:
            return []
        abort_sleep(0.5)
    return []


def _use_card(row, col, cards):
    """'사용하기' 클릭 -> ESC 2번(리스트 창 + 밑에 깔린 팝업). '낚시 시작'은
    누르지 않는다 — 누르기 전에 뭔가 더 확인할 게 있는 쪽(낚싯대 교체)이
    이 단계까지만 쓴다. `cards` = BAIT_CARDS / ROD_CARDS(261216d — 두 창 배치가 갈렸다)."""
    click_real(cards[3][row][col])
    press_esc(delay=0.5)
    press_esc(delay=0.5)


def _use_card_and_restart(row, col, cards):
    """'사용하기' 클릭 -> ESC 2번(리스트 창 + 밑에 깔린 팝업) -> '낚시 시작'."""
    _use_card(row, col, cards)
    click_real(COORD_FISHING_BTN)


@_game_locked
def _resume_fishing():
    """ESC 3번(혹시 떠있을 팝업 정리) -> '낚시 시작' 클릭. is_fishing_active()가
    False(대기 중)로 확인된 경우에만 호출할 것.
    261218a: 먼저 게임 창을 앞으로 부른다 — 안 부르면 ESC·클릭이 그때 앞에 있던 다른 창으로 간다
    (교체·회수 루틴은 원래 부르고 있었고 이것만 빠져 있었다). 창을 못 찾으면 누르지 않는다."""
    if not bring_game_to_front(GAME_KEYWORD):
        print("[경고] 게임 창을 찾지 못해 낚시 재개를 건너뜁니다.")
        return
    press_esc(delay=0.5)
    press_esc(delay=0.5)
    press_esc(delay=0.5)
    click_real(COORD_FISHING_BTN)


# ============================================================
# [8-2. 미끼 교체 순서 (261217a)]
# ------------------------------------------------------------
# 사용자 규칙(2026-12-17):
#  · '미끼 교체' 버튼(옛 'BGOD 켜기' 자리, '미끼 자동교체'가 체크돼 있어야 눌린다)을 누르면 **낚시를 끊지 않고**
#    미끼 창만 열어 끝 쪽까지 읽고 닫는다 → BAIT_ALLOWED 17종과 수량을 창에 보여 준다.
#  · 목록 순서: 1번 = 지금 '사용 중'인 미끼(체크), 다음 = 전에 저장한 순서에서 체크해 둔 것(체크, 그 순서),
#    나머지 = 쪽 순서(체크 안 함). 사용 중인 미끼가 없거나 17종 밖이면 1번 고정이 없다.
#  · 끌어서 순서를 바꾸고 체크한 것만 교체 대상. '저장'해야 적용, '취소'는 그대로. 목록·수량은 버튼을 누를 때만 새로 읽는다.
#  · 한 번도 저장하지 않았으면 '미끼 자동교체'가 켜져 있어도 교체하지 않는다.
#  · 교체는 '미끼가 부족합니다'로 낚시가 멈췄을 때만. 체크한 순서의 **다음** 미끼로 — 마지막까지 다 쓰면 그 뒤로는
#    미끼 부족을 감지해도 교체하지 않는다(BAIT_POS 가 체인 끝).
# 상태: BAIT_ORDER = [[이름, 체크], …] 저장된 순서(None = 지정 안 함) · BAIT_POS = 체크된 것만 모은 체인 안에서
#       지금 쓰는 미끼의 자리(-1 = 체인 밖). 설정 파일의 bait_order·bait_pos 에 남는다(재시작해도 이어진다).
BAIT_ORDER = None
BAIT_POS = -1
_bait_idle_noted = False         # '교체할 미끼 없음'을 이번 정지 동안 한 번만 알리기
_bait_tpl_cache = None
_bait_scaled = False             # 마지막 _bait_grab 이 늘린 화면이었나


def _bait_state_load():
    global BAIT_ORDER, BAIT_POS
    cfg = load_config()
    order = cfg.get("bait_order")
    if isinstance(order, list):
        clean, seen = [], set()
        for it in order:
            if (isinstance(it, (list, tuple)) and len(it) == 2 and it[0] in BAIT_ALLOWED
                    and it[0] not in seen):
                clean.append([it[0], bool(it[1])])
                seen.add(it[0])
        BAIT_ORDER = clean
        try:
            BAIT_POS = int(cfg.get("bait_pos", -1))
        except (TypeError, ValueError):
            BAIT_POS = -1


def bait_chain():
    """체크된 미끼만 저장 순서대로. 지정 안 했으면 []."""
    return [n for n, on in (BAIT_ORDER or []) if on]


def bait_next_candidates():
    """다음에 바꿀 수 있는 미끼(지금 자리 뒤의 체크된 것들)."""
    chain = bait_chain()
    return chain[max(BAIT_POS, -1) + 1:]


def bait_apply_order(order, in_use):
    """'저장' — order = [[이름, 체크], …](창의 위→아래), in_use = 그때 '사용 중'인 미끼 이름|None.
    체인 자리는 사용 중인 미끼가 체인에 있으면 그 자리, 없으면 -1(부족해지면 체인 맨 앞부터)."""
    global BAIT_ORDER, BAIT_POS, _bait_idle_noted
    BAIT_ORDER = [[n, bool(on)] for n, on in order if n in BAIT_ALLOWED]
    chain = bait_chain()
    BAIT_POS = chain.index(in_use) if in_use in chain else -1
    _bait_idle_noted = False
    save_config_keys(bait_order=BAIT_ORDER, bait_pos=BAIT_POS)
    if chain:
        print("[미끼 교체] 순서를 저장했습니다: "
              + " → ".join(f"{i + 1} {n}" for i, n in enumerate(chain))
              + (f" (지금 {chain[BAIT_POS]})" if BAIT_POS >= 0 else ""))
    else:
        print("[미끼 교체] 순서를 저장했습니다 — 체크한 미끼가 없어 자동 교체를 하지 않습니다.")


def bait_merge(entries, in_use):
    """스캔 결과(쪽 순서) + 저장 순서 → 창에 보일 목록 [{name,count,on,use}, …] (사용자 규칙은 이 절 머리말)."""
    present = [e["name"] for e in entries]
    count = {e["name"]: e.get("count") for e in entries}
    first = in_use if in_use in present else None
    saved_on = [n for n, on in (BAIT_ORDER or []) if on and n in present and n != first]
    rest = [n for n in present if n != first and n not in saved_on]
    out = []
    for n in ([first] if first else []) + saved_on + rest:
        out.append({"name": n, "count": count.get(n), "on": n == first or n in saved_on, "use": n == first})
    return out


def bait_encode_list(items):
    """원격 'L,ok,' 뒤 — 이름:수량(?=못 읽음):체크:사용중 을 ';'로."""
    return ";".join(f"{it['name']}:{it['count'] if it.get('count') is not None else '?'}:"
                    f"{1 if it.get('on') else 0}:{1 if it.get('use') else 0}" for it in items)


def bait_decode_list(s):
    """bait_encode_list 의 반대. 규격 밖이면 None."""
    out = []
    for part in (s or "").split(";"):
        if not part:
            continue
        f = part.rsplit(":", 3)
        if len(f) != 4 or f[0] not in BAIT_ALLOWED or f[2] not in ("0", "1") or f[3] not in ("0", "1"):
            return None
        out.append({"name": f[0], "count": int(f[1]) if f[1].isdigit() else None,
                    "on": f[2] == "1", "use": f[3] == "1"})
    return out


def bait_encode_order(order, in_use):
    """원격 'O,' 뒤 — 이름:체크:사용중 을 ';'로(창의 위→아래)."""
    return ";".join(f"{n}:{1 if on else 0}:{1 if n == in_use else 0}" for n, on in order)


def bait_decode_order(s):
    """bait_encode_order 의 반대 → (order, in_use). 규격 밖(모르는 이름·겹침·사용중 둘 이상)이면 None."""
    order, in_use, seen = [], None, set()
    for part in (s or "").split(";"):
        if not part:
            continue
        f = part.rsplit(":", 2)
        if (len(f) != 3 or f[0] not in BAIT_ALLOWED or f[0] in seen
                or f[1] not in ("0", "1") or f[2] not in ("0", "1")):
            return None
        seen.add(f[0])
        order.append([f[0], f[1] == "1"])
        if f[2] == "1":
            if in_use is not None:
                return None
            in_use = f[0]
    return order, in_use


def _bait_tpls():
    global _bait_tpl_cache
    if _bait_tpl_cache is None:
        d = {}
        for n, b64 in _BAIT_NAME_TPL.items():
            buf = np.frombuffer(base64.b64decode(b64), np.uint8)
            d[n] = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
        _bait_tpl_cache = d
    return _bait_tpl_cache


def _bait_grab():
    """미끼 창의 카드 줄(REGION_BAIT_SCAN)을 FHD 크기 BGR 로. 못 잡으면 None.
    _watch_grab_region 은 캡처 원본 배율로 자르므로(260909a 함정) 여기서 FHD 크기로 되돌린 뒤 견준다."""
    global _bait_scaled
    rgb = _watch_grab_region(REGION_BAIT_SCAN)
    if rgb is None:
        return None
    w, h = REGION_BAIT_SCAN[2], REGION_BAIT_SCAN[3]
    _bait_scaled = rgb.shape[1] != w or rgb.shape[0] != h      # 늘린 화면 → 이름 칸 문턱을 낮춘다
    if _bait_scaled:
        rgb = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _bait_btn_colors(hsv, row, col):
    """카드 왼쪽 버튼('사용하기' 초록 / '사용 중' 분홍)의 색 비율 (초록, 분홍)."""
    x0, y0 = REGION_BAIT_SCAN[0], REGION_BAIT_SCAN[1]
    bx, by = BAIT_USE_BTNS[row][col]
    patch = hsv[int(by) - y0 - 9:int(by) - y0 + 9, int(bx) - x0 - 26:int(bx) - x0 + 26]
    if patch.size == 0:
        return 0.0, 0.0
    green = cv2.inRange(patch, (40, 120, 120), (85, 255, 255))
    pink = cv2.inRange(patch, (150, 80, 150), (179, 255, 255))
    n = float(patch.shape[0] * patch.shape[1])
    return cv2.countNonZero(green) / n, cv2.countNonZero(pink) / n


def _bait_near_digit(pat):
    """무늬가 정확히 안 맞을 때(늘린 화면) — 같은 크기 무늬 중 다른 칸이 가장 적은 것(전체의 15% 이하, 2위보다 확실히 적을 때)."""
    best = []
    for k, d in _BAIT_DIGIT_PAT.items():
        if len(k) == len(pat) and k.count("/") == pat.count("/"):
            best.append((sum(a != b for a, b in zip(k, pat)), d))
    if not best:
        return None
    best.sort()
    n = len(pat.replace("/", ""))
    if best[0][0] <= max(1, int(n * 0.15)) and (len(best) == 1 or best[1][0] - best[0][0] >= 2):
        return best[0][1]
    return None


def _bait_read_count(gray, cx, cy):
    """수량 줄('232 개')의 숫자. 고정 글꼴 비트 무늬(_BAIT_DIGIT_PAT)로 읽고, 안 맞으면 easyocr. 실패 None."""
    band = gray[cy - 6:cy + 7, cx - 66:cx + 67]
    if band.size == 0:
        return None
    ink = band < 110
    cols = ink.any(axis=0)
    runs, s = [], None
    for c, v in enumerate(list(cols) + [False]):
        if v and s is None:
            s = c
        if not v and s is not None:
            runs.append((s, c))
            s = None
    if runs:
        num = [runs[0]]
        for a, b in zip(runs, runs[1:]):
            if b[0] - a[1] >= 4:          # 숫자와 '개' 사이 틈(숫자끼리는 1~3)
                break
            num.append(b)
        rows = ink[:, num[0][0]:num[-1][1]].any(axis=1).nonzero()[0]
        top, bot = rows[0], rows[-1] + 1
        digits = []
        for s, e in num:
            pat = "/".join("".join("#" if v else "." for v in r) for r in ink[top:bot, s:e])
            digits.append(_BAIT_DIGIT_PAT.get(pat) or _bait_near_digit(pat))
        if digits and all(digits):
            return int("".join(digits))
    n_runs = len(num) if runs else 0          # 잘라 낸 숫자 칸 수 — OCR 자릿수가 이와 다르면 믿지 않는다
    if reader is None:
        return None
    try:
        big = cv2.resize(band, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        txt = "".join(t for _, t, _ in reader.readtext(big)).replace(" ", "")
        m = re.match(r"(\d+)", txt)
        if not m:
            return None
        d = m.group(1)
        # 자릿수가 숫자 칸 수와 다르면 버린다('405 개' → '4057'처럼 '개'를 7로 읽거나 숫자가 붙어 보일 때).
        # 수량은 참고값이라 틀린 숫자보다 '?'가 낫다.
        if n_runs and len(d) != n_runs:
            return None
        return int(d)
    except Exception:
        return None


def _bait_stem(t):
    t = re.sub(r"\s", "", t or "")
    return re.sub(r"[지찌기][렁렇령런랑][이미]$", "", t)


def _bait_ocr_agrees(crop, name):
    """늘린 화면의 애매한 칸 — easyocr 판독을 기준 그림 이름 36개(꼬리 '지렁이' 뗌) 중 가장 비슷한 것에 붙여,
    그것이 그림 대조의 1위(name)와 같을 때만 True. OCR 은 '활금개지렇미'처럼 깨지지만 겹치는 글자로 충분히 가려진다."""
    if reader is None or crop is None or crop.size == 0:
        return False
    try:
        big = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        txt = _bait_stem("".join(t for _, t, _ in reader.readtext(big)))
    except Exception:
        return False
    if not txt:
        return False
    import difflib
    sc = sorted(((difflib.SequenceMatcher(None, txt, _bait_stem(n)).ratio(), n) for n in _BAIT_NAME_TPL),
                reverse=True)
    return sc[0][1] == name and sc[0][0] >= 0.3 and (len(sc) < 2 or sc[0][0] > sc[1][0])


def _bait_read_page(bgr):
    """미끼 창 한 쪽 → 8칸 [{row, col, card, name, score, use, count}] (name = BAIT_ALLOWED 중 하나|None)."""
    x0, y0 = REGION_BAIT_SCAN[0], REGION_BAIT_SCAN[1]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    tpls = _bait_tpls()
    cells = []
    for r in range(2):
        for c in range(4):
            green, pink = _bait_btn_colors(hsv, r, c)
            cell = {"row": r, "col": c, "card": green > 0.3 or pink > 0.3, "use": pink > 0.3,
                    "name": None, "score": 0.0, "count": None}
            if cell["card"]:
                cx, ny = BAIT_COL_X[c] - x0, BAIT_NAME_ROW_Y[r] - y0
                q = gray[ny - 11:ny + 11, cx - 66:cx + 66]
                sc = sorted(((float(cv2.matchTemplate(q, t, cv2.TM_CCOEFF_NORMED).max()), n)
                             for n, t in tpls.items()), reverse=True)
                cell["score"] = round(sc[0][0], 3)
                floor = BAIT_NAME_MIN_SCALED if _bait_scaled else BAIT_NAME_MIN_1X
                if sc[0][1] in BAIT_ALLOWED and sc[0][0] - sc[1][0] >= BAIT_NAME_GAP:
                    if sc[0][0] >= floor:
                        cell["name"] = sc[0][1]
                    elif (_bait_scaled and sc[0][0] >= BAIT_NAME_MIN_OCR
                          and _bait_ocr_agrees(gray[ny - 10:ny + 10, cx - 68:cx + 68], sc[0][1])):
                        cell["name"] = sc[0][1]
                cell["count"] = _bait_read_count(gray, cx, BAIT_CNT_ROW_Y[r] - y0)
            cells.append(cell)
    return cells


_bait_title_tpl_cache = None


def _bait_title_score():
    """미끼 창 머리줄 '보유 미끼' 글자 그림과의 일치도(0~1). 화면을 못 잡으면 None.
    늘린 화면은 _bait_grab 처럼 FHD 크기로 되돌린 뒤 견준다."""
    global _bait_title_tpl_cache
    if _bait_title_tpl_cache is None:
        buf = np.frombuffer(base64.b64decode(_BAIT_TITLE_TPL), np.uint8)
        _bait_title_tpl_cache = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    rgb = _watch_grab_region(REGION_BAIT_TITLE)
    if rgb is None or not rgb.size:
        return None
    w, h = REGION_BAIT_TITLE[2], REGION_BAIT_TITLE[3]
    if rgb.shape[1] != w or rgb.shape[0] != h:
        rgb = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return float(cv2.matchTemplate(gray, _bait_title_tpl_cache, cv2.TM_CCOEFF_NORMED).max())


def _bait_window_open():
    """미끼 창이 열려 있는가 — 머리줄 '보유 미끼' 글자 그림으로 본다(261218a, 상수 REGION_BAIT_TITLE 머리말).
    예전(261217a)의 '첫 줄 버튼 자리에 초록/분홍이 보이면 열림'은 잔디 같은 초록 배경을 열린 창으로 오판했다."""
    sc = _bait_title_score()
    return sc is not None and sc >= BAIT_TITLE_MIN


def _bait_open_list():
    """미끼 창 열기(COORD_BAIT_LIST_BTN) + 열렸는지 확인. 이미 열려 있으면 누르지 않는다(누르면 닫힐 수 있다)."""
    if _bait_window_open():
        return True
    click_real(COORD_BAIT_LIST_BTN)
    for _ in range(4):
        if _bait_window_open():
            return True
        abort_sleep(0.4)
    return False


def _bait_close_list():
    """미끼 창 닫기 — ESC 한 번 누르고 닫혔는지 보고, 안 닫혔으면 최대 3번까지(2026-12-17 실측: 한 번이면 닫힌다)."""
    for _ in range(3):
        press_esc(delay=0.5)
        if not _bait_window_open():
            return True
    return False


def _bait_same(a, b):
    return a is not None and b is not None and float(np.mean(cv2.absdiff(a, b))) < 2.0


def _bait_scan_pages(want=None):
    """열린 미끼 창을 1쪽부터 읽는다. want(이름 목록, 앞이 우선)를 주면 want[0] 을 찾는 즉시 멈춘다.
    반환: 쪽마다의 칸 목록 [[cell, …], …] — 끝나면 화면은 마지막으로 읽은 쪽에 있다."""
    pages, prev = [], None
    for _ in range(BAIT_SCAN_MAX_PAGES):
        abort_sleep(0.3)
        bgr = _bait_grab()
        if bgr is None:
            break
        if _bait_same(bgr, prev):
            abort_sleep(0.5)               # 쪽이 아직 안 바뀌었을 수도 — 한 번 더 보고
            bgr = _bait_grab()
            if bgr is None or _bait_same(bgr, prev):
                break                      # ▶ 가 흐려져 그대로 = 마지막 쪽이었다
        cells = _bait_read_page(bgr)
        if not any(c["card"] for c in cells):
            break
        pages.append(cells)
        prev = bgr
        if want and any(c["name"] == want[0] and not c["use"] for c in cells):
            break
        if sum(c["card"] for c in cells) < 8:
            break                          # 칸이 덜 찼다 = 마지막 쪽
        click_real(COORD_BAIT_NEXT_BTN)
    return pages


@_game_locked
def scan_bait_inventory():
    """'미끼 교체' 버튼(로컬·원격 L 공용) — 낚시를 끊지 않고 미끼 창을 열어 끝 쪽까지 읽고 닫는다.
    ESC 정리는 먼저 하지 않는다(낚시 중인 화면을 건드리지 않고 버튼만 누른다 — 사용자).
    반환 {"ok", "reason", "entries": [{name, count, page, row, col}](쪽 순서, 17종만), "in_use": 이름|None,
          "in_use_other": 17종 밖의 미끼를 쓰는 중, "pages": 쪽 수}"""
    res = {"ok": False, "reason": "", "entries": [], "in_use": None, "in_use_other": False, "pages": 0}
    if not bring_game_to_front(GAME_KEYWORD):
        res["reason"] = "nowindow"
        return res
    _ensure_watch_capture()
    abort_sleep(0.8)
    if not _bait_open_list():
        res["reason"] = "noopen"
        return res
    try:
        pages = _bait_scan_pages()
    finally:
        closed = _bait_close_list()
    if not closed:
        print("[미끼 교체] 미끼 창이 닫히지 않은 것 같습니다 — 게임 화면을 확인하세요.")
    for p, cells in enumerate(pages, 1):
        for c in cells:
            if c["use"]:
                if c["name"]:
                    res["in_use"] = c["name"]
                else:
                    res["in_use_other"] = True
            if c["name"] and all(e["name"] != c["name"] for e in res["entries"]):
                res["entries"].append({"name": c["name"], "count": c["count"], "page": p,
                                       "row": c["row"], "col": c["col"]})
    res["pages"] = len(pages)
    res["ok"] = bool(pages)
    if not pages:
        res["reason"] = "noopen"
    print(f"[미끼 교체] 미끼 창 {len(pages)}쪽을 읽었습니다 — 교체 목록 미끼 {len(res['entries'])}종"
          + (f", 사용 중 {res['in_use']}" if res["in_use"] else
             (", 사용 중인 미끼는 교체 목록 밖" if res["in_use_other"] else ", 사용 중인 미끼 없음")))
    return res


def bait_swap_possible():
    return BAIT_ORDER is not None and bool(bait_next_candidates())


def note_bait_no_swap():
    """미끼가 떨어졌는데 바꿀 미끼가 없을 때 — 이번 정지 동안 한 번만 알린다(낚시는 멈춘 채 둔다)."""
    global _bait_idle_noted
    if _bait_idle_noted:
        return
    _bait_idle_noted = True
    if BAIT_ORDER is None:
        why = "'미끼 교체' 버튼으로 교체 순서를 저장한 적이 없습니다"
    elif not bait_chain():
        why = "교체 순서에 체크한 미끼가 없습니다"
    else:
        why = "체크한 미끼를 마지막까지 다 썼습니다"
    print(f"\n[미끼 자동 교체] 미끼가 떨어졌지만 교체하지 않습니다 — {why}. 낚시를 멈춘 채 둡니다.")
    set_status("idle")
    send_report("x,b")


# ============================================================
# [9. 자동화 루틴 (낚시.py 이식 — GUI 상태 연동)]
# ============================================================
@_game_locked
def run_bait_swap_routine():
    """미끼 자동 교체(261217a — 사용자 순서): ESC 3회(미끼 부족 팝업 정리) → 미끼 창 → 체크한 순서에서
    지금 미끼의 **다음** 것들 중 가장 앞선 것을 찾아(쪽을 넘기며, 1순위를 보면 바로) 사용 → 재개.
    다음 미끼가 하나도 없으면 창을 닫고 체인 끝으로 표시해 다시 시도하지 않는다(x,b 보고).
    부르기 전에 bait_swap_possible() 을 볼 것(감시 루프가 본다)."""
    global BAIT_POS, _bait_idle_noted
    chain = bait_chain()
    cands = bait_next_candidates()
    if not cands:
        note_bait_no_swap()
        return False
    print("\n=== [미끼 자동 교체] '미끼가 부족합니다' 감지 ===")
    print(" -> 교체 순서(다음 후보): " + " → ".join(cands))
    set_status("bait")
    send_report("bs")          # 미끼 교체 시작 보고

    if not bring_game_to_front(GAME_KEYWORD):
        set_status("nowindow")
        print("[경고] 게임 창을 찾지 못했습니다. 교체를 건너뜁니다.")
        return False

    press_esc(delay=0.5)
    press_esc(delay=0.5)
    press_esc(delay=0.5)
    if not _bait_open_list():
        print(" -> [실패] 미끼 창이 열리지 않았습니다. 다음 사이클에 다시 시도합니다.")
        send_report("x,b")
        set_status("fishing")
        return False

    pages = _bait_scan_pages(want=cands)
    if not any(c["name"] or c["use"] for cells in pages for c in cells):
        # 261218a: 아무 미끼도 알아보지 못했다(이름 0·'사용 중' 0) = 판독 실패다. '후보가 없다'로 보고 체인 끝으로 돌리면
        # 그 뒤로 교체가 영영 멈춘다(2026-12-18 잔디 배경 사고). 자리는 그대로 두고 다음 사이클에 다시 시도한다.
        _dump_ocr_crop("bait_read", REGION_BAIT_SCAN, f"쪽 {len(pages)}, 머리줄 {_bait_title_score()}")
        _bait_close_list()
        print(f" -> [교체 보류] 미끼 창에서 미끼를 하나도 알아보지 못했습니다(읽은 쪽 {len(pages)}) — "
              "창이 제대로 안 열렸거나 가려진 것 같습니다. 다음 사이클에 다시 시도합니다.")
        send_report("x,b")
        set_status("fishing")
        return False
    best = None                                   # (후보 순위, 이름, 쪽 번호 0~, 칸)
    for p, cells in enumerate(pages):
        for c in cells:
            if c["name"] in cands and not c["use"]:
                rank = cands.index(c["name"])
                if best is None or rank < best[0]:
                    best = (rank, c["name"], p, c)
    if best is None:
        _bait_close_list()
        BAIT_POS = len(chain) - 1                 # 다 썼다 — 다음 부족부터는 시도하지 않는다
        save_config_keys(bait_pos=BAIT_POS)
        _bait_idle_noted = True
        print(f" -> [교체 실패] 미끼 창 {len(pages)}쪽에 다음 후보({', '.join(cands)})가 없습니다 — "
              "자동 교체를 멈추고 낚시를 멈춘 채 둡니다.")
        send_report("x,b")
        set_status("idle")
        return False

    rank, name, p, cell = best
    cur = len(pages) - 1
    if p != cur:                                  # 앞 쪽의 후보 — ◀ 로 돌아가 같은 칸인지 다시 확인
        for _ in range(cur - p):
            click_real(COORD_BAIT_PREV_BTN)
        abort_sleep(0.3)
        bgr = _bait_grab()
        again = _bait_read_page(bgr) if bgr is not None else []
        hit = [c for c in again if c["name"] == name and not c["use"]]
        if not hit:
            _bait_close_list()
            print(f" -> [교체 실패] {p + 1}쪽으로 돌아갔지만 '{name}'을(를) 다시 찾지 못했습니다. 다음 사이클에 다시 시도합니다.")
            send_report("x,b")
            set_status("fishing")
            return False
        cell = hit[0]
    print(f" -> [미끼 선택] {rank + 1}번째 후보 '{name}' (수량 {cell['count'] if cell['count'] is not None else '?'}) "
          f"→ {p + 1}쪽 {cell['row'] + 1}행 {cell['col'] + 1}열")
    _use_card_and_restart(cell["row"], cell["col"], BAIT_CARDS)
    BAIT_POS = chain.index(name)
    save_config_keys(bait_pos=BAIT_POS)
    _bait_idle_noted = False
    send_report("y,b")
    print("=== [미끼 교체 완료] 낚시를 재개합니다 ===")
    set_status("fishing")
    return True


def _restart_or_collect_after_rod_swap():
    """낚싯대 교체 직후, '낚시 시작'을 누르기 전에 살림망 수량을 다시 읽는다.

    **낚싯대마다 최대 살림망 개수가 다르므로 교체로 mx가 바뀐다.** 그래서 교체
    전 판단을 그대로 쓸 수 없고, 새 낚싯대 기준으로 한 번 더 보고 갈라야 한다:
    - `cur + 5 < mx` (예: 465 -> 465/920으로 최대치가 커짐) → 회수할 필요가
      없어졌다. 그대로 '낚시 시작'을 눌러 재개한다.
    - `cur + 5 >= mx` (최대치가 그대로거나 더 작아 초과, 예: 535/470) →
      '낚시 시작'을 눌러도 낚시가 걸리지 않는다. 누르지 않고 곧바로 회수
      루틴으로 넘긴다. 회수 루틴은 맨 앞에서 is_fishing_active()로 버튼 글자를
      읽어 '낚시 시작'(대기 중)이면 취소 절차를 알아서 생략하므로, 별도의 감시
      조건 없이 바로 불러도 안전하다.
    - 판독 실패 → 평소 동작(그냥 시작)으로 폴백. 정말 초과였다면 수량이
      정체되므로 감시 루프가 다음 사이클에 다시 잡는다.

    판정은 `_tank_needs_collect`로 감시 루프와 같은 기준을 쓴다.

    반환값: 회수 루틴을 실행했으면 True, 그냥 낚시를 재개했으면 False."""
    abort_sleep(0.5)         # 교체한 낚싯대 기준으로 수량 표시가 갱신될 시간
                             # (갱신 자체는 즉시. 화면 지연·순간 오류 대비분)
    qty = read_tank_quantity()
    if qty is None:
        print(" -> [살림망 확인 실패] 판독 불가 — 평소대로 낚시를 시작합니다.")
        click_real(COORD_FISHING_BTN)
        return False

    cur, mx = qty
    if not _tank_needs_collect(qty):
        print(f" -> [살림망 {cur}/{mx}] 여유 있음 — 낚시를 시작합니다.")
        click_real(COORD_FISHING_BTN)
        return False

    reason = "최대치 초과" if cur > mx else "회수 조건 충족"
    print(f" -> [살림망 {cur}/{mx}] {reason} — '낚시 시작' 대신 회수 루틴으로 넘어갑니다.")
    _stop_watch_capture()
    # 교체 루틴이 방금 ESC로 화면을 정리했고 '낚시 시작'도 누르지 않았으므로
    # 회수 루틴의 초반 절차(Enter+ESC 반복 + '낚시 취소')는 건너뛴다.
    run_fishing_routine(skip_cancel=True)
    return True


@_game_locked
def run_rod_swap_routine(reason="사유 미기재"):
    """낚싯대 자동 교체: ESC 3회(혹시 떠있을 팝업 정리) -> 리스트 직접 진입 ->
    '매직'/'스타'/'장미'/'푸' 중 하나라도 걸리면 채택.
    대상 미감지 시 좌상단 폴백을 쓰고 실패(x,r)로 보고한다.
    교체 후에는 '낚시 시작'을 바로 누르지 않고 살림망 수량부터 확인한다
    (_restart_or_collect_after_rod_swap 참고).

    **`reason`을 반드시 받아 찍는다(260822b, 진단 함정):** 예전엔 이 자리에
    `'최소 획득 시간 1초 감지'`가 **하드코딩**돼 있어, 트리거 ②(살림망 최대치
    초과)로 들어와도 로그에는 ①처럼 찍혔다. 그 때문에 "버튼 확인이 안 된다"고
    ①만 들여다보며 원인을 한참 놓쳤다 — 정작 게이트가 없던 쪽은 ②였다.
    **호출부가 둘 이상인 분기에서 사유를 고정 문구로 찍지 말 것.**"""
    print(f"\n=== [낚싯대 자동 교체] {reason} ===")
    set_status("rod")
    send_report("rs")          # 낚싯대 교체 시작 보고

    if not bring_game_to_front(GAME_KEYWORD):
        set_status("nowindow")
        print("[경고] 게임 창을 찾지 못했습니다. 교체를 건너뜁니다.")
        return

    press_esc(delay=0.5)
    press_esc(delay=0.5)
    press_esc(delay=0.5)
    click_real(COORD_ROD_LIST_BTN)

    cards = _find_cards_by_pattern(ROD_TARGET_PATTERN, ROD_CARDS)
    if cards:
        row, col, ntext = random.choice(cards)
        print(f" -> [낚싯대 감지] {len(cards)}개 매칭, '{ntext}' 선택 ({row + 1}행 {col + 1}열)")
        _use_card(row, col, ROD_CARDS)
        send_report("y,r")
        print("=== [낚싯대 교체 완료] 살림망을 확인합니다 ===")
    else:
        print(" -> [감지 실패] 좌상단 낚싯대를 대신 사용합니다.")
        _use_card(0, 0, ROD_CARDS)
        send_report("x,r")
        print("=== [낚싯대 교체(폴백)] 살림망을 확인합니다 ===")

    # 바뀐 낚싯대의 최대 살림망이 더 작을 수 있으므로 시작 전에 수량 확인
    if _restart_or_collect_after_rod_swap():
        return          # 회수 루틴이 상태 문구·보고를 이미 처리했다
    set_status("fishing")


@_game_locked
def run_fishing_routine(skip_cancel=False):
    """살림망 수거 루틴 — 이 안의 클릭만 HIDMaestro 가상 마우스(6-1절)로 누른다(사용자 2026-12-16).
    자기 스레드에만 표시를 켜고(다른 스레드의 클릭은 예전 방식) 예외로 끝나도 원래대로 돌린다. 설명·반환은 본체에."""
    prev = getattr(_vm_tls, "on", False)
    _vm_tls.on = True
    try:
        return _run_fishing_routine(skip_cancel)
    finally:
        _vm_tls.on = prev


def _run_fishing_routine(skip_cancel=False):
    """살림망 수거(퀴즈 풀이) 루틴. 성공 여부와 무관하게 낚시를 재시작한다.

    skip_cancel=True면 맨 앞의 Enter+ESC 반복과 '낚시 취소' 클릭을 **무조건**
    건너뛰고 바로 '살림망 확인'으로 직행한다. 낚싯대 교체 직후처럼 부르는 쪽이
    이미 ESC로 화면을 정리했고 낚시가 멈춰 있는 것이 확실한 경우에 쓴다 —
    닫을 창이 없는데 연타할 이유가 없고, 취소할 게 없는 상태에서 같은 좌표를
    누르면 오히려 낚시가 새로 시작돼 버리는 함정도 피한다.

    반환(261216c): 완료 확인('살림망' 글자)에 성공했으면 True, 아니면 False(게임 창 없음 포함).
    감시 모드의 판독 실패 대비 자동 회수가 '비웠는가'를 이것으로 안다. 다른 호출부는 쓰지 않는다."""
    print("\n=== 낚시 수거 루틴 시작 ===")
    set_status("collect")

    if not bring_game_to_front(GAME_KEYWORD):
        set_status("nowindow")
        print("[경고] 게임 창을 찾지 못했습니다. 루틴을 건너뜁니다.")
        return False

    send_report("s")

    capture_started = False
    if CAPTURE_MODE == "wgc" and game_capture is not None:
        try:
            if not game_capture.is_running:
                game_capture.start()
                capture_started = True
            if not game_capture.wait_ready(timeout=5.0):
                print("[경고] WGC 첫 프레임 수신 실패 — 인식이 실패할 수 있습니다.")
        except Exception:
            print("[오류] WGC 캡처 시작 실패")
            traceback.print_exc()

    try:
        # 낚시 취소(진행 중)면 기존 그대로, 낚시 시작(대기 중)이 확인되면
        # 취소할 게 없으므로 ESC/Enter+취소 클릭을 생략하고 바로 수량 확인으로.
        # 판독 불가(None)면 안전하게 기존 동작(진행 중 가정) 유지.
        # skip_cancel이면 판독조차 하지 않고 생략한다(부르는 쪽이 이미 앎).
        if skip_cancel:
            print("1. 낚싯대 교체 직후 — 화면이 이미 정리돼 있어 취소 절차 생략")
        elif is_fishing_active() is not False:
            print("1. 낚시 취소")
            # Enter+ESC 연타는 혹시 떠 있을 **게임 내부 창**을 닫기 위한 것.
            # (게임 창들은 게임 자체 레이아웃이며 별도 Windows 창으로 뜨지 않음)
            for _ in range(4):
                press_key(VK_RETURN, 0.5)
                press_key(VK_ESCAPE, 0.5)

            click_real(COORD_FISHING_BTN)
            print(f" -> [종료 시각] {time.strftime('%Y-%m-%d %H:%M:%S')}")
        else:
            print("1. '낚시 시작' 상태 확인 — 취소 절차 생략")

        print("2. 살림망 확인")
        click_real(COORD_TANK_BTN)

        answer_slots = get_answer_slot_regions(REGION_ANSWERS)
        max_retries = 10
        attempt = 0
        verify_success = False

        while attempt < max_retries:
            attempt += 1
            print(f"\n[시도 {attempt}/{max_retries}] 퀴즈 풀이 프로세스 시작")
            click_real(COORD_MYROOM_BTN)
            solve_quiz_step(REGION_Q_LEFT, answer_slots, "왼쪽")
            abort_sleep(0.5)
            solve_quiz_step(REGION_Q_RIGHT, answer_slots, "오른쪽")

            print("3. 완료 확인 (OCR 판독)")
            if verify_fishing_success():
                print(" -> [확인 성공] '살림망' 텍스트를 감지했습니다!")
                verify_success = True
                break
            if attempt < max_retries:
                # 실패했다는 건 이전 시도의 창/팝업이 화면에 그대로 남아 있다는
                # 뜻이라, '마이룸 보내기'부터 다시 눌러 봐야 같은 화면을 헛돈다.
                # ESC 3번으로 종류 불문 정리한 뒤 '살림망 확인'부터 다시 밟아
                # 퀴즈 창을 새로 연다. (ESC/클릭의 기본 0.5초 대기가 곧 재시도
                #  간격이 되므로 별도 sleep은 두지 않는다)
                print(" -> [확인 실패] 화면을 정리하고 살림망 확인부터 다시 시도합니다...")
                press_esc(delay=0.5)
                press_esc(delay=0.5)
                press_esc(delay=0.5)
                click_real(COORD_TANK_BTN)
            else:
                print(" -> [경고] 최대 재시도(10회) 초과. 강제 진행합니다.")

        # 260925c: '확인' 버튼 클릭 -> **Enter 한 번**으로 바꿨다.
        # 좌표에 기대지 않으므로 해상도가 무엇이든 같은 동작이 되고, 팝업이
        # 살짝 다른 자리에 떠도 영향을 받지 않는다. 경로(ctypes keybd_event)·
        # 대기(0.5초)·자기입력 표시는 ESC와 완전히 같다.
        print("4. 완료 확인 (Enter)")
        press_key(VK_RETURN, label="Enter (확인)")

        print("5. 낚시 다시 시작")
        print(f" -> [시작 시각] {time.strftime('%Y-%m-%d %H:%M:%S')}")
        click_real(COORD_FISHING_BTN)

        result_str = "SUCCESS" if verify_success else f"FAIL (tried {attempt})"
        print(f"=== 루틴 완료 [{result_str}] ===")
        send_report("g" if verify_success else "f")
        set_status("fishing")
        return verify_success
    finally:
        if capture_started:
            game_capture.stop()


# ============================================================
# [10. 워커 스레드 — 감시 모드 / 타이머 모드]
# ============================================================
class FishingWorker(threading.Thread):
    """낚시 자동화 실행 스레드. stop_event로 중지. GUI와는 큐/콜백으로만 통신."""

    def __init__(self, mode, interval_min, rod_swap, bait_swap, on_end):
        super().__init__(daemon=True)
        self.mode = mode                  # 'watch' | 'timer'
        self.interval_min = interval_min  # timer 모드 주기(분)
        self.rod_swap = rod_swap
        self.bait_swap = bait_swap
        self.on_end = on_end              # 종료 콜백(메인 스레드로 전달됨)
        self.stop_event = threading.Event()

    def stop(self):
        """중지 요청. 대기 중이면 즉시 깨우고, 루틴이 돌고 있으면 **그 루틴도
        도중에 버린다**(request_abort). 루틴이 끝나기를 기다리지 않는다."""
        self.stop_event.set()
        request_abort()

    def run(self):
        try:
            # 이전 실행이 루틴 도중에 끊겼을 수 있으므로 화면부터 정리하고
            # 기본 상태에서 출발한다(퀴즈 창·리스트 창이 남아 있으면 그 위에서
            # 이어 하는 꼴이 된다).
            reset_to_base_state()
            if self.mode == 'watch':
                self._watch_loop()
            else:
                self._timer_loop()
        except RoutineAborted:
            print("[중지] 진행 중이던 루틴을 즉시 중단했습니다.")
        except Exception:
            print("[오류] 자동화 루프에서 예외 발생")
            traceback.print_exc()
        finally:
            if game_capture is not None and game_capture.is_running:
                game_capture.stop()
            clear_abort()          # 다음 시작이 곧바로 끊기지 않도록 원복
            self.on_end()

    # --- 살림망 감시 모드 (낚시.py watch_tank_mode 이식) ---
    def _watch_loop(self):
        print("\n=== [살림망 감시 모드] ===")
        print("살림망 수량이 (최대-5)에 도달하면 자동 회수합니다.")
        set_status("fishing")

        last_interval = 20.0
        fail_streak = 0
        same_qty = None
        same_count = 0
        misread_warned = False    # 같은 오인식 상태의 로그 반복 억제
        # 판독 실패 대비 자동 회수(261216c, 상수 머리말 ESTIMATE_RETRY_SEC 참고)
        est = None                # 기준점 = 마지막 판독 성공(또는 완료 확인된 회수 → 0마리) — _est_base
        est_minsec = None         # 마지막으로 제대로 읽은 최소 획득 시간('1초' = 만료 신호는 뺀다)
        est_retry_at = None       # 자동 회수가 완료 확인에 실패했을 때 다음 시도(monotonic)
        est_retry_gap = ESTIMATE_RETRY_SEC
        est_noted = False         # 이번 실패 구간의 예정 안내를 찍었는가

        frozen_noted = False      # 261218a: '그림이 안 바뀐다' 안내를 이번 구간에 찍었는가
        stop_dumped = False       # 261218a: 이번 정지 구간의 팝업 자리 그림을 남겼는가
        away = False              # 261229b: 낚시 화면이 아닌 다른 콘텐츠를 하는 중인가(마지막으로 보인 화면 기준)
        away_t = None             # 그 구간이 시작된 시각(monotonic) — 이 동안은 자동 회수 카운트를 멈춘다

        while not self.stop_event.is_set():
            _ensure_watch_capture()

            # 261218a: 캡처 그림이 오래됐으면(창 최소화 등으로 새 그림이 안 온다) 이번 사이클은 읽지 않는다 — 오래된 그림의
            # 수량·버튼을 보고 재개 클릭을 하거나 회수 예정을 늘 새로 잡지 않게. 판독 실패로 처리되어 261216c 자동 회수가 그대로 돈다.
            age = (game_capture.frame_age()
                   if game_capture is not None and game_capture.is_running else None)
            frozen = age is not None and age > WGC_STALE_SEC
            if frozen and not frozen_noted:
                print(f"[{time.strftime('%H:%M:%S')}] [화면] 게임 화면 그림이 {age:.0f}초째 새로 오지 않습니다"
                      f"(창 최소화 등) — 새 그림이 올 때까지 판독 실패로 봅니다.")
                frozen_noted = True
            elif not frozen and frozen_noted:
                print(f"[{time.strftime('%H:%M:%S')}] [화면] 게임 화면 그림이 다시 옵니다 — 판독을 이어 갑니다.")
                frozen_noted = False

            qty = None if frozen else _drop_overflow_misread(read_tank_quantity())
            # 261229b: 다른 콘텐츠를 하는 동안은 낚시가 돌지 않으므로 자동 회수 카운트를 멈춘다(사용자). 낚시 루틴은
            # 멈추지 않고 화면만 계속 지켜본다. 최소화(그림이 안 옴)는 마지막 화면이 낚시였으면 그대로 센다.
            if qty is not None:
                away = False
            else:
                panel = fishing_panel_visible()
                if panel is not None:         # 모르면 직전 판단 유지
                    away = not panel
            if away and away_t is None:
                away_t = time.monotonic()
                print(f"[{time.strftime('%H:%M:%S')}] [화면] 낚시 화면이 아닙니다(다른 콘텐츠) — "
                      f"자동 회수 카운트를 멈추고 낚시 화면으로 돌아오기를 기다립니다.")
            elif not away and away_t is not None:
                gone = time.monotonic() - away_t
                if est is not None:
                    est["t"] += gone
                if est_retry_at is not None:
                    est_retry_at += gone
                away_t, est_noted = None, False
                print(f"[{time.strftime('%H:%M:%S')}] [화면] 낚시 화면으로 돌아왔습니다({_fmt_dur(gone)} 만에) — "
                      f"감시와 카운트를 이어 갑니다.")
            # 기록 + 방송(성공=(cur,mx)/실패=None). 사이클마다 나가므로 제어
            # 측·휴대폰은 요청 없이도 현재 수량을 계속 받는다(note_tank_qty 참고).
            note_tank_qty(qty)
            minsec = None if frozen or away else read_min_gain_time()

            # '1초'는 낚싯대 만료 신호지만 **'11초'의 오인식일 수도** 있다
            # (실측 사례는 read_max_gain_time 참고). 만료면 최대 획득 시간도
            # 1초이므로 그걸로 교차 확인한다. 확인 안 되면 minsec을 버려
            # 폴링 간격까지 1초로 오염되는 것도 막는다(그러면 3초마다 폴링).
            maybe_expired = False
            if minsec == 1:
                maxsec = read_max_gain_time()
                maybe_expired = (maxsec == 1)
                if not maybe_expired:
                    if not misread_warned:
                        detail = ("판독 실패" if maxsec is None else f"{maxsec}초")
                        print(f"[{time.strftime('%H:%M:%S')}] 최소 획득 시간이 "
                              f"'1초'로 읽혔으나 최대 획득 시간이 {detail} — "
                              f"만료가 아니라고 보고 교체하지 않습니다.")
                        misread_warned = True
                    minsec = None
            else:
                misread_warned = False

            if minsec is not None:
                last_interval = float(minsec)
                if minsec > 1:
                    est_minsec = minsec
            interval = max(3.0, last_interval)

            now = time.strftime('%H:%M:%S')
            if qty is not None:
                fail_streak = 0
                set_status("fishing")
                # 다시 읽혔다 → 판독 실패 중에 잡아 둔 자동 회수 예정은 무효, 이 값이 새 기준
                if est_noted and est is not None and (est_minsec or est.get("minsec")):
                    print(f"[{now}] 살림망 판독 성공({qty[0]}/{qty[1]}) — 예정했던 자동 회수를 취소합니다")
                est = _est_base(qty, est_minsec)
                est_retry_at, est_retry_gap, est_noted = None, ESTIMATE_RETRY_SEC, False

                if qty == same_qty:
                    same_count += 1
                else:
                    same_qty, same_count = qty, 1
                    stop_dumped = False

                # --- 낚싯대 교체 트리거 (둘 중 하나면 OR로 발동) ---
                #  ① 최소·최대 획득 시간이 둘 다 '1초'(= rod_expired) — 교체가
                #     필요하면 게임이 그렇게 표시한다. 최소만 보면 '11초'를
                #     '1초'로 읽는 오인식에 걸리므로 위에서 교차 확인해 둔다.
                #  ② cur > mx (예: 570/420) — 최대치가 더 작은 낚싯대로 바뀌어
                #     살림망이 넘친 상태. 이때는 '낚시 시작'을 눌러도 낚시가 걸리지
                #     않으므로 회수만으로는 재개하지 못한다. 최대치가 더 큰 낚싯대로
                #     갈아 끼워 초과 상태 자체를 벗어난다.
                # ②는 아래 회수 조건(cur+5>=mx)의 부분집합이라 반드시 그보다
                # **먼저** 본다(뒤에 두면 회수 분기의 continue가 삼켜 도달 못 함).
                # 260811a에서 뺀 것은 ②가 아니라 회수 조건 **전체**(cur+5>=mx)였다
                # — 그건 467/470처럼 멀쩡한 낚싯대까지 갈아 끼웠다. cur>mx는 낚싯대
                # 최대치가 실제로 모자란 상태만 가리키므로 그 오작동이 없다.
                # ①은 '1초/1초'만으로는 부족하다 — **낚시 버튼이 '낚시 시작'
                # (대기 중)** 인지까지 AND로 본다(`_confirm_rod_expiry`).
                rod_expired = maybe_expired and _confirm_rod_expiry()

                # **②에도 같은 버튼 AND를 건다(260822b — 실제 사고로 확인).**
                # 260822a는 ①에만 게이트를 달았는데, 정작 진행 중인 낚시를 끊은
                # 것은 게이트가 없던 ②였다. 로그가 그 증거를 품고 있었다:
                # 교체 직후 `_restart_or_collect_after_rod_swap`이 같은 살림망을
                # 다시 읽어 `114/570 여유 있음`이라고 찍었다 — 즉 교체를 유발한
                # `cur > mx` 판독이 틀렸던 것이다. ②는 확인 절차가 하나도
                # 없었으므로 한 번의 오인식이 그대로 교체로 이어졌다.
                # 조건 자체는 ①과 같은 논리로 정당하다: **초과 상태에선 낚시가
                # 걸리지 않으므로 버튼은 '낚시 시작'이어야 한다.** 낚시가 잘
                # 돌고 있다면 그 판독은 오인식이다.
                # 낚시가 진행 중인데 초과로 읽힌 값은 위 _drop_overflow_misread 가 이미 버렸다(261229a).
                # 여기 남는 초과는 '낚시 시작'(진짜 초과) 아니면 버튼 판독 실패다 — 뒤쪽은 교체하지
                # 않고, 초과가 회수 조건의 부분집합이라 아래 회수 분기가 받아 살림망을 비운다.
                rod_overflow = qty[0] > qty[1] and is_fishing_active() is False

                if self.rod_swap and (rod_expired or rod_overflow):
                    run_rod_swap_routine("낚싯대 기간 만료(획득 시간 1초/1초)"
                                         if rod_expired else
                                         f"살림망 최대치 초과 {qty[0]}/{qty[1]}")
                    self.stop_event.wait(0.5)
                    continue

                # 회수 경로 (살림망이 찼을 때의 정상 처리)
                if _tank_needs_collect(qty):
                    print(" -> [회수 조건 충족] 회수 루틴을 실행합니다.")
                    _stop_watch_capture()
                    if run_fishing_routine():
                        # 비웠다 — 뒤이어 판독이 끊겨도 0마리부터 센다. 완료 확인에 실패했으면
                        # 기준은 가득 찬 그대로라, 그 뒤 판독이 끊기면 곧바로 자동 회수가 다시 시도한다.
                        est = _est_base((0, qty[1]), est_minsec)
                    self.stop_event.wait(0.5)
                    continue

                # 매 사이클 팝업 확인(체크박스로 개별 on/off).
                # **낚싯대와 같은 AND 조건**: 미끼가 정말 떨어졌으면 낚시가
                # 멈추므로 버튼이 '낚시 시작'이어야 한다(표본 실측 —
                # bait_20260719015418 · popup_20260719015400 둘 다 '낚시시작'
                # 확신도 1.00). 팝업 글자는 conf 0.3~0.5대로 낮아 부분매칭에
                # 의존하는데, 그 매칭이 헛걸리면 낚시 중에 리스트 창을 열어
                # 낚시를 망친다. 버튼 확인은 팝업이 보일 때만 하므로 평시
                # OCR 부담은 그대로다(순서를 바꾸지 말 것).
                if (self.bait_swap and _detect_no_bait_popup()
                        and is_fishing_active() is False):
                    # 261217a: 사용자가 '미끼 교체'로 저장한 순서의 다음 미끼로. 다음이 없으면(저장 안 함·
                    # 체크 없음·끝까지 씀) 교체하지 않고 — 아래 '낚시 정지 감지'의 재개 클릭도 하지 않는다
                    # (미끼가 없어 다시 '미끼가 부족합니다'가 뜰 뿐이다). 한 번만 알리고 멈춘 채 둔다.
                    if bait_swap_possible():
                        run_bait_swap_routine()
                        self.stop_event.wait(0.5)
                        continue
                    note_bait_no_swap()
                    self.stop_event.wait(interval)
                    continue

                # 살림망 수량이 3회 이상 그대로 — 낚시가 멈춰있을 수 있으니 확인
                if same_count >= 3:
                    active = is_fishing_active()
                    if active is False:
                        print(f" -> [낚시 정지 감지] 살림망 수량이 {same_count}회 연속 "
                              f"동일 + '낚시 시작' 확인 — 재개합니다.")
                        if not stop_dumped:
                            # 261218a: 이번 정지의 첫 재개 — 미끼 부족 팝업 자리를 그림으로 남긴다(팝업을 놓쳤는지 나중에 보게)
                            stop_dumped = True
                            _dump_ocr_crop("stop_popup", REGION_NO_BAIT, _ocr_region(REGION_NO_BAIT))
                        _resume_fishing()
                        self.stop_event.wait(0.5)
                        continue
            else:
                fail_streak += 1
                set_status("parsefail")
                if away:
                    pass                      # 들어올 때 한 번 알렸다 — 사이클마다 찍지 않는다
                elif frozen:
                    print(f"[{now}] 수량 판독 건너뜀({fail_streak}) — 게임 화면 그림이 {age:.0f}초째 그대로")
                else:
                    print(f"[{now}] 수량 파싱 실패({fail_streak}) — "
                          f"직전 간격 {interval:.0f}초 유지 "
                          f"(OCR 원문='{_last_tank_ocr}')")
                # 접속 끊김 확인 — GUI에서는 종료하지 않고 '대기'로 전환
                if not frozen and _detect_disconnect():
                    print("\n[긴급] 게임이 튕겼습니다")
                    send_report("x,d")
                    set_status("disconnect")
                    print("[안내] 낚시를 중지하고 대기합니다. 게임 재접속 후 "
                          "'자동 감지' -> '시작'을 눌러 재개하세요.")
                    return

                # 판독 실패 대비 자동 회수(261216c): 창 최소화 등으로 못 읽어도 마지막 판독 성공을
                # 기준으로 (회수 조건 − 그때 수량) × 최소 획득 시간 뒤에 회수한다. 회수 루틴은
                # bring_game_to_front 로 최소화된 창도 되살려 앞으로 부른다.
                ms = (est.get("minsec") if est else None) or est_minsec
                if away:
                    pass                      # 다른 콘텐츠 중 — 세지도, 회수하지도 않는다
                elif est is None or not ms:
                    if not est_noted:
                        print(f"[{now}] 자동 회수 예정 없음 — "
                              + ("이번 실행에서 살림망을 읽은 적이 없습니다" if est is None
                                 else "최소 획득 시간을 읽은 적이 없습니다"))
                        est_noted = True
                else:
                    target = est["mx"] - TANK_COLLECT_MARGIN
                    left_fish = max(0, target - est["cur"])
                    due = est["t"] + left_fish * ms if est_retry_at is None else est_retry_at
                    remain = due - time.monotonic()
                    if not est_noted:
                        print(f"[{now}] 자동 회수 예정: 마지막 판독 {est['cur']}/{est['mx']}"
                              f"({time.strftime('%H:%M:%S', time.localtime(est['wall']))}) — "
                              f"회수 조건 {target}개까지 {left_fish}마리 × 최소 {ms}초 = "
                              f"{left_fish * ms}초 → "
                              f"{time.strftime('%H:%M:%S', time.localtime(time.time() + max(0.0, remain)))}"
                              f" (지금부터 {_fmt_dur(remain)}). 그 전에 다시 읽히면 취소합니다")
                        est_noted = True
                    if remain <= 0:
                        print(f"[{now}] [자동 회수] 살림망을 계속 못 읽어 예정 시각이 됐습니다 — "
                              f"회수 루틴을 실행합니다")
                        _stop_watch_capture()
                        if run_fishing_routine():
                            est = _est_base((0, est["mx"]), ms)       # 비웠다 → 0마리부터 다시 센다
                            est_retry_at, est_retry_gap, est_noted = None, ESTIMATE_RETRY_SEC, False
                        else:
                            est_retry_at = time.monotonic() + est_retry_gap
                            print(f" -> [자동 회수] 완료를 확인하지 못했습니다 — "
                                  f"{_fmt_dur(est_retry_gap)} 뒤 다시 시도합니다")
                            est_retry_gap = min(est_retry_gap * 2, ESTIMATE_RETRY_MAX)
                        self.stop_event.wait(0.5)
                        continue
                    interval = max(1.0, min(interval, remain))    # 예정 시각을 넘겨 자지 않는다

            self.stop_event.wait(interval)

    # --- 일반 타이머 모드 ---
    def _timer_loop(self):
        interval_sec = self.interval_min * 60.0
        print(f"\n=== [타이머 모드] {self.interval_min:g}분 주기 ===")
        set_status("fishing")

        while not self.stop_event.is_set():
            run_fishing_routine()
            if self.stop_event.is_set():
                break
            next_time = time.strftime('%H:%M:%S', time.localtime(time.time() + interval_sec))
            print(f"[대기] 다음 실행: {next_time} ({self.interval_min:g}분 후)")
            self.stop_event.wait(interval_sec)


# ============================================================
# [11. GUI]
# ============================================================
FONT = ("맑은 고딕", 10)
FONT_SMALL = ("맑은 고딕", 9)
FONT_BIG = ("맑은 고딕", 14, "bold")
BTN_GRAY = "#d9d9d9"

THEME = {
    "light": {"bg": "white", "fg": "black", "entry_bg": "white",
              "log_bg": "white", "select": "white"},
    "dark":  {"bg": "black", "fg": "white", "entry_bg": "#1f1f1f",
              "log_bg": "black", "select": "#333333"},
}


class BlackoutOverlay:
    """'취침 모드' 암막 — 화면 전체를 덮는 검은 창. **클릭은 통과한다.**

    화면 보호기는 어떤 입력이든 들어오면 스스로 종료하도록 설계돼 있어, 매크로가
    클릭을 보내는 순간 풀린다(매크로 입력은 드라이버 수준에 주입되어 사람 입력과
    구분되지 않는다). 이 창은 그 제약이 없어 **루틴이 도는 동안에도 암막이
    유지된다** — 그것이 이 기능의 존재 이유다.

    실측으로 확인한 세 가지가 전부 필수다(260909b — 하나라도 어기면 깨진다):

    1. **HWND는 `GetAncestor(winfo_id(), GA_ROOT)`로 얻는다.** `GetParent`는
       최상위 창에서 부모가 아니라 **소유자**(앱 root)를 돌려주므로, 그것에
       스타일을 붙이면 정작 검은 창은 그대로 남아 **보이지도 않으면서 클릭만
       삼키는 창**이 된다(실제로 겪었다 — 화면은 안 검은데 사용자·매크로 클릭이
       모두 먹혔다). 실측: `winfo_id`=TkChild, `GA_ROOT`=TkTopLevel.
    2. **`WS_EX_LAYERED`는 tkinter의 `-alpha`가 붙이게 한다.** SetWindowLong으로
       직접 붙이면 레이어 표면이 비어 창이 보이지 않는다.
    3. **`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`를 반드시 건다.**
       안 걸면 **화면 캡처에 이 검은 창이 잡혀 direct 모드의 퀴즈 인식이
       전멸한다**(direct 모드의 `grab_region_rgb`는 pyautogui = 화면 캡처).
       실측: 미적용이면 pyautogui가 검은픽셀 100%, 적용하면 0%(화면에는 그대로
       검게 보인다). WGC(감시 모드 포함)는 창을 직접 캡처하므로 무관하다.

    해제 조건: **실제** 키보드/마우스/터치 입력, 매크로 중지·종료, 원격 제어 명령.
    매크로 자신의 입력으로는 풀리지 않는다 — 저수준 훅의 INJECTED 플래그와
    `_mark_own_input`이 남기는 시간 창으로 걸러낸다. 훅 설치가 실패하면
    `GetLastInputInfo` 폴링으로 물러선다(해제 수단이 아예 없어지면 사용자가 검은
    화면에 갇히므로 폴백을 반드시 남긴다)."""

    _GWL_EXSTYLE = -20
    _WS_EX_TRANSPARENT = 0x00000020
    _WS_EX_NOACTIVATE = 0x08000000
    _WS_EX_TOOLWINDOW = 0x00000080
    _WS_EX_LAYERED = 0x00080000
    _GA_ROOT = 2
    _HWND_TOPMOST = -1
    _HWND_TOP = 0
    _SWP_NOACTIVATE = 0x0010
    _SWP_SHOWWINDOW = 0x0040
    _SWP_NOSIZE = 0x0001
    _SWP_NOMOVE = 0x0002
    _WDA_EXCLUDEFROMCAPTURE = 0x11
    _WH_KEYBOARD_LL = 13
    _WH_MOUSE_LL = 14
    _LLKHF_INJECTED = 0x10
    _LLMHF_INJECTED = 0x01
    _WM_MOUSEMOVE = 0x0200
    _SM = (76, 77, 78, 79)      # X/Y/CX/CY VIRTUALSCREEN

    class _KBD(ctypes.Structure):
        _fields_ = [("vkCode", ctypes.c_ulong), ("scanCode", ctypes.c_ulong),
                    ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_void_p)]

    class _MS(ctypes.Structure):
        _fields_ = [("pt", POINT), ("mouseData", ctypes.c_ulong),
                    ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_void_p)]

    class _LASTINPUT(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]

    def __init__(self, root, on_release=None):
        self.root = root
        self.on_release = on_release
        self.alive = False
        self.win = None
        self.hwnd = 0
        self._hooks = []
        self._hook_refs = []
        self._hook_stop = threading.Event()
        self._poll_id = None
        self._last_tick = None
        # 훅이 실제로 도는지 확인하는 계수기(해제가 안 될 때 원인을 가르는 유일한
        # 근거다 — '사용자가 입력을 안 했다'와 '훅이 안 잡는다'를 구분한다).
        self.seen = {"key_inj": 0, "key_real": 0, "ms_inj": 0, "ms_real": 0}
        self._u32 = ctypes.windll.user32
        try:
            self._build()
            self.alive = True
        except Exception:
            print("[취침 모드] 암막 창 생성 실패")
            traceback.print_exc()
            self._teardown()
            return
        self._install_release_watch()
        self._tick()

    # ---------- 창 ----------
    def _build(self):
        u = self._u32
        self.win = tk.Toplevel(self.root)
        self.win.title("DOMIMAN_BLACKOUT")
        self.win.configure(bg="black")
        x, y, cw, ch = (u.GetSystemMetrics(m) for m in self._SM)
        self.rect = (x, y, cw, ch)
        self.win.geometry(f"{cw}x{ch}+{x}+{y}")
        self.win.overrideredirect(True)
        self.win.attributes("-alpha", 0.999)   # Tk가 WS_EX_LAYERED를 직접 붙인다
        self.win.attributes("-topmost", True)
        tk.Frame(self.win, bg="black").pack(fill="both", expand=True)
        self.win.update()
        cid = self.win.winfo_id()
        self.hwnd = u.GetAncestor(cid, self._GA_ROOT) or cid
        ex = u.GetWindowLongW(self.hwnd, self._GWL_EXSTYLE)
        u.SetWindowLongW(self.hwnd, self._GWL_EXSTYLE,
                         ex | self._WS_EX_TRANSPARENT | self._WS_EX_NOACTIVATE
                         | self._WS_EX_TOOLWINDOW)
        ok = u.SetWindowDisplayAffinity(self.hwnd, self._WDA_EXCLUDEFROMCAPTURE)
        if not ok:
            print("[취침 모드] 경고: 화면 캡처 제외 설정에 실패했습니다 — "
                  "1080p 모드에서는 인식이 가려질 수 있습니다.")
        self.win.update()
        self._place()
        self._reassert()

    def _place(self):
        """최초 배치 — 가상 화면 전체를 덮고 최상위로."""
        x, y, cw, ch = self.rect
        self._u32.SetWindowPos(self.hwnd, self._HWND_TOPMOST, x, y, cw, ch,
                               self._SWP_NOACTIVATE | self._SWP_SHOWWINDOW)

    def _reassert(self):
        """게임 창을 앞으로 불러도 암막이 위에 남게 z순서를 다시 주장한다.

        **`HWND_TOPMOST`를 다시 거는 것으로는 안 된다(260911a, 실측):** 게임은
        포그라운드가 되면 **스스로 `WS_EX_TOPMOST`가 된다**(실측: 호출 전 False
        -> 호출 후 True). 그러면 암막과 게임이 같은 최상위 무리에 들어가는데,
        **이미 최상위인 창에 `HWND_TOPMOST`를 재적용해도 무리 안 순서는 바뀌지
        않는다** — 그래서 루틴이 한 번 돌고 나면 '암막 위에 게임창만 덩그러니'
        뜨는 증상이 났다(실측 z: 오버레이 3 / 게임 2).

        `HWND_TOP`은 **최상위 무리의 맨 위로** 올려준다(실측 복구 O, z 2/3으로
        역전). `NOTOPMOST -> TOPMOST` 토글도 되지만 한 순간 최상위를 내려놓아
        깜빡일 수 있으므로 쓰지 않는다. 위치·크기는 건드리지 않는다
        (`SWP_NOMOVE|SWP_NOSIZE`) — 재배치는 `_place`가 한 번만 한다."""
        if not self.alive or not self.hwnd:
            return
        self._u32.SetWindowPos(self.hwnd, self._HWND_TOP, 0, 0, 0, 0,
                               self._SWP_NOMOVE | self._SWP_NOSIZE
                               | self._SWP_NOACTIVATE)

    # ---------- 해제 감시 ----------
    def _install_release_watch(self):
        proto = ctypes.CFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                                 ctypes.c_size_t, ctypes.c_void_p)
        u = self._u32
        u.CallNextHookEx.restype = ctypes.c_ssize_t
        u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                     ctypes.c_size_t, ctypes.c_void_p]
        u.SetWindowsHookExW.restype = ctypes.c_void_p

        def kb(code, wp, lp):
            try:
                if code == 0:
                    st = ctypes.cast(lp, ctypes.POINTER(self._KBD)).contents
                    inj = bool(st.flags & self._LLKHF_INJECTED)
                    self.seen["key_inj" if inj else "key_real"] += 1
                    if not inj and not _own_input_recently():
                        self._request_release("실제 키보드 입력")
            except Exception:
                pass
            return u.CallNextHookEx(None, code, wp, lp)

        def ms(code, wp, lp):
            try:
                if code == 0:
                    st = ctypes.cast(lp, ctypes.POINTER(self._MS)).contents
                    inj = bool(st.flags & self._LLMHF_INJECTED)
                    self.seen["ms_inj" if inj else "ms_real"] += 1
                    if not inj and not _own_input_recently():
                        self._request_release("실제 마우스/터치 입력")
            except Exception:
                pass
            return u.CallNextHookEx(None, code, wp, lp)

        self._hook_refs = [proto(kb), proto(ms)]

        def run():
            hs = []
            for wh, fn in ((self._WH_KEYBOARD_LL, self._hook_refs[0]),
                           (self._WH_MOUSE_LL, self._hook_refs[1])):
                h = u.SetWindowsHookExW(wh, fn, None, 0)
                if h:
                    hs.append(h)
            self._hooks = hs
            if len(hs) < 2:
                print("[취침 모드] 저수준 입력 훅 설치 실패 — "
                      "마지막 입력 시각 폴링으로 해제를 감시합니다.")
                return
            buf = ctypes.create_string_buffer(64)   # MSG 구조체 자리(내용은 안 읽음)
            while not self._hook_stop.is_set():
                if u.PeekMessageW(buf, None, 0, 0, 1):
                    u.DispatchMessageW(buf)
                else:
                    time.sleep(0.01)
            for h in hs:
                u.UnhookWindowsHookEx(h)

        threading.Thread(target=run, daemon=True).start()

    def _last_input_tick(self):
        li = self._LASTINPUT()
        li.cbSize = ctypes.sizeof(li)
        if not self._u32.GetLastInputInfo(ctypes.byref(li)):
            return None
        return int(li.dwTime)

    def _tick(self):
        """0.25초마다 최상위 재주장 + (훅이 없을 때) 입력 시각 폴백 감시."""
        if not self.alive:
            return
        self._reassert()
        if len(self._hooks) < 2:
            t = self._last_input_tick()
            if t is not None:
                if self._last_tick is None:
                    self._last_tick = t
                elif t != self._last_tick:
                    self._last_tick = t
                    if not _own_input_recently():
                        self._request_release("실제 입력 감지(폴백)")
                        return
        self._poll_id = self.root.after(250, self._tick)

    def _request_release(self, why):
        """훅 스레드에서 불릴 수 있으므로 메인 스레드로 넘긴다(tkinter 제약)."""
        try:
            self.root.after(0, lambda: self.release(why))
        except Exception:
            pass

    # ---------- 해제 ----------
    def release(self, why="요청"):
        if not self.alive:
            return
        self.alive = False
        self._teardown()
        cb, self.on_release = self.on_release, None
        if cb:
            cb(why)

    def _teardown(self):
        self._hook_stop.set()
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None


class ScreenshotWindow:
    """받은 스크린샷을 보여주는 별도 창(표시 + 확대/축소 + 저장 + 클립보드).

    **matplotlib을 쓰지 않는다(중요):** domiman.spec의 excludes에 들어 있고, ⟳
    업데이트는 domiman.py 한 파일만 갈아치우므로 **exe 사용자는 새 의존성을 받을 수
    없다**(재설치 전까지 ModuleNotFoundError). 이미 번들에 있는 tkinter와 cv2만으로
    같은 일을 한다 — 표시는 Canvas + PhotoImage(PNG), 배율·저장·클립보드는 cv2.
    """

    def __init__(self, app, png, name):
        self.app = app
        self.png = png                     # 원본 PNG 바이트(저장은 항상 이것)
        self.name = name if name.lower().endswith(".png") else name + ".png"
        self.fit = True                    # True=창에 맞춤, False=1:1
        self.photo = None                  # PhotoImage 참조 유지(GC로 사라지면 빈 창)
        self.bgr = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if self.bgr is None:
            print("[오류] 스크린샷을 읽지 못했습니다(PNG 손상).")
            return

        t = THEME["dark" if app.dark else "light"]
        self.top = top = tk.Toplevel(app.root)
        top.title(f"스크린샷 — {self.name}")
        top.configure(bg=t["bg"])
        try:
            top.iconbitmap(ICON_PATH)
        except Exception:
            pass

        bar = tk.Frame(top, bg=t["bg"])
        bar.pack(fill="x", padx=8, pady=(8, 4))
        self.bt_zoom = tk.Button(bar, text="1:1 보기", font=FONT, bg=BTN_GRAY,
                                 command=self.toggle_zoom)
        self.bt_zoom.pack(side="left")
        tk.Button(bar, text="저장", font=FONT, bg=BTN_GRAY,
                  command=self.save).pack(side="left", padx=(6, 0))
        tk.Button(bar, text="클립보드 복사", font=FONT, bg=BTN_GRAY,
                  command=self.copy_clipboard).pack(side="left", padx=(6, 0))
        tk.Button(bar, text="닫기", font=FONT, bg=BTN_GRAY,
                  command=top.destroy).pack(side="right")

        wrap = tk.Frame(top, bg=t["bg"])
        wrap.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.canvas = tk.Canvas(wrap, bg=t["log_bg"], highlightthickness=0)
        sy = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        sx = tk.Scrollbar(wrap, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self._render()

    # ---------- 표시 ----------
    def _view_limit(self):
        """창이 화면을 넘지 않도록 하는 표시 한도(가로, 세로)."""
        sw = max(640, int(self.top.winfo_screenwidth() * 0.85))
        sh = max(480, int(self.top.winfo_screenheight() * 0.85) - 90)  # 버튼 줄 여유
        return sw, sh

    def _render(self):
        h, w = self.bgr.shape[:2]
        maxw, maxh = self._view_limit()
        r = min(1.0, maxw / w, maxh / h) if self.fit else 1.0
        vw, vh = max(1, int(w * r)), max(1, int(h * r))
        img = (self.bgr if r >= 1.0
               else cv2.resize(self.bgr, (vw, vh), interpolation=cv2.INTER_AREA))
        # 표시용은 다시 인코딩한다(축소본이라 압축 레벨 1로 충분히 작고 빠르다)
        ok, buf = cv2.imencode(".png", img, [int(cv2.IMWRITE_PNG_COMPRESSION), 1])
        if not ok:
            print("[오류] 스크린샷을 표시하지 못했습니다.")
            return
        self.photo = tk.PhotoImage(
            data=base64.b64encode(buf.tobytes()).decode("ascii"))
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.configure(scrollregion=(0, 0, vw, vh),
                              width=min(vw, maxw), height=min(vh, maxh))
        self.bt_zoom.configure(text="1:1 보기" if self.fit else "창에 맞춤")

    def toggle_zoom(self):
        self.fit = not self.fit
        self._render()

    # ---------- 꺼내기 ----------
    def save(self):
        """원본 PNG를 파일로. 대화상자를 못 열면 로그 폴더에 그대로 떨군다
        (exe 번들에 tkinter.filedialog가 없을 수도 있어 지연 임포트 + 폴백)."""
        path = None
        try:
            from tkinter import filedialog
            path = filedialog.asksaveasfilename(
                parent=self.top, title="스크린샷 저장", initialdir=LOG_DIR,
                initialfile=self.name, defaultextension=".png",
                filetypes=[("PNG 이미지", "*.png")])
            if not path:
                return                     # 사용자가 취소
        except Exception:
            path = os.path.join(LOG_DIR, self.name)
        try:
            with open(path, "wb") as fp:
                fp.write(self.png)
            print(f"[스크린샷] 저장했습니다: {path}")
        except Exception as e:
            print(f"[오류] 스크린샷 저장 실패: {e}")

    def copy_clipboard(self):
        """클립보드에 이미지로 넣는다(Windows CF_DIB). BMP로 인코딩한 뒤 앞의 파일
        헤더 14바이트를 떼어 DIB로 만든다 — domichat과 같은 방식이며, 여기서는
        Pillow 대신 cv2로 인코딩한다.

        **GlobalAlloc/GlobalLock의 restype을 반드시 지정해야 한다(64비트 함정):**
        ctypes 기본 반환형이 32비트 int라 핸들·포인터가 잘려 조용히 실패한다."""
        ok, buf = cv2.imencode(".bmp", self.bgr)
        if not ok:
            print("[오류] 클립보드 복사 실패(BMP 변환)")
            return
        dib = buf.tobytes()[14:]
        CF_DIB, GMEM_MOVEABLE = 8, 0x0002
        u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k32.GlobalFree.argtypes = [ctypes.c_void_p]
        u32.OpenClipboard.argtypes = [ctypes.c_void_p]
        u32.SetClipboardData.restype = ctypes.c_void_p
        u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        try:
            if not u32.OpenClipboard(None):
                raise OSError("클립보드를 열 수 없습니다")
            try:
                u32.EmptyClipboard()
                h = k32.GlobalAlloc(GMEM_MOVEABLE, len(dib))
                if not h:
                    raise OSError("메모리 확보 실패")
                ptr = k32.GlobalLock(h)
                if not ptr:
                    k32.GlobalFree(h)
                    raise OSError("메모리 잠금 실패")
                ctypes.memmove(ptr, dib, len(dib))
                k32.GlobalUnlock(h)
                if not u32.SetClipboardData(CF_DIB, h):
                    k32.GlobalFree(h)      # 실패면 메모리 소유권이 넘어가지 않았다
                    raise OSError("클립보드 쓰기 실패")
            finally:
                u32.CloseClipboard()
        except Exception as e:
            print(f"[오류] 클립보드 복사 실패: {e}")
            return
        print("[스크린샷] 클립보드에 복사했습니다.")


class BaitOrderDialog:
    """'미끼 교체' 순서 창(261217a). 줄 = 순위 · 체크 · 이름 · 수량. 이름을 끌어서 순서를 바꾸고 체크한 것만 교체 대상.
    [저장]이면 on_save([[이름, 체크], …], 사용 중 이름|None), [취소]·✕·Esc 면 아무것도 바꾸지 않는다.
    1번 줄이 '사용 중' 미끼면 그 줄은 맨 위에 고정한다(사용자: 첫 번째는 무조건 사용 중인 미끼).
    수량은 버튼을 누른 순간의 참고값이다(갱신하지 않는다)."""

    def __init__(self, app, items, who, on_save, remote=False):
        self.app, self.on_save, self.remote = app, on_save, remote
        self.items = [dict(it) for it in items]
        self.pinned = bool(self.items) and self.items[0].get("use", False)
        self.vars, self.w = {}, {}
        self._drag = None
        dark = app.dark
        t = THEME["dark" if dark else "light"]
        self.bg, self.fg = t["bg"], t["fg"]
        self.row_bg = "#1c1c1c" if dark else "#f2f2f2"
        self.drag_bg = "#20384f" if dark else "#cfe8ff"
        top = self.top = tk.Toplevel(app.root)
        top.title(f"미끼 교체 — {who}")
        top.resizable(False, False)
        top.configure(bg=self.bg)
        try:
            top.iconbitmap(ICON_PATH)
        except Exception:
            pass
        top.transient(app.root)
        top.protocol("WM_DELETE_WINDOW", self.cancel)
        top.bind("<Escape>", lambda e: self.cancel())

        tk.Label(top, text="체크한 미끼만 위에서부터 차례로 교체합니다.\n이름을 끌어서 순서를 바꿀 수 있습니다.",
                 font=FONT_SMALL, bg=self.bg, fg=self.fg, justify="left").pack(anchor="w", padx=12, pady=(10, 2))
        if self.items and not self.pinned:
            tk.Label(top, text="사용 중인 미끼가 없거나 교체 목록 밖의 미끼입니다.", font=FONT_SMALL,
                     bg=self.bg, fg="#888888").pack(anchor="w", padx=12)
        self.box = tk.Frame(top, bg=self.bg)
        self.box.pack(padx=12, pady=6, fill="x")
        if not self.items:
            tk.Label(self.box, text="교체할 수 있는 미끼가 없습니다.", font=FONT, bg=self.bg,
                     fg=self.fg).grid(row=0, column=0, padx=8, pady=8)
        for it in self.items:
            self._build_row(it)
        btns = tk.Frame(top, bg=self.bg)
        btns.pack(pady=(4, 12))
        tk.Button(btns, text="취소", font=FONT, bg=BTN_GRAY, width=8,
                  command=self.cancel).pack(side="left", padx=6)
        tk.Button(btns, text="저장", font=FONT, bg=BTN_GRAY, width=8,
                  command=self.save).pack(side="left", padx=6)
        self._layout()
        top.update_idletasks()
        r = app.root
        x = r.winfo_rootx() + max(0, (r.winfo_width() - top.winfo_reqwidth()) // 2)
        y = r.winfo_rooty() + max(0, (r.winfo_height() - top.winfo_reqheight()) // 3)
        top.geometry(f"+{x}+{y}")
        # 미끼 창을 읽고 나면 게임 창이 앞(게임은 앞에 오면 스스로 TOPMOST)이라 이 창이 그 뒤에 숨는다 —
        # 맨 위 창으로 띄운다(TOPMOST 무리의 맨 위에 새로 들어가 게임 위에 보인다).
        # **_force_foreground 를 쓰지 말 것(261217a 실측):** 그 ALT 키 트릭이 tkinter 창에서는 메뉴 모드를 켜
        # 다음 입력이 올 때까지 창 전체가 멈췄다(게임 창에는 무해하던 방법).
        top.attributes("-topmost", True)
        top.lift()
        try:
            win32gui.BringWindowToTop(ctypes.windll.user32.GetAncestor(top.winfo_id(), 2))
        except Exception:
            pass
        try:
            top.grab_set()
        except Exception:
            pass
        top.focus_force()

    def _build_row(self, it):
        n = it["name"]
        fr = tk.Frame(self.box, bg=self.row_bg)
        var = tk.BooleanVar(value=bool(it.get("on")))
        self.vars[n] = var
        rank = tk.Label(fr, text="", font=FONT, width=3, anchor="e", bg=self.row_bg, fg=self.fg)
        cb = tk.Checkbutton(fr, variable=var, bg=self.row_bg, activebackground=self.row_bg,
                            fg=self.fg, activeforeground=self.fg,       # 체크 표시 색(다크 모드에서 보이게)
                            selectcolor=THEME["dark" if self.app.dark else "light"]["select"])
        name = tk.Label(fr, text=n, font=FONT, width=18, anchor="w", bg=self.row_bg, fg=self.fg)
        tag = tk.Label(fr, text="사용 중" if it.get("use") else "", font=FONT_SMALL, width=6,
                       bg=self.row_bg, fg="#e0367a")
        c = it.get("count")
        cnt = tk.Label(fr, text=(f"{c}개" if c is not None else "?개"), font=FONT, width=9,
                       anchor="e", bg=self.row_bg, fg=self.fg)
        rank.pack(side="left", padx=(4, 0))
        cb.pack(side="left")
        name.pack(side="left")
        tag.pack(side="left")
        cnt.pack(side="left", padx=(0, 8))
        self.w[n] = (fr, rank, name, tag, cnt)
        movable = not (self.pinned and it is self.items[0])
        for wd in (fr, rank, name, tag, cnt):
            if movable:
                wd.configure(cursor="sb_v_double_arrow")
                wd.bind("<ButtonPress-1>", lambda e, nm=n: self._drag_start(nm))
                wd.bind("<B1-Motion>", self._drag_move)
                wd.bind("<ButtonRelease-1>", lambda e: self._drag_end())

    def _layout(self):
        for i, it in enumerate(self.items):
            fr, rank = self.w[it["name"]][0], self.w[it["name"]][1]
            fr.grid(row=i, column=0, sticky="ew", pady=1)
            rank.configure(text=str(i + 1))

    def _paint(self, n, bg):
        for wd in self.w[n]:
            wd.configure(bg=bg)

    def _drag_start(self, n):
        self._drag = n
        self._paint(n, self.drag_bg)

    def _drag_move(self, e):
        if not self._drag:
            return
        fr0 = self.w[self.items[0]["name"]][0]
        row_h = max(1, fr0.winfo_height() + 2)
        y = e.y_root - self.box.winfo_rooty()
        lo = 1 if self.pinned else 0
        idx = min(max(int(y // row_h), lo), len(self.items) - 1)
        cur = next(i for i, it in enumerate(self.items) if it["name"] == self._drag)
        if idx != cur:
            self.items.insert(idx, self.items.pop(cur))
            self._layout()

    def _drag_end(self):
        if self._drag:
            self._paint(self._drag, self.row_bg)
        self._drag = None

    def close(self):
        if self.app._bait_dlg is self:
            self.app._bait_dlg = None
        try:
            self.top.grab_release()
            self.top.destroy()
        except Exception:
            pass

    def cancel(self):
        self.close()
        print("[미끼 교체] 취소 — 교체 순서를 바꾸지 않았습니다.")

    def save(self):
        order = [[it["name"], bool(self.vars[it["name"]].get())] for it in self.items]
        in_use = next((it["name"] for it in self.items if it.get("use")), None)
        self.close()
        self.on_save(order, in_use)


class DomimanApp:
    def __init__(self, root):
        self.root = root
        self.worker = None
        self.dark = False
        self.res_auto = None       # True=자동감지, False=직접설정, None=미설정
        self.ocr_ready = False
        self.current_status_key = "loading"
        self.exit_after_id = None    # 예약 종료 after() 핸들 (원격 Y로만 걸린다)
        self.exit_deadline = None    # 예약 종료 시각(epoch), None=비활성
        self._sched_ticking = False
        self.manual_collect = None   # 즉시 회수 스레드

        # --- 원격 제어(domichat) 상태 ---
        _cfg = load_config()
        self.server_ip = str(_cfg.get("ip") or "")
        self.saved_id = str(_cfg.get("id") or "")
        self.cert_fp = str(_cfg.get("cert_fp") or "") or None
        self.pc_list = [str(n) for n in _cfg.get("pc_list", [])
                        if re.fullmatch(r"[A-Za-z0-9_-]+", str(n))]
        _bait_state_load()               # 저장해 둔 미끼 교체 순서(261217a)
        self.bait_scanning = False       # 이 PC에서 미끼 창을 읽는 중(로컬 버튼·원격 L)
        self.bait_wait = None            # 원격: L ack 를 받고 결과를 기다리는 중(시각)|None
        self._bait_dlg = None            # 열려 있는 미끼 순서 창
        self._ui_q = queue.Queue()       # 배경 스레드 → 메인 스레드로 넘길 일(_poll_chat_queue 가 비운다)
        self.remote_target = None        # None=로컬(이 PC), str=제어 중인 PC(ID)
        self.pending = None              # {"kind": str, "sent": epoch} 응답 대기
        self.remote_running_shown = None # 원격 시작/중지 버튼 표시 상태
        self._local_snapshot = None      # 원격 진입 전 로컬 설정 백업
        self._applying_remote = False    # 원격 상태 반영 중(트레이스 발신 억제)
        self._timer_debounce_id = None   # 원격 타이머 3초 디바운스
        self._res_top = None             # 해상도 팝업 위젯들
        self._login_top = None           # 로그인 창
        self.my_room_ready = False       # 내 방(피제어용) 준비 완료 여부
        self.joining_room = None         # 제어 대상 방 입장 시도 중
        self.shot_wait = None            # 스크린샷 대기 상태(제어 측)
        self.remote_tank = None          # 제어 대상의 최근 수량: (cur,mx)|"fail"|None
        self.blackout = None             # 취침 모드 암막(BlackoutOverlay)|None

        root.title("domiman.py")
        try:
            root.iconbitmap(ICON_PATH)   # 기본 tkinter 깃털 아이콘 대신 앱 아이콘
        except Exception:
            pass
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_exit)

        self._build_widgets()
        self._apply_theme()
        self._update_swap_visibility()
        self.set_status("loading")
        self._set_login_display()
        self._apply_ui_locks()

        global _status_cb
        _status_cb = self._post_status

        threading.Thread(target=self._load_ocr, daemon=True).start()
        self.root.after(300, self._auto_detect_resolution)
        self.root.after(100, self._poll_log_queue)
        self.root.after(250, self._poll_chat_queue)

        print("[시스템] domiman 시작. OCR 모델을 불러오는 중입니다...")

        # 체크박스 기본값을 전역 chat_enabled 에 반영(둘이 어긋나지 않도록 토글
        # 핸들러를 그대로 재사용한다).
        self.on_chat_toggle()
        # 로그아웃하지 않았다면 저장된 자격으로 자동 로그인한다.
        if self.server_ip and self.saved_id and load_secret_pw():
            self.root.after(400, lambda: self.do_login(
                self.server_ip, self.saved_id, load_secret_pw(), auto=True))

    # ---------- 위젯 구성 (엑셀 B2:H26 목업 기반) ----------
    def _build_widgets(self):
        r = self.root
        pad = {"padx": 6, "pady": 3}

        self.frame = tk.Frame(r)
        self.frame.pack(fill="both", expand=True, padx=8, pady=8)
        f = self.frame

        # 우측 버튼 열(col 2) 왼쪽 여백(상태 문구는 고정 2줄 줄바꿈으로 처리)
        pad_r = {"padx": (12, 6), "pady": 3}

        # -- 최상단: 제어PC 변경 버튼(창 폭 대부분) + 업데이트 확인 버튼(우측 끝) --
        self.bt_pc = tk.Button(f, text=MY_ID, font=FONT, bg=BTN_GRAY,
                               command=self.on_pc_button)
        self.bt_pc.grid(row=0, column=0, columnspan=3, sticky="ew",
                        padx=6, pady=(3, 8))
        self.bt_update = tk.Button(f, text="⟳", font=FONT, bg=BTN_GRAY,
                                   command=self.on_check_update)
        self.bt_update.grid(row=0, column=3, sticky="ew", padx=6, pady=(3, 8))

        # -- 해상도 행 --
        self.lb_res_t = tk.Label(f, text="해상도", font=FONT)
        self.lb_res_t.grid(row=1, column=0, sticky="w", **pad)
        self.lb_res = tk.Label(f, text="감지 중", font=FONT, width=24, anchor="w")
        self.lb_res.grid(row=1, column=1, sticky="w", **pad)
        self.bt_res_manual = tk.Button(f, text="직접 설정", font=FONT, bg=BTN_GRAY,
                                       command=self.on_res_manual)
        self.bt_res_manual.grid(row=1, column=2, sticky="ew", **pad_r)
        self.bt_res_auto = tk.Button(f, text="자동 감지", font=FONT, bg=BTN_GRAY,
                                     command=self.on_res_auto)
        self.bt_res_auto.grid(row=1, column=3, sticky="ew", **pad)

        # -- 타이머 행 (숫자만 입력 가능) --
        self.lb_timer_t = tk.Label(f, text="타이머", font=FONT)
        self.lb_timer_t.grid(row=2, column=0, sticky="w", **pad)
        self.var_timer = tk.StringVar(value="0")
        self.var_timer.trace_add("write", lambda *a: self._on_timer_changed())
        vcmd_num = (r.register(
            lambda P: re.fullmatch(r"\d*\.?\d*", P) is not None), "%P")
        self.en_timer = tk.Entry(f, textvariable=self.var_timer, font=FONT,
                                 width=10, validate="key", validatecommand=vcmd_num)
        self.en_timer.grid(row=2, column=1, sticky="w", **pad)
        self.lb_timer_min = tk.Label(f, text="(분)", font=FONT)
        self.lb_timer_min.grid(row=2, column=2, sticky="w", **pad)

        self.lb_timer_hint = tk.Label(
            f, text="0을 입력하면 살림망 감시 모드로 작동합니다.", font=FONT_SMALL)
        self.lb_timer_hint.grid(row=3, column=0, columnspan=3, sticky="w", **pad)

        # -- 체크박스 2x2 + 시작/중지 큰 버튼 --
        # 기본 켜짐. 실제 활성화(chat_enabled)는 __init__ 끝의 on_chat_toggle()이
        # 이 값에서 맞춰가므로, 기본값은 여기 한 곳만 고치면 된다.
        self.var_chat = tk.BooleanVar(value=True)
        self.cb_chat = tk.Checkbutton(f, text="domichat 메시지", font=FONT,
                                      variable=self.var_chat, command=self.on_chat_toggle)
        self.cb_chat.grid(row=4, column=0, sticky="w", **pad)

        # 원격 제어 모드에서 위 체크박스 자리를 그대로 차지하는 버튼(같은 칸).
        # 그 체크박스는 원격에서 늘 봉인되므로 죽은 칸을 두는 대신 여기에 둔다.
        # 바꿔 끼우는 것은 _update_remote_widgets().
        self.bt_shot = tk.Button(f, text="스크린샷", font=FONT, bg=BTN_GRAY,
                                 command=self.on_screenshot)
        self.bt_shot.grid(row=4, column=0, sticky="w", **pad)
        self.bt_shot.grid_remove()
        # 버튼이 체크박스보다 좁아서, 그냥 바꿔 끼우면 원격 모드에서 **창 너비가
        # 20px쯤 줄어 창이 튄다**(resizable(False)라 내용이 폭을 정한다). 이 칸의
        # 최소 폭을 체크박스 기준으로 못 박아 두 모드의 창 크기를 같게 유지한다.
        f.columnconfigure(0, minsize=self.cb_chat.winfo_reqwidth() + 12)

        self.var_rod = tk.BooleanVar(value=True)
        self.cb_rod = tk.Checkbutton(f, text="낚싯대 자동교체", font=FONT,
                                     variable=self.var_rod,
                                     command=self._on_flag_toggle)
        self.cb_rod.grid(row=4, column=1, sticky="w", **pad)

        self.bt_tank_check = tk.Button(f, text="실시간 수량확인", font=FONT, bg=BTN_GRAY,
                                       command=self.on_tank_check)
        self.bt_tank_check.grid(row=5, column=0, sticky="w", **pad)

        self.var_bait = tk.BooleanVar(value=True)
        self.cb_bait = tk.Checkbutton(f, text="미끼 자동교체", font=FONT,
                                      variable=self.var_bait,
                                      command=self._on_flag_toggle)
        self.cb_bait.grid(row=5, column=1, sticky="w", **pad)
        self.var_bait.trace_add("write", lambda *a: self._apply_ui_locks())

        self.bt_start = tk.Button(f, text="시작", font=FONT_BIG, bg="#2eab4f",
                                  fg="white", width=10, height=2,
                                  command=self.on_start_stop)
        self.bt_start.grid(row=4, column=2, rowspan=3, columnspan=2,
                           sticky="nsew", padx=(12, 6), pady=4)

        self.lb_swap_hint = tk.Label(
            f, text="낚싯대, 미끼 자동교체는 살림망 감시 모드에서만 사용 가능합니다.",
            font=FONT_SMALL)
        self.lb_swap_hint.grid(row=6, column=0, columnspan=2, sticky="w", **pad)

        # -- 로그인/로그아웃 + 접속 정보 표시 + 미끼 교체/즉시 회수 --
        # 예전의 '이름'·'채널' 입력란 자리를 그대로 쓴다: 라벨 자리에는 버튼,
        # 입력란 자리에는 **읽기 전용 표시**(위=IP, 아래=ID).
        self.bt_login = tk.Button(f, text="로그인", font=FONT, bg=BTN_GRAY,
                                  command=self.open_login)
        self.bt_login.grid(row=7, column=0, sticky="ew", **pad)
        self.var_name = tk.StringVar(value="")      # 접속된 서버 IP 표시
        self.en_name = tk.Label(f, textvariable=self.var_name, font=FONT,
                                width=18, anchor="w")
        self.en_name.grid(row=7, column=1, sticky="w", **pad)

        # 예전 '예약 종료' → 261101b 'BGOD 켜기' → **261217a '미끼 교체'**(사용자): 미끼 창을 읽어 교체 순서를 정한다.
        # '미끼 자동교체'가 체크돼 있어야 눌린다(_apply_ui_locks). 원격 모드면 피제어 PC에 L 명령.
        self.bt_bait = tk.Button(f, text="미끼 교체", font=FONT, bg=BTN_GRAY,
                                 command=self.on_bait_button)
        self.bt_bait.grid(row=7, column=2, sticky="ew", **pad_r)
        self.bt_collect_now = tk.Button(f, text="즉시 회수", font=FONT, bg=BTN_GRAY,
                                        command=self.on_collect_now)
        self.bt_collect_now.grid(row=7, column=3, sticky="ew", **pad)

        self.bt_logout = tk.Button(f, text="로그아웃", font=FONT, bg=BTN_GRAY,
                                   command=self.do_logout)
        self.bt_logout.grid(row=8, column=0, sticky="ew", **pad)
        self.var_chan = tk.StringVar(value="")      # 로그인한 ID 표시
        self.en_chan = tk.Label(f, textvariable=self.var_chan, font=FONT,
                                width=18, anchor="w")
        self.en_chan.grid(row=8, column=1, sticky="w", **pad)

        self.lb_name_warn = tk.Label(f, text="", font=FONT_SMALL, fg="red")
        self.lb_name_warn.grid(row=9, column=0, columnspan=2, sticky="w", **pad)
        self.lb_name_warn.grid_remove()

        # -- 상태 문구 + 다크모드/종료 --
        # 긴 문구는 라벨 안에서 줄바꿈. 높이 2줄을 항상 확보해 두어
        # 줄바꿈이 생겨도 창 크기가 변하지 않는다.
        self.lb_status_t = tk.Label(f, text="상태 문구", font=FONT)
        self.lb_status_t.grid(row=10, column=0, sticky="w", **pad)
        _status_w = 30
        _wrap_px = tkfont.Font(font=FONT).measure("0") * _status_w - 8
        self.lb_status = tk.Label(f, text="", font=FONT, anchor="nw",
                                  justify="left", width=_status_w, height=2,
                                  wraplength=_wrap_px)
        self.lb_status.grid(row=10, column=1, sticky="w", **pad)
        self.bt_dark = tk.Button(f, text="다크모드", font=FONT, bg=BTN_GRAY,
                                 command=self.on_dark_toggle)
        self.bt_dark.grid(row=10, column=2, sticky="ew", **pad_r)
        self.bt_exit = tk.Button(f, text="프로그램 종료", font=FONT, bg=BTN_GRAY,
                                 command=self.on_exit_button)
        self.bt_exit.grid(row=10, column=3, sticky="ew", **pad)

        # -- 로그 헤더 --
        self.lb_log_t = tk.Label(f, text="로그", font=FONT)
        self.lb_log_t.grid(row=11, column=0, sticky="w", **pad)
        hdr = tk.Frame(f)
        hdr.grid(row=11, column=1, sticky="w", **pad)
        self.frame_loghdr = hdr
        self.bt_log_fold = tk.Button(hdr, text="vvv", font=FONT, bg=BTN_GRAY,
                                     width=5, command=self.on_log_fold)
        self.bt_log_fold.pack(side="left", padx=(0, 4))
        self.bt_log_clear = tk.Button(hdr, text="x", font=FONT, bg=BTN_GRAY,
                                      width=3, command=self.on_log_clear)
        self.bt_log_clear.pack(side="left")
        self.var_logsave = tk.BooleanVar(value=False)
        self.cb_logsave = tk.Checkbutton(f, text="로그 저장", font=FONT,
                                         variable=self.var_logsave,
                                         command=self._on_flag_toggle)
        self.cb_logsave.grid(row=11, column=2, sticky="w", **pad)
        # 예전 '로그 내보내기' 자리 — 260909b에 '취침 모드'(암막)로 대체됐다.
        # (로그 내보내기 기능은 완전히 제거. '로그 저장' 체크박스는 그대로 남아
        #  종료 시 전체 로그를 파일로 남긴다 — 별개 기능이다.)
        self.bt_sleep = tk.Button(f, text="취침 모드", font=FONT, bg=BTN_GRAY,
                                  command=self.on_sleep_mode)
        self.bt_sleep.grid(row=11, column=3, sticky="ew", **pad)

        # -- 로그 영역 (기본 숨김) --
        self.frame_log = tk.Frame(f)
        self.frame_log.grid(row=12, column=0, columnspan=4, sticky="nsew", **pad)
        self.txt_log = tk.Text(self.frame_log, height=10, width=78,
                               font=("Consolas", 9), state="disabled", wrap="none")
        self.scroll_log = tk.Scrollbar(self.frame_log, command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=self.scroll_log.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        self.scroll_log.pack(side="right", fill="y")
        self.frame_log.grid_remove()
        self.log_visible = False

    # ---------- 테마 ----------
    def _apply_theme(self):
        t = THEME["dark" if self.dark else "light"]
        self.root.configure(bg=t["bg"])
        for fr in (self.frame, self.frame_loghdr, self.frame_log):
            fr.configure(bg=t["bg"])
        labels = [self.lb_res_t, self.lb_res, self.lb_timer_t, self.lb_timer_min,
                  self.lb_timer_hint, self.lb_swap_hint,
                  self.lb_status_t, self.lb_status, self.lb_log_t,
                  # 접속 정보 표시(예전 이름·채널 입력란 자리, 이제 읽기 전용 라벨)
                  self.en_name, self.en_chan]
        for lb in labels:
            lb.configure(bg=t["bg"], fg=t["fg"])
        self.lb_name_warn.configure(bg=t["bg"])   # 경고는 항상 빨간 글씨
        for cb in (self.cb_chat, self.cb_rod, self.cb_bait, self.cb_logsave):
            cb.configure(bg=t["bg"], fg=t["fg"], activebackground=t["bg"],
                         activeforeground=t["fg"], selectcolor=t["select"],
                         disabledforeground="#888888")
        for en in (self.en_timer,):
            en.configure(bg=t["entry_bg"], fg=t["fg"], insertbackground=t["fg"],
                         disabledbackground=t["bg"], disabledforeground="#888888")
        self.txt_log.configure(bg=t["log_bg"], fg=t["fg"], insertbackground=t["fg"])
        # 버튼은 회색 유지, 시작/중지 색 불변
        for bt in (self.bt_pc, self.bt_update, self.bt_res_manual, self.bt_res_auto,
                   self.bt_tank_check, self.bt_shot, self.bt_bait,
                   self.bt_collect_now,
                   self.bt_dark, self.bt_exit, self.bt_log_fold, self.bt_log_clear,
                   self.bt_sleep, self.bt_login, self.bt_logout):
            bt.configure(bg=BTN_GRAY, fg="black")

    def on_dark_toggle(self):
        self.dark = not self.dark
        self.bt_dark.configure(text="화이트모드" if self.dark else "다크모드")
        self._apply_theme()

    # ---------- 상태 문구 ----------
    def set_status(self, key):
        self.current_status_key = key
        self._refresh_status_display()

    def _refresh_status_display(self):
        """예약 종료(원격 Y로 걸린 것)가 활성화되면 기존 상태문구 대신 남은 시간을
        표시. 원격 제어 중에는 화면이 상대 PC의 상태를 보여주므로 숨긴다."""
        deadline = None if self.remote_target else self.exit_deadline
        if deadline is not None:
            remain = max(0.0, deadline - time.time())
            n = max(1, int((remain + 59) // 60))   # 분 단위 올림
            self.lb_status.configure(text=f"{n}분 뒤에 종료합니다.")
        else:
            self.lb_status.configure(
                text=STATUS_TEXT.get(self.current_status_key, self.current_status_key))

    def _post_status(self, key):
        """워커 스레드에서 호출되는 상태 콜백(메인 스레드로 전달)."""
        try:
            self.root.after(0, lambda: self.set_status(key))
        except Exception:
            pass

    # ---------- OCR 로드 ----------
    def _load_ocr(self):
        global reader
        try:
            import easyocr
            r = easyocr.Reader(['ko', 'en'], gpu=False,
                               model_storage_directory=OCR_MODEL_DIR,
                               download_enabled=False)
            reader = r
            self.ocr_ready = True
            print("[시스템] OCR 모델 로드 완료.")
            mark_healthy()      # 261216f — 새 판 시험 시작이면 boot.py 에 '잘 떴다'를 알린다
            self.root.after(0, lambda: self.set_status("idle"))
        except Exception:
            print("[오류] OCR 모델 로드 실패")
            traceback.print_exc()
            self.root.after(0, lambda: self.set_status("ocrfail"))

    # ---------- 해상도 ----------
    def _auto_detect_resolution(self):
        self.lb_res.configure(text="감지 중")
        threading.Thread(target=self._detect_resolution_bg, daemon=True).start()

    def _detect_resolution_bg(self):
        detected = detect_resolution()
        self.root.after(0, lambda: self._apply_detect_result(detected))

    def _apply_detect_result(self, detected):
        if detected is None:
            self.lb_res.configure(text="감지 실패")
            self.set_status("nowindow")
            print("[자동 감지 실패] Tales Runner 창을 찾지 못했습니다. "
                  "게임 실행 후 '자동 감지'를 누르세요.")
            return
        key, capture, desc = detected
        print(f"[자동 감지] {desc}")
        self._set_resolution(key, auto=True, capture=capture)
        if self.ocr_ready:
            self.set_status("idle")

    def _set_resolution(self, key, auto, capture=None):
        """렌더 해상도(key)를 적용한다. capture=None이면 캡처 방식은 지금 값을
        유지하되, 프리셋이 강제하는 값('1440'=늘린 FHD -> WGC)이 있으면 그것을
        따른다. **캡처 방식은 사용자가 고르는 값이 아니다** — 모니터를 보고
        자동 감지가 정한다(창 클라이언트 크기는 DPI 가상화로 튀어서 못 쓴다)."""
        global CURRENT_RESOLUTION, CAPTURE_MODE, game_capture
        preset = RES_BY_KEY.get(key)
        if preset is None:
            print(f"[오류] 알 수 없는 해상도 '{key}'")
            return
        _k, label, rw, rh, force = preset
        if capture is None and force is None:
            # 수동 선택: 캡처 방식은 사용자에게 묻지 않고 모니터로 다시 정한다.
            # (창을 못 찾으면 지금 값을 그대로 쓴다)
            capture = detect_capture_mode()
        want = force or capture or CAPTURE_MODE
        if want == "wgc" and not _WGC_AVAILABLE:
            # 예전에는 여기서 거부했다. 거부하면 사용자가 손쓸 방법이 없으므로
            # 화면 직접 캡처로 물러선다 — 창이 가려지면 인식이 실패할 수 있다는
            # 것만 알려 준다.
            print("[경고] windows-capture 패키지가 없어 화면 직접 캡처로 동작합니다. "
                  "(게임 창이 가려지면 인식이 실패할 수 있습니다)")
            want = "direct"
        CAPTURE_MODE = want
        CURRENT_RESOLUTION = key
        if CAPTURE_MODE == "wgc" and game_capture is None:
            game_capture = GameCapture(WGC_WINDOW_NAME)
        self.res_auto = auto
        self.lb_res.configure(text=f"{label}{' (자동 감지됨)' if auto else ''}")
        how = "화면 직접 캡처" if CAPTURE_MODE == "direct" else "WGC 캡처"
        s = ui_scale(rw, rh)
        print(f" -> [설정] 렌더 {rw}x{rh} (UI 배율 {s:g}) / {how}")

    def on_res_auto(self):
        if self.remote_target:
            if self.pending is None:
                self._send_command("V,a", "V")
            return
        if self._running():
            return
        self._auto_detect_resolution()

    def on_res_manual(self):
        if self._running() and not self.remote_target:
            return
        if self.remote_target and self.pending is not None:
            return
        top = tk.Toplevel(self.root)
        top.title("직접 설정")
        top.resizable(False, False)
        top.grab_set()
        t = THEME["dark" if self.dark else "light"]
        top.configure(bg=t["bg"])
        lb = tk.Label(top, text="게임 '화면 설정'의 해상도를 고르세요.",
                      font=FONT, bg=t["bg"], fg=t["fg"])
        lb.pack(padx=16, pady=(12, 6))

        btns = []

        def pick(key):
            if self.remote_target:
                # 원격: 신호 발송 후 응답(또는 15초 무응답)까지 창을 열어두고 봉인
                if self.pending is not None:
                    return
                self._send_command(f"V,{key}", "V")
                for b in btns:
                    b.configure(state="disabled")
                self._res_top = top
            else:
                self._set_resolution(key, auto=False)
                top.destroy()

        for i, (key, label, _rw, _rh, _f) in enumerate(RES_PRESETS):
            last = (i == len(RES_PRESETS) - 1)
            b = tk.Button(top, text=label, font=FONT, bg=BTN_GRAY, width=20,
                          command=lambda k=key: pick(k))
            b.pack(padx=16, pady=(4, 12) if last else 4)
            btns.append(b)
        top.protocol("WM_DELETE_WINDOW",
                     lambda: None if self.pending else top.destroy())

    def _close_res_dialog(self):
        if self._res_top is not None:
            try:
                self._res_top.destroy()
            except Exception:
                pass
            self._res_top = None

    # ---------- 입력 검증/표시 토글 ----------
    def _is_watch_value(self, s):
        """타이머 문자열이 살림망 감시 모드(0)인지."""
        try:
            return float(s.strip()) == 0.0
        except ValueError:
            return False

    def _update_swap_visibility(self):
        """타이머 값이 0일 때만 자동교체 체크박스 표시(안내문은 상시 표시)."""
        watch = self._is_watch_value(self.var_timer.get())
        for w in (self.cb_rod, self.cb_bait):
            if watch:
                w.grid()
            else:
                w.grid_remove()

    def _on_timer_changed(self):
        """타이머 입력 트레이스: 표시 갱신 + 원격 모드면 3초 디바운스 후 T 발송."""
        self._update_swap_visibility()
        if self._timer_debounce_id is not None:
            self.root.after_cancel(self._timer_debounce_id)
            self._timer_debounce_id = None
        if self.remote_target and not self._applying_remote:
            self._timer_debounce_id = self.root.after(3000, self._send_timer)

    def _send_timer(self):
        self._timer_debounce_id = None
        if not self.remote_target:
            return
        if self.pending is not None:          # 다른 응답 대기 중이면 잠시 후 재시도
            self._timer_debounce_id = self.root.after(1000, self._send_timer)
            return
        val = self.var_timer.get().strip()
        try:
            float(val)
        except ValueError:
            return
        self._send_command(f"T,{val}", "T")

    # ---------- 로그인 / 로그아웃 ----------
    def _set_login_display(self):
        """접속 정보 표시(위=IP, 아래=ID)와 버튼 상태를 현재 상태에 맞춘다."""
        self.var_name.set(f"{self.server_ip}" if MY_ID else "(로그인 안 됨)")
        self.var_chan.set(MY_ID or "-")
        self.bt_pc.configure(text=(self.remote_target or MY_ID or "로그인 필요"))

    def open_login(self):
        """로그인 창(IP·ID·PW). 회원가입은 두지 않는다 — 계정은 domichat 쪽에서
        만들고 서버 콘솔에서 승인한다."""
        if self._login_top is not None:
            try:
                self._login_top.lift()
                return
            except Exception:
                self._login_top = None
        top = tk.Toplevel(self.root)
        self._login_top = top
        top.title("domichat 로그인")
        top.resizable(False, False)
        top.grab_set()
        t = THEME["dark" if self.dark else "light"]
        top.configure(bg=t["bg"])

        body = tk.Frame(top, bg=t["bg"], padx=14, pady=12)
        body.pack(fill="both", expand=True)
        vars_ = []
        for i, (label, init, show) in enumerate(
                (("IP 주소", self.server_ip, None), ("ID", self.saved_id, None),
                 ("PW", "", "*"))):
            tk.Label(body, text=label, font=FONT, bg=t["bg"], fg=t["fg"]).grid(
                row=i, column=0, sticky="e", padx=(0, 8), pady=3)
            v = tk.StringVar(value=init)
            e = tk.Entry(body, textvariable=v, font=FONT, width=22, show=show,
                         bg=t["entry_bg"], fg=t["fg"], insertbackground=t["fg"])
            e.grid(row=i, column=1, pady=3)
            vars_.append(v)
        msg = tk.Label(body, text="", font=FONT_SMALL, bg=t["bg"], fg="#d9302e",
                       wraplength=240, justify="left")
        msg.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self._login_msg = msg

        btns = tk.Frame(body, bg=t["bg"])
        btns.grid(row=4, column=0, columnspan=2, pady=(10, 0))

        def do_ok():
            ip, uid, pw = (v.get().strip() for v in vars_)
            if not ip or not uid or not pw:
                msg.configure(text="IP·ID·PW를 모두 입력하세요.")
                return
            self.do_login(ip, uid, pw)

        tk.Button(btns, text="로그인", font=FONT, bg=BTN_GRAY, width=8,
                  command=do_ok).pack(side="left", padx=4)
        tk.Button(btns, text="취소", font=FONT, bg=BTN_GRAY, width=8,
                  command=self._close_login).pack(side="left", padx=4)
        top.protocol("WM_DELETE_WINDOW", self._close_login)

    def _close_login(self):
        if self._login_top is not None:
            try:
                self._login_top.destroy()
            except Exception:
                pass
        self._login_top = None
        self._login_msg = None

    def do_login(self, ip, uid, pw, auto=False):
        """domiserver 접속 시도. 'IP:포트' 형식도 받는다."""
        port = CHAT_PORT
        if ip.count(":") == 1:
            ip, _, p = ip.partition(":")
            if p.isdigit():
                port = int(p)
        self._pending_login = (ip.strip(), port, uid, pw, auto)
        self.server_ip = ip.strip() if port == CHAT_PORT else f"{ip.strip()}:{port}"
        print(f"[domichat] {self.server_ip} 에 '{uid}'로 접속합니다...")
        CHAT.logout()
        globals()["CHAT"] = ChatClient()
        CHAT.start(ip.strip(), port, uid, pw, pinned=self.cert_fp)

    def do_logout(self):
        """로그인 정보를 지운다. 다시 실행해도 자동 로그인하지 않는다."""
        global MY_ID, MY_ROOM
        if self.remote_target:
            self._exit_remote()
        CHAT.logout()
        MY_ID, MY_ROOM = "", ""
        self.my_room_ready = False
        self.saved_id = ""
        clear_secret_pw()
        save_config(self.server_ip, "", self.pc_list)
        self._set_login_display()
        self._apply_ui_locks()
        print("[domichat] 로그아웃했습니다.")

    # ---------- 체크박스 ----------
    def on_chat_toggle(self):
        """'domichat 메시지' — 수/발신 전체 스위치. 끄면 접속을 끊는다."""
        global chat_enabled
        chat_enabled = self.var_chat.get()
        if chat_enabled:
            print(" -> [설정] domichat 수/발신 활성화")
            if MY_ID == "" and self.server_ip and self.saved_id and load_secret_pw():
                self.do_login(self.server_ip, self.saved_id, load_secret_pw(),
                              auto=True)
        else:
            print(" -> [설정] domichat 비활성화")
            CHAT.logout()

    # ---------- 실시간 수량 확인 ----------
    def _tank_check_and_resume(self, on_result):
        """실시간 수량확인의 공용 로직(로컬 버튼 + 원격 N 질의가 공유).
        회수 루틴 시작 때처럼 **게임 창을 앞으로 불러** 살림망 수량을 새로
        읽고(3초 렌더 대기), **동시에 낚시 취소/시작 버튼을 확인해 '낚시 시작'
        (대기 중)이면 눌러서 낚시를 재개**한다('낚시 취소'=진행 중이면 그대로
        둔다). 결과 (cur,mx)|None을 on_result로 전달.

        **항상 창 호출 방식으로 동작한다(워커 가동 여부와 무관):** 과거엔
        감시 워커가 돌고 있으면 캐시(_last_tank)만 즉시 돌려주고 창을 안
        건드렸으나, 워커 스레드는 살아 있는데 게임 낚시가 조용히 멈춘 경우
        수량이 정체돼도 창을 안 불러 확인/재개가 안 되는 문제가 있었다. 이제는
        신호가 오면 무조건 창을 앞으로 불러 새로 읽고 낚시 상태를 확인해
        '낚시 시작'이면 재개한다. (정상 진행 중이면 is_fishing_active()가 True라
        재개 클릭은 나가지 않으므로, 워커의 정상 낚시를 방해하지 않는다.)"""
        if not self.ocr_ready or CURRENT_RESOLUTION is None:
            on_result(None)             # OCR/해상도 미준비 → 파싱 불가
            return

        reported = []                   # on_result를 두 번 부르지 않기 위한 표시

        def _report(qty):
            reported.append(True)
            on_result(qty)

        def _bg():
            try:
                bring_game_to_front(GAME_KEYWORD)
                _ensure_watch_capture()
                abort_sleep(3.0)        # 창이 떠 숫자가 렌더될 시간
                qty = _drop_overflow_misread(read_tank_quantity())
                note_tank_qty(qty)      # 기록 + 방송(감시 루프와 같은 통로)
                _report(qty)            # 결과 먼저 알림(원격 N 응답을 빠르게)
                # 낚시 상태 확인 후 '낚시 시작'(대기 중)이면 눌러서 재개.
                # 단 회수해야 할 수량(특히 최대치 초과)이면 눌러도 낚시가 안
                # 걸리므로 헛클릭 대신 알리기만 한다 — 감시 워커가 돌고 있으면
                # 다음 사이클에 회수 루틴이 받아간다.
                if qty is not None and _tank_needs_collect(qty):
                    print(f"[낚시 상태 확인] 살림망 {qty[0]}/{qty[1]} — 회수가 필요한 "
                          "수량이라 재개 클릭을 생략합니다(회수 후 자동 재개).")
                elif is_fishing_active() is False:
                    print("[낚시 상태 확인] '낚시 시작' 상태 — 자동으로 재개합니다.")
                    _resume_fishing()
            except RoutineAborted:
                # 확인 도중 '중지'를 누른 경우 — 아직 답을 못 보냈으면 실패로 답한다
                print("[중지] 실시간 수량 확인을 중단했습니다.")
                if not reported:
                    _report(None)
            except Exception:
                traceback.print_exc()
                if not reported:
                    _report(None)
            finally:
                # 내가 이번에 켠 캡처는 정리(워커가 돌면 워커 소유이므로 건드리지 않음)
                if (not self._running() and game_capture is not None
                        and game_capture.is_running):
                    game_capture.stop()

        threading.Thread(target=_bg, daemon=True).start()

    # ---------- 스크린샷 (원격 'I') ----------
    def _screenshot_and_send(self, reply):
        """피제어 측 처리: 게임 창을 앞으로 불러 화면을 찍어 **내 방**(상태 보고용)에
        올린다. 절차는 실시간 수량확인과 같다(창 호출 → 3초 렌더 대기 → 캡처).
        실패하면 ',Z,I,fail'로 알려 요청자가 헛되게 기다리지 않게 한다."""
        def _bg():
            try:
                bring_game_to_front(GAME_KEYWORD)
                abort_sleep(3.0)        # 창이 떠 화면이 렌더될 시간(수량확인과 동일)
                res, err = capture_game_png()
                if res is None:
                    print(f"[스크린샷] {err}")
                    reply("I,fail")
                    return
                png, size = res
                name = f"shot_{MY_ID or 'domiman'}_{time.strftime('%Y%m%d_%H%M%S')}.png"
                if chat_send_image(png, size, name) is None:
                    reply("I,fail")
                    return
                print(f"[스크린샷] {size[0]}x{size[1]} 화면을 올렸습니다.")
            except RoutineAborted:
                print("[중지] 스크린샷을 중단했습니다.")
                reply("I,fail")
            except Exception:
                traceback.print_exc()
                reply("I,fail")
            finally:
                # 내가 이번에 켠 캡처는 정리(워커가 돌면 워커 소유이므로 두고 나온다)
                if (not self._running() and game_capture is not None
                        and game_capture.is_running):
                    game_capture.stop()

        threading.Thread(target=_bg, daemon=True).start()

    def on_screenshot(self):
        """'스크린샷' 버튼(원격 제어 모드 전용) — I 명령을 보내고 사진을 기다린다.
        직접 제어 모드에서는 이 자리에 'domichat 메시지' 체크박스가 있어 눌릴 일이 없다."""
        if not self.remote_target or self.pending is not None:
            return
        if self.shot_wait is not None:
            print("[스크린샷] 이미 요청한 사진을 기다리는 중입니다.")
            return
        self._send_command("I", "I")

    def _begin_shot_wait(self):
        """ack를 받았다 — 이제 이미지 도착을 기다린다(상태 문구는 대기 중 표시)."""
        self.shot_wait = {"t0": time.time(), "last": time.time(), "fid": None,
                          "size": 0, "prev": self.current_status_key}
        self.set_status("shot")
        self._apply_ui_locks()

    def _end_shot_wait(self):
        """스크린샷 대기 종료(성공·실패·시간 초과 공통). 직전 상태 문구로 되돌린다."""
        w, self.shot_wait = self.shot_wait, None
        if w and self.current_status_key == "shot":
            self.set_status(w.get("prev") or "idle")
        self._apply_ui_locks()
        return w

    def _check_shot_timeout(self):
        """스크린샷 대기 시간 초과 검사(250ms 주기).

        전송이 시작되기 전에는 SHOT_START_TIMEOUT, 시작된 뒤에는 청크가 끊긴 채
        SHOT_STALL_TIMEOUT 만큼 지나면 접는다 — 2MB 남짓한 사진이 느린 회선에서
        다 받아놓고 잘리는 일을 막으면서, 멈춘 전송은 확실히 끝낸다."""
        w = self.shot_wait
        if w is None:
            return
        if w["fid"] is None:
            if time.time() - w["t0"] <= SHOT_START_TIMEOUT:
                return
            print("[스크린샷] 사진이 도착하지 않았습니다.")
        else:
            if time.time() - w["last"] <= SHOT_STALL_TIMEOUT:
                return
            got = len(w.get("buf") or b"")
            print(f"[스크린샷] 전송이 멈췄습니다({got // 1024}/{w['size'] // 1024}KB).")
        self._end_shot_wait()
        self._flash_noresp()

    def _on_file(self, t, d):
        """스크린샷 이미지 수신(file_begin → bin × N → file_end).
        기다리는 중이 아니거나 제어 대상이 보낸 것이 아니면 버린다(메모리 보호)."""
        w = self.shot_wait
        if w is None or not self.remote_target:
            return
        fid = d.get("fid")
        if t == "file_begin":
            if (d.get("from") != self.remote_target
                    or d.get("room") != room_of(self.remote_target)):
                return
            w.update({"fid": fid, "size": int(d.get("size") or 0),
                      "sha256": d.get("sha256"), "buf": bytearray(),
                      "name": d.get("name") or "screenshot.png",
                      "last": time.time()})
            print(f"[스크린샷] 사진을 받는 중입니다... ({w['size'] // 1024}KB)")
            return
        if fid is None or fid != w["fid"]:
            return                          # 다른 전송 — 무시
        if t == "bin":
            w["buf"] += d.get("data", b"")
            w["last"] = time.time()
            return
        if t == "file_abort":
            self._end_shot_wait()
            print("[스크린샷] 전송이 중단되었습니다.")
            return

        # file_end — 크기·sha256을 확인하고 창을 띄운다
        png, name = bytes(w["buf"]), w["name"]
        ok = (not w["size"] or len(png) == w["size"])
        if ok and w.get("sha256"):
            ok = hashlib.sha256(png).hexdigest() == w["sha256"]
        self._end_shot_wait()
        if not ok:
            print("[스크린샷] 사진이 깨져서 도착했습니다. 다시 요청하세요.")
            return
        print(f"[스크린샷] 도착했습니다({len(png) // 1024}KB).")
        ScreenshotWindow(self, png, name)

    def on_tank_check(self):
        """'실시간 수량확인' 버튼. 로컬이면 창을 불러 수량과 낚시 상태를 함께
        새로 확인(대기 중 = '낚시 시작'이면 자동 재개), 원격이면 N 명령 발송.
        낚시 진행 여부와 무관하게 상시 작동(원격은 응답 대기 중만 봉인)."""
        if self.remote_target:
            if self.pending is None:
                self._send_command("N", "N")
            return
        name = MY_ID

        def report(qty):
            if qty is None:
                print(f"[실시간 수량 확인] {name}: 수량 파싱 실패")
            else:
                print(f"[실시간 수량 확인] {name}: 살림망 {qty[0]}/{qty[1]}")
        self._tank_check_and_resume(report)

    def _on_flag_toggle(self):
        """로그 저장/낚싯대/미끼 체크박스 클릭 — 원격 모드면 C 명령 발송."""
        if not self.remote_target or self._applying_remote:
            return
        if self.pending is not None:
            return
        tf = lambda b: "t" if b else "f"   # noqa: E731
        body = f"C,{tf(self.var_logsave.get())}"
        if self._is_watch_value(self.var_timer.get()):
            body += f",{tf(self.var_rod.get())},{tf(self.var_bait.get())}"
        self._send_command(body, "C")

    # ---------- 로그 ----------
    def on_log_fold(self):
        self.log_visible = not self.log_visible
        if self.log_visible:
            self.frame_log.grid()
            self.bt_log_fold.configure(text="^^^")
        else:
            self.frame_log.grid_remove()
            self.bt_log_fold.configure(text="vvv")

    def on_log_clear(self):
        _log.clear()
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

    # ---------- 취침 모드(암막) ----------
    def on_sleep_mode(self):
        """'취침 모드' 버튼(예전 '로그 내보내기' 자리).
        직접 제어 모드면 **이 PC**를 즉시 암막으로, 원격 제어 모드면 **피제어
        PC**에 B 명령을 보낸다. 낚시는 암막 중에도 그대로 계속된다."""
        if self.remote_target:
            if self.pending is None:
                self._send_command("B", "B")
            return
        self.start_blackout("버튼")

    def start_blackout(self, why="요청"):
        if self.blackout is not None and self.blackout.alive:
            print("[취침 모드] 이미 암막 상태입니다.")
            return
        ov = BlackoutOverlay(self.root, on_release=self._on_blackout_release)
        if not ov.alive:
            return
        self.blackout = ov
        print(f"[취침 모드] 화면을 덮었습니다({why}). 실제 키보드·마우스 입력이 "
              "들어오면 해제됩니다. 낚시·회수는 그대로 계속됩니다.")

    def stop_blackout(self, why="요청"):
        """암막 해제. 매크로 중지·종료·원격 제어 명령 수신에서 부른다."""
        ov, self.blackout = self.blackout, None
        if ov is not None and ov.alive:
            ov.release(why)

    def _on_blackout_release(self, why):
        self.blackout = None
        print(f"[취침 모드] 암막을 해제했습니다({why}).")

    def _save_log_on_exit(self):
        if not self.var_logsave.get():
            return
        path = os.path.join(LOG_DIR, f"fishing_full_{time.strftime('%Y%m%d_%H%M%S')}.log")
        try:
            with open(path, "w", encoding="utf-8") as fp:
                fp.write(_log.dump())
        except Exception:
            pass

    def _poll_log_queue(self):
        chunks = []
        try:
            while True:
                chunks.append(_log.q.get_nowait())
        except queue.Empty:
            pass
        if chunks:
            self.txt_log.configure(state="normal")
            self.txt_log.insert("end", "".join(chunks))
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")
        self.root.after(100, self._poll_log_queue)

    # ============================================================
    # domichat 프로토콜 — 수신 디스패치 (메인 스레드, 250ms 주기)
    # 스트림 스레드가 큐에 넣은 메시지를 메인 스레드에서 꺼내 처리(tkinter 안전).
    # ============================================================
    def _poll_chat_queue(self):
        """domichat 수신·상태 이벤트를 메인 스레드에서 처리(tkinter 안전)."""
        try:
            while True:
                d = CHAT.q.get_nowait()
                try:
                    self._on_chat_event(d)
                except Exception:
                    print(f"[경고] 메시지 처리 실패: {d}")
                    traceback.print_exc()
        except queue.Empty:
            pass
        while True:                      # 배경 스레드가 넘긴 일(미끼 창 읽기 결과 등)
            try:
                fn = self._ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                traceback.print_exc()
        self._check_pending_timeout()
        self._check_shot_timeout()
        self._check_bait_wait()
        self.root.after(250, self._poll_chat_queue)

    def _on_chat_event(self, d):
        """서버 프레임과 클라이언트 내부 사건을 분배한다."""
        ev = d.get("_ev")
        if ev == "connect_fail":
            return self._login_failed(f"서버에 접속할 수 없습니다. ({d.get('msg')})")
        if ev == "cert_changed":
            return self._login_failed(
                "서버 인증서가 바뀌었습니다. 서버를 재설치한 것이 아니라면 "
                "누군가 가로채는 중일 수 있습니다.")
        if ev == "cert_pinned":
            self.cert_fp = d.get("fp")
            save_config(self.server_ip, self.saved_id, self.pc_list)
            return
        if ev == "disconnected":
            if MY_ID:
                print("[domichat] 연결이 끊겼습니다. 다시 접속하는 중...")
                self.my_room_ready = False
            return
        if ev:
            return

        t = d.get("t")
        if t == "welcome":
            return self._on_chat_welcome(d)
        if t == "msg":
            frm = d.get("from")
            if frm == MY_ID:
                return                      # 서버는 발신자에게도 돌려준다 — 내 것은 무시
            return self._dispatch_msg(frm, d.get("body", ""))
        if t in ("file_begin", "bin", "file_end", "file_abort"):
            return self._on_file(t, d)      # 원격 스크린샷 수신
        if t == "ok":
            of = d.get("of")
            if of == "room_create":
                return self._after_my_room(d.get("room"))
            return
        if t == "joined":
            room = d.get("room")
            if room == MY_ROOM:
                return self._after_my_room(room)
            if room == self.joining_room:
                self.joining_room = None
                CHAT.send({"t": "sub", "room": room, "on": True})
                print(f"[원격] '{self.remote_target}' 채팅방에 들어갔습니다. 상태를 질의합니다...")
                self._send_command("S", "connect")
            return
        if t == "denied":
            room, reason = d.get("room"), d.get("reason")
            if room == self.joining_room:
                self.joining_room = None
                print(f"[원격] 입장할 수 없습니다({reason}). 이 PC 제어로 복귀합니다.")
                self._exit_remote()
            return
        if t == "member":
            # 방장(피제어 PC)이 방에서 빠지면 제어를 끝낸다
            if (self.remote_target and not d.get("in")
                    and d.get("id") == self.remote_target
                    and d.get("room") == room_of(self.remote_target)):
                print(f"[원격] {self.remote_target}가 접속을 종료했습니다. "
                      "이 PC 제어로 복귀합니다.")
                self._exit_remote()
            return
        if t == "room_deleted":
            if self.remote_target and d.get("room") == room_of(self.remote_target):
                self._exit_remote()
            elif d.get("room") == MY_ROOM:
                self.my_room_ready = False
                self._ensure_my_room()
            return
        if t == "error":
            code, msg = d.get("code"), d.get("msg", "")
            if code == "room_name_taken":
                # 내 방이 이미 있다 — 만들 필요 없이 들어가면 된다
                return CHAT.send({"t": "join", "room": MY_ROOM, "pw": ROOM_PW})
            if code in ("bad_login", "already_online", "disabled"):
                return self._login_failed(msg or "로그인에 실패했습니다.")
            print(f"[domichat] 오류: {msg} ({code})")
            return

    def _login_failed(self, msg):
        CHAT.logout()
        print(f"[domichat] {msg}")
        if self._login_top is not None and self._login_msg is not None:
            try:
                self._login_msg.configure(text=msg)
            except Exception:
                pass
        else:
            self.lb_name_warn.configure(text=msg)
            self.lb_name_warn.grid()
            self.root.after(6000, self.lb_name_warn.grid_remove)

    def _on_chat_welcome(self, d):
        """로그인 성공 — 자격을 저장하고 내 방을 준비한다."""
        global MY_ID, MY_ROOM
        MY_ID = d.get("id") or ""
        MY_ROOM = room_of(MY_ID)
        self.saved_id = MY_ID
        pend = getattr(self, "_pending_login", None)
        if pend:
            save_secret_pw(pend[3])
            self._pending_login = None
        save_config(self.server_ip, MY_ID, self.pc_list)
        self._close_login()
        self._set_login_display()
        self._apply_ui_locks()
        print(f"[domichat] '{MY_ID}'로 로그인했습니다. (서버 {self.server_ip})")

        rooms = {r.get("name") for r in d.get("rooms", [])}
        if MY_ROOM in rooms:
            CHAT.send({"t": "join", "room": MY_ROOM, "pw": ROOM_PW})
        else:
            self._ensure_my_room()
        if self.remote_target:            # 재접속이면 제어하던 방에도 다시 들어간다
            self.joining_room = room_of(self.remote_target)
            CHAT.send({"t": "join", "room": self.joining_room, "pw": ROOM_PW})

    def _ensure_my_room(self):
        """내 방(domi_fishing_{내ID})을 만든다. 이미 있으면 error(room_name_taken)가
        오고 그때 입장한다 — '없으면 만들고 있으면 들어간다'."""
        if not MY_ROOM:
            return
        CHAT.send({"t": "room_create", "name": MY_ROOM, "kind": "pw", "pw": ROOM_PW})

    def _after_my_room(self, room):
        if room != MY_ROOM or self.my_room_ready:
            return
        self.my_room_ready = True
        CHAT.send({"t": "sub", "room": MY_ROOM, "on": True})
        print(f"[domichat] 내 채팅방 '{MY_ROOM}' 준비 완료 — 원격 제어를 받을 수 있습니다.")

    def _dispatch_msg(self, title, body):
        """수신 메시지 분배. 규격에 맞지 않는 메시지는 전부 무시.
        - 원격 제어 중(dB): 내 앞으로 온 응답({내이름},Z,*)과 제어 대상의
          보고(,Z,F,*)만 처리. 내 앞으로 온 '명령'은 무시(제어에만 집중).
        - 로컬 모드(d3): 내 이름 앞으로 온 명령만 처리해 실행·응답."""
        parts = [p.strip() for p in body.split(",")]
        if len(parts) < 2:
            return

        if self.remote_target:
            if (parts[0] == MY_ID and parts[1] == "Z"
                    and title == self.remote_target):
                self._handle_remote_reply(parts[2:], body)
            elif (parts[0] == "" and parts[1] == "Z"
                  and len(parts) >= 3 and parts[2] == "F"
                  and title == self.remote_target):
                self._handle_remote_report(parts[3:])
            elif (parts[0] == "" and parts[1] == "Z"
                  and len(parts) >= 3 and parts[2] == "N"
                  and title == self.remote_target):
                # 요청 없이 흘러오는 살림망 수량(피제어 PC가 사이클마다 방송).
                # 응답(요청자,Z,N,...)과 달리 요청자 자리가 비어 구분된다.
                self._handle_remote_tank(parts[3:])
            return

        # 로컬 모드: 나를 지목한 명령만 처리 (Z=응답은 명령이 아님)
        if parts[0] == MY_ID and parts[1] != "Z":
            self._handle_command(title, parts[1:], body)

    # ---------- 피제어(응답) 측 ----------
    def _status_string(self):
        """,Z 뒤에 붙는 현재 상태 문자열: 타이머,해상도,a|m,로그,실행중[,낚싯대,미끼]
        '실행중'을 항상 있는 필드(4번째 뒤)로 둔 이유: 감시모드에서만 붙는
        낚싯대/미끼처럼 있다 없다 하면 자리가 밀려 파싱이 꼬인다."""
        tval = self.var_timer.get().strip() or "0"
        res = CURRENT_RESOLUTION or "0"
        am = "a" if self.res_auto else "m"
        tf = lambda b: "t" if b else "f"   # noqa: E731
        s = f"{tval},{res},{am},{tf(self.var_logsave.get())},{tf(self._running())}"
        if self._is_watch_value(tval):
            s += f",{tf(self.var_rod.get())},{tf(self.var_bait.get())}"
        return s

    def _handle_command(self, sender, args, raw):
        """원격 명령 실행(메인 스레드). sender=""이면 무명(휴대폰 등) 요청."""
        cmd = args[0]
        if cmd not in ("S", "G", "P", "Y", "W", "Q", "V", "T", "C", "N", "I", "B", "L", "O"):
            return                     # 규격 외 — 무시
        print(f"[원격 명령] {raw} (from '{sender or '무명'}')")

        # 취침 모드는 **원격으로 제어되면 풀린다**(사용자 확정). 상태를 바꾸는
        # 명령만 해당 — S(상태질의)·N(수량질의)·I(스크린샷)·B(취침)는 읽기/설정
        # 성격이라 암막을 유지한다(무인 상태에서 계속 어두워야 하므로).
        if cmd in ("G", "P", "Y", "W", "Q", "V", "T", "C", "O"):
            self.stop_blackout(f"원격 명령 {cmd}")

        def reply(tail):
            chat_send(f"{sender},Z,{tail}")

        if cmd == "S":
            reply(self._status_string())

        elif cmd == "G":
            ok = self._running() or self._start_fishing()
            reply("G" if ok else "P")

        elif cmd == "P":
            if self._running():
                self._stop_fishing()
            reply("P")

        elif cmd == "Y":
            # 원격 예약 종료. 이 PC의 버튼은 261101b에 'BGOD 켜기'(→ 261217a '미끼 교체')로 바뀌었지만
            # 웹앱·옛 앱은 여전히 Y를 보내므로 **피제어 처리는 남긴다**(호환).
            if len(args) == 1:
                reply("Y")             # 생존 확인용 1단계 ack
                return
            try:
                n = float(args[1])
            except ValueError:
                return
            if n < 0:
                return
            if n == 0:
                self._cancel_sched_exit()
            else:
                self._schedule_exit(n)
            reply(f"Y,{args[1]}")

        elif cmd == "W":
            reply("W")                 # 명령 수신 ack — 결과는 F 보고로 전달
            self.on_collect_now()

        elif cmd == "Q":
            chat_send(f"{sender},Z,Q", wait=True)   # 종료 전 동기 발신
            self.on_exit()

        elif cmd == "V":
            if len(args) < 2:
                return
            if not self._running():
                if args[1] == "a":
                    self._apply_detect_result(detect_resolution())
                elif args[1] in RES_BY_KEY:
                    self._set_resolution(args[1], auto=False)
                else:
                    return
            reply(self._status_string())

        elif cmd == "T":
            if len(args) < 2:
                return
            try:
                float(args[1])
            except ValueError:
                return
            if not self._running():
                self.var_timer.set(args[1])
            reply(self._status_string())

        elif cmd == "C":
            flags = args[1:]
            if not flags or any(x not in ("t", "f") for x in flags):
                return
            if not self._running():
                self.var_logsave.set(flags[0] == "t")
                if self._is_watch_value(self.var_timer.get()) and len(flags) >= 3:
                    self.var_rod.set(flags[1] == "t")
                    self.var_bait.set(flags[2] == "t")
            reply(self._status_string())

        elif cmd == "N":
            # 로컬 버튼과 동일 로직(_tank_check_and_resume): 워커 미가동이면 창을
            # 앞으로 불러 살림망을 새로 읽고 '낚시 시작'이면 눌러 재개, 워커
            # 가동 중이면 캐시값 즉시 반환. 배경 스레드라 완료 시점에 reply가 나간다.
            self._tank_check_and_resume(lambda qty: reply(
                "N," + (f"{qty[0]},{qty[1]}" if qty is not None else "fail")))

        elif cmd == "I":
            # 스크린샷: 먼저 ack(',Z,I')를 보내고 배경 스레드에서 찍어 방에 올린다.
            # OCR은 필요 없다(글자를 읽지 않는다) — 해상도 감지 실패 상태의 화면을
            # 눈으로 확인하는 것이 이 기능의 존재 이유이므로 준비 상태를 따지지 않는다.
            if CHAT.server_ver < 2:
                print("[스크린샷] 이 서버는 이미지 전송을 지원하지 않습니다.")
                reply("I,fail")
                return
            reply("I")                 # 명령 수신 ack — 사진은 이어서 올라간다
            self._screenshot_and_send(reply)

        elif cmd == "B":
            # 취침 모드: 이 PC 화면을 암막으로 덮는다. 낚시·회수는 계속된다.
            # 암막은 tkinter 창이라 **메인 스레드에서** 만들어야 한다
            # (_handle_command 자체가 메인 스레드에서 돈다).
            reply("B")
            self.start_blackout("원격 요청")

        elif cmd == "L":
            # 미끼 목록(261217a): ack 뒤 배경 스레드가 미끼 창을 읽고 결과를 보낸다(BAIT_LIST_TIMEOUT 머리말)
            self._cmd_bait_list(reply)

        elif cmd == "O":
            # 미끼 교체 순서 저장(261217a)
            self._cmd_bait_order(args, reply)

    # ---------- 제어(요청) 측 ----------
    def _send_command(self, cmdbody, kind):
        """제어 명령 발송 + 응답 대기(pending) 진입. 대기 중엔 대부분 봉인."""
        chat_send(f"{self.remote_target},{cmdbody}", room_of(self.remote_target))
        self.pending = {"kind": kind, "sent": time.time()}
        self._apply_ui_locks()

    def _resolve_pending(self):
        p, self.pending = self.pending, None
        self._apply_ui_locks()
        return p

    def _check_pending_timeout(self):
        if self.pending is None or time.time() - self.pending["sent"] <= 15.0:
            return
        p = self._resolve_pending()
        print("[원격] 응답이 없습니다")
        self._flash_noresp()
        kind = p["kind"]
        if kind == "connect":
            print("[원격] 상대가 응답하지 않아 이 PC 제어로 복귀합니다.")
            self._exit_remote()
        elif kind in ("G", "P"):
            self._set_start_button_remote()      # '대기' -> 이전 상태 복원
        elif kind == "V":
            self._close_res_dialog()

    def _flash_noresp(self):
        """'강태공이 의식을 잃었습니다'를 5초간 표시 후 원래 문구로 복귀."""
        prev = self.current_status_key
        self.set_status("noresp")

        def restore():
            if self.current_status_key == "noresp":
                self.set_status(prev)
        self.root.after(5000, restore)

    def _handle_remote_reply(self, rest, raw):
        """제어 대상에게서 온 응답({내이름},Z,...) 처리."""
        print(f"[원격 응답] {raw}")
        first = rest[0] if rest else ""
        # 미끼 목록 결과(Z,L,ok|fail)는 ack 보다 한참 뒤에 온다 — 그 사이 보낸 다른 명령의 대기를 풀지 않는다
        late_bait = first == "L" and len(rest) > 1 and not (self.pending and self.pending["kind"] == "L")
        p = self._resolve_pending() if self.pending and not late_bait else None

        if first == "G":
            self.remote_running_shown = True
            self._set_start_button_remote()
            self.set_status("fishing")
        elif first == "P":
            self.remote_running_shown = False
            self._set_start_button_remote()
            self.set_status("idle")
        elif first == "W":
            print(f"[원격] {self.remote_target}가 즉시 회수 명령을 받았습니다.")
            self.set_status("collect3")
        elif first == "I":
            # 스크린샷: ack면 사진이 올라올 때까지 기다리고, fail이면 즉시 접는다
            if len(rest) >= 2 and rest[1] == "fail":
                if self.shot_wait is not None:
                    self._end_shot_wait()
                print(f"[스크린샷] {self.remote_target}가 화면을 캡처하지 못했습니다.")
            else:
                print(f"[스크린샷] {self.remote_target}가 화면을 찍고 있습니다. "
                      "사진을 기다립니다...")
                self._begin_shot_wait()
        elif first == "B":
            print(f"[취침 모드] {self.remote_target}의 화면을 덮었습니다. "
                  "그 PC에서 실제 입력이 들어오거나 제어 명령을 보내면 해제됩니다.")
        elif first == "N":
            # 수량 응답: rest = ['N','12','470'] 또는 ['N','fail']
            if len(rest) >= 3:
                print(f"[실시간 수량 확인] {self.remote_target}: "
                      f"살림망 {rest[1]}/{rest[2]}")
            else:
                print(f"[실시간 수량 확인] {self.remote_target}: 수량 파싱 실패")
            # 방금 찍은 값이 곧 최신 상태다 — 뒤이어 올 방송이 같은 상태를
            # 한 번 더 찍지 않도록 여기서 맞춰 둔다.
            qty = self._parse_tank_fields(rest[1:])
            self.remote_tank = qty if qty is not None else "fail"
        elif first == "L":
            self._on_remote_bait_list(rest)
        elif first == "O":
            if len(rest) >= 2 and rest[1] == "ok":
                print(f"[미끼 교체] {self.remote_target}에 교체 순서를 저장했습니다"
                      f"(체크 {rest[2] if len(rest) > 2 else '?'}개).")
            else:
                print(f"[미끼 교체] {self.remote_target}가 교체 순서를 받지 못했습니다(규격 밖).")
        elif first == "Q":
            print(f"[원격] {self.remote_target}가 종료되었습니다. 이 PC 제어로 복귀합니다.")
            self._exit_remote()
        elif re.fullmatch(r"\d+(\.\d+)?", first or ""):
            self._apply_remote_status(rest)
            self._close_res_dialog()
            if p and p["kind"] == "connect":
                print(f"[원격] {self.remote_target} 연결 완료 — 상태를 동기화했습니다.")
                self.set_status("idle")
        # 그 외 규격 밖 응답은 pending 해제만 하고 무시

    def _apply_remote_status(self, rest):
        """상태 응답(타이머,해상도,a|m,로그,실행중[,낚싯대,미끼])을 UI에 반영.
        실행중 필드로 시작/중지 버튼을 즉시 실제 상태에 맞춰 갱신한다(과거엔
        이 필드가 없어 접속 직후 무조건 '시작'으로 뜨다가 버튼을 눌러야만
        교정됐음)."""
        if len(rest) < 5:
            return
        self._applying_remote = True
        try:
            self.var_timer.set(rest[0])
            res, am = rest[1], rest[2]
            preset = RES_BY_KEY.get(res)
            if preset is not None:
                label = preset[1]
                if am == "a":
                    label += " (자동 감지됨)"
            else:
                label = "감지 실패"
            self.lb_res.configure(text=label)
            self.var_logsave.set(rest[3] == "t")
            if len(rest) >= 7:
                self.var_rod.set(rest[5] == "t")
                self.var_bait.set(rest[6] == "t")
        finally:
            self._applying_remote = False
        self.remote_running_shown = (rest[4] == "t")
        self._set_start_button_remote()

    @staticmethod
    def _parse_tank_fields(fields):
        """['114','570'] -> (114,570). 'fail'이나 규격 밖이면 None(판독 실패)."""
        if len(fields) >= 2 and fields[0].isdigit() and fields[1].isdigit():
            return int(fields[0]), int(fields[1])
        return None

    def _handle_remote_tank(self, rest):
        """제어 대상이 사이클마다 보내는 살림망 수량(',Z,N,cur,mx' / ',Z,N,fail').

        요청에 대한 응답이 아니므로 **pending은 건드리지 않는다** — 명령 응답을
        기다리는 중에 방송이 끼어들어도 그 대기를 깨지 않아야 한다.

        **사이클마다 오지만 로그는 상태가 바뀔 때만 남긴다**(연결 직후 첫 값 ·
        판독 실패 <-> 회복). 값이 오를 때마다 찍으면 로그가 그것만으로 가득
        찬다 — 값 자체를 계속 보여주는 일은 모바일 위젯이 맡는다(사용자 확정).
        지금 값이 궁금하면 '실시간 수량확인'(N)을 누르면 된다."""
        qty = self._parse_tank_fields(rest)
        prev, self.remote_tank = self.remote_tank, (qty if qty is not None else "fail")
        if prev is not None and (prev == "fail") == (self.remote_tank == "fail"):
            return                      # 상태 그대로 — 조용히 값만 갱신
        body = ("수량을 판독하지 못하고 있습니다" if qty is None
                else f"살림망 {qty[0]}/{qty[1]}")
        print(f"[{time.strftime('%H:%M:%S')}] [원격 수량] "
              f"{self.remote_target}: {body}")

    def _handle_remote_report(self, rest):
        """제어 대상의 상황 보고(,Z,F,*)를 로그 문구로 변환·표시."""
        key = tuple(rest[:2]) if len(rest) >= 2 else tuple(rest[:1])
        text = REPORT_TEXT.get(key)
        if text is None:
            return                     # 규격 외 코드 — 무시
        print(f"[원격 보고] {text.format(name=self.remote_target)}")
        status = REPORT_STATUS.get(key)
        if status:
            self.set_status(status)

    # ---------- 제어PC 변경 ----------
    def on_pc_button(self):
        """저장된 PC 리스트 창. 다른 PC 선택+확인 -> 원격 제어 모드 진입."""
        if self._running():
            return
        top = tk.Toplevel(self.root)
        top.title("PC 원격제어")
        top.resizable(False, False)
        top.grab_set()
        t = THEME["dark" if self.dark else "light"]
        top.configure(bg=t["bg"])

        head = tk.Frame(top, bg=t["bg"])
        head.pack(fill="x", padx=12, pady=(10, 2))
        tk.Label(head, text="저장된 PC 리스트", font=FONT,
                 bg=t["bg"], fg=t["fg"]).pack(side="left")
        bt_del = tk.Button(head, text="-", font=FONT, bg=BTN_GRAY, width=3)
        bt_del.pack(side="right")

        lbx = tk.Listbox(top, font=FONT, height=6, width=28, activestyle="none",
                         selectmode="browse", exportselection=False,
                         bg=t["entry_bg"], fg=t["fg"],
                         selectbackground="#2e6fd0", selectforeground="white")
        lbx.pack(fill="x", padx=12, pady=4)

        def refill(select_name=None):
            lbx.delete(0, "end")
            lbx.insert("end", f"{MY_ID} (이 PC)")
            for n in self.pc_list:
                lbx.insert("end", n)
            target = select_name or self.remote_target or MY_ID
            idx = 0
            if target != MY_ID and target in self.pc_list:
                idx = 1 + self.pc_list.index(target)
            lbx.selection_set(idx)
            lbx.see(idx)

        refill()

        foot = tk.Frame(top, bg=t["bg"])
        foot.pack(fill="x", padx=12, pady=2)
        var_new = tk.StringVar()
        en_new = tk.Entry(foot, textvariable=var_new, font=FONT, width=20,
                          bg=t["entry_bg"], fg=t["fg"], insertbackground=t["fg"])
        en_new.pack(side="left", fill="x", expand=True)
        bt_add = tk.Button(foot, text="+", font=FONT, bg=BTN_GRAY, width=3)
        bt_add.pack(side="right", padx=(6, 0))

        def on_add():
            name = var_new.get().strip()
            # PC 이름 = 그 PC의 로그인 ID → 서버 ID_RE와 같은 규칙.
            # ','는 명령 구분자라 불가, '.' 등은 서버가 ID로 받지 않는다.
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", name):
                print("[안내] PC 이름은 영문·숫자·_·- 로 20자까지 가능합니다.")
                return
            if name == MY_ID or name in self.pc_list:
                print("[안내] 이미 리스트에 있는 이름입니다.")
                return
            self.pc_list.append(name)
            refill(select_name=name)
            var_new.set("")

        def on_del():
            sel = lbx.curselection()
            if not sel:
                return
            if sel[0] == 0:
                print("[안내] 현재 PC는 제거할 수 없습니다.")
                return
            removed = self.pc_list.pop(sel[0] - 1)
            print(f"[설정] PC 리스트에서 '{removed}' 제거")
            refill()

        def on_ok():
            sel = lbx.curselection()
            target = MY_ID if not sel or sel[0] == 0 else self.pc_list[sel[0] - 1]
            save_config(self.server_ip, MY_ID, self.pc_list)
            top.destroy()
            if target == MY_ID:
                if self.remote_target:
                    self._exit_remote()
            else:
                self.pending = None      # 이전 대기 취소 후 새 대상 연결
                self._enter_remote(target)

        bt_add.configure(command=on_add)
        bt_del.configure(command=on_del)
        en_new.bind("<Return>", lambda e: on_add())
        tk.Button(top, text="확인", font=FONT, bg=BTN_GRAY, width=10,
                  command=on_ok).pack(pady=(6, 12))

    def _enter_remote(self, target):
        """원격 제어 모드 진입: 대상 PC의 채팅방에 들어간다.
        입장에 성공하면(joined) 구독하고 예전처럼 S 질의로 상태를 맞춘다."""
        global chat_enabled
        if not MY_ID:
            print("[원격] 먼저 domichat에 로그인하세요.")
            return
        if self._local_snapshot is None:
            self._local_snapshot = {
                "timer": self.var_timer.get(),
                "log": self.var_logsave.get(),
                "rod": self.var_rod.get(),
                "bait": self.var_bait.get(),
                "res_label": self.lb_res.cget("text"),
                "status": self.current_status_key,
            }
        if not self.var_chat.get():          # 메시지는 강제 활성화 후 봉인
            self.var_chat.set(True)
            chat_enabled = True
            print(" -> [설정] 원격 제어를 위해 domichat 메시지를 활성화합니다.")

        self.remote_target = target
        self.remote_running_shown = False
        self.bt_pc.configure(text=target)
        self.remote_tank = None          # 첫 방송을 '새 소식'으로 받기 위해 비운다
        self._update_remote_widgets()
        self._set_start_button_remote()
        self.joining_room = room_of(target)
        print(f"\n[원격] '{target}' 제어를 시작합니다. 채팅방에 입장합니다...")
        CHAT.send({"t": "join", "room": self.joining_room, "pw": ROOM_PW})

    def _exit_remote(self):
        """원격 제어 종료: 상대 방에서 나오고 이 PC 제어로 복귀, 로컬 설정 복원."""
        if self.remote_target:
            room = room_of(self.remote_target)
            CHAT.send({"t": "sub", "room": room, "on": False})
            CHAT.send({"t": "leave", "room": room})
        self.joining_room = None
        self.remote_target = None
        self.pending = None
        self.remote_running_shown = None
        self.shot_wait = None          # 기다리던 사진은 포기한다(대상이 사라졌으므로)
        self.remote_tank = None
        self.bait_wait = None          # 기다리던 미끼 목록도 포기한다
        if self._bait_dlg is not None and self._bait_dlg.remote:
            self._bait_dlg.close()
        self._update_remote_widgets()
        if self._timer_debounce_id is not None:
            self.root.after_cancel(self._timer_debounce_id)
            self._timer_debounce_id = None
        self._close_res_dialog()

        snap, self._local_snapshot = self._local_snapshot, None
        if snap:
            self._applying_remote = True
            try:
                self.var_timer.set(snap["timer"])
                self.var_logsave.set(snap["log"])
                self.var_rod.set(snap["rod"])
                self.var_bait.set(snap["bait"])
                self.lb_res.configure(text=snap["res_label"])
            finally:
                self._applying_remote = False
        self._set_login_display()
        if self._running():
            self.bt_start.configure(text="중지", bg="#d9302e", fg="white",
                                    state="normal")
        else:
            self.bt_start.configure(text="시작", bg="#2eab4f", fg="white",
                                    state="normal")
        self.set_status(snap["status"] if snap else "idle")
        self._apply_ui_locks()
        print("[원격] 이 PC 제어로 복귀했습니다.")

    def _update_remote_widgets(self):
        """'domichat 메시지' 체크박스 칸을 모드에 따라 바꿔 끼운다(같은 grid 칸).
        직접 제어 모드 = 체크박스, 원격 제어 모드 = '스크린샷' 버튼.
        (그 체크박스는 원격에서 늘 봉인되므로 자리를 내주는 편이 낫다)"""
        if self.remote_target:
            self.cb_chat.grid_remove()
            self.bt_shot.grid()
        else:
            self.bt_shot.grid_remove()
            self.cb_chat.grid()

    def _set_start_button_remote(self, waiting=False):
        """원격 모드 시작/중지 버튼 표시 갱신. waiting=응답 대기(회색 '대기')."""
        if waiting:
            self.bt_start.configure(text="대기", bg=BTN_GRAY, fg="black",
                                    state="disabled")
        elif self.remote_running_shown:
            self.bt_start.configure(text="중지", bg="#d9302e", fg="white",
                                    state="normal")
        else:
            self.bt_start.configure(text="시작", bg="#2eab4f", fg="white",
                                    state="normal")

    # ---------- UI 봉인(중앙 관리) ----------
    def _apply_ui_locks(self):
        """모드/실행/응답대기 상태에 따라 위젯 활성/비활성을 일괄 적용.
        항상 활성: 로그 접기/지우기, 다크모드.
        제어PC 변경 버튼: 로컬 낚시 실행 중에만 봉인(모드 무관)."""
        running = self._running()
        remote = self.remote_target is not None
        pending = self.pending is not None

        def st(w, enabled):
            w.configure(state="normal" if enabled else "disabled")

        st(self.bt_pc, not running)
        st(self.bt_update, not running)
        # 'domichat 메시지' — 원격에선 애초에 '스크린샷' 버튼으로 바뀌어 가려진다
        # (_update_remote_widgets). 로컬에선 실행 중 봉인.
        st(self.cb_chat, (not running) and (not remote))
        # '스크린샷'(원격 전용) — 응답 대기 중이거나 사진을 기다리는 중이면 봉인
        st(self.bt_shot, remote and not pending and self.shot_wait is None)
        # 로그인/로그아웃은 **낚시 중에도 잠그지 않는다** — 원격 제어가 끊겼을 때
        # 되살릴 수단이 필요하기 때문이다. 원격 제어 중에만 봉인한다.
        st(self.bt_login, not remote and not MY_ID)
        st(self.bt_logout, not remote and bool(MY_ID))
        # 타이머/자동교체/로그저장/해상도 — 원격에선 응답 대기 중만 봉인
        flags_ok = (not pending) if remote else (not running)
        for w in (self.en_timer, self.cb_rod, self.cb_bait, self.cb_logsave,
                  self.bt_res_manual, self.bt_res_auto):
            st(w, flags_ok)
        # 즉시 회수/실시간 수량확인/취침 모드/프로그램 종료
        # — 로컬 상시, 원격은 대기 중 봉인
        always_ok = (not pending) if remote else True
        for w in (self.bt_collect_now, self.bt_tank_check, self.bt_sleep, self.bt_exit):
            st(w, always_ok)
        # 미끼 교체 — '미끼 자동교체'가 체크돼 있어야 눌린다(사용자). 로컬은 미끼 창을 읽는 중에만, 원격은
        # 응답·목록 대기 중에만 잠근다. 낚시 실행 중에도 누를 수 있다(낚시를 끊지 않고 읽는다).
        st(self.bt_bait, bool(self.var_bait.get()) and not self.bait_scanning
           and ((not pending and self.bait_wait is None) if remote else True))
        # 시작/중지 — 원격 대기 중 봉인('대기' 표시는 G/P 전용 별도 처리)
        if remote:
            if pending and self.pending.get("kind") not in ("G", "P"):
                st(self.bt_start, False)
            elif not pending:
                st(self.bt_start, True)

    # ---------- 미끼 교체 순서 (261217a — 옛 'BGOD 켜기' 자리) ----------
    def on_bait_button(self):
        """'미끼 교체' — 로컬이면 이 PC에서 미끼 창을 읽어 순서 창을 띄우고, 원격이면 피제어 PC에 L 명령.
        '미끼 자동교체'가 체크돼 있어야 눌린다(사용자). 낚시 실행 중에도 누를 수 있다 — 낚시를 끊지 않고 읽는다."""
        if not self.var_bait.get():
            return
        if self.remote_target:
            if self.pending is None and self.bait_wait is None:
                self._send_command("L", "L")
                print(f"\n[미끼 교체] {self.remote_target}에 미끼 목록을 요청했습니다...")
            return
        if self.bait_scanning or not self._can_operate():
            return
        print("\n[미끼 교체] 미끼 창을 읽습니다 — 낚시는 그대로 둡니다.")
        self._start_bait_scan(self._on_local_bait_scan)

    def _start_bait_scan(self, done):
        """미끼 창 읽기(배경 스레드 — 게임 조작 잠금을 잡으므로 회수·교체가 도는 중이면 끝나기를 기다린다).
        done(res) 는 메인 스레드에서 불린다. 로컬 버튼·원격 L 공용."""
        self.bait_scanning = True
        self._bait_prev_status = self.current_status_key
        self.set_status("baitscan")
        self._apply_ui_locks()
        if _game_lock.acquire(blocking=False):
            _game_lock.release()
        else:
            print("[미끼 교체] 진행 중인 회수·교체 동작이 끝나면 미끼 창을 읽습니다.")

        def _bg():
            try:
                res = scan_bait_inventory()
            except RoutineAborted:
                print("[중지] 미끼 창 읽기를 중단했습니다.")
                res = {"ok": False, "reason": "aborted"}
            except Exception:
                traceback.print_exc()
                res = {"ok": False, "reason": "error"}
            finally:
                # 내가 켠 캡처는 정리(워커가 돌면 워커 소유)
                if not self._running() and game_capture is not None and game_capture.is_running:
                    game_capture.stop()

            def fin():
                self.bait_scanning = False
                if self.current_status_key == "baitscan":
                    self.set_status(self._bait_prev_status)
                self._apply_ui_locks()
                done(res)
            self._ui_q.put(fin)          # tkinter 는 메인 스레드에서만 — root.after 를 다른 스레드에서 부르지 않는다

        threading.Thread(target=_bg, daemon=True).start()

    def _on_local_bait_scan(self, res):
        if not res.get("ok"):
            print("[미끼 교체] 미끼 목록을 읽지 못했습니다 — "
                  + BAIT_FAIL_TEXT.get(res.get("reason"), str(res.get("reason"))))
            return
        items = bait_merge(res["entries"], res["in_use"])
        self._open_bait_dialog(items, MY_ID or "이 PC", bait_apply_order, remote=False)

    def _open_bait_dialog(self, items, who, on_save, remote):
        if self._bait_dlg is not None:
            self._bait_dlg.close()
        self._bait_dlg = BaitOrderDialog(self, items, who, on_save, remote=remote)

    # 피제어 쪽 — 원격 L·O
    def _cmd_bait_list(self, reply):
        if not self.var_bait.get():
            return reply("L,fail,off")
        if self.bait_scanning:
            return reply("L,fail,busy")
        if not self.ocr_ready or CURRENT_RESOLUTION is None:
            return reply("L,fail,notready")
        reply("L")                       # 명령 수신 ack — 목록은 읽은 뒤에

        def done(res):
            if res.get("ok"):
                reply("L,ok," + bait_encode_list(bait_merge(res["entries"], res["in_use"])))
            else:
                reply(f"L,fail,{res.get('reason') or 'error'}")
        self._start_bait_scan(done)

    def _cmd_bait_order(self, args, reply):
        dec = bait_decode_order(",".join(args[1:]))
        if dec is None:
            return reply("O,fail")
        bait_apply_order(*dec)
        reply(f"O,ok,{len(bait_chain())}")

    # 제어 쪽 — L 응답
    def _on_remote_bait_list(self, rest):
        target = self.remote_target
        if len(rest) == 1:               # ack — 읽는 중
            self.bait_wait = time.time()
            self._bait_prev_status = self.current_status_key
            self.set_status("baitscan")
            self._apply_ui_locks()
            print(f"[미끼 교체] {target}가 미끼 창을 읽고 있습니다...")
            return
        self._end_bait_wait()
        if rest[1] != "ok":
            why = rest[2] if len(rest) > 2 else ""
            print(f"[미끼 교체] {target}가 미끼 목록을 읽지 못했습니다 — {BAIT_FAIL_TEXT.get(why, why)}")
            return
        items = bait_decode_list(rest[2] if len(rest) > 2 else "")
        if items is None:
            print(f"[미끼 교체] {target}의 미끼 목록을 해석하지 못했습니다(규격 밖).")
            return

        def save(order, in_use):
            if self.remote_target != target:
                print(f"[미끼 교체] {target} 제어가 끝나 교체 순서를 보내지 않았습니다.")
                return
            if self.pending is not None:
                print("[미끼 교체] 다른 명령의 응답을 기다리는 중이라 보내지 못했습니다. 잠시 뒤 다시 하세요.")
                return
            self._send_command("O," + bait_encode_order(order, in_use), "O")
        self._open_bait_dialog(items, target, save, remote=True)

    def _end_bait_wait(self):
        self.bait_wait = None
        if self.current_status_key == "baitscan":
            self.set_status(getattr(self, "_bait_prev_status", "idle"))
        self._apply_ui_locks()

    def _check_bait_wait(self):
        if self.bait_wait is None or time.time() - self.bait_wait <= BAIT_LIST_TIMEOUT:
            return
        self._end_bait_wait()
        print(f"[미끼 교체] {self.remote_target}에게서 미끼 목록이 오지 않습니다. 잠시 뒤 다시 눌러 보세요.")

    # ---------- 예약 종료 (원격 Y 전용) ----------
    # 버튼은 261101b에 'BGOD 켜기'로 바뀌어 이 PC에서 예약을 거는 길은 원격 Y
    # (웹앱·옛 앱)뿐이다. 그쪽이 남아 있는 한 타이머·남은 시간 표시·종료는 둔다.
    def _schedule_exit(self, minutes):
        if self.exit_after_id is not None:
            self.root.after_cancel(self.exit_after_id)
        self.exit_deadline = time.time() + minutes * 60.0
        self.exit_after_id = self.root.after(int(minutes * 60 * 1000),
                                             self._scheduled_exit_fire)
        when = time.strftime('%H:%M:%S', time.localtime(self.exit_deadline))
        print(f"[예약 종료] {minutes:g}분 뒤({when})에 프로그램을 종료합니다.")
        self._refresh_status_display()
        if not self._sched_ticking:
            self._sched_ticking = True
            self.root.after(1000, self._tick_sched)

    def _cancel_sched_exit(self):
        if self.exit_after_id is not None:
            self.root.after_cancel(self.exit_after_id)
            print("[예약 종료] 예약이 해제되었습니다.")
        self.exit_after_id = None
        self.exit_deadline = None
        self._refresh_status_display()

    def _tick_sched(self):
        """예약 종료 활성 중 남은 시간 표시를 주기 갱신."""
        if self.exit_deadline is None:
            self._sched_ticking = False
            return
        self._refresh_status_display()
        self.root.after(1000, self._tick_sched)

    def _scheduled_exit_fire(self):
        # 수거/교체 루틴이 진행 중이어도 지체 없이 종료(워커는 데몬 스레드).
        print("\n[예약 종료] 예약된 시각이 되어 프로그램을 종료합니다.")
        self.on_exit()

    # ---------- 즉시 회수 ----------
    def _can_operate(self):
        """즉시 회수·낚시 시작 공통 가드: OCR/해상도 준비 안 되면 차단."""
        if not self.ocr_ready:
            print("[안내] OCR 모델이 준비되지 않아 실행할 수 없습니다.")
            return False
        if CURRENT_RESOLUTION is None:
            print("[안내] 해상도가 설정되지 않았습니다. "
                  "'자동 감지' 또는 '직접 설정'을 먼저 하세요.")
            return False
        return True

    def on_collect_now(self):
        """3초 뒤 게임을 전면으로 불러와 수거 루틴을 1회 실행(상시 작동).
        원격 모드에서는 W 명령을 발송한다."""
        if self.remote_target:
            if self.pending is None:
                self._send_command("W", "W")
            return
        if not self._can_operate():
            return
        if self.manual_collect is not None and self.manual_collect.is_alive():
            print("[안내] 이미 즉시 회수가 진행 중입니다.")
            return

        print("\n[즉시 회수] 3초 후 수거 루틴을 시작합니다.")
        self.set_status("collect3")

        def _run():
            try:
                abort_sleep(3.0)
                run_fishing_routine()
            except RoutineAborted:
                # 회수 도중 '중지'를 누른 경우 — 조용히 접는다
                print("[중지] 즉시 회수를 중단했습니다.")
            # 중지 상태에서 눌렀다면 루틴 종료 후 준비 상태로 복귀
            if not self._running():
                self._post_status("idle")

        self.manual_collect = threading.Thread(target=_run, daemon=True)
        self.manual_collect.start()

    # ---------- 시작/중지 ----------
    def _running(self):
        return self.worker is not None and self.worker.is_alive()

    def _start_fishing(self):
        """로컬 낚시 시작. 성공 시 True (원격 G 명령도 이 경로를 공유)."""
        if not self._can_operate():
            return False
        tval = self.var_timer.get().strip()
        if self._is_watch_value(tval):
            mode, interval_min = "watch", 0.0
        else:
            try:
                interval_min = float(tval)
                if interval_min <= 0:
                    raise ValueError
                mode = "timer"
            except ValueError:
                print("[안내] 타이머 값이 올바르지 않습니다. (분 단위 숫자, 0=감시 모드)")
                return False
        global chat_enabled
        chat_enabled = self.var_chat.get()

        # 직전 실행의 중단 요청이 남아 있으면 새 루틴이 시작하자마자 끊긴다.
        # (워커가 끝나며 스스로 풀지만, 어떤 경로로 들어오든 안전하도록 한 번 더)
        clear_abort()
        self.worker = FishingWorker(
            mode=mode, interval_min=interval_min,
            rod_swap=self.var_rod.get(), bait_swap=self.var_bait.get(),
            on_end=lambda: self.root.after(0, self._on_worker_end),
        )
        self.bt_start.configure(text="중지", bg="#d9302e", fg="white",
                                state="normal")
        self.worker.start()
        self._apply_ui_locks()
        return True

    def _stop_fishing(self):
        print("\n[시스템] 중지 요청 — 진행 중인 동작을 버리고 즉시 멈춥니다.")
        self.stop_blackout("매크로 중지")
        self.bt_start.configure(text="중지 중...", state="disabled")
        self.worker.stop()

    def on_start_stop(self):
        if self.remote_target:
            # 원격: G/P 발송 후 응답 전까지 회색 '대기'
            if self.pending is not None:
                return
            self._send_command("P" if self.remote_running_shown else "G",
                               "P" if self.remote_running_shown else "G")
            self._set_start_button_remote(waiting=True)
            return

        if self._running():
            self._stop_fishing()
        else:
            self._start_fishing()

    def _on_worker_end(self):
        self.bt_start.configure(text="시작", bg="#2eab4f", fg="white",
                                state="normal")
        self._apply_ui_locks()
        # 끊김 상태 문구는 유지(사용자에게 상황 안내), 그 외엔 준비 상태로
        if getattr(self, "current_status_key", "") not in ("disconnect", "nowindow", "ocrfail"):
            self.set_status("idle")
        print("[시스템] 낚시 자동화가 중지되었습니다.")

    # ---------- 업데이트 ----------
    def on_check_update(self):
        """'⟳' 버튼 — 수동 업데이트 확인. 로컬 낚시 실행 중엔 잠겨 있어
        호출되지 않음(_apply_ui_locks). 원격 제어 중에는 미지원(그 PC에서
        직접 확인해야 함)."""
        if self.remote_target:
            print("[업데이트] 원격 제어 중에는 이 PC의 업데이트를 확인할 수 없습니다.")
            return

        self.bt_update.configure(state="disabled")
        print(f"[업데이트] 버전 확인 중... (현재 {APP_VERSION})")

        def _bg():
            latest, err, notes = fetch_latest_version()
            self._update_notes = notes
            if err:
                print(f"[업데이트] {err}")
            self.root.after(0, lambda: self._on_version_checked(latest))

        threading.Thread(target=_bg, daemon=True).start()

    def _on_version_checked(self, latest):
        if not self._running():
            self.bt_update.configure(state="normal")
        if latest is None:
            pass                     # 까닭은 _bg 가 이미 찍었다
        elif latest == APP_VERSION:
            print(f"[업데이트] 이미 최신 버전입니다. ({APP_VERSION})")
            self.lb_status.configure(text="업데이트가 없습니다.")
            self.root.after(3000, self._refresh_status_display)
        elif latest > APP_VERSION:
            self._show_update_dialog(latest)
        else:
            print(f"[업데이트] 현재 버전({APP_VERSION})이 리포 버전({latest})보다"
                  " 최신이거나 같습니다.")

    def _show_update_dialog(self, latest):
        """업데이트 발견 시 뜨는 안내 팝업. [업데이트]=다운로드+재시작, [취소]=무시."""
        top = tk.Toplevel(self.root)
        top.title("업데이트")
        top.resizable(False, False)
        top.grab_set()
        t = THEME["dark" if self.dark else "light"]
        top.configure(bg=t["bg"])

        tk.Label(top, text="업데이트가 있습니다.", font=FONT,
                 bg=t["bg"], fg=t["fg"]).pack(padx=24, pady=(14, 6))
        tk.Label(top, text=f"현재 : {APP_VERSION}", font=FONT,
                 bg=t["bg"], fg=t["fg"]).pack(padx=24, pady=0, anchor="w")
        tk.Label(top, text=f"신규 : {latest}", font=FONT,
                 bg=t["bg"], fg=t["fg"]).pack(padx=24, pady=(0, 10), anchor="w")

        def on_update():
            top.destroy()
            self._download_and_apply_update(latest)

        row = tk.Frame(top, bg=t["bg"])
        row.pack(padx=16, pady=(0, 14))
        tk.Button(row, text="업데이트", font=FONT, bg=BTN_GRAY, width=8,
                  command=on_update).pack(side="left", padx=(0, 6))
        tk.Button(row, text="취소", font=FONT, bg=BTN_GRAY, width=8,
                  command=top.destroy).pack(side="left")

    def _download_and_apply_update(self, latest):
        """새 판 받기·설치는 updater.py 가 콘솔 창에서 한다(앱·패키지·모델·도우미 중 바뀐 것만). 성공하면 다시 띄운다."""
        self.bt_update.configure(state="disabled")
        print(f"[업데이트] {latest} 받는 중... (새 창에 진행률이 나옵니다)")
        try:
            save_config(self.server_ip, MY_ID, self.pc_list)
            self._save_log_on_exit()
        except Exception:
            pass

        def _bg():
            apply_update_and_restart()          # 성공하면 반환하지 않는다(다시 띄운 뒤 os._exit)
            self.root.after(0, lambda: (None if self._running() else self.bt_update.configure(state="normal")))

        threading.Thread(target=_bg, daemon=True).start()

    # ---------- 종료 ----------
    def on_exit_button(self):
        """'프로그램 종료' 버튼: 로컬이면 이 PC 종료, 원격이면 상대(Q) 종료."""
        if self.remote_target:
            if self.pending is None:
                self._send_command("Q", "Q")
            return
        self.on_exit()

    def on_exit(self):
        """이 PC의 domiman 종료 (창 X 버튼은 모드와 무관하게 항상 이 경로).
        필요한 저장만 마치고 os._exit로 '즉시' 끝낸다. 과거엔 root.destroy 후
        인터프리터 종료 때 torch/OpenMP 등 네이티브 스레드 정리를 기다리느라
        (로그 저장과 무관하게) 창이 '응답 없음'으로 늦게 꺼졌다 → 데몬/네이티브
        스레드 대기를 건너뛰는 os._exit(0)로 해결. 소켓은 OS가 닫아준다."""
        self.stop_blackout("프로그램 종료")   # 검은 화면을 남긴 채 끝내지 않는다
        try:
            save_config(self.server_ip, MY_ID, self.pc_list)
            # 방장이 방을 나가는 것을 상대가 곧바로 알도록 정상 로그아웃을 보낸다
            # (이걸 안 하면 서버가 최대 45초 뒤에야 이탈로 처리한다).
            CHAT.logout()
            if self._running():
                self.worker.stop()
            self._save_log_on_exit()   # 로그 저장 OFF면 즉시 반환
            _vm_shutdown()             # 261216f — 가상 마우스 도우미 닫기(장치 지움)
        except Exception:
            pass
        finally:
            os._exit(0)   # 즉시 종료(네이티브 스레드 정리 대기 없음)


# ============================================================
# [12. 시작 지점]
# ============================================================
if __name__ == "__main__":
    root = tk.Tk()
    app = DomimanApp(root)
    root.mainloop()
