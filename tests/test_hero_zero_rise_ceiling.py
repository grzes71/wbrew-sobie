"""Tests for zero-rise ceiling jump gate & floor fall-through safety net (engine/hero.asm).

Covers:
1. Exact reproduction: thin floor at row 15, lower floor at row 20, x_cc in 48..51,
   single ceiling cell at row 11 over each footprint column, UP+RIGHT & UP+LEFT:
   denied -> walks in held direction, zp_hero_y unchanged (133), no jump SFX/POKEY writes,
   hero_jump_cooldown stays 0.
2. Ceiling cell one column OUTSIDE the footprint -> jump launches normally.
3. Ceiling 2 rows above head (rise > 0) -> jump launches, snaps, lands on same row (y == start).
4. Ladder FIRE jump: aligned under ceiling -> denied (no jump, no shot, FIRE consumed, 0 PMG writes);
   unaligned mid-ladder under ceiling -> allowed (partial rise).
5. Safety net (@zero_rise_chk): forcing hero_update_jump with zero-rise ceiling hit or at
   HERO_MIN_PMG_Y while supported returns cleanly to STANDING (never falls through floor).
6. Exhaustive sweep: joy in {UP, UP+RIGHT, UP+LEFT}, x_cc in 48..51, single ceiling cell at
   rows (head_row-4..head_row-1) x cols 9..17 -> hero NEVER lands on a different row.
"""

from __future__ import annotations

import pytest
from py65.memory import ObservableMemory

from test_hero import _run_subroutine
from test_hero_ladder import (
    HeroLadderModel,
    _init_hero as _init_ladder_hero,
    _step_and_check as _ladder_step_and_check,
)
from test_hero_move import (
    JOY_CENTRE,
    JOY_UP,
    JOY_UP_LEFT,
    JOY_UP_RIGHT,
    HeroModel,
    _build_block_grid,
    _fresh_emu,
    _init_hero_on_grid,
    _poke_block_map,
    _step_and_check,
)


def _set_hero_x(mpu, mem, labels, model, x_cc: int) -> None:
    mem[labels["ZP_HERO_X"]] = x_cc
    model.x = x_cc
    mem[labels["ZP_HERO_DIRTY"]] = 1
    _run_subroutine(mpu, labels["HERO_PMG_DRAW"])


# ---------------------------------------------------------------------------
# 1. Exact reproduction: UP+RIGHT & UP+LEFT under ceiling at head_row - 1
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("joy_cmd", [JOY_UP_RIGHT, JOY_UP_LEFT])
@pytest.mark.parametrize("x_cc", [48, 49, 50, 51])
def test_zero_rise_diagonal_jump_denied_walks_instead_of_falling_through(
    joy_cmd: int, x_cc: int
) -> None:
    """UP+R/L with a ceiling cell over any footprint col at head_row-1 walks and keeps y unchanged."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 15
    lower_floor = 20
    head_row = floor_row - 3  # 12
    ceil_row = head_row - 1   # 11
    col_l = x_cc >> 2
    col_r = (x_cc + labels["HERO_COLLISION_WIDTH_CC"] - 1) >> 2

    for block_col in range(col_l, col_r + 1):
        mpu, mem, labels = _fresh_emu()
        grid = _build_block_grid(
            floors=[(floor_row, 0, 39), (lower_floor, 0, 39)],
            cells=[(block_col, ceil_row)],
        )
        om = ObservableMemory(subject=mem)
        mpu.memory = om
        _init_hero_on_grid(mpu, om, labels, grid, start_x_cell=12, start_y_cell=floor_row - 1)
        model = HeroModel.from_emu(om, labels, grid, start_x_cell=12, start_y_cell=floor_row - 1)
        _set_hero_x(mpu, om, labels, model, x_cc)

        start_y = model.y
        pokey_writes: list[int] = []
        om.subscribe_to_write(
            [labels["AUDF1"], labels["AUDC1"], labels["SFX_JUMP_IDX"]],
            lambda addr, val: pokey_writes.append(addr),
        )

        # Single frame of UP+RIGHT / UP+LEFT -> denied, converts to plain walk
        _step_and_check(mpu, om, labels, model, joy_cmd)
        assert model.state == labels["HERO_STATE_STANDING"]
        assert model.y == start_y
        assert model.jump_cooldown == 0
        assert om[labels["SFX_JUMP_IDX"]] == 0
        assert pokey_writes == []
        # Walked 1 cc in the held direction
        expected_x = x_cc + 1 if joy_cmd == JOY_UP_RIGHT else x_cc - 1
        assert model.x == expected_x


# ---------------------------------------------------------------------------
# 2. Ceiling one column OUTSIDE footprint -> launches normally
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("joy_cmd", [JOY_UP_RIGHT, JOY_UP_LEFT])
@pytest.mark.parametrize("x_cc", [48, 50])
def test_ceiling_one_col_outside_footprint_allows_diagonal_jump(joy_cmd: int, x_cc: int) -> None:
    """A ceiling cell strictly outside hero_footprint_cols does not block diagonal jump launch."""
    mpu_tmp, _, labels_tmp = _fresh_emu()
    col_l = x_cc >> 2
    col_r = (x_cc + labels_tmp["HERO_COLLISION_WIDTH_CC"] - 1) >> 2
    floor_row = 15
    ceil_row = floor_row - 4  # head_row - 1 = 11

    for outside_col in (col_l - 1, col_r + 1):
        mpu, mem, labels = _fresh_emu()
        grid = _build_block_grid(
            floors=[(floor_row, 0, 39), (20, 0, 39)],
            cells=[(outside_col, ceil_row)],
        )
        _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=12, start_y_cell=floor_row - 1)
        model = HeroModel.from_emu(mem, labels, grid, start_x_cell=12, start_y_cell=floor_row - 1)
        _set_hero_x(mpu, mem, labels, model, x_cc)

        _step_and_check(mpu, mem, labels, model, joy_cmd)
        assert model.state == labels["HERO_STATE_JUMPING"]
        assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]


# ---------------------------------------------------------------------------
# 3. Ceiling 2 rows above head (1 free row, rise > 0) -> launches, snaps, lands on same row
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("joy_cmd", [JOY_UP_RIGHT, JOY_UP_LEFT])
def test_ceiling_two_rows_above_head_launches_snaps_and_lands_on_same_row(joy_cmd: int) -> None:
    """With 1 free row above head (rise > 0), diagonal jump launches, snaps, and lands on start row."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 15
    ceil_row = floor_row - 5  # head_row=12, free row 11, ceiling at row 10
    grid = _build_block_grid(floors=[(floor_row, 0, 39), (20, 0, 39), (ceil_row, 0, 39)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=16, start_y_cell=floor_row - 1)
    model = HeroModel.from_emu(mem, labels, grid, start_x_cell=16, start_y_cell=floor_row - 1)
    start_y = model.y

    _step_and_check(mpu, mem, labels, model, joy_cmd)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.y < start_y
    assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]

    for _ in range(60):
        _step_and_check(mpu, mem, labels, model, JOY_CENTRE)
        if model.state == labels["HERO_STATE_STANDING"]:
            break
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.y == start_y


# ---------------------------------------------------------------------------
# 4. Ladder FIRE jump: aligned under ceiling denied; unaligned mid-ladder allowed
# ---------------------------------------------------------------------------


def test_ladder_fire_jump_aligned_denied_and_unaligned_allowed() -> None:
    """Aligned ladder FIRE under ceiling is denied (no jump/shot/PMG writes); unaligned still jumps."""
    floor_row = 18
    head_row = floor_row - 3  # 15
    ceil_row = head_row - 1   # 14

    # Case A: Standing atop a ladder rung (HERO_STATE_STANDING) with ammo > 0 and ceiling at head_row-1
    bgrid = _build_block_grid(floors=[(22, 0, 39), (ceil_row, 10, 16)])
    lgrid = _build_block_grid(cells=[(c, r) for r in range(floor_row, 22) for c in (12, 13)])
    mpu, mem, labels = _fresh_emu()
    om = ObservableMemory(subject=mem)
    mpu.memory = om
    _init_ladder_hero(mpu, om, labels, bgrid, lgrid, start_x_cell=12, start_y_cell=floor_row - 1, ammo=5)
    model = HeroLadderModel.from_emu(om, labels, bgrid, lgrid, start_x_cell=12, start_y_cell=floor_row - 1)
    start_y = model.y

    pmg_writes: list[int] = []
    om.subscribe_to_write(
        list(range(labels["PMG_P0"], labels["PMG_P0"] + 256))
        + list(range(labels["PMG_P1"], labels["PMG_P1"] + 256)),
        lambda addr, val: pmg_writes.append(addr),
    )

    _ladder_step_and_check(mpu, om, labels, model, JOY_CENTRE, fire_pressed=1)
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.y == start_y
    assert model.ammo == 5, "Denied ladder FIRE must NOT fall through to shooting"
    assert model.jump_cooldown == 0
    assert om[labels["SFX_JUMP_IDX"]] == 0
    assert om[labels["ZP_FIRE_PRESSED"]] == 0
    assert pmg_writes == []

    # Case B: ON_LADDER aligned to row boundary with ceiling directly above head_row - 1 -> denied
    lgrid2 = _build_block_grid(cells=[(c, r) for r in range(head_row, 22) for c in (12, 13)])
    _init_ladder_hero(mpu, om, labels, bgrid, lgrid2, start_x_cell=12, start_y_cell=floor_row - 1, ammo=5)
    _run_subroutine(mpu, labels["HERO_ENTER_LADDER"])
    _run_subroutine(mpu, labels["HERO_PMG_DRAW"])
    model2 = HeroLadderModel.from_emu(om, labels, bgrid, lgrid2, start_x_cell=12, start_y_cell=floor_row - 1)
    model2.enter_ladder()
    model2.dirty = 0
    pmg_writes.clear()

    _ladder_step_and_check(mpu, om, labels, model2, JOY_CENTRE, fire_pressed=1)
    assert model2.state == labels["HERO_STATE_ON_LADDER"]
    assert model2.y == start_y
    assert model2.jump_cooldown == 0
    assert om[labels["SFX_JUMP_IDX"]] == 0
    assert pmg_writes == []

    # Case C: ON_LADDER unaligned (+3 scanlines below boundary) -> partial rise allowed!
    om[labels["ZP_HERO_Y"]] = start_y + 3
    om[labels["ZP_HERO_DIRTY"]] = 1
    _run_subroutine(mpu, labels["HERO_PMG_DRAW"])
    model2.y = start_y + 3
    model2.dirty = 0

    _ladder_step_and_check(mpu, om, labels, model2, JOY_CENTRE, fire_pressed=1)
    assert model2.state in (labels["HERO_STATE_JUMPING"], labels["HERO_STATE_FALLING"])
    assert model2.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]


# ---------------------------------------------------------------------------
# 5. Safety net (@zero_rise_chk) when launch gate is bypassed
# ---------------------------------------------------------------------------


def test_safety_net_zero_rise_ceiling_and_top_row_never_fall_through() -> None:
    """Forcing hero_update_jump with zero-rise ceiling or at HERO_MIN_PMG_Y while supported stays STANDING."""
    # Case A: Forced ceiling directly above head while supported on row 15
    mpu, mem, labels = _fresh_emu()
    floor_row = 15
    ceil_row = floor_row - 4  # 11
    grid = _build_block_grid(floors=[(floor_row, 0, 39), (20, 0, 39), (ceil_row, 10, 16)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=12, start_y_cell=floor_row - 1)
    start_y = mem[labels["ZP_HERO_Y"]]

    # Bypass launch gate: force HERO_STATE_JUMPING with jump_idx=0 and run hero_update
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_JUMPING"]
    mem[labels["ZP_HERO_JUMP_IDX"]] = 0
    mem[labels["ZP_HERO_JUMP_DIR"]] = labels["HERO_FACING_RIGHT"]
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    _run_subroutine(mpu, labels["HERO_UPDATE"])

    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["ZP_HERO_Y"]] == start_y
    # Run 20 more frames: hero must NEVER fall through row 15
    for _ in range(20):
        mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
        _run_subroutine(mpu, labels["HERO_UPDATE"])
        assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
        assert mem[labels["ZP_HERO_Y"]] == start_y

    # Case B: Hero standing on row 3 (zp_hero_y == HERO_MIN_PMG_Y == 37) with floor at row 3 and row 10
    mpu2, mem2, labels2 = _fresh_emu()
    grid2 = _build_block_grid(floors=[(3, 0, 39), (10, 0, 39)])
    _init_hero_on_grid(mpu2, mem2, labels2, grid2, start_x_cell=12, start_y_cell=2)
    assert mem2[labels2["ZP_HERO_Y"]] == labels2["HERO_MIN_PMG_Y"]
    for _ in range(20):
        mem2[labels2["ZP_JOY_CURR"]] = JOY_UP_RIGHT
        _run_subroutine(mpu2, labels2["HERO_UPDATE"])
        assert mem2[labels2["ZP_HERO_Y"]] == labels2["HERO_MIN_PMG_Y"]


# ---------------------------------------------------------------------------
# 6. Exhaustive sweep: never falls to a different row for any ceiling cell
# ---------------------------------------------------------------------------


def test_sweep_ceiling_cells_never_causes_floor_fall_through() -> None:
    """Across UP/UP+R/UP+L, x_cc 48..51, and every ceiling cell in rows 8..11 x cols 9..17, y stays on start row."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 15
    lower_floor = 20
    head_row = floor_row - 3  # 12
    headroom = labels["HERO_VJUMP_HEADROOM_ROWS"]
    start_y = floor_row * 8 + labels["HERO_TOP_TO_PF_BOTTOM"]

    for ceil_row in range(head_row - headroom, head_row):
        for ceil_col in range(9, 18):
            grid = _build_block_grid(
                floors=[(floor_row, 0, 39), (lower_floor, 0, 39)],
                cells=[(ceil_col, ceil_row)],
            )
            _poke_block_map(mem, labels["ROOM_BLOCK_MAP"], grid)
            for x_cc in (48, 49, 50, 51):
                for joy in (JOY_UP, JOY_UP_RIGHT, JOY_UP_LEFT):
                    mem[labels["ZP_HERO_X"]] = x_cc
                    mem[labels["ZP_HERO_Y"]] = start_y
                    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_STANDING"]
                    mem[labels["ZP_HERO_FALL_IDX"]] = 0
                    mem[labels["ZP_HERO_JUMP_IDX"]] = 0
                    mem[labels["ZP_HERO_JUMP_DIR"]] = labels["HERO_JUMP_DIR_NONE"]
                    mem[labels["ZP_HERO_WALK_SUB"]] = 0
                    mem[labels["ZP_HERO_FELL_OUT"]] = 0
                    mem[labels["HERO_JUMP_COOLDOWN"]] = 0
                    mem[labels["HERO_PREV_UP"]] = labels["JOY_MASK_UP"]
                    mem[labels["HERO_ENERGY"]] = labels["HERO_ENERGY_MAX"]

                    # Press jump command for 1 frame, then release and let arc finish
                    mem[labels["ZP_JOY_CURR"]] = joy
                    mem[labels["ZP_FIRE_PRESSED"]] = 0
                    _run_subroutine(mpu, labels["HERO_UPDATE"])
                    for _ in range(50):
                        if mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
                            break
                        mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
                        _run_subroutine(mpu, labels["HERO_UPDATE"])
                    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"], (
                        f"Did not settle: ceil=({ceil_col},{ceil_row}), x={x_cc}, joy={joy:#x}"
                    )
                    assert mem[labels["ZP_HERO_Y"]] == start_y, (
                        f"Fell through floor! ceil=({ceil_col},{ceil_row}), x={x_cc}, joy={joy:#x}, "
                        f"y={mem[labels['ZP_HERO_Y']]} != {start_y}"
                    )
