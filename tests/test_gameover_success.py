"""Unit and py65 emulation tests for the ANTIC Mode 2 Game Over Success screen."""

from __future__ import annotations

from pathlib import Path
import json

import numpy as np
import pytest
from PIL import Image
from py65.devices.mpu6502 import MPU

from scripts.compile_gameover_success import (
    ANTIC2_COLS,
    ANTIC2_HEIGHT,
    ANTIC2_SCREEN_SIZE,
    ANTIC2_WIDTH,
    CHARSET_BYTES,
    GameOverSuccessCompileError,
    compile_gameover_success,
    compile_gameover_success_text,
    generate_charset_asm,
    generate_data_asm,
    validate_antic2_png,
    validate_charset_placement,
)
from scripts.compile_intro import INTRO_SPACE_CODE, POLISH_CHAR_MAP, encode_intro_char
from scripts.compile_title_screen import rle_decompress
from tests.test_engine import (
    CHBASE,
    LAB_PATH,
    ROOT_DIR,
    VDSLST,
    XEX_PATH,
    load_xex,
    parse_labels,
    run_interrupt_handler,
    run_subroutine,
)

GEN_DIR = ROOT_DIR / "gen"
CHARSET_BIN_PATH = GEN_DIR / "gameover_success_charset.bin"
SCREEN_BIN_PATH = GEN_DIR / "gameover_success_screen.bin"
TEXT_BIN_PATH = GEN_DIR / "gameover_success_text.bin"
MUSIC_BIN_PATH = GEN_DIR / "gameover_success_music.bin"


def _make_indexed_png(path: Path, pixels: np.ndarray, palette: list[int] | None = None) -> Path:
    """Write a synthetic indexed (mode 'P') PNG for unit testing."""
    img = Image.fromarray(pixels.astype(np.uint8), mode="P")
    pal = palette if palette is not None else [0, 0, 0, 255, 255, 255]
    img.putpalette(pal + [0] * (768 - len(pal)))
    img.save(path)
    return path


def _make_synthetic_antic2_art() -> np.ndarray:
    """Create a deterministic 320x192 1-bit test image with <= 8 distinct 8x8 tile patterns."""
    arr = np.zeros((ANTIC2_HEIGHT, ANTIC2_WIDTH), dtype=np.uint8)
    # Checkerboard band, horizontal stripes, vertical bars, and diagonal band
    arr[0:64, :] = ((np.arange(64)[:, None] // 8 + np.arange(ANTIC2_WIDTH)[None, :] // 8) % 2)
    arr[64:128, :] = (np.arange(64)[:, None] % 2)
    arr[128:192, :] = (np.arange(ANTIC2_WIDTH)[None, :] % 4 < 2).astype(np.uint8)
    return arr


@pytest.fixture()
def emu() -> tuple[MPU, bytearray, dict[str, int]]:
    """Fresh 64K RAM + MPU loaded with the built XEX and symbol table."""
    mem = bytearray(65536)
    load_xex(XEX_PATH, mem)
    labels = parse_labels(LAB_PATH)
    mpu = MPU(memory=mem)
    mpu.reset()
    return mpu, mem, labels


# ------------------------------------------------------------------------------
# 1. Compiler unit tests (synthetic inputs, independent of live production PNG)
# ------------------------------------------------------------------------------


def test_validate_antic2_png_rejects_invalid_inputs(tmp_path: Path) -> None:
    """Compiler rejects missing, non-indexed, wrong-sized, and >2-color PNGs."""
    with pytest.raises(GameOverSuccessCompileError, match="not found"):
        validate_antic2_png(tmp_path / "missing.png")

    rgb_path = tmp_path / "rgb.png"
    Image.new("RGB", (ANTIC2_WIDTH, ANTIC2_HEIGHT), (0, 0, 0)).save(rgb_path)
    with pytest.raises(GameOverSuccessCompileError, match="indexed PNG"):
        validate_antic2_png(rgb_path)

    bad_size = _make_indexed_png(tmp_path / "small.png", np.zeros((160, 192), dtype=np.uint8))
    with pytest.raises(GameOverSuccessCompileError, match="320x192"):
        validate_antic2_png(bad_size)

    bad_vals = np.zeros((ANTIC2_HEIGHT, ANTIC2_WIDTH), dtype=np.uint8)
    bad_vals[0, 0] = 2
    bad_colors = _make_indexed_png(
        tmp_path / "three_colors.png",
        bad_vals,
        palette=[0, 0, 0, 128, 128, 128, 255, 255, 255],
    )
    with pytest.raises(GameOverSuccessCompileError, match="0..1"):
        validate_antic2_png(bad_colors)


def test_validate_charset_placement_checks_alignment_and_bounds() -> None:
    """Charset placement enforces >= $0400, 1 KB alignment, and upper limit."""
    validate_charset_placement(0x4C00, 0x5000)

    with pytest.raises(GameOverSuccessCompileError, match=">= \\$0400"):
        validate_charset_placement(0x0000, 0x5000)

    with pytest.raises(GameOverSuccessCompileError, match="1 KB aligned"):
        validate_charset_placement(0x4D00, 0x5200)

    with pytest.raises(GameOverSuccessCompileError, match="exceeds limit"):
        validate_charset_placement(0x4C00, 0x4F00)


def test_compile_gameover_success_synthetic_determinism_and_padding(tmp_path: Path) -> None:
    """Synthetic ANTIC 2 art compiles deterministically, pads <128 glyphs to 1024 B, and round-trips RLE."""
    png_path = _make_indexed_png(tmp_path / "art.png", _make_synthetic_antic2_art())

    gen_a = tmp_path / "gen_a"
    res_a = compile_gameover_success(
        image_path=png_path,
        gen_dir=gen_a,
        charset_asm_path=gen_a / "cs.asm",
        data_asm_path=gen_a / "data.asm",
        glyphs=16,
        metric_name="hamming",
        glyph_grid=None,
        restarts=1,
        seed=0,
    )

    gen_b = tmp_path / "gen_b"
    res_b = compile_gameover_success(
        image_path=png_path,
        gen_dir=gen_b,
        charset_asm_path=gen_b / "cs.asm",
        data_asm_path=gen_b / "data.asm",
        glyphs=16,
        metric_name="hamming",
        glyph_grid=None,
        restarts=1,
        seed=0,
    )

    # Exact determinism with fixed seed
    assert res_a.charset_bytes == res_b.charset_bytes
    assert res_a.screen_bytes == res_b.screen_bytes
    assert res_a.rle_bytes == res_b.rle_bytes

    # Hardware constraints: 1024 B padded charset, 960 B screen codes (0..15 or inverted 128..143), lossless RLE
    assert len(res_a.charset_bytes) == CHARSET_BYTES
    assert res_a.charset_bytes[16 * 8 :] == b"\x00" * (CHARSET_BYTES - 16 * 8)
    assert len(res_a.screen_bytes) == ANTIC2_SCREEN_SIZE
    assert all((b & 0x7F) < 16 for b in res_a.screen_bytes)
    assert rle_decompress(res_a.rle_bytes) == list(res_a.screen_bytes)
    assert res_a.pixel_error_pct == 0.0

    # Emitted ASM contains required alignment, overflow guards, and labels
    cs_asm = (gen_a / "cs.asm").read_text(encoding="utf-8")
    data_asm = (gen_a / "data.asm").read_text(encoding="utf-8")
    assert "org $4C00" in cs_asm
    assert "gameover_success_charset" in cs_asm
    assert "(gameover_success_charset & $03FF) <> 0" in cs_asm
    assert "gameover_success_dlist" in data_asm
    assert "gameover_success_text" in data_asm
    assert "gameover_success_rle" in data_asm
    assert ":22 dta DL_MODE_2" in data_asm
    assert "dta DL_MODE_2 | DL_DLI" in data_asm
    assert "dta DL_MODE_2 | DL_LMS, a(gameover_success_text)" in data_asm


def test_compile_gameover_success_glyph_grid_2x2_and_validation(tmp_path: Path) -> None:
    """glyph_grid='2x2' enforces 2x2 fat-pixel glyphs and rejects invalid grid specs."""
    png_path = _make_indexed_png(tmp_path / "art.png", _make_synthetic_antic2_art())
    gen_dir = tmp_path / "gen_grid"

    res = compile_gameover_success(
        image_path=png_path,
        gen_dir=gen_dir,
        charset_asm_path=gen_dir / "cs.asm",
        data_asm_path=gen_dir / "data.asm",
        glyphs=16,
        metric_name="hamming",
        glyph_grid="2x2",
        restarts=2,
        seed=0,
    )

    # Every 8-byte glyph must consist of 2x2 fat pixels: row pairs equal & bit pairs equal
    for g in range(res.glyph_count):
        glyph_bytes = res.charset_bytes[g * 8 : (g + 1) * 8]
        for row in range(0, 8, 2):
            assert glyph_bytes[row] == glyph_bytes[row + 1]
            b = glyph_bytes[row]
            for shift in (6, 4, 2, 0):
                pair = (b >> shift) & 0x03
                assert pair in (0x00, 0x03)

    with pytest.raises(GameOverSuccessCompileError, match="Invalid --glyph-grid"):
        compile_gameover_success(
            image_path=png_path,
            gen_dir=tmp_path / "gen_bad",
            charset_asm_path=tmp_path / "bad_cs.asm",
            data_asm_path=tmp_path / "bad_data.asm",
            glyphs=16,
            glyph_grid="3x3",
            restarts=1,
        )


def test_compile_gameover_success_text_encoding_and_validation() -> None:
    """Caption compiler centers text, maps Polish letters to title_charset_2, and rejects invalid inputs."""
    encoded = compile_gameover_success_text("udało się!")
    assert len(encoded) == ANTIC2_COLS
    pad = (ANTIC2_COLS - len("udało się!")) // 2
    assert list(encoded[:pad]) == [INTRO_SPACE_CODE] * pad
    assert encoded[pad + 3] == POLISH_CHAR_MAP["Ł"]
    assert encoded[pad + 8] == POLISH_CHAR_MAP["Ę"]
    assert encoded[pad + 9] == encode_intro_char("!")

    with pytest.raises(GameOverSuccessCompileError, match="empty"):
        compile_gameover_success_text("   \n  ")

    with pytest.raises(GameOverSuccessCompileError, match="single line"):
        compile_gameover_success_text("LINE 1\nLINE 2")

    with pytest.raises(GameOverSuccessCompileError, match="exceeds 40"):
        compile_gameover_success_text("A" * 41)

    with pytest.raises(GameOverSuccessCompileError, match="Unsupported character"):
        compile_gameover_success_text("TEST ~")


def test_generate_asm_helpers_emit_valid_guards() -> None:
    """generate_charset_asm and generate_data_asm emit exact bounds and display-list guards."""
    cs = generate_charset_asm("gen/foo.bin", charset_org=0x4C00, charset_limit=0x5000, glyph_count=128)
    assert "org $4C00" in cs
    assert ".if * > $5000" in cs
    assert "ins 'gen/foo.bin'" in cs

    data = generate_data_asm(
        b"\x01\x00\x00",
        bytes([INTRO_SPACE_CODE] * ANTIC2_COLS),
        raw_size=960,
        pixel_error_pct=1.25,
    )
    assert "GAMEOVER_SUCCESS_SCREEN_SIZE = 960" in data
    assert "dta DL_MODE_2 | DL_LMS, a(SCREEN_VRAM)" in data
    assert "dta DL_MODE_2 | DL_DLI" in data
    assert "dta DL_BLANK4" in data
    assert "dta DL_MODE_2 | DL_LMS, a(gameover_success_text)" in data
    assert "dta $01, $00, $00" in data


# ------------------------------------------------------------------------------
# 2. Live XEX + py65 emulation tests (ground truth derived dynamically from gen/)
# ------------------------------------------------------------------------------


def test_gameover_success_charset_placement_and_bytes(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Charset + music are LZB-packed in the XEX and unpacked by gameover_success_enter
    into the low scene buffer ($0800..$0FFF), which is not part of the XEX image."""
    mpu, mem, labels = emu
    assert CHARSET_BIN_PATH.exists(), f"Missing {CHARSET_BIN_PATH}; run 'make all' first."
    expected_charset = CHARSET_BIN_PATH.read_bytes()
    assert len(expected_charset) == CHARSET_BYTES
    expected_music = MUSIC_BIN_PATH.read_bytes()

    cs_addr = labels["GAMEOVER_SUCCESS_CHARSET"]
    song = labels["GAMEOVER_SUCCESS_SONG_DATA"]
    assert (cs_addr & 0x03FF) == 0, f"GAMEOVER_SUCCESS_CHARSET (${cs_addr:04X}) must be 1 KB aligned"
    assert labels["SCENE_BUF"] <= cs_addr and cs_addr + CHARSET_BYTES <= song
    assert song + len(expected_music) <= labels["SCENE_BUF_END"] <= labels["SCREEN_VRAM"]
    assert not any(mem[cs_addr : labels["SCENE_BUF_END"]]), "scene buffer must not be loaded by the XEX"

    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_ENTER"], max_steps=2_000_000)
    assert bytes(mem[cs_addr : cs_addr + CHARSET_BYTES]) == expected_charset
    assert bytes(mem[song : song + len(expected_music)]) == expected_music


def test_gameover_success_enter_sets_antic2_graphics_and_decompresses_vram(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify gameover_success_enter decompresses 960 B screen map and configures ANTIC 2 hardware cleanly."""
    mpu, mem, labels = emu
    assert SCREEN_BIN_PATH.exists(), f"Missing {SCREEN_BIN_PATH}; run 'make all' first."
    expected_screen = list(SCREEN_BIN_PATH.read_bytes())
    assert len(expected_screen) == ANTIC2_SCREEN_SIZE
    assert all(0 <= code <= 255 for code in expected_screen)

    # Pollute VRAM, colors, charset, PMG, POKEY, and VBI flags to verify full clean reset
    vram = labels["SCREEN_VRAM"]
    for i in range(ANTIC2_SCREEN_SIZE):
        mem[vram + i] = (i ^ 0xA5) & 0xFF
    mem[labels["COLOR1"]] = 0x55
    mem[labels["COLOR2"]] = 0x55
    mem[labels["COLOR4"]] = 0x55
    mem[labels["CHBAS"]] = 0xE0
    mem[labels["CHACT"]] = 0x00
    mem[labels["CHACTL"]] = 0x00
    mem[labels["GRACTL"]] = 0x03
    mem[labels["AUDC1"]] = 0xAF
    mem[labels["AUDC4"]] = 0xAF
    mem[labels["ZP_ANIM_ACTIVE"]] = 1
    mem[labels["ZP_ANIM_PENDING"]] = 1
    mem[labels["ZP_EN_VBI_ACTIVE"]] = 1
    mem[labels["ZP_EN_VBI_DIRTY"]] = 1
    mem[labels["ZP_DLI_IDX"]] = 7
    mem[labels["VVBLKD"]] = 0x34
    mem[labels["VVBLKD"] + 1] = 0x12

    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_ENTER"])

    # 1. 6502 rle_decompress matches trained screen map byte-for-byte across all 960 cells
    actual_vram = list(mem[vram : vram + ANTIC2_SCREEN_SIZE])
    assert actual_vram == expected_screen

    # 2. ANTIC Mode 2 palette (shadows + GTIA hardware registers)
    assert mem[labels["COLOR4"]] == labels["GAMEOVER_SUCCESS_COLBK"]
    assert mem[labels["COLBK"]] == labels["GAMEOVER_SUCCESS_COLBK"]
    assert mem[labels["COLOR2"]] == labels["GAMEOVER_SUCCESS_COLPF2"]
    assert mem[labels["COLPF2"]] == labels["GAMEOVER_SUCCESS_COLPF2"]
    assert mem[labels["COLOR1"]] == labels["GAMEOVER_SUCCESS_COLPF1"]
    assert mem[labels["COLPF1"]] == labels["GAMEOVER_SUCCESS_COLPF1"]

    # 3. Charset points to gameover_success_charset ($4C00) with inverse video enabled ($02)
    expected_chbase = (labels["GAMEOVER_SUCCESS_CHARSET"] >> 8) & 0xFF
    assert mem[labels["CHBAS"]] == expected_chbase
    assert mem[labels["CHBASE"]] == expected_chbase
    assert mem[labels["CHACT"]] == 0x02
    assert mem[labels["CHACTL"]] == 0x02

    # 4. Display List points to gameover_success_dlist (1 KB-safe, shifted up, 24x ANTIC 2 + DLI + BLANK4 + caption)
    dlist = labels["GAMEOVER_SUCCESS_DLIST"]
    dlist_len = labels["GAMEOVER_SUCCESS_DLIST_LEN"]
    text_addr = labels["GAMEOVER_SUCCESS_TEXT"]
    assert dlist_len == 35
    assert (dlist & 0xFC00) == ((dlist + dlist_len - 1) & 0xFC00)
    assert (text_addr & 0xF000) == ((text_addr + ANTIC2_COLS - 1) & 0xF000)
    assert mem[labels["SDLSTL"]] == (dlist & 0xFF)
    assert mem[labels["SDLSTH"]] == ((dlist >> 8) & 0xFF)
    assert mem[labels["DLISTL"]] == (dlist & 0xFF)
    assert mem[labels["DLISTH"]] == ((dlist >> 8) & 0xFF)

    expected_dlist = (
        [labels["DL_BLANK8"]] * 2
        + [labels["DL_MODE_2"] | labels["DL_LMS"], vram & 0xFF, (vram >> 8) & 0xFF]
        + [labels["DL_MODE_2"]] * 22
        + [labels["DL_MODE_2"] | labels["DL_DLI"]]
        + [labels["DL_BLANK4"]]
        + [labels["DL_MODE_2"] | labels["DL_LMS"], text_addr & 0xFF, (text_addr >> 8) & 0xFF]
        + [labels["DL_JVB"], dlist & 0xFF, (dlist >> 8) & 0xFF]
    )
    assert list(mem[dlist : dlist + dlist_len]) == expected_dlist

    # Caption bytes in XEX match compiled texts/game-over-success.txt
    assert TEXT_BIN_PATH.exists(), f"Missing {TEXT_BIN_PATH}; run 'make all' first."
    expected_text = list(TEXT_BIN_PATH.read_bytes())
    assert len(expected_text) == ANTIC2_COLS
    assert list(mem[text_addr : text_addr + ANTIC2_COLS]) == expected_text

    # 5. Playfield DMA enabled ($22), VBI + DLI ($C0), VDSLST installed, PMG disabled, POKEY silent
    assert mem[labels["SDMCTL"]] == 0x22
    assert mem[labels["DMACTL"]] == 0x22
    assert mem[labels["NMIEN"]] == 0xC0
    vdslst_ptr = mem[VDSLST] | (mem[VDSLST + 1] << 8)
    assert vdslst_ptr == labels["GAMEOVER_SUCCESS_DLI_HANDLER"]
    assert mem[labels["GRACTL"]] == 0x00
    assert mem[labels["AUDC1"]] == 0x00
    assert mem[labels["AUDC2"]] == 0x00
    assert mem[labels["AUDC3"]] == 0x00
    assert mem[labels["AUDC4"]] == 0x00
    assert mem[labels["ZP_ANIM_ACTIVE"]] == 0x00
    assert mem[labels["ZP_ANIM_PENDING"]] == 0x00
    assert mem[labels["ZP_EN_VBI_ACTIVE"]] == 0x00
    assert mem[labels["ZP_EN_VBI_DIRTY"]] == 0x00
    assert mem[labels["ZP_DLI_IDX"]] == 0x00
    vvblkd = mem[labels["VVBLKD"]] | (mem[labels["VVBLKD"] + 1] << 8)
    assert vvblkd == labels["XITVBV"]


def test_gameover_success_dli_switches_to_title_charset_2(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify gameover_success_dli_handler switches CHBASE to title_charset_2, preserves A/X/Y, and fits budget."""
    mpu, mem, labels = emu
    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_ENTER"])
    assert mem[CHBASE] == ((labels["GAMEOVER_SUCCESS_CHARSET"] >> 8) & 0xFF)

    mpu.a = 0xAA
    mpu.x = 0x55
    mpu.y = 0x33
    cycles = run_interrupt_handler(mpu, labels["GAMEOVER_SUCCESS_DLI_HANDLER"])
    assert cycles <= 35, f"DLI took {cycles} cycles, expected <= 35"
    assert mem[CHBASE] == ((labels["TITLE_CHARSET_2"] >> 8) & 0xFF)
    assert mpu.a == 0xAA
    assert mpu.x == 0x55
    assert mpu.y == 0x33


def test_gameover_success_update_and_return_to_title_preserves_charsets(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """gameover_success_update waits for FIRE; returning to TITLE re-unpacks the title
    charsets over the shared scene buffer and leaves the resident title_charset_2 intact."""
    mpu, mem, labels = emu
    title_cs0 = (GEN_DIR / "title_charset_0.fnt").read_bytes()
    title_cs1 = (GEN_DIR / "title_charset_1.fnt").read_bytes()
    title_cs2 = bytes(mem[labels["TITLE_CHARSET_2"] : labels["TITLE_CHARSET_2"] + CHARSET_BYTES])
    go_cs = CHARSET_BIN_PATH.read_bytes()

    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_ENTER"], max_steps=2_000_000)
    assert bytes(mem[labels["GAMEOVER_SUCCESS_CHARSET"] : labels["GAMEOVER_SUCCESS_CHARSET"] + CHARSET_BYTES]) == go_cs

    # No FIRE -> stays in current state (zp_next_state untouched)
    mem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_NONE"]

    # FIRE pressed -> requests STATE_TITLE_SCREEN
    mem[labels["ZP_FIRE_PRESSED"]] = 1
    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_TITLE_SCREEN"]

    # Entering TITLE_SCREEN afterwards restores the title charsets in the scene buffer
    run_subroutine(mpu, labels["TITLE_ENTER"], max_steps=2_000_000)
    assert bytes(mem[labels["TITLE_CHARSET_0"] : labels["TITLE_CHARSET_0"] + CHARSET_BYTES]) == title_cs0
    assert bytes(mem[labels["TITLE_CHARSET_1"] : labels["TITLE_CHARSET_1"] + CHARSET_BYTES]) == title_cs1
    assert bytes(mem[labels["TITLE_CHARSET_2"] : labels["TITLE_CHARSET_2"] + CHARSET_BYTES]) == title_cs2


def test_compile_music_label_prefix_rewrite() -> None:
    """Verify rewrite_asm_label_prefix rewrites song_data labels/refs and preserves comments."""
    from scripts.compile_music import rewrite_asm_label_prefix

    sample = (
        "; comment mentioning song_data stays untouched\n"
        "song_data:\n"
        "    .word song_data_instruments ; song_data ref in comment\n"
        "song_data_pat_0_ch1:\n"
        "    .byte $ff\n"
    )
    assert rewrite_asm_label_prefix(sample, "song_data") == sample

    rewritten = rewrite_asm_label_prefix(sample, "victory_song")
    assert "; comment mentioning song_data stays untouched\n" in rewritten
    assert "victory_song:\n" in rewritten
    assert "    .word victory_song_instruments ; song_data ref in comment\n" in rewritten
    assert "victory_song_pat_0_ch1:\n" in rewritten

    with pytest.raises(ValueError, match="Invalid MADS label prefix"):
        rewrite_asm_label_prefix(sample, "123-bad")


def test_gameover_success_music_playback(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify Game Over Success screen initializes, advances, and stops victory music cleanly."""
    from scripts.compile_music import load_arrangement_config

    mpu, mem, labels = emu

    arrangement_path = ROOT_DIR / "music" / "game-over-victory.arrangement.json"
    arrangement_raw = json.loads(arrangement_path.read_text(encoding="utf-8"))
    expected_audctl = int(arrangement_raw["arrangement"]["effective_audctl"])
    arr_cfg = load_arrangement_config(arrangement_path)
    assert arr_cfg.player_version == "v2"
    assert arr_cfg.channel_assignments == {
        int(ch): str(inst)
        for ch, inst in arrangement_raw["arrangement"]["channel_assignments"].items()
        if inst is not None
    }

    # 1. Enter Game Over Success -> initializes & starts gameover_success_song_data
    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_ENTER"])
    assert mem[labels["MUSIC_PLAYING"]] == 1
    assert mem[labels["AUDCTL_MODE"]] == expected_audctl
    song_addr = labels["GAMEOVER_SUCCESS_SONG_DATA"]
    assert song_addr != labels["SONG_DATA"]
    assert mem[labels["AUDCTL_MODE"]] == mem[song_addr + 1]
    assert mem[labels["SONG_PTR_LO"]] == (song_addr & 0xFF)
    assert mem[labels["SONG_PTR_HI"]] == ((song_addr >> 8) & 0xFF)

    # 2. Advance multiple frames without FIRE -> POKEY channels become active
    audc_addrs = [0xD201, 0xD203, 0xD205, 0xD207]
    mem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    for _ in range(8):
        run_subroutine(mpu, labels["GAMEOVER_SUCCESS_UPDATE"])

    assert mem[labels["MUSIC_PLAYING"]] == 1
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_NONE"]
    assert any(mem[addr] != 0 for addr in audc_addrs)

    # 3. Press FIRE -> stops music, silences POKEY, and requests STATE_TITLE_SCREEN
    mem[labels["ZP_FIRE_PRESSED"]] = 1
    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_TITLE_SCREEN"]
    assert mem[labels["MUSIC_PLAYING"]] == 0
    assert all(mem[addr] == 0 for addr in audc_addrs)

    # 4. Entering TITLE_SCREEN afterwards switches back to title song_data cleanly
    run_subroutine(mpu, labels["TITLE_ENTER"])
    title_song_addr = labels["SONG_DATA"]
    assert mem[labels["MUSIC_PLAYING"]] == 1
    assert mem[labels["SONG_PTR_LO"]] == (title_song_addr & 0xFF)
    assert mem[labels["SONG_PTR_HI"]] == ((title_song_addr >> 8) & 0xFF)
