"""Compiler & py65 parity tests for persistent pickables and COLPF3 hazard damage."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from PIL import Image
from py65.devices.mpu6502 import MPU
from py65.memory import ObservableMemory

from scripts.compile_hero_sprites import compile_hero_sprites
from scripts.rooms_compile import (
    MAX_PICKUPS,
    PICKUP_KIND_AMMO,
    PICKUP_KIND_BLOCKABLE,
    PICKUP_KIND_COLPF3,
    PICKUP_KIND_ENERGY,
    RoomCompileError,
    compile_rooms,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
HERO_JSON = ROOT_DIR / "sprites" / "project.sprite.json"
DEFAULT_MADS = Path("c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")

# GTIA Hardware Read/Write Registers
P0PF = 0xD004
P1PF = 0xD005
P0PL = 0xD00C
P1PL = 0xD00D
HITCLR = 0xD01E
PF_COL_PF0 = 0x01
PF_COL_PF1 = 0x02
PF_COL_PF2 = 0x04
PF_COL_PF3 = 0x08
PL_COL_P0 = 0x01
PL_COL_P1 = 0x02
PL_COL_P2 = 0x04
PL_COL_P3 = 0x08
JOY_CENTRE = 0x0F


def _find_mads() -> Path | None:
    if DEFAULT_MADS.exists():
        return DEFAULT_MADS
    found = shutil.which("mads") or shutil.which("mads.exe")
    return Path(found) if found else None


def _parse_labels(lab_path: Path) -> dict[str, int]:
    labels: dict[str, int] = {}
    pat = re.compile(r"^[0-9a-fA-F]{2}\t([0-9a-fA-F]{4})\t([A-Za-z0-9_.\@?]+)")
    for line in lab_path.read_text(encoding="utf-8").splitlines():
        m = pat.match(line.strip())
        if m:
            labels[m.group(2).upper()] = int(m.group(1), 16)
    return labels


def _load_xex(xex_path: Path, mem: Any) -> None:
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
        for offset in range(length):
            mem[start + offset] = data[idx + offset]
        idx += length


def _run_subroutine(mpu: MPU, addr: int, max_steps: int = 300_000) -> int:
    trap = 0x0500
    mpu.memory[trap] = 0x00
    mpu.sp = 0xFD
    mpu.stPushWord(trap - 1)
    mpu.pc = addr
    c0 = mpu.processorCycles
    steps = 0
    while mpu.pc != trap and steps < max_steps:
        mpu.step()
        steps += 1
    assert mpu.pc == trap, f"Subroutine ${addr:04X} did not return within {max_steps} steps"
    return int(mpu.processorCycles - c0)


run_subroutine = _run_subroutine


def _write_synthetic_png(path: Path, cols: int, rows: int) -> None:
    """Write a valid 4-color indexed PNG with unique non-empty 4x8 tiles (except (0,0) empty)."""
    img = Image.new("P", (cols * 4, rows * 8))
    img.putpalette([0, 0, 0, 200, 80, 40, 80, 200, 80, 240, 240, 80] + [0] * (768 - 12))
    px = bytearray(cols * 4 * rows * 8)
    for gy in range(rows):
        for gx in range(cols):
            tid = gy * cols + gx
            if tid == 0:
                continue
            for py in range(8):
                for ix in range(4):
                    val = ((tid + py + ix) % 3) + 1
                    px[(gy * 8 + py) * (cols * 4) + (gx * 4 + ix)] = val
    img.putdata(list(px))
    img.save(path, format="PNG")


@dataclass(frozen=True)
class ExpectedPickup:
    index: int
    room_id: int
    x1: int
    x2: int
    y1: int
    y2: int
    kind: int
    amount: int


def _model_touch(
    hx: int,
    hy: int,
    px1: int,
    px2: int,
    py1: int,
    py2: int,
    blockable: bool,
    labels: dict[str, int],
) -> bool:
    """Reference Python touch model matching pickup_compute_hero_box + pickup_check_touch."""
    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    pf_bot = labels["PLAYFIELD_BOTTOM_PMG_Y"]
    top_to_bot = labels["HERO_TOP_TO_PF_BOTTOM"]
    w_cc = labels["HERO_COLLISION_WIDTH_CC"]

    if hy >= pf_bot or hy <= top_to_bot:
        return False
    hy2 = hy - top_to_bot
    hy1 = max(0, hy - pf_top)
    hx1 = hx
    hx2 = hx + w_cc

    x_strict = hx1 < px2 and px1 < hx2
    y_strict = hy1 < py2 and py1 < hy2
    if not blockable:
        return x_strict and y_strict
    x_closed = hx1 <= px2 and px1 <= hx2
    y_closed = hy1 <= py2 and py1 <= hy2
    return x_closed and y_closed and (x_strict or y_strict)


def _build_synthetic_pickup_xex(tmp_path: Path) -> tuple[Path, Path, dict[str, Any], list[ExpectedPickup]]:
    """Build a synthetic 3-room XEX covering all pickup kinds, repeats, blockable/NB, and COLPF3."""
    mads = _find_mads()
    assert mads is not None, "MADS assembler required for pickup/hazard py65 tests"

    proj_dir = tmp_path / "syn_pickups"
    proj_dir.mkdir(parents=True, exist_ok=True)
    _write_synthetic_png(proj_dir / "tiles.png", 8, 3)

    # Objects:
    #  1: floor/wall (blockable, non-pickable) 1x1
    #  2: bg_decor (non-blockable, non-pickable) 2x2 — placed behind pickables to verify layer preservation
    #  3: p_energy (blockable, pickable, colpf3, tag=[energy]) 2x2
    #  4: p_ammo (non-blockable, pickable, colpf3=False, tag=[ammo]) 1x1
    #  5: p_both (non-blockable, pickable, colpf3=True, tag=[energy, ammo]) 2x1
    #  6: p_tagless (blockable, pickable, colpf3=True, tag=[]) 1x2
    #  7: hazard_obj (non-blockable, non-pickable, colpf3=True) 2x2
    doc: dict[str, Any] = {
        "version": 6,
        "tags": ["ladder", "energy", "ammo"],
        "object_groups": [
            {
                "name": "g",
                "image": "tiles.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [
                    {"name": "default", "colbk": 0, "colpf0": 10, "colpf1": 20, "colpf2": 30, "colpf3": 40}
                ],
            }
        ],
        "objects": [
            {"id": 1, "name": "brick", "group": "g", "tags": [], "non-blockable": False, "pickable": False, "colpf3": False, "animation_speed": 0, "frames": [{"x": 1, "y": 0, "w": 1, "h": 1}]},
            {"id": 2, "name": "bg_decor", "group": "g", "tags": [], "non-blockable": True, "pickable": False, "colpf3": False, "animation_speed": 0, "frames": [{"x": 2, "y": 0, "w": 2, "h": 2}]},
            {"id": 3, "name": "p_energy", "group": "g", "tags": ["energy"], "non-blockable": False, "pickable": True, "colpf3": True, "animation_speed": 0, "frames": [{"x": 4, "y": 0, "w": 2, "h": 2}]},
            {"id": 4, "name": "p_ammo", "group": "g", "tags": ["ammo"], "non-blockable": True, "pickable": True, "colpf3": False, "animation_speed": 0, "frames": [{"x": 6, "y": 0, "w": 1, "h": 1}]},
            {"id": 5, "name": "p_both", "group": "g", "tags": ["energy", "ammo"], "non-blockable": True, "pickable": True, "colpf3": True, "animation_speed": 0, "frames": [{"x": 1, "y": 1, "w": 2, "h": 1}]},
            {"id": 6, "name": "p_tagless", "group": "g", "tags": [], "non-blockable": False, "pickable": True, "colpf3": True, "animation_speed": 0, "frames": [{"x": 7, "y": 0, "w": 1, "h": 2}]},
            {"id": 7, "name": "hazard_obj", "group": "g", "tags": [], "non-blockable": True, "pickable": False, "colpf3": True, "animation_speed": 0, "frames": [{"x": 3, "y": 1, "w": 2, "h": 2}]},
        ],
        "rooms": [
            {
                "id": 1,
                "name": "R1",
                "pos": [0, 0],
                "row_groups": ["g"],
                "placed": [
                    # Floor along row 12
                    {"object": 1, "x": 0, "y": 12, "repeat-x": 40},
                    # Background decor at (10,10) behind blockable p_energy at (10,10)
                    {"object": 2, "x": 10, "y": 10},
                    # Blockable energy pickup at (10,10) w=2,h=2, amount=25
                    {"object": 3, "x": 10, "y": 10, "amount": 25},
                    # Repeated 2x2 non-blockable ammo pickup at (20,10) -> 4 copies at (20,10),(21,10),(20,11),(21,11)
                    {"object": 4, "x": 20, "y": 10, "repeat-xy": [2, 2], "amount": 15},
                    # Non-blockable both-tags COLPF3 pickup at (26,11) w=2,h=1, amount=255
                    {"object": 5, "x": 26, "y": 11, "amount": 255},
                    # Blockable tagless COLPF3 pickup at (32,10) w=1,h=2, amount=0
                    {"object": 6, "x": 32, "y": 10},
                    # Plain COLPF3 hazard at (5,10)
                    {"object": 7, "x": 5, "y": 10},
                ],
            },
            {
                "id": 2,
                "name": "R2_EMPTY_PICKUPS",
                "pos": [1, 0],
                "row_groups": ["g"],
                "placed": [
                    {"object": 1, "x": 0, "y": 12, "repeat-x": 40},
                ],
            },
            {
                "id": 3,
                "name": "R3_ENTRY_BLOCKABLE_PICKUP",
                "pos": [2, 0],
                "row_groups": ["g"],
                "placed": [
                    {"object": 1, "x": 0, "y": 12, "repeat-x": 40},
                    # Blockable pickup right at left edge (0,10) to verify room_build_maps skips collected ones
                    {"object": 3, "x": 0, "y": 10, "amount": 5},
                ],
            },
        ],
        "teleports": [],
        "start": {"room": 1, "x": 1, "y": 11},
    }

    yf = proj_dir / "rooms.yaml"
    yf.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    gen_dir = proj_dir / "gen"
    gen_dir.mkdir(exist_ok=True)
    res = compile_rooms(yf, out_dir=gen_dir)
    compile_hero_sprites(HERO_JSON, gen_dir)

    # Expected global pickables in exact runtime draw order (NB first, then blockable; per room ascending):
    # Room 1:
    #   NB: p_ammo (20,10),(21,10),(20,11),(21,11) [idx 0..3]; p_both (26,11) [idx 4]
    #   BL: p_energy (10,10) [idx 5]; p_tagless (32,10) [idx 6]
    # Room 2: none
    # Room 3:
    #   BL: p_energy (0,10) [idx 7]
    expected = [
        ExpectedPickup(0, 1, 20 * 4, 21 * 4, 10 * 8, 11 * 8, PICKUP_KIND_AMMO, 15),
        ExpectedPickup(1, 1, 21 * 4, 22 * 4, 10 * 8, 11 * 8, PICKUP_KIND_AMMO, 15),
        ExpectedPickup(2, 1, 20 * 4, 21 * 4, 11 * 8, 12 * 8, PICKUP_KIND_AMMO, 15),
        ExpectedPickup(3, 1, 21 * 4, 22 * 4, 11 * 8, 12 * 8, PICKUP_KIND_AMMO, 15),
        ExpectedPickup(4, 1, 26 * 4, 28 * 4, 11 * 8, 12 * 8, PICKUP_KIND_ENERGY | PICKUP_KIND_AMMO | PICKUP_KIND_COLPF3, 255),
        ExpectedPickup(5, 1, 10 * 4, 12 * 4, 10 * 8, 12 * 8, PICKUP_KIND_ENERGY | PICKUP_KIND_BLOCKABLE | PICKUP_KIND_COLPF3, 25),
        ExpectedPickup(6, 1, 32 * 4, 33 * 4, 10 * 8, 12 * 8, PICKUP_KIND_BLOCKABLE | PICKUP_KIND_COLPF3, 0),
        ExpectedPickup(7, 3, 0 * 4, 2 * 4, 10 * 8, 12 * 8, PICKUP_KIND_ENERGY | PICKUP_KIND_BLOCKABLE | PICKUP_KIND_COLPF3, 5),
    ]
    assert res.report.pickup_count == len(expected)
    assert res.report.pickup_bitmap_bytes == (len(expected) + 7) // 8

    harness = proj_dir / "harness.asm"
    harness.write_text(
        "\n".join(
            [
                f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'colors.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'zeropage.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms_defs.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_defs.asm').as_posix()}'",
                "STATE_TITLE_SCREEN      = 0",
                "STATE_INTRO             = 1",
                "STATE_GAME              = 2",
                "STATE_GAME_OVER_FAILURE = 3",
                "STATE_GAME_OVER_SUCCESS = 4",
                "STATE_NONE              = $FF",
                "SCREEN_VRAM             = $3000",
                "STATUS_LINE_VRAM        = $33C0",
                "hero_energy             = $33E8",
                "hero_ammo               = $33E9",
                "hero_ammo_lo            = hero_ammo",
                "hero_ammo_hi            = hero_ammo + 1",
                "status_tmp              = $33EB",
                "status_tmp2             = $33EC",
                "hazard_timer            = $33ED",
                "room_cur_pick_idx       = $33EE",
                "pickup_hx1              = $33EF",
                "pickup_hx2              = $33F0",
                "pickup_hy1              = $33F1",
                "pickup_hy2              = $33F2",
                "pickup_end_idx          = $33F3",
                "pickup_took_flag        = $33F4",
                "pickup_tmp              = $33F5",
                "hazard_grace            = $33F6",
                "hero_prev_up            = $33F7",
                "game_consol_prev        = $33F8",
                "sfx_shot_idx            = $33F9",
                "sfx_pickup_idx          = $33FA",
                "sfx_step_idx            = $33FB",
                "sfx_jump_idx            = $33FC",
                "hero_hurt_timer         = $33FD",
                "hero_hurt_phase         = $33FE",
                "hazard_enemy_timer      = $33FF",
                "ROOM_DLIST_LEN          = 36",
                "room_dlist              = $3440",
                "hero_jump_cooldown      = $3464",
                "hero_fall_start_y       = $3465",
                "cur_row_style           = $3468",
                "room_dli_style          = $3480",
                "room_dli_count          = $3498",
                "cur_room_id             = $3499",
                "    .if PICKUP_BITMAP_BYTES > 0",
                "PICKUP_BITMAP_CAP       = PICKUP_BITMAP_BYTES",
                "    .else",
                "PICKUP_BITMAP_CAP       = 1",
                "    .endif",
                "pickup_collected_bits   = $349A",
                "title_charset_2         = $4800",
                "GAME_FONT_GLYPH_OFFSET  = 46",
                "GAME_FONT_GLYPH_COUNT   = 82",
                "ANIM_STATE_CAP          = 1",
                "ANIM_SLOT_CAP           = 1",
                "anim_room_count         = $34E0",
                "anim_st_id              = anim_room_count + 1",
                "anim_st_cnt             = anim_st_id + ANIM_STATE_CAP",
                "anim_st_frame           = anim_st_cnt + ANIM_STATE_CAP",
                "anim_st_vis             = anim_st_frame + ANIM_STATE_CAP",
                "anim_st_pend            = anim_st_vis + ANIM_STATE_CAP",
                "anim_st_pos             = anim_st_pend + ANIM_STATE_CAP",
                "anim_st_sbase           = anim_st_pos + ANIM_STATE_CAP",
                "anim_st_rep             = anim_st_sbase + ANIM_STATE_CAP",
                "anim_slot_cur           = anim_st_rep + ANIM_STATE_CAP",
                "room_block_map          = $3700",
                "room_ladder_map         = $3778",
                "PMG_BASE                = $3800",
                "PMG_MISSILES            = PMG_BASE + $300",
                "PMG_P0                  = PMG_BASE + $400",
                "PMG_P1                  = PMG_BASE + $500",
                "PMG_P2                  = PMG_BASE + $600",
                "PMG_P3                  = PMG_BASE + $700",
                "    org $2000",
                "main_stub rts",
                "wait_frame rts",
                "room_dli_handler",
                "    rti",
                "game_vbi_deferred",
                "    jmp XITVBV",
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
                f"    icl '{(ROOT_DIR / 'engine/anim.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/hero.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/sfx.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/status.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/pickups.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'scenes/game.asm').as_posix()}'",
                "    org $02E0",
                "    .word main_stub",
                "",
            ]
        ),
        encoding="utf-8",
    )
    xex = proj_dir / "syn.xex"
    lab = proj_dir / "syn.lab"
    proc = subprocess.run(
        [str(mads), str(harness), f"-o:{xex}", f"-t:{lab}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"MADS failed:\n{proc.stdout}\n{proc.stderr}"
    return xex, lab, doc, expected


def _is_cell_blocked(mem: Any, labels: dict[str, int], col: int, row: int) -> bool:
    base = labels["ROOM_BLOCK_MAP"]
    byte_val = mem[base + row * 5 + (col >> 3)]
    return (byte_val & (0x80 >> (col & 7))) != 0


def _read_ammo(mem: Any, labels: dict[str, int]) -> int:
    return int(mem[labels["HERO_AMMO_LO"]]) | (int(mem[labels["HERO_AMMO_HI"]]) << 8)


# ---------------------------------------------------------------------------
# 1. Compiler SoA tables & validation tests
# ---------------------------------------------------------------------------


def test_compiler_pickables_soa_tables_and_limit_validation(tmp_path: Path) -> None:
    """Verify emitted pickables SoA tables match Python model and >255 pickables fails validation."""
    xex, lab, _doc, expected = _build_synthetic_pickup_xex(tmp_path)
    mem = bytearray(65536)
    _load_xex(xex, mem)
    labels = _parse_labels(lab)

    assert labels["PICKUP_COUNT"] == len(expected)
    assert labels["PICKUP_BITMAP_BYTES"] == (len(expected) + 7) // 8

    # Per-room base-1 tables (rooms 1..3)
    start_tbl = labels["ROOM_PICKUP_START"]
    cnt_tbl = labels["ROOM_PICKUP_COUNT"]
    assert (mem[start_tbl + 1], mem[cnt_tbl + 1]) == (0, 7)
    assert (mem[start_tbl + 2], mem[cnt_tbl + 2]) == (0, 0)
    assert (mem[start_tbl + 3], mem[cnt_tbl + 3]) == (7, 1)

    for exp in expected:
        i = exp.index
        assert mem[labels["PICKUP_X1"] + i] == exp.x1
        assert mem[labels["PICKUP_X2"] + i] == exp.x2
        assert mem[labels["PICKUP_Y1"] + i] == exp.y1
        assert mem[labels["PICKUP_Y2"] + i] == exp.y2
        assert mem[labels["PICKUP_KIND"] + i] == exp.kind
        assert mem[labels["PICKUP_AMOUNT"] + i] == exp.amount

    # > MAX_PICKUPS (255) copies must fail build-time validation
    overflow_dir = tmp_path / "overflow"
    overflow_dir.mkdir()
    _write_synthetic_png(overflow_dir / "t.png", 2, 1)
    bad_doc = {
        "version": 6,
        "tags": ["ammo"],
        "object_groups": [
            {
                "name": "g",
                "image": "t.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [{"name": "default", "colbk": 0, "colpf0": 1, "colpf1": 2, "colpf2": 3, "colpf3": 4}],
            }
        ],
        "objects": [
            {"id": 1, "name": "coin", "group": "g", "tags": ["ammo"], "non-blockable": True, "pickable": True, "colpf3": False, "animation_speed": 0, "frames": [{"x": 1, "y": 0, "w": 1, "h": 1}]}
        ],
        "rooms": [
            {
                "id": 1,
                "name": "R_OVER",
                "pos": [0, 0],
                "row_groups": ["g"],
                "placed": [{"object": 1, "x": 0, "y": 0, "repeat-xy": [16, 16], "amount": 1}],  # 256 > 255
            }
        ],
        "teleports": [],
        "start": {"room": 1, "x": 0, "y": 0},
    }
    bad_yaml = overflow_dir / "bad.yaml"
    bad_yaml.write_text(yaml.safe_dump(bad_doc, sort_keys=False), encoding="utf-8")
    with pytest.raises(RoomCompileError, match=str(MAX_PICKUPS)):
        compile_rooms(bad_yaml)


# ---------------------------------------------------------------------------
# 2. Touch test truth table & generous-overlap guarantee (py65 vs Python model)
# ---------------------------------------------------------------------------


def test_py65_touch_truth_table_and_generous_overlap_guarantee(tmp_path: Path) -> None:
    """Exhaustively compare 6502 pickup_check_touch against Python model for NB and blockable items."""
    xex, lab, _doc, expected = _build_synthetic_pickup_xex(tmp_path)
    mem = bytearray(65536)
    _load_xex(xex, mem)
    labels = _parse_labels(lab)
    mpu = MPU(memory=mem)
    mpu.reset()

    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    hero_w = labels["HERO_SPRITE_WIDTH_CC"]
    hero_h = labels["HERO_SPRITE_HEIGHT"]
    assert labels["HERO_COLLISION_WIDTH_CC"] >= hero_w

    # Test both a non-blockable pickup (idx 4: p_both at x=[104..112), y=[88..96))
    # and a blockable pickup (idx 5: p_energy at x=[40..48), y=[80..96))
    for pick_idx in (4, 5):
        exp = expected[pick_idx]
        blockable = (exp.kind & PICKUP_KIND_BLOCKABLE) != 0

        # Critical X values: separated, left edge-adjacent, 1 cc inside, centered, right 1 cc inside, right edge-adjacent, separated
        x_vals = [
            exp.x1 - hero_w - 1,
            exp.x1 - hero_w,      # hx2 == px1 (left face adjacent)
            exp.x1 - hero_w + 1,  # 1 cc overlap on left
            exp.x1,
            exp.x2 - 1,           # 1 cc overlap on right
            exp.x2,               # hx1 == px2 (right face adjacent)
            exp.x2 + 1,
        ]
        # Critical PMG Y values around [py1, py2): hy1 = y - pf_top, hy2 = hy1 + hero_h
        y_vals = [
            pf_top + exp.y1 - hero_h - 1,
            pf_top + exp.y1 - hero_h,      # hy2 == py1 (top face adjacent)
            pf_top + exp.y1 - hero_h + 1,  # 1 line overlap on top
            pf_top + exp.y1,
            pf_top + exp.y2 - 1,           # 1 line overlap on bottom
            pf_top + exp.y2,               # hy1 == py2 (bottom face adjacent)
            pf_top + exp.y2 + 1,
            10,                            # above playfield
            labels["PLAYFIELD_BOTTOM_PMG_Y"],  # below playfield
        ]

        for hx in x_vals:
            if not (0 <= hx <= 152):
                continue
            for hy in y_vals:
                if not (0 <= hy <= 255):
                    continue
                mem[labels["ZP_HERO_X"]] = hx
                mem[labels["ZP_HERO_Y"]] = hy
                run_subroutine(mpu, labels["PICKUP_COMPUTE_HERO_BOX"])
                box_valid = (mpu.p & 0x01) != 0
                if box_valid:
                    mpu.x = pick_idx
                    run_subroutine(mpu, labels["PICKUP_CHECK_TOUCH"])
                    got = (mpu.p & 0x01) != 0
                    assert mpu.x == pick_idx, "pickup_check_touch must preserve X"
                else:
                    got = False

                want = _model_touch(hx, hy, exp.x1, exp.x2, exp.y1, exp.y2, blockable, labels)
                assert got == want, (
                    f"Touch mismatch idx={pick_idx} (blockable={blockable}) at hx={hx}, hy={hy}: "
                    f"6502={got}, model={want}"
                )

                # Generous-overlap invariant: any actual PMG pixel overlap MUST return True
                hy1_pf = hy - pf_top
                hy2_pf = hy1_pf + hero_h
                pixel_overlap = (hx < exp.x2 and exp.x1 < hx + hero_w and hy1_pf < exp.y2 and exp.y1 < hy2_pf)
                if pixel_overlap and hy < labels["PLAYFIELD_BOTTOM_PMG_Y"] and hy2_pf > 0:
                    assert got is True, (
                        f"Generous-overlap violation idx={pick_idx} at hx={hx}, hy={hy}: "
                        "PMG pixel overlaps pickable but touch test returned False!"
                    )

        # Verify specific edge-adjacency expectations
        mid_x = exp.x1
        mid_y = pf_top + exp.y1
        # Left face adjacent (hx2 == px1, vertical overlap)
        mem[labels["ZP_HERO_X"]] = exp.x1 - hero_w
        mem[labels["ZP_HERO_Y"]] = mid_y
        run_subroutine(mpu, labels["PICKUP_COMPUTE_HERO_BOX"])
        mpu.x = pick_idx
        run_subroutine(mpu, labels["PICKUP_CHECK_TOUCH"])
        assert ((mpu.p & 0x01) != 0) == blockable

        # Diagonal corner only (hx2 == px1 and hy2 == py1) -> ALWAYS False even for blockable
        mem[labels["ZP_HERO_X"]] = exp.x1 - hero_w
        mem[labels["ZP_HERO_Y"]] = pf_top + exp.y1 - hero_h
        run_subroutine(mpu, labels["PICKUP_COMPUTE_HERO_BOX"])
        mpu.x = pick_idx
        run_subroutine(mpu, labels["PICKUP_CHECK_TOUCH"])
        assert (mpu.p & 0x01) == 0


# ---------------------------------------------------------------------------
# 3. End-to-end pickup effects, clamping, VRAM/block-map clear, persistence & reset
# ---------------------------------------------------------------------------


def test_py65_pickups_effects_removal_persistence_and_reset(tmp_path: Path) -> None:
    """Verify ammo/energy/both/tagless pickups, block map & VRAM removal, room persistence, and game_enter reset."""
    xex, lab, _doc, _expected = _build_synthetic_pickup_xex(tmp_path)
    mem = bytearray(65536)
    _load_xex(xex, mem)
    labels = _parse_labels(lab)
    mpu = MPU(memory=mem)
    mpu.reset()

    vram = labels["SCREEN_VRAM"]
    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    hero_w = labels["HERO_SPRITE_WIDTH_CC"]
    e_max = labels["HERO_ENERGY_MAX"]

    def vram_cell(col: int, row: int) -> int:
        return mem[vram + row * 40 + col]

    def step_game_frame() -> int:
        mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
        mem[labels["ZP_FIRE_PRESSED"]] = 0
        mem[labels["ZP_TRIG_CURR"]] = 1
        mem[P0PF] = 0
        mem[P1PF] = 0
        return _run_subroutine(mpu, labels["GAME_UPDATE"])

    # Enter Room 1 cleanly
    run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["HERO_ENERGY"]] == e_max
    assert _read_ammo(mem, labels) == 0
    assert mem[labels["PICKUP_COLLECTED_BITS"]] == 0

    # Snapshot initial VRAM of pickables & confirm blockable p_energy at (10,10)..(11,11) is blocked
    assert vram_cell(10, 10) != 0
    assert vram_cell(20, 10) != 0 and vram_cell(21, 10) != 0
    assert vram_cell(20, 11) != 0 and vram_cell(21, 11) != 0
    assert vram_cell(26, 11) != 0
    assert vram_cell(32, 10) != 0
    assert _is_cell_blocked(mem, labels, 10, 10)
    assert _is_cell_blocked(mem, labels, 11, 11)
    assert _is_cell_blocked(mem, labels, 32, 10)

    # Compute what bg_decor (object 2) draws at (10,10) by reading obj_data for obj 2
    obj2_ptr = mem[labels["OBJ_DATA_LO"] + 2] | (mem[labels["OBJ_DATA_HI"] + 2] << 8)
    bg_expected = [mem[obj2_ptr + k] for k in range(4)]  # 2x2 non-zero non-COLPF3 cells
    assert all(c != 0 and c < 0x80 for c in bg_expected)

    # 1. Pick up blockable energy item p_energy at (10,10) (amount=25) while standing flush against its left face!
    #    Drop energy to 85 first -> 85 + 25 = 110 -> clamps to HERO_ENERGY_MAX (100)
    mpu.a = 15
    run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
    assert mem[labels["HERO_ENERGY"]] == 85

    # Stand on floor row 12 (hy = pf_top + 12*8 - 24 = pf_top + 72), flush against left face x = 10*4 - hero_w = 32
    mem[labels["ZP_HERO_X"]] = 10 * 4 - hero_w
    mem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    mem[labels["ZP_HERO_STATE"]] = 0  # STANDING
    step_game_frame()

    assert mem[labels["HERO_ENERGY"]] == e_max, "Energy should clamp at HERO_ENERGY_MAX"
    assert _read_ammo(mem, labels) == 0
    # Block map cleared AND underlying bg_decor restored in VRAM!
    assert not _is_cell_blocked(mem, labels, 10, 10)
    assert not _is_cell_blocked(mem, labels, 11, 10)
    assert not _is_cell_blocked(mem, labels, 10, 11)
    assert not _is_cell_blocked(mem, labels, 11, 11)
    assert [vram_cell(10, 10), vram_cell(11, 10), vram_cell(10, 11), vram_cell(11, 11)] == bg_expected

    # 2. Pick up ONLY ONE copy of repeated 2x2 ammo item at (20,10) (amount=15)
    #    Place hero overlapping (20,10) only: x = 20*4 - 7 = 73 (covers cc 73..80 -> touches col 20 only!),
    #    y = pf_top + 10*8 - 23 (bottom scanline in row 10 only -> does NOT touch row 11!)
    mem[labels["ZP_HERO_X"]] = 20 * 4 - (hero_w - 1)
    mem[labels["ZP_HERO_Y"]] = pf_top + 10 * 8 - (labels["HERO_SPRITE_HEIGHT"] - 1)
    mem[labels["ZP_HERO_STATE"]] = 4  # ON_LADDER (stationary during test)
    step_game_frame()
    assert _read_ammo(mem, labels) == 15
    assert vram_cell(20, 10) == 0, "Collected repeat copy (20,10) must disappear"
    assert vram_cell(21, 10) != 0, "Sibling repeat copy (21,10) must remain"
    assert vram_cell(20, 11) != 0, "Sibling repeat copy (20,11) must remain"
    assert vram_cell(21, 11) != 0, "Sibling repeat copy (21,11) must remain"

    # 3. Pick up tagless blockable item at (32,10) (amount=0): vanishes & frees block map, counters unchanged
    mem[labels["ZP_HERO_X"]] = 32 * 4 - hero_w  # Flush left face
    mem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    mem[labels["ZP_HERO_STATE"]] = 0
    step_game_frame()
    assert mem[labels["HERO_ENERGY"]] == e_max
    assert _read_ammo(mem, labels) == 15
    assert vram_cell(32, 10) == 0 and vram_cell(32, 11) == 0
    assert not _is_cell_blocked(mem, labels, 32, 10)
    assert not _is_cell_blocked(mem, labels, 32, 11)

    # 4. Pick up both-tags item p_both at (26,11) (amount=255): heals energy + adds ammo (saturating at 999)
    mpu.a = 60
    run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
    assert mem[labels["HERO_ENERGY"]] == 40
    # Pre-load ammo to 900 so +255 saturates cleanly at 999
    mpu.a = 900 & 0xFF
    mpu.x = (900 >> 8) & 0xFF
    run_subroutine(mpu, labels["STATUS_AMMO_SET"])
    assert _read_ammo(mem, labels) == 900

    mem[labels["ZP_HERO_X"]] = 26 * 4
    mem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    mem[labels["ZP_HERO_STATE"]] = 0
    step_game_frame()
    assert mem[labels["HERO_ENERGY"]] == e_max, "Both-tags pickup must heal energy (clamped to MAX)"
    assert _read_ammo(mem, labels) == labels["HERO_AMMO_MAX"], "Ammo must saturate at 999"
    assert vram_cell(26, 11) == 0 and vram_cell(27, 11) == 0

    # 5. Persistence across room transitions: R1 -> R2 -> R1
    mem[labels["ZP_ROOM_CHANGE_REQ"]] = labels["ROOM_EDGE_RIGHT"]
    run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert mem[labels["CUR_ROOM_ID"]] == 2
    # Return R2 -> R1
    mem[labels["ZP_ROOM_CHANGE_REQ"]] = labels["ROOM_EDGE_LEFT"]
    run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert mem[labels["CUR_ROOM_ID"]] == 1

    # Collected items stay gone in VRAM & block map, uncollected repeat copies remain!
    assert [vram_cell(10, 10), vram_cell(11, 10), vram_cell(10, 11), vram_cell(11, 11)] == bg_expected
    assert not _is_cell_blocked(mem, labels, 10, 10)
    assert vram_cell(20, 10) == 0
    assert vram_cell(21, 10) != 0 and vram_cell(20, 11) != 0 and vram_cell(21, 11) != 0
    assert vram_cell(26, 11) == 0
    assert vram_cell(32, 10) == 0 and not _is_cell_blocked(mem, labels, 32, 10)

    # 6. Transition probing consistency (room_build_maps skips collected blockable pickable at Room 3 left edge)
    mem[labels["ZP_ROOM_CHANGE_REQ"]] = labels["ROOM_EDGE_RIGHT"]
    run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert mem[labels["CUR_ROOM_ID"]] == 2
    # Attempt R2 -> R3 while Room 3's blockable pickable (idx 7) at (0,10) is UNCOLLECTED -> refused!
    mem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    mem[labels["ZP_ROOM_CHANGE_REQ"]] = labels["ROOM_EDGE_RIGHT"]
    run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert mem[labels["CUR_ROOM_ID"]] == 2, "Uncollected blockable pickable at R3 entry must block transition"
    # Mark idx 7 collected -> R2 -> R3 transition now succeeds!
    mpu.x = 7
    run_subroutine(mpu, labels["PICKUP_MARK_COLLECTED"])
    mem[labels["ZP_ROOM_CHANGE_REQ"]] = labels["ROOM_EDGE_RIGHT"]
    run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert mem[labels["CUR_ROOM_ID"]] == 3
    assert not _is_cell_blocked(mem, labels, 0, 10)

    # 7. New game reset (game_enter): clears bitmap & restores all pickables
    run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["PICKUP_COLLECTED_BITS"]] == 0
    assert _is_cell_blocked(mem, labels, 10, 10)
    assert vram_cell(20, 10) != 0
    assert vram_cell(26, 11) != 0
    assert _is_cell_blocked(mem, labels, 32, 10)


# ---------------------------------------------------------------------------
# 4. COLPF3 hazard cadence, HITCLR, pickup priority, Game Over & cycle budget
# ---------------------------------------------------------------------------


def test_py65_colpf3_hazard_cadence_hitclr_pickup_priority_and_game_over(tmp_path: Path) -> None:
    """Verify P0PF/P1PF bit 3 hazard cadence, HITCLR clears, pickup priority, post-switch hazard grace, Game Over at 0, and cycle budget."""
    xex, lab, _doc, _expected = _build_synthetic_pickup_xex(tmp_path)
    omem = ObservableMemory(subject=bytearray(65536))
    _load_xex(xex, omem)
    labels = _parse_labels(lab)

    # Simulate GTIA P0PF / P1PF read registers & count HITCLR writes
    gtia_state = {"p0pf": 0, "p1pf": 0, "hitclr_writes": 0}

    def read_p0pf(_addr: int) -> int:
        return gtia_state["p0pf"]

    def read_p1pf(_addr: int) -> int:
        return gtia_state["p1pf"]

    def write_hitclr(_addr: int, _val: int) -> None:
        gtia_state["hitclr_writes"] += 1
        gtia_state["p0pf"] = 0
        gtia_state["p1pf"] = 0

    omem.subscribe_to_read([P0PF], read_p0pf)
    omem.subscribe_to_read([P1PF], read_p1pf)
    omem.subscribe_to_write([HITCLR], write_hitclr)

    mpu = MPU(memory=omem)
    mpu.reset()

    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    e_max = labels["HERO_ENERGY_MAX"]
    tick_frames = labels["HAZARD_TICK_FRAMES"]
    dmg = labels["HAZARD_DAMAGE"]

    def step_frame(p0: int = 0, p1: int = 0) -> int:
        gtia_state["p0pf"] = p0
        gtia_state["p1pf"] = p1
        omem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
        omem[labels["ZP_FIRE_PRESSED"]] = 0
        omem[labels["ZP_TRIG_CURR"]] = 1
        return _run_subroutine(mpu, labels["GAME_UPDATE"])

    # game_enter must clear HITCLR & hazard_timer and arm the post-switch hazard grace
    gtia_state["p0pf"] = PF_COL_PF3
    gtia_state["hitclr_writes"] = 0
    run_subroutine(mpu, labels["GAME_ENTER"])
    assert gtia_state["hitclr_writes"] >= 1, "game_enter must write HITCLR"
    assert gtia_state["p0pf"] == 0
    assert omem[labels["HAZARD_TIMER"]] == 0
    assert omem[labels["HAZARD_GRACE"]] == 1, "game_enter must arm the post-switch hazard grace"

    # Place hero on safe floor spot (x=4, row 12)
    omem[labels["ZP_HERO_X"]] = 4
    omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    omem[labels["ZP_HERO_STATE"]] = 0
    omem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]

    # 1. No collision & non-COLPF3 collisions (PF0|PF1|PF2) deal 0 damage and clear HITCLR each frame.
    #    The FIRST frame after game_enter also consumes the post-switch hazard grace
    #    (game_update step 0 writes an extra HITCLR before hazard_update runs).
    for i in range(10):
        prev_clr = gtia_state["hitclr_writes"]
        step_frame(p0=PF_COL_PF0 | PF_COL_PF1 | PF_COL_PF2, p1=PF_COL_PF2)
        assert gtia_state["hitclr_writes"] == prev_clr + (2 if i == 0 else 1)
        assert omem[labels["HERO_ENERGY"]] == e_max
        assert omem[labels["HAZARD_TIMER"]] == 0
    assert omem[labels["HAZARD_GRACE"]] == 0, "Grace must be consumed exactly once after game_enter"

    # 2. Continuous COLPF3 collision on P0PF drains HAZARD_DAMAGE every HAZARD_TICK_FRAMES frames
    for frame in range(1, tick_frames * 3 + 1):
        step_frame(p0=PF_COL_PF3, p1=0)
        expected_e = e_max - (frame // tick_frames) * dmg
        assert omem[labels["HERO_ENERGY"]] == expected_e, f"Frame {frame}: energy mismatch"

    # 3. Partial contact (tick_frames - 1 frames) followed by 1 safe frame resets timer (no damage)
    energy_before = omem[labels["HERO_ENERGY"]]
    for _ in range(tick_frames - 1):
        step_frame(p0=0, p1=PF_COL_PF3)
    assert omem[labels["HERO_ENERGY"]] == energy_before
    assert omem[labels["HAZARD_TIMER"]] == tick_frames - 1
    step_frame(p0=0, p1=0)
    assert omem[labels["HAZARD_TIMER"]] == 0
    assert omem[labels["HERO_ENERGY"]] == energy_before

    # 4. Pickup priority: even with hazard_timer == tick_frames-1 AND P0PF==PF_COL_PF3 latched,
    #    touching a COLPF3 pickable (p_tagless at 32,10, amount=0) must NOT hurt the hero!
    omem[labels["HAZARD_TIMER"]] = tick_frames - 1
    omem[labels["ZP_HERO_X"]] = 32 * 4 - labels["HERO_SPRITE_WIDTH_CC"]
    omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    prev_clr = gtia_state["hitclr_writes"]
    step_frame(p0=PF_COL_PF3, p1=PF_COL_PF3)
    assert omem[labels["HERO_ENERGY"]] == energy_before, "COLPF3 pickable frame must deal 0 hazard damage!"
    assert omem[labels["HAZARD_TIMER"]] == 0, "Pickup frame must reset hazard_timer"
    assert gtia_state["hitclr_writes"] >= prev_clr + 1, "Pickup frame must clear HITCLR"

    # 5. Room transition clears HITCLR & hazard_timer
    omem[labels["HAZARD_TIMER"]] = tick_frames - 1
    gtia_state["p0pf"] = PF_COL_PF3
    prev_clr = gtia_state["hitclr_writes"]
    omem[labels["ZP_ROOM_CHANGE_REQ"]] = labels["ROOM_EDGE_RIGHT"]
    run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert omem[labels["CUR_ROOM_ID"]] == 2
    assert omem[labels["HAZARD_TIMER"]] == 0
    assert gtia_state["hitclr_writes"] >= prev_clr + 1

    # 5b. Post-transition hazard grace: the first game_update after an accepted room
    #     switch flushes partial-frame phantom latches (mid-frame commit replays the
    #     Display List misaligned through the hero) with ZERO damage; contact
    #     accumulation then resumes from the very next frame.
    assert omem[labels["HAZARD_GRACE"]] == 1, "Accepted transition must arm hazard grace"
    omem[labels["ZP_HERO_X"]] = 4
    omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    omem[labels["ZP_HERO_STATE"]] = 0
    energy_before_5b = omem[labels["HERO_ENERGY"]]
    prev_clr = gtia_state["hitclr_writes"]
    step_frame(p0=PF_COL_PF3 | PF_COL_PF1, p1=PF_COL_PF3)  # phantom partial-frame latch
    assert omem[labels["HERO_ENERGY"]] == energy_before_5b, "Grace frame must deal 0 hazard damage"
    assert omem[labels["HAZARD_GRACE"]] == 0, "Grace must be consumed exactly once"
    assert omem[labels["HAZARD_TIMER"]] == 0
    assert gtia_state["hitclr_writes"] >= prev_clr + 1, "Grace frame must flush HITCLR"
    # Next frame: identical (now genuine) contact resumes cadence accumulation
    step_frame(p0=PF_COL_PF3, p1=0)
    if tick_frames == 1:
        # 1-frame cadence: first post-grace contact frame already damages & resets
        assert omem[labels["HERO_ENERGY"]] == energy_before_5b - dmg
        assert omem[labels["HAZARD_TIMER"]] == 0
    else:
        assert omem[labels["HERO_ENERGY"]] == energy_before_5b
        assert omem[labels["HAZARD_TIMER"]] == 1

    # 6. Cycle budget on non-pickup frame (pickups_update + hazard_update)
    omem[labels["CUR_ROOM_ID"]] = 1  # Room 1 has 7 pickables
    c_pick = _run_subroutine(mpu, labels["PICKUPS_UPDATE"])
    gtia_state["p0pf"] = 0
    gtia_state["p1pf"] = 0
    c_haz = _run_subroutine(mpu, labels["HAZARD_UPDATE"])
    assert c_pick + c_haz < 1200, f"Per-frame pickup+hazard cost too high: {c_pick}+{c_haz} cyc"

    # 7. Energy reaching 0 via COLPF3 hazard triggers STATE_GAME_OVER_FAILURE via game_leave
    omem[labels["CUR_ROOM_ID"]] = 2
    omem[labels["HERO_ENERGY"]] = 2 * dmg
    omem[labels["HAZARD_TIMER"]] = 0
    omem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]
    for i in range(tick_frames * 2 - 1):
        step_frame(p0=0, p1=PF_COL_PF3)
        assert omem[labels["ZP_NEXT_STATE"]] == labels["STATE_NONE"], f"Premature Game Over at frame {i+1}"
    # Final hazard tick drops energy to 0 -> Game Over!
    step_frame(p0=0, p1=PF_COL_PF3)
    assert omem[labels["HERO_ENERGY"]] == 0
    assert omem[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]


# ---------------------------------------------------------------------------
# 5. Animated pickables & local rectangle repair tests
# ---------------------------------------------------------------------------


def test_animated_pickable_compile_and_py65_runtime(tmp_path: Path) -> None:
    """Animated pickables compile cleanly and animate/collect independently per copy in py65."""
    mads = _find_mads()
    assert mads is not None, "MADS assembler required for animated pickable py65 test"

    proj_dir = tmp_path / "anim_pick"
    proj_dir.mkdir()
    _write_synthetic_png(proj_dir / "t.png", 5, 1)
    doc = {
        "version": 6,
        "tags": ["ammo"],
        "object_groups": [
            {
                "name": "g",
                "image": "t.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [{"name": "default", "colbk": 0, "colpf0": 1, "colpf1": 2, "colpf2": 3, "colpf3": 4}],
            }
        ],
        "objects": [
            {
                "id": 1,
                "name": "bg_tile",
                "group": "g",
                "tags": [],
                "non-blockable": True,
                "pickable": False,
                "colpf3": False,
                "animation_speed": 0,
                "frames": [{"x": 3, "y": 0, "w": 1, "h": 1}],
            },
            {
                "id": 2,
                "name": "spin_coin",
                "group": "g",
                "tags": ["ammo"],
                "non-blockable": True,
                "pickable": True,
                "colpf3": False,
                "animation_speed": 2,
                "frames": [{"x": 1, "y": 0, "w": 1, "h": 1}, {"x": 2, "y": 0, "w": 1, "h": 1}],
            },
        ],
        "rooms": [
            {
                "id": 1,
                "name": "R1",
                "pos": [0, 0],
                "row_groups": ["g"],
                "placed": [
                    {"object": 1, "x": 4, "y": 4},
                    {"object": 2, "x": 4, "y": 4, "amount": 5},
                    {"object": 2, "x": 10, "y": 4, "amount": 5},
                ],
            }
        ],
        "teleports": [],
        "start": {"room": 1, "x": 0, "y": 0},
    }
    yf = proj_dir / "anim_pick.yaml"
    yf.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    gen_dir = proj_dir / "gen"
    gen_dir.mkdir(exist_ok=True)
    res = compile_rooms(yf, out_dir=gen_dir)
    compile_hero_sprites(HERO_JSON, gen_dir)

    assert res.report.anim_count == 1
    assert res.report.pickup_count == 2

    harness = proj_dir / "harness.asm"
    harness.write_text(
        "\n".join(
            [
                f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'colors.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'zeropage.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms_defs.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_defs.asm').as_posix()}'",
                "STATE_TITLE_SCREEN      = 0",
                "STATE_INTRO             = 1",
                "STATE_GAME              = 2",
                "STATE_GAME_OVER_FAILURE = 3",
                "STATE_GAME_OVER_SUCCESS = 4",
                "STATE_NONE              = $FF",
                "SCREEN_VRAM             = $3000",
                "STATUS_LINE_VRAM        = $33C0",
                "hero_energy             = $33E8",
                "hero_ammo               = $33E9",
                "hero_ammo_lo            = hero_ammo",
                "hero_ammo_hi            = hero_ammo + 1",
                "status_tmp              = $33EB",
                "status_tmp2             = $33EC",
                "hazard_timer            = $33ED",
                "room_cur_pick_idx       = $33EE",
                "pickup_hx1              = $33EF",
                "pickup_hx2              = $33F0",
                "pickup_hy1              = $33F1",
                "pickup_hy2              = $33F2",
                "pickup_end_idx          = $33F3",
                "pickup_took_flag        = $33F4",
                "pickup_tmp              = $33F5",
                "hazard_grace            = $33F6",
                "hero_prev_up            = $33F7",
                "game_consol_prev        = $33F8",
                "sfx_shot_idx            = $33F9",
                "sfx_pickup_idx          = $33FA",
                "sfx_step_idx            = $33FB",
                "sfx_jump_idx            = $33FC",
                "hero_hurt_timer         = $33FD",
                "hero_hurt_phase         = $33FE",
                "hazard_enemy_timer      = $33FF",
                "ROOM_DLIST_LEN          = 36",
                "room_dlist              = $3440",
                "hero_jump_cooldown      = $3464",
                "hero_fall_start_y       = $3465",
                "cur_row_style           = $3468",
                "room_dli_style          = $3480",
                "room_dli_count          = $3498",
                "cur_room_id             = $3499",
                "PICKUP_BITMAP_CAP       = 1",
                "pickup_collected_bits   = $349A",
                "title_charset_2         = $4800",
                "GAME_FONT_GLYPH_OFFSET  = 46",
                "GAME_FONT_GLYPH_COUNT   = 82",
                "ANIM_STATE_CAP          = MAX_ROOM_ANIMS",
                "ANIM_SLOT_CAP           = MAX_ROOM_FORM1_SLOTS",
                "    .if ANIM_SLOT_CAP == 0",
                "ANIM_SLOT_CAP           = 1",
                "    .endif",
                "anim_room_count         = $34E0",
                "anim_st_id              = anim_room_count + 1",
                "anim_st_cnt             = anim_st_id + ANIM_STATE_CAP",
                "anim_st_frame           = anim_st_cnt + ANIM_STATE_CAP",
                "anim_st_vis             = anim_st_frame + ANIM_STATE_CAP",
                "anim_st_pend            = anim_st_vis + ANIM_STATE_CAP",
                "anim_st_pos             = anim_st_pend + ANIM_STATE_CAP",
                "anim_st_sbase           = anim_st_pos + ANIM_STATE_CAP",
                "anim_st_rep             = anim_st_sbase + ANIM_STATE_CAP",
                "anim_slot_cur           = anim_st_rep + ANIM_STATE_CAP",
                "room_block_map          = $3700",
                "room_ladder_map         = $3778",
                "PMG_BASE                = $3800",
                "PMG_MISSILES            = PMG_BASE + $300",
                "PMG_P0                  = PMG_BASE + $400",
                "PMG_P1                  = PMG_BASE + $500",
                "PMG_P2                  = PMG_BASE + $600",
                "PMG_P3                  = PMG_BASE + $700",
                "    org $2000",
                "main_stub rts",
                "wait_frame rts",
                "room_dli_handler",
                "    rti",
                "game_vbi_deferred",
                "    jmp XITVBV",
                "ROOMS_ALIGN_CHARSETS = 1",
                "    org $6000",
                f"    icl '{(gen_dir / 'charsets.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'styles.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'objects.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'teleports.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'animations.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_sprites.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine' / 'room.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine' / 'anim.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine' / 'status.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine' / 'pickups.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine' / 'sfx.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine' / 'hero.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'scenes' / 'game.asm').as_posix()}'",
                "    run main_stub",
            ]
        ),
        encoding="utf-8",
    )

    xex = proj_dir / "anim_pick.xex"
    lab = proj_dir / "anim_pick.lab"
    proc = subprocess.run([str(mads), str(harness), f"-o:{xex}", f"-t:{lab}"], capture_output=True, text=True)
    assert proc.returncode == 0, f"MADS failed:\n{proc.stdout}\n{proc.stderr}"

    labels = _parse_labels(lab)
    mem = bytearray(65536)
    _load_xex(xex, mem)
    mpu = MPU(memory=mem)
    mpu.reset()

    _run_subroutine(mpu, labels["GAME_ENTER"])

    vram = labels["SCREEN_VRAM"]
    cell_a = vram + 4 * 40 + 4
    cell_b = vram + 4 * 40 + 10
    coin_code = mem[cell_a]
    assert coin_code != 0
    assert mem[cell_b] == coin_code
    assert mem[labels["ZP_ANIM_ACTIVE"]] == 1

    # Dedicated slot glyph in charset_g RAM toggles from frame 0 -> frame 1 after animation_speed=2 ticks
    chbase = labels["CHARSET_G"]
    slot_addr = chbase + (coin_code & 0x7F) * 8
    frame0_glyph = bytes(mem[slot_addr : slot_addr + 8])
    _run_subroutine(mpu, labels["ANIM_TICK"])
    _run_subroutine(mpu, labels["ANIM_TICK"])
    frame1_glyph = bytes(mem[slot_addr : slot_addr + 8])
    assert frame1_glyph != frame0_glyph, "Animated pickable slot must advance to frame 1"

    # Collect copy A at (4,4) over bg_tile: repairs (4,4) to bg_tile code while copy B keeps animating
    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    mem[labels["ZP_HERO_X"]] = 4 * 4
    mem[labels["ZP_HERO_Y"]] = pf_top + 4 * 8
    _run_subroutine(mpu, labels["PICKUPS_UPDATE"])
    assert mem[labels["PICKUP_TOOK_FLAG"]] == 1
    assert mem[labels["HERO_AMMO_LO"]] == 5
    bg_code = mem[cell_a]
    assert bg_code != 0 and bg_code != coin_code, "Collected copy A must reveal bg_tile underneath"
    assert mem[cell_b] == coin_code, "Uncollected copy B must remain on screen with animated slot code"
    assert mem[labels["ZP_ANIM_ACTIVE"]] == 1

    # Animation continues cleanly for remaining copy B and wraps back to frame 0
    _run_subroutine(mpu, labels["ANIM_TICK"])
    _run_subroutine(mpu, labels["ANIM_TICK"])
    assert bytes(mem[slot_addr : slot_addr + 8]) == frame0_glyph
    assert mem[cell_a] == bg_code
    assert mem[cell_b] == coin_code

    # Collect copy B at (10,4) on open floor: clears (10,4) to 0, further ticks leave VRAM untouched
    mem[labels["ZP_HERO_X"]] = 10 * 4
    mem[labels["ZP_HERO_Y"]] = pf_top + 4 * 8
    _run_subroutine(mpu, labels["PICKUPS_UPDATE"])
    assert mem[labels["PICKUP_TOOK_FLAG"]] == 1
    assert mem[labels["HERO_AMMO_LO"]] == 10
    assert mem[cell_b] == 0
    _run_subroutine(mpu, labels["ANIM_TICK"])
    _run_subroutine(mpu, labels["ANIM_TICK"])
    assert mem[cell_a] == bg_code
    assert mem[cell_b] == 0


def test_py65_rect_repair_equivalence_all_live_rooms_and_cycle_budget() -> None:
    """For every room & pickable copy in funky_koval.xex (derived dynamically), room_redraw_rect == full room_draw."""
    live_xex = ROOT_DIR / "funky_koval.xex"
    live_lab = ROOT_DIR / "gen" / "main.lab"
    assert live_xex.exists() and live_lab.exists(), "Run 'make xex' first."
    labels = _parse_labels(live_lab)

    def fresh_emu() -> tuple[MPU, bytearray]:
        m = bytearray(65536)
        _load_xex(live_xex, m)
        cpu = MPU(memory=m)
        cpu.reset()
        return cpu, m

    mpu_rect, mem_rect = fresh_emu()
    mpu_ref, mem_ref = fresh_emu()

    vram = labels["SCREEN_VRAM"]
    bmap = labels["ROOM_BLOCK_MAP"]
    lmap = labels["ROOM_LADDER_MAP"]
    bits_addr = labels["PICKUP_COLLECTED_BITS"]
    bits_cap = labels["PICKUP_BITMAP_CAP"]
    room_max_id = labels["ROOM_MAX_ID"]
    worst_cycles = 0
    tested_pickables = 0

    for rid in range(1, room_max_id + 1):
        p_start = mem_rect[labels["ROOM_PICKUP_START"] + rid]
        p_cnt = mem_rect[labels["ROOM_PICKUP_COUNT"] + rid]
        if p_cnt == 0:
            continue

        # Reset bitmap and draw full room in mem_rect
        for b in range(bits_cap):
            mem_rect[bits_addr + b] = 0
            mem_ref[bits_addr + b] = 0
        mpu_rect.x = rid
        run_subroutine(mpu_rect, labels["ROOM_DRAW"])

        # Collect every pickable in this room sequentially via room_redraw_rect and verify byte-exact parity!
        for p_idx in range(p_start, p_start + p_cnt):
            tested_pickables += 1
            col = mem_rect[labels["PICKUP_X1"] + p_idx] >> 2
            col2 = mem_rect[labels["PICKUP_X2"] + p_idx] >> 2
            row = mem_rect[labels["PICKUP_Y1"] + p_idx] >> 3
            row2 = mem_rect[labels["PICKUP_Y2"] + p_idx] >> 3
            w = col2 - col
            h = row2 - row

            # Mark collected in both emulators
            mpu_rect.x = p_idx
            run_subroutine(mpu_rect, labels["PICKUP_MARK_COLLECTED"])
            mpu_ref.x = p_idx
            run_subroutine(mpu_ref, labels["PICKUP_MARK_COLLECTED"])

            # Repair ONLY [col..col2-1] x [row..row2-1] in mem_rect
            mem_rect[labels["RECT_X"]] = col
            mem_rect[labels["RECT_Y"]] = row
            mem_rect[labels["RECT_W"]] = w
            mem_rect[labels["RECT_H"]] = h
            mpu_rect.x = rid
            cyc = run_subroutine(mpu_rect, labels["ROOM_REDRAW_RECT"])
            worst_cycles = max(worst_cycles, cyc)

            # Fresh full room_draw in mem_ref
            mpu_ref.x = rid
            run_subroutine(mpu_ref, labels["ROOM_DRAW"])

            assert mem_rect[vram : vram + 960] == mem_ref[vram : vram + 960], (
                f"SCREEN_VRAM mismatch on room {rid}, pickable {p_idx} rect ({col},{row},{w},{h})"
            )
            assert mem_rect[bmap : bmap + 120] == mem_ref[bmap : bmap + 120], (
                f"room_block_map mismatch on room {rid}, pickable {p_idx}"
            )
            assert mem_rect[lmap : lmap + 120] == mem_ref[lmap : lmap + 120], (
                f"room_ladder_map mismatch on room {rid}, pickable {p_idx}"
            )

    assert tested_pickables == labels["PICKUP_COUNT"]
    # Worst-case repair must fit comfortably in a single PAL frame together with hero_update (~2100 cyc)
    assert worst_cycles < 12_000, f"room_redraw_rect worst-case cycle cost too high: {worst_cycles}"


def test_py65_rect_repair_synthetic_edge_cases_and_no_out_of_bounds_writes(tmp_path: Path) -> None:
    """Verify overlapping/ladder/repeat/edge-of-screen pickables, sequential collection, and zero out-of-rect writes."""
    mads = _find_mads()
    assert mads is not None

    proj_dir = tmp_path / "rect_edges"
    proj_dir.mkdir()
    _write_synthetic_png(proj_dir / "t.png", 8, 2)

    # Objects:
    #  1: big_bg (NB, non-pickable) 4x4 — extends OUTSIDE pickable rect on all 4 sides
    #  2: ladder (NB, tag=ladder) 2x4 — sits UNDER pickable to test ladder VRAM & map restoration
    #  3: floor (blockable) 1x1
    #  4: pick_blk (blockable, pickable, tag=energy) 2x2
    #  5: pick_nb_a (NB, pickable, tag=ammo) 2x2 — overlaps pick_nb_b and ladder!
    #  6: pick_nb_b (NB, pickable, tag=ammo) 1x1 — overlaps pick_nb_a, also placed at all 4 screen corners + repeat-xy
    doc: dict[str, Any] = {
        "version": 6,
        "tags": ["ladder", "energy", "ammo"],
        "object_groups": [
            {
                "name": "g",
                "image": "t.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [{"name": "default", "colbk": 0, "colpf0": 10, "colpf1": 20, "colpf2": 30, "colpf3": 40}],
            }
        ],
        "objects": [
            {"id": 1, "name": "big_bg", "group": "g", "tags": [], "non-blockable": True, "pickable": False, "colpf3": False, "animation_speed": 0, "frames": [{"x": 1, "y": 0, "w": 3, "h": 2}]},
            {"id": 2, "name": "lad", "group": "g", "tags": ["ladder"], "non-blockable": True, "pickable": False, "colpf3": False, "animation_speed": 0, "frames": [{"x": 4, "y": 0, "w": 2, "h": 2}]},
            {"id": 3, "name": "wall", "group": "g", "tags": [], "non-blockable": False, "pickable": False, "colpf3": False, "animation_speed": 0, "frames": [{"x": 6, "y": 0, "w": 1, "h": 1}]},
            {"id": 4, "name": "pick_blk", "group": "g", "tags": ["energy"], "non-blockable": False, "pickable": True, "colpf3": True, "animation_speed": 0, "frames": [{"x": 1, "y": 1, "w": 2, "h": 1}]},
            {"id": 5, "name": "pick_nb_a", "group": "g", "tags": ["ammo"], "non-blockable": True, "pickable": True, "colpf3": False, "animation_speed": 0, "frames": [{"x": 3, "y": 1, "w": 2, "h": 1}]},
            {"id": 6, "name": "pick_nb_b", "group": "g", "tags": ["ammo"], "non-blockable": True, "pickable": True, "colpf3": True, "animation_speed": 0, "frames": [{"x": 7, "y": 0, "w": 1, "h": 1}]},
        ],
        "rooms": [
            {
                "id": 1,
                "name": "R_EDGE",
                "pos": [0, 0],
                "row_groups": ["g"],
                "placed": [
                    # Background spanning (9..11, 9..10) — partially outside pick_blk at (10..11, 10)
                    {"object": 1, "x": 9, "y": 9},
                    # Ladder spanning (10..11, 10..11) — directly under pick_blk!
                    {"object": 2, "x": 10, "y": 10},
                    # Adjacent solid wall at (12, 10) right next to pick_blk (same map byte!)
                    {"object": 3, "x": 12, "y": 10},
                    # Blockable pickable at (10, 10) over big_bg + ladder, adjacent to wall
                    {"object": 4, "x": 10, "y": 10, "amount": 20},
                    # Overlapping NB pickables at (18, 8) and (19, 8) over ladder
                    {"object": 2, "x": 18, "y": 8},
                    {"object": 5, "x": 18, "y": 8, "amount": 5},
                    {"object": 6, "x": 19, "y": 8, "amount": 7},
                    # Repeated 2x2 NB pickables at (25, 14)
                    {"object": 6, "x": 25, "y": 14, "repeat-xy": [2, 2], "amount": 3},
                    # All 4 screen corners!
                    {"object": 6, "x": 0, "y": 0, "amount": 1},
                    {"object": 6, "x": 39, "y": 0, "amount": 1},
                    {"object": 6, "x": 0, "y": 23, "amount": 1},
                    {"object": 6, "x": 39, "y": 23, "amount": 1},
                ],
            }
        ],
        "teleports": [],
        "start": {"room": 1, "x": 2, "y": 2},
    }

    yf = proj_dir / "rooms.yaml"
    yf.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    gen_dir = proj_dir / "gen"
    gen_dir.mkdir(exist_ok=True)
    compile_rooms(yf, out_dir=gen_dir)

    harness = proj_dir / "h.asm"
    harness.write_text(
        "\n".join(
            [
                f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'colors.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'zeropage.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms_defs.asm').as_posix()}'",
                "SCREEN_VRAM = $3000",
                "STATUS_LINE_VRAM = $33C0",
                "room_dlist = $3440",
                "cur_row_style = $3468",
                "room_dli_style = $3480",
                "room_dli_count = $3498",
                "cur_room_id = $3499",
                "pickup_collected_bits = $349A",
                "rect_x = $3580",
                "rect_y = $3581",
                "rect_w = $3582",
                "rect_h = $3583",
                "rect_x2 = $3584",
                "rect_y2 = $3585",
                "rect_mode = $3586",
                "rect_col_lo = $3587",
                "rect_col_hi = $3588",
                "rect_buf_row = $3589",
                "rect_repair_buf = $358A",
                "title_charset_2 = $4800",
                "GAME_FONT_GLYPH_OFFSET = 46",
                "GAME_FONT_GLYPH_COUNT = 82",
                "room_block_map = $3700",
                "room_ladder_map = $3778",
                "    org $6000",
                f"    icl '{(gen_dir / 'charsets.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'styles.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'objects.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/room.asm').as_posix()}'",
                "",
            ]
        ),
        encoding="utf-8",
    )
    xex = proj_dir / "h.xex"
    lab = proj_dir / "h.lab"
    proc = subprocess.run([str(mads), str(harness), f"-o:{xex}", f"-t:{lab}"], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"MADS failed:\n{proc.stdout}\n{proc.stderr}"
    labels = _parse_labels(lab)

    # Observable memory for out-of-bounds VRAM write tracking
    omem = ObservableMemory(subject=bytearray(65536))
    _load_xex(xex, omem)
    mpu = MPU(memory=omem)
    mpu.reset()

    ref_mem = bytearray(65536)
    _load_xex(xex, ref_mem)
    mpu_ref = MPU(memory=ref_mem)
    mpu_ref.reset()

    vram = labels["SCREEN_VRAM"]
    bmap = labels["ROOM_BLOCK_MAP"]
    lmap = labels["ROOM_LADDER_MAP"]

    vram_writes: list[int] = []
    tracking = {"on": False}

    def on_vram_write(addr: int, _val: int) -> None:
        if tracking["on"]:
            vram_writes.append(addr - vram)

    omem.subscribe_to_write(range(vram, vram + 960), on_vram_write)

    mpu.x = 1
    run_subroutine(mpu, labels["ROOM_DRAW"])

    p_cnt = omem[labels["ROOM_PICKUP_COUNT"] + 1]
    assert p_cnt == labels["PICKUP_COUNT"]

    # Collect EVERY pickable one by one in order; assert exact equivalence AND zero out-of-rect writes!
    for p_idx in range(p_cnt):
        col = omem[labels["PICKUP_X1"] + p_idx] >> 2
        col2 = omem[labels["PICKUP_X2"] + p_idx] >> 2
        row = omem[labels["PICKUP_Y1"] + p_idx] >> 3
        row2 = omem[labels["PICKUP_Y2"] + p_idx] >> 3
        w = col2 - col
        h = row2 - row
        allowed_offsets = {r * 40 + c for r in range(row, row2) for c in range(col, col2)}

        before_vram = bytes(omem[vram + i] for i in range(960))
        before_bmap = bytes(omem[bmap + i] for i in range(120))
        before_lmap = bytes(omem[lmap + i] for i in range(120))

        mpu.x = p_idx
        run_subroutine(mpu, labels["PICKUP_MARK_COLLECTED"])
        mpu_ref.x = p_idx
        run_subroutine(mpu_ref, labels["PICKUP_MARK_COLLECTED"])

        vram_writes.clear()
        omem[labels["RECT_X"]] = col
        omem[labels["RECT_Y"]] = row
        omem[labels["RECT_W"]] = w
        omem[labels["RECT_H"]] = h
        tracking["on"] = True
        mpu.x = 1
        run_subroutine(mpu, labels["ROOM_REDRAW_RECT"])
        tracking["on"] = False

        # 1. Zero VRAM writes outside the rectangle!
        bad_writes = [off for off in vram_writes if off not in allowed_offsets]
        assert bad_writes == [], f"Out-of-rect VRAM writes for pickable {p_idx}: {bad_writes}"
        for off in range(960):
            if off not in allowed_offsets:
                assert omem[vram + off] == before_vram[off]

        # 2. Zero block/ladder map bit changes outside the rectangle!
        for r in range(24):
            for c in range(40):
                if (r * 40 + c) not in allowed_offsets:
                    bi = r * 5 + (c >> 3)
                    mask = 0x80 >> (c & 7)
                    assert (omem[bmap + bi] & mask) == (before_bmap[bi] & mask), (
                        f"Out-of-rect block map bit changed at ({c},{r}) for pickable {p_idx}"
                    )
                    assert (omem[lmap + bi] & mask) == (before_lmap[bi] & mask), (
                        f"Out-of-rect ladder map bit changed at ({c},{r}) for pickable {p_idx}"
                    )

        # 3. Byte-exact equivalence with fresh full room_draw!
        mpu_ref.x = 1
        run_subroutine(mpu_ref, labels["ROOM_DRAW"])
        assert bytes(omem[vram + i] for i in range(960)) == bytes(ref_mem[vram : vram + 960])
        assert bytes(omem[bmap + i] for i in range(120)) == bytes(ref_mem[bmap : bmap + 120])
        assert bytes(omem[lmap + i] for i in range(120)) == bytes(ref_mem[lmap : lmap + 120])

    # Confirm ladder under (10..11, 10) and adjacent wall at (12, 10) survived all pickups!
    assert _is_cell_blocked(omem, labels, 12, 10)
    assert not _is_cell_blocked(omem, labels, 10, 10)
    lad_byte = omem[lmap + 10 * 5 + (10 >> 3)]
    assert (lad_byte & (0x80 >> (10 & 7))) != 0


def test_py65_pickup_path_never_touches_display_registers_or_anim_state(tmp_path: Path) -> None:
    """Verify pickup frame in game_update never writes SDMCTL/DMACTL/NMIEN/DLIST/VDSLST/VVBLKD/zp_anim_active."""
    xex, lab, _doc, _expected = _build_synthetic_pickup_xex(tmp_path)
    omem = ObservableMemory(subject=bytearray(65536))
    _load_xex(xex, omem)
    labels = _parse_labels(lab)
    mpu = MPU(memory=omem)
    mpu.reset()

    watched_addrs = {
        0x022F: "SDMCTL",
        0xD400: "DMACTL",
        0xD40E: "NMIEN",
        0xD402: "DLISTL",
        0xD403: "DLISTH",
        0x0230: "SDLSTL",
        0x0231: "SDLSTH",
        0x0200: "VDSLST_LO",
        0x0201: "VDSLST_HI",
        0x0224: "VVBLKD_LO",
        0x0225: "VVBLKD_HI",
        labels["ZP_ANIM_ACTIVE"]: "zp_anim_active",
        labels["ZP_ANIM_PENDING"]: "zp_anim_pending",
    }
    forbidden_writes: list[tuple[str, int]] = []
    armed = {"on": False}

    def on_forbidden(addr: int, val: int) -> None:
        if armed["on"]:
            forbidden_writes.append((watched_addrs[addr], val))

    omem.subscribe_to_write(list(watched_addrs.keys()), on_forbidden)

    run_subroutine(mpu, labels["GAME_ENTER"])

    # Simulate an active animation in the room so we confirm zp_anim_active stays 1 untouched
    omem[labels["ZP_ANIM_ACTIVE"]] = 1
    omem[labels["ZP_ANIM_PENDING"]] = 0

    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    hero_w = labels["HERO_SPRITE_WIDTH_CC"]
    hero_x = 10 * 4 - hero_w
    hero_y = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    omem[labels["ZP_HERO_X"]] = hero_x
    omem[labels["ZP_HERO_Y"]] = hero_y
    omem[labels["ZP_HERO_STATE"]] = 0  # STANDING
    omem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    omem[labels["ZP_FIRE_PRESSED"]] = 0
    omem[labels["ZP_TRIG_CURR"]] = 1
    omem[P0PF] = 0
    omem[P1PF] = 0

    # Reduce energy so pickup changes energy too
    mpu.a = 30
    run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
    e_before = omem[labels["HERO_ENERGY"]]

    armed["on"] = True
    cyc = run_subroutine(mpu, labels["GAME_UPDATE"])
    armed["on"] = False

    assert omem[labels["PICKUP_TOOK_FLAG"]] == 1, "Expected pickup to trigger"
    assert omem[labels["HERO_ENERGY"]] == e_before + 25
    assert forbidden_writes == [], f"Pickup path touched forbidden display/anim registers: {forbidden_writes}"
    assert omem[labels["ZP_ANIM_ACTIVE"]] == 1
    assert omem[labels["ZP_HERO_X"]] == hero_x
    assert omem[labels["ZP_HERO_Y"]] == hero_y
    assert omem[labels["ZP_HERO_STATE"]] == 0
    assert cyc < 15_000, f"Full pickup frame (hero_update + pickups_update + rect repair) too slow: {cyc} cyc"


def test_py65_pickup_sfx_all_kinds_retrigger_max_cap_and_silence(tmp_path: Path) -> None:
    """Verify CH3 pickup SFX on energy/ammo/both/tagless/repeat/max-capped pickups, multi-pickup, retrigger, hazard silence, and revisit silence."""
    xex, lab, _doc, _expected = _build_synthetic_pickup_xex(tmp_path)
    raw_mem = bytearray(65536)
    _load_xex(xex, raw_mem)
    labels = _parse_labels(lab)
    om = ObservableMemory(subject=raw_mem)
    mpu = MPU(memory=om)
    mpu.reset()

    audf1, audc1 = 0xD200, 0xD201
    audf2, audc2 = 0xD202, 0xD203
    audf3, audc3 = 0xD204, 0xD205
    audf4, audc4 = 0xD206, 0xD207
    audctl = 0xD208
    pokey_addrs = [audf1, audc1, audf2, audc2, audf3, audc3, audf4, audc4, audctl]
    pokey_writes: list[tuple[int, int]] = []
    om.subscribe_to_write(pokey_addrs, lambda addr, val: pokey_writes.append((addr, val)))

    p_len = labels["SFX_PICKUP_LEN"]
    exp_freq = list(raw_mem[labels["SFX_PICKUP_FREQ"] : labels["SFX_PICKUP_FREQ"] + p_len])
    exp_ctl = list(raw_mem[labels["SFX_PICKUP_CTL"] : labels["SFX_PICKUP_CTL"] + p_len])

    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    hero_w = labels["HERO_SPRITE_WIDTH_CC"]
    hero_y = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]

    def step_frame(*, p0pf: int = 0) -> None:
        om[labels["ZP_JOY_CURR"]] = JOY_CENTRE
        om[labels["ZP_FIRE_PRESSED"]] = 0
        om[labels["ZP_TRIG_CURR"]] = 1
        om[P0PF] = p0pf
        om[P1PF] = 0
        _run_subroutine(mpu, labels["GAME_UPDATE"])

    def assert_full_envelope_from_step0() -> None:
        assert pokey_writes == [(audf3, exp_freq[0]), (audc3, exp_ctl[0])]
        for step in range(1, p_len):
            pokey_writes.clear()
            step_frame()
            assert pokey_writes == [(audf3, exp_freq[step]), (audc3, exp_ctl[step])]
        assert om[audc3] == 0
        assert om[labels["SFX_PICKUP_IDX"]] == 0
        pokey_writes.clear()
        step_frame()
        assert pokey_writes == []

    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert om[labels["HERO_ENERGY"]] == labels["HERO_ENERGY_MAX"]

    # 1. Idle frame + COLPF3 non-pickable hazard touch -> 0 POKEY writes
    pokey_writes.clear()
    step_frame()
    assert pokey_writes == []
    step_frame(p0pf=PF_COL_PF3)
    assert pokey_writes == []
    # Restore energy to MAX=100 so next pickup tests "energy already 100"
    om[labels["HERO_ENERGY"]] = labels["HERO_ENERGY_MAX"]

    # 2. Blockable energy pickup at (10,10) when energy is ALREADY 100 -> sound still plays
    pokey_writes.clear()
    om[labels["ZP_HERO_X"]] = 10 * 4 - hero_w
    om[labels["ZP_HERO_Y"]] = hero_y
    om[labels["ZP_HERO_STATE"]] = 0
    step_frame()
    assert_full_envelope_from_step0()

    # 3. Multiple repeat-xy ammo pickups at (20,10)..(21,11) collected in SAME frame -> starts once
    pokey_writes.clear()
    om[labels["ZP_HERO_X"]] = 20 * 4
    step_frame()
    assert _read_ammo(om, labels) == 60
    assert_full_envelope_from_step0()

    # 4. Non-blockable both-tags pickup at (26,11) while ammo is already at max (999) & energy=100,
    #    then mid-envelope collect blockable tagless (key) pickup at (32,10) -> restarts from step 0!
    om[labels["HERO_AMMO_LO"]] = 999 & 0xFF
    om[labels["HERO_AMMO_HI"]] = 999 >> 8
    pokey_writes.clear()
    om[labels["ZP_HERO_X"]] = 26 * 4
    step_frame()
    assert pokey_writes == [(audf3, exp_freq[0]), (audc3, exp_ctl[0])]
    pokey_writes.clear()
    step_frame()
    assert pokey_writes == [(audf3, exp_freq[1]), (audc3, exp_ctl[1])]

    # Now collect tagless (key) pickup at (32,10) on step 2 -> restarts from step 0
    pokey_writes.clear()
    om[labels["ZP_HERO_X"]] = 32 * 4 - hero_w
    step_frame()
    assert_full_envelope_from_step0()

    # 5. Revisit room 1 after switching to room 2 -> already-collected pickables produce 0 POKEY writes
    om[labels["ZP_ROOM_CHANGE_REQ"]] = 2  # ROOM_EDGE_RIGHT -> room 2
    _run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert om[labels["CUR_ROOM_ID"]] == 2
    om[labels["ZP_ROOM_CHANGE_REQ"]] = 1  # ROOM_EDGE_LEFT -> back to room 1
    _run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert om[labels["CUR_ROOM_ID"]] == 1
    pokey_writes.clear()
    om[labels["ZP_HERO_X"]] = 10 * 4 - hero_w
    step_frame()
    om[labels["ZP_HERO_X"]] = 20 * 4
    step_frame()
    om[labels["ZP_HERO_X"]] = 26 * 4
    step_frame()
    om[labels["ZP_HERO_X"]] = 32 * 4 - hero_w
    step_frame()
    assert pokey_writes == []


def test_py65_ammo_pickup_enables_shooting_next_frame_only(tmp_path: Path) -> None:
    """Same-frame pickup+FIRE does not shoot (hero_update precedes pickups_update); next frame shoots."""
    xex, lab, _doc, _expected = _build_synthetic_pickup_xex(tmp_path)
    mem = bytearray(65536)
    _load_xex(xex, mem)
    labels = _parse_labels(lab)
    mpu = MPU(memory=mem)
    mpu.reset()

    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert _read_ammo(mem, labels) == 0

    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    hero_y = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]

    # Frame N: hero overlaps ammo pickup at (20,10)..(21,11) AND presses FIRE on the same frame
    mem[labels["ZP_HERO_X"]] = 20 * 4
    mem[labels["ZP_HERO_Y"]] = hero_y
    mem[labels["ZP_HERO_STATE"]] = 0
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    mem[labels["ZP_FIRE_PRESSED"]] = 1
    mem[labels["ZP_TRIG_CURR"]] = 0
    mem[P0PF] = 0
    mem[P1PF] = 0
    _run_subroutine(mpu, labels["GAME_UPDATE"])

    # hero_update ran before pickups_update: ammo was 0, so no shot on frame N, FIRE consumed, ammo collected
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["SFX_SHOT_IDX"]] == 0
    assert mem[labels["ZP_FIRE_PRESSED"]] == 0
    assert _read_ammo(mem, labels) == 60

    # Frame N+1: fresh FIRE now shoots and decrements ammo 60 -> 59
    mem[labels["ZP_FIRE_PRESSED"]] = 1
    _run_subroutine(mpu, labels["GAME_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SHOOTING"]
    assert mem[labels["SFX_SHOT_IDX"]] != 0
    assert _read_ammo(mem, labels) == 59


# ---------------------------------------------------------------------------
# 6. Hero-Enemy P0PL/P1PL Collision Damage, Unified HITCLR & Validation
# ---------------------------------------------------------------------------


def test_py65_enemy_contact_cadence_reset_simultaneous_and_game_over(tmp_path: Path) -> None:
    """Verify P0PL/P1PL enemy contact: no-contact, self-overlap ignored, cadence, simultaneous COLPF3+enemy, pickup+enemy, room/game reset, fell-out guard, and Game Over."""
    xex, lab, _doc, _expected = _build_synthetic_pickup_xex(tmp_path)
    omem = ObservableMemory(subject=bytearray(65536))
    _load_xex(xex, omem)
    labels = _parse_labels(lab)

    gtia_state = {"p0pf": 0, "p1pf": 0, "p0pl": 0, "p1pl": 0, "hitclr_writes": 0}

    omem.subscribe_to_read([P0PF], lambda _a: gtia_state["p0pf"])
    omem.subscribe_to_read([P1PF], lambda _a: gtia_state["p1pf"])
    omem.subscribe_to_read([P0PL], lambda _a: gtia_state["p0pl"])
    omem.subscribe_to_read([P1PL], lambda _a: gtia_state["p1pl"])

    def write_hitclr(_addr: int, _val: int) -> None:
        gtia_state["hitclr_writes"] += 1
        gtia_state["p0pf"] = 0
        gtia_state["p1pf"] = 0
        gtia_state["p0pl"] = 0
        gtia_state["p1pl"] = 0

    omem.subscribe_to_write([HITCLR], write_hitclr)

    mpu = MPU(memory=omem)
    mpu.reset()

    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    e_max = labels["HERO_ENERGY_MAX"]
    e_dmg = labels["HAZARD_ENEMY_DAMAGE"]
    h_dmg = labels["HAZARD_DAMAGE"]
    e_tick = labels["HAZARD_ENEMY_TICK_FRAMES"]

    def step_frame(p0pf: int = 0, p1pf: int = 0, p0pl: int = 0, p1pl: int = 0) -> int:
        gtia_state["p0pf"] = p0pf
        gtia_state["p1pf"] = p1pf
        gtia_state["p0pl"] = p0pl
        gtia_state["p1pl"] = p1pl
        omem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
        omem[labels["ZP_FIRE_PRESSED"]] = 0
        omem[labels["ZP_TRIG_CURR"]] = 1
        return _run_subroutine(mpu, labels["GAME_UPDATE"])

    # 1. game_enter clears HITCLR and resets hazard_enemy_timer
    omem[labels["HAZARD_ENEMY_TIMER"]] = 7
    gtia_state["p0pl"] = PL_COL_P2
    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert omem[labels["HAZARD_ENEMY_TIMER"]] == 0
    assert gtia_state["p0pl"] == 0

    # Place hero on safe floor spot
    omem[labels["ZP_HERO_X"]] = 4
    omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    omem[labels["ZP_HERO_STATE"]] = 0
    omem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]

    # Grace frame consumes P0PL/P0PF without damage
    step_frame(p0pl=PL_COL_P2, p1pl=PL_COL_P3)
    assert omem[labels["HERO_ENERGY"]] == e_max
    assert omem[labels["HAZARD_ENEMY_TIMER"]] == 0

    # 2. No contact & hero self-overlap (P0 vs P1) deal 0 damage and issue HITCLR exactly once/frame
    for _ in range(5):
        prev_clr = gtia_state["hitclr_writes"]
        step_frame(p0pl=PL_COL_P1, p1pl=PL_COL_P0)
        assert gtia_state["hitclr_writes"] == prev_clr + 1
        assert omem[labels["HERO_ENERGY"]] == e_max
        assert omem[labels["HAZARD_ENEMY_TIMER"]] == 0

    # 3. Continuous P2/P3 contact drains HAZARD_ENEMY_DAMAGE every HAZARD_ENEMY_TICK_FRAMES
    for frame in range(1, e_tick * 3 + 1):
        p0 = PL_COL_P2 if (frame % 2 == 1) else 0
        p1 = PL_COL_P3 if (frame % 2 == 0) else 0
        step_frame(p0pl=p0, p1pl=p1)
        assert omem[labels["HERO_ENERGY"]] == e_max - (frame // e_tick) * e_dmg

    # 4. Simultaneous COLPF3 hazard + enemy contact: both apply additively, single HITCLR!
    if labels["HAZARD_TICK_FRAMES"] == 1 and e_tick == 1:
        omem[labels["HERO_ENERGY"]] = 20
        prev_clr = gtia_state["hitclr_writes"]
        step_frame(p0pf=PF_COL_PF3, p0pl=PL_COL_P2)
        assert gtia_state["hitclr_writes"] == prev_clr + 1, "Must issue HITCLR exactly once per frame"
        assert omem[labels["HERO_ENERGY"]] == 20 - h_dmg - e_dmg

    # 5. Pickup frame + enemy contact: pickup skips COLPF3 hazard, but enemy contact still applies, single HITCLR
    if e_tick == 1:
        omem[labels["HERO_ENERGY"]] = 30
        omem[labels["HAZARD_TIMER"]] = 0
        omem[labels["ZP_HERO_X"]] = 32 * 4 - labels["HERO_SPRITE_WIDTH_CC"]  # p_tagless at (32,10), amount=0
        omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
        prev_clr = gtia_state["hitclr_writes"]
        step_frame(p0pf=PF_COL_PF3, p0pl=PL_COL_P3)
        assert gtia_state["hitclr_writes"] == prev_clr + 1
        assert omem[labels["HERO_ENERGY"]] == 30 - e_dmg

    # 6. Room transition resets hazard_enemy_timer and clears HITCLR
    omem[labels["ZP_HERO_X"]] = 4
    omem[labels["HAZARD_ENEMY_TIMER"]] = 3
    gtia_state["p0pl"] = PL_COL_P2
    omem[labels["ZP_ROOM_CHANGE_REQ"]] = labels["ROOM_EDGE_RIGHT"]
    _run_subroutine(mpu, labels["GAME_TRY_ROOM_TRANSITION"])
    assert omem[labels["CUR_ROOM_ID"]] == 2
    assert omem[labels["HAZARD_ENEMY_TIMER"]] == 0
    assert gtia_state["p0pl"] == 0
    # Consume post-transition grace
    step_frame(p0pl=PL_COL_P2)
    assert omem[labels["HAZARD_ENEMY_TIMER"]] == 0

    # 7. Hero falling out (zp_hero_fell_out != 0) skips enemy damage and transitions to Game Over
    omem[labels["HERO_ENERGY"]] = 25
    omem[labels["ZP_HERO_Y"]] = labels["PLAYFIELD_BOTTOM_PMG_Y"]
    omem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_FALLING"]
    omem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]
    step_frame(p0pl=PL_COL_P2)
    assert omem[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]
    assert omem[labels["HERO_ENERGY"]] == 25

    # 8. Clamp at 0 and Game Over when enemy damage exceeds remaining energy
    _run_subroutine(mpu, labels["GAME_ENTER"])
    omem[labels["ZP_HERO_X"]] = 4
    omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    omem[labels["ZP_HERO_STATE"]] = 0
    omem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]
    step_frame()  # consume grace
    omem[labels["HERO_ENERGY"]] = max(1, e_dmg - 1)
    for _ in range(e_tick):
        step_frame(p0pl=PL_COL_P2)
    assert omem[labels["HERO_ENERGY"]] == 0
    assert omem[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]


def test_py65_enemy_contact_multiframe_tick_and_break_reset(tmp_path: Path) -> None:
    """With HAZARD_ENEMY_TICK_FRAMES = 3, damage hits on frame 3, 6, ... and resets when contact breaks."""
    mads = _find_mads()
    assert mads is not None

    # Build a synthetic variant of engine/pickups.asm with HAZARD_ENEMY_TICK_FRAMES = 3
    pickups_src = (ROOT_DIR / "engine" / "pickups.asm").read_text(encoding="utf-8")
    patched = pickups_src.replace(
        "HAZARD_ENEMY_TICK_FRAMES = 1",
        "HAZARD_ENEMY_TICK_FRAMES = 3",
    )
    assert patched != pickups_src
    custom_pickups = tmp_path / "pickups_tick3.asm"
    custom_pickups.write_text(patched, encoding="utf-8")

    # Build standard synthetic harness, then swap its engine/pickups.asm include to custom_pickups
    xex_orig, _lab, _doc, _exp = _build_synthetic_pickup_xex(tmp_path)
    harness = next(xex_orig.parent.glob("*.asm"))
    harness_txt = harness.read_text(encoding="utf-8").replace(
        f"    icl '{(ROOT_DIR / 'engine/pickups.asm').as_posix()}'",
        f"    icl '{custom_pickups.as_posix()}'",
    )
    harness.write_text(harness_txt, encoding="utf-8")
    xex = tmp_path / "harness_tick3.xex"
    lab = tmp_path / "harness_tick3.lab"
    res = subprocess.run(
        [str(mads), str(harness), f"-o:{xex}", f"-t:{lab}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    omem = ObservableMemory(subject=bytearray(65536))
    _load_xex(xex, omem)
    labels = _parse_labels(lab)
    gtia_state = {"p0pf": 0, "p1pf": 0, "p0pl": 0, "p1pl": 0}
    omem.subscribe_to_read([P0PF], lambda _a: gtia_state["p0pf"])
    omem.subscribe_to_read([P1PF], lambda _a: gtia_state["p1pf"])
    omem.subscribe_to_read([P0PL], lambda _a: gtia_state["p0pl"])
    omem.subscribe_to_read([P1PL], lambda _a: gtia_state["p1pl"])
    omem.subscribe_to_write([HITCLR], lambda _a, _v: gtia_state.update(p0pf=0, p1pf=0, p0pl=0, p1pl=0))

    mpu = MPU(memory=omem)
    mpu.reset()
    _run_subroutine(mpu, labels["GAME_ENTER"])
    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    e_max = labels["HERO_ENERGY_MAX"]
    e_dmg = labels["HAZARD_ENEMY_DAMAGE"]

    omem[labels["ZP_HERO_X"]] = 4
    omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    omem[labels["ZP_HERO_STATE"]] = 0
    omem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]

    def step(p0pl: int = 0, p1pl: int = 0) -> None:
        gtia_state["p0pl"] = p0pl
        gtia_state["p1pl"] = p1pl
        omem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
        omem[labels["ZP_FIRE_PRESSED"]] = 0
        omem[labels["ZP_TRIG_CURR"]] = 1
        _run_subroutine(mpu, labels["GAME_UPDATE"])

    step()  # consume grace

    # Frames 1, 2: no damage yet; frame 3: damage; frames 4, 5: no damage; frame 6: damage
    for f in range(1, 7):
        step(p0pl=PL_COL_P2)
        expected_ticks = f // 3
        assert omem[labels["HERO_ENERGY"]] == e_max - expected_ticks * e_dmg
        assert omem[labels["HAZARD_ENEMY_TIMER"]] == (f % 3)

    # 2 frames of contact, then 1 frame without contact -> resets timer to 0, no damage
    e_now = omem[labels["HERO_ENERGY"]]
    step(p0pl=PL_COL_P3)
    step(p0pl=PL_COL_P3)
    assert omem[labels["HAZARD_ENEMY_TIMER"]] == 2
    assert omem[labels["HERO_ENERGY"]] == e_now
    step(p0pl=0, p1pl=0)
    assert omem[labels["HAZARD_ENEMY_TIMER"]] == 0
    assert omem[labels["HERO_ENERGY"]] == e_now


@pytest.mark.parametrize(
    ("const_name", "bad_value"),
    [
        ("HAZARD_ENEMY_DAMAGE", "0"),
        ("HAZARD_ENEMY_DAMAGE", "HERO_ENERGY_MAX + 1"),
        ("HAZARD_ENEMY_TICK_FRAMES", "0"),
        ("HAZARD_ENEMY_TICK_FRAMES", "256"),
    ],
)
def test_mads_rejects_invalid_enemy_hazard_constants(
    tmp_path: Path, const_name: str, bad_value: str
) -> None:
    """Compile-time .error guards reject out-of-range HAZARD_ENEMY_DAMAGE / HAZARD_ENEMY_TICK_FRAMES."""
    mads = _find_mads()
    assert mads is not None

    pickups_src = (ROOT_DIR / "engine" / "pickups.asm").read_text(encoding="utf-8")
    if const_name == "HAZARD_ENEMY_DAMAGE":
        patched = pickups_src.replace(
            "HAZARD_ENEMY_DAMAGE     = 5",
            f"HAZARD_ENEMY_DAMAGE     = {bad_value}",
        )
    else:
        patched = pickups_src.replace(
            "HAZARD_ENEMY_TICK_FRAMES = 1",
            f"HAZARD_ENEMY_TICK_FRAMES = {bad_value}",
        )
    assert patched != pickups_src
    bad_pickups = tmp_path / "bad_pickups.asm"
    bad_pickups.write_text(patched, encoding="utf-8")

    xex_orig, _lab, _doc, _exp = _build_synthetic_pickup_xex(tmp_path)
    harness = next(xex_orig.parent.glob("*.asm"))
    harness_txt = harness.read_text(encoding="utf-8").replace(
        f"    icl '{(ROOT_DIR / 'engine/pickups.asm').as_posix()}'",
        f"    icl '{bad_pickups.as_posix()}'",
    )
    harness.write_text(harness_txt, encoding="utf-8")
    res = subprocess.run(
        [str(mads), str(harness), f"-o:{tmp_path / 'bad.xex'}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert const_name in (res.stdout + res.stderr)



