"""Comprehensive pytest + py65 tests for room-to-room transitions (L/R/U/D via ladder)."""

from __future__ import annotations

import copy
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from py65.devices.mpu6502 import MPU
from py65.memory import ObservableMemory

from scripts.compile_hero_sprites import compile_hero_sprites
from scripts.rooms_compile import compile_rooms

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"
ROOMS_YAML = ROOT_DIR / "rooms.yaml"
HERO_JSON = ROOT_DIR / "sprites" / "project.sprite.json"
DEFAULT_MADS = Path("c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")

# Atari hardware & OS shadow addresses
NMIEN = 0xD40E
DMACTL = 0xD400
SDMCTL = 0x022F
SDLSTL = 0x0230
VDSLST = 0x0200
VVBLKD = 0x0224
HPOSP0 = 0xD000

# Active-low Joystick 0 direction masks (bits 0..3: UP, DOWN, LEFT, RIGHT; 0 = pressed)
JOY_CENTRE = 0x0F
JOY_UP = 0x0E
JOY_DOWN = 0x0D
JOY_LEFT = 0x0B
JOY_RIGHT = 0x07
JOY_UP_LEFT = 0x0A
JOY_UP_RIGHT = 0x06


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


def _run_subroutine(mpu: MPU, addr: int, max_steps: int = 400_000) -> int:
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


def _fresh_emu(xex: Path = XEX_PATH, lab: Path = LAB_PATH) -> tuple[MPU, bytearray, dict[str, int]]:
    mem = bytearray(65536)
    _load_xex(xex, mem)
    labels = _parse_labels(lab)
    mpu = MPU(memory=mem)
    mpu.reset()
    return mpu, mem, labels


def _build_synthetic_multiroom_xex(tmp_path: Path) -> tuple[Path, Path]:
    """Build a synthetic 5-room XEX testing L/R/U/D transitions, blocked target, and missing ladder."""
    mads = _find_mads()
    assert mads is not None, "MADS assembler is required for synthetic room transition harness"

    base_doc: dict[str, Any] = yaml.safe_load(ROOMS_YAML.read_text(encoding="utf-8"))
    castle_grp = copy.deepcopy(base_doc["object_groups"][0])
    img_rel = castle_grp["image"]
    img_dst = tmp_path / img_rel
    img_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT_DIR / img_rel, img_dst)

    # Select objects dynamically by properties rather than hardcoded IDs (scoped to castle_grp)
    objs = [copy.deepcopy(o) for o in base_doc["objects"] if o.get("group") == castle_grp["name"]]
    solid_1x1 = next(
        (o for o in objs if not o.get("non-blockable") and o["frames"][0]["w"] == 1 and o["frames"][0]["h"] == 1),
        None,
    )
    if solid_1x1 is None:
        solid_1x1 = {
            "id": max(o["id"] for o in objs) + 1,
            "name": "syn_brick_1x1",
            "group": castle_grp["name"],
            "tags": [],
            "non-blockable": False,
            "pickable": False,
            "colpf3": True,
            "animation_speed": 0,
            "frames": [copy.deepcopy(next(o for o in objs if not o.get("non-blockable"))["frames"][0]) | {"w": 1, "h": 1}],
        }
        objs.append(solid_1x1)
    lad_obj = next(o for o in objs if "ladder" in (o.get("tags") or []))
    anim_obj = next(o for o in objs if o.get("animation_speed", 0) > 0)

    sid = solid_1x1["id"]
    lid = lad_obj["id"]
    lw = lad_obj["frames"][0]["w"]
    aid = anim_obj["id"]

    uniform_rows = [castle_grp["name"] for _ in range(24)]
    pal_name = castle_grp["palettes"][-1]["name"]
    mixed_rows = [{"group": castle_grp["name"], "palette": pal_name} for _ in range(24)]
    mixed_rows[0] = castle_grp["name"]

    # Grid layout:
    #   pos (0, -1): Room 1 (Top)   - ladder at x=10 rows 0..23; floor row 10 cols 0..9, 13..39; blocked right wall col 39
    #   pos (0,  0): Room 2 (Start) - pos (0,0); ladder at x=10 rows 0..23; floor row 15 cols 0..39 except gap? Wait:
    #                Room 2 floor at row 15 cols 0..39 so walk/jump works; ladder col 10..12 rows 0..23;
    #                Wait: to descend through row 23 on ladder, leave hole cols 10..12 at floor row 15!
    #                Hero starts at (1, 14) on floor row 15 cols 0..9 and 13..39.
    #   pos (-1, 0): Room 3 (Left)  - floor row 15 cols 0..39 (seamless horizontal walk/jump/fall), NO up/down neighbours, NO right wall
    #   pos (1,  0): Room 4 (Right) - floor row 15 cols 0..39, EXCEPT col 0 blocked rows 10..14 (refused test if entering? No, make Room 4 open and pos (2,0) Room 5 blocked!)
    #   pos (2,  0): Room 5 (FarR)  - solid wall at col 0 rows 0..23 (refuses entry from Room 4 right edge)
    #   pos (0,  1): Room 6 (Bot)   - ladder at x=10 rows 0..10 (valid for DOWN from Room 2!), NO floor under start cols
    #   pos (1,  1): Room 7 (NoLadUp) - above Room 8, ladder only at rows 0..5 (NOT row 23 -> refuses ladder UP)
    #   Wait simpler: Room 6 has pos (0,1), let Room 4 have pos (1,0) and Room 6 have pos (0,1):
    #   Also test refused ladder down from Room 6 to Room 7 at pos (0,2) with NO ladder at row 0!
    syn_doc = {
        "version": base_doc["version"],
        "settings": base_doc["settings"],
        "tags": base_doc["tags"],
        "object_groups": [castle_grp],
        "objects": objs,
        "rooms": [
            {
                "id": 1,
                "name": "SYN_TOP",
                "pos": [0, -1],
                "row_groups": mixed_rows,
                "placed": [
                    {"object": sid, "x": 0, "y": 10, "repeat-x": 10},
                    {"object": sid, "x": 13, "y": 10, "repeat-x": 27},
                    {"object": lid, "x": 10, "y": 0, "repeat-y": 24},
                ],
            },
            {
                "id": 2,
                "name": "SYN_CENTER",
                "pos": [0, 0],
                "row_groups": uniform_rows,
                "placed": [
                    {"object": sid, "x": 0, "y": 15, "repeat-x": 10},
                    {"object": sid, "x": 10 + lw, "y": 15, "repeat-x": 40 - (10 + lw)},
                    {"object": lid, "x": 10, "y": 0, "repeat-y": 24},
                    {"object": aid, "x": 20, "y": 2},
                ],
            },
            {
                "id": 3,
                "name": "SYN_LEFT",
                "pos": [-1, 0],
                "row_groups": mixed_rows,
                "placed": [
                    {"object": sid, "x": 0, "y": 15, "repeat-x": 40},
                    {"object": aid, "x": 5, "y": 2},
                ],
            },
            {
                "id": 4,
                "name": "SYN_RIGHT_DROP",
                "pos": [1, 0],
                "row_groups": uniform_rows,
                "placed": [
                    # Floor only at cols 10..39 -> left entry (x=0) has NO floor (triggers falling!)
                    {"object": sid, "x": 10, "y": 15, "repeat-x": 30},
                ],
            },
            {
                "id": 5,
                "name": "SYN_FAR_RIGHT_BLOCKED",
                "pos": [2, 0],
                "row_groups": uniform_rows,
                "placed": [
                    # Solid wall at col 0..1 blocks Room 4 -> Room 5 entry at x=0
                    {"object": sid, "x": 0, "y": 0, "repeat-xy": [2, 24]},
                ],
            },
            {
                "id": 6,
                "name": "SYN_BOTTOM_LADDER",
                "pos": [0, 1],
                "row_groups": uniform_rows,
                "placed": [
                    {"object": lid, "x": 10, "y": 0, "repeat-y": 24},
                ],
            },
            {
                "id": 7,
                "name": "SYN_DEEP_NO_LADDER",
                "pos": [0, 2],
                "row_groups": uniform_rows,
                "placed": [
                    # Room below Room 6, but ladder is at col 30 instead of col 10 -> refuses DOWN transition!
                    {"object": lid, "x": 30, "y": 0, "repeat-y": 24},
                ],
            },
        ],
        "teleports": [],
        "start": {"room": 2, "x": 1, "y": 14},
    }

    syn_yaml = tmp_path / "syn_rooms.yaml"
    syn_yaml.write_text(yaml.safe_dump(syn_doc, sort_keys=False), encoding="utf-8")
    gen_dir = tmp_path / "gen"
    gen_dir.mkdir(exist_ok=True)
    compile_rooms(syn_yaml, out_dir=gen_dir)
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
                "STATE_TITLE_SCREEN      = 0",
                "STATE_INTRO             = 1",
                "STATE_GAME              = 2",
                "STATE_GAME_OVER_FAILURE = 3",
                "STATE_GAME_OVER_SUCCESS = 4",
                "SCREEN_VRAM     = $3000",
                "STATUS_LINE_VRAM = $33C0",
                "hero_energy     = $33E8",
                "hero_ammo       = $33E9",
                "hero_ammo_lo    = hero_ammo",
                "hero_ammo_hi    = hero_ammo + 1",
                "status_tmp      = $33EB",
                "status_tmp2     = $33EC",
                "hazard_timer    = $33ED",
                "room_cur_pick_idx = $33EE",
                "pickup_hx1      = $33EF",
                "pickup_hx2      = $33F0",
                "pickup_hy1      = $33F1",
                "pickup_hy2      = $33F2",
                "pickup_end_idx  = $33F3",
                "pickup_took_flag = $33F4",
                "pickup_tmp      = $33F5",
                "hazard_grace    = $33F6",
                "hero_prev_up    = $33F7",
                "game_consol_prev = $33F8",
                "sfx_shot_idx    = $33F9",
                "sfx_pickup_idx  = $33FA",
                "sfx_step_idx    = $33FB",
                "sfx_jump_idx    = $33FC",
                "hero_hurt_timer = $33FD",
                "hero_hurt_phase = $33FE",
                "hazard_enemy_timer = $33FF",
                "ROOM_DLIST_LEN  = 36",
                "room_dlist      = $3440",
                "hero_jump_cooldown = $3464",
                "hero_fall_start_y = $3465",
                "cur_row_style   = $3468",
                "room_dli_style  = $3480",
                "room_dli_count  = $3498",
                "cur_room_id     = $3499",
                "    .if PICKUP_BITMAP_BYTES > 0",
                "PICKUP_BITMAP_CAP = PICKUP_BITMAP_BYTES",
                "    .else",
                "PICKUP_BITMAP_CAP = 1",
                "    .endif",
                "pickup_collected_bits = $349A",
                "title_charset_2 = $4800",
                "GAME_FONT_GLYPH_OFFSET = 46",
                "GAME_FONT_GLYPH_COUNT = 82",
                "    .if MAX_ROOM_ANIMS > 0",
                "ANIM_STATE_CAP  = MAX_ROOM_ANIMS",
                "    .else",
                "ANIM_STATE_CAP  = 1",
                "    .endif",
                "    .if MAX_ROOM_FORM1_SLOTS > 0",
                "ANIM_SLOT_CAP   = MAX_ROOM_FORM1_SLOTS",
                "    .else",
                "ANIM_SLOT_CAP   = 1",
                "    .endif",
                "anim_room_count = $34E0",
                "anim_st_id      = anim_room_count + 1",
                "anim_st_cnt     = anim_st_id + ANIM_STATE_CAP",
                "anim_st_frame   = anim_st_cnt + ANIM_STATE_CAP",
                "anim_st_vis     = anim_st_frame + ANIM_STATE_CAP",
                "anim_st_pend    = anim_st_vis + ANIM_STATE_CAP",
                "anim_st_pos     = anim_st_pend + ANIM_STATE_CAP",
                "anim_st_sbase   = anim_st_pos + ANIM_STATE_CAP",
                "anim_st_rep     = anim_st_sbase + ANIM_STATE_CAP",
                "anim_slot_cur   = anim_st_rep + ANIM_STATE_CAP",
                "room_block_map  = $3700",
                "room_ladder_map = $3778",
                "PMG_BASE        = $3800",
                "PMG_MISSILES    = PMG_BASE + $300",
                "PMG_P0          = PMG_BASE + $400",
                "PMG_P1          = PMG_BASE + $500",
                "PMG_P2          = PMG_BASE + $600",
                "PMG_P3          = PMG_BASE + $700",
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

    xex_out = tmp_path / "harness.xex"
    lab_out = tmp_path / "harness.lab"
    res = subprocess.run(
        [str(mads), str(harness), f"-o:{xex_out}", f"-t:{lab_out}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"MADS failed:\n{res.stdout}\n{res.stderr}"
    return xex_out, lab_out


@dataclass
class EdgeModel:
    """Reference Python model for edge detection & target placement parity."""

    labels: dict[str, int]
    neighbours: dict[int, tuple[int, int, int, int]]  # rid -> (L, R, U, D)

    def check_room_edge(self, cur_room: int, edge_hit: int, fell_out: int) -> int:
        if fell_out != 0 or edge_hit == 0 or cur_room == 0:
            return 0
        nbr = self.neighbours[cur_room][edge_hit - 1]
        return edge_hit if nbr != 0 else 0

    def target_coords(self, edge: int, x: int, y: int) -> tuple[int, int]:
        if edge == self.labels["ROOM_EDGE_LEFT"]:
            return self.labels["HERO_MAX_X_CC"], y
        if edge == self.labels["ROOM_EDGE_RIGHT"]:
            return 0, y
        if edge == self.labels["ROOM_EDGE_UP"]:
            return x, self.labels["HERO_BOTTOM_EDGE_PMG_Y"]
        if edge == self.labels["ROOM_EDGE_DOWN"]:
            return x, self.labels["HERO_MIN_PMG_Y"]
        return x, y


# ---------------------------------------------------------------------------
# 1. Edge Detection & Target Computation Parity (6502 vs Python)
# ---------------------------------------------------------------------------


def test_edge_detection_parity_with_python_model() -> None:
    """Verify 6502 hero_check_room_edge matches Python model for all rooms and edges in rooms.yaml."""
    mpu, mem, labels = _fresh_emu()
    doc: dict[str, Any] = yaml.safe_load(ROOMS_YAML.read_text(encoding="utf-8"))
    rooms_by_pos = {(int(r["pos"][0]), int(r["pos"][1])): int(r["id"]) for r in doc["rooms"]}
    neighbours: dict[int, tuple[int, int, int, int]] = {}
    for r in doc["rooms"]:
        gx, gy = int(r["pos"][0]), int(r["pos"][1])
        neighbours[int(r["id"])] = (
            rooms_by_pos.get((gx - 1, gy), 0),
            rooms_by_pos.get((gx + 1, gy), 0),
            rooms_by_pos.get((gx, gy - 1), 0),
            rooms_by_pos.get((gx, gy + 1), 0),
        )
    model = EdgeModel(labels=labels, neighbours=neighbours)

    for rid in [0] + sorted(neighbours):
        for edge_hit in range(5):
            for fell_out in (0, 1):
                mem[labels["CUR_ROOM_ID"]] = rid
                mem[labels["ZP_ROOM_EDGE_HIT"]] = edge_hit
                mem[labels["ZP_HERO_FELL_OUT"]] = fell_out
                mem[labels["ZP_ROOM_CHANGE_REQ"]] = 0xAA
                _run_subroutine(mpu, labels["HERO_CHECK_ROOM_EDGE"])
                expected = 0 if (rid == 0 or fell_out or edge_hit == 0) else model.check_room_edge(rid, edge_hit, fell_out)
                assert mem[labels["ZP_ROOM_CHANGE_REQ"]] == expected


# ---------------------------------------------------------------------------
# 2. Horizontal Transitions (Walk, Jump, Fall), Blocked Refusal & Missing Neighbour
# ---------------------------------------------------------------------------


def test_horizontal_walk_jump_fall_transitions_and_refusals(tmp_path: Path) -> None:
    """Verify L/R walk/jump/fall state preservation, support checks, refused walls, and missing neighbours."""
    xex, lab = _build_synthetic_multiroom_xex(tmp_path)
    mpu, mem, labels = _fresh_emu(xex, lab)

    mem[labels["ZP_CURRENT_STATE"]] = labels["STATE_GAME"]
    mem[labels["ZP_NEXT_STATE"]] = 0xFF
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    mem[labels["ZP_TRIG_CURR"]] = 1
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["CUR_ROOM_ID"]] == 2
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    y_floor = mem[labels["ZP_HERO_Y"]]

    # Modify energy & ammo before room transition to verify room switch does NOT reset status bar
    mpu.a = 23
    _run_subroutine(mpu, labels["STATUS_ENERGY_DEC"])
    expected_energy = labels["HERO_ENERGY_MAX"] - 23
    mpu.a = 42
    mpu.x = 0
    _run_subroutine(mpu, labels["STATUS_AMMO_SET"])
    status_vram = labels["STATUS_LINE_VRAM"]
    status_snap = bytes(mem[status_vram : status_vram + 40])

    # A) Walk LEFT from Room 2 -> enters Room 3 at X = HERO_MAX_X_CC, same Y, state & walk anim preserved
    mem[labels["ZP_JOY_CURR"]] = JOY_LEFT
    while mem[labels["CUR_ROOM_ID"]] == 2:
        _run_subroutine(mpu, labels["GAME_UPDATE"])
    assert mem[labels["CUR_ROOM_ID"]] == 3
    assert mem[labels["HERO_ENERGY"]] == expected_energy
    assert (mem[labels["HERO_AMMO_LO"]] | (mem[labels["HERO_AMMO_HI"]] << 8)) == 42
    assert bytes(mem[status_vram : status_vram + 40]) == status_snap
    assert mem[labels["ZP_HERO_X"]] == labels["HERO_MAX_X_CC"]
    assert mem[labels["ZP_HERO_Y"]] == y_floor
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["ZP_HERO_FACING"]] == labels["HERO_FACING_LEFT"]
    assert mem[labels["NMIEN"]] == 0xC0  # Room 3 has mixed styles -> DLI enabled

    # Continue walking LEFT in Room 3 to X = 0 -> missing neighbour (room_left[3] == 0) acts as wall
    for _ in range(520):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
    assert mem[labels["CUR_ROOM_ID"]] == 3
    assert mem[labels["ZP_HERO_X"]] == 0
    assert mem[labels["ZP_HERO_FELL_OUT"]] == 0
    assert mem[labels["ZP_HERO_ANIM_FRAME"]] == labels["HERO_STAND_FRAME"]

    # B) Jump RIGHT across boundary back from Room 3 -> Room 2 (preserves JUMPING, jump_idx, jump_dir)
    # Place hero near right edge of Room 3 (x = 148) facing right on floor, then jump UP+RIGHT
    mem[labels["ZP_HERO_X"]] = labels["HERO_MAX_X_CC"] - 4
    mem[labels["ZP_HERO_FACING"]] = labels["HERO_FACING_RIGHT"]
    mem[labels["ZP_JOY_CURR"]] = JOY_UP_RIGHT
    crossed_mid_jump = False
    for _ in range(12):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["CUR_ROOM_ID"]] == 2:
            assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]
            assert mem[labels["ZP_HERO_JUMP_DIR"]] == labels["HERO_FACING_RIGHT"]
            assert mem[labels["ZP_HERO_JUMP_IDX"]] > 0
            assert mem[labels["ZP_HERO_X"]] == 0
            assert mem[labels["NMIEN"]] == 0xC0  # Status-line DLI #0 always enabled
            assert mem[labels["ROOM_DLI_COUNT"]] == 1  # Room 2 has uniform style -> status DLI only
            crossed_mid_jump = True
            break
    assert crossed_mid_jump

    # C) Walk RIGHT from Room 2 into Room 4 (has NO floor under x=0 -> triggers FALLING on entry!)
    # Wait for landing in Room 2 first, then place near right edge at x=150 on floor
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    for _ in range(40):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
            break
    mem[labels["ZP_HERO_X"]] = labels["HERO_MAX_X_CC"] - 2
    mem[labels["ZP_HERO_Y"]] = y_floor
    mem[labels["ZP_JOY_CURR"]] = JOY_RIGHT
    while mem[labels["CUR_ROOM_ID"]] == 2:
        _run_subroutine(mpu, labels["GAME_UPDATE"])
    assert mem[labels["CUR_ROOM_ID"]] == 4
    assert mem[labels["ZP_HERO_X"]] == 0
    assert mem[labels["ZP_HERO_Y"]] == y_floor
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_FALLING"]

    # D) Mid-air FALL across boundary (Room 3 -> Room 2 with committed right velocity while falling)
    mem[labels["CUR_ROOM_ID"]] = 3
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    _run_subroutine(mpu, labels["GAME_ENTER"])  # Enter Room 2 first
    mpu.x = 3
    _run_subroutine(mpu, labels["ROOM_DRAW"])
    mpu.x = 3
    _run_subroutine(mpu, labels["ROOM_SETUP_DISPLAY"])
    mem[labels["ZP_HERO_X"]] = labels["HERO_MAX_X_CC"] - 2
    mem[labels["ZP_HERO_Y"]] = y_floor - 10
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_FALLING"]
    mem[labels["ZP_HERO_JUMP_DIR"]] = labels["HERO_FACING_RIGHT"]
    mem[labels["ZP_HERO_FALL_IDX"]] = 2
    mem[labels["ZP_HERO_ANIM_SET"]] = labels["HERO_FALL"]
    for _ in range(6):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["CUR_ROOM_ID"]] == 2:
            assert mem[labels["ZP_HERO_X"]] == 0
            assert mem[labels["ZP_HERO_STATE"]] in (labels["HERO_STATE_FALLING"], labels["HERO_STATE_STANDING"])
            assert mem[labels["ZP_HERO_JUMP_DIR"]] == labels["HERO_FACING_RIGHT"]
            break
    assert mem[labels["CUR_ROOM_ID"]] == 2

    # E) Refused transition into blocked target room (Room 4 -> Room 5 where col 0..1 has solid wall):
    # Must record 0 writes to SCREEN_VRAM and keep Room 4 maps & cur_room_id == 4 intact!
    mpu.x = 4
    _run_subroutine(mpu, labels["ROOM_DRAW"])
    mpu.x = 4
    _run_subroutine(mpu, labels["ROOM_SETUP_DISPLAY"])
    mem[labels["ZP_HERO_X"]] = labels["HERO_MAX_X_CC"]
    mem[labels["ZP_HERO_Y"]] = y_floor
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_STANDING"]
    mem[labels["ZP_HERO_FACING"]] = labels["HERO_FACING_RIGHT"]
    mem[labels["ZP_HERO_ANIM_SET"]] = labels["HERO_WALK_RIGHT"]
    mem[labels["ZP_HERO_ANIM_FRAME"]] = 2
    old_bmap = list(mem[labels["ROOM_BLOCK_MAP"] : labels["ROOM_BLOCK_MAP"] + 120])
    old_lmap = list(mem[labels["ROOM_LADDER_MAP"] : labels["ROOM_LADDER_MAP"] + 120])

    om = ObservableMemory(subject=mem)
    mpu_obs = MPU(memory=om)
    mpu_obs.reset()
    vram_writes: list[int] = []
    om.subscribe_to_write(range(labels["SCREEN_VRAM"], labels["SCREEN_VRAM"] + 960), lambda a, _v: vram_writes.append(a))

    mem[labels["ZP_JOY_CURR"]] = JOY_RIGHT
    cyc_probe_refuse = _run_subroutine(mpu_obs, labels["GAME_UPDATE"])
    assert mem[labels["CUR_ROOM_ID"]] == 4
    assert mem[labels["ZP_HERO_X"]] == labels["HERO_MAX_X_CC"]
    assert mem[labels["ZP_HERO_ANIM_FRAME"]] == labels["HERO_STAND_FRAME"]
    assert vram_writes == [], "Refused room transition must not touch SCREEN_VRAM"
    assert list(mem[labels["ROOM_BLOCK_MAP"] : labels["ROOM_BLOCK_MAP"] + 120]) == old_bmap
    assert list(mem[labels["ROOM_LADDER_MAP"] : labels["ROOM_LADDER_MAP"] + 120]) == old_lmap
    assert cyc_probe_refuse < 20_000


# ---------------------------------------------------------------------------
# 3. Vertical Ladder Up / Down Transitions, Refusal & Bottom Fall Game Over
# ---------------------------------------------------------------------------


def test_vertical_ladder_transitions_refusal_and_fall_gameover(tmp_path: Path) -> None:
    """Verify ladder UP/DOWN room transitions, missing-ladder refusal, and bottom fall Game Over."""
    xex, lab = _build_synthetic_multiroom_xex(tmp_path)
    mpu, mem, labels = _fresh_emu(xex, lab)

    mem[labels["ZP_CURRENT_STATE"]] = labels["STATE_GAME"]
    mem[labels["ZP_NEXT_STATE"]] = 0xFF
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    mem[labels["ZP_TRIG_CURR"]] = 1
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["CUR_ROOM_ID"]] == 2

    # Position hero on Room 2's ladder near the top edge (x = 40 -> col 10)
    mem[labels["ZP_HERO_X"]] = 10 * 4
    mem[labels["ZP_HERO_Y"]] = labels["HERO_MIN_PMG_Y"] + 2
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_ON_LADDER"]
    mem[labels["ZP_HERO_ANIM_SET"]] = labels["HERO_UP_DOWN"]
    mem[labels["ZP_JOY_CURR"]] = JOY_UP

    # Climb UP -> transitions to Room 1 at y = HERO_BOTTOM_EDGE_PMG_Y, same x, ON_LADDER
    for _ in range(10):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["CUR_ROOM_ID"]] == 1:
            break
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_X"]] == 10 * 4
    assert mem[labels["ZP_HERO_Y"]] == labels["HERO_BOTTOM_EDGE_PMG_Y"]
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_ON_LADDER"]
    assert mem[labels["ZP_HERO_ANIM_SET"]] == labels["HERO_UP_DOWN"]

    # Keep climbing UP at top of Room 1 (room_up[1] == 0) -> stops cleanly at HERO_MIN_PMG_Y
    for _ in range(185):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
    assert mem[labels["CUR_ROOM_ID"]] == 1
    assert mem[labels["ZP_HERO_Y"]] == labels["HERO_MIN_PMG_Y"]
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_ON_LADDER"]

    # Descend DOWN back through Room 1 -> Room 2 -> Room 6!
    mem[labels["ZP_JOY_CURR"]] = JOY_DOWN
    seen_rooms = [mem[labels["CUR_ROOM_ID"]]]
    for _ in range(650):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        rid = mem[labels["CUR_ROOM_ID"]]
        if rid != seen_rooms[-1]:
            seen_rooms.append(rid)
            assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_ON_LADDER"]
            assert mem[labels["ZP_HERO_Y"]] == labels["HERO_MIN_PMG_Y"]
        if rid == 6 and mem[labels["ZP_HERO_Y"]] >= labels["HERO_BOTTOM_EDGE_PMG_Y"]:
            break
    assert seen_rooms == [1, 2, 6]
    assert mem[labels["CUR_ROOM_ID"]] == 6

    # Keep holding DOWN at bottom of Room 6: Room 7 (room_down[6]) has NO ladder at col 10 -> REFUSED!
    # Hero must stay in Room 6 at y = HERO_BOTTOM_EDGE_PMG_Y in ON_LADDER, 0 Game Over, 0 VRAM writes!
    om = ObservableMemory(subject=mem)
    mpu_obs = MPU(memory=om)
    mpu_obs.reset()
    vram_writes: list[int] = []
    om.subscribe_to_write(range(labels["SCREEN_VRAM"], labels["SCREEN_VRAM"] + 960), lambda a, _v: vram_writes.append(a))
    for _ in range(5):
        _run_subroutine(mpu_obs, labels["GAME_UPDATE"])
    assert mem[labels["CUR_ROOM_ID"]] == 6
    assert mem[labels["ZP_HERO_Y"]] == labels["HERO_BOTTOM_EDGE_PMG_Y"]
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_ON_LADDER"]
    assert mem[labels["ZP_HERO_FELL_OUT"]] == 0
    assert vram_writes == []

    # Falling out the bottom of Room 6 (even though room_down[6] == 7 != 0!) MUST still end game (Game Over)
    mem[labels["ZP_HERO_X"]] = 20 * 4
    mem[labels["ZP_HERO_Y"]] = labels["PLAYFIELD_BOTTOM_PMG_Y"] - 2
    mem[labels["ZP_HERO_STATE"]] = labels["HERO_STATE_FALLING"]
    mem[labels["ZP_HERO_ANIM_SET"]] = labels["HERO_FALL"]
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    for _ in range(4):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["ZP_HERO_FELL_OUT"]] != 0:
            break
    assert mem[labels["CUR_ROOM_ID"]] == 6
    assert mem[labels["ZP_HERO_FELL_OUT"]] == 1
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]


# ---------------------------------------------------------------------------
# 4. Real Game XEX Horizontal Transitions & Cycle Budget
# ---------------------------------------------------------------------------


def test_real_game_xex_horizontal_transitions_and_cycle_budget() -> None:
    """Verify real funky_koval.xex switches between neighbour rooms derived from rooms.yaml within budget."""
    mpu, mem, labels = _fresh_emu()
    doc: dict[str, Any] = yaml.safe_load(ROOMS_YAML.read_text(encoding="utf-8"))
    start_id = int(doc["start"]["room"])
    rooms_by_pos = {(int(r["pos"][0]), int(r["pos"][1])): int(r["id"]) for r in doc["rooms"]}
    start_room = next(r for r in doc["rooms"] if int(r["id"]) == start_id)
    gx, gy = int(start_room["pos"][0]), int(start_room["pos"][1])
    left_id = rooms_by_pos.get((gx - 1, gy), 0)
    right_id = rooms_by_pos.get((gx + 1, gy), 0)
    assert left_id != 0 and right_id != 0, "Expected horizontal neighbours on start room in rooms.yaml"

    mem[labels["ZP_CURRENT_STATE"]] = labels["STATE_GAME"]
    mem[labels["ZP_NEXT_STATE"]] = 0xFF
    mem[labels["ZP_JOY_CURR"]] = JOY_CENTRE
    mem[labels["ZP_TRIG_CURR"]] = 1
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    _run_subroutine(mpu, labels["GAME_ENTER"])
    assert mem[labels["CUR_ROOM_ID"]] == start_id

    # Let hero land
    for _ in range(30):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
            break

    # Walk LEFT into left_id and measure accepted switch cycles
    mem[labels["ZP_JOY_CURR"]] = JOY_LEFT
    switch_cyc = 0
    for _ in range(40):
        c = _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["CUR_ROOM_ID"]] == left_id:
            switch_cyc = c
            break
    assert mem[labels["CUR_ROOM_ID"]] == left_id
    assert mem[labels["ZP_HERO_X"]] == labels["HERO_MAX_X_CC"]
    # Full room load (probe + blank + room_draw + setup_display + anim_init + PMG + commit) fits in < 4 PAL frames (~142k cyc)
    assert 0 < switch_cyc < 142_000, f"Room switch exceeded budget: {switch_cyc} cycles"

    # Walk RIGHT back into start_id
    mem[labels["ZP_JOY_CURR"]] = JOY_RIGHT
    for _ in range(40):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if mem[labels["CUR_ROOM_ID"]] == start_id:
            break
    assert mem[labels["CUR_ROOM_ID"]] == start_id
    assert mem[labels["ZP_HERO_X"]] == 0
