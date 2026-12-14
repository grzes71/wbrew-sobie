"""Compiler and py65 engine tests for Hero End Position (END_ROOM/END_X/END_Y -> STATE_GAME_OVER_SUCCESS)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from PIL import Image
from py65.devices.mpu6502 import MPU

from scripts.rooms_compile import RoomCompileError, compile_rooms

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MADS = Path("c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe")


def _find_mads() -> Path | None:
    if DEFAULT_MADS.exists():
        return DEFAULT_MADS
    found = shutil.which("mads") or shutil.which("mads.exe")
    return Path(found) if found else None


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


def _run_sub(mpu: MPU, addr: int, max_steps: int = 100_000) -> int:
    mpu.sp = 0xFD
    mpu.stPushWord(0x0100 - 1)
    mpu.memory[0x0100] = 0x00
    mpu.pc = addr
    c0 = mpu.processorCycles
    steps = 0
    while mpu.pc != 0x0100 and steps < max_steps:
        mpu.step()
        steps += 1
    assert mpu.pc == 0x0100, f"Subroutine ${addr:04X} did not return"
    return int(mpu.processorCycles - c0)


def _write_minimal_project(tmp_path: Path, end_entry: dict[str, int] | None) -> Path:
    img_path = tmp_path / "tile.png"
    img = Image.new("P", (8, 8), 0)
    img.putpalette([0, 0, 0, 80, 80, 80, 160, 160, 160, 240, 240, 240] + [0] * (252 * 3))
    for y in range(8):
        for x in range(4):
            img.putpixel((x, y), 1)
    img.save(img_path)

    doc: dict[str, object] = {
        "version": 6,
        "settings": {"default_palette": {"colbk": 0, "colpf0": 40, "colpf1": 202, "colpf2": 148, "colpf3": 15}},
        "tags": [],
        "object_groups": [
            {
                "name": "g1",
                "image": "tile.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [{"name": "p0", "colbk": 0, "colpf0": 40, "colpf1": 202, "colpf2": 148, "colpf3": 15}],
                "glyphs": [{"code": 1, "data": "5555555555555555", "src": [0, 0]}],
            }
        ],
        "objects": [
            {
                "id": 1,
                "name": "wall",
                "group": "g1",
                "blockable": True,
                "colpf3": False,
                "pickable": False,
                "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}],
                "tags": [],
            }
        ],
        "rooms": [
            {
                "id": 1,
                "name": "R1",
                "pos": [0, 0],
                "row_groups": [{"group": "g1", "palette": "p0"}],
                "placed": [{"object": 1, "x": x, "y": 20} for x in range(40)],
            },
            {
                "id": 2,
                "name": "R2",
                "pos": [1, 0],
                "row_groups": [{"group": "g1", "palette": "p0"}],
                "placed": [{"object": 1, "x": x, "y": 20} for x in range(40)],
            },
        ],
        "teleports": [],
        "start": {"room": 1, "x": 2, "y": 19},
    }
    if end_entry is not None:
        doc["end"] = end_entry
    yaml_path = tmp_path / "rooms.yaml"
    yaml_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return yaml_path


def test_compiler_emits_end_position_and_validates(tmp_path: Path) -> None:
    out_dir = tmp_path / "gen"

    # 1. Omitted end -> END_ROOM = 0, END_X = 0, END_Y = 0
    yp = _write_minimal_project(tmp_path, end_entry=None)
    res = compile_rooms(yp, out_dir=out_dir)
    defs = (out_dir / "rooms_defs.asm").read_text(encoding="utf-8")
    assert "END_ROOM                = 0" in defs
    assert "END_X                   = 0" in defs
    assert "END_Y                   = 0" in defs
    assert not any(w.code.startswith("END_") for w in res.report.warnings)

    # 2. Valid end -> emits exact coordinates
    yp = _write_minimal_project(tmp_path, end_entry={"room": 2, "x": 30, "y": 19})
    res = compile_rooms(yp, out_dir=out_dir)
    defs = (out_dir / "rooms_defs.asm").read_text(encoding="utf-8")
    assert "END_ROOM                = 2" in defs
    assert "END_X                   = 30" in defs
    assert "END_Y                   = 19" in defs
    assert not any(w.code.startswith("END_") for w in res.report.warnings)

    # 3. Unknown room -> RoomCompileError
    yp = _write_minimal_project(tmp_path, end_entry={"room": 99, "x": 10, "y": 10})
    with pytest.raises(RoomCompileError, match="unknown room ID 99"):
        compile_rooms(yp, out_dir=out_dir)

    # 4. Out-of-bounds X/Y -> RoomCompileError
    yp = _write_minimal_project(tmp_path, end_entry={"room": 1, "x": 40, "y": 10})
    with pytest.raises(RoomCompileError, match="end.x"):
        compile_rooms(yp, out_dir=out_dir)

    # 5. End == Start -> warning
    yp = _write_minimal_project(tmp_path, end_entry={"room": 1, "x": 2, "y": 19})
    res = compile_rooms(yp, out_dir=out_dir)
    assert any(w.code == "END_EQUALS_START" for w in res.report.warnings)

    # 6. End inside blockable floor (y=20) -> warning
    yp = _write_minimal_project(tmp_path, end_entry={"room": 2, "x": 10, "y": 20})
    res = compile_rooms(yp, out_dir=out_dir)
    assert any(w.code == "END_IN_BLOCKED_CELL" for w in res.report.warnings)


def _assemble_end_check_harness(tmp_path: Path, end_room: int, end_x: int, end_y: int) -> tuple[MPU, bytearray, dict[str, int]]:
    mads = _find_mads()
    if mads is None:
        pytest.skip("MADS assembler not available")

    asm_path = tmp_path / f"harness_end_{end_room}_{end_x}_{end_y}.asm"
    xex_path = tmp_path / f"harness_end_{end_room}_{end_x}_{end_y}.xex"
    lab_path = tmp_path / f"harness_end_{end_room}_{end_x}_{end_y}.lab"

    # Extract only pickup_compute_hero_box + game_check_end_reached via minimal harness
    src = "\n".join(
        [
            f"    icl '{(ROOT_DIR / 'hardware.asm').as_posix()}'",
            "ROOM_WIDTH              = 40",
            "ROOM_HEIGHT             = 24",
            "PLAYFIELD_WIDTH_CC      = ROOM_WIDTH * 4",
            "PLAYFIELD_TOP_PMG_Y     = 37",
            "PLAYFIELD_HEIGHT        = ROOM_HEIGHT * 8",
            "PLAYFIELD_BOTTOM_PMG_Y  = PLAYFIELD_TOP_PMG_Y + PLAYFIELD_HEIGHT",
            "HERO_SPRITE_WIDTH_CC    = 8",
            "HERO_SPRITE_HEIGHT      = 24",
            "HERO_COLLISION_WIDTH_CC = 8",
            "HERO_TOP_TO_PF_BOTTOM   = PLAYFIELD_TOP_PMG_Y - HERO_SPRITE_HEIGHT",
            "HERO_ENERGY_MAX         = 100",
            "PICKUP_COUNT            = 0",
            "PICKUP_BITMAP_CAP       = 1",
            "PICKUP_KIND_BLOCKABLE   = $04",
            "PICKUP_KIND_ENERGY      = $01",
            "PICKUP_KIND_AMMO        = $02",
            f"END_ROOM                = {end_room}",
            f"END_X                   = {end_x}",
            f"END_Y                   = {end_y}",
            "zp_hero_x               = $80",
            "zp_hero_y               = $81",
            "cur_room_id             = $3499",
            "hazard_timer            = $33ED",
            "hazard_enemy_timer      = $33FF",
            "pickup_hx1              = $33EF",
            "pickup_hx2              = $33F0",
            "pickup_hy1              = $33F1",
            "pickup_hy2              = $33F2",
            "pickup_took_flag        = $33F3",
            "pickup_end_idx          = $33F4",
            "pickup_tmp              = $33F5",
            "pickup_collected_bits   = $349A",
            "rect_x                  = $3520",
            "rect_y                  = $3521",
            "rect_w                  = $3522",
            "rect_h                  = $3523",
            "    org $2000",
            "pickup_x1: dta 0",
            "pickup_x2: dta 0",
            "pickup_y1: dta 0",
            "pickup_y2: dta 0",
            "pickup_kind: dta 0",
            "pickup_amount: dta 0",
            "room_pickup_start: dta 0",
            "room_pickup_count: dta 0",
            "status_energy_dec: rts",
            "status_energy_add: rts",
            "status_ammo_add: rts",
            "status_draw_keys: rts",
            "room_redraw_rect: rts",
            "pickup_is_collected: clc",
            "    rts",
            "pickup_mark_collected: rts",
            f"    icl '{(ROOT_DIR / 'engine/pickups.asm').as_posix()}'",
            ".proc game_check_end_reached",
            "    lda #END_ROOM",
            "    beq @not_reached",
            "    cmp cur_room_id",
            "    bne @not_reached",
            "    jsr pickup_compute_hero_box",
            "    bcc @not_reached",
            "    lda pickup_hx1",
            "    cmp #(END_X * 4 + 4)",
            "    bcs @not_reached",
            "    lda #(END_X * 4)",
            "    cmp pickup_hx2",
            "    bcs @not_reached",
            "    lda pickup_hy1",
            "    cmp #(END_Y * 8 + 8)",
            "    bcs @not_reached",
            "    lda #(END_Y * 8)",
            "    cmp pickup_hy2",
            "    bcs @not_reached",
            "    sec",
            "    rts",
            "@not_reached",
            "    clc",
            "    rts",
            ".endp",
        ]
    )
    asm_path.write_text(src, encoding="utf-8")
    proc = subprocess.run(
        [str(mads), str(asm_path), f"-o:{xex_path}", f"-t:{lab_path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"MADS failed:\n{proc.stdout}\n{proc.stderr}"
    mem = bytearray(65536)
    _load_xex(xex_path, mem)
    labels = _parse_labels(lab_path)
    return MPU(memory=mem), mem, labels


def test_py65_end_position_overlap_and_disabled(tmp_path: Path) -> None:
    """Verify exact AABB overlap logic for (END_ROOM, END_X, END_Y) and END_ROOM=0 disabled."""
    # Target end cell: room 2, cell (10, 12) -> X in [40, 44), Y in [96, 104)
    mpu, mem, lab = _assemble_end_check_harness(tmp_path, end_room=2, end_x=10, end_y=12)

    def check(room: int, hx: int, hy_pmg: int) -> bool:
        mem[lab["CUR_ROOM_ID"]] = room
        mem[lab["ZP_HERO_X"]] = hx
        mem[lab["ZP_HERO_Y"]] = hy_pmg
        _run_sub(mpu, lab["GAME_CHECK_END_REACHED"])
        return bool(mpu.p & mpu.CARRY)

    # Hero box: [hx, hx+8) x [hy_pmg-37, hy_pmg-13)
    # Standing with feet at cell row 12 bottom (hy2 = 104 -> hy_pmg = 117): hy in [80, 104)
    # 1. Wrong room -> False even at exact coordinates
    assert check(1, 40, 117) is False
    # 2. Right room, exact overlap -> True
    assert check(2, 40, 117) is True
    # 3. Adjacent left (hx+8 == 40 -> hx=32) -> strict overlap False; hx=33 -> True
    assert check(2, 32, 117) is False
    assert check(2, 33, 117) is True
    # 4. Adjacent right (hx == 44) -> False; hx=43 -> True
    assert check(2, 44, 117) is False
    assert check(2, 43, 117) is True
    # 5. Adjacent above (hy2 == 96 -> hy_pmg=109) -> False; hy_pmg=110 -> True
    assert check(2, 40, 109) is False
    assert check(2, 40, 110) is True
    # 6. Adjacent below (hy1 == 104 -> hy_pmg=141) -> False; hy_pmg=140 -> True
    assert check(2, 40, 141) is False
    assert check(2, 40, 140) is True

    # 7. END_ROOM = 0 (disabled) -> always False
    mpu0, mem0, lab0 = _assemble_end_check_harness(tmp_path, end_room=0, end_x=0, end_y=0)
    mem0[lab0["CUR_ROOM_ID"]] = 0
    mem0[lab0["ZP_HERO_X"]] = 0
    mem0[lab0["ZP_HERO_Y"]] = 37
    _run_sub(mpu0, lab0["GAME_CHECK_END_REACHED"])
    assert not bool(mpu0.p & mpu0.CARRY)


def test_real_xex_game_update_triggers_success_and_death_priority() -> None:
    """Verify real funky_koval.xex game_update transitions to STATE_GAME_OVER_SUCCESS on end reach (unless energy==0)."""
    xex_path = ROOT_DIR / "funky_koval.xex"
    lab_path = ROOT_DIR / "gen" / "main.lab"
    assert xex_path.exists() and lab_path.exists()

    labels = _parse_labels(lab_path)
    assert "END_ROOM" in labels and "END_X" in labels and "END_Y" in labels
    assert "GAME_CHECK_END_REACHED" in labels

    def boot_game() -> tuple[MPU, bytearray]:
        mem = bytearray(65536)
        _load_xex(xex_path, mem)
        mpu = MPU(memory=mem)
        mpu.reset()
        mem[0xD300] = 0x0F  # PORTA centre
        mem[0xD010] = 0x01  # TRIG0 released
        mem[0xD01F] = 0x07  # CONSOL none
        _run_sub(mpu, labels["INPUT_INIT"])
        mem[labels["ZP_CURRENT_STATE"]] = labels["STATE_GAME"]
        mem[labels["ZP_NEXT_STATE"]] = labels["STATE_GAME"]
        _run_sub(mpu, labels["GAME_ENTER"])
        for _ in range(30):
            _run_sub(mpu, labels["GAME_UPDATE"])
            if mem[labels["ZP_HERO_STATE"]] == labels["HERO_STATE_STANDING"]:
                break
        return mpu, mem

    # Stub game_check_end_reached in RAM to return SEC; RTS (reached) and verify game_update -> SUCCESS
    mpu, mem = boot_game()
    addr = labels["GAME_CHECK_END_REACHED"]
    mem[addr] = 0x38      # SEC
    mem[addr + 1] = 0x60  # RTS
    _run_sub(mpu, labels["GAME_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_SUCCESS"]

    # If hero_energy == 0 on the same frame as reaching end -> FAILURE takes priority over SUCCESS
    mpu2, mem2 = boot_game()
    mem2[addr] = 0x38      # SEC
    mem2[addr + 1] = 0x60  # RTS
    mem2[labels["HERO_ENERGY"]] = 0
    _run_sub(mpu2, labels["GAME_UPDATE"])
    assert mem2[labels["ZP_NEXT_STATE"]] == labels["STATE_GAME_OVER_FAILURE"]
