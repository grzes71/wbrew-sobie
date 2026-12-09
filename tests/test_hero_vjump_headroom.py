"""Tests for vertical jump headroom gating (engine/hero.asm: hero_check_vjump_headroom).

Covers:
1. Boundary clearances: 0..N-1 free rows above head denied; N and N+1 free rows allowed
   (N = HERO_VJUMP_HEADROOM_ROWS = HERO_JUMP_HEIGHT // 8, allowing <8-scanline ceiling bump).
2. Denied vertical jump: no state/Y/jump_dir/cooldown/sfx_jump_idx change, 0 PMG writes,
   0 POKEY writes (idle fast path).
3. Partial footprint overlap (2-col aligned & 3-col mid-cell): leftmost or rightmost
   footprint col blocked -> denied; adjacent outside col -> allowed.
4. Non-blockable / ladder cells above head do not deny vertical jump (HeroLadderModel).
5. Near top of screen (head_row 0..3): clear -> allowed & clamps at HERO_MIN_PMG_Y;
   blocked at row 0 when head_row == 2 -> denied.
6. Diagonal UP+LEFT / UP+RIGHT and ladder FIRE jump under low ceiling are untouched.
7. No buffering: holding UP while ceiling is removed does not jump; fresh press jumps.
8. Cooldown interaction: denied press never arms cooldown; allowed press arms it.
9. MADS compile-time guard rejects invalid HERO_VJUMP_HEADROOM_ROWS values.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from py65.memory import ObservableMemory

from test_hero import ROOT_DIR, _find_mads, _run_subroutine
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


# ---------------------------------------------------------------------------
# 1. Exact boundary & full range of clearances (0..N+1 free rows above head)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("free_rows", [0, 1, 2, 3, 4, 5])
def test_vjump_headroom_boundary_and_model_parity(free_rows: int) -> None:
    """Clearance < HERO_VJUMP_HEADROOM_ROWS denies vertical jump; >= allows jump (with ceiling bump if < HERO_JUMP_HEIGHT)."""
    mpu, mem, labels = _fresh_emu()
    headroom_rows = labels["HERO_JUMP_HEIGHT"] // 8
    assert labels["HERO_VJUMP_HEADROOM_ROWS"] == headroom_rows

    floor_row = 18
    start_y_cell = floor_row - 1  # feet on row 18 -> body rows 15..17 -> head_row = 15
    head_row = floor_row - 3
    ceil_row = head_row - 1 - free_rows  # free_rows empty rows between ceil_row and head_row
    assert ceil_row >= 0

    grid = _build_block_grid(floors=[(floor_row, 0, 39), (ceil_row, 8, 16)])
    om = ObservableMemory(subject=mem)
    mpu.memory = om
    _init_hero_on_grid(mpu, om, labels, grid, start_x_cell=12, start_y_cell=start_y_cell)
    model = HeroModel.from_emu(om, labels, grid, start_x_cell=12, start_y_cell=start_y_cell)

    pmg_writes: list[int] = []
    pokey_writes: list[int] = []
    pmg_p0 = labels["PMG_P0"]
    pmg_p1 = labels["PMG_P1"]
    om.subscribe_to_write(
        list(range(pmg_p0, pmg_p0 + 256))
        + list(range(pmg_p1, pmg_p1 + 256))
        + [labels["HPOSP0"], labels["HPOSP1"]],
        lambda addr, val: pmg_writes.append(addr),
    )
    om.subscribe_to_write(
        [labels["AUDF1"], labels["AUDC1"], labels["SFX_JUMP_IDX"]],
        lambda addr, val: pokey_writes.append(addr),
    )

    start_y = model.y
    _step_and_check(mpu, om, labels, model, JOY_UP)

    if free_rows < headroom_rows:
        assert model.state == labels["HERO_STATE_STANDING"]
        assert model.y == start_y
        assert model.jump_cooldown == 0
        assert om[labels["SFX_JUMP_IDX"]] == 0
        assert pmg_writes == [], "Denied vertical jump must perform 0 PMG writes (idle fast path)"
        assert pokey_writes == [], "Denied vertical jump must perform 0 jump SFX / POKEY writes"
    else:
        assert model.state == labels["HERO_STATE_JUMPING"]
        assert model.y < start_y
        assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]
        assert om[labels["SFX_JUMP_IDX"]] == 1
        # Jump completes cleanly (clamping flush under ceiling if free_rows*8 < HERO_JUMP_HEIGHT)
        min_y = model.y
        for _ in range(80):
            _step_and_check(mpu, om, labels, model, JOY_CENTRE)
            min_y = min(min_y, model.y)
            if model.state == labels["HERO_STATE_STANDING"]:
                break
        assert model.state == labels["HERO_STATE_STANDING"]
        assert min_y == start_y - min(labels["HERO_JUMP_HEIGHT"], free_rows * 8)


def test_vjump_48_scanline_corridor_3_free_rows_allowed_and_2_denied() -> None:
    """Regression: 48-scanline passage (3 free rows above 24-px hero) allows vertical jump with flush ceiling bump; 2 free rows denied."""
    floor_row = 18
    head_row = floor_row - 3  # 15 (body rows 15..17 = 24 scanlines)

    # Case A: 3 free rows above head (rows 12..14; ceiling at row 11 -> 6 rows = 48 scanlines floor-to-ceiling)
    ceil_row_3 = head_row - 1 - 3  # 11
    assert (floor_row - ceil_row_3 - 1) * 8 == 48
    mpu, mem, labels = _fresh_emu()
    grid_3 = _build_block_grid(floors=[(floor_row, 0, 39), (ceil_row_3, 0, 39)])
    _init_hero_on_grid(mpu, mem, labels, grid_3, start_x_cell=12, start_y_cell=floor_row - 1)
    model = HeroModel.from_emu(mem, labels, grid_3, start_x_cell=12, start_y_cell=floor_row - 1)
    mem[labels["HERO_ENERGY"]] = labels["HERO_ENERGY_MAX"]

    start_y = model.y
    expected_ceil_snap_y = (ceil_row_3 + 1) * 8 + labels["PLAYFIELD_TOP_PMG_Y"]
    assert expected_ceil_snap_y == start_y - 24

    _step_and_check(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]

    seen_falling = False
    min_y = model.y
    for _ in range(80):
        _step_and_check(mpu, mem, labels, model, JOY_CENTRE)
        min_y = min(min_y, model.y)
        if model.state == labels["HERO_STATE_FALLING"]:
            seen_falling = True
        if model.state == labels["HERO_STATE_STANDING"]:
            break

    assert seen_falling, "Hero must enter FALLING after bumping head on ceiling"
    assert min_y == expected_ceil_snap_y, f"Head must stop flush under ceiling ({expected_ceil_snap_y}), got {min_y}"
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.y == start_y
    assert mem[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"]

    # Case B: 2 free rows above head (rows 13..14; ceiling at row 12) -> denied with 0 PMG/POKEY writes and no cooldown
    ceil_row_2 = head_row - 1 - 2  # 12
    mpu2, mem2, labels2 = _fresh_emu()
    grid_2 = _build_block_grid(floors=[(floor_row, 0, 39), (ceil_row_2, 0, 39)])
    om2 = ObservableMemory(subject=mem2)
    mpu2.memory = om2
    _init_hero_on_grid(mpu2, om2, labels2, grid_2, start_x_cell=12, start_y_cell=floor_row - 1)
    model2 = HeroModel.from_emu(om2, labels2, grid_2, start_x_cell=12, start_y_cell=floor_row - 1)

    pmg_writes: list[int] = []
    pokey_writes: list[int] = []
    pmg_p0 = labels2["PMG_P0"]
    pmg_p1 = labels2["PMG_P1"]
    om2.subscribe_to_write(
        list(range(pmg_p0, pmg_p0 + 256))
        + list(range(pmg_p1, pmg_p1 + 256))
        + [labels2["HPOSP0"], labels2["HPOSP1"]],
        lambda addr, _val: pmg_writes.append(addr),
    )
    om2.subscribe_to_write(
        [labels2["AUDF1"], labels2["AUDC1"], labels2["SFX_JUMP_IDX"]],
        lambda addr, _val: pokey_writes.append(addr),
    )

    _step_and_check(mpu2, om2, labels2, model2, JOY_UP)
    assert model2.state == labels2["HERO_STATE_STANDING"]
    assert model2.y == start_y
    assert model2.jump_cooldown == 0
    assert om2[labels2["SFX_JUMP_IDX"]] == 0
    assert pmg_writes == []
    assert pokey_writes == []


# ---------------------------------------------------------------------------
# 2. Partial footprint overlap (2-col aligned and 3-col mid-cell)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("x_offset_cc", "block_col", "expect_allowed"),
    [
        # Aligned at col 12 (x=48, footprint cols 12..13):
        (0, 11, True),   # left of footprint
        (0, 12, False),  # leftmost footprint col
        (0, 13, False),  # rightmost footprint col
        (0, 14, True),   # right of footprint
        # Straddling 3 cols (x=50, footprint cols 12..14):
        (2, 11, True),   # left of footprint
        (2, 12, False),  # leftmost of 3 cols
        (2, 14, False),  # rightmost of 3 cols
        (2, 15, True),   # right of footprint
    ],
)
def test_vjump_headroom_partial_footprint_overlap(
    x_offset_cc: int, block_col: int, expect_allowed: bool
) -> None:
    """Single ceiling cell touching any footprint column (2-col or 3-col) denies vertical jump."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 18
    head_row = floor_row - 3
    # Put single blocking cell in the highest swept row (head_row - HERO_VJUMP_HEADROOM_ROWS)
    swept_top_row = head_row - labels["HERO_VJUMP_HEADROOM_ROWS"]

    grid = _build_block_grid(floors=[(floor_row, 0, 39)], cells=[(block_col, swept_top_row)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=12, start_y_cell=floor_row - 1)
    model = HeroModel.from_emu(mem, labels, grid, start_x_cell=12, start_y_cell=floor_row - 1)

    if x_offset_cc:
        mem[labels["ZP_HERO_X"]] = 12 * 4 + x_offset_cc
        model.x = 12 * 4 + x_offset_cc
        mem[labels["ZP_HERO_DIRTY"]] = 1
        _run_subroutine(mpu, labels["HERO_PMG_DRAW"])

    _step_and_check(mpu, mem, labels, model, JOY_UP)
    if expect_allowed:
        assert model.state == labels["HERO_STATE_JUMPING"]
    else:
        assert model.state == labels["HERO_STATE_STANDING"]
        assert mem[labels["HERO_JUMP_COOLDOWN"]] == 0


# ---------------------------------------------------------------------------
# 3. Non-blockable / ladder cells above head do NOT deny vertical jump
# ---------------------------------------------------------------------------


def test_vjump_headroom_ignores_ladders_above_head() -> None:
    """Non-blockable ladder cells strictly above the hero's head do not block vertical jump."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 18
    head_row = floor_row - 3  # 15; body rows 15..17
    bgrid = _build_block_grid(floors=[(floor_row, 0, 39)])
    # Ladder strictly above head (rows 11..14) -> hero_ladder_behind is False, headroom is clear!
    lgrid = _build_block_grid(cells=[(c, r) for r in range(head_row - 4, head_row) for c in (12, 13)])

    _init_ladder_hero(mpu, mem, labels, bgrid, lgrid, start_x_cell=12, start_y_cell=floor_row - 1)
    model = HeroLadderModel.from_emu(mem, labels, bgrid, lgrid, start_x_cell=12, start_y_cell=floor_row - 1)

    _ladder_step_and_check(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_JUMPING"]


# ---------------------------------------------------------------------------
# 4. Top-of-screen behaviour (clear -> allowed & clamps; blocked at row 0 -> denied)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("head_row", [0, 1, 2, 3])
def test_vjump_near_top_of_screen_allowed_when_clear_and_denied_if_row0_blocked(head_row: int) -> None:
    """Rows above row 0 never block; clear jump near top clamps at HERO_MIN_PMG_Y."""
    floor_row = head_row + 3
    start_y_cell = floor_row - 1

    # Clear sky above head -> allowed
    mpu, mem, labels = _fresh_emu()
    grid = _build_block_grid(floors=[(floor_row, 0, 39)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=12, start_y_cell=start_y_cell)
    model = HeroModel.from_emu(mem, labels, grid, start_x_cell=12, start_y_cell=start_y_cell)

    _step_and_check(mpu, mem, labels, model, JOY_UP)
    if head_row == 0:
        # Standing on row 3 at HERO_MIN_PMG_Y: zero-rise safety net keeps hero standing on row 3 (no fall-through)
        assert model.state == labels["HERO_STATE_STANDING"]
        assert model.y == labels["HERO_MIN_PMG_Y"]
        assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"] - 1
    else:
        assert model.state in (labels["HERO_STATE_JUMPING"], labels["HERO_STATE_FALLING"])
        assert model.y >= labels["HERO_MIN_PMG_Y"]
        assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]

    # If head_row > 0 and row 0 is blocked over footprint -> denied!
    if head_row > 0:
        mpu2, mem2, labels2 = _fresh_emu()
        grid2 = _build_block_grid(floors=[(floor_row, 0, 39)], cells=[(12, 0)])
        _init_hero_on_grid(mpu2, mem2, labels2, grid2, start_x_cell=12, start_y_cell=start_y_cell)
        model2 = HeroModel.from_emu(mem2, labels2, grid2, start_x_cell=12, start_y_cell=start_y_cell)

        _step_and_check(mpu2, mem2, labels2, model2, JOY_UP)
        assert model2.state == labels2["HERO_STATE_STANDING"]
        assert model2.jump_cooldown == 0


# ---------------------------------------------------------------------------
# 5. Diagonal jumps & ladder FIRE jump under low ceiling remain untouched
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("diag_joy", [JOY_UP_RIGHT, JOY_UP_LEFT])
def test_diagonal_jump_under_low_ceiling_still_launches(diag_joy: int) -> None:
    """UP+RIGHT / UP+LEFT with >=1 free row above head are NOT gated by 3-row vertical headroom."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 18
    ceil_row = 13  # 1 free row above head_row 15 (blocks 3-row vjump, allows partial-rise diagonal)
    grid = _build_block_grid(floors=[(floor_row, 0, 39), (ceil_row, 0, 39)])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=18, start_y_cell=floor_row - 1)
    model = HeroModel.from_emu(mem, labels, grid, start_x_cell=18, start_y_cell=floor_row - 1)

    _step_and_check(mpu, mem, labels, model, diag_joy)
    assert model.state in (labels["HERO_STATE_JUMPING"], labels["HERO_STATE_FALLING"])
    assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]


def test_ladder_fire_jump_under_low_ceiling_still_launches() -> None:
    """FIRE jump from a ladder with >=1 free row above head is NOT gated by 3-row vertical headroom."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 18
    ceil_row = 13  # 1 free row above head_row 15 (blocks 3-row vjump, allows partial-rise ladder jump)
    bgrid = _build_block_grid(floors=[(floor_row, 0, 39), (ceil_row, 0, 39)])
    lgrid = _build_block_grid(cells=[(c, r) for r in range(15, 19) for c in (18, 19)])
    _init_ladder_hero(mpu, mem, labels, bgrid, lgrid, start_x_cell=18, start_y_cell=floor_row - 1)
    model = HeroLadderModel.from_emu(mem, labels, bgrid, lgrid, start_x_cell=18, start_y_cell=floor_row - 1)

    _ladder_step_and_check(mpu, mem, labels, model, JOY_CENTRE, fire_pressed=1)
    assert model.state in (labels["HERO_STATE_JUMPING"], labels["HERO_STATE_FALLING"])
    assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]


# ---------------------------------------------------------------------------
# 6. No buffering & cooldown interaction
# ---------------------------------------------------------------------------


def test_vjump_headroom_no_buffering_and_cooldown_untouched() -> None:
    """Holding UP while ceiling disappears never buffers a jump; fresh press jumps & arms cooldown."""
    mpu, mem, labels = _fresh_emu()
    floor_row = 18
    ceil_row = 14
    grid_blocked = _build_block_grid(floors=[(floor_row, 0, 39), (ceil_row, 10, 16)])
    grid_clear = _build_block_grid(floors=[(floor_row, 0, 39)])

    _init_hero_on_grid(mpu, mem, labels, grid_blocked, start_x_cell=12, start_y_cell=floor_row - 1)
    model = HeroModel.from_emu(mem, labels, grid_blocked, start_x_cell=12, start_y_cell=floor_row - 1)

    # Fresh UP under low ceiling -> denied, cooldown remains 0, prev_up latches to 0
    _step_and_check(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_STANDING"]
    assert model.jump_cooldown == 0
    assert model.prev_up == 0

    # Remove ceiling while UP is still held -> MUST NOT jump (no buffering!)
    _poke_block_map(mem, labels["ROOM_BLOCK_MAP"], grid_clear)
    model.grid = grid_clear
    for _ in range(5):
        _step_and_check(mpu, mem, labels, model, JOY_UP)
        assert model.state == labels["HERO_STATE_STANDING"]
        assert model.jump_cooldown == 0

    # Release UP, then fresh UP -> jumps immediately and arms cooldown
    _step_and_check(mpu, mem, labels, model, JOY_CENTRE)
    assert model.prev_up != 0
    _step_and_check(mpu, mem, labels, model, JOY_UP)
    assert model.state == labels["HERO_STATE_JUMPING"]
    assert model.jump_cooldown == labels["HERO_JUMP_COOLDOWN_FRAMES"]


# ---------------------------------------------------------------------------
# 7. MADS assembly-time constant guard for HERO_VJUMP_HEADROOM_ROWS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_expr", ["0", "2", "25"])
def test_vjump_headroom_constant_guard_rejects_invalid_values(tmp_path: Path, bad_expr: str) -> None:
    """MADS assembly guards reject HERO_VJUMP_HEADROOM_ROWS < 1, > ROOM_HEIGHT, or *8+7 < HERO_JUMP_HEIGHT."""
    hero_src = (ROOT_DIR / "engine" / "hero.asm").read_text(encoding="utf-8")
    patched = re.sub(
        r"HERO_VJUMP_HEADROOM_ROWS\s*=\s*[^\r\n;]+",
        f"HERO_VJUMP_HEADROOM_ROWS = {bad_expr} ",
        hero_src,
        count=1,
    )
    assert patched != hero_src
    tmp_hero = tmp_path / "hero_bad_hr.asm"
    tmp_hero.write_text(patched, encoding="utf-8")

    harness = tmp_path / "guard_hr.asm"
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

    mads = _find_mads()
    assert mads is not None
    res = subprocess.run(
        [str(mads), str(harness), f"-o:{tmp_path / 'out.xex'}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert "HERO_VJUMP_HEADROOM_ROWS" in (res.stdout + res.stderr)
