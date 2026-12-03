"""E2E verification of CH1 jump SFX in AltirraSDL --bridge.

Usage: .venv/Scripts/python.exe scripts/e2e_jump_sfx.py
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


def _ch_regs(pokey_state: dict, ch: int) -> tuple[int, int]:
    """Return (AUDF<ch>, AUDC<ch>) from AltirraBridge.pokey()."""
    if "channels" in pokey_state and isinstance(pokey_state["channels"], list):
        c = pokey_state["channels"][ch - 1]
        return _as_int(c.get("audf", c.get("AUDF", 0))), _as_int(c.get("audc", c.get("AUDC", 0)))
    for fk, ck in ((f"audf{ch}", f"audc{ch}"), (f"AUDF{ch}", f"AUDC{ch}")):
        if fk in pokey_state and ck in pokey_state:
            return _as_int(pokey_state[fk]), _as_int(pokey_state[ck])
    raise KeyError(f"Unexpected pokey() keys: {list(pokey_state.keys())}")


def _poke_bytes(a: AltirraBridge, addr: int, data: bytes) -> None:
    for i, b in enumerate(data):
        a.poke(addr + i, b)


def _step_to_sfx_idle(a: AltirraBridge, bp_pc: int) -> dict:
    """Advance exactly one game frame to SFX_UPDATE.@IDLE and return pokey()."""
    a.cycles(FRAME_CYC * 2)
    pc = _as_int(a.regs()["PC"])
    assert pc == bp_pc, f"Expected PC=${bp_pc:04X} at SFX_UPDATE.@IDLE, got ${pc:04X}"
    return a.pokey()


def _enter_game(a: AltirraBridge, lab: dict[str, int]) -> None:
    a.boot(str((ROOT / "funky_koval.xex").resolve()))
    a.frame(120)
    # Skip title -> intro -> game
    for _ in range(15):
        if a.peek(lab["CUR_ROOM_ID"], 1)[0] != 0 and a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
            break
        a.joy(0, "centre", fire=True)
        a.frame(5)
        a.joy(0, "centre", fire=False)
        a.frame(30)
    assert a.peek(lab["CUR_ROOM_ID"], 1)[0] != 0, "Failed to enter STATE_GAME"
    assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"], "Hero did not land"


def _verify_jump_envelope(
    a: AltirraBridge,
    lab: dict[str, int],
    bp_pc: int,
    exp_freq: list[int],
    exp_ctl: list[int],
    direction: str,
    fire: bool = False,
    label: str = "jump",
) -> None:
    a.joy(0, direction, fire=fire)
    pk = _step_to_sfx_idle(a, bp_pc)
    assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"], f"{label}: did not enter JUMPING"
    f0, c0 = _ch_regs(pk, 1)
    assert (f0, c0) == (exp_freq[0], exp_ctl[0]), f"{label} step 0: got {(f0, c0)}, expected {(exp_freq[0], exp_ctl[0])}"

    a.joy(0, "centre", fire=False)
    for step in range(1, len(exp_freq)):
        pk = _step_to_sfx_idle(a, bp_pc)
        f_i, c_i = _ch_regs(pk, 1)
        assert (f_i, c_i) == (
            exp_freq[step],
            exp_ctl[step],
        ), f"{label} step {step}: got {(f_i, c_i)}, expected {(exp_freq[step], exp_ctl[step])}"

    assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0, f"{label}: sfx_jump_idx not idle"
    assert _ch_regs(pk, 1)[1] == 0, f"{label}: AUDC1 not 0 at end"

    # Wait for landing and verify CH1 stays silent during fall & landing
    for _ in range(30):
        pk = _step_to_sfx_idle(a, bp_pc)
        assert _ch_regs(pk, 1)[1] == 0, f"{label}: CH1 active during fall/landing/idle"
        if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
            break
    assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"], f"{label}: did not land"
    # Wait out jump cooldown so subsequent jump-SFX checks in this script can launch cleanly
    for _ in range(lab["HERO_JUMP_COOLDOWN_FRAMES"] + 2):
        if a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == 0:
            break
        pk = _step_to_sfx_idle(a, bp_pc)
        assert _ch_regs(pk, 1)[1] == 0, f"{label}: CH1 active during jump cooldown"
    assert a.peek(lab["HERO_JUMP_COOLDOWN"], 1)[0] == 0, f"{label}: jump cooldown did not expire"


def main() -> int:
    lab = _parse_labels()
    bp_pc = lab["SFX_UPDATE.@IDLE"]
    j_len = lab["SFX_JUMP_LEN"]
    s_len = lab["SFX_SHOT_LEN"]
    p_len = lab["SFX_PICKUP_LEN"]
    st_len = lab["SFX_STEP_LEN"]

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
            exp_j_freq = list(a.peek(lab["SFX_JUMP_FREQ"], j_len))
            exp_j_ctl = list(a.peek(lab["SFX_JUMP_CTL"], j_len))
            exp_s_freq = list(a.peek(lab["SFX_SHOT_FREQ"], s_len))
            exp_s_ctl = list(a.peek(lab["SFX_SHOT_CTL"], s_len))
            exp_p_freq = list(a.peek(lab["SFX_PICKUP_FREQ"], p_len))
            exp_p_ctl = list(a.peek(lab["SFX_PICKUP_CTL"], p_len))
            exp_st_freq = list(a.peek(lab["SFX_STEP_FREQ"], st_len))
            exp_st_ctl = list(a.peek(lab["SFX_STEP_CTL"], st_len))

            a.bp_set(bp_pc)
            # Align to first SFX_UPDATE.@IDLE
            _step_to_sfx_idle(a, bp_pc)

            # 1. Silent states: idle, walking, squatting
            for direction, frames, name in [("centre", 5, "idle"), ("right", 8, "walk"), ("down", 5, "squat")]:
                a.joy(0, direction)
                for _ in range(frames):
                    pk = _step_to_sfx_idle(a, bp_pc)
                    assert _ch_regs(pk, 1)[1] == 0, f"CH1 active during {name}"
                    assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0
            a.joy(0, "centre")
            _step_to_sfx_idle(a, bp_pc)

            # 2. Walking jump right, walking jump left, standing vertical jump
            _verify_jump_envelope(a, lab, bp_pc, exp_j_freq, exp_j_ctl, "upright", label="walk_jump_right")
            _verify_jump_envelope(a, lab, bp_pc, exp_j_freq, exp_j_ctl, "upleft", label="walk_jump_left")
            _verify_jump_envelope(a, lab, bp_pc, exp_j_freq, exp_j_ctl, "up", label="vertical_jump")

            # 3. Falling off a ledge (clear floor beneath hero in RAM) -> silent CH1
            bmap_addr = lab["ROOM_BLOCK_MAP"]
            saved_bmap = bytes(a.peek(bmap_addr, 120))
            _poke_bytes(a, bmap_addr, bytes(120))
            cur_row = (a.peek(lab["ZP_HERO_Y"], 1)[0] - lab["HERO_TOP_TO_PF_BOTTOM"]) >> 3
            fall_floor = min(20, cur_row + 3)
            for c in range(40):
                idx = fall_floor * 5 + (c >> 3)
                cur = a.peek(bmap_addr + idx, 1)[0]
                a.poke(bmap_addr + idx, cur | (0x80 >> (c & 7)))
            for _ in range(30):
                pk = _step_to_sfx_idle(a, bp_pc)
                assert _ch_regs(pk, 1)[1] == 0, "CH1 active during ledge fall/landing"
                if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
                    break
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            a.poke(lab["HERO_ENERGY"], 100)

            # 4. FIRE jump from a ladder (keep X away from room edges)
            a.poke(lab["ZP_HERO_X"], 76)
            hx = 76
            hy = a.peek(lab["ZP_HERO_Y"], 1)[0]
            col = hx >> 2
            row = (hy - lab["HERO_TOP_TO_PF_BOTTOM"]) >> 3
            lmap_addr = lab["ROOM_LADDER_MAP"]
            saved_lmap = bytes(a.peek(lmap_addr, 120))
            for r in range(max(0, row - 3), row + 1):
                idx = r * 5 + (col >> 3)
                cur = a.peek(lmap_addr + idx, 1)[0]
                a.poke(lmap_addr + idx, cur | (0x80 >> (col & 7)))
            a.joy(0, "up")
            _step_to_sfx_idle(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_ON_LADDER"]
            a.joy(0, "centre", fire=False)
            _step_to_sfx_idle(a, bp_pc)
            _verify_jump_envelope(a, lab, bp_pc, exp_j_freq, exp_j_ctl, "centre", fire=True, label="ladder_fire_jump")

            # Restore ladder map (keep fall_floor in bmap so hero stays grounded for step 5)
            _poke_bytes(a, lmap_addr, saved_lmap)

            # 5. Simultaneous 4 channels: jump (CH1) + step (CH2) + pickup (CH3) + shot (CH4)
            a.poke(lab["SFX_SHOT_IDX"], 1)
            a.poke(lab["SFX_PICKUP_IDX"], 1)
            a.poke(lab["SFX_STEP_IDX"], 1)
            a.joy(0, "up")
            pk = _step_to_sfx_idle(a, bp_pc)
            a.joy(0, "centre")
            assert _ch_regs(pk, 4) == (exp_s_freq[0], exp_s_ctl[0])
            assert _ch_regs(pk, 3) == (exp_p_freq[0], exp_p_ctl[0])
            assert _ch_regs(pk, 2) == (exp_st_freq[0], exp_st_ctl[0])
            assert _ch_regs(pk, 1) == (exp_j_freq[0], exp_j_ctl[0])
            for _ in range(max(s_len, p_len, st_len, j_len)):
                _step_to_sfx_idle(a, bp_pc)
            _poke_bytes(a, bmap_addr, saved_bmap)

            # 6. Silence after every exit path (START, SELECT, energy0, fell_out)
            for exit_kind in ("start", "select", "energy0", "fell_out"):
                a.bp_clear_all()
                _enter_game(a, lab)
                a.bp_set(bp_pc)
                _step_to_sfx_idle(a, bp_pc)
                # Launch a jump so CH1 is active
                a.joy(0, "up")
                pk = _step_to_sfx_idle(a, bp_pc)
                assert _ch_regs(pk, 1)[1] != 0
                a.joy(0, "centre")
                a.bp_clear_all()

                if exit_kind == "start":
                    a.consol(start=True)
                    a.frame(4)
                    a.consol()
                elif exit_kind == "select":
                    a.consol(select=True)
                    a.frame(4)
                    a.consol()
                elif exit_kind == "energy0":
                    a.poke(lab["HERO_ENERGY"], 0)
                    a.frame(4)
                else:
                    a.poke(lab["ZP_HERO_FELL_OUT"], 1)
                    a.frame(4)

                pk_after = a.pokey()
                assert _ch_regs(pk_after, 1)[1] == 0, f"exit {exit_kind}: AUDC1 not 0"
                assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] == 0, f"exit {exit_kind}: sfx_jump_idx not 0"

        print("E2E JUMP SFX: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
