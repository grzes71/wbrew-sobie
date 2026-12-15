"""LZB packer (scripts/lzb.py) and 6502 unpacker (lib/lzb.asm) tests."""

from __future__ import annotations

import random

import pytest
from py65.devices.mpu6502 import MPU

from scripts.lzb import LzbError, compress, decompress
from tests.test_engine import LAB_PATH, XEX_PATH, load_xex, parse_labels, run_subroutine

SAMPLES = {
    "empty": b"",
    "one": b"\x42",
    "zeros": bytes(700),
    "ramp": bytes(range(256)) * 3,
    "overlap_run": b"ab" * 300,
    "text": b"FUNKY KOVAL WBREW SOBIE " * 20,
}


def _random_samples() -> dict[str, bytes]:
    rng = random.Random(1234)
    out = {}
    for n in (1, 2, 9, 10, 255, 256, 257, 1500):
        out[f"rand{n}"] = bytes(rng.randrange(256) for _ in range(n))
        out[f"lowent{n}"] = bytes(rng.choice(b"\x00\x00\x00\x55\xaa") for _ in range(n))
    return out


ALL = {**SAMPLES, **_random_samples()}


@pytest.mark.parametrize("name", sorted(ALL))
def test_python_round_trip(name: str) -> None:
    data = ALL[name]
    assert decompress(compress(data)) == data


def test_compression_gains_on_repetitive_data() -> None:
    assert len(compress(bytes(1024))) < 200
    assert len(compress(b"ab" * 512)) < 200


def test_decompress_rejects_bad_streams() -> None:
    with pytest.raises(LzbError):
        decompress(b"")  # truncated: no end marker
    with pytest.raises(LzbError):
        decompress(bytes([0x80, 0x05, 0x00]))  # match before any output


def _unpack_6502(packed: bytes, dst: int) -> bytes:
    mem = bytearray(65536)
    load_xex(XEX_PATH, mem)
    labels = parse_labels(LAB_PATH)
    src = 0x0700  # free low RAM, never part of the XEX image
    assert src + len(packed) <= dst
    mem[src : src + len(packed)] = packed
    mem[labels["ZP_LZB_SRC"]] = src & 0xFF
    mem[labels["ZP_LZB_SRC"] + 1] = src >> 8
    mem[labels["ZP_LZB_DST"]] = dst & 0xFF
    mem[labels["ZP_LZB_DST"] + 1] = dst >> 8
    mpu = MPU(memory=mem)
    mpu.reset()
    run_subroutine(mpu, labels["LZB_UNPACK"], max_steps=3_000_000)
    return bytes(mem)


@pytest.mark.parametrize("name", ["one", "zeros", "overlap_run", "rand1500", "lowent1500", "ramp"])
def test_6502_unpacker_matches_python(name: str) -> None:
    data = ALL[name]
    packed = compress(data)
    dst = 0x1000
    mem = _unpack_6502(packed, dst)
    assert mem[dst : dst + len(data)] == data
    assert mem[dst + len(data)] == 0, "unpacker must not write past the unpacked size"
