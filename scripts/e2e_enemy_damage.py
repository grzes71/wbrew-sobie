"""E2E verification of hero-enemy P0PL/P1PL collision damage in AltirraSDL --bridge.

Verifies:
1. Same-row 1-pixel gap next to standing enemy -> 0 damage.
2. Hero standing in an enemy band while the enemy has moved away -> 0 damage.
3. Hero overlapping a standing enemy -> energy decrements by exact HAZARD_ENEMY_DAMAGE per tick.
4. Hero overlapping a moving enemy -> energy decrements by exact HAZARD_ENEMY_DAMAGE per tick.
5. COLPF3 hazards still work in the same AltirraSDL session.

Usage: .venv/Scripts/python.exe scripts/e2e_enemy_damage.py
"""

from __future__ import annotations

import glob
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, r"C:\Users\grzes\Documents\Projects\AltirraSDL\src\AltirraSDL\AltirraBridge\sdk\python")
from altirra_bridge import AltirraBridge  # noqa: E402
from scripts.e2e_enemies import (  # noqa: E402
    EXE,
    OUT_DIR,
    _build_showcase_xex,
    _parse_labels,
)


def _enter_game_safe(a: AltirraBridge, xex: Path, lab: dict[str, int]) -> None:
    """Boot XEX and advance through title/intro into STATE_GAME without dying."""
    print(f"Booting {xex.name}...", flush=True)
    a.boot(str(xex.resolve()))
    a.frame(120)
    for attempt in range(25):
        rm = a.peek(lab["CUR_ROOM_ID"], 1)[0]
        hst = a.peek(lab["ZP_HERO_STATE"], 1)[0]
        st = a.peek(lab["ZP_CURRENT_STATE"], 1)[0]
        if st == lab["STATE_GAME"] and rm != 0 and hst == lab["HERO_STATE_STANDING"]:
            return
        a.joy(0, "centre", fire=True)
        a.frame(3)
        a.joy(0, "centre", fire=False)
        a.frame(8)
    raise AssertionError(
        f"Failed to enter STATE_GAME (state={a.peek(lab['ZP_CURRENT_STATE'], 1)[0]}, "
        f"room={a.peek(lab['CUR_ROOM_ID'], 1)[0]})"
    )


FRAME_CYC = 35469


def _as_int(val: int | str) -> int:
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.startswith("$"):
        return int(s[1:], 16)
    return int(s, 0)


def _step_to_game_update(a: AltirraBridge, bp_pc: int) -> None:
    """Advance execution to the start of the next game_update call."""
    a.cycles(FRAME_CYC * 2)
    pc = _as_int(a.regs()["PC"])
    assert pc == bp_pc, f"Expected PC=${bp_pc:04X} at GAME_UPDATE, got ${pc:04X}"


def main() -> int:
    work_dir = OUT_DIR / "damage_build"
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
        time.sleep(0.5)

        with AltirraBridge.from_token_file(tok) as a:
            _enter_game_safe(a, showcase_xex, s_lab)
            e_dmg = s_lab["HAZARD_ENEMY_DAMAGE"]
            h_dmg = live_lab["HAZARD_DAMAGE"]
            pf_top = s_lab["PLAYFIELD_TOP_PMG_Y"]

            # Inspect Enemy 5 (Area 4, rows 17..21, directly above the solid floor on rows 22..23)
            en_count = a.peek(s_lab["EN_ROOM_COUNT"], 1)[0]
            assert en_count == 6, f"Expected 6 enemies in showcase, got {en_count}"
            en5_x = a.peek(s_lab["EN_X"] + 5, 1)[0]
            en5_y = a.peek(s_lab["EN_Y"] + 5, 1)[0]
            en5_bot = a.peek(s_lab["EN_BAND_BOT"] + 5, 1)[0]
            en5_area = a.peek(s_lab["EN_LAREA"] + 5, 1)[0]
            print(f"Enemy 5 (Area {en5_area}, above floor): x={en5_x} y={en5_y} bot={en5_bot}", flush=True)

            # Hero standing on floor (rows 22..23): zp_hero_y = pf_top + 22*8 - HERO_SPRITE_HEIGHT = 189
            hero_h = s_lab["HERO_SPRITE_HEIGHT"]
            floor_hero_y = pf_top + en5_bot - hero_h

            # 1. Same rows, 1-cc gap next to Enemy 5 (freeze Enemy 5 at x=100, y=0)
            a.poke(s_lab["EN_X"] + 5, 100)
            a.poke(s_lab["EN_Y"] + 5, 0)
            a.poke(s_lab["EN_PAUSE_SEC"] + 5, 10)
            a.poke(s_lab["EN_PAUSE_TICK"] + 5, 50)
            a.poke(s_lab["EN_DIRTY"] + 5, 1)
            a.poke(s_lab["ZP_EN_VBI_DIRTY"], 1)
            a.poke(s_lab["EN_AREA_HPOS2"] + en5_area, 48 + 100)
            a.poke(s_lab["EN_AREA_HPOS3"] + en5_area, 48 + 100)
            a.frame(3)

            a.poke(s_lab["HERO_ENERGY"], 100)
            a.poke(s_lab["HAZARD_ENEMY_TIMER"], 0)
            a.poke(s_lab["ZP_HERO_X"], 100 - 9)  # 8-cc hero at 91..98 -> 1-cc gap to 100..107
            a.poke(s_lab["ZP_HERO_Y"], floor_hero_y)
            a.poke(s_lab["ZP_HERO_STATE"], 0)
            a.poke(s_lab["ZP_HERO_DIRTY"], 1)
            a.frame(10)
            e_gap = a.peek(s_lab["HERO_ENERGY"], 1)[0]
            assert e_gap == 100, f"Expected 100 energy with 1-cc gap, got {e_gap}"
            print("CHECK 1 OK: 1-cc gap deals 0 damage", flush=True)

            # 2. Hero in Enemy 5's band far from Enemy 5 (x=20 vs x=100) -> 0 damage
            a.poke(s_lab["ZP_HERO_X"], 20)
            a.poke(s_lab["ZP_HERO_Y"], floor_hero_y)
            a.poke(s_lab["ZP_HERO_DIRTY"], 1)
            a.frame(10)
            e_away = a.peek(s_lab["HERO_ENERGY"], 1)[0]
            assert e_away == 100, f"Expected 100 energy when enemy is away in band, got {e_away}"
            print("CHECK 2 OK: hero in band with enemy away deals 0 damage", flush=True)

            # 3. Standing enemy contact: use breakpoint at GAME_UPDATE for exact single-frame stepping
            bp_pc = s_lab["GAME_UPDATE"]
            a.bp_set(bp_pc)
            try:
                _step_to_game_update(a, bp_pc)
                a.poke(s_lab["HERO_ENERGY"], 100)
                a.poke(s_lab["HAZARD_ENEMY_TIMER"], 0)
                a.poke(s_lab["ZP_HERO_X"], 100)
                a.poke(s_lab["ZP_HERO_Y"], floor_hero_y)
                a.poke(s_lab["ZP_HERO_STATE"], 0)
                a.poke(s_lab["ZP_HERO_DIRTY"], 1)

                # Frame 1 draws the overlapping hero; collision is latched during that frame
                # and processed at the start of Frame 2's game_update.
                _step_to_game_update(a, bp_pc)
                e1 = a.peek(s_lab["HERO_ENERGY"], 1)[0]
                for step in range(4):
                    _step_to_game_update(a, bp_pc)
                    e_cur = a.peek(s_lab["HERO_ENERGY"], 1)[0]
                    assert e_cur == e1 - (step + 1) * e_dmg, (
                        f"Standing enemy frame {step + 1}: expected {e1 - (step + 1) * e_dmg}, got {e_cur}"
                    )
                print(f"CHECK 3 OK: standing enemy drains {e_dmg} per tick ({e1} -> {e_cur})", flush=True)

                # 4. Moving enemy contact: unfreeze Enemy 5 and place hero on its current X
                a.poke(s_lab["EN_PAUSE_SEC"] + 5, 0)
                a.poke(s_lab["EN_PAUSE_TICK"] + 5, 0)
                cur_en5_x = a.peek(s_lab["EN_X"] + 5, 1)[0]
                cur_en5_y = a.peek(s_lab["EN_Y"] + 5, 1)[0]
                a.poke(s_lab["HERO_ENERGY"], 100)
                a.poke(s_lab["HAZARD_ENEMY_TIMER"], 0)
                a.poke(s_lab["ZP_HERO_X"], cur_en5_x)
                a.poke(s_lab["ZP_HERO_Y"], pf_top + en5_bot - cur_en5_y - hero_h)
                a.poke(s_lab["ZP_HERO_DIRTY"], 1)
                _step_to_game_update(a, bp_pc)
                em1 = a.peek(s_lab["HERO_ENERGY"], 1)[0]
                _step_to_game_update(a, bp_pc)
                em2 = a.peek(s_lab["HERO_ENERGY"], 1)[0]
                assert em2 == em1 - e_dmg, f"Moving enemy: expected {em1 - e_dmg}, got {em2}"
                print(f"CHECK 4 OK: moving enemy drains {e_dmg} per tick ({em1} -> {em2})", flush=True)
            finally:
                a.bp_clear_all()

            # 5. Confirm COLPF3 hazards still work in live funky_koval.xex (Room K1)
            _enter_game_safe(a, ROOT / "funky_koval.xex", live_lab)
            vram = bytes(a.peek(live_lab["SCREEN_VRAM"], 960))
            pf3_cells = [
                (idx % 40, idx // 40)
                for idx, ch in enumerate(vram)
                if (ch & 0x80) != 0
            ]
            assert pf3_cells, "Expected at least one COLPF3 cell in K1"
            col, row = pf3_cells[0]
            a.poke(live_lab["HERO_ENERGY"], 100)
            a.poke(live_lab["ZP_HERO_X"], min(152, col * 4))
            a.poke(live_lab["ZP_HERO_Y"], live_lab["PLAYFIELD_TOP_PMG_Y"] + (row + 1) * 8 - live_lab["HERO_SPRITE_HEIGHT"])
            a.poke(live_lab["ZP_HERO_STATE"], 0)
            a.poke(live_lab["ZP_HERO_DIRTY"], 1)
            a.frame(15)
            e_colpf3 = a.peek(live_lab["HERO_ENERGY"], 1)[0]
            assert e_colpf3 < 100, f"Expected COLPF3 hazard to drain energy in K1, got {e_colpf3} (h_dmg={h_dmg})"
            print(f"CHECK 5 OK: COLPF3 hazard still drains energy (100 -> {e_colpf3})", flush=True)

        print("E2E ENEMY DAMAGE: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
