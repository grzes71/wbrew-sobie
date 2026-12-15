"""Unit and py65 emulation tests for the ANTIC Mode 2 Game Over Success screen."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from py65.devices.mpu6502 import MPU

from scripts.compile_gameover_success import (
    ANTIC2_HEIGHT,
    ANTIC2_SCREEN_SIZE,
    ANTIC2_WIDTH,
    CHARSET_BYTES,
    GameOverSuccessCompileError,
    compile_gameover_success,
    generate_charset_asm,
    generate_data_asm,
    validate_antic2_png,
    validate_charset_placement,
)
from scripts.compile_title_screen import rle_decompress
from tests.test_engine import LAB_PATH, ROOT_DIR, XEX_PATH, load_xex, parse_labels, run_subroutine

GEN_DIR = ROOT_DIR / "gen"
CHARSET_BIN_PATH = GEN_DIR / "gameover_success_charset.bin"
SCREEN_BIN_PATH = GEN_DIR / "gameover_success_screen.bin"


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
    assert "gameover_success_rle" in data_asm
    assert ":23 dta DL_MODE_2" in data_asm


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


def test_generate_asm_helpers_emit_valid_guards() -> None:
    """generate_charset_asm and generate_data_asm emit exact bounds and display-list guards."""
    cs = generate_charset_asm("gen/foo.bin", charset_org=0x4C00, charset_limit=0x5000, glyph_count=128)
    assert "org $4C00" in cs
    assert ".if * > $5000" in cs
    assert "ins 'gen/foo.bin'" in cs

    data = generate_data_asm(b"\x01\x00\x00", raw_size=960, pixel_error_pct=1.25)
    assert "GAMEOVER_SUCCESS_SCREEN_SIZE = 960" in data
    assert "dta DL_MODE_2 | DL_LMS, a(SCREEN_VRAM)" in data
    assert "dta $01, $00, $00" in data


# ------------------------------------------------------------------------------
# 2. Live XEX + py65 emulation tests (ground truth derived dynamically from gen/)
# ------------------------------------------------------------------------------


def test_gameover_success_charset_placement_and_bytes(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify gameover_success_charset sits 1 KB aligned at $4C00..$4FFF and matches charset.bin."""
    _, mem, labels = emu
    assert CHARSET_BIN_PATH.exists(), f"Missing {CHARSET_BIN_PATH}; run 'make all' first."
    expected_charset = CHARSET_BIN_PATH.read_bytes()
    assert len(expected_charset) == CHARSET_BYTES

    cs_addr = labels["GAMEOVER_SUCCESS_CHARSET"]
    assert (cs_addr & 0x03FF) == 0, f"GAMEOVER_SUCCESS_CHARSET (${cs_addr:04X}) must be 1 KB aligned"
    assert cs_addr >= labels["TITLE_CHARSET_2"] + CHARSET_BYTES
    assert cs_addr + CHARSET_BYTES <= 0x5000
    assert bytes(mem[cs_addr : cs_addr + CHARSET_BYTES]) == expected_charset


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

    # 4. Display List points to gameover_success_dlist (1 KB-safe, 40x24 ANTIC Mode 2, no DLI)
    dlist = labels["GAMEOVER_SUCCESS_DLIST"]
    dlist_len = labels["GAMEOVER_SUCCESS_DLIST_LEN"]
    assert dlist_len == 32
    assert (dlist & 0xFC00) == ((dlist + dlist_len - 1) & 0xFC00)
    assert mem[labels["SDLSTL"]] == (dlist & 0xFF)
    assert mem[labels["SDLSTH"]] == ((dlist >> 8) & 0xFF)
    assert mem[labels["DLISTL"]] == (dlist & 0xFF)
    assert mem[labels["DLISTH"]] == ((dlist >> 8) & 0xFF)

    assert list(mem[dlist : dlist + 3]) == [labels["DL_BLANK8"]] * 3
    assert mem[dlist + 3] == (labels["DL_MODE_2"] | labels["DL_LMS"])
    assert mem[dlist + 4] == (vram & 0xFF)
    assert mem[dlist + 5] == ((vram >> 8) & 0xFF)
    assert list(mem[dlist + 6 : dlist + 29]) == [labels["DL_MODE_2"]] * 23
    assert mem[dlist + 29] == labels["DL_JVB"]
    assert mem[dlist + 30] == (dlist & 0xFF)
    assert mem[dlist + 31] == ((dlist >> 8) & 0xFF)

    # 5. Playfield DMA enabled ($22), VBI only ($40), PMG disabled, POKEY silent, ZP VBI flags cleared
    assert mem[labels["SDMCTL"]] == 0x22
    assert mem[labels["DMACTL"]] == 0x22
    assert mem[labels["NMIEN"]] == 0x40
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


def test_gameover_success_update_and_return_to_title_preserves_charsets(
    emu: tuple[MPU, bytearray, dict[str, int]],
) -> None:
    """Verify gameover_success_update waits for FIRE and returning to TITLE preserves all charsets."""
    mpu, mem, labels = emu
    title_cs0 = bytes(mem[labels["TITLE_CHARSET_0"] : labels["TITLE_CHARSET_0"] + CHARSET_BYTES])
    title_cs1 = bytes(mem[labels["TITLE_CHARSET_1"] : labels["TITLE_CHARSET_1"] + CHARSET_BYTES])
    title_cs2 = bytes(mem[labels["TITLE_CHARSET_2"] : labels["TITLE_CHARSET_2"] + CHARSET_BYTES])
    go_cs = bytes(mem[labels["GAMEOVER_SUCCESS_CHARSET"] : labels["GAMEOVER_SUCCESS_CHARSET"] + CHARSET_BYTES])

    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_ENTER"])

    # No FIRE -> stays in current state (zp_next_state untouched)
    mem[labels["ZP_NEXT_STATE"]] = labels["STATE_NONE"]
    mem[labels["ZP_FIRE_PRESSED"]] = 0
    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_NONE"]

    # FIRE pressed -> requests STATE_TITLE_SCREEN
    mem[labels["ZP_FIRE_PRESSED"]] = 1
    run_subroutine(mpu, labels["GAMEOVER_SUCCESS_UPDATE"])
    assert mem[labels["ZP_NEXT_STATE"]] == labels["STATE_TITLE_SCREEN"]

    # Entering TITLE_SCREEN afterwards must leave all charsets untouched
    run_subroutine(mpu, labels["TITLE_ENTER"])
    assert bytes(mem[labels["TITLE_CHARSET_0"] : labels["TITLE_CHARSET_0"] + CHARSET_BYTES]) == title_cs0
    assert bytes(mem[labels["TITLE_CHARSET_1"] : labels["TITLE_CHARSET_1"] + CHARSET_BYTES]) == title_cs1
    assert bytes(mem[labels["TITLE_CHARSET_2"] : labels["TITLE_CHARSET_2"] + CHARSET_BYTES]) == title_cs2
    assert bytes(mem[labels["GAMEOVER_SUCCESS_CHARSET"] : labels["GAMEOVER_SUCCESS_CHARSET"] + CHARSET_BYTES]) == go_cs
