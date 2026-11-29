"""E2E: verify game_commit_display's DMACTL write lands inside VBLANK (Option C).

Usage: .venv/Scripts/python.exe scripts/e2e_commit_vblank.py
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
COMMIT_POST_PC = 0x8E63
VCOUNT = 0xD40B
FRAME_CYC = 35468


def labels() -> dict[str, int]:
    out: dict[str, int] = {}
    for ln in (ROOT / "gen/main.lab").read_text().splitlines():
        p = ln.split()
        if len(p) == 3:
            out[p[2]] = int(p[1], 16)
    return out


def main() -> int:
    lab = labels()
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
        assert tok, "no token"
        time.sleep(0.5)
        with AltirraBridge.from_token_file(tok) as a:
            a.boot(str((ROOT / "funky_koval.xex").resolve()))
            a.frame(120)
            a.joy(0, "centre", fire=True)
            a.frame(10)
            a.joy(0, "centre", fire=False)
            a.frame(60)
            for _ in range(10):  # skip intro / reach game
                if a.peek(lab["CUR_ROOM_ID"], 1)[0] != 0:
                    break
                a.joy(0, "centre", fire=True)
                a.frame(5)
                a.joy(0, "centre", fire=False)
                a.frame(30)
            a.bp_set(COMMIT_POST_PC)
            hits: list[tuple[int, int, int, int]] = []
            energy0 = a.peek(lab["HERO_ENERGY"], 1)[0]
            rooms = set()
            a.joy(0, "left")
            for i in range(60):
                a.cycles(FRAME_CYC // 2)
                pc = int(a.regs()["PC"].lstrip("$"), 16)
                if pc == COMMIT_POST_PC:
                    vc = a.peek(VCOUNT, 1)[0]
                    room = a.peek(lab["CUR_ROOM_ID"], 1)[0]
                    hits.append((i, vc, room, a.peek(lab["HERO_ENERGY"], 1)[0]))
                    a.screenshot(str(ROOT / f"gen/e2e_commit_{len(hits)}.png"))
                rooms.add(a.peek(lab["CUR_ROOM_ID"], 1)[0])
            a.bp_clear_all()
            a.joy(0, "centre")
            print("energy0", energy0, "rooms seen", sorted(rooms))
            for h in hits:
                print("commit hit: step=%d VCOUNT=%d room=%d energy=%d" % h)
            ok = bool(hits) and all(h[1] >= 124 or h[1] <= 4 for h in hits) and all(h[3] == energy0 for h in hits)
            print("RESULT:", "PASS" if ok else "FAIL/INCONCLUSIVE")
            return 0 if ok else 1
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())


