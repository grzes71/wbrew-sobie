"""Comprehensive py65 tests for POKEY CH2/CH3/CH4 SFX (engine/sfx.asm)."""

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
JOY_UP_LEFT = 0x0A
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


def _fresh_game_emu(ammo: int = 0) -> tuple[MPU, ObservableMemory, dict[str, int], list[tuple[int, int]]]:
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

    if ammo:
        mpu.a = ammo & 0xFF
        mpu.x = (ammo >> 8) & 0xFF
        _run_subroutine(mpu, labels["STATUS_AMMO_SET"])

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
        mpu, om, labels, writes = _fresh_game_emu(ammo=10)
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
    mpu, om, labels, writes = _fresh_game_emu(ammo=10)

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

    # 3. Jumping + FIRE, then Falling + FIRE -> silent on CH4 (shot)
    _step_game(mpu, om, labels, joy=JOY_UP_RIGHT, trig=0x01)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert [w for w in writes if w[0] not in (AUDF1, AUDC1)] == []
    assert om[labels["SFX_SHOT_IDX"]] == 0
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    while om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]:
        _step_game(mpu, om, labels)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_FALLING"]
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert [w for w in writes if w[0] not in (AUDF1, AUDC1)] == []
    assert om[labels["SFX_SHOT_IDX"]] == 0
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    while om[labels["ZP_HERO_STATE"]] != labels["HERO_STATE_STANDING"]:
        _step_game(mpu, om, labels)

    # 4. On ladder + FIRE (ladder jump) -> silent on CH4 (shot), plays CH1 jump
    col = om[labels["ZP_HERO_X"]] >> 2
    row = (om[labels["ZP_HERO_Y"]] - labels["HERO_TOP_TO_PF_BOTTOM"]) >> 3
    lmap = labels["ROOM_LADDER_MAP"]
    for r in range(max(0, row - 3), row):
        om[lmap + r * 5 + (col >> 3)] |= 0x80 >> (col & 7)
    _step_game(mpu, om, labels, joy=JOY_UP, trig=0x01)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_ON_LADDER"]
    # Wait out jump cooldown on ladder before testing ladder FIRE jump
    while om[labels["HERO_JUMP_COOLDOWN"]] != 0:
        _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x01)
    writes.clear()
    _step_game(mpu, om, labels, joy=JOY_CENTRE, trig=0x00)
    assert om[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_JUMPING"]
    assert [w for w in writes if w[0] not in (AUDF1, AUDC1)] == []
    assert om[labels["SFX_SHOT_IDX"]] == 0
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
    mpu, om, labels, writes = _fresh_game_emu(ammo=10)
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
    mpu_t, om_t, lab_t, writes_t = _fresh_game_emu(ammo=10)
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
    mpu2, om2, labels2, writes2 = _fresh_game_emu(ammo=10)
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
    assert om[labels["SFX_STEP_IDX"]] == 0
    assert om[labels["SFX_JUMP_IDX"]] == 0

    for exit_kind in ("start", "select", "energy0", "fell_out"):
        mpu_e, om_e, lab_e, _ = _fresh_game_emu(ammo=10)
        # Start shot, pickup, step, and jump SFX so AUDC1..4 and all indices are non-zero
        om_e[lab_e["SFX_PICKUP_IDX"]] = 1
        om_e[lab_e["SFX_STEP_IDX"]] = 1
        om_e[lab_e["SFX_JUMP_IDX"]] = 1
        _step_game(mpu_e, om_e, lab_e, joy=JOY_CENTRE, trig=0x00)
        assert om_e[lab_e["SFX_SHOT_IDX"]] == 2
        assert om_e[lab_e["SFX_PICKUP_IDX"]] == 2
        assert om_e[lab_e["SFX_STEP_IDX"]] == 2
        assert om_e[lab_e["SFX_JUMP_IDX"]] == 2
        assert om_e[AUDC4] != 0
        assert om_e[AUDC3] != 0
        assert om_e[AUDC2] != 0
        assert om_e[AUDC1] != 0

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
        assert om_e[AUDC2] == 0
        assert om_e[AUDC1] == 0
        assert om_e[lab_e["SFX_SHOT_IDX"]] == 0
        assert om_e[lab_e["SFX_PICKUP_IDX"]] == 0
        assert om_e[lab_e["SFX_STEP_IDX"]] == 0
        assert om_e[lab_e["SFX_JUMP_IDX"]] == 0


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
    mpu, om, lab, writes = _fresh_game_emu(ammo=10)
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


def _clear_flat_floor(om: ObservableMemory, labels: dict[str, int], floor_row: int = 12) -> None:
    """Sets up an unobstructed flat floor across all 40 columns at floor_row."""
    bmap = labels["ROOM_BLOCK_MAP"]
    lmap = labels["ROOM_LADDER_MAP"]
    for i in range(120):
        om[bmap + i] = 0
        om[lmap + i] = 0
    for c in range(40):
        om[bmap + floor_row * 5 + (c >> 3)] |= 0x80 >> (c & 7)
    om[labels["ZP_HERO_X"]] = 40
    om[labels["ZP_HERO_Y"]] = labels["HERO_TOP_TO_PF_BOTTOM"] + floor_row * 8
    _run_subroutine(MPU(memory=om), labels["HERO_ENTER_STANDING"]) if False else None


def test_sfx_step_tables_invariants() -> None:
    """Verify footstep SFX table lengths, volume bounds, final volume == 0, and peak < pickup & shot."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)

    st_len = labels["SFX_STEP_LEN"]
    assert 1 <= st_len <= 255
    assert labels["SFX_STEP_CTL_LEN"] == st_len
    st_ctl = list(raw_mem[labels["SFX_STEP_CTL"] : labels["SFX_STEP_CTL"] + st_len])
    assert all((b & 0x0F) <= 15 for b in st_ctl)
    assert (st_ctl[-1] & 0x0F) == 0
    assert st_ctl[-1] == 0

    st_peak = max(b & 0x0F for b in st_ctl)
    p_peak = labels["SFX_PICKUP_PEAK_VOL"]
    s_peak = labels["SFX_SHOT_PEAK_VOL"]
    assert st_peak < p_peak < s_peak
    assert labels["SFX_STEP_PEAK_VOL"] == st_peak

    walk_r_count = raw_mem[labels["HERO_SET_COUNT"] + labels["HERO_WALK_RIGHT"]]
    walk_l_count = raw_mem[labels["HERO_SET_COUNT"] + labels["HERO_WALK_LEFT"]]
    assert labels["HERO_STEP_SND_TBL_LEN"] == walk_r_count == walk_l_count
    snd_tbl = list(raw_mem[labels["HERO_STEP_SND_TBL"] : labels["HERO_STEP_SND_TBL"] + walk_r_count])
    assert all(v in (0, 1) for v in snd_tbl)
    assert sum(snd_tbl) >= 1


def test_sfx_step_walk_left_and_right_matches_frame_entries() -> None:
    """Walking right and left on flat ground plays exact CH2 envelope once per footstep-frame entry."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    st_len = labels["SFX_STEP_LEN"]
    exp_freq = list(raw_mem[labels["SFX_STEP_FREQ"] : labels["SFX_STEP_FREQ"] + st_len])
    exp_ctl = list(raw_mem[labels["SFX_STEP_CTL"] : labels["SFX_STEP_CTL"] + st_len])
    anim_ticks = labels["HERO_WALK_ANIM_TICKS"]
    walk_r_count = raw_mem[labels["HERO_SET_COUNT"] + labels["HERO_WALK_RIGHT"]]
    snd_tbl = list(raw_mem[labels["HERO_STEP_SND_TBL"] : labels["HERO_STEP_SND_TBL"] + walk_r_count])
    cycle_frames = walk_r_count * anim_ticks
    n_cycles = 2
    total_frames = n_cycles * cycle_frames

    for joy, start_x in ((JOY_RIGHT, 16), (JOY_LEFT, 128)):
        mpu, om, lab, writes = _fresh_game_emu()
        _clear_flat_floor(om, lab, floor_row=12)
        om[lab["ZP_HERO_X"]] = start_x
        _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])
        # Ensure no pending room change
        om[lab["ZP_ROOM_CHANGE_REQ"]] = 0

        writes.clear()
        expected_entries = 0
        active_step = 0
        prev_frame = om[lab["ZP_HERO_ANIM_FRAME"]]

        for _ in range(total_frames):
            frame_writes_start = len(writes)
            _step_game(mpu, om, lab, joy=joy)
            frame_writes = writes[frame_writes_start:]

            cur_frame = om[lab["ZP_HERO_ANIM_FRAME"]]
            if cur_frame != prev_frame and snd_tbl[cur_frame]:
                expected_entries += 1
                active_step = 1
            prev_frame = cur_frame

            if active_step > 0:
                assert frame_writes == [(AUDF2, exp_freq[active_step - 1]), (AUDC2, exp_ctl[active_step - 1])]
                active_step += 1
                if active_step > st_len:
                    active_step = 0
            else:
                assert frame_writes == []

        assert expected_entries == n_cycles * sum(snd_tbl)
        # Drain any trailing step from the final frame
        for _ in range(st_len):
            _step_game(mpu, om, lab, joy=JOY_CENTRE)
        assert om[AUDC2] == 0
        assert om[lab["SFX_STEP_IDX"]] == 0


def test_sfx_step_silent_in_non_walking_and_blocked_states() -> None:
    """No footstep sound when idle, squatting, shooting, jumping, falling, climbing, or blocked."""
    mpu, om, lab, writes = _fresh_game_emu(ammo=10)
    _clear_flat_floor(om, lab, floor_row=12)
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])

    # 1. Idle
    writes.clear()
    for _ in range(15):
        _step_game(mpu, om, lab, joy=JOY_CENTRE)
    assert writes == []

    # 2. Squatting
    writes.clear()
    for _ in range(10):
        _step_game(mpu, om, lab, joy=JOY_DOWN)
    assert writes == []
    _step_game(mpu, om, lab, joy=JOY_CENTRE)

    # 3. Shooting (only CH4 writes, 0 CH2 writes)
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)
    for _ in range(lab["SFX_SHOT_LEN"] + 4):
        _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
    assert all(addr in (AUDF4, AUDC4) for addr, _ in writes)

    # 4. Jumping & Falling
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_UP_RIGHT)
    while om[lab["ZP_HERO_STATE"]] != lab["HERO_STATE_STANDING"]:
        _step_game(mpu, om, lab, joy=JOY_CENTRE)
    assert writes == []

    # 5. Ladder climbing
    col = om[lab["ZP_HERO_X"]] >> 2
    row = (om[lab["ZP_HERO_Y"]] - lab["HERO_TOP_TO_PF_BOTTOM"]) >> 3
    lmap = lab["ROOM_LADDER_MAP"]
    for r in range(max(0, row - 4), row + 1):
        om[lmap + r * 5 + (col >> 3)] |= 0x80 >> (col & 7)
    writes.clear()
    for _ in range(12):
        _step_game(mpu, om, lab, joy=JOY_UP)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_ON_LADDER"]
    assert writes == []

    # 6. Blocked against wall
    _clear_flat_floor(om, lab, floor_row=12)
    bmap = lab["ROOM_BLOCK_MAP"]
    # Wall at col 12, rows 9..11; hero at x=40 (cols 10..11, flush)
    for r in range(9, 12):
        om[bmap + r * 5 + (12 >> 3)] |= 0x80 >> (12 & 7)
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])
    writes.clear()
    for _ in range(30):
        _step_game(mpu, om, lab, joy=JOY_RIGHT)
    assert writes == []

    # 7. Blocked at screen edge with refused room transition
    _clear_flat_floor(om, lab, floor_row=12)
    om[lab["ZP_HERO_X"]] = 0
    cur_r = om[lab["CUR_ROOM_ID"]]
    om[lab["ROOM_LEFT"] + cur_r] = 0  # Force no left neighbor -> refused transition
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])
    writes.clear()
    for _ in range(30):
        _step_game(mpu, om, lab, joy=JOY_LEFT)
    assert writes == []


def test_sfx_step_edge_cases_reversal_ledge_shot_landing_room_transition() -> None:
    """Reversal has no double sound; ledge fall is silent on fall frame; active step finishes across fall & room switch."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    st_len = labels["SFX_STEP_LEN"]
    exp_freq = list(raw_mem[labels["SFX_STEP_FREQ"] : labels["SFX_STEP_FREQ"] + st_len])
    exp_ctl = list(raw_mem[labels["SFX_STEP_CTL"] : labels["SFX_STEP_CTL"] + st_len])
    anim_ticks = labels["HERO_WALK_ANIM_TICKS"]
    walk_r_count = raw_mem[labels["HERO_SET_COUNT"] + labels["HERO_WALK_RIGHT"]]

    # 1. Reversal right after a wrap-to-0 footstep never causes a double sound
    mpu, om, lab, writes = _fresh_game_emu(ammo=10)
    _clear_flat_floor(om, lab, floor_row=12)
    om[lab["ZP_HERO_X"]] = 16
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])
    cycle_frames = walk_r_count * anim_ticks
    for _ in range(cycle_frames - 1):
        _step_game(mpu, om, lab, joy=JOY_RIGHT)
    writes.clear()
    # Frame cycle_frames-1: wraps 4 -> 0 and triggers step 0
    _step_game(mpu, om, lab, joy=JOY_RIGHT)
    assert writes == [(AUDF2, exp_freq[0]), (AUDC2, exp_ctl[0])]
    # Immediately reverse to LEFT: must advance step 1 cleanly, NOT restart step 0
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_LEFT)
    assert writes == [(AUDF2, exp_freq[1]), (AUDC2, exp_ctl[1])]

    # 2. Walking off a ledge: no sound on the frame fall starts, even if anim_timer == 1
    mpu2, om2, lab2, writes2 = _fresh_game_emu()
    _clear_flat_floor(om2, lab2, floor_row=12)
    # Clear floor cols 10..39 so hero at x=39 (cols 9..11) falls on next step right (x=40, cols 10..11)
    bmap = lab2["ROOM_BLOCK_MAP"]
    for c in range(10, 40):
        om2[bmap + 12 * 5 + (c >> 3)] &= ~(0x80 >> (c & 7))
    om2[lab2["ZP_HERO_X"]] = 39
    _run_subroutine(mpu2, lab2["HERO_ENTER_STANDING"])
    om2[lab2["ZP_HERO_ANIM_FRAME"]] = 2
    om2[lab2["ZP_HERO_ANIM_TIMER"]] = 1
    om2[lab2["ZP_HERO_WALK_SUB"]] = 0
    writes2.clear()
    _step_game(mpu2, om2, lab2, joy=JOY_RIGHT)
    assert om2[lab2["ZP_HERO_STATE"]] == lab2["HERO_STATE_FALLING"]
    assert writes2 == []

    # 3. Active step envelope finishes cleanly after walking off a ledge
    mpu3, om3, lab3, writes3 = _fresh_game_emu()
    _clear_flat_floor(om3, lab3, floor_row=12)
    om3[lab3["ZP_HERO_X"]] = 16
    _run_subroutine(mpu3, lab3["HERO_ENTER_STANDING"])
    # Trigger step 0 on a flat floor frame
    om3[lab3["ZP_HERO_ANIM_FRAME"]] = 2
    om3[lab3["ZP_HERO_ANIM_TIMER"]] = 1
    om3[lab3["ZP_HERO_WALK_SUB"]] = 0
    writes3.clear()
    _step_game(mpu3, om3, lab3, joy=JOY_RIGHT)
    assert writes3 == [(AUDF2, exp_freq[0]), (AUDC2, exp_ctl[0])]
    # Remove floor so hero falls on next frame; remaining steps still complete
    for i in range(120):
        om3[lab3["ROOM_BLOCK_MAP"] + i] = 0
    for step in range(1, st_len):
        writes3.clear()
        _step_game(mpu3, om3, lab3, joy=JOY_CENTRE)
        assert writes3 == [(AUDF2, exp_freq[step]), (AUDC2, exp_ctl[step])]
    assert om3[AUDC2] == 0
    assert om3[lab3["SFX_STEP_IDX"]] == 0

    # 4. Accepted room transition mid-step continues without cut or double-step
    mpu_t, om_t, lab_t, writes_t = _fresh_game_emu()
    cur_r = om_t[lab_t["CUR_ROOM_ID"]]
    target_r = om_t[lab_t["ROOM_RIGHT"] + cur_r]
    edge = lab_t["ROOM_EDGE_RIGHT"] if target_r != 0 else lab_t["ROOM_EDGE_LEFT"]
    if target_r == 0:
        target_r = om_t[lab_t["ROOM_LEFT"] + cur_r]
    assert target_r != 0
    writes_t.clear()
    om_t[lab_t["SFX_STEP_IDX"]] = 1
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE)
    assert writes_t == [(AUDF2, exp_freq[0]), (AUDC2, exp_ctl[0])]
    assert om_t[lab_t["SFX_STEP_IDX"]] == 2
    om_t[lab_t["ZP_ROOM_CHANGE_REQ"]] = edge
    _run_subroutine(mpu_t, lab_t["GAME_TRY_ROOM_TRANSITION"])
    writes_t.clear()
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE)
    assert writes_t == [(AUDF2, exp_freq[1]), (AUDC2, exp_ctl[1])]
    assert om_t[lab_t["SFX_STEP_IDX"]] == 3


def test_sfx_step_pickup_shot_simultaneous_three_channels() -> None:
    """Shot (CH4), pickup (CH3), and step (CH2) play simultaneously with 0 writes to CH1 or AUDCTL."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    s_len = labels["SFX_SHOT_LEN"]
    p_len = labels["SFX_PICKUP_LEN"]
    st_len = labels["SFX_STEP_LEN"]
    exp_s_freq = list(raw_mem[labels["SFX_SHOT_FREQ"] : labels["SFX_SHOT_FREQ"] + s_len])
    exp_s_ctl = list(raw_mem[labels["SFX_SHOT_CTL"] : labels["SFX_SHOT_CTL"] + s_len])
    exp_p_freq = list(raw_mem[labels["SFX_PICKUP_FREQ"] : labels["SFX_PICKUP_FREQ"] + p_len])
    exp_p_ctl = list(raw_mem[labels["SFX_PICKUP_CTL"] : labels["SFX_PICKUP_CTL"] + p_len])
    exp_st_freq = list(raw_mem[labels["SFX_STEP_FREQ"] : labels["SFX_STEP_FREQ"] + st_len])
    exp_st_ctl = list(raw_mem[labels["SFX_STEP_CTL"] : labels["SFX_STEP_CTL"] + st_len])

    mpu, om, lab, writes = _fresh_game_emu(ammo=10)
    writes.clear()
    om[lab["SFX_PICKUP_IDX"]] = 1
    om[lab["SFX_STEP_IDX"]] = 1
    _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)
    assert writes == [
        (AUDF4, exp_s_freq[0]),
        (AUDC4, exp_s_ctl[0]),
        (AUDF3, exp_p_freq[0]),
        (AUDC3, exp_p_ctl[0]),
        (AUDF2, exp_st_freq[0]),
        (AUDC2, exp_st_ctl[0]),
    ]
    for step in range(1, max(s_len, p_len, st_len)):
        writes.clear()
        _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
        expected: list[tuple[int, int]] = []
        if step < s_len:
            expected.extend([(AUDF4, exp_s_freq[step]), (AUDC4, exp_s_ctl[step])])
        if step < p_len:
            expected.extend([(AUDF3, exp_p_freq[step]), (AUDC3, exp_p_ctl[step])])
        if step < st_len:
            expected.extend([(AUDF2, exp_st_freq[step]), (AUDC2, exp_st_ctl[step])])
        assert writes == expected
    assert om[AUDC2] == 0 and om[AUDC3] == 0 and om[AUDC4] == 0
    assert om[lab["SFX_STEP_IDX"]] == 0 and om[lab["SFX_PICKUP_IDX"]] == 0 and om[lab["SFX_SHOT_IDX"]] == 0


def _set_cell_bit(om: ObservableMemory, base: int, col: int, row: int, val: int) -> None:
    bit_idx = row * 40 + col
    byte_idx = bit_idx >> 3
    mask = 1 << (7 - (bit_idx & 7))
    if val:
        om[base + byte_idx] |= mask
    else:
        om[base + byte_idx] &= (~mask) & 0xFF


def test_sfx_jump_tables_invariants() -> None:
    """Verify jump SFX envelope lengths, volume bounds (<=15), final volume == 0, and peak ordering."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)

    j_len = labels["SFX_JUMP_LEN"]
    assert 1 <= j_len <= 255
    assert labels["SFX_JUMP_CTL_LEN"] == j_len
    ctl_addr = labels["SFX_JUMP_CTL"]
    ctl_bytes = list(raw_mem[ctl_addr : ctl_addr + j_len])
    assert all((b & 0x0F) <= 15 for b in ctl_bytes)
    assert (ctl_bytes[-1] & 0x0F) == 0
    assert ctl_bytes[-1] == 0
    assert labels["SFX_STEP_PEAK_VOL"] < labels["SFX_JUMP_PEAK_VOL"] < labels["SFX_PICKUP_PEAK_VOL"]
    assert labels["SFX_JUMP_PEAK_VOL"] < labels["SFX_SHOT_PEAK_VOL"]
    assert max(b & 0x0F for b in ctl_bytes) == labels["SFX_JUMP_PEAK_VOL"]


def test_sfx_jump_launches_and_envelope() -> None:
    """Walking jump (L/R), vertical jump (L/R), and FIRE jump from ladder (standing/climbing) play exact CH1 envelope."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    j_len = labels["SFX_JUMP_LEN"]
    exp_freq = list(raw_mem[labels["SFX_JUMP_FREQ"] : labels["SFX_JUMP_FREQ"] + j_len])
    exp_ctl = list(raw_mem[labels["SFX_JUMP_CTL"] : labels["SFX_JUMP_CTL"] + j_len])

    for mode in ("walk_right", "walk_left", "vjump_right", "vjump_left", "ladder_rung", "ladder_climb"):
        mpu, om, lab, writes = _fresh_game_emu()
        _clear_flat_floor(om, lab, floor_row=15)
        om[lab["ZP_HERO_X"]] = 76
        om[lab["ZP_HERO_Y"]] = lab["PLAYFIELD_TOP_PMG_Y"] + 15 * 8 - 24
        _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])

        if mode in ("vjump_left", "walk_left"):
            om[lab["ZP_HERO_FACING"]] = lab["HERO_FACING_LEFT"]
        else:
            om[lab["ZP_HERO_FACING"]] = lab["HERO_FACING_RIGHT"]

        if mode in ("ladder_rung", "ladder_climb"):
            # Place a ladder shaft at hero's columns (cols 19..20, rows 11..15)
            for r in range(11, 16):
                _set_cell_bit(om, lab["ROOM_LADDER_MAP"], 19, r, 1)
                _set_cell_bit(om, lab["ROOM_LADDER_MAP"], 20, r, 1)
            if mode == "ladder_climb":
                _step_game(mpu, om, lab, joy=JOY_UP)
                assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_ON_LADDER"]

        # Clear any stray step SFX and ensure fresh UP latch
        _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
        om[lab["SFX_STEP_IDX"]] = 0
        writes.clear()

        if mode == "walk_right":
            _step_game(mpu, om, lab, joy=JOY_UP_RIGHT)
        elif mode == "walk_left":
            _step_game(mpu, om, lab, joy=JOY_UP_LEFT)
        elif mode in ("vjump_right", "vjump_left"):
            _step_game(mpu, om, lab, joy=JOY_UP)
        else:
            _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)

        assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_JUMPING"], f"mode={mode} did not enter JUMPING"
        assert writes == [(AUDF1, exp_freq[0]), (AUDC1, exp_ctl[0])]

        for step in range(1, j_len):
            writes.clear()
            _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
            assert writes == [(AUDF1, exp_freq[step]), (AUDC1, exp_ctl[step])]

        assert om[AUDC1] == 0
        assert om[lab["SFX_JUMP_IDX"]] == 0

        # Remainder of jump / landing / idle writes nothing to CH1
        writes.clear()
        for _ in range(30):
            _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
        assert [w for w in writes if w[0] in (AUDF1, AUDC1, AUDCTL)] == []


def test_sfx_jump_silent_states_and_latch() -> None:
    """No CH1 writes for idle, walk, squat, shoot, fall, landing, mid-jump ladder grab, or blocked vjump latch."""
    mpu, om, lab, writes = _fresh_game_emu()
    _clear_flat_floor(om, lab, floor_row=15)
    om[lab["ZP_HERO_X"]] = 76
    om[lab["ZP_HERO_Y"]] = lab["PLAYFIELD_TOP_PMG_Y"] + 15 * 8 - 24
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])

    def ch1_writes() -> list[tuple[int, int]]:
        return [w for w in writes if w[0] in (AUDF1, AUDC1, AUDCTL)]

    # 1. Idle, walking, squatting, shooting
    writes.clear()
    for _ in range(5):
        _step_game(mpu, om, lab, joy=JOY_CENTRE)
    for _ in range(10):
        _step_game(mpu, om, lab, joy=JOY_RIGHT)
    for _ in range(5):
        _step_game(mpu, om, lab, joy=JOY_DOWN)
    _step_game(mpu, om, lab, joy=JOY_CENTRE)
    _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)
    for _ in range(10):
        _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
    assert ch1_writes() == []

    # 2. Ordinary fall off a ledge + landing
    for i in range(120):
        om[lab["ROOM_BLOCK_MAP"] + i] = 0
    for c in range(40):
        _set_cell_bit(om, lab["ROOM_BLOCK_MAP"], c, 18, 1)
    writes.clear()
    for _ in range(25):
        _step_game(mpu, om, lab, joy=JOY_CENTRE)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_STANDING"]
    assert ch1_writes() == []

    # 3. Vertical jump blocked by fresh-press latch (hero_prev_up == 0)
    om[lab["HERO_PREV_UP"]] = 0
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_UP)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_STANDING"]
    assert ch1_writes() == []

    # 4. Mid-jump ladder grab does not retrigger CH1 after launch
    _step_game(mpu, om, lab, joy=JOY_CENTRE)  # release UP so latch resets
    for r in range(10, 19):
        _set_cell_bit(om, lab["ROOM_LADDER_MAP"], om[lab["ZP_HERO_X"]] // 4, r, 1)
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_UP_RIGHT)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_JUMPING"]
    assert len(ch1_writes()) == 2  # step 0 only
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_UP)  # grab ladder mid-jump
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_ON_LADDER"]
    # Only the ongoing step 1 of the original envelope plays; no restart
    assert om[lab["SFX_JUMP_IDX"]] == 3


def test_sfx_jump_autorepeat_restart_ceiling_and_room_transition() -> None:
    """Low ceiling plays 1 envelope, landing+rejump restarts mid-envelope, and room transition preserves CH1."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    j_len = labels["SFX_JUMP_LEN"]
    exp_freq = list(raw_mem[labels["SFX_JUMP_FREQ"] : labels["SFX_JUMP_FREQ"] + j_len])
    exp_ctl = list(raw_mem[labels["SFX_JUMP_CTL"] : labels["SFX_JUMP_CTL"] + j_len])

    # 1. Low ceiling + auto-repeat jump restarting mid-envelope
    mpu, om, lab, writes = _fresh_game_emu()
    _clear_flat_floor(om, lab, floor_row=15)
    # Ceiling 2 rows above hero's head (hero at row 12..14 -> ceiling at row 10)
    # Hero rises into row 11, hits row 10 on frame 1, falls back to row 15 and re-jumps < j_len
    for c in range(40):
        _set_cell_bit(om, lab["ROOM_BLOCK_MAP"], c, 10, 1)
    om[lab["ZP_HERO_X"]] = 40
    om[lab["ZP_HERO_Y"]] = lab["PLAYFIELD_TOP_PMG_Y"] + 15 * 8 - 24
    _run_subroutine(mpu, lab["HERO_ENTER_STANDING"])
    _step_game(mpu, om, lab, joy=JOY_CENTRE)

    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_UP_RIGHT)
    assert writes == [(AUDF1, exp_freq[0]), (AUDC1, exp_ctl[0])]

    # Wait until hero lands (well before j_len=9 finishes) while holding UP+RIGHT.
    # Reset cooldown right upon landing to verify hero_launch_jump cleanly restarts
    # an in-flight CH1 envelope when a subsequent jump is permitted.
    restarted = False
    trace = []
    for frame in range(1, 20):
        if om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_STANDING"]:
            om[lab["HERO_JUMP_COOLDOWN"]] = 0
        writes.clear()
        _step_game(mpu, om, lab, joy=JOY_UP_RIGHT)
        trace.append((frame, om[lab["ZP_HERO_STATE"]], om[lab["ZP_HERO_Y"]], om[lab["SFX_JUMP_IDX"]]))
        if om[lab["SFX_JUMP_IDX"]] == 2 and frame < j_len:
            assert writes == [(AUDF1, exp_freq[0]), (AUDC1, exp_ctl[0])]
            restarted = True
            break
    assert restarted, f"Auto-repeat jump under low ceiling should restart envelope mid-flight: {trace}"

    # Let envelope finish cleanly under ceiling (release UP+RIGHT)
    for _ in range(j_len + 5):
        _step_game(mpu, om, lab, joy=JOY_CENTRE)
    assert om[AUDC1] == 0
    assert om[lab["SFX_JUMP_IDX"]] == 0

    # 2. Accepted room transition mid-jump continues CH1 without cut or double-step
    mpu_t, om_t, lab_t, writes_t = _fresh_game_emu()
    cur_r = om_t[lab_t["CUR_ROOM_ID"]]
    target_r = om_t[lab_t["ROOM_RIGHT"] + cur_r]
    edge = lab_t["ROOM_EDGE_RIGHT"] if target_r != 0 else lab_t["ROOM_EDGE_LEFT"]
    if target_r == 0:
        target_r = om_t[lab_t["ROOM_LEFT"] + cur_r]
    assert target_r != 0

    writes_t.clear()
    om_t[lab_t["SFX_JUMP_IDX"]] = 1
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE)
    assert writes_t == [(AUDF1, exp_freq[0]), (AUDC1, exp_ctl[0])]
    assert om_t[lab_t["SFX_JUMP_IDX"]] == 2

    om_t[lab_t["ZP_ROOM_CHANGE_REQ"]] = edge
    _run_subroutine(mpu_t, lab_t["GAME_TRY_ROOM_TRANSITION"])
    writes_t.clear()
    _step_game(mpu_t, om_t, lab_t, joy=JOY_CENTRE)
    assert writes_t == [(AUDF1, exp_freq[1]), (AUDC1, exp_ctl[1])]
    assert om_t[lab_t["SFX_JUMP_IDX"]] == 3


def test_sfx_jump_shot_pickup_step_simultaneous_four_channels() -> None:
    """All 4 POKEY channels (CH4 shot, CH3 pickup, CH2 step, CH1 jump) run simultaneously and independently."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)
    s_len = labels["SFX_SHOT_LEN"]
    p_len = labels["SFX_PICKUP_LEN"]
    st_len = labels["SFX_STEP_LEN"]
    j_len = labels["SFX_JUMP_LEN"]
    exp_s_freq = list(raw_mem[labels["SFX_SHOT_FREQ"] : labels["SFX_SHOT_FREQ"] + s_len])
    exp_s_ctl = list(raw_mem[labels["SFX_SHOT_CTL"] : labels["SFX_SHOT_CTL"] + s_len])
    exp_p_freq = list(raw_mem[labels["SFX_PICKUP_FREQ"] : labels["SFX_PICKUP_FREQ"] + p_len])
    exp_p_ctl = list(raw_mem[labels["SFX_PICKUP_CTL"] : labels["SFX_PICKUP_CTL"] + p_len])
    exp_st_freq = list(raw_mem[labels["SFX_STEP_FREQ"] : labels["SFX_STEP_FREQ"] + st_len])
    exp_st_ctl = list(raw_mem[labels["SFX_STEP_CTL"] : labels["SFX_STEP_CTL"] + st_len])
    exp_j_freq = list(raw_mem[labels["SFX_JUMP_FREQ"] : labels["SFX_JUMP_FREQ"] + j_len])
    exp_j_ctl = list(raw_mem[labels["SFX_JUMP_CTL"] : labels["SFX_JUMP_CTL"] + j_len])

    mpu, om, lab, writes = _fresh_game_emu(ammo=10)
    writes.clear()
    om[lab["SFX_PICKUP_IDX"]] = 1
    om[lab["SFX_STEP_IDX"]] = 1
    om[lab["SFX_JUMP_IDX"]] = 1
    _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)
    assert writes == [
        (AUDF4, exp_s_freq[0]),
        (AUDC4, exp_s_ctl[0]),
        (AUDF3, exp_p_freq[0]),
        (AUDC3, exp_p_ctl[0]),
        (AUDF2, exp_st_freq[0]),
        (AUDC2, exp_st_ctl[0]),
        (AUDF1, exp_j_freq[0]),
        (AUDC1, exp_j_ctl[0]),
    ]
    for step in range(1, max(s_len, p_len, st_len, j_len)):
        writes.clear()
        _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x01)
        expected: list[tuple[int, int]] = []
        if step < s_len:
            expected.extend([(AUDF4, exp_s_freq[step]), (AUDC4, exp_s_ctl[step])])
        if step < p_len:
            expected.extend([(AUDF3, exp_p_freq[step]), (AUDC3, exp_p_ctl[step])])
        if step < st_len:
            expected.extend([(AUDF2, exp_st_freq[step]), (AUDC2, exp_st_ctl[step])])
        if step < j_len:
            expected.extend([(AUDF1, exp_j_freq[step]), (AUDC1, exp_j_ctl[step])])
        assert writes == expected
    assert om[AUDC1] == 0 and om[AUDC2] == 0 and om[AUDC3] == 0 and om[AUDC4] == 0
    assert (
        om[lab["SFX_JUMP_IDX"]] == 0
        and om[lab["SFX_STEP_IDX"]] == 0
        and om[lab["SFX_PICKUP_IDX"]] == 0
        and om[lab["SFX_SHOT_IDX"]] == 0
    )


def test_sfx_fire_with_zero_ammo_produces_zero_pokey_writes() -> None:
    """Fresh game_enter starts with 0 ammo; pressing FIRE produces 0 POKEY writes and stays STANDING."""
    mpu, om, lab, writes = _fresh_game_emu(ammo=0)
    assert (om[lab["HERO_AMMO_LO"]] | (om[lab["HERO_AMMO_HI"]] << 8)) == 0

    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_CENTRE, trig=0x00)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_STANDING"]
    assert om[lab["SFX_SHOT_IDX"]] == 0
    assert writes == []

    # Release and press FIRE while walking: still 0 CH4 writes (no shot)
    _step_game(mpu, om, lab, joy=JOY_RIGHT, trig=0x01)
    writes.clear()
    _step_game(mpu, om, lab, joy=JOY_RIGHT, trig=0x00)
    assert om[lab["ZP_HERO_STATE"]] == lab["HERO_STATE_STANDING"]
    assert om[lab["SFX_SHOT_IDX"]] == 0
    assert [w for w in writes if w[0] in (AUDF4, AUDC4)] == []


def test_sfx_shot_laser_tone_and_downward_sweep() -> None:
    """Shot SFX uses pure square tone ($A0) with monotonic downward pitch sweep (laser 'pew!')."""
    raw_mem = bytearray(65536)
    _load_xex(XEX_PATH, raw_mem)
    labels = _parse_labels(LAB_PATH)

    length = labels["SFX_SHOT_LEN"]
    freq_bytes = list(raw_mem[labels["SFX_SHOT_FREQ"] : labels["SFX_SHOT_FREQ"] + length])
    ctl_bytes = list(raw_mem[labels["SFX_SHOT_CTL"] : labels["SFX_SHOT_CTL"] + length])

    assert labels["SFX_SHOT_DISTORTION"] == 0xA0
    # Every active step uses pure tone ($A0) distortion and non-zero volume
    assert all((b & 0xF0) == 0xA0 and (b & 0x0F) > 0 for b in ctl_bytes[:-1])
    assert ctl_bytes[-1] == 0x00
    # Divider values strictly increase across active steps -> smooth downward laser pitch sweep
    active_freqs = freq_bytes[:-1]
    assert len(active_freqs) >= 5
    assert all(active_freqs[i] < active_freqs[i + 1] for i in range(len(active_freqs) - 1))
    assert active_freqs[-1] >= 4 * active_freqs[0]
