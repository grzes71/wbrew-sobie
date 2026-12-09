"""E2E verification of vertical jump headroom gating in AltirraSDL --bridge.

Verifies:
  1. Ceiling with 3 free rows above head (48-scanline floor-to-ceiling corridor):
     fresh UP launches vertical jump, bumps head flush under ceiling (24 scanlines),
     and lands cleanly without damage.
  2. Ceiling too low (2 free rows and 0 free rows): fresh UP has no effect
     (state STANDING, Y unchanged, SFX_JUMP_IDX == 0, HERO_JUMP_COOLDOWN == 0).
  3. UP+RIGHT under the low ceiling (2 free rows) still jumps normally (diagonal untouched).

Usage: .venv/Scripts/python.exe scripts/e2e_vjump_headroom.py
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


def _setup_floor_and_ceiling(
    a: AltirraBridge, lab: dict[str, int], floor_row: int, ceil_row: int | None, hero_x: int = 48
) -> int:
    bmap = lab["ROOM_BLOCK_MAP"]
    lmap = lab["ROOM_LADDER_MAP"]
    _poke_bytes(a, bmap, bytes(120))
    _poke_bytes(a, lmap, bytes(120))
    rows = [floor_row] + ([ceil_row] if ceil_row is not None else [])
    for r in rows:
        for c in range(40):
            idx = r * 5 + (c >> 3)
            cur = a.peek(bmap + idx, 1)[0]
            a.poke(bmap + idx, cur | (0x80 >> (c & 7)))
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
    return floor_y


def main() -> int:
    lab = _parse_labels()
    bp_pc = lab["SFX_UPDATE.@IDLE"]
    cd_frames = lab["HERO_JUMP_COOLDOWN_FRAMES"]
    headroom_rows = lab["HERO_VJUMP_HEADROOM_ROWS"]
    assert headroom_rows == lab["HERO_JUMP_HEIGHT"] // 8 == 3

    floor_row = 18
    head_row = floor_row - 3  # 15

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

            # (a) Ceiling at 3 free rows above head (row 11, 48-scanline corridor) -> fresh UP allowed (ceiling bump)
            ceil_3 = head_row - 1 - headroom_rows  # 11
            floor_y = _setup_floor_and_ceiling(a, lab, floor_row=floor_row, ceil_row=ceil_3)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            a.joy(0, "up")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] < floor_y
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames
            assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] > 0
            a.joy(0, "centre")
            min_y = a.peek(lab["ZP_HERO_Y"], 1)[0]
            for _ in range(60):
                _step_frame(a, bp_pc)
                min_y = min(min_y, a.peek(lab["ZP_HERO_Y"], 1)[0])
                if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
                    break
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] == floor_y
            assert min_y == floor_y - headroom_rows * 8
            print(f"  [PASS] Ceiling at 3 free rows (row {ceil_3}): fresh UP jumped & bumped flush at {headroom_rows * 8} scanlines")

            # (b) Ceiling too low: 2 free rows (row 12) and 0 free rows (row 14) -> fresh UP has NO effect
            for free_rows in (2, 0):
                ceil_row = head_row - 1 - free_rows
                floor_y = _setup_floor_and_ceiling(a, lab, floor_row=floor_row, ceil_row=ceil_row)
                a.joy(0, "centre")
                _step_frame(a, bp_pc)
                a.poke(lab["SFX_JUMP_IDX"], 0)
                a.joy(0, "up")
                _step_frame(a, bp_pc)
                assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
                assert a.peek(lab["ZP_HERO_Y"], 1)[0] == floor_y
                assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0
                assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == 0
                a.joy(0, "centre")
                _step_frame(a, bp_pc)
                print(f"  [PASS] Ceiling at {free_rows} free rows (row {ceil_row}): fresh UP denied (state=STANDING, sfx=0, cd=0)")

            # (c) UP+RIGHT under the low ceiling (row 12, 2 free rows) STILL jumps
            floor_y = _setup_floor_and_ceiling(a, lab, floor_row=floor_row, ceil_row=head_row - 1 - 2)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            a.joy(0, "upright")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] < floor_y
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames
            a.joy(0, "centre")
            print("  [PASS] UP+RIGHT under low ceiling (row 12): diagonal jump still launches")

        print("E2E VJUMP HEADROOM: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
