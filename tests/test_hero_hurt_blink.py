"""Comprehensive py65 tests for hero damage red-blink visual feedback."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from py65.devices.mpu6502 import MPU
from py65.memory import ObservableMemory

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"
MADS_BIN = os.environ.get("MADS", "c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")

PORTA = 0xD300
TRIG0 = 0xD010
CONSOL = 0xD01F
P0PF = 0xD004
P1PF = 0xD005
HITCLR = 0xD01E
COLPM0 = 0xD012
COLPM1 = 0xD013
PCOLR0 = 0x02C0
PCOLR1 = 0x02C1
COLOR_WRITE_ADDRS = [PCOLR0, PCOLR1, COLPM0, COLPM1]

JOY_CENTRE = 0x0F
JOY_RIGHT = 0x07
PF_COL_PF3 = 0x08


def _parse_labels(lab_path: Path) -> dict[str, int]:
    labels: dict[str, int] = {}
    pat = re.compile(r"^[0-9a-fA-F]{2}\t([0-9a-fA-F]{4})\t([A-Za-z0-9_.\@?]+)")
    for line in lab_path.read_text(encoding="utf-8").splitlines():
        m = pat.match(line.strip())
        if m:
            labels[m.group(2).upper()] = int(m.group(1), 16)
    return labels


def _load_xex(xex_path: Path, mem: bytearray) -> None:
    data = xex_path.read_bytes()
    idx = 0
    n = len(data)
    while idx < n:
        if idx + 2 <= n and data[idx] == 0xFF and data[idx + 1] == 0xFF:
            idx += 2
            if idx == n:
                break
        start = data[idx] | (data[idx + 1] << 8)
        end = data[idx + 2] | (data[idx + 3] << 8)
        idx += 4
        length = end - start + 1
        mem[start : end + 1] = data[idx : idx + length]
        idx += length


def _run_subroutine(mpu: MPU, addr: int, max_steps: int = 300_000) -> int:
    mpu.sp = 0xFD
    mpu.stPushWord(0x0100 - 1)
    mpu.memory[0x0100] = 0x00
    mpu.pc = addr
    c0 = mpu.processorCycles
    steps = 0
    while mpu.pc != 0x0100 and steps < max_steps:
        mpu.step()
        steps += 1
    assert mpu.pc == 0x0100, f"Subroutine ${addr:04X} did not return within {max_steps} steps"
    return int(mpu.processorCycles - c0)


def _fresh_game_emu() -> tuple[MPU, ObservableMemory, dict[str, int], list[tuple[int, int]]]:
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    om = ObservableMemory(subject=raw_mem)
    mpu = MPU(memory=om)
    mpu.reset()

    om[PORTA] = JOY_CENTRE
    om[TRIG0] = 0x01
    om[CONSOL] = 0x07
    _run_subroutine(mpu, labels["INPUT_INIT"])
    om[labels["ZP_CURRENT_STATE"]] = labels["STATE_GAME"]
    _run_subroutine(mpu, labels["GAME_ENTER"])

    # Land hero on ground (START_Y=1 falls onto top floor)
    for _ in range(30):
        _run_subroutine(mpu, labels["GAME_UPDATE"])
        if om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
            break
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]

    color_writes: list[tuple[int, int]] = []
    om.subscribe_to_write(COLOR_WRITE_ADDRS, lambda addr, val: color_writes.append((addr, val)))

    def _on_hitclr(_addr: int, _val: int) -> None:
        raw_mem[P0PF] = 0
        raw_mem[P1PF] = 0

    om.subscribe_to_write([HITCLR], _on_hitclr)
    return mpu, om, labels, color_writes


def _step_game(
    mpu: MPU,
    om: ObservableMemory,
    labels: dict[str, int],
    *,
    joy: int = JOY_CENTRE,
    trig: int = 0x01,
    consol: int = 0x07,
    p0pf: int = 0,
    p1pf: int = 0,
) -> int:
    om[PORTA] = joy
    om[TRIG0] = trig
    om[CONSOL] = consol
    om[P0PF] = p0pf
    om[P1PF] = p1pf
    _run_subroutine(mpu, labels["INPUT_POLL"])
    return _run_subroutine(mpu, labels["GAME_UPDATE"])


def _colors(om: ObservableMemory) -> tuple[int, int, int, int]:
    return (om[PCOLR0], om[COLPM0], om[PCOLR1], om[COLPM1])


def test_sustained_damage_alternates_and_never_freezes_or_overwrites() -> None:
    """Sustained every-frame damage alternates red/normal with half-period and writes only on transitions."""
    mpu, om, lab, writes = _fresh_game_emu()
    blink = lab["HERO_HURT_BLINK_FRAMES"]
    c_norm = (lab["HERO_COLOR0"], lab["HERO_COLOR0"], lab["HERO_COLOR1"], lab["HERO_COLOR1"])
    c_hurt = (lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR1"], lab["HERO_HURT_COLOR1"])

    assert _colors(om) == c_norm
    writes.clear()

    # Keep energy high enough for 4 full blink cycles (8 * blink frames)
    om[lab["HERO_ENERGY"]] = 100
    saw_writes_per_frame: list[int] = []
    saw_colors: list[tuple[int, int, int, int]] = []

    total_frames = 4 * 2 * blink
    for f in range(total_frames):
        writes.clear()
        _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
        saw_writes_per_frame.append(len(writes))
        cur = _colors(om)
        saw_colors.append(cur)

        expected_red = (f % (2 * blink)) < blink
        assert cur == (c_hurt if expected_red else c_norm), f"Frame {f}: unexpected colour {cur}"

        # Register writes occur ONLY when colour transitions (f % blink == 0)
        if f % blink == 0:
            assert len(writes) == 4, f"Frame {f}: expected 4 colour writes on transition, got {writes}"
        else:
            assert len(writes) == 0, f"Frame {f}: unexpected colour writes {writes} on steady frame"

        # Top up energy without calling status_energy_dec so we can observe 4 full cycles
        if om[lab["HERO_ENERGY"]] <= 10:
            om[lab["HERO_ENERGY"]] = 100

    assert any(c == c_hurt for c in saw_colors)
    assert any(c == c_norm for c in saw_colors)
    assert any(w == 0 for w in saw_writes_per_frame)


def test_single_hit_tail_and_second_hit_extends_without_phase_reset() -> None:
    """Single hit blinks for tail then restores normal; second hit extends countdown without resetting phase."""
    mpu, om, lab, writes = _fresh_game_emu()
    blink = lab["HERO_HURT_BLINK_FRAMES"]
    tail = lab["HERO_HURT_TAIL_FRAMES"]
    c_norm = (lab["HERO_COLOR0"], lab["HERO_COLOR0"], lab["HERO_COLOR1"], lab["HERO_COLOR1"])
    c_hurt = (lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR1"], lab["HERO_HURT_COLOR1"])

    # Single hit on frame 0
    writes.clear()
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert _colors(om) == c_hurt
    assert len(writes) == 4

    # Remaining tail-2 frames stay active, then frame (tail-1) reaches 0 and restores normal
    for f in range(1, tail - 1):
        writes.clear()
        _step_game(mpu, om, lab, p0pf=0)
        expected_red = (f % (2 * blink)) < blink
        assert _colors(om) == (c_hurt if expected_red else c_norm), f"Single-hit frame {f}"

    # Final tail frame: timer 1 -> 0 -> ends on normal
    _step_game(mpu, om, lab, p0pf=0)
    assert _colors(om) == c_norm
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0

    # Idle frames after tail: zero writes
    writes.clear()
    for _ in range(5):
        _step_game(mpu, om, lab, p0pf=0)
    assert writes == []

    # Two hits close together: hit at f=0, second hit at f=2 (phase must NOT reset to 1)
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert _colors(om) == c_hurt
    _step_game(mpu, om, lab, p0pf=0)
    assert _colors(om) == c_hurt
    # Second hit on frame 2: extends countdown to tail, phase continues to 3 (still red, no reset)
    writes.clear()
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert om[lab["HERO_HURT_TIMER"]] == tail - 1
    assert om[lab["HERO_HURT_PHASE"]] == 3
    assert writes == []

    # At frame 4 (2 frames later), phase transitions to normal (blink + 1) despite second hit!
    _step_game(mpu, om, lab, p0pf=0)
    assert _colors(om) == c_hurt
    _step_game(mpu, om, lab, p0pf=0)
    assert _colors(om) == c_norm

    # Finish extended tail and verify it ends on normal
    for _ in range(tail):
        _step_game(mpu, om, lab, p0pf=0)
    assert _colors(om) == c_norm
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0


def test_no_effect_on_energy_add_zero_damage_zero_energy_grace_and_entry() -> None:
    """No hurt blink on game_enter, hazard_grace, damage==0, energy==0, or status_energy_add."""
    mpu, om, lab, writes = _fresh_game_emu()
    c_norm = (lab["HERO_COLOR0"], lab["HERO_COLOR0"], lab["HERO_COLOR1"], lab["HERO_COLOR1"])

    # 1. Game entry already checked by _fresh_game_emu: idle & normal
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0
    assert _colors(om) == c_norm

    # 2. hazard_grace frame with P0PF=PF_COL_PF3 must NOT deal damage or blink
    writes.clear()
    om[lab["HAZARD_GRACE"]] = 1
    e_before = om[lab["HERO_ENERGY"]]
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert om[lab["HERO_ENERGY"]] == e_before
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert _colors(om) == c_norm
    assert writes == []

    # 3. status_energy_add must NOT trigger hurt blink
    om[lab["HERO_ENERGY"]] = 50
    mpu.a = 10
    _run_subroutine(mpu, lab["STATUS_ENERGY_ADD"])
    assert om[lab["HERO_ENERGY"]] == 60
    assert om[lab["HERO_HURT_TIMER"]] == 0
    _step_game(mpu, om, lab)
    assert _colors(om) == c_norm
    assert writes == []

    # 4. status_energy_dec with A=0 must NOT trigger hurt blink
    mpu.a = 0
    _run_subroutine(mpu, lab["STATUS_ENERGY_DEC"])
    assert om[lab["HERO_ENERGY"]] == 60
    assert om[lab["HERO_HURT_TIMER"]] == 0
    _step_game(mpu, om, lab)
    assert _colors(om) == c_norm
    assert writes == []

    # 5. status_energy_dec when hero_energy is already 0 must NOT trigger hurt blink
    om[lab["HERO_ENERGY"]] = 0
    mpu.a = 5
    _run_subroutine(mpu, lab["STATUS_ENERGY_DEC"])
    assert om[lab["HERO_ENERGY"]] == 0
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert writes == []


def test_game_leave_paths_clear_state_and_restore_normal_colors() -> None:
    """Energy==0, START, SELECT, and fall-out all clear hurt state and restore HERO_COLOR0/1."""
    c_norm_vals = lambda lab: (lab["HERO_COLOR0"], lab["HERO_COLOR0"], lab["HERO_COLOR1"], lab["HERO_COLOR1"])

    # 1. Energy reaches 0 while red
    mpu, om, lab, _ = _fresh_game_emu()
    om[lab["HERO_ENERGY"]] = lab["HAZARD_DAMAGE"]
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert om[lab["ZP_NEXT_STATE"]] == lab["STATE_GAME_OVER_FAILURE"]
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0
    assert _colors(om) == c_norm_vals(lab)

    # 2. CONSOL START while red
    mpu, om, lab, _ = _fresh_game_emu()
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert _colors(om) != c_norm_vals(lab)
    _step_game(mpu, om, lab, consol=0x06)  # START pressed (bit 0 = 0)
    assert om[lab["ZP_NEXT_STATE"]] == lab["STATE_GAME_OVER_SUCCESS"]
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0
    assert _colors(om) == c_norm_vals(lab)

    # 3. CONSOL SELECT while red
    mpu, om, lab, _ = _fresh_game_emu()
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert _colors(om) != c_norm_vals(lab)
    _step_game(mpu, om, lab, consol=0x05)  # SELECT pressed (bit 1 = 0)
    assert om[lab["ZP_NEXT_STATE"]] == lab["STATE_GAME_OVER_FAILURE"]
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0
    assert _colors(om) == c_norm_vals(lab)

    # 4. Fall-out while red (place hero near bottom edge with falling velocity so next step crosses bottom)
    mpu, om, lab, _ = _fresh_game_emu()
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert _colors(om) != c_norm_vals(lab)
    om[lab["ZP_HERO_Y"]] = lab["PLAYFIELD_BOTTOM_PMG_Y"] - 2
    om[lab["ZP_HERO_STATE"]] = lab["HERO_STATE_FALLING"]
    for _ in range(5):
        _step_game(mpu, om, lab)
        if om[lab["ZP_NEXT_STATE"]] == lab["STATE_GAME_OVER_FAILURE"]:
            break
    assert om[lab["ZP_NEXT_STATE"]] == lab["STATE_GAME_OVER_FAILURE"]
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0
    assert _colors(om) == c_norm_vals(lab)


def test_pickup_frame_still_advances_hurt_tail() -> None:
    """On a pickup frame (hazard skipped), hero_hurt_update still runs and completes the tail."""
    mpu, om, lab, _ = _fresh_game_emu()
    c_norm = (lab["HERO_COLOR0"], lab["HERO_COLOR0"], lab["HERO_COLOR1"], lab["HERO_COLOR1"])
    c_hurt = (lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR1"], lab["HERO_HURT_COLOR1"])
    tail = lab["HERO_HURT_TAIL_FRAMES"]

    # Find a room with at least one pickable
    pick_room = None
    pick_idx = None
    for r in range(1, lab["ROOM_COUNT"] + 1):
        cnt = om[lab["ROOM_PICKUP_COUNT"] + r]
        if cnt > 0:
            pick_room = r
            pick_idx = om[lab["ROOM_PICKUP_START"] + r]
            break
    assert pick_room is not None and pick_idx is not None

    # Switch to pick_room and place hero on pick_idx (PICKUP_Y1 is already in PF scanlines)
    om[lab["CUR_ROOM_ID"]] = pick_room
    om[lab["ZP_HERO_X"]] = om[lab["PICKUP_X1"] + pick_idx]
    om[lab["ZP_HERO_Y"]] = om[lab["PICKUP_Y1"] + pick_idx] + lab["PLAYFIELD_TOP_PMG_Y"]
    om[lab["ZP_HERO_STATE"]] = lab["HERO_STATE_STANDING"]
    om[lab["HERO_ENERGY"]] = 50

    # First arm hurt via status_energy_dec, then step with pickup_took_flag triggered
    mpu.a = 2
    _run_subroutine(mpu, lab["STATUS_ENERGY_DEC"])
    assert om[lab["HERO_HURT_TIMER"]] == tail

    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert om[lab["PICKUP_TOOK_FLAG"]] == 1
    assert om[lab["HERO_HURT_TIMER"]] == tail - 1
    assert _colors(om) == c_hurt

    # Complete the tail and verify normal colours restored
    for _ in range(tail - 1):
        _step_game(mpu, om, lab, p0pf=0)
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert _colors(om) == c_norm


def test_hurt_blink_continues_across_room_transition() -> None:
    """Hurt blink advances on the room transition frame and continues cleanly without stuck colour."""
    mpu, om, lab, _ = _fresh_game_emu()
    c_norm = (lab["HERO_COLOR0"], lab["HERO_COLOR0"], lab["HERO_COLOR1"], lab["HERO_COLOR1"])
    c_hurt = (lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR0"], lab["HERO_HURT_COLOR1"], lab["HERO_HURT_COLOR1"])
    tail = lab["HERO_HURT_TAIL_FRAMES"]

    # Arm hurt on frame 0
    _step_game(mpu, om, lab, p0pf=PF_COL_PF3)
    assert _colors(om) == c_hurt
    start_room = om[lab["CUR_ROOM_ID"]]
    assert om[lab["ROOM_RIGHT"] + start_room] != 0

    # Trigger an accepted RIGHT room transition while hurt is active
    om[lab["ZP_HERO_X"]] = lab["HERO_MAX_X_CC"]
    om[lab["ZP_ROOM_CHANGE_REQ"]] = lab["ROOM_EDGE_RIGHT"]
    _step_game(mpu, om, lab, joy=JOY_RIGHT)
    assert om[lab["CUR_ROOM_ID"]] != start_room
    assert om[lab["HERO_HURT_TIMER"]] == tail - 2
    assert _colors(om) == c_hurt

    # Finish tail in new room -> must return to normal colours
    for _ in range(tail):
        _step_game(mpu, om, lab)
    assert om[lab["HERO_HURT_TIMER"]] == 0
    assert om[lab["HERO_HURT_PHASE"]] == 0
    assert _colors(om) == c_norm


def test_pmg_memory_and_hazard_damage_unaffected_while_red() -> None:
    """PMG_P0/PMG_P1 bytes and GTIA COLPF3 hazard cadence/damage are identical whether hurt or idle."""
    mpu1, om1, lab, _ = _fresh_game_emu()
    mpu2, om2, _, _ = _fresh_game_emu()

    p0 = lab["PMG_P0"]
    p1 = lab["PMG_P1"]

    # Step mpu1 idle, mpu2 taking hazard damage every frame
    for _ in range(6):
        e_before = om2[lab["HERO_ENERGY"]]
        _step_game(mpu1, om1, lab, p0pf=0)
        _step_game(mpu2, om2, lab, p0pf=PF_COL_PF3)
        assert om2[lab["HERO_ENERGY"]] == e_before - lab["HAZARD_DAMAGE"]

    assert bytes(om1[p0 : p0 + 256]) == bytes(om2[p0 : p0 + 256])
    assert bytes(om1[p1 : p1 + 256]) == bytes(om2[p1 : p1 + 256])


def test_hurt_constant_guards_reject_invalid_values(tmp_path: Path) -> None:
    """Assembly-time guards reject HERO_HURT_BLINK_FRAMES / HERO_HURT_TAIL_FRAMES out of bounds."""
    assert shutil.which(MADS_BIN) or Path(MADS_BIN).exists(), f"MADS not found: {MADS_BIN}"

    for bad_blink, bad_tail in [(0, 12), (128, 12), (4, 0), (4, 256)]:
        src = tmp_path / f"guard_{bad_blink}_{bad_tail}.asm"
        src.write_text(
            "\n".join(
                [
                    f"HERO_HURT_BLINK_FRAMES = {bad_blink}",
                    f"HERO_HURT_TAIL_FRAMES = {bad_tail}",
                    "    .if (HERO_HURT_BLINK_FRAMES < 1) || (HERO_HURT_BLINK_FRAMES > 255)",
                    "        .error 'HERO_HURT_BLINK_FRAMES must be in 1..255'",
                    "    .endif",
                    "    .if (HERO_HURT_BLINK_FRAMES * 2) > 255",
                    "        .error 'HERO_HURT_BLINK_FRAMES * 2 must fit in an unsigned 8-bit byte (<= 255)'",
                    "    .endif",
                    "    .if (HERO_HURT_TAIL_FRAMES < 1) || (HERO_HURT_TAIL_FRAMES > 255)",
                    "        .error 'HERO_HURT_TAIL_FRAMES must be in 1..255'",
                    "    .endif",
                    "    org $2000",
                    "    rts",
                ]
            ),
            encoding="utf-8",
        )
        res = subprocess.run([MADS_BIN, str(src), "-o:" + str(tmp_path / "out.xex")], capture_output=True, text=True)
        assert res.returncode != 0, f"Expected MADS error for blink={bad_blink}, tail={bad_tail}"
