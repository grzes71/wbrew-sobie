#!/usr/bin/env python3
"""LZB: tiny bit-flag LZSS packer for Atari 8-bit scene assets (6502 unpacker: lib/lzb.asm).

Stream format (decoder consumes bytes strictly in this order):

* Flag bits come from "flag bytes" read MSB-first. When the decoder needs a
  flag bit and the current flag byte is used up, it reads the next stream byte
  as the new flag byte. The encoder therefore places each flag byte exactly at
  the stream position where the decoder will ask for it.
* Token, selected by one flag bit:
    - ``0`` literal: next stream byte is copied to the output.
    - ``1`` match: next stream byte is the back offset ``1..255`` followed by
      ``LEN_BITS`` flag bits (MSB first) holding ``length - MIN_MATCH``.
      Bytes are copied forward one at a time, so overlapping matches work.
    - ``1`` followed by offset byte ``0``: end of stream (no length bits).

Costs: literal 9 bits, match 12 bits, end marker 9 bits. Parsing is optimal
(shortest bit cost) for this format.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

MIN_MATCH = 2
LEN_BITS = 3
MAX_MATCH = MIN_MATCH + (1 << LEN_BITS) - 1  # 9
MAX_OFFSET = 255  # offset byte 0 is the end marker

LITERAL_BITS = 1 + 8
MATCH_BITS = 1 + 8 + LEN_BITS


class LzbError(Exception):
    """Raised on malformed LZB input."""


def _optimal_parse(data: bytes) -> list[tuple[int, int]]:
    """Return tokens as (length, offset); offset 0 means a literal of length 1."""
    n = len(data)
    cost = [0] * (n + 1)
    step: list[tuple[int, int]] = [(1, 0)] * (n + 1)
    for i in range(n - 1, -1, -1):
        best = LITERAL_BITS + cost[i + 1]
        choice = (1, 0)
        limit = min(MAX_MATCH, n - i)
        if limit >= MIN_MATCH:
            for j in range(max(0, i - MAX_OFFSET), i):
                length = 0
                while length < limit and data[j + length] == data[i + length]:
                    length += 1
                for ln in range(MIN_MATCH, length + 1):
                    c = MATCH_BITS + cost[i + ln]
                    if c < best:
                        best = c
                        choice = (ln, i - j)
        cost[i] = best
        step[i] = choice
    tokens: list[tuple[int, int]] = []
    i = 0
    while i < n:
        tokens.append(step[i])
        i += step[i][0]
    return tokens


class _Writer:
    def __init__(self) -> None:
        self.out = bytearray()
        self.flag_pos = -1
        self.flag_bit = 0  # bits remaining in current flag byte

    def bit(self, value: int) -> None:
        if self.flag_bit == 0:
            self.flag_pos = len(self.out)
            self.out.append(0)
            self.flag_bit = 8
        self.flag_bit -= 1
        if value:
            self.out[self.flag_pos] |= 1 << self.flag_bit

    def byte(self, value: int) -> None:
        self.out.append(value & 0xFF)


def compress(data: bytes) -> bytes:
    """Compress ``data`` to an LZB stream (always ends with the end marker)."""
    w = _Writer()
    pos = 0
    for length, offset in _optimal_parse(bytes(data)):
        if offset == 0:
            w.bit(0)
            w.byte(data[pos])
        else:
            w.bit(1)
            w.byte(offset)
            code = length - MIN_MATCH
            for b in range(LEN_BITS - 1, -1, -1):
                w.bit((code >> b) & 1)
        pos += length
    w.bit(1)
    w.byte(0)
    return bytes(w.out)


def decompress(stream: bytes) -> bytes:
    """Reference decoder mirroring lib/lzb.asm exactly."""
    out = bytearray()
    src = 0
    flags = 0
    left = 0

    def next_byte() -> int:
        nonlocal src
        if src >= len(stream):
            raise LzbError("LZB stream truncated")
        value = stream[src]
        src += 1
        return value

    def next_bit() -> int:
        nonlocal flags, left
        if left == 0:
            flags = next_byte()
            left = 8
        left -= 1
        return (flags >> left) & 1

    while True:
        if next_bit() == 0:
            out.append(next_byte())
            continue
        offset = next_byte()
        if offset == 0:
            return bytes(out)
        code = 0
        for _ in range(LEN_BITS):
            code = (code << 1) | next_bit()
        if offset > len(out):
            raise LzbError(f"LZB offset {offset} before start of output")
        for _ in range(code + MIN_MATCH):
            out.append(out[-offset])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pack a binary file with LZB (see lib/lzb.asm).")
    parser.add_argument("input", type=Path, nargs="+", help="Input file(s), concatenated in order.")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output .lzb file.")
    parser.add_argument("--max-size", type=int, default=None,
                        help="Fail if the unpacked size exceeds this many bytes.")
    args = parser.parse_args(argv)

    data = b"".join(p.read_bytes() for p in args.input)
    if args.max_size is not None and len(data) > args.max_size:
        print(f"ERROR: {len(data)} B exceeds unpack buffer ({args.max_size} B).", file=sys.stderr)
        return 1
    packed = compress(data)
    if decompress(packed) != data:
        print("ERROR: LZB round-trip mismatch.", file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(packed)
    names = " + ".join(p.as_posix() for p in args.input)
    print(f"LZB: {names} ({len(data)} B) -> {args.output.as_posix()} ({len(packed)} B, "
          f"saved {len(data) - len(packed)} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
