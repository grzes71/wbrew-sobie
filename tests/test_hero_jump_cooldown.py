"""Comprehensive py65 tests for hero jump cooldown (1 s / 50 PAL frames)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from py65.devices.mpu6502 import MPU
from py65.memory import ObservableMemory

from tests.test_hero_ladder import (
    HeroLadderModel,
    _build_grid as _build_ladder_grid,
    _fresh_emu as _fresh_ladder_emu,
    _init_hero as _init_ladder_hero,
    _step_and_check as _step_ladder,
)
from tests.test_hero_move import (
    JOY_CENTRE,
    JOY_DOWN,
    JOY_LEFT,
    JOY_RIGHT,
    JOY_UP,
    JOY_UP_LEFT,
    JOY_UP_RIGHT,
    HeroModel,
    _build_block_grid,
    _fresh_emu as _fresh_move_emu,
    _init_hero_on_grid,
    _step_and_check as _step_move,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"
MADS_BIN = os.environ.get("MADS", "c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")

PORTA = 0xD300
TRIG0 = 0xD010
CONSOL = 0xD01F
AUDF1 = 0xD200
AUDC1 = 0xD201
AUDF4 = 0xD206
AUDC4 = 0xD207
POKEY_AUDIO_ADDRS = list(range(0xD200, 0xD209))


def _parse_labels(lab_path: Path) -> dict[str, int]:
    labels: dict[str, int] = {}
    pat = re.compile(r"^[0-9a-fA-F]{2}\t([0-9a-fA-F]{4})\t([A-Za-z0-9_.\@?]+)")
    for line in lab_path.read_text(encoding="utf-8").splitlines():
        m = pat.match(line.strip())
        if m:
            labels[m.group(2).upper()] = int(m.group(1), 16)
    return labels


def _load_xex(xex_path: Path, mem: bytearray) -> None:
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


def _run_subroutine(mpu: MPU, addr: int, max_steps: int = 300_000) -> int:
    mpu.sp = 0xFD
    mpu.stPushWord(0x0100 - 1)
    mpu.memory[0x0100] = 0x00
    mpu.pc = addr
    c0 = mpu.processorCycles
    steps = 0
    while mpu.pc != 0x0100 and steps < max_steps:
        mpu.step()
        steps += 1
    assert mpu.pc == 0x0100, f"Subroutine ${addr:04X} did not return within {max_steps} steps"
    return int(mpu.processorCycles - c0)


def _fresh_game_emu() -> tuple[MPU, ObservableMemory, dict[str, int], list[tuple[int, int]]]:
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    om = ObservableMemory(subject=raw_mem)
    mpu = MPU(memory=om)
    mpu.reset()

    om[PORTA] = JOY_CENTRE
    om[TRIG0] = 0x01
    om[CONSOL] = 0x07
    _run_subroutine(mpu, labels["INPUT_INIT"])
    om[labels["ZP_CURRENT_STATE"]] = labels["STATE_GAME"]
    _run_subroutine(mpu, labels["GAME_ENTER"])

    for _ in range(30):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
            break
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]

    pokey_writes: list[tuple[int, int]] = []
    om.subscribe_to_write(POKEY_AUDIO_ADDRS, lambda addr, val: pokey_writes.append((addr, val)))
    return mpu, om, labels, pokey_writes


def _step_game(
    mpu: MPU,
    om: ObservableMemory,
    labels: dict[str, int],
    *,
    joy: int = JOY_CENTRE,
    trig: int = 0x01,
) -> int:
    om[PORTA] = joy
    om[TRIG0] = trig
    om[CONSOL] = 0x07
    _run_subroutine(mpu, labels["INPUT_POLL"])
    return _run_subroutine(mpu, labels["GAME_UPDATE"])


def _set_cell_bit(mem: bytearray | ObservableMemory, base: int, col: int, row: int, val: int) -> None:
    addr = base + row * 5 + (col >> 3)
    bit = 0x80 >> (col & 7)
    if val:
        mem[addr] |= bit
    else:
        mem[addr] &= ~bit


def _clear_flat_floor(mem: bytearray | ObservableMemory, labels: dict[str, int], floor_row: int = 15) -> None:
    bmap = labels["ROOM_BLOCK_MAP"]
    lmap = labels["ROOM_LADDER_MAP"]
    for i in range(120):
        mem[bmap + i] = 0
        mem[lmap + i] = 0
    for c in range(40):
        _set_cell_bit(mem, bmap, c, floor_row, 1)


# ---------------------------------------------------------------------------
# 1. Walking Jump Cooldown (UP+RIGHT and UP+LEFT)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("jump_joy", "start_col", "expected_facing"),
    [
        (JOY_UP_RIGHT, 2, 0),
        (JOY_UP_LEFT, 36, 1),
    ],
)
def test_walking_jump_cooldown_both_directions_exact_frames(
    jump_joy: int, start_col: int, expected_facing: int
) -> None:
    """After landing, holding UP+dir walks for remaining cooldown frames (50 grounded total), then jumps."""
    mpu, mem, labels = _fresh_move_emu()
    cd_frames = labels["HERO_JUMP_COOLDOWN_FRAMES"]
    assert cd_frames == 50

    grid = _build_block_grid(floors=[(15, 0, 39)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=start_col, start_y_cell=14)
    model = HeroModel.from_emu(mem, labels, grid, start_col, 14)
    assert mem[labels["HERO_JUMP_COOLDOWN"]] == 0
    floor_y = model.y

    # Launch first jump
    mem[labels["SFX_JUMP_IDX"]] = 0
    _step_move(mpu, mem, labels, model, jump_joy)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.jump_cooldown == cd_frames
    assert mem[labels["SFX_JUMP_IDX"]] == 1

    # Complete jump + fall while holding UP+dir; cooldown stays frozen at cd_frames while airborne
    airborne_frames = 1
    while model.state != labels["HERO_STATE_STANDING"]:
        _step_move(mpu, mem, labels, model, jump_joy)
        if model.state in (labels["HERO_STATE_JUMPING"], labels["HERO_STATE_FALLING"]):
            assert model.jump_cooldown == cd_frames
            airborne_frames += 1

    # Landing frame is grounded frame #1 -> cooldown decremented to cd_frames - 1
    assert airborne_frames > 10
    assert model.y == floor_y
    assert model.jump_cooldown == cd_frames - 1

    # Hold UP+dir during remaining cooldown frames: hero walks normally, never jumps, no jump SFX
    walk_frames = 0
    x_at_land = model.x
    mem[labels["SFX_JUMP_IDX"]] = 0
    while model.jump_cooldown > 0:
        _step_move(mpu, mem, labels, model, jump_joy)
        walk_frames += 1
        assert model.state == labels["HERO_STATE_STANDING"]
        assert model.y == floor_y
        assert model.facing == expected_facing
        assert mem[labels["SFX_JUMP_IDX"]] == 0

    assert walk_frames == cd_frames - 1
    # Total grounded frames = 1 (landing) + (cd_frames - 1) (walking) == cd_frames (50)
    assert 1 + walk_frames == cd_frames
    assert model.x != x_at_land  # Hero actually walked during cooldown

    # First frame after cooldown expires: holding UP+dir launches the next jump automatically
    _step_move(mpu, mem, labels, model, jump_joy)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.y < floor_y
    assert model.jump_cooldown == cd_frames
    assert mem[labels["SFX_JUMP_IDX"]] == 1


# ---------------------------------------------------------------------------
# 2. Vertical Jump Cooldown, Idle Fast Path & Fresh-Press Latch
# ---------------------------------------------------------------------------


def test_vertical_jump_blocked_during_cooldown_no_buffer_and_idle_fast_path() -> None:
    """Fresh UP during cooldown is idle (0 PMG writes, 0 SFX, no buffering); holding UP across expiry does not jump."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    mem = ObservableMemory(subject=raw_mem)
    mpu = MPU(memory=mem)
    mpu.reset()
    cd_frames = labels["HERO_JUMP_COOLDOWN_FRAMES"]
    grid = _build_block_grid(floors=[(15, 0, 39)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=15, start_y_cell=14)
    model = HeroModel.from_emu(mem, labels, grid, 15, 14)
    floor_y = model.y

    # First vertical jump
    _step_move(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_JUMPING"]
    while model.state != labels["HERO_STATE_STANDING"]:
        _step_move(mpu, mem, labels, model, JOY_CENTRE)
    assert model.y == floor_y
    assert model.jump_cooldown == cd_frames - 1

    # Fresh UP press during cooldown -> ignored (idle), 0 PMG writes, sfx_jump_idx unchanged
    pmg_p0 = labels["PMG_P0"]
    pmg_p1 = labels["PMG_P1"]
    pmg_writes: list[int] = []
    mem.subscribe_to_write(
        list(range(pmg_p0, pmg_p0 + 256)) + list(range(pmg_p1, pmg_p1 + 256)),
        lambda addr, _val: pmg_writes.append(addr),
    )

    mem[labels["SFX_JUMP_IDX"]] = 0
    _step_move(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.y == floor_y
    assert pmg_writes == [], "Blocked vertical jump must preserve idle fast path (0 PMG writes)"
    assert mem[labels["SFX_JUMP_IDX"]] == 0

    # Hold UP continuously all the way past cooldown expiry -> must NOT jump (latch rule + no buffer)
    for _ in range(cd_frames + 3):
        _step_move(mpu, mem, labels, model, JOY_UP)
        assert model.state == labels["HERO_STATE_STANDING"]
        assert model.y == floor_y
        assert mem[labels["SFX_JUMP_IDX"]] == 0
    assert model.jump_cooldown == 0
    assert pmg_writes == []

    # Release UP for 1 frame, then fresh UP -> jumps immediately
    _step_move(mpu, mem, labels, model, JOY_CENTRE)
    assert model.state == labels["HERO_STATE_STANDING"]
    _step_move(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.y < floor_y
    assert model.jump_cooldown == cd_frames
    assert mem[labels["SFX_JUMP_IDX"]] == 1


# ---------------------------------------------------------------------------
# 3. Ladder FIRE Jump Cooldown (ON_LADDER and Top Rung)
# ---------------------------------------------------------------------------


def test_ladder_fire_jump_blocked_during_cooldown_and_allowed_after() -> None:
    """FIRE on ladder during cooldown is consumed, silent, no shot, climbing works; allowed once cooldown == 0."""
    mpu, mem, labels = _fresh_ladder_emu()
    cd_frames = labels["HERO_JUMP_COOLDOWN_FRAMES"]

    block_grid = _build_ladder_grid(rects=[(0, 39, 18, 18)])
    # Ladder shaft at cols 14..15, rows 8..17
    ladder_grid = _build_ladder_grid(rects=[(14, 15, 8, 17)])
    _init_ladder_hero(mpu, mem, labels, block_grid, ladder_grid, start_x_cell=14, start_y_cell=17, ammo=5)
    model = HeroLadderModel.from_emu(mem, labels, block_grid, ladder_grid, 14, 17)

    # Grab ladder (not a jump -> cooldown stays 0)
    _step_ladder(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_ON_LADDER"]
    assert model.jump_cooldown == 0

    # Climb a bit, then FIRE jump from ladder -> arms cooldown
    for _ in range(8):
        _step_ladder(mpu, mem, labels, model, JOY_UP)
    mem[labels["SFX_JUMP_IDX"]] = 0
    _step_ladder(mpu, mem, labels, model, JOY_CENTRE, fire_pressed=1)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.jump_cooldown == cd_frames
    assert mem[labels["SFX_JUMP_IDX"]] == 1
    assert model.ammo == 5

    # Grab ladder mid-jump (pure UP after launch frame) -> enters ON_LADDER, cooldown ticks down by 1
    _step_ladder(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_ON_LADDER"]
    assert model.jump_cooldown == cd_frames - 1

    # While cooldown > 0 on ladder: FIRE + UP is consumed, does NOT jump, does NOT shoot, AND still climbs UP!
    mem[labels["SFX_JUMP_IDX"]] = 0
    mem[labels["SFX_SHOT_IDX"]] = 0
    y_before = model.y
    _step_ladder(mpu, mem, labels, model, JOY_UP, fire_pressed=1)
    assert model.state == labels["HERO_STATE_ON_LADDER"]
    assert model.y < y_before, "Ladder climb UP must still work when FIRE is blocked by cooldown"
    assert model.ammo == 5, "Blocked ladder FIRE must not shoot or consume ammo"
    assert mem[labels["SFX_JUMP_IDX"]] == 0
    assert mem[labels["SFX_SHOT_IDX"]] == 0

    # Tick remaining cooldown on ladder
    while model.jump_cooldown > 0:
        _step_ladder(mpu, mem, labels, model, JOY_CENTRE)
        assert model.state == labels["HERO_STATE_ON_LADDER"]

    # Cooldown == 0 -> FIRE jumps from ladder immediately
    _step_ladder(mpu, mem, labels, model, JOY_LEFT, fire_pressed=1)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.facing == 1
    assert model.jump_cooldown == cd_frames
    assert mem[labels["SFX_JUMP_IDX"]] == 1
    assert model.ammo == 5


def test_top_rung_fire_during_cooldown_does_not_shoot_or_jump() -> None:
    """Standing on a ladder top rung during cooldown: FIRE is ignored (no jump AND no shot even with ammo > 0)."""
    mpu, mem, labels = _fresh_ladder_emu()
    block_grid = _build_ladder_grid(rects=[(0, 39, 18, 18)])
    ladder_grid = _build_ladder_grid(rects=[(14, 15, 12, 17)])
    # Stand on top rung (feet on row 12, body rows 9..11)
    _init_ladder_hero(mpu, mem, labels, block_grid, ladder_grid, start_x_cell=14, start_y_cell=11, ammo=5)
    model = HeroLadderModel.from_emu(mem, labels, block_grid, ladder_grid, 14, 11)
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.ladder_under_feet()

    # Arm cooldown explicitly (simulating just climbed up after a jump)
    mem[labels["HERO_JUMP_COOLDOWN"]] = 10
    model.jump_cooldown = 10
    mem[labels["SFX_JUMP_IDX"]] = 0
    mem[labels["SFX_SHOT_IDX"]] = 0

    _step_ladder(mpu, mem, labels, model, JOY_CENTRE, fire_pressed=1)
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.ammo == 5
    assert mem[labels["SFX_JUMP_IDX"]] == 0
    assert mem[labels["SFX_SHOT_IDX"]] == 0
    assert model.jump_cooldown == 9


# ---------------------------------------------------------------------------
# 4. Frozen Airborne, Ticks in SQUATTING/SHOOTING, Ledge Fall & Ceiling Hit
# ---------------------------------------------------------------------------


def test_cooldown_frozen_during_long_fall_and_ticks_in_squat_and_shoot() -> None:
    """A long fall does not eat cooldown; SQUATTING and SHOOTING decrement it every frame."""
    mpu, mem, labels = _fresh_move_emu()
    cd_frames = labels["HERO_JUMP_COOLDOWN_FRAMES"]

    # High ledge at row 6 (cols 5..12) and ground floor at row 22
    grid = _build_block_grid(floors=[(6, 5, 12), (22, 0, 39)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=10, start_y_cell=5, ammo=3)
    model = HeroModel.from_emu(mem, labels, grid, 10, 5)

    # Jump right off the high ledge -> long fall all the way to row 22
    _step_move(mpu, mem, labels, model, JOY_UP_RIGHT)
    assert model.state == labels["HERO_STATE_JUMPING"]
    fall_frames = 0
    while model.state != labels["HERO_STATE_STANDING"]:
        _step_move(mpu, mem, labels, model, JOY_CENTRE)
        if model.state == labels["HERO_STATE_FALLING"]:
            fall_frames += 1
            assert model.jump_cooldown == cd_frames, "Cooldown must remain frozen during entire fall"
    assert fall_frames >= 30, f"Expected long fall (>=30 frames), got {fall_frames}"
    assert model.jump_cooldown == cd_frames - 1

    # Squat for 10 frames -> cooldown decrements by 10
    cd_before_squat = model.jump_cooldown
    for _ in range(10):
        _step_move(mpu, mem, labels, model, JOY_DOWN)
        assert model.state == labels["HERO_STATE_SQUATTING"]
    assert model.jump_cooldown == cd_before_squat - 10

    # Release squat -> returns to STANDING (ticks 1)
    _step_move(mpu, mem, labels, model, JOY_CENTRE)
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.jump_cooldown == cd_before_squat - 11

    # Shoot -> ticks every frame of SHOOTING
    cd_before_shoot = model.jump_cooldown
    _step_move(mpu, mem, labels, model, JOY_CENTRE, fire_pressed=1)
    assert model.state == labels["HERO_STATE_SHOOTING"]
    shoot_frames = 1
    while model.state == labels["HERO_STATE_SHOOTING"]:
        _step_move(mpu, mem, labels, model, JOY_CENTRE)
        shoot_frames += 1
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.jump_cooldown == cd_before_shoot - shoot_frames


def test_ledge_fall_no_cooldown_and_ceiling_hit_arms_cooldown() -> None:
    """Walking off a ledge neither arms nor blocks; a jump ended by a ceiling hit arms full cooldown."""
    mpu, mem, labels = _fresh_move_emu()
    cd_frames = labels["HERO_JUMP_COOLDOWN_FRAMES"]

    # Ledge at row 10 (cols 0..11), floor at row 18, low ceiling at row 13 (cols 20..30)
    # Hero standing on row 18 has body rows 15..17, so ceiling at row 13 leaves 1 row of headroom.
    grid = _build_block_grid(floors=[(10, 0, 11), (18, 0, 39), (13, 20, 30)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=10, start_y_cell=9)
    model = HeroModel.from_emu(mem, labels, grid, 10, 9)

    # Walk off ledge without jumping
    while model.state == labels["HERO_STATE_STANDING"]:
        _step_move(mpu, mem, labels, model, JOY_RIGHT)
    assert model.state == labels["HERO_STATE_FALLING"]
    assert model.jump_cooldown == 0

    while model.state != labels["HERO_STATE_STANDING"]:
        _step_move(mpu, mem, labels, model, JOY_CENTRE)
        assert model.jump_cooldown == 0

    # Immediate jump allowed right after ledge fall (no cooldown)
    _step_move(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.jump_cooldown == cd_frames

    # Land, wait out cooldown, walk under low ceiling at cols 20..30
    while model.state != labels["HERO_STATE_STANDING"]:
        _step_move(mpu, mem, labels, model, JOY_CENTRE)
    while model.x < 22 * 4 or model.jump_cooldown > 0:
        _step_move(mpu, mem, labels, model, JOY_RIGHT if model.x < 22 * 4 else JOY_CENTRE)

    # Diagonal jump into low ceiling -> snaps to ceiling, enters FALLING, cooldown armed & frozen
    _step_move(mpu, mem, labels, model, JOY_UP_RIGHT)
    hit_fall = False
    while model.state != labels["HERO_STATE_STANDING"]:
        _step_move(mpu, mem, labels, model, JOY_CENTRE)
        if model.state == labels["HERO_STATE_FALLING"]:
            hit_fall = True
            assert model.jump_cooldown == cd_frames
    assert hit_fall
    assert model.jump_cooldown == cd_frames - 1


# ---------------------------------------------------------------------------
# 5. hero_init, Room Transitions & POKEY Silence on Blocked Requests
# ---------------------------------------------------------------------------


def test_hero_init_clears_cooldown_and_room_transitions_preserve_it() -> None:
    """hero_init clears cooldown; accepted room transition & mid-jump edge crossing preserve it."""
    mpu, om, lab, _writes = _fresh_game_emu()
    cd_addr = lab["HERO_JUMP_COOLDOWN"]
    cd_frames = lab["HERO_JUMP_COOLDOWN_FRAMES"]

    # 1. hero_init clears pre-existing cooldown
    saved_x = om[lab["ZP_HERO_X"]]
    saved_y = om[lab["ZP_HERO_Y"]]
    om[cd_addr] = 37
    mpu.x = 10
    mpu.y = 14
    _run_subroutine(mpu, lab["HERO_INIT"])
    assert om[cd_addr] == 0
    # Restore valid open-corridor hero position for room transition probe
    om[lab["ZP_HERO_X"]] = saved_x
    om[lab["ZP_HERO_Y"]] = saved_y
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])

    # 2. Accepted grounded room transition preserves cooldown
    cur_r = om[lab["CUR_ROOM_ID"]]
    target_r = om[lab["ROOM_RIGHT"] + cur_r]
    edge = lab["ROOM_EDGE_RIGHT"] if target_r != 0 else lab["ROOM_EDGE_LEFT"]
    if target_r == 0:
        target_r = om[lab["ROOM_LEFT"] + cur_r]
    assert target_r != 0

    om[cd_addr] = 29
    om[lab["ZP_ROOM_CHANGE_REQ"]] = edge
    _run_subroutine(mpu, lab["GAME_TRY_ROOM_TRANSITION"])
    assert om[lab["CUR_ROOM_ID"]] == target_r
    assert om[cd_addr] == 29

    # 3. Mid-jump room transition preserves cooldown and keeps it frozen while airborne
    om[lab["ZP_HERO_STATE"]] = lab["HERO_STATE_JUMPING"]
    om[lab["ZP_HERO_JUMP_IDX"]] = 2
    om[lab["ZP_HERO_JUMP_DIR"]] = 0
    om[cd_addr] = cd_frames
    back_edge = lab["ROOM_EDGE_LEFT"] if edge == lab["ROOM_EDGE_RIGHT"] else lab["ROOM_EDGE_RIGHT"]
    om[lab["ZP_ROOM_CHANGE_REQ"]] = back_edge
    _run_subroutine(mpu, lab["GAME_TRY_ROOM_TRANSITION"])
    assert om[lab["CUR_ROOM_ID"]] == cur_r
    assert om[cd_addr] == cd_frames
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_JUMPING"]

    # Step one airborne frame in the new room -> cooldown remains frozen at cd_frames
    _step_game(mpu, om, lab, joy=JOY_CENTRE)
    assert om[cd_addr] == cd_frames


def test_blocked_jump_requests_are_silent_on_pokey() -> None:
    """Blocked UP+RIGHT, fresh UP, and ladder FIRE produce zero sfx_jump_idx change and zero CH1 POKEY writes."""
    mpu, om, lab, writes = _fresh_game_emu()
    _clear_flat_floor(om, lab, floor_row=15)
    # Place hero at col 10, row 14 (standing on row 15)
    om[lab["ZP_HERO_X"]] = 40
    om[lab["ZP_HERO_Y"]] = lab["PLAYFIELD_TOP_PMG_Y"] + 15 * 8 - 24
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])
    om[lab["SFX_JUMP_IDX"]] = 0
    om[lab["SFX_STEP_IDX"]] = 0
    om[lab["SFX_SHOT_IDX"]] = 0
    om[lab["HERO_JUMP_COOLDOWN"]] = 20

    # 1. Blocked UP+RIGHT -> walks, no jump SFX, no CH1 writes
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_UP_RIGHT)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_STANDING"]
    assert om[lab["SFX_JUMP_IDX"]] == 0
    assert [w for w in writes if w[0] in (AUDF1, AUDC1)] == []

    # 2. Blocked fresh UP -> idle, zero POKEY writes at all
    _step_game(mpu, om, lab, joy=JOY_CENTRE)
    om[lab["SFX_STEP_IDX"]] = 0
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_UP)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_STANDING"]
    assert om[lab["SFX_JUMP_IDX"]] == 0
    assert writes == []

    # 3. Blocked FIRE on ladder -> stays on ladder, zero POKEY writes at all
    col = om[lab["ZP_HERO_X"]] >> 2
    for r in range(11, 15):
        _set_cell_bit(om, lab["ROOM_LADDER_MAP"], col, r, 1)
        _set_cell_bit(om, lab["ROOM_LADDER_MAP"], col + 1, r, 1)
    _step_game(mpu, om, lab, joy=JOY_UP)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_ON_LADDER"]
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_ON_LADDER"]
    assert om[lab["SFX_JUMP_IDX"]] == 0
    assert om[lab["SFX_SHOT_IDX"]] == 0
    assert writes == []


# ---------------------------------------------------------------------------
# 6. Assembly-Time Constant Guard Test
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_value", [0, 256])
def test_hero_jump_cooldown_constant_guard_rejects_out_of_range(
    tmp_path: Path, bad_value: int
) -> None:
    """MADS assembly guard must reject HERO_JUMP_COOLDOWN_FRAMES outside 1..255."""
    hero_src = (ROOT_DIR / "engine" / "hero.asm").read_text(encoding="utf-8")
    patched = re.sub(
        r"HERO_JUMP_COOLDOWN_FRAMES\s*=\s*\d+",
        f"HERO_JUMP_COOLDOWN_FRAMES = {bad_value}",
        hero_src,
        count=1,
    )
    assert patched != hero_src

    tmp_hero = tmp_path / "hero_bad.asm"
    tmp_hero.write_text(patched, encoding="utf-8")

    # Minimal wrapper that includes hero_bad.asm with main.asm's prerequisites
    harness = tmp_path / "guard_check.asm"
    harness.write_text(
        "\n".join(
            [
                f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'colors.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'zeropage.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'gen/rooms_defs.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'gen/hero_defs.asm').as_posix()}'",
                "hero_energy = $33E8",
                "hero_ammo_lo = $33E9",
                "hero_ammo_hi = $33EA",
                "hero_prev_up = $33F7",
                "sfx_shot_idx = $33F9",
                "sfx_step_idx = $33FB",
                "sfx_jump_idx = $33FC",
                "hero_hurt_timer = $33FD",
                "hero_hurt_phase = $33FE",
                "hero_jump_cooldown = $3464",
                "hero_fall_start_y = $3465",
                "cur_room_id = $3499",
                "PMG_BASE = $3800",
                "PMG_P0 = $3C00",
                "PMG_P1 = $3D00",
                "    org $6000",
                f"    icl '{(ROOT_DIR / 'gen/hero_sprites.asm').as_posix()}'",
                f"    icl '{tmp_hero.as_posix()}'",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    mads = shutil.which("mads") or MADS_BIN
    res = subprocess.run(
        [mads, str(harness), f"-o:{tmp_path / 'out.xex'}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert "HERO_JUMP_COOLDOWN_FRAMES" in (res.stdout + res.stderr)
