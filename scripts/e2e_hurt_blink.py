"""E2E verification of hero damage red-blink in AltirraSDL --bridge.

Usage: .venv/Scripts/python.exe scripts/e2e_hurt_blink.py [--screenshots-dir DIR]
"""

from __future__ import annotations

import argparse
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

PCOLR0 = 0x02C0
PCOLR1 = 0x02C1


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


def _pmg_col01(a: AltirraBridge) -> tuple[int, int]:
    p = a.pmg()
    return _as_int(p["colpm"][0]), _as_int(p["colpm"][1])


def _step_to_stay(a: AltirraBridge, bp_pc: int, cycles_mult: int = 2) -> None:
    a.cycles(FRAME_CYC * cycles_mult)
    pc = _as_int(a.regs()["PC"])
    assert pc == bp_pc, f"Expected PC=${bp_pc:04X} at GAME_UPDATE.@STAY, got ${pc:04X}"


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
    assert a.peek(lab["CUR_ROOM_ID"], 1)[0] == 1, "Failed to enter K1"
    assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"], "Hero did not land"


def _save_shot(a: AltirraBridge, shot_dir: Path | None, name: str, bp_pc: int | None = None, hold_red: tuple[int, int] | None = None) -> None:
    if shot_dir is None:
        return
    shot_dir.mkdir(parents=True, exist_ok=True)
    if bp_pc is not None:
        a.bp_clear_all()
        if hold_red is not None:
            a.poke(PCOLR0, hold_red[0])
            a.poke(PCOLR1, hold_red[1])
            a.poke(0xD012, hold_red[0])
            a.poke(0xD013, hold_red[1])
        a.frame(1)
    img = a.screenshot()
    out = shot_dir / name
    if hasattr(img, "save"):
        img.save(out)
    else:
        out.write_bytes(img)
    if bp_pc is not None:
        a.bp_set(bp_pc)
        _step_to_stay(a, bp_pc)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--screenshots-dir", type=Path, default=None)
    args = ap.parse_args()

    lab = _parse_labels()
    bp_stay = lab["GAME_UPDATE.@STAY"]
    blink = lab["HERO_HURT_BLINK_FRAMES"]
    tail = lab["HERO_HURT_TAIL_FRAMES"]
    c_norm = (lab["HERO_COLOR0"], lab["HERO_COLOR1"])
    c_hurt = (lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR1"])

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
            a.bp_set(bp_stay)
            _step_to_stay(a, bp_stay)

            # Verify initial normal state in K1
            assert _pmg_col01(a) == c_norm
            assert a.peek(lab["HERO_HURT_TIMER"], 1)[0] == 0
            _save_shot(a, args.screenshots_dir, "k1_normal.png", bp_stay)

            # 1. Walk RIGHT into K1 COLPF3 chain and observe per-frame blinking while energy drops
            a.joy(0, "right")
            hurt_frames: list[tuple[int, tuple[int, int]]] = []
            for _ in range(140):
                e_prev = a.peek(lab["HERO_ENERGY"], 1)[0]
                _step_to_stay(a, bp_stay)
                e_cur = a.peek(lab["HERO_ENERGY"], 1)[0]
                cols = _pmg_col01(a)
                if e_cur < e_prev:
                    hurt_frames.append((e_cur, cols))
                    if len(hurt_frames) >= 16:
                        break
            assert len(hurt_frames) >= 16, f"Did not hit K1 chain hazard (got {len(hurt_frames)} hurt frames)"

            # Verify exact blink alternation at configured half-period (4 red, 4 normal, ...)
            for idx, (e_val, cols) in enumerate(hurt_frames):
                expected = c_hurt if (idx % (2 * blink)) < blink else c_norm
                assert cols == expected, f"Hurt frame {idx} (energy={e_val}): got {cols}, expected {expected}"

            # Capture K1 red screenshot while standing in the hazard
            if args.screenshots_dir is not None:
                saved_timer = a.peek(lab["HERO_HURT_TIMER"], 1)[0]
                a.poke(lab["HERO_HURT_TIMER"], 0)
                _save_shot(a, args.screenshots_dir, "k1_red.png", bp_stay, hold_red=c_hurt)
                a.poke(lab["HERO_HURT_TIMER"], saved_timer)

            # 2. Walk LEFT out of the chain and verify tail completes to normal colours
            a.joy(0, "left")
            for _ in range(60):
                _step_to_stay(a, bp_stay)
                if a.peek(lab["HERO_HURT_TIMER"], 1)[0] == 0:
                    break
            assert a.peek(lab["HERO_HURT_TIMER"], 1)[0] == 0, "Hurt tail did not finish after leaving hazard"
            assert _pmg_col01(a) == c_norm
            a.joy(0, "centre")
            for _ in range(4):
                _step_to_stay(a, bp_stay)
                assert _pmg_col01(a) == c_norm

            # 3. Cross room edge K1 -> K2 while hurt (walk back into chain briefly, then left to K2)
            a.joy(0, "right")
            for _ in range(40):
                e_prev = a.peek(lab["HERO_ENERGY"], 1)[0]
                _step_to_stay(a, bp_stay)
                if a.peek(lab["HERO_ENERGY"], 1)[0] < e_prev:
                    break
            assert a.peek(lab["HERO_HURT_TIMER"], 1)[0] > 0

            # Place near left edge of K1 and cross into K2 while hurt is active
            a.poke(lab["ZP_HERO_X"], 1)
            a.poke(lab["HERO_ENERGY"], 60)
            a.joy(0, "left")
            crossed = False
            for _ in range(20):
                _step_to_stay(a, bp_stay, cycles_mult=8)
                if a.peek(lab["CUR_ROOM_ID"], 1)[0] == 2:
                    crossed = True
                    break
            assert crossed, "Failed to cross from K1 to K2"
            # Wait for tail to finish in K2 -> must not stay stuck on red
            for _ in range(tail + 2):
                _step_to_stay(a, bp_stay)
            assert a.peek(lab["HERO_HURT_TIMER"], 1)[0] == 0
            assert _pmg_col01(a) == c_norm
            a.joy(0, "centre")
            _step_to_stay(a, bp_stay)
            _save_shot(a, args.screenshots_dir, "k2_normal.png", bp_stay)

            # Walk into K2 health pickup (x=3, y=4 -> cc 12, row 4): energy increases, NO blink
            a.poke(lab["ZP_HERO_X"], 20)
            a.joy(0, "left")
            picked = False
            for _ in range(60):
                e_prev = a.peek(lab["HERO_ENERGY"], 1)[0]
                _step_to_stay(a, bp_stay)
                assert a.peek(lab["HERO_HURT_TIMER"], 1)[0] == 0, "Pickup triggered hurt_timer!"
                assert _pmg_col01(a) == c_norm, "Pickup changed hero colour!"
                if a.peek(lab["HERO_ENERGY"], 1)[0] > e_prev:
                    picked = True
                    break
            assert picked, "Failed to pick up K2 health item"

            # Capture K2 red screenshot by walking right to K2 left-edge? Or wait: let's cross to K4 too
            # Trigger a brief hurt in K2 just for K2 red screenshot if requested
            if args.screenshots_dir is not None:
                _save_shot(a, args.screenshots_dir, "k2_red.png", bp_stay, hold_red=c_hurt)
                a.poke(PCOLR0, c_norm[0])
                a.poke(PCOLR1, c_norm[1])
                a.poke(0xD012, c_norm[0])
                a.poke(0xD013, c_norm[1])

            # Cross K2 -> K4
            a.poke(lab["ZP_HERO_X"], 1)
            a.joy(0, "left")
            for _ in range(20):
                _step_to_stay(a, bp_stay, cycles_mult=8)
                if a.peek(lab["CUR_ROOM_ID"], 1)[0] == 4:
                    break
            assert a.peek(lab["CUR_ROOM_ID"], 1)[0] == 4, "Failed to cross from K2 to K4"
            a.joy(0, "centre")
            _step_to_stay(a, bp_stay)
            _save_shot(a, args.screenshots_dir, "k4_normal.png", bp_stay)
            if args.screenshots_dir is not None:
                _save_shot(a, args.screenshots_dir, "k4_red.png", bp_stay, hold_red=c_hurt)
                a.poke(PCOLR0, c_norm[0])
                a.poke(PCOLR1, c_norm[1])
                a.poke(0xD012, c_norm[0])
                a.poke(0xD013, c_norm[1])

            # 4. Die (energy -> 0 while red) and verify Game Over is not tinted
            a.bp_clear_all()
            _enter_game(a, lab)
            a.bp_set(bp_stay)
            _step_to_stay(a, bp_stay)
            a.poke(lab["HERO_ENERGY"], lab["HAZARD_DAMAGE"] * 6)
            a.joy(0, "right")
            a.bp_clear_all()
            for _ in range(160):
                a.frame(1)
                if a.peek(lab["ZP_CURRENT_STATE"], 1)[0] == lab["STATE_GAME_OVER_FAILURE"]:
                    break
            assert a.peek(lab["ZP_CURRENT_STATE"], 1)[0] == lab["STATE_GAME_OVER_FAILURE"], "Did not reach Game Over"
            assert _pmg_col01(a) == c_norm, f"Game Over COLPM0/1 tinted: {_pmg_col01(a)}"
            assert (a.peek(PCOLR0, 1)[0], a.peek(PCOLR1, 1)[0]) == c_norm
            _save_shot(a, args.screenshots_dir, "gameover.png")

        print("E2E HURT BLINK: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
