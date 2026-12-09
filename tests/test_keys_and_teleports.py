"""Comprehensive pytest + py65 tests for keys, key HUD, door alternatives, and teleportation."""

from __future__ import annotations

import copy
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from PIL import Image
from py65.devices.mpu6502 import MPU

from scripts.compile_hero_sprites import compile_hero_sprites
from scripts.rooms_compile import RoomCompileError, compile_rooms

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"
ROOMS_YAML = ROOT_DIR / "rooms.yaml"
HERO_JSON = ROOT_DIR / "sprites" / "project.sprite.json"
DEFAULT_MADS = Path("c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")

# Active-low Joystick 0 direction masks (bits 0..3: UP, DOWN, LEFT, RIGHT; 0 = pressed)
JOY_CENTRE = 0x0F
JOY_UP = 0x0E
JOY_DOWN = 0x0D
JOY_LEFT = 0x0B
JOY_RIGHT = 0x07
JOY_UP_LEFT = 0x0A
JOY_UP_RIGHT = 0x06

CONSOL = 0xD01F


def _find_mads() -> Path | None:
    if DEFAULT_MADS.exists():
        return DEFAULT_MADS
    found = shutil.which("mads") or shutil.which("mads.exe")
    return Path(found) if found else None


def _parse_labels(lab_path: Path) -> dict[str, int]:
    assert lab_path.exists(), f"Missing {lab_path}; run 'make all' first."
    labels: dict[str, int] = {}
    pat = re.compile(r"^[0-9a-fA-F]{2}\t([0-9a-fA-F]{4})\t([A-Za-z0-9_.\@?]+)")
    for line in lab_path.read_text(encoding="utf-8").splitlines():
        m = pat.match(line.strip())
        if m:
            labels[m.group(2).upper()] = int(m.group(1), 16)
    return labels


def _load_xex(xex_path: Path, mem: bytearray) -> None:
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


def _run_subroutine(mpu: MPU, addr: int, max_steps: int = 500_000) -> int:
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


def _fresh_emu(xex: Path, lab: Path) -> tuple[MPU, bytearray, dict[str, int]]:
    mem = bytearray(65536)
    _load_xex(xex, mem)
    labels = _parse_labels(lab)
    mem[CONSOL] = 0x07  # START/SELECT/OPTION released
    mpu = MPU(memory=mem)
    mpu.reset()
    return mpu, mem, labels


def _write_tiles_png(path: Path, cols: int = 8, rows: int = 2) -> None:
    """Write a distinct indexed PNG where every glyph cell (gx, gy) has a unique non-zero pattern."""
    w, h = cols * 4, rows * 8
    img = Image.new("P", (w, h), 0)
    img.putpalette([0, 0, 0, 80, 80, 80, 160, 160, 160, 240, 240, 240] + [0] * (252 * 3))
    buf = bytearray(w * h)
    for gy in range(rows):
        for gx in range(cols):
            cid = gy * cols + gx + 1
            for py in range(8):
                for px in range(4):
                    bit = (cid >> (py % 4)) & 1
                    val = 1 + ((px + py + bit + gx) % 3)
                    buf[(gy * 8 + py) * w + (gx * 4 + px)] = val
    img.putdata(buf)
    img.save(path)


def _hud_keys(mem: bytearray, labels: dict[str, int]) -> list[int]:
    base = labels["STATUS_LINE_VRAM"] + labels["STATUS_KEYS_COL"]
    return list(mem[base : base + 8])


def _vram_cell(mem: bytearray, labels: dict[str, int], col: int, row: int) -> int:
    return mem[labels["SCREEN_VRAM"] + row * 40 + col]


def _step_game(
    mpu: MPU,
    mem: bytearray,
    labels: dict[str, int],
    joy: int = JOY_CENTRE,
    fire: int = 0,
) -> None:
    mem[labels["ZP_JOY_CURR"]] = joy
    mem[labels["ZP_FIRE_PRESSED"]] = fire
    mem[CONSOL] = 0x07
    _run_subroutine(mpu, labels["GAME_UPDATE"])


def _build_synthetic_keys_doors_xex(tmp_path: Path) -> tuple[Path, Path, dict[str, int]]:
    """Build a 3-room synthetic XEX with keys 1..4, cross-room TPs (IDs 1 & 3), same-room TP (ID 2),
    ladder behind Door 1, and ordinary grid adjacency Room 1 <-> Room 3."""
    mads = _find_mads()
    assert mads is not None, "MADS assembler is required"

    png_path = tmp_path / "tiles.png"
    _write_tiles_png(png_path, cols=12, rows=2)

    # Distinct glyphs in tiles.png:
    # (0,0) floor 1x1 blockable
    # (1,0) ladder 2x1 NB [ladder]
    # (2,0) door_1_closed 3x3 NB [door, '1'] alt=4
    # (3,0) door_1_open   3x3 NB [door, '1'] alt=3   (different glyph!)
    # (4,0) door_2_closed 3x3 NB [door, '2'] alt=6
    # (5,0) door_2_open   3x3 NB [door, '2'] alt=5
    # (6,0) door_3_closed 3x3 NB [door, '3'] alt=8
    # (7,0) door_3_open   3x3 NB [door, '3'] alt=7
    # (8,0) key_1 2x2 NB pickable [key, '1']
    # (9,0) key_2 2x2 NB pickable [key, '2']
    # (10,0) key_3 2x2 NB pickable [key, '3']
    # (11,0) key_4 2x2 NB pickable [key, '4']
    # Note: make tiles.png tall enough for 3x3 stamps (cols=12, rows=6)
    _write_tiles_png(png_path, cols=12, rows=6)

    def _obj(
        oid: int,
        name: str,
        gx: int,
        gy: int,
        w: int,
        h: int,
        *,
        tags: list[str] | None = None,
        nb: bool = True,
        pick: bool = False,
        alt: int | None = None,
    ) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": oid,
            "name": name,
            "group": "castle",
            "tags": tags or [],
            "non-blockable": nb,
            "pickable": pick,
            "colpf3": False,
            "animation_speed": 0,
            "frames": [{"x": gx, "y": gy, "w": w, "h": h}],
        }
        if alt is not None:
            d["alternative"] = alt
        return d

    objects = [
        _obj(1, "floor", 0, 0, 1, 1, nb=False),
        _obj(2, "ladder", 1, 0, 2, 1, tags=["ladder"], nb=True),
        _obj(3, "door_1_closed", 0, 1, 3, 3, tags=["door", "1"], alt=4),
        _obj(4, "door_1_open", 3, 1, 3, 3, tags=["door", "1"], alt=3),
        _obj(5, "door_2_closed", 6, 1, 3, 3, tags=["door", "2"], alt=6),
        _obj(6, "door_2_open", 9, 1, 3, 3, tags=["door", "2"], alt=5),
        _obj(7, "door_3_closed", 0, 4, 3, 2, tags=["door", "3"], alt=8),
        _obj(8, "door_3_open", 3, 4, 3, 2, tags=["door", "3"], alt=7),
        _obj(9, "key_1", 6, 4, 2, 2, tags=["key", "1"], pick=True),
        _obj(10, "key_2", 8, 4, 2, 2, tags=["key", "2"], pick=True),
        _obj(11, "key_3", 10, 4, 2, 2, tags=["key", "3"], pick=True),
        _obj(12, "key_4", 6, 0, 2, 2, tags=["key", "4"], pick=True),
    ]

    # Room 1 (pos [0,0], grid-adjacent to Room 3 at [1,0]):
    # - Full floor at row 22
    # - Door 1 (closed, 3x3) at (10, 19) -> bottom row 22!
    # - Ladder behind Door 1 at (10, 16..21) to test door priority & held-UP suppression!
    # - Key 1 at (20, 20), Key 4 at (26, 20)
    # - Start at (2, 21) -> feet on row 22
    r1_placed: list[dict[str, Any]] = [
        {"object": 1, "x": 0, "y": 22, "repeat-x": 40},
        {"object": 2, "x": 10, "y": 16, "repeat-y": 6},
        {"object": 3, "x": 10, "y": 19},
        {"object": 9, "x": 20, "y": 20},
        {"object": 12, "x": 26, "y": 20},
    ]

    # Room 2 (pos [5,5], isolated layer — reachable only via teleports!):
    # - Full floor at row 22
    # - Door 1 endpoint B (closed, 3x3) at (6, 19)
    # - Same-room Teleport ID 2: Endpoint A at (16, 19) <-> Endpoint B at (30, 19)
    # - Key 2 at (12, 20), Key 3 at (24, 20)
    # - Teleport ID 3 Endpoint A at (2, 20) (3x2, bottom row 22)
    r2_placed: list[dict[str, Any]] = [
        {"object": 1, "x": 0, "y": 22, "repeat-x": 40},
        {"object": 3, "x": 6, "y": 19},
        {"object": 5, "x": 16, "y": 19},
        {"object": 5, "x": 30, "y": 19},
        {"object": 7, "x": 2, "y": 20},
        {"object": 10, "x": 12, "y": 20},
        {"object": 11, "x": 24, "y": 20},
    ]

    # Room 3 (pos [1,0], grid-adjacent RIGHT of Room 1):
    # - Full floor at row 22
    # - Teleport ID 3 Endpoint B at (20, 20)
    r3_placed: list[dict[str, Any]] = [
        {"object": 1, "x": 0, "y": 22, "repeat-x": 40},
        {"object": 7, "x": 20, "y": 20},
    ]

    yaml_doc = {
        "version": 8,
        "settings": {
            "default_palette": {"colbk": 0, "colpf0": 0x06, "colpf1": 0x0A, "colpf2": 0x0E, "colpf3": 0x36}
        },
        "tags": ["ladder", "energy", "ammo", "door", "key", "1", "2", "3", "4"],
        "object_groups": [
            {
                "name": "castle",
                "image": "tiles.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [
                    {"name": "default", "colbk": 0, "colpf0": 0x06, "colpf1": 0x0A, "colpf2": 0x0E, "colpf3": 0x36}
                ],
            }
        ],
        "objects": objects,
        "rooms": [
            {"id": 1, "name": "R1", "pos": [0, 0], "row_groups": ["castle"], "placed": r1_placed},
            {"id": 2, "name": "R2", "pos": [5, 5], "row_groups": ["castle"], "placed": r2_placed},
            {"id": 3, "name": "R3", "pos": [1, 0], "row_groups": ["castle"], "placed": r3_placed},
        ],
        "teleports": [
            {"a": {"room": 1, "object": 3, "x": 10, "y": 19}, "b": {"room": 2, "object": 3, "x": 6, "y": 19}},
            {"a": {"room": 2, "object": 5, "x": 16, "y": 19}, "b": {"room": 2, "object": 5, "x": 30, "y": 19}},
            {"a": {"room": 2, "object": 7, "x": 2, "y": 20}, "b": {"room": 3, "object": 7, "x": 20, "y": 20}},
        ],
        "start": {"room": 1, "x": 2, "y": 21},
    }

    yaml_path = tmp_path / "world.yaml"
    yaml_path.write_text(yaml.safe_dump(yaml_doc, sort_keys=False), encoding="utf-8")

    gen_dir = tmp_path / "gen"
    compile_rooms(yaml_path, out_dir=gen_dir)
    compile_hero_sprites(HERO_JSON, gen_dir)

    harness = tmp_path / "harness.asm"
    harness.write_text(
        "\n".join(
            [
                f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'colors.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'zeropage.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms_defs.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_defs.asm').as_posix()}'",
                "STATE_GAME_OVER_FAILURE = 3",
                "STATE_GAME_OVER_SUCCESS = 4",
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
                "hero_keys               = $3466",
                "opened_doors            = $3467",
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
                "ANIM_RAM_END            = anim_slot_cur + ANIM_SLOT_CAP",
                "RECT_REPAIR_BUF_CAP     = MAX_OBJ_CELLS",
                "rect_x                  = ANIM_RAM_END + 0",
                "rect_y                  = ANIM_RAM_END + 1",
                "rect_w                  = ANIM_RAM_END + 2",
                "rect_h                  = ANIM_RAM_END + 3",
                "rect_x2                 = ANIM_RAM_END + 4",
                "rect_y2                 = ANIM_RAM_END + 5",
                "rect_mode               = ANIM_RAM_END + 6",
                "rect_col_lo             = ANIM_RAM_END + 7",
                "rect_col_hi             = ANIM_RAM_END + 8",
                "rect_buf_row            = ANIM_RAM_END + 9",
                "rect_repair_buf         = ANIM_RAM_END + 10",
                "TELEPORT_RAM_START      = rect_repair_buf + RECT_REPAIR_BUF_CAP",
                "tp_req_idx              = TELEPORT_RAM_START + 0",
                "tp_req_side             = TELEPORT_RAM_START + 1",
                "room_render_id          = TELEPORT_RAM_START + 2",
                "tp_tmp                  = TELEPORT_RAM_START + 3",
                "tp_tmp2                 = TELEPORT_RAM_START + 4",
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
                "title_charset_2 = $4800",
                "GAME_FONT_GLYPH_OFFSET = 46",
                "GAME_FONT_GLYPH_COUNT = 82",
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
                f"    icl '{(ROOT_DIR / 'engine/teleports.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'scenes/game.asm').as_posix()}'",
                "    org $02E0",
                "    .word main_stub",
                "",
            ]
        ),
        encoding="utf-8",
    )

    xex_out = tmp_path / "harness.xex"
    lab_out = tmp_path / "harness.lab"
    res = subprocess.run(
        [str(mads), str(harness), f"-o:{xex_out}", f"-t:{lab_out}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"MADS failed:\n{res.stdout}\n{res.stderr}"

    # Read first cell byte of closed vs open door objects from compiled objects.asm
    # so tests can verify visual switching in SCREEN_VRAM without hardcoding glyph codes.
    mpu, mem, labels = _fresh_emu(xex_out, lab_out)
    door_first_cells: dict[str, int] = {}
    for name, oid in (
        ("d1_closed", 3),
        ("d1_open", 4),
        ("d2_closed", 5),
        ("d2_open", 6),
        ("d3_closed", 7),
        ("d3_open", 8),
    ):
        lo = mem[labels["OBJ_DATA_LO"] + oid]
        hi = mem[labels["OBJ_DATA_HI"] + oid]
        door_first_cells[name] = mem[(hi << 8) | lo]
    assert door_first_cells["d1_closed"] != door_first_cells["d1_open"]
    assert door_first_cells["d2_closed"] != door_first_cells["d2_open"]
    assert door_first_cells["d3_closed"] != door_first_cells["d3_open"]
    return xex_out, lab_out, door_first_cells


# ---------------------------------------------------------------------------
# 1. Compiler validation tests for keys & door alternatives
# ---------------------------------------------------------------------------


def _write_key_yaml(
    tmp_path: Path,
    *,
    tags: list[str],
    objects: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
) -> Path:
    _write_tiles_png(tmp_path / "tiles.png", cols=4, rows=1)
    doc = {
        "version": 8,
        "settings": {
            "default_palette": {"colbk": 0, "colpf0": 0x06, "colpf1": 0x0A, "colpf2": 0x0E, "colpf3": 0x36}
        },
        "tags": tags,
        "object_groups": [
            {
                "name": "castle",
                "image": "tiles.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [
                    {"name": "default", "colbk": 0, "colpf0": 0x06, "colpf1": 0x0A, "colpf2": 0x0E, "colpf3": 0x36}
                ],
            }
        ],
        "objects": objects,
        "rooms": rooms,
        "teleports": [],
        "start": {"room": 1, "x": 0, "y": 0},
    }
    yp = tmp_path / "key_test.yaml"
    yp.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return yp


def test_compiler_key_validation_rules(tmp_path: Path) -> None:
    base_room = [{"id": 1, "name": "R1", "pos": [0, 0], "row_groups": ["castle"], "placed": [{"object": 1, "x": 2, "y": 2}]}]

    # Non-pickable key rejected
    yp = _write_key_yaml(
        tmp_path,
        tags=["key", "1"],
        objects=[{"id": 1, "name": "k1", "group": "castle", "tags": ["key", "1"], "non-blockable": True, "pickable": False, "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}]}],
        rooms=base_room,
    )
    with pytest.raises(RoomCompileError, match="pickable: true"):
        compile_rooms(yp, out_dir=tmp_path / "o1")

    # Key without numeric tag rejected
    yp = _write_key_yaml(
        tmp_path,
        tags=["key"],
        objects=[{"id": 1, "name": "k1", "group": "castle", "tags": ["key"], "non-blockable": True, "pickable": True, "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}]}],
        rooms=base_room,
    )
    with pytest.raises(RoomCompileError, match="exactly one numeric key ID tag"):
        compile_rooms(yp, out_dir=tmp_path / "o2")

    # Key with multiple numeric tags rejected
    yp = _write_key_yaml(
        tmp_path,
        tags=["key", "1", "2"],
        objects=[{"id": 1, "name": "k12", "group": "castle", "tags": ["key", "1", "2"], "non-blockable": True, "pickable": True, "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}]}],
        rooms=base_room,
    )
    with pytest.raises(RoomCompileError, match="exactly one numeric key ID tag"):
        compile_rooms(yp, out_dir=tmp_path / "o3")

    # Key with numeric tag outside 1..4 rejected
    yp = _write_key_yaml(
        tmp_path,
        tags=["key", "5"],
        objects=[{"id": 1, "name": "k5", "group": "castle", "tags": ["key", "5"], "non-blockable": True, "pickable": True, "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}]}],
        rooms=base_room,
    )
    with pytest.raises(RoomCompileError, match="outside allowed key IDs"):
        compile_rooms(yp, out_dir=tmp_path / "o4")

    # Duplicate physical key ID across rooms rejected
    yp = _write_key_yaml(
        tmp_path,
        tags=["key", "1"],
        objects=[{"id": 1, "name": "k1", "group": "castle", "tags": ["key", "1"], "non-blockable": True, "pickable": True, "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}]}],
        rooms=[
            {"id": 1, "name": "R1", "pos": [0, 0], "row_groups": ["castle"], "placed": [{"object": 1, "x": 2, "y": 2}]},
            {"id": 2, "name": "R2", "pos": [1, 0], "row_groups": ["castle"], "placed": [{"object": 1, "x": 4, "y": 2}]},
        ],
    )
    with pytest.raises(RoomCompileError, match="Duplicate physical key ID 1"):
        compile_rooms(yp, out_dir=tmp_path / "o5")


# ---------------------------------------------------------------------------
# 2. Key collection, HUD display, and persistence (py65)
# ---------------------------------------------------------------------------


def test_key_collection_hud_and_persistence_all_four_keys(tmp_path: Path) -> None:
    xex, lab, _ = _build_synthetic_keys_doors_xex(tmp_path)
    mpu, mem, labels = _fresh_emu(xex, lab)
    _run_subroutine(mpu, labels["GAME_ENTER"])

    empty = labels["STATUS_CH_EMPTY"]
    k1_l, k1_r = labels["STATUS_CH_KEY1_L"], labels["STATUS_CH_KEY1_R"]
    k2_l, k2_r = labels["STATUS_CH_KEY2_L"], labels["STATUS_CH_KEY2_R"]
    k3_l, k3_r = labels["STATUS_CH_KEY3_L"], labels["STATUS_CH_KEY3_R"]
    k4_l, k4_r = labels["STATUS_CH_KEY4_L"], labels["STATUS_CH_KEY4_R"]

    # Initial state: no keys, no opened doors, all 4 HUD slots empty
    assert mem[labels["HERO_KEYS"]] == 0x00
    assert mem[labels["OPENED_DOORS"]] == 0x00
    assert _hud_keys(mem, labels) == [empty] * 8
    assert _vram_cell(mem, labels, 20, 20) != 0  # Key 1 visible in Room 1

    # Step 1: Collect Key 1 at (20, 20) -> x_cc = 80, feet on row 22 (y = 189)
    mem[labels["ZP_HERO_X"]] = 20 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels)

    assert mem[labels["HERO_KEYS"]] == 0x01
    assert mem[labels["OPENED_DOORS"]] == 0x00
    assert _hud_keys(mem, labels) == [k1_l, k1_r, empty, empty, empty, empty, empty, empty]
    assert mem[labels["SFX_PICKUP_IDX"]] > 0  # POKEY CH3 pickup SFX started
    assert _vram_cell(mem, labels, 20, 20) == 0  # Permanently erased from VRAM

    # Leave Room 1 via ordinary grid transition RIGHT to Room 3, then return LEFT to Room 1
    mem[labels["ZP_HERO_X"]] = labels["HERO_MAX_X_CC"]
    mem[labels["ZP_HERO_Y"]] = 189
    mem[labels["ZP_HERO_WALK_SUB"]] = 0
    _step_game(mpu, mem, labels, joy=JOY_RIGHT)
    assert mem[labels["CUR_ROOM_ID"]] == 3
    assert mem[labels["HERO_KEYS"]] == 0x01
    assert _hud_keys(mem, labels) == [k1_l, k1_r, empty, empty, empty, empty, empty, empty]

    mem[labels["ZP_HERO_X"]] = 0
    mem[labels["ZP_HERO_WALK_SUB"]] = 0
    _step_game(mpu, mem, labels, joy=JOY_LEFT)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["HERO_KEYS"]] == 0x01
    assert _hud_keys(mem, labels) == [k1_l, k1_r, empty, empty, empty, empty, empty, empty]
    assert _vram_cell(mem, labels, 20, 20) == 0  # Key 1 did NOT reappear!

    # Collect Key 4 in Room 1 at (26, 20) -> bit 3 ($08), slot 4 = (k4_l, k4_r)
    mem[labels["ZP_HERO_X"]] = 26 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels)
    assert mem[labels["HERO_KEYS"]] == 0x09  # Key 1 + Key 4
    assert _hud_keys(mem, labels) == [k1_l, k1_r, empty, empty, empty, empty, k4_l, k4_r]

    # Teleport to Room 2 using Key 1 at Door 1 (10, 19) -> x_cc = 42, y = 189
    mem[labels["ZP_HERO_X"]] = 42
    mem[labels["ZP_HERO_Y"]] = 189
    mem[labels["HERO_PREV_UP"]] = labels["JOY_MASK_UP"]
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 2
    assert mem[labels["HERO_KEYS"]] == 0x09  # Key 1 NOT consumed!
    assert _hud_keys(mem, labels) == [k1_l, k1_r, empty, empty, empty, empty, k4_l, k4_r]

    # Collect Key 2 at (12, 20) and Key 3 at (24, 20) in Room 2
    mem[labels["ZP_HERO_X"]] = 12 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels)
    assert mem[labels["HERO_KEYS"]] == 0x0B
    assert _hud_keys(mem, labels) == [k1_l, k1_r, k2_l, k2_r, empty, empty, k4_l, k4_r]

    mem[labels["ZP_HERO_X"]] = 24 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels)
    assert mem[labels["HERO_KEYS"]] == 0x0F
    assert _hud_keys(mem, labels) == [k1_l, k1_r, k2_l, k2_r, k3_l, k3_r, k4_l, k4_r]

    # Starting a new game resets hero_keys, opened_doors, HUD slots, and respawns keys
    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["HERO_KEYS"]] == 0x00
    assert mem[labels["OPENED_DOORS"]] == 0x00
    assert _hud_keys(mem, labels) == [empty] * 8
    assert _vram_cell(mem, labels, 20, 20) != 0


# ---------------------------------------------------------------------------
# 3. Teleport unlocking, traversal, door visual switching, same-room & non-contiguous ID
# ---------------------------------------------------------------------------


def test_teleport_unlock_traversal_visual_alternatives_and_same_room(tmp_path: Path) -> None:
    xex, lab, door_cells = _build_synthetic_keys_doors_xex(tmp_path)
    mpu, mem, labels = _fresh_emu(xex, lab)
    _run_subroutine(mpu, labels["GAME_ENTER"])

    # Room 1 Door 1 at (10, 19) initially renders CLOSED variant
    assert _vram_cell(mem, labels, 10, 19) == door_cells["d1_closed"]

    # Walk right through Door 1 visual area without pressing UP -> no collision block, no teleport
    mem[labels["ZP_HERO_X"]] = 10 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    for _ in range(15):
        _step_game(mpu, mem, labels, joy=JOY_RIGHT)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_X"]] > 10 * 4
    assert mem[labels["OPENED_DOORS"]] == 0

    # Press fresh UP inside Door 1 without Key 1 -> rejected silently (no move, no jump, no ladder, no damage)
    energy_before = mem[labels["HERO_ENERGY"]]
    mem[labels["ZP_HERO_X"]] = 42
    mem[labels["ZP_HERO_Y"]] = 189
    mem[labels["HERO_PREV_UP"]] = labels["JOY_MASK_UP"]
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_X"]] == 42
    assert mem[labels["ZP_HERO_Y"]] == 189
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["OPENED_DOORS"]] == 0
    assert mem[labels["HERO_ENERGY"]] == energy_before
    assert _vram_cell(mem, labels, 10, 19) == door_cells["d1_closed"]

    # Release UP, collect Key 1, return to Door 1, press fresh UP -> unlocks & warps to Room 2!
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    mem[labels["ZP_HERO_X"]] = 20 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    assert mem[labels["HERO_KEYS"]] == 0x01
    assert mem[labels["OPENED_DOORS"]] == 0x00
    # Same-room Door 1 immediately switches to its alternative graphic on key pickup!
    assert _vram_cell(mem, labels, 10, 19) == door_cells["d1_open"]

    mem[labels["ZP_HERO_X"]] = 42
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels, joy=JOY_UP)

    assert mem[labels["CUR_ROOM_ID"]] == 2
    assert mem[labels["OPENED_DOORS"]] == 0x01
    assert mem[labels["HERO_KEYS"]] == 0x01  # Key NOT consumed!
    # Destination endpoint B is at (6, 19), w=3, h=3 -> center_x = 6*4 + 3*2 - 4 = 26, y = (19+3)*8 + 13 = 189
    assert mem[labels["ZP_HERO_X"]] == 26
    assert mem[labels["ZP_HERO_Y"]] == 189
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    # Destination Door 1 in Room 2 immediately shows OPEN variant!
    assert _vram_cell(mem, labels, 6, 19) == door_cells["d1_open"]

    # Holding UP on the next frame MUST NOT trigger a second teleport!
    assert mem[labels["HERO_PREV_UP"]] == 0
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 2

    # Release UP, then press fresh UP -> returns to Room 1 WITHOUT needing key check (even if hero_keys cleared!)
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    mem[labels["HERO_KEYS"]] = 0x00  # Prove OPEN teleport doesn't re-check hero_keys
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_X"]] == 10 * 4 + 3 * 2 - 4  # 42
    assert mem[labels["ZP_HERO_Y"]] == 189
    # Original Door 1 in Room 1 now renders OPEN variant!
    assert _vram_cell(mem, labels, 10, 19) == door_cells["d1_open"]

    # Return to Room 2, test same-room Teleport ID 2 (needs Key 2 = $02, NOT Key 1)
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 2
    assert _vram_cell(mem, labels, 16, 19) == door_cells["d2_closed"]
    assert _vram_cell(mem, labels, 30, 19) == door_cells["d2_closed"]

    # Collect Key 2 at (12, 20) -> BOTH same-room Door 2 endpoints immediately switch to alternative!
    mem[labels["ZP_HERO_X"]] = 12 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    assert (mem[labels["HERO_KEYS"]] & 0x02) != 0
    assert (mem[labels["OPENED_DOORS"]] & 0x02) == 0
    assert _vram_cell(mem, labels, 16, 19) == door_cells["d2_open"]
    assert _vram_cell(mem, labels, 30, 19) == door_cells["d2_open"]
    # Door 3 (key 3 not yet collected) must remain CLOSED
    assert _vram_cell(mem, labels, 2, 20) == door_cells["d3_closed"]

    # Open same-room Teleport ID 2 at Endpoint A (16, 19) -> warps to Endpoint B (30, 19)
    mem[labels["ZP_HERO_X"]] = 16 * 4 + 2
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 2
    assert mem[labels["OPENED_DOORS"]] == 0x03  # IDs 1 & 2 open
    assert mem[labels["ZP_HERO_X"]] == 30 * 4 + 3 * 2 - 4  # 122
    assert mem[labels["ZP_HERO_Y"]] == 189
    # BOTH same-room endpoints immediately render OPEN variant!
    assert _vram_cell(mem, labels, 16, 19) == door_cells["d2_open"]
    assert _vram_cell(mem, labels, 30, 19) == door_cells["d2_open"]

    # Test non-contiguous Teleport ID 3 (Room 2 (2,20) <-> Room 3 (20,20)):
    # Having Key 2 must NOT open Teleport ID 3; only Key 3 ($04) opens it!
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    mem[labels["ZP_HERO_X"]] = 2 * 4 + 2
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 2
    assert (mem[labels["OPENED_DOORS"]] & 0x04) == 0

    # Collect Key 3 at (24, 20) -> Door 3 immediately switches to alternative before pressing UP!
    mem[labels["ZP_HERO_X"]] = 24 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    assert (mem[labels["HERO_KEYS"]] & 0x04) != 0
    assert (mem[labels["OPENED_DOORS"]] & 0x04) == 0
    assert _vram_cell(mem, labels, 2, 20) == door_cells["d3_open"]

    mem[labels["ZP_HERO_X"]] = 2 * 4 + 2
    mem[labels["ZP_HERO_Y"]] = 189
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 3
    assert mem[labels["OPENED_DOORS"]] == 0x07
    assert mem[labels["ZP_HERO_X"]] == 20 * 4 + 3 * 2 - 4  # 82
    assert mem[labels["ZP_HERO_Y"]] == 189
    assert _vram_cell(mem, labels, 20, 20) == door_cells["d3_open"]


# ---------------------------------------------------------------------------
# 4. Input edge cases inside door interaction area
# ---------------------------------------------------------------------------


def test_door_input_edge_cases(tmp_path: Path) -> None:
    xex, lab, _ = _build_synthetic_keys_doors_xex(tmp_path)
    mpu, mem, labels = _fresh_emu(xex, lab)
    _run_subroutine(mpu, labels["GAME_ENTER"])

    # Pre-open Door 1 so any accidental activation would immediately warp to Room 2!
    mem[labels["OPENED_DOORS"]] = 0x01

    def _place_in_door1(state: int = 0) -> None:
        mem[labels["CUR_ROOM_ID"]] = 1
        mem[labels["ZP_HERO_X"]] = 42
        mem[labels["ZP_HERO_Y"]] = 189
        mem[labels["ZP_HERO_STATE"]] = state
        mem[labels["HERO_JUMP_COOLDOWN"]] = 0
        mem[labels["HERO_PREV_UP"]] = labels["JOY_MASK_UP"]

    # 1. UP + LEFT must diagonal jump, NEVER teleport
    _place_in_door1(labels["HERO_STATE_STANDING"])
    _step_game(mpu, mem, labels, joy=JOY_UP_LEFT)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]

    # 2. UP + RIGHT must diagonal jump, NEVER teleport
    _place_in_door1(labels["HERO_STATE_STANDING"])
    _step_game(mpu, mem, labels, joy=JOY_UP_RIGHT)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]

    # 3. Pure UP while JUMPING must NOT teleport
    _place_in_door1(labels["HERO_STATE_JUMPING"])
    mem[labels["ZP_HERO_JUMP_IDX"]] = 2
    mem[labels["ZP_HERO_JUMP_DIR"]] = 0xFF
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 1

    # 4. Pure UP while FALLING must NOT teleport
    _place_in_door1(labels["HERO_STATE_FALLING"])
    mem[labels["ZP_HERO_Y"]] = 180
    mem[labels["ZP_HERO_FALL_IDX"]] = 0
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 1

    # 5. Pure UP while ON_LADDER must climb ladder, NEVER teleport
    _place_in_door1(labels["HERO_STATE_ON_LADDER"])
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_ON_LADDER"]
    assert mem[labels["ZP_HERO_Y"]] < 189

    # 6. Held (non-fresh) UP on ground inside Door 1 (with ladder behind & full headroom!)
    #    must do NOTHING: no teleport, no jump, no ladder climb!
    _place_in_door1(labels["HERO_STATE_STANDING"])
    mem[labels["HERO_PREV_UP"]] = 0  # Held from previous frame
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["ZP_HERO_Y"]] == 189

    # 7. Outside Door 1, fresh UP still performs normal vertical jump (no regression)
    mem[labels["ZP_HERO_X"]] = 2 * 4
    mem[labels["ZP_HERO_Y"]] = 189
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_STANDING"]
    mem[labels["HERO_JUMP_COOLDOWN"]] = 0
    mem[labels["HERO_PREV_UP"]] = labels["JOY_MASK_UP"]
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]


# ---------------------------------------------------------------------------
# 5. Live funky_koval.xex integration test (derived dynamically from rooms.yaml)
# ---------------------------------------------------------------------------


def test_live_xex_key_and_door_teleport_flow() -> None:
    """Verify key pickup, HUD update, door unlock/traversal, and reset on real funky_koval.xex."""
    doc: dict[str, Any] = yaml.safe_load(ROOMS_YAML.read_text(encoding="utf-8"))
    objs = {int(o["id"]): o for o in doc["objects"]}
    tps = doc.get("teleports") or []
    if not tps:
        pytest.skip("No teleports defined in live rooms.yaml")

    tp0 = tps[0]
    ep_a, ep_b = tp0["a"], tp0["b"]
    obj_a = objs[int(ep_a["object"])]
    obj_b = objs[int(ep_b["object"])]
    tp_id = int(next(t for t in obj_a["tags"] if str(t).isdigit()))
    tp_mask = 1 << (tp_id - 1)

    # Locate matching key placement dynamically in rooms.yaml
    key_loc: tuple[int, int, int] | None = None
    for rm in doc["rooms"]:
        for inst in rm.get("placed") or []:
            o = objs[int(inst["object"])]
            if "key" in o.get("tags", []) and str(tp_id) in [str(t) for t in o.get("tags", [])]:
                key_loc = (int(rm["id"]), int(inst["x"]), int(inst["y"]))
                break
    assert key_loc is not None, f"Matching key {tp_id} not placed in rooms.yaml"

    mpu, mem, labels = _fresh_emu(XEX_PATH, LAB_PATH)
    # Stub wait_frame to RTS for deterministic py65 stepping
    mem[labels["WAIT_FRAME"]] = 0x60

    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["HERO_KEYS"]] == 0
    assert mem[labels["OPENED_DOORS"]] == 0

    # Collect matching key in its room
    k_room, k_x, k_y = key_loc
    mem[labels["CUR_ROOM_ID"]] = k_room
    mpu.x = k_room
    _run_subroutine(mpu, labels["ROOM_DRAW"])
    mem[labels["ZP_HERO_X"]] = k_x * 4
    mem[labels["ZP_HERO_Y"]] = (k_y + 2) * 8 + labels["HERO_TOP_TO_PF_BOTTOM"]
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)

    assert (mem[labels["HERO_KEYS"]] & tp_mask) == tp_mask
    slot_off = (tp_id - 1) * 2
    expected_code = labels["STATUS_CH_KEY_BASE"] + slot_off
    hud = _hud_keys(mem, labels)
    assert hud[slot_off : slot_off + 2] == [expected_code, expected_code + 1]

    # Load Endpoint A room: with key in inventory (even while OPENED_DOORS == 0),
    # Endpoint A immediately renders its alternative (open) graphic!
    ra_id, ax, ay = int(ep_a["room"]), int(ep_a["x"]), int(ep_a["y"])
    aw, ah = int(obj_a["frames"][0]["w"]), int(obj_a["frames"][0]["h"])
    rb_id = int(ep_b["room"])
    mem[labels["CUR_ROOM_ID"]] = ra_id
    mpu.x = ra_id
    _run_subroutine(mpu, labels["ROOM_DRAW"])
    alt_a_id = int(obj_a.get("alternative") or obj_a["id"])
    alt_a_ptr = mem[labels["OBJ_DATA_LO"] + alt_a_id] | (mem[labels["OBJ_DATA_HI"] + alt_a_id] << 8)
    assert mem[labels["OPENED_DOORS"]] == 0
    assert _vram_cell(mem, labels, ax, ay) == mem[alt_a_ptr]
    mem[labels["ZP_HERO_X"]] = ax * 4 + aw * 2 - 4
    mem[labels["ZP_HERO_Y"]] = (ay + ah) * 8 + labels["HERO_TOP_TO_PF_BOTTOM"]
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_STANDING"]
    mem[labels["HERO_PREV_UP"]] = labels["JOY_MASK_UP"]
    _step_game(mpu, mem, labels, joy=JOY_UP)

    assert mem[labels["CUR_ROOM_ID"]] == rb_id
    assert (mem[labels["OPENED_DOORS"]] & tp_mask) == tp_mask
    assert (mem[labels["HERO_KEYS"]] & tp_mask) == tp_mask  # Key preserved!

    # Holding UP does not re-teleport; release + fresh UP returns to Endpoint A
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == rb_id
    _step_game(mpu, mem, labels, joy=JOY_CENTRE)
    _step_game(mpu, mem, labels, joy=JOY_UP)
    assert mem[labels["CUR_ROOM_ID"]] == ra_id

    # New game reset clears both masks and HUD
    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["HERO_KEYS"]] == 0
    assert mem[labels["OPENED_DOORS"]] == 0
    assert _hud_keys(mem, labels) == [labels["STATUS_CH_EMPTY"]] * 8
