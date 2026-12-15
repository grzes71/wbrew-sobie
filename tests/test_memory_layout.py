"""Live-build checks for the runtime-only RAM block at $1000..$1FFF (see docs/memory-audit.md)."""

from __future__ import annotations

from scripts.check_memory import parse_lab_symbols, parse_xex_segments
from tests.test_engine import LAB_PATH, XEX_PATH

RUNTIME_RAM_START = 0x1000
RUNTIME_RAM_END = 0x1FFF
XEX_LOAD_START = 0x2000


def _user_segments():
    return [s for s in parse_xex_segments(XEX_PATH) if not (0x02E0 <= s.start <= 0x02E3)]


def test_runtime_ram_block_lives_below_xex_load_range() -> None:
    """Screen, status, room buffers and PMG sit in $1000..$1FFF, which no XEX segment loads into."""
    labels = parse_lab_symbols(LAB_PATH)

    for name in ("SCREEN_VRAM", "STATUS_LINE_VRAM", "ROOM_DLIST", "ANIM_ROOM_COUNT",
                 "ROOM_BLOCK_MAP", "ROOM_LADDER_MAP", "PMG_BASE"):
        assert RUNTIME_RAM_START <= labels[name] <= RUNTIME_RAM_END, f"{name} = ${labels[name]:04X}"

    assert labels["PMG_BASE"] & 0x07FF == 0, "single-line PMG needs a 2 KB aligned PMBASE"
    assert labels["PMG_BASE"] + 0x07FF <= RUNTIME_RAM_END
    # ANTIC screen memory must not cross a 4 KB boundary.
    assert labels["SCREEN_VRAM"] >> 12 == (labels["SCREEN_VRAM"] + 959) >> 12

    for seg in _user_segments():
        assert seg.start >= XEX_LOAD_START, (
            f"XEX segment ${seg.start:04X}..${seg.end:04X} would load into runtime-only RAM"
        )


def test_title_display_lists_stay_in_one_1kb_page() -> None:
    """title_dlist + game_dlist flow in the $2000 segment but must not cross a 1 KB boundary."""
    labels = parse_lab_symbols(LAB_PATH)
    start = labels["TITLE_DLISTS_START"]
    end = labels["TITLE_DLISTS_END"] - 1
    assert end - start + 1 == 64
    assert start & 0xFC00 == end & 0xFC00
    assert end < labels["TITLE_CHARSET_0"]


def test_main_forces_cold_start_on_reset() -> None:
    """main starts with CLD; LDA #1; STA COLDST so RESET does not re-enter an overwritten DOS."""
    labels = parse_lab_symbols(LAB_PATH)
    mem = bytearray(65536)
    for seg_bytes_start, data in _segment_payloads():
        mem[seg_bytes_start:seg_bytes_start + len(data)] = data
    main = labels["MAIN"]
    coldst = labels["COLDST"]
    assert bytes(mem[main:main + 6]) == bytes([0xD8, 0xA9, 0x01, 0x8D, coldst & 0xFF, coldst >> 8])


def _segment_payloads():
    data = XEX_PATH.read_bytes()
    idx = 2
    while idx < len(data):
        if data[idx:idx + 2] == b"\xff\xff":
            idx += 2
        start = data[idx] | (data[idx + 1] << 8)
        end = data[idx + 2] | (data[idx + 3] << 8)
        idx += 4
        yield start, data[idx:idx + end - start + 1]
        idx += end - start + 1
