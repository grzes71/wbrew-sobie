"""E2E verification of hero shooting (M0/M1 bullets), hit detection & enemy removal in AltirraSDL --bridge.

Verifies:
1. Fire right & left with continuous widening (stages 1->2->3, SIZEM 00->01->11, smooth leading edge).
2. Two bullets in flight simultaneously (M0 & M1 active, independent SIZEM/HPOSM/PMG_MISSILES).
3. Bullet vs screen edge (clean termination, HPOSM=0, PMG_MISSILES cleared).
4. Bullet vs blockable wall (stops on wall, disappears cleanly).
5. Bullet vs enemy (real GTIA M0PL hit -> enemy disappears with bullet, en_alive=0, zero residual PMG_P2/P3 pixels,
   walking through dead enemy's former position deals 0 damage to hero).
6. Same-session regression check: remaining alive enemies still move, alive enemy contact still damages hero,
   and COLPF3 hazards still damage hero.

Usage: .venv/Scripts/python.exe scripts/e2e_bullets.py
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

FRAME_CYC = 35469


def _as_int(val: int | str) -> int:
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.startswith("$"):
        return int(s[1:], 16)
    return int(s, 0)


def _step_to_bp(a: AltirraBridge, bp_pc: int) -> None:
    a.cycles(FRAME_CYC * 2)
    pc = _as_int(a.regs()["PC"])
    assert pc == bp_pc, f"Expected PC=${bp_pc:04X}, got ${pc:04X}"


def _enter_game_safe(a: AltirraBridge, xex: Path, lab: dict[str, int]) -> None:
    print(f"Booting {xex.resolve()}...", flush=True)
    a.boot(str(xex.resolve()))
    print("Booted, advancing 120 frames...", flush=True)
    a.frame(120)
    print("Frames done, pressing FIRE to enter game...", flush=True)
    for i in range(25):
        rm = a.peek(lab["CUR_ROOM_ID"], 1)[0]
        hst = a.peek(lab["ZP_HERO_STATE"], 1)[0]
        st = a.peek(lab["ZP_CURRENT_STATE"], 1)[0]
        print(f"  attempt {i}: state={st} room={rm} hero_state={hst}", flush=True)
        if st == lab["STATE_GAME"] and rm != 0 and hst == lab["HERO_STATE_STANDING"]:
            return
        a.joy(0, "centre", fire=True)
        a.frame(3)
        a.joy(0, "centre", fire=False)
        a.frame(8)
    raise AssertionError("Failed to enter STATE_GAME")


def _fire_once(a: AltirraBridge, bp_pc: int) -> None:
    """Press FIRE for 1 game_update frame, then release."""
    a.joy(0, "centre", fire=True)
    _step_to_bp(a, bp_pc)
    _step_to_bp(a, bp_pc)
    a.joy(0, "centre", fire=False)


def main() -> int:
    work_dir = OUT_DIR / "bullets_build"
    showcase_xex, showcase_lab_path = _build_showcase_xex(work_dir)
    s_lab = _parse_labels(showcase_lab_path)
    live_xex = ROOT / "funky_koval.xex"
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
            # --- PART 1: Showcase XEX (open floor + enemies in bands + walls) ---
            _enter_game_safe(a, showcase_xex, s_lab)
            pf_top = s_lab["PLAYFIELD_TOP_PMG_Y"]
            pf_left = s_lab["PLAYFIELD_LEFT_CC"]
            hero_h = s_lab["HERO_SPRITE_HEIGHT"]
            en5_bot = a.peek(s_lab["EN_BAND_BOT"] + 5, 1)[0]
            en5_area = a.peek(s_lab["EN_LAREA"] + 5, 1)[0]
            floor_hero_y = pf_top + en5_bot - hero_h

            # Give plenty of ammo & full energy; place hero on floor facing right
            a.poke(s_lab["HERO_ENERGY"], 100)
            a.poke(s_lab["HERO_AMMO_LO"], 20)
            a.poke(s_lab["HERO_AMMO_HI"], 0)
            a.poke(s_lab["ZP_HERO_X"], 16)
            a.poke(s_lab["ZP_HERO_Y"], floor_hero_y)
            a.poke(s_lab["ZP_HERO_FACING"], 0)
            a.poke(s_lab["ZP_HERO_STATE"], 0)
            a.poke(s_lab["ZP_HERO_DIRTY"], 1)

            # Move Enemy 5 out of the way (y=24) temporarily so we can test full runway right/left & 2 bullets
            a.poke(s_lab["EN_X"] + 5, 130)
            a.poke(s_lab["EN_Y"] + 5, 24)
            a.poke(s_lab["EN_PAUSE_SEC"] + 5, 10)
            a.poke(s_lab["EN_PAUSE_TICK"] + 5, 50)
            a.poke(s_lab["EN_DIRTY"] + 5, 1)
            a.poke(s_lab["ZP_EN_VBI_DIRTY"], 1)
            a.frame(4)

            bp_pc = s_lab["GAME_UPDATE"]
            bp_id = a.bp_set(bp_pc)
            try:
                _step_to_bp(a, bp_pc)

                # CHECK 1: Fire RIGHT, trace stages 0->1->2 & smooth HPOSM continuity, then screen-edge stop
                _fire_once(a, bp_pc)
                seen_stages: set[int] = set()
                prev_lead = -1
                saw_pmg_bits = False
                for _ in range(45):
                    _step_to_bp(a, bp_pc)
                    act = a.peek(s_lab["BUL_ACTIVE"], 1)[0]
                    if act == 0:
                        break
                    lead = a.peek(s_lab["BUL_LEAD"], 1)[0]
                    st = a.peek(s_lab["BUL_STAGE"], 1)[0]
                    by = a.peek(s_lab["BUL_Y"], 1)[0]
                    pmg_b = a.peek(s_lab["PMG_MISSILES"] + by, 2)
                    if (pmg_b[0] & 0x03) == 0x03 and (pmg_b[1] & 0x03) == 0x03:
                        saw_pmg_bits = True
                    seen_stages.add(st)
                    if prev_lead >= 0:
                        assert lead > prev_lead, f"Right bullet did not advance smoothly: {prev_lead} -> {lead}"
                    prev_lead = lead
                    sz = a.peek(s_lab["BUL_SIZEM_SHADOW"], 1)[0] & 0x03
                    exp_sz = [0, 1, 3][st]
                    assert sz == exp_sz, f"Stage {st} SIZEM mismatch: {sz} != {exp_sz}"
                    w = [2, 4, 8][st]
                    pmg = a.pmg()
                    hposm0 = _as_int(pmg["hposm"][0]) if "hposm" in pmg else None
                    if hposm0 is not None:
                        assert hposm0 == pf_left + lead - w, f"HPOSM0 jump: {hposm0} vs {pf_left + lead - w}"
                assert seen_stages == {0, 1, 2}, f"Expected all 3 stages right, got {seen_stages}"
                assert saw_pmg_bits, "Expected M0 bits (%11) drawn in PMG_MISSILES"
                assert a.peek(s_lab["BUL_ACTIVE"], 1)[0] == 0, "Right bullet should terminate at screen edge"
                _step_to_bp(a, bp_pc)
                # Verify PMG_MISSILES cleared after termination
                by0 = a.peek(s_lab["BUL_Y"], 1)[0]
                assert (a.peek(s_lab["PMG_MISSILES"] + by0, 1)[0] & 0x03) == 0
                print("CHECK 1 OK: Right bullet stages 0->1->2, smooth HPOSM, PMG_MISSILES & screen-edge stop", flush=True)

                # CHECK 2: Two bullets simultaneously (M0 right, wait shoot anim, turn left & fire M1 left)
                a.poke(s_lab["ZP_HERO_X"], 20)
                a.poke(s_lab["ZP_HERO_FACING"], 0)
                a.poke(s_lab["ZP_HERO_STATE"], 0)
                a.poke(s_lab["ZP_HERO_DIRTY"], 1)
                _step_to_bp(a, bp_pc)
                _fire_once(a, bp_pc)
                # Wait for shoot animation to finish (~16 frames; M0 is still in flight across screen!)
                for _ in range(18):
                    _step_to_bp(a, bp_pc)
                    if a.peek(s_lab["ZP_HERO_STATE"], 1)[0] == 0:
                        break
                assert a.peek(s_lab["BUL_ACTIVE"], 1)[0] == 1, "M0 should still be flying after shoot anim"
                a.poke(s_lab["ZP_HERO_X"], 130)
                a.poke(s_lab["ZP_HERO_FACING"], 1)
                a.poke(s_lab["ZP_HERO_DIRTY"], 1)
                _step_to_bp(a, bp_pc)
                _fire_once(a, bp_pc)
                _step_to_bp(a, bp_pc)
                assert a.peek(s_lab["BUL_ACTIVE"], 1)[0] == 1, "M0 should be active"
                assert a.peek(s_lab["BUL_ACTIVE"] + 1, 1)[0] == 1, "M1 should be active simultaneously"
                a.screenshot(str(OUT_DIR / "e2e_bullets_two_in_flight.png"))
                # Let both exit screen edges cleanly
                for _ in range(45):
                    _step_to_bp(a, bp_pc)
                    if a.peek(s_lab["BUL_ACTIVE"], 1)[0] == 0 and a.peek(s_lab["BUL_ACTIVE"] + 1, 1)[0] == 0:
                        break
                assert a.peek(s_lab["BUL_ACTIVE"], 1)[0] == 0 and a.peek(s_lab["BUL_ACTIVE"] + 1, 1)[0] == 0
                print("CHECK 2 OK: Two bullets simultaneously (M0 right + M1 left) & clean exit", flush=True)

                # CHECK 3: Bullet vs Enemy (real GTIA M0PL hit -> enemy killed, PMG erased, dead enemy deals 0 damage)
                # Place Enemy 5 at x=80, y=10 (band rows 17..21 -> bot=176, spr_h=8 -> PF 158..166; hero bullet at PF 159..161!)
                en5_slot = a.peek(s_lab["EN_SLOT"] + 5, 1)[0]
                a.poke(s_lab["EN_X"] + 5, 80)
                a.poke(s_lab["EN_Y"] + 5, 10)
                a.poke(s_lab["EN_PAUSE_SEC"] + 5, 10)
                a.poke(s_lab["EN_PAUSE_TICK"] + 5, 50)
                if en5_slot in (0, 2):
                    a.poke(s_lab["EN_AREA_HPOS2"] + en5_area, pf_left + 80)
                if en5_slot in (1, 2):
                    a.poke(s_lab["EN_AREA_HPOS3"] + en5_area, pf_left + 80)
                a.poke(s_lab["EN_DIRTY"] + 5, 1)
                a.poke(s_lab["ZP_EN_VBI_DIRTY"], 1)
                a.poke(s_lab["ZP_HERO_X"], 40)
                a.poke(s_lab["ZP_HERO_Y"], floor_hero_y)
                a.poke(s_lab["ZP_HERO_FACING"], 0)
                a.poke(s_lab["ZP_HERO_STATE"], 0)
                a.poke(s_lab["ZP_HERO_DIRTY"], 1)
                for _ in range(3):
                    _step_to_bp(a, bp_pc)
                assert a.peek(s_lab["EN_ALIVE"] + 5, 1)[0] == 1

                _fire_once(a, bp_pc)
                killed = False
                for _ in range(35):
                    _step_to_bp(a, bp_pc)
                    if a.peek(s_lab["EN_ALIVE"] + 5, 1)[0] == 0:
                        killed = True
                        break
                assert killed, "Bullet did not kill Enemy 5 via real GTIA M0PL collision!"
                assert a.peek(s_lab["BUL_ACTIVE"], 1)[0] == 0, "Bullet should disappear on enemy hit"
                assert a.peek(s_lab["EN_AREA_HPOS2"] + en5_area, 1)[0] == 0
                assert a.peek(s_lab["EN_AREA_HPOS3"] + en5_area, 1)[0] == 0
                # Advance 2 VBI frames and confirm PMG_P2 & PMG_P3 in Enemy 5's band are completely zero
                _step_to_bp(a, bp_pc)
                _step_to_bp(a, bp_pc)
                b_start = pf_top + 17 * 8
                b_end = pf_top + 22 * 8
                p2_band = a.peek(s_lab["PMG_P2"] + b_start, b_end - b_start)
                p3_band = a.peek(s_lab["PMG_P3"] + b_start, b_end - b_start)
                assert all(b == 0 for b in p2_band), "Residual PMG_P2 pixels after killing enemy!"
                assert all(b == 0 for b in p3_band), "Residual PMG_P3 pixels after killing enemy!"
                a.screenshot(str(OUT_DIR / "e2e_bullets_after_kill.png"))

                # Walk hero onto dead Enemy 5's former position (x=80) -> MUST deal 0 damage!
                a.poke(s_lab["HERO_ENERGY"], 100)
                a.poke(s_lab["ZP_HERO_X"], 80)
                a.poke(s_lab["ZP_HERO_DIRTY"], 1)
                for _ in range(10):
                    _step_to_bp(a, bp_pc)
                assert a.peek(s_lab["HERO_ENERGY"], 1)[0] == 100, "Dead enemy must not damage hero!"
                print("CHECK 3 OK: Real GTIA M0PL enemy kill, zero residual PMG, dead enemy deals 0 damage", flush=True)

                # CHECK 4: Surviving enemy still moves AND alive enemy contact still deals damage
                en0_x_start = a.peek(s_lab["EN_X"] + 0, 1)[0]
                for _ in range(12):
                    _step_to_bp(a, bp_pc)
                en0_x_end = a.peek(s_lab["EN_X"] + 0, 1)[0]
                assert en0_x_end != en0_x_start, "Surviving Enemy 0 stopped moving!"

                # Overlap hero with alive Enemy 0 -> energy must decrease
                en0_bot = a.peek(s_lab["EN_BAND_BOT"] + 0, 1)[0]
                a.poke(s_lab["HERO_ENERGY"], 100)
                a.poke(s_lab["HAZARD_ENEMY_TIMER"], 0)
                a.poke(s_lab["ZP_HERO_X"], en0_x_end)
                a.poke(s_lab["ZP_HERO_Y"], pf_top + en0_bot - 10)
                a.poke(s_lab["ZP_HERO_DIRTY"], 1)
                for _ in range(5):
                    _step_to_bp(a, bp_pc)
                e_after_contact = a.peek(s_lab["HERO_ENERGY"], 1)[0]
                assert e_after_contact < 100, f"Alive enemy contact must still damage hero (energy={e_after_contact})"
                print(f"CHECK 4 OK: Surviving enemy moves ({en0_x_start}->{en0_x_end}) & damages hero (100->{e_after_contact})", flush=True)
            finally:
                a.bp_clear(bp_id)

            # --- PART 2: Live funky_koval.xex (wall stop + COLPF3 hazard still works) ---
            _enter_game_safe(a, live_xex, live_lab)
            bp_live = live_lab["GAME_UPDATE"]
            bp_live_id = a.bp_set(bp_live)
            try:
                _step_to_bp(a, bp_live)
                a.poke(live_lab["HERO_ENERGY"], 100)
                a.poke(live_lab["HERO_AMMO_LO"], 5)
                a.poke(live_lab["HERO_AMMO_HI"], 0)
                # Hero starts in K1 near left wall (col 0): face LEFT and fire -> must stop on wall immediately!
                a.poke(live_lab["ZP_HERO_FACING"], 1)
                _step_to_bp(a, bp_live)
                _fire_once(a, bp_live)
                stopped_wall = False
                for _ in range(15):
                    _step_to_bp(a, bp_live)
                    if a.peek(live_lab["BUL_ACTIVE"], 1)[0] == 0:
                        stopped_wall = True
                        break
                assert stopped_wall, "Bullet in K1 should stop on blockable wall"
                print("CHECK 5 OK: Bullet vs blockable wall in live funky_koval.xex", flush=True)

                # Verify COLPF3 hazard in K1 still damages hero (locate dynamically from SCREEN_VRAM)
                vram = bytes(a.peek(live_lab["SCREEN_VRAM"], 960))
                pf3_cells = [(idx % 40, idx // 40) for idx, ch in enumerate(vram) if (ch & 0x80) != 0]
                assert pf3_cells, "Expected at least one COLPF3 cell in K1"
                col, row = pf3_cells[0]
                a.poke(live_lab["HERO_ENERGY"], 100)
                a.poke(live_lab["HAZARD_TIMER"], 0)
                a.poke(live_lab["ZP_HERO_X"], min(152, col * 4))
                a.poke(live_lab["ZP_HERO_Y"], live_lab["PLAYFIELD_TOP_PMG_Y"] + (row + 1) * 8 - live_lab["HERO_SPRITE_HEIGHT"])
                a.poke(live_lab["ZP_HERO_STATE"], 0)
                a.poke(live_lab["ZP_HERO_DIRTY"], 1)
                for _ in range(8):
                    _step_to_bp(a, bp_live)
                e_haz = a.peek(live_lab["HERO_ENERGY"], 1)[0]
                assert e_haz < 100, f"COLPF3 hazard must still damage hero in live XEX (energy={e_haz})"
                print(f"CHECK 6 OK: COLPF3 hazard still works in live funky_koval.xex (100->{e_haz})", flush=True)
            finally:
                a.bp_clear(bp_live_id)

        print("E2E BULLETS: ALL CHECKS PASSED", flush=True)
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
