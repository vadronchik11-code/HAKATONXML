from __future__ import annotations

import hashlib

def _isdig(s: str) -> bool:
    return s.isascii() and s.isdigit()
from functools import lru_cache

_TABLE_LIMIT = 10_000

_M64 = (1 << 64) - 1
_ROUNDS = 8

class DigitPermutation:
    def __init__(self, key: bytes, label: str) -> None:
        self._key = hashlib.blake2b(key + b"|fpe|" + label.encode(), digest_size=32).digest()
        self._tables: dict[tuple[int, int], list[int]] = {}
        self._round_keys: dict[int, tuple[int, ...]] = {}
        self.apply = lru_cache(maxsize=16_384)(self._apply)

    def _rk(self, domain: int) -> tuple[int, ...]:
        ks = self._round_keys.get(domain)
        if ks is None:
            ks = tuple(
                int.from_bytes(hashlib.blake2b(domain.to_bytes(8, "big") + bytes([i]), key=self._key,
                                               digest_size=8).digest(), "big")
                for i in range(_ROUNDS + 1))
            self._round_keys[domain] = ks
        return ks

    def _prf(self, domain: int, rnd: int, value: int, nbytes: int) -> int:
        z = (value ^ self._rk(domain)[rnd % (_ROUNDS + 1)]) & _M64
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M64
        return z ^ (z >> 31)

    def _table(self, domain_id: int, size: int) -> tuple[list[int], list[int]]:
        table = self._tables.get((domain_id, size))
        if table is None:
            order = sorted(range(size), key=lambda v: self._prf(domain_id, 255, v, 8))
            inv = [0] * size
            for i, v in enumerate(order):
                inv[v] = i
            table = (order, inv)
            self._tables[(domain_id, size)] = table
        return table

    def _geometry(self, size: int) -> tuple[int, int]:
        bits = max(2, (size - 1).bit_length())
        if bits % 2:
            bits += 1
        half = bits // 2
        return half, (1 << half) - 1

    def _feistel(self, domain_id: int, size: int, value: int) -> int:
        half, mask = self._geometry(size)
        ks = self._rk(domain_id)
        x = value
        while True:
            left, right = x >> half, x & mask
            for rnd in range(_ROUNDS):
                z = right ^ ks[rnd]
                z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M64
                z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M64
                left, right = right, left ^ ((z ^ (z >> 31)) & mask)
            x = (left << half) | right
            if x < size:
                return x

    def _feistel_inv(self, domain_id: int, size: int, value: int) -> int:
        half, mask = self._geometry(size)
        ks = self._rk(domain_id)
        x = value
        while True:
            left, right = x >> half, x & mask
            for rnd in range(_ROUNDS - 1, -1, -1):
                z = left ^ ks[rnd]
                z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M64
                z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M64
                left, right = right ^ ((z ^ (z >> 31)) & mask), left
            x = (left << half) | right
            if x < size:
                return x

    def permute_int(self, domain_id: int, size: int, value: int) -> int:
        if size <= 1:
            return value
        if size <= _TABLE_LIMIT:
            order, inv = self._table(domain_id, size)
            return order[(inv[value] + 1) % size]
        return self._feistel(domain_id, size, (self._feistel_inv(domain_id, size, value) + 1) % size)

    def _apply(self, digits: str) -> str:
        n = len(digits)
        if n == 0:
            return digits
        if digits[0] != "0":
            base = 10 ** (n - 1)
            size = 9 * base
            out = self.permute_int(n * 2, size, int(digits) - base) + base
            return str(out)
        if n == 1:
            return digits
        size = 10 ** (n - 1)
        out = self.permute_int(n * 2 + 1, size, int(digits))
        return str(out).zfill(n)

_INN10_W = (2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN11_W = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN12_W = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)

def _ctrl(digits: str, weights: tuple[int, ...]) -> str:
    return str(sum(int(d) * w for d, w in zip(digits, weights)) % 11 % 10)

def inn_is_valid(d: str) -> bool:
    if len(d) == 10 and _isdig(d):
        return _ctrl(d[:9], _INN10_W) == d[9]
    if len(d) == 12 and _isdig(d):
        return _ctrl(d[:10], _INN11_W) == d[10] and _ctrl(d[:11], _INN12_W) == d[11]
    return False

def inn_fix(d: str) -> str:
    if len(d) == 10:
        return d[:9] + _ctrl(d[:9], _INN10_W)
    if len(d) == 12:
        d11 = d[:10] + _ctrl(d[:10], _INN11_W)
        return d11 + _ctrl(d11, _INN12_W)
    return d

def snils_ctrl(d9: str) -> str:
    s = sum(int(c) * (9 - i) for i, c in enumerate(d9))
    if s > 101:
        s %= 101
    if s in (100, 101):
        s = 0
    return f"{s:02d}"

def snils_is_valid(d: str) -> bool:
    return len(d) == 11 and _isdig(d) and snils_ctrl(d[:9]) == d[9:]

class NumberMapper:

    def __init__(self, key: bytes, inn_keep_prefix: int = 2) -> None:
        self.generic = DigitPermutation(key, "number")
        self.phone = DigitPermutation(key, "phone")
        self.inn = DigitPermutation(key, "inn")
        self.snils = DigitPermutation(key, "snils")
        self.inn_keep_prefix = inn_keep_prefix

    def number(self, digits: str) -> str:
        return self.generic.apply(digits)

    def phone_digits(self, digits: str) -> str:

        if len(digits) == 11 and digits[0] in "78":
            return digits[0] + self.phone.apply(digits[1:])
        if len(digits) > 1:
            return self.phone.apply(digits)
        return digits

    def inn_digits(self, digits: str) -> str:
        n = len(digits)
        body_len = 9 if n == 10 else 10 if n == 12 else n
        k = min(self.inn_keep_prefix, body_len - 1)
        body = digits[:k] + self.inn.apply(digits[k:body_len])
        return inn_fix(body + digits[body_len:]) if n in (10, 12) else body

    def snils_digits(self, digits: str) -> str:
        body = self.snils.apply(digits[:9])
        return body + snils_ctrl(body)

def map_digits_in(value: str, fn) -> str:
    digits = "".join(c for c in value if "0" <= c <= "9")
    if not digits:
        return value
    mapped = iter(fn(digits))
    return "".join(next(mapped) if "0" <= c <= "9" else c for c in value)
