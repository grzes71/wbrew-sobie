"""Comprehensive py65 tests for POKEY CH4 gunshot SFX (engine/sfx.asm)."""

from __future__ import annotations

import re
from pathlib import Path

from py65.devices.mpu6502 import MPU
from py65.memory import ObservableMemory

ROOT_DIR = Path(__file__).resolve().parent.parent
XEX_PATH = ROOT_DIR / "funky_koval.xex"
LAB_PATH = ROOT_DIR / "gen" / "main.lab"

PORTA = 0xD300
TRIG0 = 0xD010
CONSOL = 0xD01F

AUDF1, AUDC1 = 0xD200, 0xD201
AUDF2, AUDC2 = 0xD202, 0xD203
AUDF3, AUDC3 = 0xD204, 0xD205
AUDF4, AUDC4 = 0xD206, 0xD207
AUDCTL = 0xD208
SKCTL = 0xD20F
POKEY_WRITE_ADDRS = [AUDF1, AUDC1, AUDF2, AUDC2, AUDF3, AUDC3, AUDF4, AUDC4, AUDCTL]

JOY_CENTRE = 0x0F
JOY_UP = 0x0E
JOY_DOWN = 0x0D
JOY_LEFT = 0x0B
JOY_RIGHT = 0x07
JOY_UP_RIGHT = 0x06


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

    pokey_writes: list[tuple[int, int]] = []
    om.subscribe_to_write(POKEY_WRITE_ADDRS, lambda addr, val: pokey_writes.append((addr, val)))
    return mpu, om, labels, pokey_writes


def _step_game(
    mpu: MPU, om: ObservableMemory, labels: dict[str, int], *, joy: int = JOY_CENTRE, trig: int = 0x01, consol: int = 0x07
) -> int:
    om[PORTA] = joy
    om[TRIG0] = trig
    om[CONSOL] = consol
    _run_subroutine(mpu, labels["INPUT_POLL"])
    return _run_subroutine(mpu, labels["GAME_UPDATE"])


def test_sfx_shot_tables_invariants() -> None:
    """Verify assembled envelope table lengths, volume bounds (<=15), and final volume == 0."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)

    length = labels["SFX_SHOT_LEN"]
    assert 1 <= length <= 255
    assert labels["SFX_SHOT_CTL_LEN"] == length
    ctl_addr = labels["SFX_SHOT_CTL"]
    ctl_bytes = list(raw_mem[ctl_addr : ctl_addr + length])
    assert all((b & 0x0F) <= 15 for b in ctl_bytes)
    assert (ctl_bytes[-1] & 0x0F) == 0
    assert ctl_bytes[-1] == 0


def test_sfx_shot_standing_both_facings_and_walking_envelope() -> None:
    """Valid shots write exact CH4 envelope once per frame, zero other channels/AUDCTL, and go idle."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    shot_len = labels["SFX_SHOT_LEN"]
    exp_freq = list(raw_mem[labels["SFX_SHOT_FREQ"] : labels["SFX_SHOT_FREQ"] + shot_len])
    exp_ctl = list(raw_mem[labels["SFX_SHOT_CTL"] : labels["SFX_SHOT_CTL"] + shot_len])

    for mode in ("stand_right", "stand_left", "walk_right"):
        mpu, om, labels, writes = _fresh_game_emu()
        if mode == "stand_left":
            _step_game(mpu, om, labels, joy=JOY_LEFT)
            _step_game(mpu, om, labels, joy=JOY_CENTRE)
        elif mode == "walk_right":
            _step_game(mpu, om, labels, joy=JOY_RIGHT)

        writes.clear()
        joy = JOY_RIGHT if mode == "walk_right" else JOY_CENTRE

        # Frame 0: FIRE pressed -> starts shot & writes step 0
        _step_game(mpu, om, labels, joy=joy, trig=0x00)
        assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SHOOTING"]
        assert writes == [(AUDF4, exp_freq[0]), (AUDC4, exp_ctl[0])]

        # Remaining steps (release FIRE on frame 1; held or released must not retrigger)
        for step in range(1, shot_len):
            writes.clear()
            trig = 0x00 if step == 1 else 0x01
            _step_game(mpu, om, labels, joy=joy, trig=trig)
            assert writes == [(AUDF4, exp_freq[step]), (AUDC4, exp_ctl[step])]

        assert om[AUDC4] == 0
        assert om[labels["SFX_SHOT_IDX"]] == 0

        # Subsequent idle frames write nothing to POKEY
        writes.clear()
        for _ in range(4):
            _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
        assert writes == []


def test_sfx_ignored_fire_silent_and_retrigger_behavior() -> None:
    """Ignored FIRE in squat/jump/fall/ladder/shooting produces 0 POKEY writes; release+repress replays."""
    mpu, om, labels, writes = _fresh_game_emu()

    # 1. Idle frame -> 0 POKEY writes
    writes.clear()
    _step_game(mpu, om, labels)
    assert writes == []

    # 2. Squatting + FIRE -> silent
    _step_game(mpu, om, labels, joy=JOY_DOWN, trig=0x01)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_SQUATTING"]
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_DOWN, trig=0x00)
    assert writes == []
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)

    # 3. Jumping + FIRE, then Falling + FIRE -> silent
    _step_game(mpu, om, labels, joy=JOY_UP_RIGHT, trig=0x01)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert writes == []
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    while om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]:
        _step_game(mpu, om, labels)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_FALLING"]
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert writes == []
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    while om[labels["ZP_HERO_STATE"]] != labels["HERO_STATE_STANDING"]:
        _step_game(mpu, om, labels)

    # 4. On ladder + FIRE (ladder jump) -> silent
    col = om[labels["ZP_HERO_X"]] >> 2
    row = (om[labels["ZP_HERO_Y"]] - labels["HERO_TOP_TO_PF_BOTTOM"]) >> 3
    lmap = labels["ROOM_LADDER_MAP"]
    for r in range(max(0, row - 3), row):
        om[lmap + r * 5 + (col >> 3)] |= 0x80 >> (col & 7)
    _step_game(mpu, om, labels, joy=JOY_UP, trig=0x01)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_ON_LADDER"]
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]
    assert writes == []
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    while om[labels["ZP_HERO_STATE"]] != labels["HERO_STATE_STANDING"]:
        _step_game(mpu, om, labels)

    # 5. Held FIRE across full shot -> plays once, no repeat; wait for STANDING, then release+repress plays again
    shot_len = labels["SFX_SHOT_LEN"]
    writes.clear()
    for _ in range(shot_len + 4):
        _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert len(writes) == 2 * shot_len
    assert om[labels["SFX_SHOT_IDX"]] == 0
    while om[labels["ZP_HERO_STATE"]] != labels["HERO_STATE_STANDING"]:
        _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)

    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert len(writes) == 2


def test_sfx_continues_on_fall_and_room_transition_and_restarts_safely() -> None:
    """SFX continues if floor vanishes mid-shot, across room transition, and restarts cleanly from step 0."""
    mpu, om, labels, writes = _fresh_game_emu()
    shot_len = labels["SFX_SHOT_LEN"]

    # 1. Start shot, then clear block map so hero falls -> SFX completes all steps
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    for i in range(120):
        om[labels["ROOM_BLOCK_MAP"] + i] = 0
    for _ in range(1, shot_len):
        _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_FALLING"]
    assert len(writes) == 2 * shot_len
    assert om[AUDC4] == 0

    # 2. Accepted room transition mid-SFX: runs 1 step on transition frame and continues cleanly
    mpu_t, om_t, lab_t, writes_t = _fresh_game_emu()
    # Find a room neighbour (e.g. K1 -> room_left / room_right)
    cur_r = om_t[lab_t["CUR_ROOM_ID"]]
    target_r = om_t[lab_t["ROOM_RIGHT"] + cur_r]
    edge = lab_t["ROOM_EDGE_RIGHT"] if target_r != 0 else lab_t["ROOM_EDGE_LEFT"]
    if target_r == 0:
        target_r = om_t[lab_t["ROOM_LEFT"] + cur_r]
    assert target_r != 0
    writes_t.clear()
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE, trig=0x00)
    assert len(writes_t) == 2
    # Trigger accepted transition on frame 1 of SFX
    om_t[lab_t["ZP_ROOM_CHANGE_REQ"]] = edge
    _run_subroutine(mpu_t, lab_t["GAME_TRY_ROOM_TRANSITION"])
    # Next game_update advances exactly step 1 (index 2) — not cut and not doubled
    writes_t.clear()
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE, trig=0x01)
    assert om_t[lab_t["SFX_SHOT_IDX"]] == 3
    assert len(writes_t) == 2

    # 3. Restart mid-envelope: poke sfx_shot_idx = 1 while already playing -> plays full envelope again
    mpu2, om2, labels2, writes2 = _fresh_game_emu()
    writes2.clear()
    _step_game(mpu2, om2, labels2, joy=JOY_CENTRE, trig=0x00)
    _step_game(mpu2, om2, labels2, joy=JOY_CENTRE, trig=0x01)
    assert om2[labels2["SFX_SHOT_IDX"]] == 3
    om2[labels2["SFX_SHOT_IDX"]] = 1
    for _ in range(shot_len):
        _step_game(mpu2, om2, labels2, joy=JOY_CENTRE, trig=0x01)
    assert om2[labels2["SFX_SHOT_IDX"]] == 0
    assert om2[AUDC4] == 0
    assert len(writes2) == 2 * (2 + shot_len)


def test_sfx_init_and_all_game_exit_paths_silence_pokey() -> None:
    """game_enter sets AUDCTL=0, SKCTL=3, AUDC1..4=0; all 4 exit paths silence CH4 and zero sfx_shot_idx."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    om = ObservableMemory(subject=raw_mem)
    mpu = MPU(memory=om)
    mpu.reset()

    # Dirty POKEY before game_enter (simulating title music AUDCTL=$10 + active channels)
    om[AUDCTL] = 0x10
    om[AUDC1] = 0xAF
    om[AUDC2] = 0xAF
    om[AUDC3] = 0xAF
    om[AUDC4] = 0xAF
    om[PORTA] = JOY_CENTRE
    om[TRIG0] = 0x01
    om[CONSOL] = 0x07
    _run_subroutine(mpu, labels["INPUT_INIT"])
    om[labels["ZP_CURRENT_STATE"]] = labels["STATE_GAME"]
    _run_subroutine(mpu, labels["GAME_ENTER"])

    assert om[AUDCTL] == 0
    assert om[SKCTL] == 0x03
    assert om[AUDC1] == 0 and om[AUDC2] == 0 and om[AUDC3] == 0 and om[AUDC4] == 0
    assert om[labels["SFX_SHOT_IDX"]] == 0
    assert om[labels["SFX_PICKUP_IDX"]] == 0

    for exit_kind in ("start", "select", "energy0", "fell_out"):
        mpu_e, om_e, lab_e, _ = _fresh_game_emu()
        # Start both a shot and a pickup SFX so AUDC4, AUDC3, and both indices are non-zero
        om_e[lab_e["SFX_PICKUP_IDX"]] = 1
        _step_game(mpu_e, om_e, lab_e, joy=JOY_CENTRE, trig=0x00)
        assert om_e[lab_e["SFX_SHOT_IDX"]] == 2
        assert om_e[lab_e["SFX_PICKUP_IDX"]] == 2
        assert om_e[AUDC4] != 0
        assert om_e[AUDC3] != 0

        if exit_kind == "start":
            _step_game(mpu_e, om_e, lab_e, consol=0x06)
            assert om_e[lab_e["ZP_NEXT_STATE"]] == lab_e["STATE_GAME_OVER_SUCCESS"]
        elif exit_kind == "select":
            _step_game(mpu_e, om_e, lab_e, consol=0x05)
            assert om_e[lab_e["ZP_NEXT_STATE"]] == lab_e["STATE_GAME_OVER_FAILURE"]
        elif exit_kind == "energy0":
            om_e[lab_e["HERO_ENERGY"]] = 0
            _step_game(mpu_e, om_e, lab_e)
            assert om_e[lab_e["ZP_NEXT_STATE"]] == lab_e["STATE_GAME_OVER_FAILURE"]
        else:
            om_e[lab_e["ZP_HERO_FELL_OUT"]] = 1
            _step_game(mpu_e, om_e, lab_e)
            assert om_e[lab_e["ZP_NEXT_STATE"]] == lab_e["STATE_GAME_OVER_FAILURE"]

        assert om_e[AUDC4] == 0
        assert om_e[AUDC3] == 0
        assert om_e[lab_e["SFX_SHOT_IDX"]] == 0
        assert om_e[lab_e["SFX_PICKUP_IDX"]] == 0


def test_sfx_pickup_tables_invariants() -> None:
    """Verify pickup SFX envelope lengths, volume bounds (<=15), final volume == 0, and peak < shot peak."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)

    p_len = labels["SFX_PICKUP_LEN"]
    assert 1 <= p_len <= 255
    assert labels["SFX_PICKUP_CTL_LEN"] == p_len
    p_ctl = list(raw_mem[labels["SFX_PICKUP_CTL"] : labels["SFX_PICKUP_CTL"] + p_len])
    assert all((b & 0x0F) <= 15 for b in p_ctl)
    assert (p_ctl[-1] & 0x0F) == 0
    assert p_ctl[-1] == 0

    s_len = labels["SFX_SHOT_LEN"]
    s_ctl = list(raw_mem[labels["SFX_SHOT_CTL"] : labels["SFX_SHOT_CTL"] + s_len])
    p_peak = max(b & 0x0F for b in p_ctl)
    s_peak = max(b & 0x0F for b in s_ctl)
    assert p_peak < s_peak
    assert labels["SFX_PICKUP_PEAK_VOL"] == p_peak
    assert labels["SFX_SHOT_PEAK_VOL"] == s_peak


def test_sfx_pickup_and_shot_simultaneous_fall_and_room_transition() -> None:
    """Pickup (CH3) and shot (CH4) play independently in same frame, across fall, and across room switch."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    p_len = labels["SFX_PICKUP_LEN"]
    s_len = labels["SFX_SHOT_LEN"]
    exp_p_freq = list(raw_mem[labels["SFX_PICKUP_FREQ"] : labels["SFX_PICKUP_FREQ"] + p_len])
    exp_p_ctl = list(raw_mem[labels["SFX_PICKUP_CTL"] : labels["SFX_PICKUP_CTL"] + p_len])
    exp_s_freq = list(raw_mem[labels["SFX_SHOT_FREQ"] : labels["SFX_SHOT_FREQ"] + s_len])
    exp_s_ctl = list(raw_mem[labels["SFX_SHOT_CTL"] : labels["SFX_SHOT_CTL"] + s_len])

    # 1. Simultaneous shot + pickup in same frame (both channels write their own envelopes)
    mpu, om, lab, writes = _fresh_game_emu()
    writes.clear()
    om[lab["SFX_PICKUP_IDX"]] = 1
    _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)
    assert writes == [
        (AUDF4, exp_s_freq[0]),
        (AUDC4, exp_s_ctl[0]),
        (AUDF3, exp_p_freq[0]),
        (AUDC3, exp_p_ctl[0]),
    ]

    # Clear floor on step 1 so hero falls mid-envelope; both channels still finish cleanly
    for i in range(120):
        om[lab["ROOM_BLOCK_MAP"] + i] = 0
    for step in range(1, max(p_len, s_len)):
        writes.clear()
        _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
        expected: list[tuple[int, int]] = []
        if step < s_len:
            expected.extend([(AUDF4, exp_s_freq[step]), (AUDC4, exp_s_ctl[step])])
        if step < p_len:
            expected.extend([(AUDF3, exp_p_freq[step]), (AUDC3, exp_p_ctl[step])])
        assert writes == expected
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_FALLING"]
    assert om[AUDC3] == 0 and om[AUDC4] == 0
    assert om[lab["SFX_PICKUP_IDX"]] == 0 and om[lab["SFX_SHOT_IDX"]] == 0

    # 2. Accepted room transition mid-pickup SFX: continues without cut or double-step
    mpu_t, om_t, lab_t, writes_t = _fresh_game_emu()
    cur_r = om_t[lab_t["CUR_ROOM_ID"]]
    target_r = om_t[lab_t["ROOM_RIGHT"] + cur_r]
    edge = lab_t["ROOM_EDGE_RIGHT"] if target_r != 0 else lab_t["ROOM_EDGE_LEFT"]
    if target_r == 0:
        target_r = om_t[lab_t["ROOM_LEFT"] + cur_r]
    assert target_r != 0

    writes_t.clear()
    om_t[lab_t["SFX_PICKUP_IDX"]] = 1
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE, trig=0x01)
    assert writes_t == [(AUDF3, exp_p_freq[0]), (AUDC3, exp_p_ctl[0])]
    assert om_t[lab_t["SFX_PICKUP_IDX"]] == 2

    om_t[lab_t["ZP_ROOM_CHANGE_REQ"]] = edge
    _run_subroutine(mpu_t, lab_t["GAME_TRY_ROOM_TRANSITION"])

    writes_t.clear()
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE, trig=0x01)
    assert writes_t == [(AUDF3, exp_p_freq[1]), (AUDC3, exp_p_ctl[1])]
    assert om_t[lab_t["SFX_PICKUP_IDX"]] == 3
