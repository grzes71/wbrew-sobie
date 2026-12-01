"""E2E verification of ammo-gated shooting in AltirraSDL --bridge.

Usage: .venv/Scripts/python.exe scripts/e2e_shoot_ammo.py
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
OUT_DIR = ROOT / "gen" / "e2e_shoot_ammo"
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
    if "channels" in pokey_state and isinstance(pokey_state["channels"], list):
        c = pokey_state["channels"][ch - 1]
        return _as_int(c.get("audf", c.get("AUDF", 0))), _as_int(c.get("audc", c.get("AUDC", 0)))
    for fk, ck in ((f"audf{ch}", f"audc{ch}"), (f"AUDF{ch}", f"AUDC{ch}")):
        if fk in pokey_state and ck in pokey_state:
            return _as_int(pokey_state[fk]), _as_int(pokey_state[ck])
    raise KeyError(f"Unexpected pokey() keys: {list(pokey_state.keys())}")


def _step_to_sfx_idle(a: AltirraBridge, bp_pc: int, mult: int = 2) -> dict:
    a.cycles(FRAME_CYC * mult)
    pc = _as_int(a.regs()["PC"])
    if pc != bp_pc:
        lab = _parse_labels()
        st = a.peek(lab["ZP_CURRENT_STATE"], 1)[0]
        en = a.peek(lab["HERO_ENERGY"], 1)[0]
        rm = a.peek(lab["CUR_ROOM_ID"], 1)[0]
        hst = a.peek(lab["ZP_HERO_STATE"], 1)[0]
        raise AssertionError(f"Expected PC=${bp_pc:04X}, got ${pc:04X} (state={st}, energy={en}, room={rm}, hstate={hst})")
    return a.pokey()


def _read_ammo(a: AltirraBridge, lab: dict[str, int]) -> int:
    lo = a.peek(lab["HERO_AMMO_LO"], 1)[0]
    hi = a.peek(lab["HERO_AMMO_HI"], 1)[0]
    return lo | (hi << 8)


def _read_ammo_digits(a: AltirraBridge, lab: dict[str, int]) -> str:
    d0 = lab["STATUS_CH_DIGIT0"]
    raw = a.peek(lab["STATUS_LINE_VRAM"] + lab["STATUS_AMMO_DIGITS_COL"], 3)
    return "".join(str(b - d0) for b in raw)


def _save_status_shot(a: AltirraBridge, name: str) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    img = a.screenshot()
    if hasattr(img, "save"):
        img.save(OUT_DIR / f"{name}.png")
    elif isinstance(img, (bytes, bytearray)):
        (OUT_DIR / f"{name}.png").write_bytes(img)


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
            _step_to_sfx_idle(a, bp_pc)

            # 1. Fresh game starts with ammo == 0 ("000")
            assert _read_ammo(a, lab) == 0
            assert _read_ammo_digits(a, lab) == "000"

            # 2. Press FIRE while standing with 0 ammo -> inert, silent, status "000"
            a.joy(0, "centre", fire=True)
            pk = _step_to_sfx_idle(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["SFX_SHOT_IDX"], 1)[0] == 0
            assert _ch_regs(pk, 4)[1] == 0
            assert _read_ammo(a, lab) == 0
            assert _read_ammo_digits(a, lab) == "000"
            a.joy(0, "centre", fire=False)
            _save_status_shot(a, "01_start_000_fire_inert")

            # 3. Walk right and press FIRE with 0 ammo -> keeps walking, no shot
            x0 = a.peek(lab["ZP_HERO_X"], 1)[0]
            a.joy(0, "right", fire=True)
            for _ in range(4):
                pk = _step_to_sfx_idle(a, bp_pc)
                assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
                assert a.peek(lab["SFX_SHOT_IDX"], 1)[0] == 0
                assert _ch_regs(pk, 4)[1] == 0
            x1 = a.peek(lab["ZP_HERO_X"], 1)[0]
            assert x1 > x0, f"Expected walk to advance X with 0 ammo + FIRE: {x0} -> {x1}"
            a.joy(0, "centre", fire=False)
            _step_to_sfx_idle(a, bp_pc)

            # 4. FIRE on a ladder still jumps with 0 ammo
            col = a.peek(lab["ZP_HERO_X"], 1)[0] >> 2
            row = (a.peek(lab["ZP_HERO_Y"], 1)[0] - lab["HERO_TOP_TO_PF_BOTTOM"]) >> 3
            lmap = lab["ROOM_LADDER_MAP"]
            for r in range(max(0, row - 2), row + 1):
                cur_b = a.peek(lmap + r * 5 + (col >> 3), 1)[0]
                a.poke(lmap + r * 5 + (col >> 3), cur_b | (0x80 >> (col & 7)))
            a.joy(0, "centre", fire=True)
            pk = _step_to_sfx_idle(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_JUMPING"]
            assert a.peek(lab["SFX_JUMP_IDX"], 1)[0] != 0
            assert a.peek(lab["SFX_SHOT_IDX"], 1)[0] == 0
            assert _ch_regs(pk, 1)[1] != 0
            assert _ch_regs(pk, 4)[1] == 0
            a.joy(0, "centre", fire=False)
            for _ in range(35):
                _step_to_sfx_idle(a, bp_pc)
                if a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]:
                    break
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]

            # 5. Navigate to K4 (room 4) via left-edge transitions (K1=1 -> K2=2 -> K4=4) and collect K4 gun (+3)
            while a.peek(lab["CUR_ROOM_ID"], 1)[0] != 4:
                bmap = lab["ROOM_BLOCK_MAP"]
                a.poke(bmap + 6 * 5 + 0, a.peek(bmap + 6 * 5 + 0, 1)[0] | 0xE0)
                a.poke(lab["ZP_HERO_X"], 0)
                a.poke(lab["ZP_HERO_Y"], lab["PLAYFIELD_TOP_PMG_Y"] + 6 * 8 - lab["HERO_SPRITE_HEIGHT"])
                a.poke(lab["ZP_HERO_STATE"], lab["HERO_STATE_STANDING"])
                a.bp_clear_all()
                a.joy(0, "left", fire=False)
                a.frame(6)
                a.joy(0, "centre", fire=False)
                a.bp_set(bp_pc)
                _step_to_sfx_idle(a, bp_pc)
            assert a.peek(lab["CUR_ROOM_ID"], 1)[0] == 4, "Failed transition to room 4 (K4)"

            # Position on K4 upper floor (y=6) just left of gun at (34, 5) and walk right to collect it
            a.poke(lab["ZP_HERO_X"], 31 * 4)
            a.poke(lab["ZP_HERO_Y"], lab["PLAYFIELD_TOP_PMG_Y"] + 6 * 8 - lab["HERO_SPRITE_HEIGHT"])
            a.poke(lab["ZP_HERO_STATE"], lab["HERO_STATE_STANDING"])
            a.joy(0, "right", fire=False)
            for _ in range(20):
                _step_to_sfx_idle(a, bp_pc)
                if _read_ammo(a, lab) == 3:
                    break
            assert _read_ammo(a, lab) == 3, f"Expected ammo=3 after K4 gun pickup, got {_read_ammo(a, lab)}"
            assert _read_ammo_digits(a, lab) == "003"
            a.joy(0, "centre", fire=False)
            _step_to_sfx_idle(a, bp_pc)
            _save_status_shot(a, "02_k4_gun_003")

            # 6. Fire 3 shots: 003 -> 002 -> 001 -> 000
            for shot_num, expected_ammo in enumerate((2, 1, 0), start=1):
                a.joy(0, "centre", fire=True)
                pk = _step_to_sfx_idle(a, bp_pc)
                assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_SHOOTING"]
                assert a.peek(lab["SFX_SHOT_IDX"], 1)[0] != 0
                assert _ch_regs(pk, 4)[1] != 0
                assert _read_ammo(a, lab) == expected_ammo
                assert _read_ammo_digits(a, lab) == f"{expected_ammo:03d}"
                _save_status_shot(a, f"03_shot_{shot_num}_{expected_ammo:03d}")
                a.joy(0, "centre", fire=False)
                for _ in range(30):
                    _step_to_sfx_idle(a, bp_pc)
                    if (
                        a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
                        and a.peek(lab["SFX_SHOT_IDX"], 1)[0] == 0
                    ):
                        break
                assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
                assert a.peek(lab["SFX_SHOT_IDX"], 1)[0] == 0

            # 7. Fire again at 000 -> inert and silent
            a.joy(0, "centre", fire=True)
            pk = _step_to_sfx_idle(a, bp_pc)
            assert a.peek(lab["ZP_HERO_STATE"], 1)[0] == lab["HERO_STATE_STANDING"]
            assert a.peek(lab["SFX_SHOT_IDX"], 1)[0] == 0
            assert _ch_regs(pk, 4)[1] == 0
            assert _read_ammo(a, lab) == 0
            assert _read_ammo_digits(a, lab) == "000"
            a.joy(0, "centre", fire=False)
            _save_status_shot(a, "04_empty_000_inert")

        print("E2E SHOOT AMMO: ALL CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
