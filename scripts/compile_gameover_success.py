#!/usr/bin/env python3
"""Compile Game Over Success PNG into ANTIC Mode 2 charset and RLE screen ASM via atari-charset-trainer."""

from __future__ import annotations

import argparse
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image

from dataset import Dataset
from exporter import export_all, save_model
from fit import fit_charset, parse_glyph_grid
from metrics import HammingMetric, InverseAwareMetric, PerceptualMetric
from simulator import run_simulation
from trainer import check_glyph_grid

# Allow running both as `python scripts/compile_gameover_success.py` and as `from scripts.compile_gameover_success import ...`
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from compile_intro import INTRO_SPACE_CODE, IntroCompileError, encode_intro_char  # noqa: E402
from compile_title_screen import format_dta_bytes, rle_compress, rle_decompress  # noqa: E402

ANTIC2_WIDTH = 320
ANTIC2_HEIGHT = 192
ANTIC2_COLS = ANTIC2_WIDTH // 8
ANTIC2_ROWS = ANTIC2_HEIGHT // 8
ANTIC2_SCREEN_SIZE = ANTIC2_COLS * ANTIC2_ROWS
CHARSET_BYTES = 1024
MAX_ANTIC2_GLYPHS = 128

DEFAULT_CHARSET_ORG = 0x4C00
DEFAULT_CHARSET_LIMIT = 0x5000


class GameOverSuccessCompileError(Exception):
    """Raised when Game Over Success asset validation or compilation fails."""


@dataclass(frozen=True)
class TrainedScreenResult:
    """Result of training a single ANTIC Mode 2 screen with atari-charset-trainer."""

    charset_bytes: bytes
    screen_bytes: bytes
    rle_bytes: bytes
    text_bytes: bytes
    glyph_count: int
    iterations: int
    pixel_error_pct: float


def compile_gameover_success_text(text: str) -> bytes:
    """Validate, center, and encode a single 1..40-char caption line for title_charset_2."""
    non_empty_lines = [line for line in text.splitlines() if line.strip()]
    if not non_empty_lines:
        raise GameOverSuccessCompileError("ERROR: Game Over Success caption text is empty.")
    if len(non_empty_lines) > 1:
        raise GameOverSuccessCompileError(
            f"ERROR: Game Over Success caption must be a single line, got {len(non_empty_lines)} lines."
        )

    line = non_empty_lines[0].strip(" ")
    if len(line) > ANTIC2_COLS:
        raise GameOverSuccessCompileError(
            f"ERROR: Caption length {len(line)} exceeds {ANTIC2_COLS} columns: {line!r}"
        )

    left_pad = (ANTIC2_COLS - len(line)) // 2
    right_pad = ANTIC2_COLS - left_pad - len(line)
    row_codes: list[int] = [INTRO_SPACE_CODE] * left_pad
    for col_idx, ch in enumerate(line):
        try:
            row_codes.append(encode_intro_char(ch))
        except IntroCompileError as exc:
            raise GameOverSuccessCompileError(
                f"ERROR: Caption col {col_idx + 1}: {exc}"
            ) from exc
    row_codes.extend([INTRO_SPACE_CODE] * right_pad)
    assert len(row_codes) == ANTIC2_COLS
    return bytes(row_codes)


def validate_antic2_png(image_path: Path) -> tuple[int, int]:
    """Validate that the input PNG is a 320x192 indexed image with 2 colors (indices 0..1)."""
    if not image_path.exists():
        raise GameOverSuccessCompileError(f"ERROR: Image file not found: {image_path}")

    try:
        with Image.open(image_path) as img:
            if img.mode != "P":
                raise GameOverSuccessCompileError(
                    f"ERROR: '{image_path}' must be an indexed PNG (mode 'P'), got '{img.mode}'."
                )
            width, height = img.size
            if width != ANTIC2_WIDTH or height != ANTIC2_HEIGHT:
                raise GameOverSuccessCompileError(
                    f"ERROR: '{image_path}' must be {ANTIC2_WIDTH}x{ANTIC2_HEIGHT} px for full-screen ANTIC 2, "
                    f"got {width}x{height}."
                )
            arr = np.asarray(img)
    except GameOverSuccessCompileError:
        raise
    except Exception as exc:
        raise GameOverSuccessCompileError(f"ERROR: Cannot open image '{image_path}': {exc}") from exc

    max_val = int(arr.max()) if arr.size else 0
    min_val = int(arr.min()) if arr.size else 0
    if min_val < 0 or max_val > 1:
        raise GameOverSuccessCompileError(
            f"ERROR: '{image_path}' pixel values must be in 0..1 for ANTIC 2, got {min_val}..{max_val}."
        )
    return width, height


def validate_charset_placement(charset_org: int, charset_limit: int) -> None:
    """Validate 1 KB alignment and segment bounds for the ANTIC 2 charset."""
    if charset_org < 0x0400:
        raise GameOverSuccessCompileError(
            f"ERROR: charset_org (${charset_org:04X}) must be >= $0400."
        )
    if (charset_org & 0x03FF) != 0:
        raise GameOverSuccessCompileError(
            f"ERROR: charset_org (${charset_org:04X}) must be 1 KB aligned ($0400 boundary)."
        )
    if charset_org + CHARSET_BYTES > charset_limit:
        raise GameOverSuccessCompileError(
            f"ERROR: Charset (${charset_org:04X}..${charset_org + CHARSET_BYTES - 1:04X}) "
            f"exceeds limit ${charset_limit:04X}."
        )


def train_antic2_screen(
    image_path: Path,
    work_dir: Path,
    *,
    glyphs: int = MAX_ANTIC2_GLYPHS,
    metric_name: str = "hamming",
    algorithm: str = "kmeans",
    refine: bool = True,
    inverse: bool = True,
    glyph_grid: str | None = "2x2",
    restarts: int = 5,
    seed: int = 0,
) -> TrainedScreenResult:
    """Run atari-charset-trainer in ANTIC 2 mode on a single PNG and return binary assets."""
    validate_antic2_png(image_path)

    if not (1 <= glyphs <= MAX_ANTIC2_GLYPHS):
        raise GameOverSuccessCompileError(
            f"ERROR: --glyphs must be in 1..{MAX_ANTIC2_GLYPHS} for ANTIC 2 hardware, got {glyphs}."
        )
    if metric_name not in ("hamming", "perceptual"):
        raise GameOverSuccessCompileError(
            f"ERROR: Unsupported metric '{metric_name}' (expected 'hamming' or 'perceptual')."
        )
    if algorithm not in ("kmeans", "kmedoids"):
        raise GameOverSuccessCompileError(
            f"ERROR: Unsupported algorithm '{algorithm}' (expected 'kmeans' or 'kmedoids')."
        )
    if restarts < 1:
        raise GameOverSuccessCompileError(f"ERROR: --restarts must be >= 1, got {restarts}.")

    glyph_grid_norm = None if glyph_grid in (None, "", "none", "NONE") else glyph_grid
    try:
        glyph_grid_cell = parse_glyph_grid(glyph_grid_norm)
    except ValueError as exc:
        raise GameOverSuccessCompileError(f"ERROR: Invalid --glyph-grid '{glyph_grid}': {exc}") from exc

    # Isolate the single target PNG so Dataset only trains on this screen
    if work_dir.exists():
        shutil.rmtree(work_dir)
    input_dir = work_dir / "input"
    out_dir = work_dir / "out"
    sim_dir = out_dir / "sim"
    input_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    staged_png = input_dir / image_path.name
    shutil.copy2(image_path, staged_png)

    np.random.seed(seed)
    ds = Dataset(str(input_dir), mode="antic2")
    try:
        check_glyph_grid(glyph_grid_cell, (8, ds.mode_spec.block_width))
    except ValueError as exc:
        raise GameOverSuccessCompileError(f"ERROR: Invalid --glyph-grid '{glyph_grid}': {exc}") from exc

    if metric_name == "perceptual":
        metric = PerceptualMetric(
            ds.colormap, ds.palette_size, pixel_aspect=ds.mode_spec.pixel_aspect
        )
    else:
        metric = HammingMetric()
    if inverse:
        metric = InverseAwareMetric(metric, ds.palette_size)
    metric_config = metric.config() if hasattr(metric, "config") else None

    trained_glyphs, iters = fit_charset(
        ds.blocks,
        metric,
        glyphs,
        algorithm=algorithm,
        refine=refine,
        palette_size=ds.palette_size,
        restarts=restarts,
        glyph_grid=glyph_grid_cell,
    )

    model_path = out_dir / "charset.model"
    save_model(
        str(model_path),
        trained_glyphs,
        ds.colormap,
        "antic2",
        algorithm,
        iters,
        {"total_blocks": len(ds.blocks)},
        metric_config=metric_config,
    )
    export_all(str(model_path), str(out_dir))
    run_simulation(str(input_dir), str(model_path), str(sim_dir))

    raw_charset = (out_dir / "charset.bin").read_bytes()
    if len(raw_charset) == 0 or len(raw_charset) > CHARSET_BYTES or (len(raw_charset) % 8) != 0:
        raise GameOverSuccessCompileError(
            f"ERROR: Invalid exported charset.bin size: {len(raw_charset)} bytes."
        )
    # Pad to full 1024-byte hardware charset slot if fewer than 128 glyphs were requested
    charset_bytes = raw_charset.ljust(CHARSET_BYTES, b"\x00")

    screen_bin_path = sim_dir / f"{image_path.stem}_screen.bin"
    screen_bytes = screen_bin_path.read_bytes()
    if len(screen_bytes) != ANTIC2_SCREEN_SIZE:
        raise GameOverSuccessCompileError(
            f"ERROR: Expected {ANTIC2_SCREEN_SIZE} screen bytes, got {len(screen_bytes)}."
        )
    if not inverse and any(b >= MAX_ANTIC2_GLYPHS for b in screen_bytes):
        raise GameOverSuccessCompileError(
            "ERROR: Exported ANTIC 2 screen map contains screen code >= 128 without --inverse."
        )

    rle_bytes = rle_compress(screen_bytes)
    if rle_decompress(rle_bytes) != list(screen_bytes):
        raise GameOverSuccessCompileError("ERROR: RLE round-trip verification failed.")

    recon_path = sim_dir / f"{image_path.stem}_reconstructed.png"
    with Image.open(image_path) as orig_img, Image.open(recon_path) as recon_img:
        orig_arr = np.asarray(orig_img)
        recon_arr = np.asarray(recon_img)
        pixel_error_pct = float((orig_arr != recon_arr).mean() * 100.0)

    return TrainedScreenResult(
        charset_bytes=charset_bytes,
        screen_bytes=screen_bytes,
        rle_bytes=rle_bytes,
        text_bytes=b"",
        glyph_count=len(raw_charset) // 8,
        iterations=iters,
        pixel_error_pct=pixel_error_pct,
    )


def generate_charset_asm(
    charset_bin_rel: str,
    *,
    charset_org: int = DEFAULT_CHARSET_ORG,
    charset_limit: int = DEFAULT_CHARSET_LIMIT,
    glyph_count: int = MAX_ANTIC2_GLYPHS,
) -> str:
    """Generate MADS assembly placing the 1 KB ANTIC Mode 2 charset at charset_org."""
    validate_charset_placement(charset_org, charset_limit)
    lines = [
        "; ==============================================================================",
        "; GEN/GAMEOVER_SUCCESS_CHARSET.ASM — Auto-generated ANTIC 2 Charset (DO NOT EDIT)",
        f"; Trained via atari-charset-trainer | Glyphs: {glyph_count} | Size: {CHARSET_BYTES} bytes",
        "; ==============================================================================",
        "",
        f"GAMEOVER_SUCCESS_GLYPH_COUNT = {glyph_count}",
        "",
        f"    .if * > ${charset_org:04X}",
        f'        .error "Preceding segment overflows into gameover_success_charset (${charset_org:04X})!"',
        "    .endif",
        "",
        f"    org ${charset_org:04X}",
        "gameover_success_charset",
        f"    ins '{charset_bin_rel}'",
        "",
        "    .if (gameover_success_charset & $03FF) <> 0",
        '        .error "gameover_success_charset must be 1 KB aligned!"',
        "    .endif",
        f"    .if (* - gameover_success_charset) <> ${CHARSET_BYTES:04X}",
        '        .error "gameover_success_charset must be exactly 1024 bytes!"',
        "    .endif",
        f"    .if * > ${charset_limit:04X}",
        f'        .error "gameover_success_charset overflows limit ${charset_limit:04X}!"',
        "    .endif",
        "",
    ]
    return "\n".join(lines)


def generate_data_asm(
    rle_bytes: bytes,
    text_bytes: bytes,
    *,
    raw_size: int = ANTIC2_SCREEN_SIZE,
    pixel_error_pct: float = 0.0,
) -> str:
    """Generate MADS assembly containing ANTIC Mode 2 Display List, bottom caption, and RLE screen map."""
    if len(text_bytes) != ANTIC2_COLS:
        raise GameOverSuccessCompileError(
            f"ERROR: Caption must be exactly {ANTIC2_COLS} bytes, got {len(text_bytes)}."
        )
    lines = [
        "; ==============================================================================",
        "; GEN/GAMEOVER_SUCCESS_DATA.ASM — Auto-generated ANTIC 2 Screen Data (DO NOT EDIT)",
        f"; Raw size: {raw_size} bytes | RLE compressed size: {len(rle_bytes)} bytes | Pixel error: {pixel_error_pct:.2f}%",
        "; Bottom caption: 1x ANTIC 2 row (title_charset_2 via DLI after row 23 + DL_BLANK4)",
        "; ==============================================================================",
        "",
        f"GAMEOVER_SUCCESS_COLS        = {ANTIC2_COLS}",
        f"GAMEOVER_SUCCESS_ROWS        = {ANTIC2_ROWS}",
        f"GAMEOVER_SUCCESS_SCREEN_SIZE = {raw_size}",
        "",
        "; --- ANTIC Mode 2 Game Over Success Display List (35 bytes, 1 KB safe) ---",
        "; Shifted up by 8 scanlines (2x DL_BLANK8 = 16 top blank lines) to fit",
        "; 24 artwork rows (192 lines) + DL_BLANK4 (4 lines) + 1 caption row (8 lines) = 220 lines.",
        "    .align $40",
        "gameover_success_dlist",
        "    dta DL_BLANK8, DL_BLANK8",
        "    dta DL_MODE_2 | DL_LMS, a(SCREEN_VRAM)",
        f"    :{ANTIC2_ROWS - 2} dta DL_MODE_2",
        "    dta DL_MODE_2 | DL_DLI",
        "    dta DL_BLANK4",
        "    dta DL_MODE_2 | DL_LMS, a(gameover_success_text)",
        "    dta DL_JVB, a(gameover_success_dlist)",
        "GAMEOVER_SUCCESS_DLIST_LEN   = * - gameover_success_dlist",
        "",
        "    .if ((gameover_success_dlist) & $FC00) <> ((gameover_success_dlist + GAMEOVER_SUCCESS_DLIST_LEN - 1) & $FC00)",
        "        .error 'gameover_success_dlist crosses 1KB ANTIC Display List boundary'",
        "    .endif",
        "",
        "; --- Bottom 40-column ANTIC 2 caption encoded for title_charset_2 ---",
        "gameover_success_text",
        format_dta_bytes(text_bytes),
        "",
        "    .if ((gameover_success_text) & $F000) <> ((gameover_success_text + GAMEOVER_SUCCESS_COLS - 1) & $F000)",
        "        .error 'gameover_success_text crosses 4KB ANTIC screen memory boundary'",
        "    .endif",
        "",
        f"; --- RLE-compressed {ANTIC2_COLS}x{ANTIC2_ROWS} ANTIC Mode 2 screen codes ({raw_size} bytes uncompressed) ---",
        "gameover_success_rle",
        format_dta_bytes(rle_bytes),
        "",
    ]
    return "\n".join(lines)


def compile_gameover_success(
    image_path: Path,
    gen_dir: Path,
    charset_asm_path: Path,
    data_asm_path: Path,
    *,
    text_path: Path | None = None,
    charset_org: int = DEFAULT_CHARSET_ORG,
    charset_limit: int = DEFAULT_CHARSET_LIMIT,
    glyphs: int = MAX_ANTIC2_GLYPHS,
    metric_name: str = "hamming",
    algorithm: str = "kmeans",
    refine: bool = True,
    inverse: bool = True,
    glyph_grid: str | None = "2x2",
    restarts: int = 5,
    seed: int = 0,
) -> TrainedScreenResult:
    """Train charset + screen map with atari-charset-trainer and emit binary + MADS ASM outputs."""
    validate_charset_placement(charset_org, charset_limit)

    if text_path is not None:
        if not text_path.exists():
            raise GameOverSuccessCompileError(f"ERROR: Caption text file not found: {text_path}")
        text_bytes = compile_gameover_success_text(text_path.read_text(encoding="utf-8-sig"))
    else:
        text_bytes = bytes([INTRO_SPACE_CODE] * ANTIC2_COLS)

    gen_dir.mkdir(parents=True, exist_ok=True)

    work_dir = gen_dir / "gameover_success_trainer"
    trained = train_antic2_screen(
        image_path,
        work_dir,
        glyphs=glyphs,
        metric_name=metric_name,
        algorithm=algorithm,
        refine=refine,
        inverse=inverse,
        glyph_grid=glyph_grid,
        restarts=restarts,
        seed=seed,
    )
    result = TrainedScreenResult(
        charset_bytes=trained.charset_bytes,
        screen_bytes=trained.screen_bytes,
        rle_bytes=trained.rle_bytes,
        text_bytes=text_bytes,
        glyph_count=trained.glyph_count,
        iterations=trained.iterations,
        pixel_error_pct=trained.pixel_error_pct,
    )

    charset_bin_path = gen_dir / "gameover_success_charset.bin"
    screen_bin_path = gen_dir / "gameover_success_screen.bin"
    text_bin_path = gen_dir / "gameover_success_text.bin"
    charset_bin_path.write_bytes(result.charset_bytes)
    screen_bin_path.write_bytes(result.screen_bytes)
    text_bin_path.write_bytes(result.text_bytes)

    charset_asm = generate_charset_asm(
        charset_bin_path.as_posix(),
        charset_org=charset_org,
        charset_limit=charset_limit,
        glyph_count=result.glyph_count,
    )
    data_asm = generate_data_asm(
        result.rle_bytes,
        result.text_bytes,
        raw_size=len(result.screen_bytes),
        pixel_error_pct=result.pixel_error_pct,
    )

    charset_asm_path.parent.mkdir(parents=True, exist_ok=True)
    data_asm_path.parent.mkdir(parents=True, exist_ok=True)
    charset_asm_path.write_text(charset_asm, encoding="utf-8")
    data_asm_path.write_text(data_asm, encoding="utf-8")
    return result


def parse_hex_int(value: str) -> int:
    """Parse integer in decimal, 0x..., or $... format."""
    s = value.strip()
    if s.startswith("$"):
        return int(s[1:], 16)
    return int(s, 0)


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Compile Game Over Success PNG via atari-charset-trainer (ANTIC Mode 2) into MADS ASM."
    )
    parser.add_argument(
        "--image",
        type=Path,
        required=True,
        help="Path to the 320x192 indexed 2-color input PNG.",
    )
    parser.add_argument(
        "--text",
        type=Path,
        default=None,
        help="Optional UTF-8 single-line caption file rendered below the image using title_charset_2.",
    )
    parser.add_argument(
        "--gen-dir",
        type=Path,
        default=Path("gen"),
        help="Generated output directory for binary assets and trainer workspace (default: gen).",
    )
    parser.add_argument(
        "--charset-asm",
        type=Path,
        required=True,
        help="Output MADS ASM file for the 1 KB aligned charset.",
    )
    parser.add_argument(
        "--data-asm",
        type=Path,
        required=True,
        help="Output MADS ASM file for the Display List and RLE screen map.",
    )
    parser.add_argument(
        "--charset-org",
        type=parse_hex_int,
        default=DEFAULT_CHARSET_ORG,
        help="1 KB aligned load address for gameover_success_charset (default: $4C00).",
    )
    parser.add_argument(
        "--charset-limit",
        type=parse_hex_int,
        default=DEFAULT_CHARSET_LIMIT,
        help="Exclusive upper address limit for gameover_success_charset (default: $5000).",
    )
    parser.add_argument(
        "--glyphs",
        type=int,
        default=MAX_ANTIC2_GLYPHS,
        help="Number of ANTIC 2 glyphs to train (1..128, default: 128).",
    )
    parser.add_argument(
        "--metric",
        choices=("hamming", "perceptual"),
        default="hamming",
        help="Distance metric for atari-charset-trainer (default: hamming).",
    )
    parser.add_argument(
        "--algorithm",
        choices=("kmeans", "kmedoids"),
        default="kmeans",
        help="Clustering algorithm (default: kmeans).",
    )
    parser.add_argument(
        "--no-refine",
        action="store_true",
        help="Disable pixel-level glyph refinement.",
    )
    parser.add_argument(
        "--no-inverse",
        action="store_true",
        help="Disable ANTIC 2 inverse video (screen codes 128..255).",
    )
    parser.add_argument(
        "--glyph-grid",
        type=str,
        default="2x2",
        help="Fat-pixel glyph grid WxH for learned glyphs (e.g. '2x2', or 'none' to disable; default: 2x2).",
    )
    parser.add_argument(
        "--restarts",
        type=int,
        default=5,
        help="Number of training restarts (default: 5).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=0,
        help="Deterministic NumPy random seed (default: 0).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Main CLI entry point."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        result = compile_gameover_success(
            image_path=args.image,
            gen_dir=args.gen_dir,
            charset_asm_path=args.charset_asm,
            data_asm_path=args.data_asm,
            text_path=args.text,
            charset_org=args.charset_org,
            charset_limit=args.charset_limit,
            glyphs=args.glyphs,
            metric_name=args.metric,
            algorithm=args.algorithm,
            refine=not args.no_refine,
            inverse=not args.no_inverse,
            glyph_grid=args.glyph_grid,
            restarts=args.restarts,
            seed=args.seed,
        )
    except GameOverSuccessCompileError as err:
        sys.stderr.write(f"{err}\n")
        return 1

    print(
        f"Compiled Game Over Success ANTIC 2 screen: {result.glyph_count} glyphs (1024 B @ ${args.charset_org:04X}), "
        f"RLE {len(result.rle_bytes)}/{len(result.screen_bytes)} B, "
        f"pixel error {result.pixel_error_pct:.2f}% ({result.iterations} iters)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
