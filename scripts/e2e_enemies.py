"""E2E verification of enemy compiler + engine in AltirraSDL --bridge.

Verifies:
1. A synthetic full-game showcase XEX (all 6 strategies, pause, slow/medium/fast,
   [2c], [2c,2c], [4c], touching same-style & diff-style bands, gap bands, hero P0+P1).
2. The live funky_koval.xex in rooms K3 (random enemy) and K4 (3 band-switched enemies).

Captures screenshots to gen/e2e_enemies/ for visual boundary-glitch inspection.
Usage: .venv/Scripts/python.exe scripts/e2e_enemies.py
"""

from __future__ import annotations

import copy
import glob
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, r"C:\Users\grzes\Documents\Projects\AltirraSDL\src\AltirraSDL\AltirraBridge\sdk\python")
from altirra_bridge import AltirraBridge  # noqa: E402
from scripts.rooms_compile import compile_rooms  # noqa: E402

EXE = r"C:\Users\grzes\Documents\Projects\AltirraSDL\build\windows-sdl-release\src\AltirraSDL\Release\AltirraSDL.exe"
MADS = Path("c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")
OUT_DIR = ROOT / "gen" / "e2e_enemies"


def _parse_labels(lab_path: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for ln in lab_path.read_text(encoding="utf-8").splitlines():
        p = ln.split()
        if len(p) == 3:
            out[p[2].upper()] = int(p[1], 16)
    return out


def _as_int(val: int | str) -> int:
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.startswith("$"):
        return int(s[1:], 16)
    return int(s, 0)


def _save_shot(a: AltirraBridge, name: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dest = OUT_DIR / f"{name}.png"
    img = a.screenshot()
    if hasattr(img, "save"):
        img.save(dest)
    elif isinstance(img, (bytes, bytearray)):
        dest.write_bytes(img)
    return dest


def _build_showcase_xex(work_dir: Path) -> tuple[Path, Path]:
    """Build a temporary full-game XEX with all 6 strategies, pause, 4c, and touching bands."""
    work_dir.mkdir(parents=True, exist_ok=True)
    base_doc: dict[str, Any] = yaml.safe_load((ROOT / "rooms.yaml").read_text(encoding="utf-8"))
    castle_grp = copy.deepcopy(base_doc["object_groups"][0])
    img_rel = castle_grp["image"]
    img_dst = work_dir / img_rel
    img_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / img_rel, img_dst)

    # Create showcase sprites JSON (reusing real sprites + a 4c sprite, without touching SSOT!)
    spr_doc = json.loads((ROOT / "sprites" / "enemies.sprite.json").read_text(encoding="utf-8"))
    spr_doc["sprites"].append(
        {
            "id": 5,
            "description": "quad-4c",
            "width": 8,
            "height": 10,
            "color": 0x34,
            "color_mode": 4,
            "color2": 0x98,
            "animation": {"frame_duration": 6, "loop": True},
            "frames": [
                {
                    "pixels": [
                        "00133100",
                        "01233210",
                        "12333321",
                        "13211231",
                        "13333331",
                        "01233210",
                        "01122110",
                        "01011010",
                        "10011001",
                        "11000011",
                    ]
                },
                {
                    "pixels": [
                        "00133100",
                        "01233210",
                        "12333321",
                        "13122131",
                        "13333331",
                        "01233210",
                        "00122100",
                        "01100110",
                        "01000010",
                        "01100110",
                    ]
                },
            ],
        }
    )
    spr_dst = work_dir / "sprites" / "enemies.sprite.json"
    spr_dst.parent.mkdir(parents=True, exist_ok=True)
    spr_dst.write_text(json.dumps(spr_doc, indent=2), encoding="utf-8")

    # Find a solid 4x2 brick and 1x2 brick from castle objects
    bricks_obj = next(o for o in base_doc["objects"] if o["name"] == "bricks")
    small_brick = next(o for o in base_doc["objects"] if o["name"] == "brick_small")

    row_groups = (
        [{"group": "castle", "palette": "green"}] * 8        # Rows 0..7: Area 0 (0..3) & touching Area 1 (4..7) same style
        + [{"group": "castle", "palette": "brown"}] * 4      # Rows 8..11: touching Area 2 (8..11) diff style (4c!)
        + [{"group": "castle", "palette": "pink"}] * 4       # Rows 12..15: touching Area 3 (12..15) diff style
        + [{"group": "castle", "palette": "default"}] * 1    # Row 16: gap
        + [{"group": "castle", "palette": "blue-yellow"}] * 5  # Rows 17..21: Area 4 (17..21) after gap
        + [{"group": "castle", "palette": "default"}] * 2    # Rows 22..23: hero floor
    )

    showcase_doc: dict[str, Any] = {
        "version": 8,
        "settings": {
            "default_palette": base_doc["settings"]["default_palette"],
            "enemy_sprites": "sprites/enemies.sprite.json",
        },
        "tags": base_doc["tags"],
        "strategies": ["left-right", "right-left", "up-down", "down-up", "random"],
        "object_groups": [castle_grp],
        "objects": [bricks_obj, small_brick],
        "rooms": [
            {
                "id": 1,
                "name": "SHOWCASE",
                "pos": [0, 0],
                "row_groups": row_groups,
                "placed": [
                    # Floor on rows 22..23 for hero
                    {"object": bricks_obj["id"], "x": 0, "y": 22, "repeat-x": 10},
                    # Pillar wall in rows 0..3 at col 4 (cc 16..19) so LR enemy bounces and pauses quickly!
                    {"object": small_brick["id"], "x": 4, "y": 2},
                ],
                "enemy_areas": [
                    {
                        "name": "a0_lr_none",
                        "rows": [0, 3],
                        "enemies": [
                            {"sprite": 1, "x": 36, "y": 4, "strategy": "left-right", "speed": "medium", "pause": 1, "colors": [0x1E]},
                            {"sprite": 2, "x": 120, "y": 4, "colors": [0x4E]},
                        ],
                    },
                    {
                        "name": "a1_rl_touch_same",
                        "rows": [4, 7],
                        "enemies": [
                            {"sprite": 1, "x": 120, "y": 0, "strategy": "right-left", "speed": "fast", "colors": [0x8E]},
                        ],
                    },
                    {
                        "name": "a2_ud_4c_touch_diff",
                        "rows": [8, 11],
                        "enemies": [
                            {"sprite": 5, "x": 72, "y": 4, "strategy": "up-down", "speed": "slow", "pause": 1, "colors": [0x34, 0x98]},
                        ],
                    },
                    {
                        "name": "a3_du_touch_diff",
                        "rows": [12, 15],
                        "enemies": [
                            {"sprite": 3, "x": 40, "y": 20, "strategy": "down-up", "speed": "medium", "colors": [0xEE]},
                        ],
                    },
                    {
                        "name": "a4_random_gap",
                        "rows": [17, 21],
                        "enemies": [
                            {"sprite": 4, "x": 96, "y": 8, "strategy": "random", "speed": "fast", "colors": [0xCE]},
                        ],
                    },
                ],
            }
        ],
        "teleports": [],
        "start": {"room": 1, "x": 2, "y": 21},
    }
    yp = work_dir / "rooms.yaml"
    yp.write_text(yaml.safe_dump(showcase_doc, sort_keys=False), encoding="utf-8")

    gen_dir = work_dir / "gen"
    compile_rooms(yp, out_dir=gen_dir)

    # Copy static generated assets needed by main.asm (title screen, music, intro, hero sprites)
    for fname in (
        "title_screen_data.asm",
        "title_music.asm",
        "intro_text.asm",
        "hero_defs.asm",
        "hero_sprites.asm",
        "title_charset_0.fnt",
        "title_charset_1.fnt",
        "title_charset_2.fnt",
    ):
        src = ROOT / "gen" / fname
        if src.exists():
            shutil.copy2(src, gen_dir / fname)

    # Build a wrapper main that includes repo sources + our showcase gen/
    wrapper = work_dir / "showcase_main.asm"
    main_text = (ROOT / "main.asm").read_text(encoding="utf-8")
    # Point gen/* includes to work_dir/gen/* and everything else to ROOT/*
    lines = []
    for ln in main_text.splitlines():
        s = ln.strip()
        if s.startswith("icl 'gen/"):
            rel = s.split("'")[1]
            lines.append(f"    icl '{(work_dir / rel).as_posix()}'")
        elif s.startswith("icl '"):
            rel = s.split("'")[1]
            lines.append(f"    icl '{(ROOT / rel).as_posix()}'")
        elif s.startswith("ins '"):
            rel = s.split("'")[1]
            lines.append(f"    ins '{(ROOT / rel).as_posix()}'")
        else:
            lines.append(ln)
    wrapper.write_text("\n".join(lines) + "\n", encoding="utf-8")

    xex = work_dir / "showcase.xex"
    lab = work_dir / "showcase.lab"
    proc = subprocess.run(
        [str(MADS), str(wrapper), f"-o:{xex}", f"-t:{lab}"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"MADS failed on showcase:\n{proc.stdout}\n{proc.stderr}"
    return xex, lab


def _enter_game(a: AltirraBridge, xex: Path, lab: dict[str, int]) -> None:
    print(f"Booting {xex.name}...", flush=True)
    a.boot(str(xex.resolve()))
    a.frame(120)
    for attempt in range(15):
        rm = a.peek(lab["CUR_ROOM_ID"], 1)[0]
        hst = a.peek(lab["ZP_HERO_STATE"], 1)[0]
        st = a.peek(lab["ZP_CURRENT_STATE"], 1)[0]
        print(f"  enter attempt {attempt}: state={st} room={rm} hstate={hst}", flush=True)
        if rm != 0 and hst == lab["HERO_STATE_STANDING"]:
            break
        a.joy(0, "centre", fire=True)
        a.frame(5)
        a.joy(0, "centre", fire=False)
        a.frame(25)
    assert a.peek(lab["CUR_ROOM_ID"], 1)[0] != 0, "Failed to enter STATE_GAME"


def main() -> int:
    work_dir = OUT_DIR / "showcase_build"
    showcase_xex, showcase_lab_path = _build_showcase_xex(work_dir)
    s_lab = _parse_labels(showcase_lab_path)
    live_lab = _parse_labels(ROOT / "gen" / "main.lab")

    tmp = os.environ["LOCALAPPDATA"] + r"\Temp"
    launch = time.time()
    proc = subprocess.Popen([EXE, "--bridge"], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    try:
        deadline = time.time() + 30
        tok = None
        while time.time() < deadline and tok is None:
            for f in glob.glob(tmp + r"\altirra-bridge-*.token"):
                if os.stat(f).st_mtime >= launch:
                    tok = f
            time.sleep(0.2)
        assert tok, "AltirraBridge token not found"
        print(f"Connected token: {tok}", flush=True)
        time.sleep(0.5)

        with AltirraBridge.from_token_file(tok) as a:
            # --- Part 1: Synthetic Showcase XEX (all 6 strategies, pause, 4c, touching bands) ---
            _enter_game(a, showcase_xex, s_lab)
            assert a.peek(s_lab["EN_ROOM_COUNT"], 1)[0] == 6
            assert a.peek(s_lab["EN_AREA_COUNT"], 1)[0] == 5

            x0 = list(a.peek(s_lab["EN_X"], 6))
            y0 = list(a.peek(s_lab["EN_Y"], 6))
            hero_x0 = a.peek(s_lab["ZP_HERO_X"], 1)[0]
            hero_y0 = a.peek(s_lab["ZP_HERO_Y"], 1)[0]
            pcol0 = a.peek(0x02C0, 1)[0]
            pcol1 = a.peek(0x02C1, 1)[0]
            gprior = a.peek(0x026F, 1)[0]
            assert gprior == 0x21, f"Expected GPRIOR=$21, got ${gprior:02X}"
            _save_shot(a, "showcase_t0")

            # Advance 25 frames -> enemies moving actively; move hero right briefly too!
            a.joy(0, "right", fire=False)
            a.frame(25)
            a.joy(0, "centre", fire=False)
            x1 = list(a.peek(s_lab["EN_X"], 6))
            y1 = list(a.peek(s_lab["EN_Y"], 6))
            hero_x1 = a.peek(s_lab["ZP_HERO_X"], 1)[0]
            _save_shot(a, "showcase_t25")

            # Advance 55 more frames -> LR enemy completes 1s pause and moves right; UD/DU/random move
            a.frame(55)
            x2 = list(a.peek(s_lab["EN_X"], 6))
            y2 = list(a.peek(s_lab["EN_Y"], 6))
            _save_shot(a, "showcase_t80")

            # Assertions on showcase enemies & hero
            # Enemy 1 ('none') never moved
            assert x0[1] == x1[1] == x2[1] == 120 and y0[1] == y1[1] == y2[1] == 4
            # Enemy 0 ('left-right' with pause=1) moved from initial x=36
            assert x1[0] != x0[0] or x2[0] != x1[0], f"LR did not move: {x0[0]} -> {x1[0]} -> {x2[0]}"
            # Enemy 2 ('right-left' fast) moved horizontally
            assert (x1[2] != x0[2]) or (x2[2] != x1[2]), f"RL did not move: {x0[2]} -> {x1[2]} -> {x2[2]}"
            # Enemy 3 ('up-down' 4c slow) moved vertically AND has both P2 and P3 PMG bytes populated!
            assert (y1[3] != y0[3]) or (y2[3] != y1[3]), f"UD 4c did not move: {y0[3]} -> {y1[3]} -> {y2[3]}"
            p2_band2 = a.peek(0x3E00 + 37 + 64, 32)
            p3_band2 = a.peek(0x3F00 + 37 + 64, 32)
            assert any(b != 0 for b in p2_band2) and any(b != 0 for b in p3_band2), "4c enemy missing P2/P3 plane!"
            # Enemy 4 ('down-up') moved vertically
            assert (y1[4] != y0[4]) or (y2[4] != y1[4]), f"DU did not move: {y0[4]} -> {y1[4]} -> {y2[4]}"
            # Enemy 5 ('random') moved
            assert (x1[5], y1[5]) != (x0[5], y0[5]) or (x2[5], y2[5]) != (x1[5], y1[5]), "Random enemy did not move!"
            # Hero P0+P1 moved and retained colors & GPRIOR
            assert hero_x1 > hero_x0, f"Hero did not walk right: {hero_x0} -> {hero_x1}"
            assert a.peek(0x02C0, 1)[0] == pcol0 and a.peek(0x02C1, 1)[0] == pcol1
            assert a.peek(0x026F, 1)[0] == 0x21
            pmg_state = a.pmg()
            hposp = pmg_state["hposp"]
            assert _as_int(hposp[0]) == _as_int(hposp[1]) == hero_x1 + 48, f"Unexpected hposp: {hposp}"
            print(f"SHOWCASE OK: x0={x0} -> x1={x1} -> x2={x2}; y0={y0} -> y1={y1} -> y2={y2}; hero_x={hero_x0}->{hero_x1}", flush=True)

            # --- Part 2: Live funky_koval.xex in K4 (3 bands coinciding with style changes) & K3 (random) ---
            _enter_game(a, ROOT / "funky_koval.xex", live_lab)
            # Trigger clean transition to K3 (room 3 = right of K1) via RAM room request or walking right
            # Walk right from K1 to K3? Even faster & cleaner: warp via room_change_req at edge or walk right!
            # Actually walk left from K1 -> K2 -> K4, or poke cur_room_id + room_change_req=RIGHT for K3!
            # Let's test K3 via room_change_req = ROOM_EDGE_RIGHT (2) from K1 (id=1 -> right=3 K3)!
            # Push RIGHT at right edge of K1 (top corridor y=6 -> hero_y=37+24=61) to enter K3
            a.poke(live_lab["ZP_HERO_X"], 152)
            a.joy(0, "right", fire=False)
            a.frame(12)
            a.joy(0, "centre", fire=False)
            a.frame(5)
            assert a.peek(live_lab["CUR_ROOM_ID"], 1)[0] == 3, f"Did not transition to K3 (room={a.peek(live_lab['CUR_ROOM_ID'], 1)[0]})"
            assert a.peek(live_lab["EN_ROOM_COUNT"], 1)[0] == 1
            k3_p0 = (a.peek(live_lab["EN_X"], 1)[0], a.peek(live_lab["EN_Y"], 1)[0])
            a.frame(40)
            k3_p1 = (a.peek(live_lab["EN_X"], 1)[0], a.peek(live_lab["EN_Y"], 1)[0])
            assert k3_p1 != k3_p0, f"K3 random enemy did not move: {k3_p0} -> {k3_p1}"
            _save_shot(a, "live_k3")
            print(f"LIVE K3 OK: random enemy {k3_p0} -> {k3_p1}", flush=True)

            # Transition into K4 (room 4 = left of K2, has 3 enemy areas: top/middle/bottom)
            a.poke(live_lab["CUR_ROOM_ID"], 2)  # K2 has left = K4 (id=4)
            a.poke(live_lab["ZP_HERO_X"], 0)
            a.poke(live_lab["ZP_HERO_Y"], 37 + 24)  # Top corridor (rows 3..5, clear entry in K4)
            a.joy(0, "left", fire=False)
            a.frame(12)
            a.joy(0, "centre", fire=False)
            a.frame(5)
            assert a.peek(live_lab["CUR_ROOM_ID"], 1)[0] == 4, f"Did not transition to K4 (room={a.peek(live_lab['CUR_ROOM_ID'], 1)[0]})"
            assert a.peek(live_lab["EN_ROOM_COUNT"], 1)[0] == 3
            assert a.peek(live_lab["EN_AREA_COUNT"], 1)[0] == 3
            k4_x0 = list(a.peek(live_lab["EN_X"], 3))
            a.frame(40)
            k4_x1 = list(a.peek(live_lab["EN_X"], 3))
            assert all(a0 != a1 for a0, a1 in zip(k4_x0, k4_x1)), f"K4 enemies did not all move: {k4_x0} -> {k4_x1}"
            _save_shot(a, "live_k4")
            print(f"LIVE K4 OK: enemies x {k4_x0} -> {k4_x1}")

        print("E2E ENEMIES: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
