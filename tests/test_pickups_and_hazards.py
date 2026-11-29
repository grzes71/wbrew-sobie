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
HITCLR = 0xD01E
PF_COL_PF0 = 0x01
PF_COL_PF1 = 0x02
PF_COL_PF2 = 0x04
PF_COL_PF3 = 0x08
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
        "version": 5,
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
                "ROOM_DLIST_LEN          = 36",
                "room_dlist              = $3440",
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
                "status_font             = $6400",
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
        "version": 5,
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
    """Verify P0PF/P1PF bit 3 hazard cadence, HITCLR clears, pickup priority, Game Over at 0, and cycle budget."""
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

    # game_enter must clear HITCLR & hazard_timer
    gtia_state["p0pf"] = PF_COL_PF3
    gtia_state["hitclr_writes"] = 0
    run_subroutine(mpu, labels["GAME_ENTER"])
    assert gtia_state["hitclr_writes"] >= 1, "game_enter must write HITCLR"
    assert gtia_state["p0pf"] == 0
    assert omem[labels["HAZARD_TIMER"]] == 0

    # Place hero on safe floor spot (x=4, row 12)
    omem[labels["ZP_HERO_X"]] = 4
    omem[labels["ZP_HERO_Y"]] = pf_top + 12 * 8 - labels["HERO_SPRITE_HEIGHT"]
    omem[labels["ZP_HERO_STATE"]] = 0
    omem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]

    # 1. No collision & non-COLPF3 collisions (PF0|PF1|PF2) deal 0 damage and clear HITCLR each frame
    for _ in range(10):
        prev_clr = gtia_state["hitclr_writes"]
        step_frame(p0=PF_COL_PF0 | PF_COL_PF1 | PF_COL_PF2, p1=PF_COL_PF2)
        assert gtia_state["hitclr_writes"] == prev_clr + 1
        assert omem[labels["HERO_ENERGY"]] == e_max
        assert omem[labels["HAZARD_TIMER"]] == 0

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
