"""E2E verification of zero-rise ceiling jump gate & floor fall-through fix in AltirraSDL --bridge.

Verifies:
  1. Thin floor at row 15 with lower floor at row 20, full ceiling at row 11 (head_row-1):
     hold UP+RIGHT and UP+LEFT for 120 frames -> ZP_HERO_Y never changes (133),
     SFX_JUMP_IDX == 0, HERO_JUMP_COOLDOWN == 0.
  2. Partial-overlap ceiling cell at row 11 (overlapping only part of 8 cc footprint):
     UP+RIGHT and UP+LEFT walk without jumping; ZP_HERO_Y stays 133.
  3. Remove ceiling in RAM while UP+RIGHT stays held -> jump launches automatically!
  4. Ladder FIRE under ceiling at head_row-1 -> does nothing (state unchanged, no jump/shot).

Usage: .venv/Scripts/python.exe scripts/e2e_zero_rise_ceiling.py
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


def _poke_bytes(a: AltirraBridge, addr: int, data: bytes) -> None:
    for i, b in enumerate(data):
        a.poke(addr + i, b)


def _set_cell(a: AltirraBridge, map_addr: int, col: int, row: int, val: bool = True) -> None:
    idx = row * 5 + (col >> 3)
    cur = a.peek(map_addr + idx, 1)[0]
    mask = 0x80 >> (col & 7)
    a.poke(map_addr + idx, (cur | mask) if val else (cur & ~mask))


def _step_frame(a: AltirraBridge, bp_pc: int) -> None:
    a.cycles(FRAME_CYC * 2)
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
    assert a.peek(lab["CUR_ROOM_ID"], 1)[0] != 0, "Failed to enter STATE_GAME"
    assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"], "Hero did not land"


def _setup_scene(
    a: AltirraBridge,
    lab: dict[str, int],
    *,
    floor_row: int = 15,
    lower_row: int = 20,
    ceil_cols: list[int] | None = None,
    ladder_cols: list[int] | None = None,
    hero_x: int = 48,
) -> int:
    bmap = lab["ROOM_BLOCK_MAP"]
    lmap = lab["ROOM_LADDER_MAP"]
    _poke_bytes(a, bmap, bytes(120))
    _poke_bytes(a, lmap, bytes(120))
    for c in range(40):
        _set_cell(a, bmap, c, floor_row, True)
        _set_cell(a, bmap, c, lower_row, True)
    ceil_row = floor_row - 4  # head_row - 1
    for c in ceil_cols or []:
        _set_cell(a, bmap, c, ceil_row, True)
    for c in ladder_cols or []:
        for r in range(floor_row, lower_row):
            _set_cell(a, lmap, c, r, True)
        # Replace floor under ladder with ladder rung
        _set_cell(a, bmap, c, floor_row, False)

    floor_y = lab["PLAYFIELD_TOP_PMG_Y"] + floor_row * 8 - 24
    a.poke(lab["ZP_HERO_X"], hero_x)
    a.poke(lab["ZP_HERO_Y"], floor_y)
    a.poke(lab["ZP_HERO_STATE"], lab["HERO_STATE_STANDING"])
    a.poke(lab["ZP_HERO_FALL_IDX"], 0)
    a.poke(lab["ZP_HERO_JUMP_DIR"], lab["HERO_JUMP_DIR_NONE"])
    a.poke(lab["HERO_JUMP_COOLDOWN"], 0)
    a.poke(lab["HERO_ENERGY"], 100)
    a.poke(lab["SFX_JUMP_IDX"], 0)
    a.poke(lab["EN_ROOM_COUNT"], 0)
    a.poke(lab["ZP_EN_VBI_ACTIVE"], 0)
    a.poke(lab["PICKUP_COLLECTED_BITS"], 0xFF)
    return floor_y


def main() -> int:
    lab = _parse_labels()
    bp_pc = lab["SFX_UPDATE.@IDLE"]
    cd_frames = lab["HERO_JUMP_COOLDOWN_FRAMES"]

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

            # 1. Full ceiling at row 11: hold UP+RIGHT (120 frames) and UP+LEFT (120 frames)
            for direction, start_x in (("upright", 24), ("upleft", 120)):
                floor_y = _setup_scene(a, lab, ceil_cols=list(range(40)), hero_x=start_x)
                a.joy(0, "centre")
                _step_frame(a, bp_pc)
                a.joy(0, direction)
                for frame in range(120):
                    a.poke(lab["HERO_ENERGY"], 100)
                    _step_frame(a, bp_pc)
                    assert a.peek(lab["ZP_HERO_Y"], 1)[0] == floor_y, (
                        f"{direction} frame {frame}: Y changed to {a.peek(lab['ZP_HERO_Y'], 1)[0]} != {floor_y}"
                    )
                    assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0
                    assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == 0
                end_x = a.peek(lab["ZP_HERO_X"], 1)[0]
                assert (end_x > start_x) if direction == "upright" else (end_x < start_x)
                a.joy(0, "centre")
                _step_frame(a, bp_pc)
                print(f"  [PASS] Full ceiling {direction} (120 frames): Y={floor_y} unchanged, walked {start_x}->{end_x}, sfx=0, cd=0")

            # 2. Partial-overlap single ceiling cell at col 12, hero at x=50 (footprint cols 12..14):
            #    UP+RIGHT walks cleanly without jumping, then as soon as ceiling is removed while held -> jumps!
            floor_y = _setup_scene(a, lab, ceil_cols=[12], hero_x=50)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            a.joy(0, "upright")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] == floor_y
            assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == 0
            assert a.peek(lab["ZP_HERO_X"], 1)[0] == 51
            # Remove ceiling cell while UP+RIGHT stays held -> jumps immediately on next frame!
            _set_cell(a, lab["ROOM_BLOCK_MAP"], 12, 11, False)
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] < floor_y
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            print("  [PASS] Partial-overlap ceiling: denied while blocked, launches immediately when ceiling removed")

            # 3. Ladder FIRE under ceiling at row 11 -> does nothing (stays STANDING on rung, no jump/shot)
            floor_y = _setup_scene(a, lab, ceil_cols=[12, 13], ladder_cols=[12, 13], hero_x=48)
            a.poke(lab["HERO_AMMO_LO"], 5)
            a.poke(lab["HERO_AMMO_HI"], 0)
            a.joy(0, "centre", fire=False)
            _step_frame(a, bp_pc)
            a.joy(0, "centre", fire=True)
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] == floor_y
            assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == 0
            assert a.peek(lab["HERO_AMMO_LO"], 1)[0] == 5
            a.joy(0, "centre", fire=False)
            print("  [PASS] Ladder FIRE under ceiling: denied (state=STANDING, Y unchanged, sfx=0, cd=0, ammo=5)")

        print("E2E ZERO-RISE CEILING: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
