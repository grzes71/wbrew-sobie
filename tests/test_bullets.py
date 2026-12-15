"""Comprehensive py65 unit & integration tests for engine/bullets.asm and enemy hit/removal."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from PIL import Image
from py65.devices.mpu6502 import MPU
from py65.memory import ObservableMemory

from scripts.compile_hero_sprites import compile_hero_sprites
from scripts.rooms_compile import compile_rooms

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"
HERO_JSON = ROOT_DIR / "sprites" / "project.sprite.json"
DEFAULT_MADS = Path("c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")

# Atari hardware registers
HPOSP0 = 0xD000
HPOSP1 = 0xD001
HPOSP2 = 0xD002
HPOSP3 = 0xD003
HPOSM0 = 0xD004
HPOSM1 = 0xD005
HPOSM2 = 0xD006
HPOSM3 = 0xD007
SIZEM = 0xD00C
M0PL = 0xD008
M1PL = 0xD009
P0PF = 0xD004
P1PF = 0xD005
P0PL = 0xD00C
P1PL = 0xD00D
TRIG0 = 0xD010
PRIOR = 0xD01B
GRACTL = 0xD01D
HITCLR = 0xD01E
PORTA = 0xD300
DMACTL = 0xD400
SDMCTL = 0x022F

PMG_MISSILES = 0x3B00
PMG_P2 = 0x3E00
PMG_P3 = 0x3F00

JOY_CENTRE = 0x0F
JOY_LEFT = 0x0B
JOY_RIGHT = 0x07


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


def _load_xex(xex_path: Path, mem: bytearray | ObservableMemory) -> None:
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
        for i in range(length):
            mem[start + i] = data[idx + i]
        idx += length


def _run_sub(
    mpu: MPU,
    addr: int,
    *,
    a: int | None = None,
    x: int | None = None,
    y: int | None = None,
    max_steps: int = 300_000,
) -> int:
    if a is not None:
        mpu.a = a
    if x is not None:
        mpu.x = x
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


def _fresh_real_emu(observable: bool = False) -> tuple[MPU, bytearray | ObservableMemory, dict[str, int]]:
    assert XEX_PATH.exists() and LAB_PATH.exists(), "Build funky_koval.xex before running tests"
    labels = _parse_labels(LAB_PATH)
    mem: bytearray | ObservableMemory = ObservableMemory(subject=bytearray(65536)) if observable else bytearray(65536)
    _load_xex(XEX_PATH, mem)
    mpu = MPU(memory=mem)
    return mpu, mem, labels


def _write_tile_png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("P", (8, 8), 0)
    img.putpalette([0, 0, 0, 80, 80, 80, 160, 160, 160, 240, 240, 240] + [0] * (252 * 3))
    for y in range(8):
        for x in range(4):
            img.putpixel((x, y), 1)
    img.save(path)


def _synthetic_sprites_doc() -> dict[str, Any]:
    """2c (8x8) and 4c (8x8) enemy sprites for synthetic bullet-hit tests."""
    rows_2c = ["11111111" for _ in range(8)]
    rows_4c = ["12312312" for _ in range(8)]
    return {
        "version": 1,
        "sprites": [
            {
                "id": 1,
                "description": "bot2c",
                "width": 8,
                "height": 8,
                "color_mode": 2,
                "animation": {"frame_duration": 5, "loop": True},
                "frames": [{"pixels": rows_2c}],
            },
            {
                "id": 2,
                "description": "quad4c",
                "width": 8,
                "height": 8,
                "color_mode": 4,
                "animation": {"frame_duration": 5, "loop": True},
                "frames": [{"pixels": rows_4c}],
            },
        ],
    }


def _build_bullet_harness(
    tmp_path: Path,
    rooms_cfg: list[dict[str, Any]],
    *,
    bullets_asm_override: str | None = None,
) -> tuple[Path, Path]:
    """Compile synthetic rooms + hero/enemy/bullet engine into a standalone py65 harness."""
    mads = _find_mads()
    assert mads is not None, "MADS assembler required for bullet py65 tests"

    proj_dir = tmp_path / "proj"
    proj_dir.mkdir(parents=True, exist_ok=True)
    _write_tile_png(proj_dir / "images" / "g.png")
    spr_path = proj_dir / "sprites" / "enemies.sprite.json"
    spr_path.parent.mkdir(parents=True, exist_ok=True)
    spr_path.write_text(json.dumps(_synthetic_sprites_doc()), encoding="utf-8")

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
            },
            {
                "id": 2,
                "name": "bg_nb",
                "group": "g",
                "tags": [],
                "non-blockable": True,
                "pickable": False,
                "colpf3": False,
                "animation_speed": 0,
                "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}],
            },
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

    if bullets_asm_override is not None:
        bul_path = proj_dir / "custom_bullets.asm"
        bul_path.write_text(bullets_asm_override, encoding="utf-8")
    else:
        bul_path = ROOT_DIR / "engine" / "bullets.asm"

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
                "room_dlist              = $3440",
                "hero_jump_cooldown      = $3464",
                "hero_fall_start_y       = $3465",
                "cur_row_style           = $3468",
                "room_dli_style          = $3480",
                "room_dli_count          = $3498",
                "cur_room_id             = $3499",
                "PICKUP_BITMAP_CAP       = 1",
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
                "BULLET_RAM_START        = ENEMY_RAM_END",
                "BULLET_SLOT_CAP         = 2",
                "bul_active              = BULLET_RAM_START",
                "bul_dir                 = bul_active + BULLET_SLOT_CAP",
                "bul_lead                = bul_dir + BULLET_SLOT_CAP",
                "bul_dist                = bul_lead + BULLET_SLOT_CAP",
                "bul_stage               = bul_dist + BULLET_SLOT_CAP",
                "bul_y                   = bul_stage + BULLET_SLOT_CAP",
                "bul_draw_y              = bul_y + BULLET_SLOT_CAP",
                "bul_drawn               = bul_draw_y + BULLET_SLOT_CAP",
                "bul_vbi_req             = bul_drawn + BULLET_SLOT_CAP",
                "bul_sizem_shadow        = bul_vbi_req + BULLET_SLOT_CAP",
                "bul_m0pl_latch          = bul_sizem_shadow + 1",
                "bul_m1pl_latch          = bul_m0pl_latch + 1",
                "bul_slot_idx            = bul_m1pl_latch + 1",
                "bul_old_lead            = bul_slot_idx + 1",
                "bul_new_lead            = bul_old_lead + 1",
                "bul_sw_x1               = bul_new_lead + 1",
                "bul_sw_x2               = bul_sw_x1 + 1",
                "bul_sw_y1               = bul_sw_x2 + 1",
                "bul_sw_y2               = bul_sw_y1 + 1",
                "bul_best_en             = bul_sw_y2 + 1",
                "bul_best_x              = bul_best_en + 1",
                "bul_tmp                 = bul_best_x + 1",
                "bul_tmp2                = bul_tmp + 1",
                "bul_tmp3                = bul_tmp2 + 1",
                "bul_dli_r0              = bul_tmp3 + 1",
                "bul_dli_r1              = bul_dli_r0 + 1",
                "bul_dli_tmp             = bul_dli_r1 + 1",
                "BULLET_RAM_END          = bul_dli_tmp + 1",
                "room_block_map          = $3700",
                "room_ladder_map         = $3778",
                "PMG_BASE                = $3800",
                "PMG_MISSILES            = PMG_BASE + $300",
                "PMG_P0                  = PMG_BASE + $400",
                "PMG_P1                  = PMG_BASE + $500",
                "PMG_P2                  = PMG_BASE + $600",
                "PMG_P3                  = PMG_BASE + $700",
                "    .if BULLET_RAM_END > room_block_map",
                "        .error 'RAM overflow'",
                "    .endif",
                "",
                "    org $6000",
                "title_charset_2 = $4800",
                "GAME_FONT_GLYPH_OFFSET = 46",
                "GAME_FONT_GLYPH_COUNT = 82",
                "title_charset_0 = $6000",
                "title_dli_chbase = $6000",
                "p5_row_x = $6000",
                "TITLE_DLI_COUNT = 24",
                "anim_tick",
                "    rts",
                f"    icl '{(gen_dir / 'charsets.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'styles.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'objects.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'rooms.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'hero_sprites.asm').as_posix()}'",
                f"    icl '{(gen_dir / 'enemies.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/input.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/dli.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/room.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/status.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/hero.asm').as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/enemies.asm').as_posix()}'",
                f"    icl '{bul_path.as_posix()}'",
                f"    icl '{(ROOT_DIR / 'engine/pickups.asm').as_posix()}'",
            ]
        ),
        encoding="utf-8",
    )

    out_xex = proj_dir / "harness.xex"
    out_lab = proj_dir / "harness.lab"
    res = subprocess.run(
        [str(mads), str(harness_asm), f"-o:{out_xex}", f"-t:{out_lab}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"MADS failed:\n{res.stdout}\n{res.stderr}")
    return out_xex, out_lab


def _load_harness(xex: Path, lab: Path, observable: bool = False) -> tuple[MPU, bytearray | ObservableMemory, dict[str, int]]:
    labels = _parse_labels(lab)
    mem: bytearray | ObservableMemory = ObservableMemory(subject=bytearray(65536)) if observable else bytearray(65536)
    _load_xex(xex, mem)
    mpu = MPU(memory=mem)
    return mpu, mem, labels


def _init_open_room_harness(tmp_path: Path, placed: list[dict[str, Any]] | None = None, enemy_areas: list[dict[str, Any]] | None = None, observable: bool = False):
    rooms = [
        {
            "id": 1,
            "name": "R1",
            "pos": [0, 0],
            "row_groups": ["g"],
            "placed": placed or [{"object": 1, "x": 0, "y": 15, "repeat-x": 40}],
            "enemy_areas": enemy_areas or [],
        }
    ]
    xex, lab = _build_bullet_harness(tmp_path, rooms)
    mpu, mem, labels = _load_harness(xex, lab, observable=observable)
    _run_sub(mpu, labels["ROOM_DRAW"], x=1)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=1)
    _run_sub(mpu, labels["ENEMIES_RESET_RNG"])
    _run_sub(mpu, labels["ENEMIES_RESET_DEAD"])
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    _run_sub(mpu, labels["BULLETS_RESET_FULL"])
    _run_sub(mpu, labels["STATUS_INIT"])
    _run_sub(mpu, labels["HERO_INIT"], x=10, y=14)
    return mpu, mem, labels


# ---------------------------------------------------------------------------
# 1. Input gating: edge detection, ammo 0, dead/falling, 2-slot cap
# ---------------------------------------------------------------------------


def test_fire_edge_ammo_zero_dead_and_two_slot_limit(tmp_path: Path) -> None:
    """Edge detection, ammo 0 blocks, dead hero blocks, 3rd shot blocked while 2 fly, allowed when 1 ends."""
    mpu, mem, labels = _init_open_room_harness(tmp_path)
    _run_sub(mpu, labels["INPUT_INIT"])

    # 1. Ammo == 0 -> pressing FIRE does not shoot or spawn bullet
    mem[PORTA] = JOY_CENTRE
    mem[TRIG0] = 0
    _run_sub(mpu, labels["INPUT_POLL"])
    assert mem[labels["ZP_FIRE_PRESSED"]] == 1
    _run_sub(mpu, labels["HERO_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["BUL_ACTIVE"]] == 0 and mem[labels["BUL_ACTIVE"] + 1] == 0

    # Release FIRE
    mem[TRIG0] = 1
    _run_sub(mpu, labels["INPUT_POLL"])

    # 2. Give ammo = 5, but hero_energy = 0 (dead) -> blocks shot
    _run_sub(mpu, labels["STATUS_AMMO_SET"], a=5, x=0)
    mem[labels["HERO_ENERGY"]] = 0
    mem[TRIG0] = 0
    _run_sub(mpu, labels["INPUT_POLL"])
    _run_sub(mpu, labels["HERO_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["HERO_AMMO_LO"]] == 5
    assert mem[labels["BUL_ACTIVE"]] == 0

    # Restore hero alive, release FIRE
    mem[labels["HERO_ENERGY"]] = labels["HERO_ENERGY_MAX"]
    mem[TRIG0] = 1
    _run_sub(mpu, labels["INPUT_POLL"])

    # 3. Fresh FIRE press -> fires slot 0 (M0), decrements ammo 5 -> 4
    mem[TRIG0] = 0
    _run_sub(mpu, labels["INPUT_POLL"])
    assert mem[labels["ZP_FIRE_PRESSED"]] == 1
    _run_sub(mpu, labels["HERO_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SHOOTING"]
    assert mem[labels["HERO_AMMO_LO"]] == 4
    assert mem[labels["BUL_ACTIVE"]] == 1 and mem[labels["BUL_ACTIVE"] + 1] == 0

    # Finish shooting animation while holding FIRE -> held trigger must NOT retrigger
    while mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SHOOTING"]:
        _run_sub(mpu, labels["INPUT_POLL"])
        assert mem[labels["ZP_FIRE_PRESSED"]] == 0
        _run_sub(mpu, labels["HERO_UPDATE"])
    _run_sub(mpu, labels["INPUT_POLL"])
    _run_sub(mpu, labels["HERO_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["HERO_AMMO_LO"]] == 4
    assert mem[labels["BUL_ACTIVE"] + 1] == 0

    # 4. Release + re-press FIRE -> fires slot 1 (M1), decrements ammo 4 -> 3
    mem[TRIG0] = 1
    _run_sub(mpu, labels["INPUT_POLL"])
    mem[TRIG0] = 0
    _run_sub(mpu, labels["INPUT_POLL"])
    _run_sub(mpu, labels["HERO_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SHOOTING"]
    assert mem[labels["HERO_AMMO_LO"]] == 3
    assert mem[labels["BUL_ACTIVE"]] == 1 and mem[labels["BUL_ACTIVE"] + 1] == 1

    # Finish shooting animation, release FIRE
    while mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SHOOTING"]:
        _run_sub(mpu, labels["HERO_UPDATE"])
    mem[TRIG0] = 1
    _run_sub(mpu, labels["INPUT_POLL"])

    # 5. Both slots busy -> 3rd FIRE press is BLOCKED (ammo stays 3, state stays STANDING)
    mem[TRIG0] = 0
    _run_sub(mpu, labels["INPUT_POLL"])
    assert mem[labels["ZP_FIRE_PRESSED"]] == 1
    _run_sub(mpu, labels["HERO_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]
    assert mem[labels["HERO_AMMO_LO"]] == 3
    assert mem[labels["BUL_ACTIVE"]] == 1 and mem[labels["BUL_ACTIVE"] + 1] == 1

    # 6. Free slot 0 -> next fresh FIRE succeeds and reuses slot 0 (ammo 3 -> 2)
    mem[labels["BUL_ACTIVE"]] = 0
    mem[TRIG0] = 1
    _run_sub(mpu, labels["INPUT_POLL"])
    mem[TRIG0] = 0
    _run_sub(mpu, labels["INPUT_POLL"])
    _run_sub(mpu, labels["HERO_UPDATE"])
    assert mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SHOOTING"]
    assert mem[labels["HERO_AMMO_LO"]] == 2
    assert mem[labels["BUL_ACTIVE"]] == 1 and mem[labels["BUL_ACTIVE"] + 1] == 1


# ---------------------------------------------------------------------------
# 2. Stage transitions: width, SIZEM, speed, HPOSM continuity (both directions)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("facing", [0, 1], ids=["right", "left"])
def test_stage_transitions_speed_width_sizem_hposm_continuity(tmp_path: Path, facing: int) -> None:
    """Verify 3 stages (2->4->8 cc, speed 2->4->6, SIZEM 00->01->11) & smooth leading-edge HPOSM."""
    mpu, mem, labels = _init_open_room_harness(tmp_path)
    pf_left = labels["PLAYFIELD_LEFT_CC"]
    s2_dist = labels["BULLET_STAGE2_DIST"]
    s3_dist = labels["BULLET_STAGE3_DIST"]
    sp1, sp2, sp3 = labels["BULLET_SPEED_1"], labels["BULLET_SPEED_2"], labels["BULLET_SPEED_3"]
    w1, w2, w3 = labels["BULLET_WIDTH_1"], labels["BULLET_WIDTH_2"], labels["BULLET_WIDTH_3"]
    sz_codes = [labels["BULLET_SIZEM_1"], labels["BULLET_SIZEM_2"], labels["BULLET_SIZEM_3"]]
    widths = [w1, w2, w3]
    speeds = [sp1, sp2, sp3]

    # Place hero with plenty of runway in the chosen direction
    start_x = 16 if facing == 0 else 136
    mem[labels["ZP_HERO_X"]] = start_x
    mem[labels["ZP_HERO_FACING"]] = facing
    _run_sub(mpu, labels["BULLETS_SPAWN"])

    exp_lead = start_x + (labels["BULLET_SPAWN_X_RIGHT"] if facing == 0 else labels["BULLET_SPAWN_X_LEFT"])
    exp_dist = 0
    exp_stage = 0
    seen_stages = {0}

    assert mem[labels["BUL_ACTIVE"]] == 1
    assert mem[labels["BUL_LEAD"]] == exp_lead
    assert mem[labels["BUL_STAGE"]] == 0
    assert mem[SIZEM] == sz_codes[0]

    for _ in range(40):
        step_speed = speeds[exp_stage]
        next_lead = exp_lead + step_speed if facing == 0 else exp_lead - step_speed
        offscreen = (next_lead > 160) if facing == 0 else (next_lead < 0)

        _run_sub(mpu, labels["BULLETS_UPDATE"])

        if offscreen:
            assert mem[labels["BUL_ACTIVE"]] == 0
            assert mem[HPOSM0] == 0
            break

        exp_lead = next_lead
        exp_dist = min(255, exp_dist + step_speed)
        exp_stage = 2 if exp_dist >= s3_dist else (1 if exp_dist >= s2_dist else 0)
        seen_stages.add(exp_stage)

        assert mem[labels["BUL_ACTIVE"]] == 1
        assert mem[labels["BUL_LEAD"]] == exp_lead
        assert mem[labels["BUL_DIST"]] == exp_dist
        assert mem[labels["BUL_STAGE"]] == exp_stage
        assert (mem[SIZEM] & 0x03) == sz_codes[exp_stage]

        # HPOSM leading-edge continuity:
        #   RIGHT: HPOSM = pf_left + leading - width (right edge stays at leading!)
        #   LEFT:  HPOSM = pf_left + leading (left edge stays at leading!)
        exp_hpos = pf_left + (exp_lead - widths[exp_stage] if facing == 0 else exp_lead)
        assert mem[HPOSM0] == exp_hpos

    assert seen_stages == {0, 1, 2}, f"Expected all 3 stages, saw {seen_stages}"
    assert mem[labels["BUL_ACTIVE"]] == 0, "Bullet should have terminated at screen edge"


# ---------------------------------------------------------------------------
# 3. Independent SIZEM bits & PMG_MISSILES RMW preserving other missiles + M2/M3
# ---------------------------------------------------------------------------


def test_independent_sizem_and_pmg_rmw_and_horizontal_zero_pmg_writes(tmp_path: Path) -> None:
    """M0/M1 have independent SIZEM bits, RMW keeps M2/M3 & other bullet, horizontal flight = 0 PMG writes."""
    mpu, mem, labels = _init_open_room_harness(tmp_path, observable=True)

    # Pre-populate unused M2/M3 bits ($F0) across all 256 scanlines of PMG_MISSILES
    for y in range(256):
        mem[PMG_MISSILES + y] = 0xA0  # M3=%10, M2=%10, M1=%00, M0=%00

    # Spawn M0 facing RIGHT at x=16, advance into Stage 3 (SIZEM M0 = %11)
    mem[labels["ZP_HERO_X"]] = 16
    mem[labels["ZP_HERO_FACING"]] = 0
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    cyc_vbi_0 = _run_sub(mpu, labels["BULLETS_VBI_BLIT"])
    assert cyc_vbi_0 < 2500
    assert mem[labels["ZP_BUL_VBI_DIRTY"]] == 0

    bul0_y = mem[labels["BUL_Y"]]
    h = labels["BULLET_HEIGHT"]
    for dy in range(h):
        assert mem[PMG_MISSILES + bul0_y + dy] == (0xA0 | 0x03)

    # Watch PMG_MISSILES writes during horizontal flight -> MUST be 0 writes!
    pmg_writes: list[int] = []
    mem.subscribe_to_write(range(PMG_MISSILES, PMG_MISSILES + 256), lambda addr, val: pmg_writes.append(addr))

    while mem[labels["BUL_STAGE"]] < 2:
        _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert pmg_writes == [], f"Horizontal movement must not write PMG_MISSILES, saw {pmg_writes}"
    assert mem[labels["BUL_STAGE"]] == 2
    assert (mem[SIZEM] & 0x03) == 0x03  # M0 = x4
    assert (mem[SIZEM] & 0x0C) == 0x00  # M1 still 00

    # Spawn M1 facing LEFT at x=120 on the EXACT same scanlines -> M0 and M1 share bytes!
    mem[labels["ZP_HERO_X"]] = 120
    mem[labels["ZP_HERO_FACING"]] = 1
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    assert mem[labels["BUL_ACTIVE"] + 1] == 1
    assert mem[labels["BUL_STAGE"] + 1] == 0
    assert (mem[SIZEM] & 0x0F) == 0x03  # M0=%11 preserved, M1=%00

    # VBI blit draws M1 without disturbing M0 or M2/M3
    pmg_writes.clear()
    cyc_vbi_1 = _run_sub(mpu, labels["BULLETS_VBI_BLIT"])
    assert cyc_vbi_1 < 2500
    for dy in range(h):
        assert mem[PMG_MISSILES + bul0_y + dy] == (0xA0 | 0x03 | 0x0C)

    # Advance until M1 enters Stage 2 (%01 -> $04) while M0 stays Stage 3 (%11 -> $03)
    while mem[labels["BUL_STAGE"] + 1] < 1 and mem[labels["BUL_ACTIVE"]] == 1:
        _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert mem[labels["BUL_ACTIVE"]] == 1 and mem[labels["BUL_ACTIVE"] + 1] == 1
    assert (mem[SIZEM] & 0x0F) == (0x03 | 0x04)

    # Kill M0 (let it exit right edge) while M1 continues flying -> M0 bits erased, M1 & M2/M3 intact
    while mem[labels["BUL_ACTIVE"]] == 1:
        _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert mem[labels["BUL_ACTIVE"]] == 0
    assert mem[labels["BUL_ACTIVE"] + 1] == 1
    assert (mem[SIZEM] & 0x03) == 0x00
    assert (mem[SIZEM] & 0x0C) != 0x00

    _run_sub(mpu, labels["BULLETS_VBI_BLIT"])
    for dy in range(h):
        assert mem[PMG_MISSILES + bul0_y + dy] == (0xA0 | 0x0C)  # M0 cleared, M1 & M2/M3 intact

    # Full reset clears M1 bits too while STILL preserving M2/M3 ($A0)
    _run_sub(mpu, labels["BULLETS_RESET_FULL"])
    for y in range(256):
        assert mem[PMG_MISSILES + y] == 0xA0


# ---------------------------------------------------------------------------
# 4. Wall stop: blockable stops (incl. 1-cell wall at speed 6), non-blockable passes
# ---------------------------------------------------------------------------


def test_wall_stop_blockable_vs_non_blockable_and_no_tunnel_at_speed6(tmp_path: Path) -> None:
    """Non-blockable object does not stop bullet; 1-cell blockable wall stops even Stage 3 (speed 6)."""
    placed = [
        {"object": 1, "x": 0, "y": 15, "repeat-x": 40},  # floor
        # Non-blockable pillar at col 15 (cc 60..63), rows 10..14 -> bullet must pass right through
        {"object": 2, "x": 15, "y": 10, "repeat-y": 5},
        # 1-cell-wide blockable wall at col 30 (cc 120..123), rows 10..14 -> bullet is in Stage 3 (speed 6) here!
        {"object": 1, "x": 30, "y": 10, "repeat-y": 5},
    ]
    mpu, mem, labels = _init_open_room_harness(tmp_path, placed=placed)
    mem[labels["ZP_HERO_X"]] = 16
    mem[labels["ZP_HERO_FACING"]] = 0
    _run_sub(mpu, labels["BULLETS_SPAWN"])

    passed_nb = False
    stopped_before_wall_far_side = False
    for _ in range(40):
        _run_sub(mpu, labels["BULLETS_UPDATE"])
        lead = mem[labels["BUL_LEAD"]]
        active = mem[labels["BUL_ACTIVE"]]
        if active and lead >= 64:
            passed_nb = True
        if not active:
            # Must have stopped upon entering col 30 (cc 120..123), NEVER tunnelling past cc 124
            assert mem[labels["BUL_STAGE"]] == 2, "Should have reached Stage 3 (speed 6) before col 30"
            assert lead <= 120, f"Tunnelled past wall at col 30 (lead={lead})"
            stopped_before_wall_far_side = True
            break

    assert passed_nb, "Bullet must pass through non-blockable object at col 15"
    assert stopped_before_wall_far_side, "Bullet must stop at 1-cell blockable wall at col 30"


# ---------------------------------------------------------------------------
# 5. Enemy hit resolution: 2 enemies in one band, 4c enemy, no-match, dead inert, all-dead area, reset
# ---------------------------------------------------------------------------


def test_enemy_hit_two_in_band_nearest_4c_nomatch_dead_inert_and_reset(tmp_path: Path) -> None:
    """Verify M0PL/M1PL masking, single HITCLR, nearest-to-origin, 4c dual-plane erase, no-match ignore, dead inert, all-dead area, reset."""
    # Hero stands at cell (x=2, y=14) -> hero_y = 15*8 + 13 = 133 -> bullet_y = 140 (PF scanline 103..105 -> row 12..13)
    # Band rows 12..14 -> PF scanlines 96..120; sprite height=8 at y=10 -> bottom=110, top=102 (overlaps 103..105!)
    enemy_areas = [
        {
            "name": "A_TWO_2C",
            "rows": [12, 14],
            "enemies": [
                # idx 0 (P2): at x=48, y=10 (PF [48,56) x [102,110))
                {"sprite": 1, "x": 48, "y": 10, "strategy": "left-right", "speed": "medium", "colors": [0x28]},
                # idx 1 (P3): at x=52, y=10 (PF [52,60) x [102,110)) — overlaps idx 0 horizontally!
                {"sprite": 1, "x": 52, "y": 10, "strategy": "right-left", "speed": "medium", "colors": [0x88]},
            ],
        },
        {
            "name": "A_QUAD_4C",
            "rows": [17, 19],
            "enemies": [
                # idx 2 (P2+P3, 4c): at x=60, y=8 (band 136..160 -> PF [60,68) x [144,152))
                {"sprite": 2, "x": 60, "y": 8, "strategy": "left-right", "speed": "medium", "colors": [0x34, 0xCA]},
            ],
        },
    ]
    mpu, mem, labels = _init_open_room_harness(tmp_path, enemy_areas=enemy_areas, observable=True)

    # Verify all 3 enemies start alive
    en_alive = labels["EN_ALIVE"]
    assert [mem[en_alive + i] for i in range(3)] == [1, 1, 1]

    # Track HITCLR writes during hazard_update (must be exactly 1 per frame!)
    hitclr_writes: list[int] = []
    mem.subscribe_to_write([HITCLR], lambda addr, val: hitclr_writes.append(val))

    # --- A. Hero-bit-only M0PL ($01/$02) is masked out -> ignored ---
    mem[labels["ZP_HERO_X"]] = 16
    mem[labels["ZP_HERO_FACING"]] = 0
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    mem[M0PL] = 0x03  # P0|P1 only (hero)
    mem[M1PL] = 0x00
    mem[P0PF] = 0x00
    mem[P1PF] = 0x00
    mem[P0PL] = 0x00
    mem[P1PL] = 0x00
    hitclr_writes.clear()
    _run_sub(mpu, labels["HAZARD_UPDATE"])
    assert len(hitclr_writes) == 1, "hazard_update must issue HITCLR exactly once"
    assert mem[labels["BUL_M0PL_LATCH"]] == 0
    _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert mem[labels["BUL_ACTIVE"]] == 1
    assert [mem[en_alive + i] for i in range(3)] == [1, 1, 1]

    # --- B. Hardware M0PL=$0C when bullet is nowhere near any enemy -> no-match ignored, bullet continues ---
    mem[M0PL] = 0x0C
    _run_sub(mpu, labels["HAZARD_UPDATE"])
    assert mem[labels["BUL_M0PL_LATCH"]] == 0x0C
    _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert mem[labels["BUL_ACTIVE"]] == 1, "No-match hardware hit must be ignored"
    assert [mem[en_alive + i] for i in range(3)] == [1, 1, 1]

    # --- C. Move bullet right so swept box overlaps BOTH idx 0 (x=48) and idx 1 (x=52) ---
    # Set bul_lead = 52 (stage 1, width 2 -> old=[50,52), new=[52,54) -> swept [50,54) overlaps [48,56) AND [52,60)!)
    mem[labels["BUL_LEAD"]] = 52
    mem[labels["BUL_STAGE"]] = 0
    mem[M0PL] = 0x0C  # Both P2 and P3 set -> software picks nearest to RIGHT origin = idx 0 (x=48 < x=52)
    _run_sub(mpu, labels["HAZARD_UPDATE"])
    _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert mem[labels["BUL_ACTIVE"]] == 0, "Bullet must terminate on confirmed enemy hit"
    assert mem[en_alive + 0] == 0, "Nearest enemy (idx 0, x=48) must be killed"
    assert mem[en_alive + 1] == 1, "Farther enemy (idx 1, x=52) must survive"
    assert mem[labels["EN_AREA_HPOS2"] + 0] == 0, "Dead P2 enemy area HPOS2 must be 0"
    assert mem[labels["EN_AREA_HPOS3"] + 0] != 0, "Surviving P3 enemy area HPOS3 must remain active"

    # VBI blit erases dead idx 0 from PMG_P2 while keeping surviving idx 1 in PMG_P3
    _run_sub(mpu, labels["ENEMIES_VBI_BLIT"])
    band0_pmg_start = 96 + labels["PLAYFIELD_TOP_PMG_Y"]
    band0_pmg_end = 120 + labels["PLAYFIELD_TOP_PMG_Y"]
    assert all(mem[PMG_P2 + y] == 0 for y in range(band0_pmg_start, band0_pmg_end))
    assert any(mem[PMG_P3 + y] != 0 for y in range(band0_pmg_start, band0_pmg_end))

    # Dead enemy idx 0 does NOT move on enemies_update, while surviving idx 1 DOES move
    x0_before = mem[labels["EN_X"] + 0]
    x1_before = mem[labels["EN_X"] + 1]
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert mem[labels["EN_X"] + 0] == x0_before
    assert mem[labels["EN_AREA_HPOS2"] + 0] == 0
    assert mem[labels["EN_X"] + 1] != x1_before

    # --- D. Kill surviving idx 1 -> ALL enemies in area 0 dead -> area 0 emits nothing ---
    mem[labels["ZP_HERO_X"]] = 16
    mem[labels["ZP_HERO_FACING"]] = 0
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    mem[labels["BUL_LEAD"]] = mem[labels["EN_X"] + 1] + 2
    mem[M0PL] = 0x08  # P3 bit
    _run_sub(mpu, labels["HAZARD_UPDATE"])
    _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert mem[en_alive + 1] == 0
    assert mem[labels["EN_AREA_HPOS2"] + 0] == 0
    assert mem[labels["EN_AREA_HPOS3"] + 0] == 0
    _run_sub(mpu, labels["ENEMIES_VBI_BLIT"])
    assert all(mem[PMG_P2 + y] == 0 for y in range(band0_pmg_start, band0_pmg_end))
    assert all(mem[PMG_P3 + y] == 0 for y in range(band0_pmg_start, band0_pmg_end))

    # --- E. Kill 4-color enemy (idx 2, P2+P3) -> BOTH P2 and P3 cleared & erased ---
    band1_pmg_start = 136 + labels["PLAYFIELD_TOP_PMG_Y"]
    band1_pmg_end = 160 + labels["PLAYFIELD_TOP_PMG_Y"]
    assert any(mem[PMG_P2 + y] != 0 for y in range(band1_pmg_start, band1_pmg_end))
    assert any(mem[PMG_P3 + y] != 0 for y in range(band1_pmg_start, band1_pmg_end))

    mem[labels["ZP_HERO_X"]] = 16
    mem[labels["ZP_HERO_FACING"]] = 0
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    # Move bullet vertically into band 1 (PF y=146 -> PMG y=146+37=183) and horizontally onto idx 2
    mem[labels["BUL_Y"]] = 146 + labels["PLAYFIELD_TOP_PMG_Y"]
    mem[labels["BUL_LEAD"]] = mem[labels["EN_X"] + 2] + 2
    mem[M0PL] = 0x04  # Single P2 bit suffices for 4c enemy
    _run_sub(mpu, labels["HAZARD_UPDATE"])
    _run_sub(mpu, labels["BULLETS_UPDATE"])
    assert mem[labels["BUL_ACTIVE"]] == 0
    assert mem[en_alive + 2] == 0
    assert mem[labels["EN_AREA_HPOS2"] + 1] == 0
    assert mem[labels["EN_AREA_HPOS3"] + 1] == 0
    _run_sub(mpu, labels["ENEMIES_VBI_BLIT"])
    assert all(mem[PMG_P2 + y] == 0 for y in range(band1_pmg_start, band1_pmg_end))
    assert all(mem[PMG_P3 + y] == 0 for y in range(band1_pmg_start, band1_pmg_end))

    # --- F. Dead state PERSISTS across room re-entry (enemies_init) ---
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    assert [mem[en_alive + i] for i in range(3)] == [0, 0, 0]
    assert mem[labels["EN_AREA_HPOS2"] + 0] == 0
    assert mem[labels["EN_AREA_HPOS3"] + 0] == 0
    assert mem[labels["EN_AREA_HPOS2"] + 1] == 0
    assert mem[labels["EN_AREA_HPOS3"] + 1] == 0
    assert all(mem[PMG_P2 + y] == 0 for y in range(256))
    assert all(mem[PMG_P3 + y] == 0 for y in range(256))

    # --- G. Dead state resets ONLY on new playthrough (enemies_reset_dead + enemies_init) ---
    _run_sub(mpu, labels["ENEMIES_RESET_DEAD"])
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    assert [mem[en_alive + i] for i in range(3)] == [1, 1, 1]
    assert mem[labels["EN_AREA_HPOS2"] + 1] != 0
    assert mem[labels["EN_AREA_HPOS3"] + 1] != 0


def test_two_bullets_independent_hit_and_left_nearest_tiebreak(tmp_path: Path) -> None:
    """Two bullets fly in opposite directions; left-flying M1 kills rightmost overlapping enemy while M0 flies on."""
    enemy_areas = [
        {
            "name": "A_TWO",
            "rows": [12, 14],
            "enemies": [
                # idx 0 (P2): x=48
                {"sprite": 1, "x": 48, "y": 10, "colors": [0x28]},
                # idx 1 (P3): x=52 (rightmost = nearest to LEFT-flying bullet's origin!)
                {"sprite": 1, "x": 52, "y": 10, "colors": [0x88]},
            ],
        }
    ]
    mpu, mem, labels = _init_open_room_harness(tmp_path, enemy_areas=enemy_areas)

    # Slot 0 (M0): flying RIGHT at x=80
    mem[labels["ZP_HERO_X"]] = 80
    mem[labels["ZP_HERO_FACING"]] = 0
    _run_sub(mpu, labels["BULLETS_SPAWN"])

    # Slot 1 (M1): flying LEFT at x=56 (lead=56 -> next=54 -> swept [54,58) overlaps BOTH [48,56) and [52,60))
    mem[labels["ZP_HERO_X"]] = 56
    mem[labels["ZP_HERO_FACING"]] = 1
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    assert mem[labels["BUL_ACTIVE"]] == 1 and mem[labels["BUL_ACTIVE"] + 1] == 1

    # Hardware reports hit on M1 only (both P2 and P3)
    mem[M0PL] = 0x00
    mem[M1PL] = 0x0C
    _run_sub(mpu, labels["HAZARD_UPDATE"])
    _run_sub(mpu, labels["BULLETS_UPDATE"])

    # M1 kills idx 1 (x=52 > x=48, nearest to LEFT origin) and disappears; M0 keeps flying!
    assert mem[labels["BUL_ACTIVE"] + 1] == 0
    assert mem[labels["BUL_ACTIVE"] + 0] == 1
    assert mem[labels["EN_ALIVE"] + 1] == 0
    assert mem[labels["EN_ALIVE"] + 0] == 1


# ---------------------------------------------------------------------------
# 6. Reset on room entry, game start, hero death/game over, and title screen
# ---------------------------------------------------------------------------


def test_real_xex_reset_on_game_enter_death_gameover_and_title() -> None:
    """Verify real funky_koval.xex resets all bullets on game_enter, game_leave, gameover, and title_enter."""
    mpu, mem, labels = _fresh_real_emu()

    assert labels["GAME_PRIOR"] == 0x21
    assert (labels["GAME_PRIOR"] & 0x10) == 0
    assert labels["GAME_DMACTL"] == 0x3E
    assert labels["GAME_GRACTL"] == 0x03

    # Enter game, spawn both bullets, blit to PMG_MISSILES
    _run_sub(mpu, labels["GAME_ENTER"])
    mem[labels["ZP_HERO_X"]] = 40
    mem[labels["ZP_HERO_Y"]] = 100
    mem[labels["ZP_HERO_FACING"]] = 0
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    _run_sub(mpu, labels["BULLETS_VBI_BLIT"])
    assert mem[labels["BUL_ACTIVE"]] == 1 and mem[labels["BUL_ACTIVE"] + 1] == 1
    assert mem[HPOSM0] != 0 and mem[HPOSM1] != 0

    # Hero death -> game_leave resets everything
    _run_sub(mpu, labels["GAME_LEAVE"], a=labels["STATE_GAME_OVER_FAILURE"])
    assert mem[labels["BUL_ACTIVE"]] == 0 and mem[labels["BUL_ACTIVE"] + 1] == 0
    assert mem[HPOSM0] == 0 and mem[HPOSM1] == 0 and mem[SIZEM] == 0
    assert all((mem[labels["PMG_MISSILES"] + y] & 0x0F) == 0 for y in range(256))

    # Game over enter also resets cleanly
    mem[labels["BUL_ACTIVE"]] = 1
    _run_sub(mpu, labels["GAMEOVER_FAILURE_ENTER"])
    assert mem[labels["BUL_ACTIVE"]] == 0

    # Title enter also resets bullet slots
    mem[labels["BUL_ACTIVE"]] = 1
    _run_sub(mpu, labels["TITLE_ENTER"])
    assert mem[labels["BUL_ACTIVE"]] == 0 and mem[labels["BUL_ACTIVE"] + 1] == 0


# ---------------------------------------------------------------------------
# 7. Compile-time asserts: BULLET_SPEED_n <= BULLET_WIDTH_n
# ---------------------------------------------------------------------------


def test_compile_time_assert_rejects_speed_gt_width(tmp_path: Path) -> None:
    """MADS must reject BULLET_SPEED_n > BULLET_WIDTH_n at assembly time."""
    src = (ROOT_DIR / "engine" / "bullets.asm").read_text(encoding="utf-8")
    bad_src = src.replace("BULLET_SPEED_1          = 2", "BULLET_SPEED_1          = 3", 1)
    assert bad_src != src
    rooms = [{"id": 1, "name": "R1", "pos": [0, 0], "row_groups": ["g"], "placed": [], "enemy_areas": []}]
    with pytest.raises(RuntimeError, match="BULLET_SPEED_1"):
        _build_bullet_harness(tmp_path, rooms, bullets_asm_override=bad_src)


# ---------------------------------------------------------------------------
# 8. Persistent killed-enemies bitmap across room transitions & new game reset
# ---------------------------------------------------------------------------


def test_enemy_kill_persists_across_rooms_and_resets_on_new_game(tmp_path: Path) -> None:
    """Killed enemies stay dead on room re-entry (incl. multi-byte bitmap >8 enemies) and revive on new game."""
    rooms = [
        {
            "id": 1,
            "name": "R1",
            "pos": [0, 0],
            "row_groups": ["g"],
            "placed": [],
            "enemy_areas": [
                # Global indices 0 (P2), 1 (P3) in shared area 0
                {
                    "name": "R1_A0",
                    "rows": [2, 4],
                    "enemies": [
                        {"sprite": 1, "x": 30, "y": 8, "strategy": "left-right", "speed": "medium", "colors": [0x28]},
                        {"sprite": 1, "x": 90, "y": 8, "strategy": "right-left", "speed": "medium", "colors": [0x88]},
                    ],
                },
                # Global index 2 (4-color P2+P3) in area 1
                {
                    "name": "R1_A1",
                    "rows": [6, 8],
                    "enemies": [
                        {"sprite": 2, "x": 50, "y": 8, "colors": [0x34, 0xCA]},
                    ],
                },
                # Global indices 3, 4, 5, 6, 7 to fill byte 0 of enemy_dead_bits
                {
                    "name": "R1_A2",
                    "rows": [10, 12],
                    "enemies": [
                        {"sprite": 1, "x": 20, "y": 8, "colors": [0x28]},
                        {"sprite": 1, "x": 100, "y": 8, "colors": [0x88]},
                    ],
                },
                {
                    "name": "R1_A3",
                    "rows": [14, 16],
                    "enemies": [
                        {"sprite": 1, "x": 20, "y": 8, "colors": [0x28]},
                        {"sprite": 1, "x": 100, "y": 8, "colors": [0x88]},
                    ],
                },
                {
                    "name": "R1_A4",
                    "rows": [18, 20],
                    "enemies": [
                        {"sprite": 1, "x": 60, "y": 8, "colors": [0x28]},
                    ],
                },
            ],
        },
        {
            "id": 2,
            "name": "R2",
            "pos": [1, 0],
            "row_groups": ["g"],
            "placed": [],
            "enemy_areas": [
                # Global indices 8 (P2 -> byte 1 bit 0) and 9 (P3 -> byte 1 bit 1)
                {
                    "name": "R2_A0",
                    "rows": [8, 10],
                    "enemies": [
                        {"sprite": 1, "x": 40, "y": 8, "colors": [0x28]},
                        {"sprite": 1, "x": 100, "y": 8, "colors": [0x88]},
                    ],
                },
            ],
        },
    ]
    xex, lab = _build_bullet_harness(tmp_path, rooms)
    mpu, mem, labels = _load_harness(xex, lab)
    assert labels["ENEMY_COUNT"] == 10
    assert labels["ENEMY_DEAD_BITMAP_BYTES"] == 2

    en_alive = labels["EN_ALIVE"]
    dead_bits = labels["ENEMY_DEAD_BITS"]
    hpos2 = labels["EN_AREA_HPOS2"]
    hpos3 = labels["EN_AREA_HPOS3"]

    _run_sub(mpu, labels["ENEMIES_RESET_RNG"])
    _run_sub(mpu, labels["ENEMIES_RESET_DEAD"])
    assert mem[dead_bits] == 0 and mem[dead_bits + 1] == 0

    # Enter room 1: kill local idx 0 (P2 in shared area 0) and local idx 2 (4c in area 1)
    _run_sub(mpu, labels["ROOM_DRAW"], x=1)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=1)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    assert [mem[en_alive + i] for i in range(8)] == [1] * 8
    _run_sub(mpu, labels["ENEMY_KILL"], x=0)
    _run_sub(mpu, labels["ENEMY_KILL"], x=2)
    assert mem[dead_bits] == ((1 << 0) | (1 << 2))
    assert mem[dead_bits + 1] == 0

    # Leave room 1 -> enter room 2: both room 2 enemies start alive; kill global idx 9 (local idx 1, byte 1 bit 1)
    _run_sub(mpu, labels["ROOM_DRAW"], x=2)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=2)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=2)
    assert [mem[en_alive + i] for i in range(2)] == [1, 1]
    _run_sub(mpu, labels["ENEMY_KILL"], x=1)
    assert mem[dead_bits + 1] == (1 << 1)

    # Re-enter room 1: idx 0 and idx 2 MUST stay dead; sibling idx 1 (P3 in area 0) stays alive & moves!
    _run_sub(mpu, labels["ROOM_DRAW"], x=1)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=1)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    assert [mem[en_alive + i] for i in range(8)] == [0, 1, 0, 1, 1, 1, 1, 1]
    assert mem[hpos2 + 0] == 0, "Dead P2 enemy in shared area 0 must have HPOS2 == 0"
    assert mem[hpos3 + 0] != 0, "Surviving P3 enemy in shared area 0 must remain visible"
    assert mem[hpos2 + 1] == 0 and mem[hpos3 + 1] == 0, "Dead 4c enemy in area 1 must have HPOS2 == HPOS3 == 0"

    band0_start = 16 + labels["PLAYFIELD_TOP_PMG_Y"]
    band0_end = 40 + labels["PLAYFIELD_TOP_PMG_Y"]
    band1_start = 48 + labels["PLAYFIELD_TOP_PMG_Y"]
    band1_end = 72 + labels["PLAYFIELD_TOP_PMG_Y"]
    assert all(mem[PMG_P2 + y] == 0 for y in range(band0_start, band0_end))
    assert any(mem[PMG_P3 + y] != 0 for y in range(band0_start, band0_end))
    assert all(mem[PMG_P2 + y] == 0 for y in range(band1_start, band1_end))
    assert all(mem[PMG_P3 + y] == 0 for y in range(band1_start, band1_end))

    # Surviving P3 enemy moves normally; dead P2 enemy does not
    x1_before = mem[labels["EN_X"] + 1]
    _run_sub(mpu, labels["ENEMIES_UPDATE"])
    assert mem[labels["EN_X"] + 1] != x1_before
    assert mem[hpos2 + 0] == 0

    # Re-enter room 2: global idx 9 (local idx 1) stays dead, global idx 8 (local idx 0) stays alive
    _run_sub(mpu, labels["ROOM_DRAW"], x=2)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=2)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=2)
    assert [mem[en_alive + i] for i in range(2)] == [1, 0]
    assert mem[hpos2 + 0] != 0 and mem[hpos3 + 0] == 0

    # New playthrough (ENEMIES_RESET_DEAD): all enemies in both rooms revive!
    _run_sub(mpu, labels["ENEMIES_RESET_DEAD"])
    assert mem[dead_bits] == 0 and mem[dead_bits + 1] == 0
    _run_sub(mpu, labels["ROOM_DRAW"], x=1)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=1)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=1)
    assert [mem[en_alive + i] for i in range(8)] == [1] * 8
    assert mem[hpos2 + 0] != 0 and mem[hpos3 + 0] != 0
    assert mem[hpos2 + 1] != 0 and mem[hpos3 + 1] != 0
    _run_sub(mpu, labels["ROOM_DRAW"], x=2)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=2)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=2)
    assert [mem[en_alive + i] for i in range(2)] == [1, 1]
    assert mem[hpos2 + 0] != 0 and mem[hpos3 + 0] != 0


def test_real_xex_enemy_death_persists_until_next_game_enter() -> None:
    """On real funky_koval.xex, killing an enemy persists across room re-entry and resets on next game_enter."""
    mpu, mem, labels = _fresh_real_emu()
    _run_sub(mpu, labels["GAME_ENTER"])

    # Dynamically locate the first room with >= 1 enemy (asset-agnostic)
    room_max = labels["ROOM_MAX_ID"]
    cnt_base = labels["ROOM_ENEMY_COUNT"]
    target_room = None
    target_count = 0
    for rid in range(1, room_max + 1):
        c = mem[cnt_base + rid]
        if c > 0:
            target_room = rid
            target_count = c
            break
    if target_room is None:
        pytest.skip("No rooms with enemies in current rooms.yaml")

    _run_sub(mpu, labels["ROOM_DRAW"], x=target_room)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=target_room)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=target_room)
    assert mem[labels["EN_ALIVE"] + 0] == 1

    # Kill enemy 0 in target_room, then re-enter target_room -> must stay dead
    _run_sub(mpu, labels["ENEMY_KILL"], x=0)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=target_room)
    assert mem[labels["EN_ALIVE"] + 0] == 0
    for i in range(1, target_count):
        assert mem[labels["EN_ALIVE"] + i] == 1

    # End game and start a new playthrough (game_enter) -> enemy_dead_bits cleared, enemy revives
    _run_sub(mpu, labels["GAME_LEAVE"], a=labels["STATE_GAME_OVER_FAILURE"])
    _run_sub(mpu, labels["GAME_ENTER"])
    _run_sub(mpu, labels["ROOM_DRAW"], x=target_room)
    _run_sub(mpu, labels["ROOM_SETUP_DISPLAY"], x=target_room)
    _run_sub(mpu, labels["ENEMIES_INIT"], x=target_room)
    assert [mem[labels["EN_ALIVE"] + i] for i in range(target_count)] == [1] * target_count


def test_real_xex_red_bullet_dli_strip_and_restore() -> None:
    """Active bullets schedule DLI_FLAG_BULLET on their row(s); DLI sets PRIOR|$10 & COLPF3=BULLET_COLOR and restores cleanly."""
    mpu, mem, labels = _fresh_real_emu(observable=True)
    assert isinstance(mem, ObservableMemory)
    _run_sub(mpu, labels["GAME_ENTER"])

    colpf3_addr = 0xD019
    colpm0_addr = 0xD012
    colpm1_addr = 0xD013
    wsync_addr = 0xD40A
    dlist_base = labels["ROOM_DLIST"]
    flags_base = labels["ROOM_DLI_FLAGS"]
    style_base = labels["ROOM_DLI_STYLE"]
    dli_count_addr = labels["ROOM_DLI_COUNT"]
    dli_flag_bullet = labels["DLI_FLAG_BULLET"]
    bullet_color = labels["BULLET_COLOR"]
    game_prior = labels["GAME_PRIOR"]

    # Snapshot clean room_dlist and room_dli_* before any bullet
    orig_dlist = [mem[dlist_base + i] for i in range(36)]
    orig_count = mem[dli_count_addr]
    orig_flags = [mem[flags_base + i] for i in range(orig_count)]
    assert all((f & dli_flag_bullet) == 0 for f in orig_flags)

    # Spawn two bullets on two different cell-aligned rows (rows 5 and 9)
    pf_top = labels["PLAYFIELD_TOP_PMG_Y"]
    spawn_off = labels["BULLET_SPAWN_Y_OFFSET"]
    mem[labels["ZP_HERO_X"]] = 40
    mem[labels["ZP_HERO_FACING"]] = 0
    mem[labels["ZP_HERO_Y"]] = pf_top + 5 * 8 - spawn_off
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    mem[labels["ZP_HERO_Y"]] = pf_top + 9 * 8 - spawn_off
    _run_sub(mpu, labels["BULLETS_SPAWN"])
    _run_sub(mpu, labels["BULLETS_VBI_BLIT"])

    # Verify both rows 5 and 9 have DLI scheduled on preceding rows (4 and 8) and DLI_FLAG_BULLET set
    assert (mem[dlist_base + 9 + 4] & 0x80) != 0
    assert (mem[dlist_base + 9 + 8] & 0x80) != 0
    new_count = mem[dli_count_addr]
    bullet_entries = [i for i in range(new_count) if (mem[flags_base + i] & dli_flag_bullet) != 0]
    assert len(bullet_entries) == 2

    # Execute room_dli_handler for each bullet DLI entry and trace GTIA writes
    reg_writes: list[tuple[int, int]] = []
    mem.subscribe_to_write(
        [PRIOR, colpf3_addr, colpm0_addr, colpm1_addr, wsync_addr],
        lambda addr, val: reg_writes.append((addr, val)),
    )

    for entry_idx in bullet_entries:
        reg_writes.clear()
        mem[labels["ZP_DLI_IDX"]] = entry_idx
        row_style = mem[style_base + entry_idx]
        expected_restore_colpf3 = mem[labels["STYLE_COLPF3"] + row_style]

        # Invoke ISR via simulated NMI stack frame (PC + P)
        mpu.sp = 0xFD
        mpu.stPushWord(0x0100)
        mpu.stPush(0x00)
        mpu.memory[0x0100] = 0x00
        mpu.pc = labels["ROOM_DLI_HANDLER"]
        steps = 0
        while mpu.pc != 0x0100 and steps < 2000:
            mpu.step()
            steps += 1
        assert mpu.pc == 0x0100

        # Hero colors COLPM0/COLPM1 must NEVER be touched by the bullet DLI
        assert all(addr not in (colpm0_addr, colpm1_addr) for addr, _ in reg_writes)
        # PRIOR toggles to GAME_PRIOR|$10 (5th player ON) then restores to GAME_PRIOR
        prior_vals = [val for addr, val in reg_writes if addr == PRIOR]
        assert prior_vals == [game_prior | 0x10, game_prior]
        # COLPF3 switches to BULLET_COLOR (red) then restores to row's style_colpf3
        colpf3_vals = [val for addr, val in reg_writes if addr == colpf3_addr]
        assert colpf3_vals == [bullet_color, expected_restore_colpf3]

    # Kill both bullets and run VBI blit -> room_dlist & room_dli_* restore byte-for-byte
    _run_sub(mpu, labels["_BUL_KILL_SLOT"], x=0)
    _run_sub(mpu, labels["_BUL_KILL_SLOT"], x=1)
    _run_sub(mpu, labels["BULLETS_VBI_BLIT"])
    assert [mem[dlist_base + i] for i in range(36)] == orig_dlist
    assert mem[dli_count_addr] == orig_count
    assert [mem[flags_base + i] for i in range(orig_count)] == orig_flags
