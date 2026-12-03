"""E2E verification of hero jump cooldown (1 s / 50 PAL frames) in AltirraSDL --bridge.

Usage: .venv/Scripts/python.exe scripts/e2e_jump_cooldown.py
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


def _step_frame(a: AltirraBridge, bp_pc: int, energy_addr: int | None = None) -> None:
    """Advance exactly one game frame to SFX_UPDATE.@IDLE."""
    if energy_addr is not None:
        a.poke(energy_addr, 100)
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


def _setup_flat_floor(a: AltirraBridge, lab: dict[str, int], floor_row: int = 15, hero_x: int = 16) -> int:
    """Install an unobstructed full-width flat floor and place hero standing on it."""
    bmap = lab["ROOM_BLOCK_MAP"]
    lmap = lab["ROOM_LADDER_MAP"]
    _poke_bytes(a, bmap, bytes(120))
    _poke_bytes(a, lmap, bytes(120))
    for c in range(40):
        idx = floor_row * 5 + (c >> 3)
        cur = a.peek(bmap + idx, 1)[0]
        a.poke(bmap + idx, cur | (0x80 >> (c & 7)))
    floor_y = lab["PLAYFIELD_TOP_PMG_Y"] + floor_row * 8 - 24
    a.poke(lab["ZP_HERO_X"], hero_x)
    a.poke(lab["ZP_HERO_Y"], floor_y)
    a.poke(lab["ZP_HERO_STATE"], lab["HERO_STATE_STANDING"])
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
    assert cd_frames == 50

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

            # 1. Hold UP+RIGHT on flat ground: verify >= 50 grounded frames with walking between jumps
            floor_y = _setup_flat_floor(a, lab, floor_row=15, hero_x=12)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)

            a.joy(0, "upright")
            y_samples: list[int] = []
            x_samples: list[int] = []
            # Run enough frames for 2 full jumps + full 50-frame cooldown between them
            for _ in range(110):
                _step_frame(a, bp_pc, lab["HERO_ENERGY"])
                y_samples.append(a.peek(lab["ZP_HERO_Y"], 1)[0])
                x_samples.append(a.peek(lab["ZP_HERO_X"], 1)[0])
            a.joy(0, "centre")
            _step_frame(a, bp_pc)

            # Identify jump liftoff frames (transition from grounded or start to y < floor_y)
            assert y_samples[0] < floor_y, f"UP+RIGHT did not jump on frame 0: y={y_samples[0]}"
            land1 = next(i for i in range(1, len(y_samples)) if y_samples[i] == floor_y)
            jump2 = next(i for i in range(land1 + 1, len(y_samples)) if y_samples[i] < floor_y)
            grounded_gap_r = jump2 - land1
            assert grounded_gap_r >= cd_frames, f"UP+RIGHT grounded gap {grounded_gap_r} < {cd_frames}"
            assert grounded_gap_r == cd_frames, f"UP+RIGHT expected exact {cd_frames} grounded frames, got {grounded_gap_r}"
            assert x_samples[jump2 - 1] > x_samples[land1], "Hero did not walk right during UP+RIGHT cooldown"
            print(f"  [PASS] UP+RIGHT: land1={land1}, jump2={jump2}, grounded_gap={grounded_gap_r}, dx={x_samples[jump2 - 1] - x_samples[land1]}")

            # 2. Hold UP+LEFT on flat ground: verify >= 50 grounded frames with walking left between jumps
            floor_y = _setup_flat_floor(a, lab, floor_row=15, hero_x=140)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)

            a.joy(0, "upleft")
            y_samples_l: list[int] = []
            x_samples_l: list[int] = []
            for _ in range(110):
                _step_frame(a, bp_pc, lab["HERO_ENERGY"])
                y_samples_l.append(a.peek(lab["ZP_HERO_Y"], 1)[0])
                x_samples_l.append(a.peek(lab["ZP_HERO_X"], 1)[0])
            a.joy(0, "centre")
            _step_frame(a, bp_pc)

            assert y_samples_l[0] < floor_y, f"UP+LEFT did not jump on frame 0: y={y_samples_l[0]}"
            land1_l = next(i for i in range(1, len(y_samples_l)) if y_samples_l[i] == floor_y)
            jump2_l = next(i for i in range(land1_l + 1, len(y_samples_l)) if y_samples_l[i] < floor_y)
            grounded_gap_l = jump2_l - land1_l
            assert grounded_gap_l >= cd_frames, f"UP+LEFT grounded gap {grounded_gap_l} < {cd_frames}"
            assert grounded_gap_l == cd_frames, f"UP+LEFT expected exact {cd_frames} grounded frames, got {grounded_gap_l}"
            assert x_samples_l[jump2_l - 1] < x_samples_l[land1_l], "Hero did not walk left during UP+LEFT cooldown"
            print(f"  [PASS] UP+LEFT:  land1={land1_l}, jump2={jump2_l}, grounded_gap={grounded_gap_l}, dx={x_samples_l[jump2_l - 1] - x_samples_l[land1_l]}")

            # 3. Fresh UP presses during and after cooldown
            floor_y = _setup_flat_floor(a, lab, floor_row=15, hero_x=64)
            a.joy(0, "centre")
            _step_frame(a, bp_pc)
            # First vertical jump
            a.joy(0, "up")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            a.joy(0, "centre")
            for _ in range(40):
                _step_frame(a, bp_pc)
                if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
                    break
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames - 1

            # Fresh UP press during cooldown -> blocked (stays STANDING, y == floor_y, SFX_JUMP_IDX == 0)
            a.poke(lab["SFX_JUMP_IDX"], 0)
            a.joy(0, "up")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] == floor_y
            assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0

            # Release UP and wait out remaining cooldown
            a.joy(0, "centre")
            while a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] > 0:
                _step_frame(a, bp_pc)

            # Fresh UP after cooldown -> jumps immediately
            a.joy(0, "up")
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            assert a.peek(lab["ZP_HERO_Y"], 1)[0] < floor_y
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames
            a.joy(0, "centre")
            print("  [PASS] Fresh UP: blocked during cooldown, jumps immediately after")

            # 4. FIRE on a ladder during and after cooldown
            floor_y = _setup_flat_floor(a, lab, floor_row=15, hero_x=64)
            lmap = lab["ROOM_LADDER_MAP"]
            col = 64 >> 2
            for r in range(10, 15):
                for c in (col, col + 1):
                    idx = r * 5 + (c >> 3)
                    cur = a.peek(lmap + idx, 1)[0]
                    a.poke(lmap + idx, cur | (0x80 >> (c & 7)))
            a.poke(lab["HERO_AMMO_LO"], 5)
            a.poke(lab["HERO_AMMO_HI"], 0)
            a.joy(0, "centre", fire=False)
            _step_frame(a, bp_pc)

            # Grab ladder (not a jump), climb 4 frames, then arm cooldown
            a.joy(0, "up", fire=False)
            for _ in range(5):
                _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_ON_LADDER"]

            # FIRE jump from ladder -> arms cooldown
            a.joy(0, "centre", fire=True)
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames

            # Grab ladder mid-jump with pure UP
            a.joy(0, "up", fire=False)
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_ON_LADDER"]
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames - 1

            # FIRE on ladder during cooldown -> blocked, no shot, no jump, stays ON_LADDER
            a.poke(lab["SFX_JUMP_IDX"], 0)
            a.poke(lab["SFX_SHOT_IDX"], 0)
            a.joy(0, "centre", fire=True)
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_ON_LADDER"]
            assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0
            assert a.peek(lab["SFX_SHOT_IDX"], 1)[0] == 0
            assert a.peek(lab["HERO_AMMO_LO"], 1)[0] == 5

            # Release FIRE and wait out cooldown on ladder
            a.joy(0, "centre", fire=False)
            while a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] > 0:
                _step_frame(a, bp_pc)
                assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_ON_LADDER"]

            # FIRE on ladder after cooldown -> jumps immediately
            a.joy(0, "centre", fire=True)
            _step_frame(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == cd_frames
            assert a.peek(lab["HERO_AMMO_LO"], 1)[0] == 5
            a.joy(0, "centre", fire=False)
            print("  [PASS] Ladder FIRE: blocked during cooldown (no shot), jumps after")

        print("E2E JUMP COOLDOWN: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
