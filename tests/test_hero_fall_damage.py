"""Tests for hero fall damage (engine/hero.asm + engine/status.asm + scenes/game.asm).

Covers:
1. Drops of 0, 1, 2, 3, 4 cells (no damage) and 5, 6, 8, 12, 20 cells (exact formula,
   HeroModel parity, hero_energy + 3 status-bar digits + hero_hurt_timer).
2. Ordinary jumps (vertical, right, left): never damage; jump from ledge onto lower
   floor measures distance from the apex.
3. Ceiling-hit jump falling back: no damage; walking off a ledge: measured from ledge.
4. Mid-fall ladder grab: no damage; landing on a ladder rung from a high drop: damage
   applied (HeroLadderModel parity).
5. Lethal fall (low energy): Game Over triggers on the same frame sequence as hazard
   death, hero state sane.
6. Fall crossing a horizontal room edge keeps hero_fall_start_y via game_try_room_transition.
7. status_energy_dec is called exactly once per damaging landing and never for 0 damage.
8. 8-bit saturation to 255 when excess_cells * HERO_FALL_DMG_PER_CELL > 255.
9. MADS assembly constant guards (HERO_FALL_SAFE_SCANLINES <= HERO_JUMP_HEIGHT, > 255;
   HERO_FALL_DMG_PER_CELL < 1 or > 255).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from py65.devices.mpu6502 import MPU
from py65.memory import ObservableMemory

from test_hero import (
    ROOT_DIR,
    _find_mads,
    _load_xex,
    _parse_labels,
    _run_subroutine,
)
from test_hero_ladder import (
    HeroLadderModel,
    _init_hero as _init_ladder_hero,
    _step_and_check as _ladder_step_and_check,
)
from test_hero_move import (
    JOY_CENTRE,
    JOY_RIGHT,
    JOY_UP,
    JOY_UP_LEFT,
    JOY_UP_RIGHT,
    HeroModel,
    _build_block_grid,
    _fresh_emu,
    _init_hero_on_grid,
    _step_and_check,
)
from test_room_transitions import (
    _build_synthetic_multiroom_xex,
    _fresh_emu as _fresh_transition_emu,
)


def _read_energy_digits(mem: bytearray | ObservableMemory, labels: dict[str, int]) -> str:
    base = labels["STATUS_LINE_VRAM"] + labels["STATUS_ENERGY_DIGITS_COL"]
    d0 = labels["STATUS_CH_DIGIT0"]
    return "".join(chr(ord("0") + (mem[base + i] - d0)) for i in range(3))


def _expected_fall_damage(distance_scanlines: int, labels: dict[str, int]) -> int:
    safe = labels["HERO_FALL_SAFE_SCANLINES"]
    if distance_scanlines < safe:
        return 0
    excess_cells = (distance_scanlines - safe) >> 3
    if excess_cells <= 0:
        return 0
    return min(255, excess_cells * labels["HERO_FALL_DMG_PER_CELL"])


# ---------------------------------------------------------------------------
# 1. Drops of 0, 1, 2, 3, 4 cells (safe) and 5, 6, 8, 12, 20 cells (damaging)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("drop_cells", [0, 1, 2, 3, 4, 5, 6, 8, 12, 20])
def test_fall_damage_drops_match_formula_and_model(drop_cells: int) -> None:
    """Drops of 0..4 cells deal 0 damage; 5, 6, 8, 12, 20 cells match formula, model & HUD."""
    floor_row = 23
    start_y_cell = floor_row - 1 - drop_cells
    assert start_y_cell >= 2

    grid = _build_block_grid(floors=[(floor_row, 4, 19)])
    mpu, mem, labels = _fresh_emu()
    om = ObservableMemory(subject=mem)
    mpu.memory = om

    _run_subroutine(mpu, labels["STATUS_INIT"])
    _init_hero_on_grid(mpu, om, labels, grid, start_x_cell=10, start_y_cell=start_y_cell)
    model = HeroModel.from_emu(om, labels, grid, start_x_cell=10, start_y_cell=start_y_cell)

    energy_writes: list[int] = []
    digit_writes: list[int] = []
    energy_addr = labels["HERO_ENERGY"]
    digit_base = labels["STATUS_LINE_VRAM"] + labels["STATUS_ENERGY_DIGITS_COL"]
    om.subscribe_to_write([energy_addr], lambda addr, val: energy_writes.append(val))
    om.subscribe_to_write(
        [digit_base, digit_base + 1, digit_base + 2],
        lambda addr, val: digit_writes.append(val),
    )

    if drop_cells == 0:
        _step_and_check(mpu, om, labels, model, JOY_CENTRE)
        assert model.state == labels["HERO_STATE_STANDING"]
        assert om[energy_addr] == labels["HERO_ENERGY_MAX"]
        assert energy_writes == []
        assert digit_writes == []
        return

    assert model.state == labels["HERO_STATE_FALLING"]
    start_y_pmg = model.y
    landed = False
    for _ in range(100):
        _step_and_check(mpu, om, labels, model, JOY_CENTRE)
        if model.state == labels["HERO_STATE_STANDING"]:
            landed = True
            break
    assert landed, f"Hero did not land from {drop_cells}-cell drop"

    dist = model.y - start_y_pmg
    assert dist == drop_cells * 8
    expected_dmg = _expected_fall_damage(dist, labels)
    expected_energy = max(0, labels["HERO_ENERGY_MAX"] - expected_dmg)

    assert om[energy_addr] == expected_energy == model.energy
    assert _read_energy_digits(om, labels) == f"{expected_energy:03d}"

    if expected_dmg == 0:
        assert energy_writes == [], "status_energy_dec must NOT be called for zero damage"
        assert digit_writes == [], "status digits must NOT be rewritten for zero damage"
        assert om[labels["HERO_HURT_TIMER"]] == 0
    else:
        assert energy_writes == [expected_energy], "status_energy_dec must be called exactly once"
        assert len(digit_writes) == 3, "3 energy digits written once on damaging landing"
        assert om[labels["HERO_HURT_TIMER"]] == labels["HERO_HURT_TAIL_FRAMES"]


# ---------------------------------------------------------------------------
# 2. Ordinary jumps (vertical, right, left) and jump from ledge onto lower floor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("joy_cmd", [JOY_UP, JOY_UP_RIGHT, JOY_UP_LEFT])
def test_ordinary_jump_never_damages(joy_cmd: int) -> None:
    """Flat-ground jump in any direction never deals fall damage or calls status_energy_dec."""
    grid = _build_block_grid(floors=[(20, 0, 39)])
    mpu, mem, labels = _fresh_emu()
    om = ObservableMemory(subject=mem)
    mpu.memory = om

    _run_subroutine(mpu, labels["STATUS_INIT"])
    _init_hero_on_grid(mpu, om, labels, grid, start_x_cell=20, start_y_cell=19)
    model = HeroModel.from_emu(om, labels, grid, start_x_cell=20, start_y_cell=19)

    energy_writes: list[int] = []
    om.subscribe_to_write([labels["HERO_ENERGY"]], lambda addr, val: energy_writes.append(val))

    _step_and_check(mpu, om, labels, model, joy_cmd)
    assert model.state == labels["HERO_STATE_JUMPING"]

    for _ in range(80):
        _step_and_check(mpu, om, labels, model, JOY_CENTRE)
        if model.state == labels["HERO_STATE_STANDING"]:
            break
    assert model.state == labels["HERO_STATE_STANDING"]
    assert om[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"]
    assert energy_writes == []
    assert om[labels["HERO_HURT_TIMER"]] == 0


def test_jump_from_ledge_to_lower_floor_measures_from_apex() -> None:
    """Jumping off a ledge measures fall distance from the jump apex (27 scanlines above ledge)."""
    # Ledge at row 12 (cols 4..10), lower floor at row 18 (cols 11..35) -> 6 cells lower
    # Apex is 27 scanlines above ledge -> total fall distance = 27 + 6*8 = 75 scanlines
    # excess = 75 - 32 = 43 -> 43 >> 3 = 5 cells -> 25 damage.
    grid = _build_block_grid(floors=[(12, 4, 10), (18, 11, 35)])
    mpu, mem, labels = _fresh_emu()

    _run_subroutine(mpu, labels["STATUS_INIT"])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=9, start_y_cell=11)
    model = HeroModel.from_emu(mem, labels, grid, start_x_cell=9, start_y_cell=11)
    launch_y = model.y

    _step_and_check(mpu, mem, labels, model, JOY_UP_RIGHT)
    assert model.state == labels["HERO_STATE_JUMPING"]

    apex_y = launch_y
    for _ in range(80):
        _step_and_check(mpu, mem, labels, model, JOY_CENTRE)
        if model.y < apex_y:
            apex_y = model.y
        if model.state == labels["HERO_STATE_STANDING"]:
            break

    assert model.state == labels["HERO_STATE_STANDING"]
    assert apex_y == launch_y - labels["HERO_JUMP_HEIGHT"]
    assert mem[labels["HERO_FALL_START_Y"]] == apex_y
    expected_dist = model.y - apex_y
    assert expected_dist == labels["HERO_JUMP_HEIGHT"] + 6 * 8
    expected_dmg = _expected_fall_damage(expected_dist, labels)
    assert expected_dmg == 25
    assert mem[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"] - expected_dmg
    assert _read_energy_digits(mem, labels) == f"{labels['HERO_ENERGY_MAX'] - expected_dmg:03d}"


# ---------------------------------------------------------------------------
# 3. Ceiling-hit jump & walking off a ledge
# ---------------------------------------------------------------------------


def test_ceiling_hit_jump_no_damage() -> None:
    """Jump hitting a ceiling immediately snaps and falls back to floor with 0 damage."""
    grid = _build_block_grid(floors=[(20, 4, 23), (15, 4, 23)])
    mpu, mem, labels = _fresh_emu()
    om = ObservableMemory(subject=mem)
    mpu.memory = om

    _run_subroutine(mpu, labels["STATUS_INIT"])
    _init_hero_on_grid(mpu, om, labels, grid, start_x_cell=12, start_y_cell=19)
    model = HeroModel.from_emu(om, labels, grid, start_x_cell=12, start_y_cell=19)

    energy_writes: list[int] = []
    om.subscribe_to_write([labels["HERO_ENERGY"]], lambda addr, val: energy_writes.append(val))

    _step_and_check(mpu, om, labels, model, JOY_UP_RIGHT)
    hit_fall = False
    for _ in range(60):
        _step_and_check(mpu, om, labels, model, JOY_CENTRE)
        if model.state == labels["HERO_STATE_FALLING"]:
            hit_fall = True
        elif hit_fall and model.state == labels["HERO_STATE_STANDING"]:
            break

    assert hit_fall
    assert model.state == labels["HERO_STATE_STANDING"]
    assert om[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"]
    assert energy_writes == []


def test_walk_off_ledge_measured_from_ledge_height() -> None:
    """Walking off a 6-cell ledge records start Y at ledge height and deals 10 damage."""
    grid = _build_block_grid(floors=[(12, 4, 10), (18, 4, 25)])
    mpu, mem, labels = _fresh_emu()

    _run_subroutine(mpu, labels["STATUS_INIT"])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=9, start_y_cell=11)
    model = HeroModel.from_emu(mem, labels, grid, start_x_cell=9, start_y_cell=11)
    ledge_y = model.y

    for _ in range(40):
        _step_and_check(mpu, mem, labels, model, JOY_RIGHT)
        if model.state == labels["HERO_STATE_FALLING"]:
            break
    assert model.state == labels["HERO_STATE_FALLING"]

    for _ in range(80):
        _step_and_check(mpu, mem, labels, model, JOY_CENTRE)
        if model.state == labels["HERO_STATE_STANDING"]:
            break

    assert model.state == labels["HERO_STATE_STANDING"]
    assert mem[labels["HERO_FALL_START_Y"]] == ledge_y
    expected_dmg = _expected_fall_damage(6 * 8, labels)
    assert expected_dmg == 10
    assert mem[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"] - expected_dmg


# ---------------------------------------------------------------------------
# 4. Mid-fall ladder grab (no damage) & landing on ladder rung (damage)
# ---------------------------------------------------------------------------


def test_mid_fall_ladder_grab_no_damage_and_high_landing_on_rung_damages() -> None:
    """Mid-fall ladder grab causes no damage; landing on a ladder rung from 8 cells deals damage."""
    # Ledge at row 10 (cols 4..9), ladder at cols 11..13 rows 4..22, floor at row 23.
    bgrid = _build_block_grid(floors=[(10, 4, 9), (23, 0, 39)])
    lgrid = _build_block_grid(cells=[(c, r) for r in range(4, 23) for c in (11, 12, 13)])
    mpu, mem, labels = _fresh_emu()
    om = ObservableMemory(subject=mem)
    mpu.memory = om

    _run_subroutine(mpu, labels["STATUS_INIT"])

    # Case A: jump right off ledge at row 10 into ladder column 10..11, hold UP mid-fall to grab
    _init_ladder_hero(mpu, om, labels, bgrid, lgrid, start_x_cell=8, start_y_cell=9)
    model = HeroLadderModel.from_emu(om, labels, bgrid, lgrid, start_x_cell=8, start_y_cell=9)
    assert model.state == labels["HERO_STATE_STANDING"]

    energy_writes: list[int] = []
    om.subscribe_to_write([labels["HERO_ENERGY"]], lambda addr, val: energy_writes.append(val))

    _ladder_step_and_check(mpu, om, labels, model, JOY_UP_RIGHT)
    assert model.state == labels["HERO_STATE_JUMPING"]

    entered_fall = False
    grabbed = False
    for _ in range(60):
        joy = JOY_UP if entered_fall else JOY_CENTRE
        _ladder_step_and_check(mpu, om, labels, model, joy)
        if model.state == labels["HERO_STATE_FALLING"]:
            entered_fall = True
        elif entered_fall and model.state == labels["HERO_STATE_ON_LADDER"]:
            grabbed = True
            break
    assert entered_fall, "Hero should have entered FALLING before grabbing"
    assert grabbed, "Hero should have grabbed ladder mid-fall"
    assert om[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"]
    assert energy_writes == []

    # Case B: fall from start_y_cell=6 (8 cells above ladder top at row 15) with JOY_CENTRE
    bgrid2 = _build_block_grid(floors=[(23, 0, 39)])
    lgrid2 = _build_block_grid(cells=[(c, r) for r in range(15, 23) for c in (10, 11)])
    _init_ladder_hero(mpu, om, labels, bgrid2, lgrid2, start_x_cell=10, start_y_cell=6)
    model2 = HeroLadderModel.from_emu(om, labels, bgrid2, lgrid2, start_x_cell=10, start_y_cell=6)
    assert model2.state == labels["HERO_STATE_FALLING"]

    for _ in range(80):
        _ladder_step_and_check(mpu, om, labels, model2, JOY_CENTRE)
        if model2.state == labels["HERO_STATE_STANDING"]:
            break
    assert model2.state == labels["HERO_STATE_STANDING"]
    expected_dmg = _expected_fall_damage(8 * 8, labels)
    assert expected_dmg == 20
    assert om[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"] - expected_dmg
    assert energy_writes == [labels["HERO_ENERGY_MAX"] - expected_dmg]


# ---------------------------------------------------------------------------
# 5. Lethal fall triggers Game Over via game_update
# ---------------------------------------------------------------------------


def test_lethal_fall_triggers_game_over(tmp_path: Path) -> None:
    """Fall whose damage reduces hero_energy to 0 triggers STATE_GAME_OVER_FAILURE on landing frame."""
    xex, lab = _build_synthetic_multiroom_xex(tmp_path)
    mpu, mem, labels = _fresh_transition_emu(xex, lab)

    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    mem[labels["ZP_NEXT_STATE"]] = 0xFF
    _run_subroutine(mpu, labels["GAME_ENTER"])
    _run_subroutine(mpu, labels["GAME_UPDATE"])

    y_floor = 15 * 8 + labels["HERO_TOP_TO_PF_BOTTOM"]
    mem[labels["ZP_HERO_X"]] = 20 * 4
    mem[labels["ZP_HERO_Y"]] = y_floor - 64
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_FALLING"]
    mem[labels["ZP_HERO_FALL_IDX"]] = 0
    mem[labels["ZP_HERO_JUMP_DIR"]] = labels["HERO_JUMP_DIR_NONE"]
    mem[labels["HERO_ENERGY"]] = 10
    mem[labels["ZP_NEXT_STATE"]] = 0xFF

    died = False
    for _ in range(60):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]:
            died = True
            break

    assert died, "Lethal fall must trigger STATE_GAME_OVER_FAILURE"
    assert mem[labels["HERO_ENERGY"]] == 0
    assert _read_energy_digits(mem, labels) == "000"
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["ZP_HERO_Y"]] == y_floor


# ---------------------------------------------------------------------------
# 6. Fall crossing a horizontal room edge keeps hero_fall_start_y
# ---------------------------------------------------------------------------


def test_fall_crossing_horizontal_room_edge_keeps_start_y(tmp_path: Path) -> None:
    """A fall that crosses from Room 3 into Room 2 preserves hero_fall_start_y and damages on landing."""
    xex, lab = _build_synthetic_multiroom_xex(tmp_path)
    mpu, mem, labels = _fresh_transition_emu(xex, lab)

    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    mem[labels["ZP_NEXT_STATE"]] = 0xFF
    _run_subroutine(mpu, labels["GAME_ENTER"])

    mpu.x = 3
    _run_subroutine(mpu, labels["ROOM_DRAW"])
    mpu.x = 3
    _run_subroutine(mpu, labels["ROOM_SETUP_DISPLAY"])

    y_floor = 15 * 8 + labels["HERO_TOP_TO_PF_BOTTOM"]  # 133 (Room 2 floor at row 15)
    start_y = y_floor - 8 * 8  # 8 cells above floor -> 20 damage when landing in Room 2
    mem[labels["ZP_HERO_X"]] = labels["HERO_MAX_X_CC"] - 2
    mem[labels["ZP_HERO_Y"]] = start_y
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_FALLING"]
    mem[labels["ZP_HERO_FALL_IDX"]] = 0
    mem[labels["ZP_HERO_JUMP_DIR"]] = labels["HERO_FACING_RIGHT"]
    mem[labels["ZP_HERO_ANIM_SET"]] = labels["HERO_FALL"]
    mem[labels["HERO_ENERGY"]] = labels["HERO_ENERGY_MAX"]

    crossed = False
    landed = False
    for _ in range(80):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if not crossed and mem[labels["CUR_ROOM_ID"]] == 2:
            crossed = True
            assert mem[labels["HERO_FALL_START_Y"]] == start_y, (
                "hero_fall_start_y must be preserved across horizontal room transition"
            )
            assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_FALLING"]
        if crossed and mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
            landed = True
            break

    assert crossed, "Hero did not cross horizontal room edge while falling"
    assert landed, "Hero did not land in Room 2"
    expected_dmg = _expected_fall_damage(8 * 8, labels)
    assert expected_dmg == 20
    assert mem[labels["HERO_FALL_START_Y"]] == start_y
    assert mem[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"] - expected_dmg


# ---------------------------------------------------------------------------
# 7. Constant guards & 8-bit damage saturation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("const_name", "bad_value"),
    [
        ("HERO_FALL_SAFE_SCANLINES", 0),
        ("HERO_FALL_SAFE_SCANLINES", 27),  # == HERO_JUMP_HEIGHT (must be strictly greater)
        ("HERO_FALL_SAFE_SCANLINES", 256),
        ("HERO_FALL_DMG_PER_CELL", 0),
        ("HERO_FALL_DMG_PER_CELL", 256),
    ],
)
def test_fall_damage_constant_guards_reject_invalid_values(
    tmp_path: Path, const_name: str, bad_value: int
) -> None:
    """MADS assembly guards reject out-of-range HERO_FALL_SAFE_SCANLINES and HERO_FALL_DMG_PER_CELL."""
    hero_src = (ROOT_DIR / "engine" / "hero.asm").read_text(encoding="utf-8")
    patched = re.sub(
        rf"{const_name}\s*=\s*\d+",
        f"{const_name} = {bad_value}",
        hero_src,
        count=1,
    )
    assert patched != hero_src

    tmp_hero = tmp_path / "hero_bad.asm"
    tmp_hero.write_text(patched, encoding="utf-8")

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

    mads = _find_mads()
    assert mads is not None
    res = subprocess.run(
        [str(mads), str(harness), f"-o:{tmp_path / 'out.xex'}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert const_name in (res.stdout + res.stderr)


def test_fall_damage_saturates_at_255_without_wraparound(tmp_path: Path) -> None:
    """With HERO_FALL_DMG_PER_CELL=50 and 10-cell fall (excess=6 -> 300), damage saturates to 255."""
    hero_src = (ROOT_DIR / "engine" / "hero.asm").read_text(encoding="utf-8")
    patched = re.sub(
        r"HERO_FALL_DMG_PER_CELL\s*=\s*\d+",
        "HERO_FALL_DMG_PER_CELL = 50",
        hero_src,
        count=1,
    )
    assert patched != hero_src
    tmp_hero = tmp_path / "hero_sat.asm"
    tmp_hero.write_text(patched, encoding="utf-8")

    gen_dir = ROOT_DIR / "gen"
    harness = tmp_path / "sat_harness.asm"
    harness.write_text(
        "\n".join(
            [
                f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'colors.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'zeropage.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms_defs.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_defs.asm').as_posix()}'",
                "SCREEN_VRAM = $3000",
                "STATUS_LINE_VRAM = $33C0",
                "hero_energy = $33E8",
                "hero_ammo_lo = $33E9",
                "hero_ammo_hi = $33EA",
                "status_tmp = $33EB",
                "status_tmp2 = $33EC",
                "room_cur_pick_idx = $33EE",
                "hero_prev_up = $33F7",
                "sfx_shot_idx = $33F9",
                "sfx_pickup_idx = $33FA",
                "sfx_step_idx = $33FB",
                "sfx_jump_idx = $33FC",
                "hero_hurt_timer = $33FD",
                "hero_hurt_phase = $33FE",
                "ROOM_DLIST_LEN = 36",
                "room_dlist = $3440",
                "hero_jump_cooldown = $3464",
                "hero_fall_start_y = $3465",
                "cur_row_style = $3468",
                "room_dli_style = $3480",
                "room_dli_count = $3498",
                "cur_room_id = $3499",
                "PICKUP_BITMAP_CAP = 1",
                "pickup_collected_bits = $349A",
                "title_charset_2 = $4800",
                "GAME_FONT_GLYPH_OFFSET = 46",
                "GAME_FONT_GLYPH_COUNT = 82",
                "anim_room_count = $34E0",
                "RECT_REPAIR_BUF_CAP = 32",
                "rect_x = $3510",
                "rect_y = $3511",
                "rect_w = $3512",
                "rect_h = $3513",
                "rect_x2 = $3514",
                "rect_y2 = $3515",
                "rect_mode = $3516",
                "rect_col_lo = $3517",
                "rect_col_hi = $3518",
                "rect_buf_row = $3519",
                "rect_repair_buf = $351A",
                "room_block_map = $3700",
                "room_ladder_map = $3778",
                "PMG_BASE = $3800",
                "PMG_MISSILES = PMG_BASE + $300",
                "PMG_P0 = PMG_BASE + $400",
                "PMG_P1 = PMG_BASE + $500",
                "PMG_P2 = PMG_BASE + $600",
                "PMG_P3 = PMG_BASE + $700",
                "    org $2000",
                "main_stub rts",
                "ROOMS_ALIGN_CHARSETS = 1",
                "    org $6000",
                f"    icl '{(gen_dir / 'charsets.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'styles.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'objects.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'teleports.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'animations.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_sprites.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/room.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/status.asm').as_posix()}'",
                f"    icl '{tmp_hero.as_posix()}'",
                "    org $02E0",
                "    .word main_stub",
                "",
            ]
        ),
        encoding="utf-8",
    )
    mads = _find_mads()
    assert mads is not None
    xex = tmp_path / "sat.xex"
    lab = tmp_path / "sat.lab"
    res = subprocess.run([str(mads), str(harness), f"-o:{xex}", f"-t:{lab}"], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr

    mem = bytearray(65536)
    _load_xex(xex, mem)
    mpu = MPU(memory=mem)
    mpu.reset()
    labels = _parse_labels(lab)

    grid = _build_block_grid(floors=[(23, 4, 19)])
    _run_subroutine(mpu, labels["STATUS_INIT"])
    _init_hero_on_grid(mpu, mem, labels, grid, start_x_cell=10, start_y_cell=12)

    for _ in range(80):
        mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
        _run_subroutine(mpu, labels["HERO_UPDATE"])
        if mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
            break

    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["STATUS_TMP"]] == 255, "Damage > 255 must saturate to 255 (not wrap around)"
    assert mem[labels["HERO_ENERGY"]] == 0
