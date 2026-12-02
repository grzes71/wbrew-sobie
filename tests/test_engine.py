"""Automated py65 and pipeline tests for Funky Koval - Wbrew Sobie."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from py65.devices.mpu6502 import MPU

from scripts.compile_title_screen import rle_compress, rle_decompress

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"
JSON_PATH = ROOT_DIR / "gen" / "title_charsets.json"

# Hardware & OS shadow register addresses from hardware.asm
COLPF0 = 0xD016
COLPF1 = 0xD017
COLPF2 = 0xD018
COLPF3 = 0xD019
COLBK = 0xD01A
PORTA = 0xD300
TRIG0 = 0xD010
CONSOL = 0xD01F
CHBASE = 0xD409
WSYNC = 0xD40A
NMIEN = 0xD40E
VDSLST = 0x0200
SDLSTL = 0x0230
COLOR0 = 0x02C4
COLOR1 = 0x02C5
COLOR2 = 0x02C6
COLOR3 = 0x02C7
COLOR4 = 0x02C8
CHBAS = 0x02F4


def parse_labels(lab_path: Path) -> dict[str, int]:
    """Parse MADS .lab file into upper-case symbol -> address mapping."""
    assert lab_path.exists(), f"Missing {lab_path}; run 'make all' first."
    labels: dict[str, int] = {}
    pattern = re.compile(r"^[0-9a-fA-F]{2}\t([0-9a-fA-F]{4})\t([A-Za-z0-9_.\@?]+)")
    for line in lab_path.read_text(encoding="utf-8").splitlines():
        m = pattern.match(line.strip())
        if m:
            labels[m.group(2).upper()] = int(m.group(1), 16)
    return labels


def load_xex(xex_path: Path, mem: bytearray) -> None:
    """Load Atari DOS .xex segments into a 64KB memory buffer."""
    assert xex_path.exists(), f"Missing {xex_path}; run 'make all' first."
    data = xex_path.read_bytes()
    idx = 0
    n = len(data)
    while idx < n:
        if idx + 2 <= n and data[idx] == 0xFF and data[idx + 1] == 0xFF:
            idx += 2
            if idx == n:
                break
        start = data[idx] | (data[idx + 1] << 8)
        end = data[idx + 2] | (data[idx + 3] << 8)
        idx += 4
        length = end - start + 1
        mem[start : end + 1] = data[idx : idx + length]
        idx += length


def run_subroutine(mpu: MPU, addr: int, max_steps: int = 200_000) -> int:
    """Execute a 6502 subroutine via JSR-equivalent return sentinel at $0100."""
    mpu.sp = 0xFD
    mpu.stPushWord(0x0100 - 1)
    mpu.memory[0x0100] = 0x00
    mpu.pc = addr
    c0 = mpu.processorCycles
    steps = 0
    while mpu.pc != 0x0100 and steps < max_steps:
        mpu.step()
        steps += 1
    assert mpu.pc == 0x0100, f"Subroutine at ${addr:04X} did not return within {max_steps} steps (PC=${mpu.pc:04X})"
    return mpu.processorCycles - c0


def run_interrupt_handler(mpu: MPU, addr: int, max_steps: int = 1_000) -> int:
    """Execute a 6502 interrupt handler ending with RTI ($40)."""
    mpu.sp = 0xFD
    mpu.stPushWord(0x0100)
    mpu.stPush(0x00)
    mpu.memory[0x0100] = 0x00
    mpu.pc = addr
    c0 = mpu.processorCycles
    steps = 0
    while mpu.pc != 0x0100 and steps < max_steps:
        mpu.step()
        steps += 1
    assert mpu.pc == 0x0100, f"ISR at ${addr:04X} did not RTI within {max_steps} steps (PC=${mpu.pc:04X})"
    return mpu.processorCycles - c0


@pytest.fixture()
def emu() -> tuple[MPU, bytearray, dict[str, int]]:
    """Provide fresh 64K RAM + MPU loaded with the built XEX and symbol table."""
    mem = bytearray(65536)
    load_xex(XEX_PATH, mem)
    labels = parse_labels(LAB_PATH)
    mpu = MPU(memory=mem)
    mpu.reset()
    return mpu, mem, labels


def test_rle_python_roundtrip() -> None:
    """Verify Python RLE compressor/decompressor on edge patterns."""
    samples = [
        [0] * 960,
        list(range(128)) * 7 + list(range(64)),
        [5, 5, 5, 1, 2, 3, 4, 9, 9, 9, 9, 0],
    ]
    for sample in samples:
        packed = rle_compress(sample)
        assert rle_decompress(packed) == sample


def test_title_rle_decompression_matches_json_ssot(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify that 6502 rle_decompress produces the exact 960 glyph bytes from title_charsets.json."""
    mpu, mem, labels = emu
    raw_json = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    expected_glifs = [g for cs in raw_json["charsets"] for g in cs["glifs"]]
    assert len(expected_glifs) == 960

    run_subroutine(mpu, labels["TITLE_ENTER"])

    vram_addr = labels["SCREEN_VRAM"]
    actual_vram = list(mem[vram_addr : vram_addr + 960])
    assert actual_vram == expected_glifs


def test_title_palette_and_dli_setup(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify global color registers and DLI/DLIST vectors after title_enter."""
    mpu, mem, labels = emu
    run_subroutine(mpu, labels["TITLE_ENTER"])

    assert mem[COLBK] == labels["PAL_COLBK"]
    assert mem[COLOR4] == labels["PAL_COLBK"]
    assert mem[COLPF0] == labels["PAL_COLOR0"]
    assert mem[COLOR0] == labels["PAL_COLOR0"]
    assert mem[COLPF1] == labels["PAL_COLOR1"]
    assert mem[COLOR1] == labels["PAL_COLOR1"]
    assert mem[COLPF2] == labels["PAL_COLOR2"]
    assert mem[COLOR2] == labels["PAL_COLOR2"]

    dlist_ptr = mem[SDLSTL] | (mem[SDLSTL + 1] << 8)
    assert dlist_ptr == labels["TITLE_DLIST"]

    vdslst_ptr = mem[VDSLST] | (mem[VDSLST + 1] << 8)
    assert vdslst_ptr == labels["TITLE_DLI_HANDLER"]

    assert mem[CHBAS] == (labels["TITLE_CHARSET_0"] >> 8)
    assert mem[CHBASE] == (labels["TITLE_CHARSET_0"] >> 8)
    assert mem[NMIEN] == 0xC0


def test_title_dli_handler_switches_charsets(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify that title_dli_handler updates CHBASE and HPOSM0..3 for all 24 rows and wraps around."""
    mpu, mem, labels = emu
    raw_json = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    dli_count = 24
    assert labels["TITLE_DLI_COUNT"] == dli_count

    run_subroutine(mpu, labels["TITLE_ENTER"])

    # Guard registers A, X, Y to ensure DLI handler preserves CPU registers
    mpu.a = 0xAA
    mpu.x = 0x55
    mpu.y = 0x33

    p5_row_x_addr = labels["P5_ROW_X"]
    for i in range(dli_count):
        line_y = i * 8
        seg_idx = next(
            cs["index"] for cs in raw_json["charsets"] if cs["start_line"] <= line_y < cs["end_line"]
        )
        cycles = run_interrupt_handler(mpu, labels["TITLE_DLI_HANDLER"])
        assert cycles <= 85, f"DLI took {cycles} cycles, exceeding safe scanline budget"
        expected_chbase = labels[f"TITLE_CHARSET_{seg_idx}"] >> 8
        assert mem[CHBASE] == expected_chbase
        row_x = mem[p5_row_x_addr + i]
        assert mem[0xD004] == row_x      # HPOSM0
        assert mem[0xD005] == row_x + 2  # HPOSM1
        assert mem[0xD006] == row_x + 4  # HPOSM2
        assert mem[0xD007] == row_x + 6  # HPOSM3
        assert mpu.a == 0xAA
        assert mpu.x == 0x55
        assert mpu.y == 0x33

    # After the last DLI in the frame, zp_dli_idx must wrap back to 0
    assert mem[labels["ZP_DLI_IDX"]] == 0


def test_state_machine_transitions(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify full state machine lifecycle: TITLE_SCREEN -> INTRO -> GAME -> GAME_OVER -> TITLE_SCREEN."""
    mpu, mem, labels = emu

    # Initialize state machine -> enters STATE_TITLE_SCREEN (0)
    mem[PORTA] = 0x0F
    mem[TRIG0] = 0x01
    mem[CONSOL] = 0x07
    run_subroutine(mpu, labels["STATE_MACHINE_INIT"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_TITLE_SCREEN"]

    # Frame with FIRE released -> stays in STATE_TITLE_SCREEN
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_TITLE_SCREEN"]

    # Press FIRE (TRIG0 = 0) -> transitions to STATE_INTRO
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_INTRO"]

    # Holding FIRE down on the next frame must NOT skip or advance out of STATE_INTRO
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_INTRO"]
    assert mem[labels["ZP_INTRO_DONE"]] == 0

    # Release FIRE, press FIRE to skip typewriter -> stays in STATE_INTRO with wait-for-release
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_INTRO"]
    assert mem[labels["ZP_INTRO_DONE"]] == 1

    # Holding FIRE while skip completes must NOT advance to STATE_GAME
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_INTRO"]

    # Release FIRE, then press FIRE -> transitions to STATE_GAME
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME"]

    # Holding FIRE down on the next frame must NOT trigger another transition (edge detection)
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME"]

    # Release FIRE, then press FIRE (with or without UP) -> stays in STATE_GAME (FIRE no longer exits)
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME"]
    assert mem[labels["ZP_FIRE_PRESSED"]] == 0

    # Press SELECT (CONSOL bit 1 = 0) -> transitions to STATE_GAME_OVER_FAILURE
    mem[CONSOL] = 0x05
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]
    mem[CONSOL] = 0x07

    # Release FIRE, then press FIRE -> returns to STATE_TITLE_SCREEN
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_TITLE_SCREEN"]

    # Advance through STATE_INTRO to STATE_GAME again, then press START -> STATE_GAME_OVER_SUCCESS
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_INTRO"]
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME"]

    # Wait one frame with CONSOL released ($07), then press START (bit 0 = 0) -> STATE_GAME_OVER_SUCCESS
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[CONSOL] = 0x06
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME_OVER_SUCCESS"]
    mem[CONSOL] = 0x07

    # Release FIRE, then press FIRE -> returns to STATE_TITLE_SCREEN
    mem[TRIG0] = 0x01
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[TRIG0] = 0x00
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_TITLE_SCREEN"]


def test_game_entry_ignores_held_consol_and_trigger(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Holding START/SELECT or FIRE across intro->game hand-off must not exit or trigger a shot on entry."""
    mpu, mem, labels = emu
    mem[PORTA] = 0x0F
    mem[TRIG0] = 0x01
    mem[CONSOL] = 0x07
    run_subroutine(mpu, labels["STATE_MACHINE_INIT"])

    # Advance TITLE -> INTRO -> skip -> hold START while pressing FIRE to enter STATE_GAME
    for trig in (0x00, 0x01, 0x00, 0x01):
        mem[TRIG0] = trig
        run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[CONSOL] = 0x06  # Hold START across intro->game transition
    mem[TRIG0] = 0x00   # Press FIRE to enter STATE_GAME
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME"]
    assert mem[labels["ZP_FIRE_PRESSED"]] == 0

    # Keep START and FIRE held on first game frame: must stay in STATE_GAME and NOT shoot
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME"]
    assert mem[labels["ZP_HERO_STATE"]] != labels["HERO_STATE_SHOOTING"]

    # Release START, then press START -> now exits to STATE_GAME_OVER_SUCCESS
    mem[CONSOL] = 0x07
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    mem[CONSOL] = 0x06
    run_subroutine(mpu, labels["STATE_MACHINE_STEP"])
    assert mem[labels["ZP_CURRENT_STATE"]] == labels["STATE_GAME_OVER_SUCCESS"]


def test_last_charset_filled_with_game_font(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify that remaining slots of the last charset (82 glyphs) match fonts/font.fnt."""
    mpu, mem, labels = emu
    font_file = ROOT_DIR / "fonts" / "font.fnt"
    assert font_file.exists(), f"Missing {font_file}"
    font_data = font_file.read_bytes()

    raw_json = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    last_cs_meta = raw_json["charsets"][-1]
    unique_count = last_cs_meta["unique_characters"]
    filled_count = last_cs_meta.get("filled_glyphs", 0)

    assert unique_count + filled_count == 128
    assert filled_count == 82
    assert labels["GAME_FONT_GLYPH_OFFSET"] == unique_count
    assert labels["GAME_FONT_GLYPH_COUNT"] == filled_count

    last_cs_addr = labels[f"TITLE_CHARSET_{last_cs_meta['index']}"]
    free_slots_offset = unique_count * 8
    actual_filled_bytes = bytes(mem[last_cs_addr + free_slots_offset : last_cs_addr + 1024])
    expected_bytes = font_data[: filled_count * 8]

    assert actual_filled_bytes == expected_bytes


def test_title_pmg_subtitle_setup(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify that title_enter sets up PMG registers and renders WBREW on P1 and SOBIE on P2."""
    mpu, mem, labels = emu
    run_subroutine(mpu, labels["TITLE_ENTER"])

    # PMG configuration in GTIA and ANTIC (single-line PMG: SDMCTL=$3E)
    pmbase = labels["PMG_BASE"] >> 8
    assert mem[0xD407] == pmbase  # PMBASE ($D407)
    assert mem[0xD01D] == 0x03    # GRACTL ($D01D)
    assert mem[0x022F] == 0x3E    # SDMCTL ($022F)

    # Player horizontal positions and colors (P0, P1, P2, P3)
    assert mem[0xD000] == labels["TITLE_P0_X"]      # HPOSP0
    assert mem[0xD001] == labels["TITLE_P1_X"]      # HPOSP1
    assert mem[0xD002] == labels["TITLE_P2_X"]      # HPOSP2
    assert mem[0xD003] == labels["TITLE_P3_X"]      # HPOSP3
    assert mem[0x02C0] == labels["TITLE_P0_COLOR"]  # PCOLR0
    assert mem[0x02C1] == labels["TITLE_P1_COLOR"]  # PCOLR1
    assert mem[0x02C2] == labels["TITLE_P2_COLOR"]  # PCOLR2
    assert mem[0x02C3] == labels["TITLE_P3_COLOR"]  # PCOLR3

    # Players size: P0 and P1 are 2x width (1), P2 and P3 are 4x width (3)
    assert mem[0xD008] == labels["TITLE_P0_SIZE"]  # SIZEP0 (1 = 2x width)
    assert mem[0xD009] == labels["TITLE_P1_SIZE"]  # SIZEP1 (1 = 2x width)
    assert mem[0xD00A] == labels["TITLE_P2_SIZE"]  # SIZEP2 (3 = 4x width)
    assert mem[0xD00B] == labels["TITLE_P3_SIZE"]  # SIZEP3 (3 = 4x width)

    # Check rendered glyph bytes in PMG buffers:
    # Player 0 = "WBREW" (5 chars) at TITLE_P0_Y with TITLE_P0_MARGIN
    # Player 1 = "SOBIE" (5 chars) at TITLE_P1_Y with TITLE_P1_MARGIN
    # Player 2 = "WBREW" (5 chars) at TITLE_P2_Y with TITLE_P2_MARGIN
    # Player 3 = "SOBIE" (5 chars) at TITLE_P3_Y with TITLE_P3_MARGIN
    p0_buf = labels["PMG_P0"] + labels["TITLE_P0_Y"]
    p1_buf = labels["PMG_P1"] + labels["TITLE_P1_Y"]
    p2_buf = labels["PMG_P2"] + labels["TITLE_P2_Y"]
    p3_buf = labels["PMG_P3"] + labels["TITLE_P3_Y"]
    stride_p0 = 32 + labels["TITLE_P0_MARGIN"]
    stride_p1 = 32 + labels["TITLE_P1_MARGIN"]
    stride_p2 = 32 + labels["TITLE_P2_MARGIN"]
    stride_p3 = 32 + labels["TITLE_P3_MARGIN"]

    # Verify P0, P1, P2, P3 buffers contain non-zero bitmap patterns (5 chars * stride)
    total_span_p0 = 5 * stride_p0
    total_span_p1 = 5 * stride_p1
    total_span_p2 = 5 * stride_p2
    total_span_p3 = 5 * stride_p3
    assert any(mem[p0_buf + i] != 0 for i in range(total_span_p0))
    assert any(mem[p1_buf + i] != 0 for i in range(total_span_p1))
    assert any(mem[p2_buf + i] != 0 for i in range(total_span_p2))
    assert any(mem[p3_buf + i] != 0 for i in range(total_span_p3))

    # Verify first glyph on P0 matches 'W' normal, and P2 matches 'W' inverted
    font_w_addr = labels["TITLE_CHARSET_2"] + (101 * 8)
    font_w_bytes = bytes(mem[font_w_addr : font_w_addr + 8])
    expected_w_bytes = bytes(b for b in font_w_bytes for _ in range(4))
    expected_w_inv_bytes = bytes((b ^ 0xFF) for b in font_w_bytes for _ in range(4))
    actual_p0_w_bytes = bytes(mem[p0_buf : p0_buf + 32])
    actual_p2_w_bytes = bytes(mem[p2_buf : p2_buf + 32])
    assert actual_p0_w_bytes == expected_w_bytes
    assert actual_p2_w_bytes == expected_w_inv_bytes

    # Verify 1st glyph on P1 matches 'S' normal, and P3 matches 'S' inverted
    font_s_addr = labels["TITLE_CHARSET_2"] + (97 * 8)
    font_s_bytes = bytes(mem[font_s_addr : font_s_addr + 8])
    expected_s_bytes = bytes(b for b in font_s_bytes for _ in range(4))
    expected_s_inv_bytes = bytes((b ^ 0xFF) for b in font_s_bytes for _ in range(4))
    actual_p1_s_bytes = bytes(mem[p1_buf : p1_buf + 32])
    actual_p3_s_bytes = bytes(mem[p3_buf : p3_buf + 32])
    assert actual_p1_s_bytes == expected_s_bytes
    assert actual_p3_s_bytes == expected_s_inv_bytes

    # Verify 5th Player (4 Missiles) configuration in GTIA
    assert mem[0x026F] & 0x10 == 0x10  # GPRIOR bit 4 (5th player mode enabled)
    assert mem[0xD01B] & 0x10 == 0x10  # PRIOR bit 4
    assert mem[0x02C7] == labels["TITLE_P5_COLOR"]  # COLOR3 (5th player color)
    assert mem[0xD019] == labels["TITLE_P5_COLOR"]  # COLPF3 (5th player color)
    assert mem[0xD00C] == labels["TITLE_P5_SIZEM"]  # SIZEM (x1 width = $00)

    p5_row_x_addr = labels["P5_ROW_X"]
    base_x = labels["TITLE_P5_X"]
    row0_x = mem[p5_row_x_addr]
    assert mem[0xD004] == row0_x      # HPOSM0
    assert mem[0xD005] == row0_x + 2  # HPOSM1
    assert mem[0xD006] == row0_x + 4  # HPOSM2
    assert mem[0xD007] == row0_x + 6  # HPOSM3

    # Verify non-inverted text rendered into missile buffer (152 bytes = 19 * 8)
    missiles_buf = labels["PMG_MISSILES"]
    p5_y = labels["TITLE_P5_Y"]
    p5_data = labels["P5_TEXT_DATA"]
    p5_len = labels["P5_TEXT_LEN"]
    assert p5_len == 152
    assert mem[missiles_buf + p5_y - 1] == 0x00
    assert mem[missiles_buf + p5_y + p5_len] == 0x00
    for i in range(p5_len):
        assert mem[missiles_buf + p5_y + i] == mem[p5_data + i]

    # Verify sine-wave X table populated within [TITLE_P5_X - 20, TITLE_P5_X + 20] with per-row phase shift
    initial_row_xs = list(mem[p5_row_x_addr : p5_row_x_addr + 24])
    assert all(base_x - 20 <= x <= base_x + 20 for x in initial_row_xs)
    assert len(set(initial_row_xs)) > 1
    assert initial_row_xs[0] != initial_row_xs[1]

    # Verify TITLE_UPDATE advances wave phase and updates p5_row_x
    phase_before = mem[labels["ZP_P5_WAVE_PHASE"]]
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    run_subroutine(mpu, labels["TITLE_UPDATE"])
    phase_after = mem[labels["ZP_P5_WAVE_PHASE"]]
    assert phase_after == ((phase_before + labels["TITLE_P5_WAVE_SPEED"]) & 0xFF)
    updated_row_xs = list(mem[p5_row_x_addr : p5_row_x_addr + 24])
    assert all(base_x - 20 <= x <= base_x + 20 for x in updated_row_xs)
    assert updated_row_xs != initial_row_xs


def test_title_music_playback(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify that title screen initializes, advances, and stops title music correctly."""
    from scripts.compile_music import load_arrangement_config

    mpu, mem, labels = emu

    arrangement_path = ROOT_DIR / "music" / "title.arrangement.json"
    arrangement_raw = json.loads(arrangement_path.read_text(encoding="utf-8"))
    expected_audctl = int(arrangement_raw["arrangement"]["effective_audctl"])
    arr_cfg = load_arrangement_config(arrangement_path)
    assert arr_cfg.player_version == "v2"
    assert arr_cfg.channel_assignments == {
        int(ch): str(inst)
        for ch, inst in arrangement_raw["arrangement"]["channel_assignments"].items()
        if inst is not None
    }

    # 1. Run title_enter -> starts music playback
    run_subroutine(mpu, labels["TITLE_ENTER"])
    assert mem[labels["MUSIC_PLAYING"]] == 1
    assert mem[labels["AUDCTL_MODE"]] == expected_audctl
    assert mem[labels["AUDCTL_MODE"]] == mem[labels["SONG_DATA"] + 1]

    # 2. Run title_update across multiple frames -> music ticks advance and write to POKEY
    audc_addrs = [0xD201, 0xD203, 0xD205, 0xD207]
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    for _ in range(8):
        run_subroutine(mpu, labels["TITLE_UPDATE"])

    assert mem[labels["MUSIC_PLAYING"]] == 1
    # At least one channel should have non-zero volume/distortion written
    assert any(mem[addr] != 0 for addr in audc_addrs)

    # 3. Simulate FIRE press during title_update -> transitions to STATE_INTRO and silences POKEY
    mem[labels["ZP_FIRE_PRESSED"]] = 1
    run_subroutine(mpu, labels["TITLE_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_INTRO"]
    assert mem[labels["MUSIC_PLAYING"]] == 0
    # All POKEY audio channels silenced
    assert all(mem[addr] == 0 for addr in audc_addrs)


def test_gameover_antic2_centered_screen(emu: tuple[MPU, bytearray, dict[str, int]]) -> None:
    """Verify GAME OVER screen sets ANTIC Mode 2, intro font & colors, and centered text."""
    mpu, mem, labels = emu

    for enter_label in ("GAMEOVER_FAILURE_ENTER", "GAMEOVER_SUCCESS_ENTER"):
        # Pollute VRAM row and color/charset shadows to ensure enter resets them cleanly
        vram = labels["SCREEN_VRAM"]
        for i in range(40):
            mem[vram + i] = 0xFF
        mem[labels["COLOR1"]] = 0x00
        mem[labels["COLOR2"]] = 0x00
        mem[labels["COLOR4"]] = 0x00
        mem[labels["CHBAS"]] = 0xE0

        run_subroutine(mpu, labels[enter_label])

        # Colors match STATE_INTRO
        assert mem[labels["COLOR4"]] == labels["INTRO_COLBK"]
        assert mem[labels["COLBK"]] == labels["INTRO_COLBK"]
        assert mem[labels["COLOR2"]] == labels["INTRO_COLPF2"]
        assert mem[labels["COLPF2"]] == labels["INTRO_COLPF2"]
        assert mem[labels["COLOR1"]] == labels["INTRO_COLPF1"]
        assert mem[labels["COLPF1"]] == labels["INTRO_COLPF1"]

        # Font matches STATE_INTRO (title_charset_2)
        expected_chbase = (labels["TITLE_CHARSET_2"] >> 8) & 0xFF
        assert mem[labels["CHBAS"]] == expected_chbase
        assert mem[labels["CHBASE"]] == expected_chbase

        # Display List points to gameover_dlist (1KB-aligned, vertically centered ANTIC 2)
        dlist = labels["GAMEOVER_DLIST"]
        assert mem[labels["SDLSTL"]] == (dlist & 0xFF)
        assert mem[labels["SDLSTH"]] == ((dlist >> 8) & 0xFF)
        assert mem[labels["DLISTL"]] == (dlist & 0xFF)
        assert mem[labels["DLISTH"]] == ((dlist >> 8) & 0xFF)
        assert (dlist & 0xFC00) == ((dlist + labels["GAMEOVER_DLIST_LEN"] - 1) & 0xFC00)

        # Verify Display List opcodes: 14x DL_BLANK8, DL_BLANK4, DL_MODE_2|DL_LMS, SCREEN_VRAM, DL_JVB
        assert list(mem[dlist : dlist + 14]) == [labels["DL_BLANK8"]] * 14
        assert mem[dlist + 14] == labels["DL_BLANK4"]
        assert mem[dlist + 15] == (labels["DL_MODE_2"] | labels["DL_LMS"])
        assert mem[dlist + 16] == (labels["SCREEN_VRAM"] & 0xFF)
        assert mem[dlist + 17] == ((labels["SCREEN_VRAM"] >> 8) & 0xFF)
        assert mem[dlist + 18] == labels["DL_JVB"]
        assert mem[dlist + 19] == (dlist & 0xFF)
        assert mem[dlist + 20] == ((dlist >> 8) & 0xFF)

        # Normal playfield DMA, VBI only, PMG disabled
        assert mem[labels["SDMCTL"]] == 0x22
        assert mem[labels["DMACTL"]] == 0x22
        assert mem[labels["NMIEN"]] == 0x40
        assert mem[labels["GRACTL"]] == 0x00

        # Horizontally centered "GAME OVER" in 40-column ANTIC 2 row using title_charset_2 encoding
        space = labels["INTRO_SPACE_CODE"]
        expected_row = [space] * 40
        msg = "GAME OVER"
        start_col = (40 - len(msg)) // 2
        for idx, ch in enumerate(msg):
            expected_row[start_col + idx] = space + (ord(ch) - 32)
        assert list(mem[vram : vram + 40]) == expected_row


