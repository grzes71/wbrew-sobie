"""Headless py65 & Python-model parity tests for the STATE_GAME ANTIC Mode 2 status bar."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from py65.devices.mpu6502 import MPU

from room_editor.io.yaml_io import load_project
from room_editor.model.project import ROOM_HEIGHT

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"
ROOMS_YAML = ROOT_DIR / "rooms.yaml"
GAME_FONT = ROOT_DIR / "fonts" / "font.fnt"

# Hardware / OS addresses
GRACTL = 0xD01D
NMIEN = 0xD40E
VVBLKD = 0x0224
XITVBV = 0xE462

# Energy bar & status line model constants (mirrors engine/status.asm)
STATUS_LINE_COLS = 40
STATUS_ENERGY_CELLS = 20
ENERGY_UNITS_PER_CELL = 8
HERO_ENERGY_MAX = STATUS_ENERGY_CELLS * ENERGY_UNITS_PER_CELL  # 160
STATUS_AMMO_ICON_COL = 35
STATUS_AMMO_DIGITS_COL = 37
HERO_AMMO_MAX = 999

STATUS_CH_EMPTY = 0
STATUS_CH_DIGIT0 = 16
STATUS_CH_AMMO = 64
STATUS_CH_FULL = 128
ENERGY_CELL_CHAR = [0, 74, 75, 76, 77, 78, 79, 80, 128]


# ---------------------------------------------------------------------------
# Reference Python models
# ---------------------------------------------------------------------------


def model_energy_bar(energy: int) -> list[int]:
    """Reference model: map hero_energy (0..160) to 20 ANTIC internal screen codes."""
    clamped = max(0, min(HERO_ENERGY_MAX, energy))
    out: list[int] = []
    for i in range(STATUS_ENERGY_CELLS):
        r = max(0, min(ENERGY_UNITS_PER_CELL, clamped - ENERGY_UNITS_PER_CELL * i))
        out.append(ENERGY_CELL_CHAR[r])
    return out


def model_ammo_digits(ammo: int) -> list[int]:
    """Reference model: map ammo (0..999, clamped) to 3 zero-padded ANTIC screen codes."""
    clamped = max(0, min(HERO_AMMO_MAX, ammo))
    hundreds = clamped // 100
    tens = (clamped // 10) % 10
    ones = clamped % 10
    return [STATUS_CH_DIGIT0 + hundreds, STATUS_CH_DIGIT0 + tens, STATUS_CH_DIGIT0 + ones]


def model_status_line(energy: int, ammo: int) -> list[int]:
    """Reference model: full 40-column STATUS_LINE_VRAM buffer."""
    line = [STATUS_CH_EMPTY] * STATUS_LINE_COLS
    line[0:STATUS_ENERGY_CELLS] = model_energy_bar(energy)
    line[STATUS_AMMO_ICON_COL] = STATUS_CH_AMMO
    line[STATUS_AMMO_DIGITS_COL : STATUS_AMMO_DIGITS_COL + 3] = model_ammo_digits(ammo)
    return line


# ---------------------------------------------------------------------------
# py65 helpers
# ---------------------------------------------------------------------------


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
    """Load Atari DOS .xex segments into a 64 KB memory buffer."""
    data = xex_path.read_bytes()
    assert data[:2] == b"\xff\xff"
    idx = 2
    n = len(data)
    while idx < n:
        if idx + 2 <= n and data[idx : idx + 2] == b"\xff\xff":
            idx += 2
            if idx == n:
                break
        start = data[idx] | (data[idx + 1] << 8)
        end = data[idx + 2] | (data[idx + 3] << 8)
        idx += 4
        size = end - start + 1
        mem[start : end + 1] = data[idx : idx + size]
        idx += size


def run_subroutine(mpu: MPU, addr: int, max_steps: int = 200_000) -> int:
    """Execute a 6502 subroutine until it returns to a synthetic BRK trap."""
    trap_addr = 0x0500
    mpu.memory[trap_addr] = 0x00  # BRK
    ret_addr = trap_addr - 1
    mpu.sp = 0xFF
    mpu.memory[0x01FF] = (ret_addr >> 8) & 0xFF
    mpu.memory[0x01FE] = ret_addr & 0xFF
    mpu.sp = 0xFD
    mpu.pc = addr
    start_cycles = mpu.processorCycles
    for _ in range(max_steps):
        if mpu.pc == trap_addr:
            return mpu.processorCycles - start_cycles
        mpu.step()
    raise AssertionError(f"Subroutine ${addr:04X} did not return within {max_steps} steps")


@pytest.fixture()
def emu() -> tuple[MPU, bytearray, dict[str, int]]:
    """Fresh 6502 emulator loaded with funky_koval.xex."""
    mem = bytearray(65536)
    load_xex(XEX_PATH, mem)
    labels = parse_labels(LAB_PATH)
    mpu = MPU(memory=mem)
    mpu.reset()
    return mpu, mem, labels


# ---------------------------------------------------------------------------
# 1. Status font binary & memory layout tests
# ---------------------------------------------------------------------------


def test_status_font_alignment_and_binary_identity(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """status_font is 1 KB aligned and matches fonts/font.fnt byte-for-byte."""
    _mpu, mem, labels = emu
    font_addr = labels["STATUS_FONT"]
    assert (font_addr & 0x03FF) == 0, f"status_font (${font_addr:04X}) must be 1 KB aligned"
    raw_font = GAME_FONT.read_bytes()
    assert len(raw_font) == 1024
    assert bytes(mem[font_addr : font_addr + 1024]) == raw_font


# ---------------------------------------------------------------------------
# 2. Energy bar: status_init & 160-step + multi-step status_energy_dec parity
# ---------------------------------------------------------------------------


def test_status_init_and_full_160_step_energy_decrement(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify status_init and all 160 single-unit decrements plus zero saturation."""
    mpu, mem, labels = emu
    vram = labels["STATUS_LINE_VRAM"]
    energy_addr = labels["HERO_ENERGY"]
    ammo_lo = labels["HERO_AMMO_LO"]
    ammo_hi = labels["HERO_AMMO_HI"]

    # Fill VRAM with garbage first to confirm full initialization
    mem[vram : vram + STATUS_LINE_COLS] = b"\x55" * STATUS_LINE_COLS
    run_subroutine(mpu, labels["STATUS_INIT"])

    assert mem[energy_addr] == HERO_ENERGY_MAX
    assert mem[ammo_lo] == 0 and mem[ammo_hi] == 0
    assert list(mem[vram : vram + STATUS_LINE_COLS]) == model_status_line(HERO_ENERGY_MAX, 0)

    # Decrement by 1 all the way from 160 down to 0
    for expected_energy in range(HERO_ENERGY_MAX - 1, -1, -1):
        mpu.a = 1
        run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
        z_flag = (mpu.p & 0x02) != 0
        assert mem[energy_addr] == expected_energy
        assert mpu.a == expected_energy
        assert z_flag == (expected_energy == 0), (
            f"Z flag mismatch at energy={expected_energy}: Z={z_flag}"
        )
        assert list(mem[vram : vram + STATUS_LINE_COLS]) == model_status_line(expected_energy, 0), (
            f"Status line mismatch at energy={expected_energy}"
        )

    # Further decrements at 0 saturate cleanly with Z=1
    for extra_dmg in (1, 7, 255):
        mpu.a = extra_dmg
        run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
        assert mem[energy_addr] == 0
        assert mpu.a == 0
        assert (mpu.p & 0x02) != 0
        assert list(mem[vram : vram + STATUS_LINE_COLS]) == model_status_line(0, 0)


def test_status_energy_dec_multi_step_and_cell_boundaries(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify multi-step decrements across cell boundaries, 0-damage no-op, and huge damage clamp."""
    mpu, mem, labels = emu
    vram = labels["STATUS_LINE_VRAM"]
    energy_addr = labels["HERO_ENERGY"]

    run_subroutine(mpu, labels["STATUS_INIT"])
    expected = HERO_ENERGY_MAX
    for step in (0, 3, 5, 13, 60, 78, 1, 50):
        mpu.a = step
        run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
        expected = max(0, expected - step)
        assert mem[energy_addr] == expected
        assert mpu.a == expected
        assert ((mpu.p & 0x02) != 0) == (expected == 0)
        assert list(mem[vram : vram + STATUS_ENERGY_CELLS]) == model_energy_bar(expected)

    # Single massive hit (255) saturates from max directly to 0
    run_subroutine(mpu, labels["STATUS_INIT"])
    mpu.a = 255
    run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
    assert mem[energy_addr] == 0
    assert mpu.a == 0
    assert (mpu.p & 0x02) != 0
    assert list(mem[vram : vram + STATUS_ENERGY_CELLS]) == model_energy_bar(0)


# ---------------------------------------------------------------------------
# 3. Ammo rendering & arithmetic: status_ammo_set / status_ammo_add / status_draw_ammo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ammo_val", [0, 1, 7, 10, 42, 99, 100, 255, 256, 507, 999, 1000, 65535])
def test_status_ammo_set_and_draw_matches_model(
    emu: tuple[MPU, bytearray, dict[str, int]],
    ammo_val: int,
) -> None:
    """Verify 3-digit zero-padded rendering and 999 clamp against Python model."""
    mpu, mem, labels = emu
    vram = labels["STATUS_LINE_VRAM"]

    run_subroutine(mpu, labels["STATUS_INIT"])
    mpu.a = ammo_val & 0xFF
    mpu.x = (ammo_val >> 8) & 0xFF
    run_subroutine(mpu, labels["STATUS_AMMO_SET"])

    clamped = min(HERO_AMMO_MAX, ammo_val)
    stored = mem[labels["HERO_AMMO_LO"]] | (mem[labels["HERO_AMMO_HI"]] << 8)
    assert stored == clamped
    assert list(mem[vram : vram + STATUS_LINE_COLS]) == model_status_line(HERO_ENERGY_MAX, clamped)


def test_status_ammo_add_carry_and_saturation(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify status_ammo_add handles 8-bit carry into high byte and clamps at 999."""
    mpu, mem, labels = emu
    vram = labels["STATUS_LINE_VRAM"]

    run_subroutine(mpu, labels["STATUS_INIT"])
    expected = 0
    for delta in (7, 35, 214, 1, 250, 250, 250, 200):
        mpu.a = delta
        run_subroutine(mpu, labels["STATUS_AMMO_ADD"])
        expected = min(HERO_AMMO_MAX, expected + delta)
        stored = mem[labels["HERO_AMMO_LO"]] | (mem[labels["HERO_AMMO_HI"]] << 8)
        assert stored == expected
        assert list(mem[vram : vram + STATUS_LINE_COLS]) == model_status_line(HERO_ENERGY_MAX, expected)


# ---------------------------------------------------------------------------
# 4. Game integration: room_draw preservation, game_update zero-energy Game Over
# ---------------------------------------------------------------------------


def test_room_draw_preserves_status_line_and_state(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Rendering any room from rooms.yaml never clobbers STATUS_LINE_VRAM or status variables."""
    mpu, mem, labels = emu
    proj = load_project(ROOMS_YAML).project
    vram = labels["STATUS_LINE_VRAM"]

    run_subroutine(mpu, labels["STATUS_INIT"])
    mpu.a = 37
    run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])  # 160 -> 123
    mpu.a = 42
    mpu.x = 0
    run_subroutine(mpu, labels["STATUS_AMMO_SET"])
    snapshot = bytes(mem[vram : vram + STATUS_LINE_COLS])

    for room in proj.rooms:
        mpu.x = room.id
        run_subroutine(mpu, labels["ROOM_DRAW"])
        assert bytes(mem[vram : vram + STATUS_LINE_COLS]) == snapshot
        assert mem[labels["HERO_ENERGY"]] == 123
        assert (mem[labels["HERO_AMMO_LO"]] | (mem[labels["HERO_AMMO_HI"]] << 8)) == 42


def test_game_update_triggers_game_over_when_energy_reaches_zero(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """game_update enters STATE_GAME_OVER_FAILURE via game_leave when hero_energy == 0."""
    mpu, mem, labels = emu
    run_subroutine(mpu, labels["GAME_ENTER"])

    # Keep neutral input, no fire
    mem[labels["ZP_JOY_CURR"]] = 0x0F
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    mem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]
    assert mem[labels["HERO_ENERGY"]] == HERO_ENERGY_MAX

    # Deplete energy to 1 -> still in game
    mpu.a = HERO_ENERGY_MAX - 1
    run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
    run_subroutine(mpu, labels["GAME_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_NONE"]

    # Deplete final unit -> game_update must leave cleanly into STATE_GAME_OVER_FAILURE
    mpu.a = 1
    run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
    assert mem[labels["HERO_ENERGY"]] == 0
    run_subroutine(mpu, labels["GAME_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]
    assert mem[GRACTL] == 0
    assert mem[labels["ZP_ANIM_ACTIVE"]] == 0
    assert mem[NMIEN] == 0x40
    assert (mem[VVBLKD] | (mem[VVBLKD + 1] << 8)) == XITVBV


def test_room_dlist_status_and_dli_table_for_uniform_and_mixed_rooms(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify room_dlist layout and room_dli_style/count for both mixed rooms (from rooms.yaml) and uniform rooms."""
    mpu, mem, labels = emu
    proj = load_project(ROOMS_YAML).project
    raw_yaml = yaml.safe_load(ROOMS_YAML.read_text(encoding="utf-8"))
    dlist_addr = labels["ROOM_DLIST"]
    status_vram = labels["STATUS_LINE_VRAM"]
    screen_vram = labels["SCREEN_VRAM"]

    def _expected_row_styles(room_id: int) -> list[int]:
        room_doc = next(r for r in raw_yaml["rooms"] if int(r["id"]) == room_id)
        raw_rows = room_doc["row_groups"]
        if len(raw_rows) == 1:
            raw_rows = raw_rows * ROOM_HEIGHT
        out: list[int] = []
        for entry in raw_rows:
            if isinstance(entry, dict):
                gname = str(entry["group"])
                pname = str(entry["palette"])
            else:
                gname = str(entry)
                gdoc = next(g for g in raw_yaml["object_groups"] if g["name"] == gname)
                pname = str(gdoc["palettes"][0]["name"])
            key = f"STYLE_{re.sub(r'[^A-Z0-9]+', '_', gname.upper()).strip('_')}_{re.sub(r'[^A-Z0-9]+', '_', pname.upper()).strip('_')}"
            out.append(labels[key])
        return out

    # Check every room from rooms.yaml (includes mixed-style rooms)
    for room in proj.rooms:
        mpu.x = room.id
        run_subroutine(mpu, labels["ROOM_SETUP_DISPLAY"])

        expected_styles = _expected_row_styles(room.id)
        transitions = [
            expected_styles[r + 1]
            for r in range(ROOM_HEIGHT - 1)
            if expected_styles[r + 1] != expected_styles[r]
        ]

        assert list(mem[dlist_addr : dlist_addr + 3]) == [0x70, 0x70, 0x30]
        assert mem[dlist_addr + 3] == 0xC2  # DL_MODE_2 | DL_LMS | DL_DLI
        assert (mem[dlist_addr + 4] | (mem[dlist_addr + 5] << 8)) == status_vram
        assert (mem[dlist_addr + 6] & 0x7F) == 0x44  # DL_MODE_4 | DL_LMS
        assert (mem[dlist_addr + 7] | (mem[dlist_addr + 8] << 8)) == screen_vram
        assert mem[dlist_addr + 31] == 0x04  # Row 23 never has DLI
        assert mem[dlist_addr + 32] == 0x41  # DL_JVB
        assert (mem[dlist_addr + 33] | (mem[dlist_addr + 34] << 8)) == dlist_addr

        assert mem[labels["ROOM_DLI_STYLE"]] == expected_styles[0]
        assert mem[labels["ROOM_DLI_COUNT"]] == 1 + len(transitions)
        assert (
            list(mem[labels["ROOM_DLI_STYLE"] : labels["ROOM_DLI_STYLE"] + 1 + len(transitions)])
            == [expected_styles[0]] + transitions
        )

    # Also test a synthetic uniform-style room (room_dli_count == 1, DLI #0 only)
    first_id = proj.rooms[0].id
    mem[labels["ROOM_FLAGS_BASE"] + (first_id - 1)] = labels["ROOM_FLAG_UNIFORM_STYLE"]
    mem[labels["ROOM_ROWSTYLE_LO_BASE"] + (first_id - 1)] = 0
    mem[labels["ROOM_ROWSTYLE_HI_BASE"] + (first_id - 1)] = 0
    mpu.x = first_id
    run_subroutine(mpu, labels["ROOM_SETUP_DISPLAY"])
    assert mem[labels["ROOM_DLI_COUNT"]] == 1
    assert mem[labels["ROOM_DLI_STYLE"]] == 0
    assert mem[dlist_addr + 3] == 0xC2
    assert mem[dlist_addr + 6] == 0x44
    for r in range(1, ROOM_HEIGHT):
        assert mem[dlist_addr + 8 + r] == 0x04
