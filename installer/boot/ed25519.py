# -*- coding: utf-8 -*-
"""Ed25519 서명·검증 (RFC 8032, 순수 파이썬 — 표준 라이브러리만).

검증(verify)이 갱신기의 신뢰 뿌리다. 서명(sign)은 배포 PC 의 make_release.py 만 쓴다.
※ 서명 쪽은 상수 시간이 아니다 — 남이 시간을 잴 수 없는 배포 PC 에서만 쓸 것.
RFC 8032 6절 참고 구현을 따른다(확장 좌표).
"""
import hashlib

__all__ = ["public_key", "sign", "verify", "load_hex"]

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _sha512(b):
    return hashlib.sha512(b).digest()


def _inv(x):
    return pow(x, _P - 2, _P)


def _add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _P
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _P
    C = 2 * P[3] * Q[3] * _D % _P
    D = 2 * P[2] * Q[2] % _P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _P, G * H % _P, F * G % _P, E * H % _P)


def _mul(s, P):
    Q = (0, 1, 1, 0)  # 항등원
    while s > 0:
        if s & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        s >>= 1
    return Q


def _equal(P, Q):
    if (P[0] * Q[2] - Q[0] * P[2]) % _P:
        return False
    if (P[1] * Q[2] - Q[1] * P[2]) % _P:
        return False
    return True


def _recover_x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inv(_D * y * y + 1)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _compress(P):
    zi = _inv(P[2])
    x = P[0] * zi % _P
    y = P[1] * zi % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


def _expand(secret):
    if len(secret) != 32:
        raise ValueError("비밀 키는 32바이트여야 한다")
    h = _sha512(secret)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_key(secret):
    """32바이트 비밀 키(시드) → 32바이트 공개 키."""
    a, _ = _expand(bytes(secret))
    return _compress(_mul(a, _G))


def sign(secret, msg):
    """비밀 키(32바이트)로 msg 에 서명 → 64바이트."""
    secret, msg = bytes(secret), bytes(msg)
    a, prefix = _expand(secret)
    A = _compress(_mul(a, _G))
    r = int.from_bytes(_sha512(prefix + msg), "little") % _L
    Rs = _compress(_mul(r, _G))
    h = int.from_bytes(_sha512(Rs + A + msg), "little") % _L
    s = (r + h * a) % _L
    return Rs + int.to_bytes(s, 32, "little")


def verify(public, msg, signature):
    """서명이 맞으면 True. 형식이 틀려도 예외 없이 False."""
    try:
        public, msg, signature = bytes(public), bytes(msg), bytes(signature)
    except (TypeError, ValueError):
        return False
    if len(public) != 32 or len(signature) != 64:
        return False
    A = _decompress(public)
    if A is None:
        return False
    Rs = signature[:32]
    R = _decompress(Rs)
    if R is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    h = int.from_bytes(_sha512(Rs + public + msg), "little") % _L
    return _equal(_mul(s, _G), _add(R, _mul(h, A)))


def load_hex(text, nbytes):
    """hex 한 줄 → bytes(길이 확인). 공백·줄바꿈은 무시."""
    t = "".join(str(text).split())
    b = bytes.fromhex(t)
    if len(b) != nbytes:
        raise ValueError("길이가 %d바이트가 아니다" % nbytes)
    return b
