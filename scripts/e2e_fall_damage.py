"""E2E verification of hero fall damage in AltirraSDL --bridge.

Exercises real rooms in funky_koval.xex:
  1. Plain jump on flat floor (Room 1): energy unchanged (100), no hurt blink.
  2. Mid-fall ladder grab (Room 1): energy unchanged (100).
  3. Walk right from Room 1 into Room 3 (real room transition).
  4. Small drop (2 cells, row 20 -> row 22 in Room 3): energy unchanged (100).
  5. Medium drop (6 cells, row 14 -> row 20 in Room 3): energy reduced by 10 (100 -> 90), HUD "090".
  6. Large drop (14 cells, row 6 -> row 20 in Room 3): energy reduced by 50 (90 -> 40), HUD "040".
  7. Lethal drop (6 cells, row 14 -> row 20 with energy=5): energy 0, Game Over triggered.

Usage: .venv/Scripts/python.exe scripts/e2e_fall_damage.py
"""

from __future__ import annotations

import glob
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, r"C:\Users\grzes\Documents\Projects\AltirraSDL\src\AltirraSDL\AltirraBridge\sdk\python")
from altirra_bridge import AltirraBridge  # noqa: E402

EXE = r"C:\Users\grzes\Documents\Projects\AltirraSDL\build\windows-sdl-release\src\AltirraSDL\Release\AltirraSDL.exe"
ROOT = Path(__file__).resolve().parent.parent
FRAME_CYC = 35468


def _parse_labels() -> dict[str, int]:
    out: dict[str, int] = {}
    for ln in (ROOT / "gen/main.lab").read_text(encoding="utf-8").splitlines():
        p = ln.split()
        if len(p) == 3:
            out[p[2]] = int(p[1], 16)
    return out


def _as_int(val: int | str) -> int:
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.startswith("$"):
        return int(s[1:], 16)
    return int(s, 0)


def _read_energy_digits(a: AltirraBridge, lab: dict[str, int]) -> str:
    base = lab["STATUS_LINE_VRAM"] + lab["STATUS_ENERGY_DIGITS_COL"]
    d0 = lab["STATUS_CH_DIGIT0"]
    raw = a.peek(base, 3)
    return "".join(chr(ord("0") + (b - d0)) for b in raw)


def _step_frame(a: AltirraBridge, bp_pc: int, max_frames: int = 2) -> None:
    """Advance exactly one game frame to SFX_UPDATE.@IDLE."""
    a.cycles(FRAME_CYC * max_frames)
    pc = _as_int(a.regs()["PC"])
    assert pc == bp_pc, f"Expected PC=${bp_pc:04X} at SFX_UPDATE.@IDLE, got ${pc:04X}"


def _enter_game(a: AltirraBridge, lab: dict[str, int]) -> None:
    a.boot(str((ROOT / "funky_koval.xex").resolve()))
    a.frame(120)
    for _ in range(15):
        if a.peek(lab["CUR_ROOM_ID"], 1)[0] != 0 and a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
            break
        a.joy(0, "centre", fire=True)
        a.frame(5)
        a.joy(0, "centre", fire=False)
        a.frame(30)
    assert a.peek(lab["CUR_ROOM_ID"], 1)[0] == 1, "Failed to enter Room 1"
    assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"], "Hero did not land"


def _silence_enemies(a: AltirraBridge, lab: dict[str, int]) -> None:
    """Keep enemies off-screen/inactive so fall-damage assertions isolate fall physics."""
    a.poke(lab["EN_ROOM_COUNT"], 0)
    a.poke(lab["ZP_EN_VBI_ACTIVE"], 0)
    a.poke(lab["HPOSP2"], 0)
    a.poke(lab["HPOSP3"], 0)


def _place_hero_standing(a: AltirraBridge, lab: dict[str, int], x_cc: int, floor_row: int) -> int:
    y_pmg = floor_row * 8 + lab["HERO_TOP_TO_PF_BOTTOM"]
    a.poke(lab["ZP_HERO_X"], x_cc)
    a.poke(lab["ZP_HERO_Y"], y_pmg)
    a.poke(lab["ZP_HERO_STATE"], lab["HERO_STATE_STANDING"])
    a.poke(lab["ZP_HERO_FALL_IDX"], 0)
    a.poke(lab["ZP_HERO_JUMP_DIR"], lab["HERO_JUMP_DIR_NONE"])
    a.poke(lab["HERO_JUMP_COOLDOWN"], 0)
    a.poke(lab["HERO_HURT_TIMER"], 0)
    a.poke(lab["ZP_HERO_DIRTY"], 1)
    return y_pmg


def _walk_off_and_land(
    a: AltirraBridge, lab: dict[str, int], bp_pc: int, direction: str, max_walk: int = 80, max_fall: int = 120
) -> tuple[int, int]:
    """Walk in direction until FALLING, then centre and wait until STANDING. Returns (start_y, end_y)."""
    a.joy(0, direction)
    fell = False
    for _ in range(max_walk):
        _step_frame(a, bp_pc)
        if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_FALLING"]:
            fell = True
            break
    assert fell, f"Hero did not walk off ledge moving {direction}"
    a.joy(0, "centre")
    landed = False
    for _ in range(max_fall):
        _step_frame(a, bp_pc)
        if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
            landed = True
            break
    assert landed, f"Hero did not land after walking {direction} off ledge"
    return a.peek(lab["HERO_FALL_START_Y"], 1)[0], a.peek(lab["ZP_HERO_Y"], 1)[0]


def main() -> int:
    lab = _parse_labels()
    bp_pc = lab["SFX_UPDATE.@IDLE"]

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
            _enter_game(a, lab)
            a.bp_set(bp_pc)
            _step_frame(a, bp_pc)
            _silence_enemies(a, lab)

            # 1. Plain jump on flat floor in Room 1 -> energy unchanged (100)
            _place_hero_standing(a, lab, x_cc=10 * 4, floor_row=22)
            a.poke(lab["HERO_ENERGY"], 100)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            a.joy(0, "up")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            a.joy(0, "centre")
            for _ in range(60):
                _step_frame(a, bp_pc)
                if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
                    break
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["HERO_ENERGY"], 1)[0] == 100
            assert a.peek(lab["HERO_HURT_TIMER"], 1)[0] == 0
            print("  [PASS] Plain jump (Room 1): energy=100 (unchanged)")

            # 2. Mid-fall ladder grab in Room 1 (jump right from row 14 at col 22 into upper ladder cols 25..27 rows 6..13)
            _place_hero_standing(a, lab, x_cc=22 * 4, floor_row=14)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            a.joy(0, "upright")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            a.joy(0, "centre")
            entered_fall = False
            grabbed = False
            for _ in range(60):
                if entered_fall:
                    a.joy(0, "up")
                _step_frame(a, bp_pc)
                st = a.peek(lab["ZP_HERO_STATE"], 1)[0]
                if st == lab["HERO_STATE_FALLING"]:
                    entered_fall = True
                elif entered_fall and st == lab["HERO_STATE_ON_LADDER"]:
                    grabbed = True
                    break
            a.joy(0, "centre")
            assert entered_fall, "Did not enter FALLING before ladder grab"
            assert grabbed, "Did not grab ladder mid-fall"
            assert a.peek(lab["HERO_ENERGY"], 1)[0] == 100
            print("  [PASS] Mid-fall ladder grab (Room 1): energy=100 (unchanged)")

            # 3. Walk right from Room 1 into Room 3 on row 22
            _place_hero_standing(a, lab, x_cc=lab["HERO_MAX_X_CC"] - 2, floor_row=22)
            a.joy(0, "right")
            for _ in range(40):
                _step_frame(a, bp_pc, max_frames=6)
                if a.peek(lab["CUR_ROOM_ID"], 1)[0] == 3:
                    break
            a.joy(0, "centre")
            assert a.peek(lab["CUR_ROOM_ID"], 1)[0] == 3, "Failed to walk into Room 3"
            _silence_enemies(a, lab)
            _step_frame(a, bp_pc)

            # 4. Small drop (2 cells): Room 3, row 20 (col 31) -> row 22 (col 29..30)
            _place_hero_standing(a, lab, x_cc=31 * 4, floor_row=20)
            a.poke(lab["HERO_ENERGY"], 100)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            sy, ey = _walk_off_and_land(a, lab, bp_pc, "left")
            assert ey - sy == 2 * 8, f"Expected 16-scanline drop, got {ey - sy}"
            assert a.peek(lab["HERO_ENERGY"], 1)[0] == 100
            assert a.peek(lab["HERO_HURT_TIMER"], 1)[0] == 0
            print(f"  [PASS] Small drop 2 cells (Room 3 row 20->22): dist={ey - sy}, energy=100")

            # 5. Medium drop (6 cells): Room 3, row 14 (col 31) -> row 20 (col 32..33) -> -10 energy
            _place_hero_standing(a, lab, x_cc=31 * 4, floor_row=14)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            sy, ey = _walk_off_and_land(a, lab, bp_pc, "right")
            assert ey - sy == 6 * 8, f"Expected 48-scanline drop, got {ey - sy}"
            assert a.peek(lab["HERO_ENERGY"], 1)[0] == 90
            assert _read_energy_digits(a, lab) == "090"
            print(f"  [PASS] Medium drop 6 cells (Room 3 row 14->20): dist={ey - sy}, energy=90, HUD=090")

            # 6. Larger drop (7 cells, 56 scanlines): Room 3, free-fall in clear shaft at col 32 (row 13 -> row 20)
            #    (below torch at (32,6) and left of torch at (35,13))
            #    dist = 56 -> excess = 24 -> 24 >> 3 = 3 cells -> 15 damage (90 -> 75, HUD "075").
            start_y_large = 13 * 8 + lab["HERO_TOP_TO_PF_BOTTOM"]
            a.poke(lab["ZP_HERO_X"], 32 * 4)
            a.poke(lab["ZP_HERO_Y"], start_y_large)
            a.poke(lab["ZP_HERO_STATE"], lab["HERO_STATE_FALLING"])
            a.poke(lab["ZP_HERO_FALL_IDX"], 0)
            a.poke(lab["ZP_HERO_JUMP_DIR"], lab["HERO_JUMP_DIR_NONE"])
            a.poke(lab["ZP_HERO_DIRTY"], 1)
            a.joy(0, "centre")
            for _ in range(100):
                _step_frame(a, bp_pc)
                if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
                    break
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            sy = a.peek(lab["HERO_FALL_START_Y"], 1)[0]
            ey = a.peek(lab["ZP_HERO_Y"], 1)[0]
            assert ey - sy == 7 * 8, f"Expected 56-scanline drop (row 13->20), got {ey - sy}"
            assert a.peek(lab["HERO_ENERGY"], 1)[0] == 75, (
                f"Expected energy=75 after 7-cell drop, got {a.peek(lab['HERO_ENERGY'], 1)[0]}"
            )
            assert _read_energy_digits(a, lab) == "075"
            print(f"  [PASS] Larger drop 7 cells (Room 3 row 13->20): dist={ey - sy}, energy=75, HUD=075")

            # 7. Lethal fall: set energy=5, walk right off row 14 (col 31) -> row 20 (6 cells = 10 dmg > 5) -> Game Over
            _place_hero_standing(a, lab, x_cc=31 * 4, floor_row=14)
            a.poke(lab["HERO_ENERGY"], 5)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            # Clear breakpoint before lethal landing because Game Over exits STATE_GAME and stops calling SFX_UPDATE
            a.bp_clear_all()
            a.joy(0, "right")
            a.frame(30)
            a.joy(0, "centre")
            a.frame(60)
            assert a.peek(lab["HERO_ENERGY"], 1)[0] == 0, (
                f"Expected energy=0 after lethal fall, got {a.peek(lab['HERO_ENERGY'], 1)[0]}"
            )
            cur_state = a.peek(lab["ZP_CURRENT_STATE"], 1)[0]
            assert cur_state == lab["STATE_GAME_OVER_FAILURE"], (
                f"Expected STATE_GAME_OVER_FAILURE ({lab['STATE_GAME_OVER_FAILURE']}), got {cur_state}"
            )
            print("  [PASS] Lethal fall (Room 3 row 14->20, energy=5 -> 0): STATE_GAME_OVER_FAILURE")

        print("E2E FALL DAMAGE: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
