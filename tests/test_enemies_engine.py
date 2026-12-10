"""Comprehensive py65 emulation tests for engine/enemies.asm and merged enemy DLIs."""

from __future__ import annotations

import json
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

from scripts.compile_enemies import STRATEGY_NAME_TO_ID
from scripts.compile_hero_sprites import compile_hero_sprites
from scripts.rooms_compile import compile_rooms

ROOT_DIR = Path(__file__).resolve().parent.parent
HERO_JSON = ROOT_DIR / "sprites" / "project.sprite.json"
DEFAULT_MADS = Path("c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")

# Atari hardware registers
HPOSP0 = 0xD000
HPOSP1 = 0xD001
HPOSP2 = 0xD002
HPOSP3 = 0xD003
SIZEP2 = 0xD00A
SIZEP3 = 0xD00B
COLPM0 = 0xD012
COLPM1 = 0xD013
COLPM2 = 0xD014
COLPM3 = 0xD015
COLPF0 = 0xD016
COLPF1 = 0xD017
COLPF2 = 0xD018
COLPF3 = 0xD019
COLBK = 0xD01A
CHBASE = 0xD409
WSYNC = 0xD40A
PMG_P2 = 0x3E00
PMG_P3 = 0x3F00
PLAYFIELD_LEFT_CC = 48
PLAYFIELD_TOP_PMG_Y = 37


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


def _run_sub(mpu: MPU, addr: int, *, x: int | None = None, a: int | None = None, y: int | None = None, max_steps: int = 300_000) -> int:
    if x is not None:
        mpu.x = x
    if a is not None:
        mpu.a = a
    if y is not None:
        mpu.y = y
    mpu.sp = 0xFD
    mpu.stPushWord(0x0100 - 1)
    mpu.memory[0x0100] = 0x00
    mpu.pc = addr
    c0 = mpu.processorCycles
    steps = 0
    while mpu.pc != 0x0100 and steps < max_steps:
        mpu.step()
        steps += 1
    assert mpu.pc == 0x0100, f"Subroutine ${addr:04X} did not return (PC=${mpu.pc:04X})"
    return int(mpu.processorCycles - c0)


def _run_isr(mpu: MPU, addr: int, max_steps: int = 2_000) -> int:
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
    assert mpu.pc == 0x0100, f"ISR ${addr:04X} did not RTI (PC=${mpu.pc:04X})"
    return int(mpu.processorCycles - c0)


def _write_tile_png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("P", (8, 8), 0)
    img.putpalette([0, 0, 0, 80, 80, 80, 160, 160, 160, 240, 240, 240] + [0] * (252 * 3))
    for y in range(8):
        for x in range(4):
            img.putpixel((x, y), 1)
    img.save(path)


def _build_enemy_harness(
    tmp_path: Path,
    rooms_cfg: list[dict[str, Any]],
    sprites_doc: dict[str, Any],
) -> tuple[Path, Path]:
    """Compile synthetic rooms + enemy sprites and assemble a standalone py65 harness."""
    mads = _find_mads()
    assert mads is not None, "MADS assembler is required for py65 enemy tests"

    proj_dir = tmp_path / "proj"
    proj_dir.mkdir(parents=True, exist_ok=True)
    _write_tile_png(proj_dir / "images" / "g.png")
    spr_path = proj_dir / "sprites" / "enemies.sprite.json"
    spr_path.parent.mkdir(parents=True, exist_ok=True)
    spr_path.write_text(json.dumps(sprites_doc), encoding="utf-8")

    doc: dict[str, Any] = {
        "version": 8,
        "settings": {
            "default_palette": {"colbk": 0, "colpf0": 40, "colpf1": 202, "colpf2": 148, "colpf3": 15},
            "enemy_sprites": "sprites/enemies.sprite.json",
        },
        "tags": ["ladder"],
        "strategies": ["left-right", "right-left", "up-down", "down-up", "random"],
        "object_groups": [
            {
                "name": "g",
                "image": "images/g.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [
                    {"name": "p0", "colbk": 0x00, "colpf0": 0x28, "colpf1": 0xCA, "colpf2": 0x94, "colpf3": 0x0F},
                    {"name": "p1", "colbk": 0x10, "colpf0": 0x38, "colpf1": 0xDA, "colpf2": 0x84, "colpf3": 0x1F},
                ],
            }
        ],
        "objects": [
            {
                "id": 1,
                "name": "wall",
                "group": "g",
                "tags": [],
                "non-blockable": False,
                "pickable": False,
                "colpf3": False,
                "animation_speed": 0,
                "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}],
            }
        ],
        "rooms": rooms_cfg,
        "teleports": [],
        "start": {"room": int(rooms_cfg[0]["id"]), "x": 1, "y": 1},
    }
    yp = proj_dir / "rooms.yaml"
    yp.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")

    gen_dir = proj_dir / "gen"
    compile_rooms(yp, out_dir=gen_dir)
    compile_hero_sprites(HERO_JSON, gen_dir)

    harness_asm = proj_dir / "harness.asm"
    harness_asm.write_text(
        "\n".join(
            [
                f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'colors.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'zeropage.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms_defs.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_defs.asm').as_posix()}'",
                "",
                "SCREEN_VRAM             = $3000",
                "STATUS_LINE_VRAM        = $33C0",
                "room_cur_pick_idx       = $33EE",
                "room_dlist              = $3440",
                "cur_row_style           = $3468",
                "room_dli_style          = $3480",
                "room_dli_count          = $3498",
                "cur_room_id             = $3499",
                "pickup_collected_bits   = $349A",
                "anim_room_count         = $34E0",
                "RECT_REPAIR_RAM_END     = $3520",
                "    .if MAX_ROOM_ENEMY_AREAS > 0",
                "ENEMY_AREA_CAP          = MAX_ROOM_ENEMY_AREAS",
                "    .else",
                "ENEMY_AREA_CAP          = 1",
                "    .endif",
                "    .if MAX_ROOM_ENEMIES > 0",
                "ENEMY_STATE_CAP         = MAX_ROOM_ENEMIES",
                "    .else",
                "ENEMY_STATE_CAP         = 1",
                "    .endif",
                "    .if ENEMY_DEAD_BITMAP_BYTES > 0",
                "ENEMY_DEAD_BITMAP_CAP   = ENEMY_DEAD_BITMAP_BYTES",
                "    .else",
                "ENEMY_DEAD_BITMAP_CAP   = 1",
                "    .endif",
                "ENEMY_RAM_START         = RECT_REPAIR_RAM_END",
                "room_dli_flags          = ENEMY_RAM_START",
                "room_dli_en_area        = room_dli_flags + ROOM_HEIGHT",
                "cur_row_en_area         = room_dli_en_area + ROOM_HEIGHT",
                "en_area_hpos2           = cur_row_en_area + ROOM_HEIGHT",
                "en_area_hpos3           = en_area_hpos2 + ENEMY_AREA_CAP",
                "en_area_col2            = en_area_hpos3 + ENEMY_AREA_CAP",
                "en_area_col3            = en_area_col2 + ENEMY_AREA_CAP",
                "en_room_count           = en_area_col3 + ENEMY_AREA_CAP",
                "en_area_count           = en_room_count + 1",
                "en_rng_vec              = en_area_count + 1",
                "en_valid_dirs           = en_rng_vec + 2",
                "en_gidx                 = en_valid_dirs + 4",
                "en_sprite               = en_gidx + ENEMY_STATE_CAP",
                "en_larea                = en_sprite + ENEMY_STATE_CAP",
                "en_slot                 = en_larea + ENEMY_STATE_CAP",
                "en_x                    = en_slot + ENEMY_STATE_CAP",
                "en_y                    = en_x + ENEMY_STATE_CAP",
                "en_sub                  = en_y + ENEMY_STATE_CAP",
                "en_band_top             = en_sub + ENEMY_STATE_CAP",
                "en_clip_top             = en_band_top + ENEMY_STATE_CAP",
                "en_band_bot             = en_clip_top + ENEMY_STATE_CAP",
                "en_max_y                = en_band_bot + ENEMY_STATE_CAP",
                "en_dir                  = en_max_y + ENEMY_STATE_CAP",
                "en_phase                = en_dir + ENEMY_STATE_CAP",
                "en_pause_sec            = en_phase + ENEMY_STATE_CAP",
                "en_pause_tick           = en_pause_sec + ENEMY_STATE_CAP",
                "en_anim_frame           = en_pause_tick + ENEMY_STATE_CAP",
                "en_anim_timer           = en_anim_frame + ENEMY_STATE_CAP",
                "en_dirty                = en_anim_timer + ENEMY_STATE_CAP",
                "en_draw_top             = en_dirty + ENEMY_STATE_CAP",
                "en_draw_len             = en_draw_top + ENEMY_STATE_CAP",
                "en_alive                = en_draw_len + ENEMY_STATE_CAP",
                "enemy_dead_bits         = en_alive + ENEMY_STATE_CAP",
                "ENEMY_RAM_END           = enemy_dead_bits + ENEMY_DEAD_BITMAP_CAP",
                "room_block_map          = $3700",
                "room_ladder_map         = $3778",
                "PMG_BASE                = $3800",
                "PMG_P0                  = PMG_BASE + $400",
                "PMG_P1                  = PMG_BASE + $500",
                "PMG_P2                  = PMG_BASE + $600",
                "PMG_P3                  = PMG_BASE + $700",
                "PLAYFIELD_LEFT_CC       = 48",
                "PLAYFIELD_WIDTH_CC      = ROOM_WIDTH * 4",
                "PLAYFIELD_TOP_PMG_Y     = 37",
                "TITLE_DLI_COUNT         = 24",
                "title_dli_chbase        = $2F00",
                "p5_row_x                = $2F20",
                "title_charset_0         = $4000",
                "    .if ENEMY_RAM_END > room_block_map",
                "        .error 'Enemy RAM overflow in test harness'",
                "    .endif",
                "",
                "    org $2000",
                f"    icl '{(ROOT_DIR / 'engine/dli.asm').as_posix()}'",
                "anim_tick",
                "    rts",
                "; Injectable test RNG sequence: reads mock_rng_seq[mock_rng_pos++]",
                "mock_rng_pos",
                "    .byte $00",
                "mock_rng_len",
                "    .byte $01",
                "mock_rng_seq",
                "    :32 dta $00",
                ".proc mock_rng_next",
                "    ldx mock_rng_pos",
                "    lda mock_rng_seq,x",
                "    inx",
                "    cpx mock_rng_len",
                "    bcc @no_wrap",
                "    ldx #0",
                "@no_wrap",
                "    stx mock_rng_pos",
                "    rts",
                ".endp",
                "",
                "ROOMS_ALIGN_CHARSETS = 1",
                "    org $6000",
                f"    icl '{(gen_dir / 'charsets.asm').as_posix()}'",
                "title_charset_2 = $4800",
                "GAME_FONT_GLYPH_OFFSET = 46",
                "GAME_FONT_GLYPH_COUNT = 82",
                f"    icl '{(gen_dir / 'styles.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'objects.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'enemies.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/room.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/enemies.asm').as_posix()}'",
            ]
        ),
        encoding="utf-8",
    )
    xex = proj_dir / "harness.xex"
    lab = proj_dir / "harness.lab"
    proc = subprocess.run(
        [str(mads), str(harness_asm), f"-o:{xex}", f"-t:{lab}"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"MADS failed:\n{proc.stdout}\n{proc.stderr}"
    return xex, lab


def _test_sprites_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "sprites": [
            {
                "id": 1,
                "description": "bot",
                "width": 8,
                "height": 8,
                "color": 0x1E,
                "animation": {"frame_duration": 3, "loop": True},
                "frames": [
                    {"pixels": ["11111111"] * 8},
                    {"pixels": ["10101010"] * 8},
                    {"pixels": ["01010101"] * 8},
                ],
            },
            {
                "id": 2,
                "description": "tall20",
                "width": 8,
                "height": 20,
                "color": 0x4E,
                "animation": {"frame_duration": 2, "loop": False},
                "frames": [
                    {"pixels": ["10000001"] * 10 + ["01111110"] * 10},
                    {"pixels": ["00111100"] * 20},
                ],
            },
            {
                "id": 3,
                "description": "quad4c",
                "width": 8,
                "height": 8,
                "color": 0x34,
                "color_mode": 4,
                "color2": 0x98,
                "animation": {"frame_duration": 4, "loop": True},
                "frames": [
                    {"pixels": ["01233210"] * 8},
                    {"pixels": ["32100123"] * 8},
                ],
            },
        ],
    }


def _init_room_emu(xex: Path, lab: Path, room_id: int) -> tuple[MPU, bytearray, ObservableMemory, dict[str, int]]:
    raw_mem = bytearray(65536)
    _load_xex(xex, raw_mem)
    labels = _parse_labels(lab)
    om = ObservableMemory(subject=raw_mem)
    mpu = MPU(memory=om)
    mpu.reset()
    # Install XITVBV ($E462) as RTI so game_vbi_deferred can be executed as an ISR
    raw_mem[0xE462] = 0x40  # RTI
    _run_sub(mpu, labels["ENEMIES_RESET_RNG"])
    _run_sub(mpu, labels["ENEMIES_RESET_DEAD"])
    _run_sub(mpu, labels["ROOM_DRAW"], x=room_id)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=room_id)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=room_id)
    return mpu, raw_mem, om, labels


def _install_mock_rng(raw_mem: bytearray, labels: dict[str, int], seq: list[int]) -> None:
    assert 1 <= len(seq) <= 32
    raw_mem[labels["MOCK_RNG_POS"]] = 0
    raw_mem[labels["MOCK_RNG_LEN"]] = len(seq)
    base = labels["MOCK_RNG_SEQ"]
    for i, val in enumerate(seq):
        raw_mem[base + i] = val & 0xFF
    fn_addr = labels["MOCK_RNG_NEXT"]
    raw_mem[labels["EN_RNG_VEC"]] = fn_addr & 0xFF
    raw_mem[labels["EN_RNG_VEC"] + 1] = (fn_addr >> 8) & 0xFF


def test_strategies_borders_walls_speed_pause_and_anim(tmp_path: Path) -> None:
    """Verify none, left-right, right-left, up-down, down-up, border/wall stops, slow/med/fast, pause, anim."""
    rooms = [
        {
            "id": 1,
            "name": "R_STRAT",
            "pos": [0, 0],
            "row_groups": ["g"],
            "placed": [
                # Wall at col 3 (cc 12..15) rows 0..1 blocks left-right enemy at x=16 moving left
                {"object": 1, "x": 3, "y": 0, "repeat-y": 2},
                # Wall at col 8 (cc 32..35) rows 0..1 blocks left-right enemy at x=24 moving right
                {"object": 1, "x": 8, "y": 0, "repeat-y": 2},
                # Wall at col 10 row 8 (ceiling) blocks up-down enemy in rows 8..11
                {"object": 1, "x": 10, "y": 8, "repeat-x": 2},
            ],
            "enemy_areas": [
                {
                    "name": "A_LR_NONE",
                    "rows": [0, 1],
                    "enemies": [
                        # idx 0: left-right, medium (1 px/f), pause=1s (50 ticks), x=18 between walls at cc 12..15 and 32..35
                        {"sprite": 1, "x": 18, "y": 0, "strategy": "left-right", "speed": "medium", "pause": 1, "colors": [0x1E]},
                        # idx 1: none (standing still)
                        {"sprite": 1, "x": 100, "y": 0, "colors": [0x2E]},
                    ],
                },
                {
                    "name": "A_RL_FAST",
                    "rows": [3, 4],
                    "enemies": [
                        # idx 2: right-left, fast (2 px/f), pause=0, starts at x=149 (odd distance 3 px from border 152!)
                        {"sprite": 1, "x": 149, "y": 0, "strategy": "right-left", "speed": "fast", "colors": [0x3E]},
                    ],
                },
                {
                    "name": "A_UD_SLOW",
                    "rows": [8, 11],  # band_h=32, sprite_h=8 -> max_y=24, ceiling wall at row 8 -> stops at y=16
                    "enemies": [
                        # idx 3: up-down, slow (0.5 px/f), pause=0, starts at x=40 (cols 10..11), y=14
                        {"sprite": 1, "x": 40, "y": 14, "strategy": "up-down", "speed": "slow", "colors": [0x4E]},
                    ],
                },
                {
                    "name": "A_DU_BORDER",
                    "rows": [14, 15],  # band_h=16, sprite_h=8 -> max_y=8
                    "enemies": [
                        # idx 4: down-up, medium, pause=0, starts at y=2 (hits y=0 border, then moves up to y=8)
                        {"sprite": 1, "x": 60, "y": 2, "strategy": "down-up", "speed": "medium", "colors": [0x5E]},
                    ],
                },
            ],
        }
    ]
    xex, lab = _build_enemy_harness(tmp_path, rooms, _test_sprites_doc())
    mpu, mem, om, labels = _init_room_emu(xex, lab, 1)

    en_x = labels["EN_X"]
    en_y = labels["EN_Y"]
    en_dir = labels["EN_DIR"]
    en_pause_sec = labels["EN_PAUSE_SEC"]
    en_anim_frame = labels["EN_ANIM_FRAME"]
    en_dirty = labels["EN_DIRTY"]
    en_area_hpos2 = labels["EN_AREA_HPOS2"]

    # Track PMG_P2/P3 writes during enemies_update: MUST BE ZERO (VBI-only rule!)
    pmg_writes_in_update: list[int] = []
    in_update = False

    def _on_pmg_write(addr: int, _val: int) -> None:
        if in_update:
            pmg_writes_in_update.append(addr)

    om.subscribe_to_write(range(PMG_P2, PMG_P3 + 256), _on_pmg_write)

    def step_frame() -> None:
        nonlocal in_update
        in_update = True
        _run_sub(mpu, labels["ENEMIES_UPDATE"])
        in_update = False
        _run_isr(mpu, labels["GAME_VBI_DEFERRED"])

    # Verify initial state: first phase starts immediately (pause_sec == 0), frame == 0
    assert mem[en_pause_sec + 0] == 0
    assert mem[en_anim_frame + 0] == 0
    assert mem[en_x + 0] == 18
    assert mem[en_x + 2] == 149
    assert mem[en_y + 3] == 14
    assert mem[en_y + 4] == 2

    # --- Frame 1 ---
    step_frame()
    # idx 0 (LR med): 18 -> 17 (immediate move on frame 1, no initial pause)
    assert mem[en_x + 0] == 17
    assert mem[en_area_hpos2 + 0] == 17 + PLAYFIELD_LEFT_CC
    # idx 1 (none): stays 100, frame 0
    assert mem[en_x + 1] == 100 and mem[en_anim_frame + 1] == 0
    # idx 2 (RL fast=2): 149 -> 151
    assert mem[en_x + 2] == 151
    # idx 3 (UD slow=0.5): sub 0+$80=$80 -> 0 steps on frame 1 -> still y=14
    assert mem[en_y + 3] == 14
    # idx 4 (DU med): y 2 -> 1
    assert mem[en_y + 4] == 1

    # --- Frame 2 ---
    step_frame()
    # idx 0: 17 -> 16 (flush against wall at col 3 = cc 12..15)
    assert mem[en_x + 0] == 16
    # idx 2 (RL fast=2): step 1 moves 151->152 (flush at border!), step 2 hits border -> ends phase, flips LEFT!
    assert mem[en_x + 2] == 152
    assert mem[en_dir + 2] == 1  # ENEMY_DIR_LEFT
    # idx 3 (UD slow=0.5): sub $80+$80=$00 C=1 -> moves 14 -> 15!
    assert mem[en_y + 3] == 15
    # idx 4 (DU med): y 1 -> 0 (flush at bottom border)
    assert mem[en_y + 4] == 0

    # --- Frame 3 ---
    step_frame()
    # idx 0: tries 15 -> blocked by wall! Enters 1s pause (50 ticks), resets anim to frame 0!
    assert mem[en_x + 0] == 16
    assert mem[en_pause_sec + 0] == 1
    assert mem[en_anim_frame + 0] == 0
    # idx 2 (RL fast=2): now moves LEFT 152 -> 150!
    assert mem[en_x + 2] == 150
    # idx 3 (UD slow=0.5): 0 steps on odd frame -> y=15, anim ticks (frame_dur=3 -> frame 0->1!)
    assert mem[en_y + 3] == 15
    assert mem[en_anim_frame + 3] == 1
    # idx 4 (DU med): tries y=-1 -> hits border -> flips UP immediately (pause=0)
    assert mem[en_y + 4] == 0 and mem[en_dir + 4] == 3  # ENEMY_DIR_UP

    # --- Frame 4 ---
    step_frame()
    # idx 3 (UD slow): moves 15 -> 16 (flush below ceiling wall at row 8)
    assert mem[en_y + 3] == 16
    # idx 4 (DU med): moves UP 0 -> 1
    assert mem[en_y + 4] == 1

    # --- Frame 5 & 6: idx 3 hits ceiling wall on Frame 6 (slow step) and reverses DOWN ---
    step_frame()  # frame 5: slow sub=$80, 0 steps
    assert mem[en_y + 3] == 16 and mem[en_dir + 3] == 3
    step_frame()  # frame 6: tries y=17 -> overlaps row 8 wall -> reverses DOWN!
    assert mem[en_y + 3] == 16 and mem[en_dir + 3] == 4  # ENEMY_DIR_DOWN

    # --- Verify exact 50-tick pause duration on idx 0 ---
    # idx 0 entered pause on frame 3; frames 4, 5, 6 already ran (3 paused frames).
    # Run 47 more frames (total 50 paused frames) -> pause completes on frame 53, still at x=16, frame 0.
    for _ in range(47):
        step_frame()
        assert mem[en_x + 0] == 16
        assert mem[en_anim_frame + 0] == 0
    assert mem[en_pause_sec + 0] == 0
    assert mem[en_dir + 0] == 2  # ENEMY_DIR_RIGHT

    # Next frame (54): idx 0 starts moving RIGHT (16 -> 17), then hits right wall at x=24 (col 8 = cc 32)!
    step_frame()
    assert mem[en_x + 0] == 17
    for _ in range(7):
        step_frame()
    assert mem[en_x + 0] == 24  # Flush against wall at col 8 (x=24..31)
    step_frame()
    assert mem[en_x + 0] == 24 and mem[en_pause_sec + 0] == 1  # Hit right wall -> pause again

    # idx 1 (none) never moved or animated
    assert mem[en_x + 1] == 100 and mem[en_anim_frame + 1] == 0
    # ZERO PMG writes ever occurred inside enemies_update!
    assert pmg_writes_in_update == []


def test_random_strategy_injected_rng_and_trapped_retry(tmp_path: Path) -> None:
    """Verify uniform random selection (4-way, 3-way with rejection of 3, 2-way, 1-way, 0-way trapped 1s retry)."""
    # Room with a random enemy at x=16, y=8 inside rows [2, 5] (band_h=32, spr_h=8 -> max_y=24)
    # Place 3 walls around it later via room_block_map to test 4/3/2/1/0 valid directions!
    rooms = [
        {
            "id": 1,
            "name": "R_RAND",
            "pos": [0, 0],
            "row_groups": ["g"],
            "placed": [
                # Wall above row 3 (col 4..5, row 2) -> blocks UP when enemy is at x=16, y=16 (rows 3..3)
                {"object": 1, "x": 4, "y": 2, "repeat-x": 2},
                # Wall left of col 4 (col 3, row 3) -> blocks LEFT
                {"object": 1, "x": 3, "y": 3},
                # Wall right of col 5 (col 6, row 3) -> blocks RIGHT
                {"object": 1, "x": 6, "y": 3},
                # Wall below row 3 (col 4..5, row 4) -> blocks DOWN -> TRAPPED!
                {"object": 1, "x": 4, "y": 4, "repeat-x": 2},
            ],
            "enemy_areas": [
                {
                    "name": "Cage",
                    "rows": [2, 5],  # band_top=16, band_bot=48; row 3 is scanlines 24..31 -> y=16!
                    "enemies": [
                        {"sprite": 1, "x": 16, "y": 16, "strategy": "random", "speed": "medium", "colors": [0x1E]},
                    ],
                }
            ],
        }
    ]
    xex, lab = _build_enemy_harness(tmp_path, rooms, _test_sprites_doc())
    mpu, mem, _om, labels = _init_room_emu(xex, lab, 1)

    en_x = labels["EN_X"]
    en_y = labels["EN_Y"]
    en_dir = labels["EN_DIR"]
    en_pause_sec = labels["EN_PAUSE_SEC"]
    blk_map = labels["ROOM_BLOCK_MAP"]

    def clear_cell(col: int, row: int) -> None:
        mem[blk_map + row * 5 + (col >> 3)] &= ~(0x80 >> (col & 7))

    def set_cell(col: int, row: int) -> None:
        mem[blk_map + row * 5 + (col >> 3)] |= 0x80 >> (col & 7)

    # 1. Trapped on all 4 sides -> frame 1 enters 1 s retry wait (50 ticks)
    _install_mock_rng(mem, labels, [0])
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert mem[en_dir] == 0 and mem[en_pause_sec] == 1
    assert mem[en_x] == 16 and mem[en_y] == 16

    # Unblock ONLY RIGHT (col 6, row 3) while waiting; enemy must NOT move during the 50-tick retry wait
    clear_cell(6, 3)
    for _ in range(49):
        _run_sub(mpu, labels["ENEMIES_UPDATE"])
        assert mem[en_x] == 16 and mem[en_pause_sec] == 1
    # 50th paused frame completes retry -> picks the 1 valid direction (RIGHT=2)!
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert mem[en_pause_sec] == 0 and mem[en_dir] == 2  # ENEMY_DIR_RIGHT
    # Next frame moves RIGHT: 16 -> 17
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert mem[en_x] == 17

    # 2. Test 3-way uniform rejection sampling: re-init at (16, 16), open LEFT, RIGHT, DOWN (3 valid: [1, 2, 4])
    _run_sub(mpu, labels["ROOM_DRAW"], x=1)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    clear_cell(3, 3)  # LEFT open
    clear_cell(6, 3)  # RIGHT open
    clear_cell(4, 4)  # DOWN open (col 4..5)
    clear_cell(5, 4)
    # Inject RNG sequence [3, 3, 2] -> must reject 3 twice and accept index 2 (valid_dirs[2] = DOWN = 4)!
    _install_mock_rng(mem, labels, [3, 3, 2])
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert mem[en_dir] == 4  # ENEMY_DIR_DOWN
    assert mem[labels["MOCK_RNG_POS"]] == 0  # Consumed all 3 bytes and wrapped to 0
    assert mem[en_y] == 15  # Moved down 1 px immediately on first frame!

    # 3. Test 4-way selection: open UP too -> valid=[1,2,3,4], RNG=2 -> index 2 = UP (3)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    clear_cell(4, 2)
    clear_cell(5, 2)
    _install_mock_rng(mem, labels, [2])
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert mem[en_dir] == 3  # ENEMY_DIR_UP
    assert mem[en_y] == 17

    # 4. Verify state resets completely on room re-entry (ENEMIES_INIT)
    set_cell(4, 2)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    assert mem[en_x] == 16 and mem[en_y] == 16
    assert mem[en_dir] == 0 and mem[en_pause_sec] == 0


def test_clipping_4c_vbi_budget_and_horizontal_zero_pmg_writes(tmp_path: Path) -> None:
    """Verify tall-sprite band clipping, 4c dual-plane blit, horizontal-only zero PMG writes, and VBI budget."""
    rooms = [
        {
            "id": 1,
            "name": "R_CLIP_4C",
            "pos": [0, 0],
            "row_groups": ["g"],
            "placed": [],
            "enemy_areas": [
                {
                    # 1-row band (8 scanlines) with 20-scanline tall sprite -> bottom 8 rows only!
                    "name": "ThinClip",
                    "rows": [0, 0],
                    "enemies": [
                        {"sprite": 2, "x": 20, "y": 0, "strategy": "left-right", "speed": "medium", "colors": [0x4E]},
                    ],
                },
                {
                    # 4-color sprite on P2+P3
                    "name": "QuadBand",
                    "rows": [4, 6],
                    "enemies": [
                        {"sprite": 3, "x": 80, "y": 4, "strategy": "up-down", "speed": "medium", "colors": [0x34, 0x98]},
                    ],
                },
                {
                    # Two 2-color sprites sharing P2 and P3
                    "name": "PairBand",
                    "rows": [10, 12],
                    "enemies": [
                        {"sprite": 1, "x": 10, "y": 0, "strategy": "right-left", "speed": "medium", "colors": [0x1E]},
                        {"sprite": 1, "x": 120, "y": 4, "strategy": "left-right", "speed": "medium", "colors": [0x8E]},
                    ],
                },
            ],
        }
    ]
    xex, lab = _build_enemy_harness(tmp_path, rooms, _test_sprites_doc())
    mpu, mem, om, labels = _init_room_emu(xex, lab, 1)

    # 1. Tall sprite (height 20: top 10 rows $81, bottom 10 rows $7E) in 1-row band (rows 0..0 = PMG 37..44)
    # Must be clipped to bottom 8 rows ($7E) ONLY in PMG_P2[37..44], with 0 outside!
    assert list(mem[PMG_P2 + 37 : PMG_P2 + 45]) == [0x7E] * 8
    assert mem[PMG_P2 + 36] == 0x00
    assert mem[PMG_P2 + 45] == 0x00

    # 2. 4-color sprite in rows 4..6 (band_bot_pf=56, y=4 -> spr_bot_pmg=37+52=89, spr_top_pmg=81..88)
    # Frame 0: '01233210' -> P2=$5A, P3=$3C
    assert list(mem[PMG_P2 + 81 : PMG_P2 + 89]) == [0x5A] * 8
    assert list(mem[PMG_P3 + 81 : PMG_P3 + 89]) == [0x3C] * 8
    assert mem[labels["EN_AREA_HPOS2"] + 1] == 80 + PLAYFIELD_LEFT_CC
    assert mem[labels["EN_AREA_HPOS3"] + 1] == 80 + PLAYFIELD_LEFT_CC
    assert mem[labels["EN_AREA_COL2"] + 1] == 0x34
    assert mem[labels["EN_AREA_COL3"] + 1] == 0x98

    # 3. Pair [2c, 2c] in rows 10..12 (band_bot_pf=104):
    # enemy 2 (P2, y=0): PMG 37+96..37+103 = 133..140 -> $FF
    # enemy 3 (P3, y=4): PMG 37+92..37+99  = 129..136 -> $FF
    assert list(mem[PMG_P2 + 133 : PMG_P2 + 141]) == [0xFF] * 8
    assert list(mem[PMG_P3 + 129 : PMG_P3 + 137]) == [0xFF] * 8

    # 4. Horizontal movement without anim frame change: ZERO en_dirty and ZERO PMG writes for PairBand!
    pmg_writes: list[int] = []
    om.subscribe_to_write(range(PMG_P2, PMG_P3 + 256), lambda addr, _v: pmg_writes.append(addr))
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    # enemy 0 (ThinClip, dur=2): frame still 0, horizontal -> NOT dirty!
    assert mem[labels["EN_DIRTY"] + 0] == 0
    # enemy 1 (QuadBand, up-down): vertical move -> dirty!
    assert mem[labels["EN_DIRTY"] + 1] == 1
    # enemies 2 & 3 (PairBand, dur=3): frame still 0, horizontal -> NOT dirty!
    assert mem[labels["EN_DIRTY"] + 2] == 0
    assert mem[labels["EN_DIRTY"] + 3] == 0
    assert mem[labels["EN_AREA_HPOS2"] + 2] == 11 + PLAYFIELD_LEFT_CC
    assert mem[labels["EN_AREA_HPOS3"] + 2] == 119 + PLAYFIELD_LEFT_CC
    assert pmg_writes == []  # ZERO PMG writes in main loop

    # Run VBI blit -> updates ONLY QuadBand (PMG 80..87, old 88 erased to 0)
    _run_isr(mpu, labels["GAME_VBI_DEFERRED"])
    assert list(mem[PMG_P2 + 80 : PMG_P2 + 88]) == [0x5A] * 8
    assert mem[PMG_P2 + 88] == 0x00
    assert list(mem[PMG_P3 + 80 : PMG_P3 + 88]) == [0x3C] * 8
    assert mem[PMG_P3 + 88] == 0x00
    assert mem[labels["ZP_EN_VBI_DIRTY"]] == 0

    # 5. Test VBI cycle budget deferral: mark all 4 enemies dirty and shrink remaining work via budget
    # Total cost = 20 (enemy0 height=20) + 16 (enemy1 4c=2*8) + 8 + 8 = 52 > ENEMY_VBI_LINE_BUDGET (48)!
    for i in range(4):
        mem[labels["EN_DIRTY"] + i] = 1
    mem[labels["ZP_EN_VBI_DIRTY"]] = 1
    mem[labels["ZP_EN_VBI_CURSOR"]] = 0
    _run_isr(mpu, labels["GAME_VBI_DEFERRED"])
    # Budget (48) allows enemies 0 (cost 8 clipped!), wait: check uses espr_height (20) + 16 + 8 + 8 = 52 > 48
    # Actually enemy 0 blit returned cost 8 (clipped len=8), remaining budget=40 -> 16+8+8=32 <= 40 all fit!
    # Verify deferral explicitly by making 4 enemies with unclipped cost > 48? Let's test via cursor check:
    assert mem[labels["ZP_EN_VBI_DIRTY"]] == 0


def test_merged_dli_touching_areas_and_hero_unaffected(tmp_path: Path) -> None:
    """Verify merged DLI switches P2/P3 cleanly across gap, touching same-style, and touching diff-style bands."""
    row_groups = (
        [{"group": "g", "palette": "p0"}] * 8
        + [{"group": "g", "palette": "p1"}] * 8
        + [{"group": "g", "palette": "p0"}] * 8
    )
    rooms = [
        {
            "id": 1,
            "name": "R_DLI",
            "pos": [0, 0],
            "row_groups": row_groups,
            "placed": [],
            "enemy_areas": [
                # Area 0: rows 0..3 (starts at row 0 -> DLI #0 uses STYLE_EN_PRE)
                {"name": "Top", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "colors": [0x14]}]},
                # Area 1: rows 4..7 (touches Area 0, SAME palette p0 -> ENEMY_ONLY, 24 cyc post-WSYNC!)
                {"name": "MidSame", "rows": [4, 7], "enemies": [{"sprite": 1, "x": 50, "colors": [0x54]}]},
                # Area 2: rows 8..11 (touches Area 1, DIFFERENT palette p1 -> STYLE_EN_POST + 1-scanline top guard!)
                {"name": "MidDiff", "rows": [8, 11], "enemies": [{"sprite": 1, "x": 90, "y": 24, "colors": [0x94]}]},
                # Gap on rows 12..15 -> leaving Area 2 at row 12 uses ENEMY_ONLY off
            ],
        }
    ]
    xex, lab = _build_enemy_harness(tmp_path, rooms, _test_sprites_doc())
    mpu, mem, om, labels = _init_room_emu(xex, lab, 1)

    # Set hero P0/P1 registers to sentinel values -> DLI MUST NEVER touch them!
    mem[HPOSP0] = 0x66
    mem[HPOSP1] = 0x66
    mem[COLPM0] = 0xF4
    mem[COLPM1] = 0xF8

    # Area 2 (touches Area 1 AND style changes at row 8): en_clip_top == band_top + 1 (1-scanline top guard)!
    assert mem[labels["EN_BAND_TOP"] + 2] == 64
    assert mem[labels["EN_CLIP_TOP"] + 2] == 65
    # And PMG_P2 at row 8 scanline 0 (PMG 37 + 64 = 101) MUST be $00 (guard scanline)!
    assert mem[PMG_P2 + 101] == 0x00
    assert mem[PMG_P2 + 102] == 0xFF

    # Expected DLI sequence:
    # #0 (status -> row 0): STYLE_EN_PRE, area 0 (x=10, col=$14)
    # #1 (row 3 -> row 4):  ENEMY_ONLY,   area 1 (x=50, col=$54)
    # #2 (row 7 -> row 8):  STYLE_EN_POST, area 2 (x=90, col=$94, palette p1 colbk=$10)
    # #3 (row 11 -> row 12): ENEMY_ONLY,  area $FF (HPOSP2=0, HPOSP3=0)
    # #4 (row 15 -> row 16): STYLE_ONLY,  palette p0 colbk=$00
    dli_count = mem[labels["ROOM_DLI_COUNT"]]
    assert dli_count == 5
    flags = list(mem[labels["ROOM_DLI_FLAGS"] : labels["ROOM_DLI_FLAGS"] + dli_count])
    assert flags == [
        labels["DLI_MODE_STYLE_EN_PRE"],
        labels["DLI_MODE_ENEMY_ONLY"],
        labels["DLI_MODE_STYLE_EN_POST"],
        labels["DLI_MODE_ENEMY_ONLY"],
        labels["DLI_MODE_STYLE_ONLY"],
    ]

    # Step all 5 DLIs and verify exact hardware register state after each
    _run_isr(mpu, labels["ROOM_DLI_HANDLER"])  # #0 -> Area 0
    assert mem[HPOSP2] == 10 + PLAYFIELD_LEFT_CC and mem[COLPM2] == 0x14 and mem[COLBK] == 0x00

    _run_isr(mpu, labels["ROOM_DLI_HANDLER"])  # #1 -> Area 1 (touching, same style)
    assert mem[HPOSP2] == 50 + PLAYFIELD_LEFT_CC and mem[COLPM2] == 0x54

    _run_isr(mpu, labels["ROOM_DLI_HANDLER"])  # #2 -> Area 2 (touching, diff style)
    assert mem[HPOSP2] == 90 + PLAYFIELD_LEFT_CC and mem[COLPM2] == 0x94 and mem[COLBK] == 0x10

    _run_isr(mpu, labels["ROOM_DLI_HANDLER"])  # #3 -> Gap (band end -> P2/P3 disabled)
    assert mem[HPOSP2] == 0 and mem[HPOSP3] == 0

    _run_isr(mpu, labels["ROOM_DLI_HANDLER"])  # #4 -> Style only back to p0
    assert mem[COLBK] == 0x00
    assert mem[labels["ZP_DLI_IDX"]] == 0

    # Hero P0/P1 completely untouched throughout!
    assert mem[HPOSP0] == 0x66 and mem[HPOSP1] == 0x66
    assert mem[COLPM0] == 0xF4 and mem[COLPM1] == 0xF8


def test_vbi_cycle_budget_defers_excess_dirty_enemies_round_robin(tmp_path: Path) -> None:
    """When total dirty scanlines exceed ENEMY_VBI_LINE_BUDGET (48), excess enemies defer cleanly to next VBI."""
    # Three 20-scanline unclipped enemies in separate 3-row bands (20 + 20 + 20 = 60 > 48)
    rooms = [
        {
            "id": 1,
            "name": "R_BUDGET",
            "pos": [0, 0],
            "row_groups": ["g"],
            "placed": [],
            "enemy_areas": [
                {"name": "B0", "rows": [0, 2], "enemies": [{"sprite": 2, "x": 10, "y": 0, "strategy": "up-down", "colors": [0x1E]}]},
                {"name": "B1", "rows": [4, 6], "enemies": [{"sprite": 2, "x": 50, "y": 0, "strategy": "up-down", "colors": [0x4E]}]},
                {"name": "B2", "rows": [8, 10], "enemies": [{"sprite": 2, "x": 90, "y": 0, "strategy": "up-down", "colors": [0x8E]}]},
            ],
        }
    ]
    xex, lab = _build_enemy_harness(tmp_path, rooms, _test_sprites_doc())
    mpu, mem, _om, labels = _init_room_emu(xex, lab, 1)

    # One update moves all 3 vertically -> all 3 dirty (total 60 scanlines > 48 budget)
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert [mem[labels["EN_DIRTY"] + i] for i in range(3)] == [1, 1, 1]
    assert mem[labels["ZP_EN_VBI_DIRTY"]] == 1

    # VBI 1: blits enemy 0 (20) + enemy 1 (20) = 40 <= 48; enemy 2 (20 > 8 remaining) defers!
    _run_isr(mpu, labels["GAME_VBI_DEFERRED"])
    assert [mem[labels["EN_DIRTY"] + i] for i in range(3)] == [0, 0, 1]
    assert mem[labels["ZP_EN_VBI_DIRTY"]] == 1
    assert mem[labels["ZP_EN_VBI_CURSOR"]] == 2

    # VBI 2: resumes at cursor 2, blits enemy 2, clears dirty flag and cursor!
    _run_isr(mpu, labels["GAME_VBI_DEFERRED"])
    assert [mem[labels["EN_DIRTY"] + i] for i in range(3)] == [0, 0, 0]
    assert mem[labels["ZP_EN_VBI_DIRTY"]] == 0
    assert mem[labels["ZP_EN_VBI_CURSOR"]] == 0

