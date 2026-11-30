#!/usr/bin/env python3
"""Compile hero Sprite Studio JSON (sprites/project.sprite.json) into MADS SoA assembly."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

REQUIRED_HERO_SETS: dict[int, tuple[str, str]] = {
    1: ("walk-right", "HERO_WALK_RIGHT"),
    2: ("walk-left", "HERO_WALK_LEFT"),
    3: ("squat-left", "HERO_SQUAT_LEFT"),
    4: ("squat-right", "HERO_SQUAT_RIGHT"),
    5: ("jump-right", "HERO_JUMP_RIGHT"),
    6: ("jump-left", "HERO_JUMP_LEFT"),
    7: ("up-down", "HERO_UP_DOWN"),
    8: ("fall", "HERO_FALL"),
    9: ("shoot-right", "HERO_SHOOT_RIGHT"),
    10: ("shoot-left", "HERO_SHOOT_LEFT"),
}

REQUIRED_HERO_BY_NAME: dict[str, tuple[int, str]] = {
    name: (sid, const_name) for sid, (name, const_name) in REQUIRED_HERO_SETS.items()
}

HERO_SPRITE_WIDTH_CC = 8
HERO_SPRITE_HEIGHT = 24
HERO_MAX_SPRITE_HEIGHT = 32
HERO_DEFAULT_FRAME_TICKS = 4


class HeroCompileError(ValueError):
    """Raised when hero sprite JSON validation fails."""


@dataclass(frozen=True)
class CompiledHeroSet:
    """Validated metadata and dual-plane frame bytes for a single hero animation set."""

    set_id: int
    name: str
    const_name: str
    height: int
    color0: int
    color1: int
    frame_duration: int
    frames: tuple[tuple[bytes, bytes], ...]


@dataclass(frozen=True)
class HeroCompileReport:
    """Build metrics produced by compile_hero_sprites."""

    source_json: Path
    input_sha256: str
    set_count: int
    sprite_height: int
    color0: int
    color1: int
    total_frames: int
    unique_frames: int
    unique_planes: int
    meta_bytes: int
    frame_bytes: int
    total_bytes: int
    sets: tuple[CompiledHeroSet, ...]


def _parse_frame_pixels(
    raw_frame: Any, set_id: int, frame_idx: int, expected_height: int
) -> tuple[bytes, bytes]:
    """Convert one 8 x expected_height 4-color ('0'..'3') grid into (P0, P1) MSB-first planes."""
    if not isinstance(raw_frame, Mapping):
        raise HeroCompileError(f"Set {set_id} frame {frame_idx} must be a mapping.")
    pixels = raw_frame.get("pixels")
    if not isinstance(pixels, list) or len(pixels) != expected_height:
        got = len(pixels) if isinstance(pixels, list) else type(pixels).__name__
        raise HeroCompileError(
            f"Set {set_id} frame {frame_idx}: expected {expected_height} pixel rows, got {got}."
        )
    out_p0 = bytearray(expected_height)
    out_p1 = bytearray(expected_height)
    for row_idx, row in enumerate(pixels):
        if not isinstance(row, str) or len(row) != HERO_SPRITE_WIDTH_CC:
            raise HeroCompileError(
                f"Set {set_id} frame {frame_idx} row {row_idx}: expected {HERO_SPRITE_WIDTH_CC}-char pixel string, got {row!r}."
            )
        b0 = 0
        b1 = 0
        for ch in row:
            if ch == "0":
                p0_bit, p1_bit = 0, 0
            elif ch == "1":
                p0_bit, p1_bit = 1, 0
            elif ch == "2":
                p0_bit, p1_bit = 0, 1
            elif ch == "3":
                p0_bit, p1_bit = 1, 1
            else:
                raise HeroCompileError(
                    f"Set {set_id} frame {frame_idx} row {row_idx}: invalid pixel char {ch!r} (expected '0'..'3')."
                )
            b0 = (b0 << 1) | p0_bit
            b1 = (b1 << 1) | p1_bit
        out_p0[row_idx] = b0
        out_p1[row_idx] = b1
    return bytes(out_p0), bytes(out_p1)


def _validate_color_byte(raw_val: Any, set_id: int, name: str, field_name: str) -> int:
    if isinstance(raw_val, bool) or not isinstance(raw_val, int) or not (0 <= raw_val <= 255):
        raise HeroCompileError(
            f"Hero sprite '{name}' (set {set_id}): '{field_name}' must be integer 0..255, got {raw_val!r}."
        )
    return raw_val


def _validate_and_load_hero_sets(raw_doc: Any) -> list[CompiledHeroSet]:
    """Validate Sprite Studio JSON and return required 4-color hero sets sorted by canonical set_id."""
    if not isinstance(raw_doc, Mapping):
        raise HeroCompileError("Hero sprite JSON root must be an object.")
    raw_sprites = raw_doc.get("sprites")
    if not isinstance(raw_sprites, list):
        raise HeroCompileError("Hero sprite JSON must contain a 'sprites' list.")

    by_name: dict[str, Mapping[str, Any]] = {}
    for idx, entry in enumerate(raw_sprites):
        if not isinstance(entry, Mapping):
            raise HeroCompileError(f"sprites[{idx}] must be an object.")
        raw_id = entry.get("id")
        if isinstance(raw_id, bool) or not isinstance(raw_id, int):
            raise HeroCompileError(f"sprites[{idx}].id must be an integer, got {raw_id!r}.")
        desc = entry.get("description")
        if desc in REQUIRED_HERO_BY_NAME:
            if desc in by_name:
                raise HeroCompileError(f"Duplicate hero sprite description {desc!r}.")
            by_name[desc] = entry

    missing = [name for _, (name, _) in sorted(REQUIRED_HERO_SETS.items()) if name not in by_name]
    if missing:
        raise HeroCompileError(f"Missing required hero sprite set(s): {missing}.")

    compiled: list[CompiledHeroSet] = []
    common_height: int | None = None
    common_colors: tuple[int, int] | None = None

    for sid in sorted(REQUIRED_HERO_SETS):
        expected_name, const_name = REQUIRED_HERO_SETS[sid]
        entry = by_name[expected_name]

        width = entry.get("width")
        if width != HERO_SPRITE_WIDTH_CC:
            raise HeroCompileError(
                f"Hero sprite '{expected_name}' (set {sid}): expected width {HERO_SPRITE_WIDTH_CC}, got {width!r}."
            )

        height = entry.get("height")
        if isinstance(height, bool) or not isinstance(height, int) or not (1 <= height <= HERO_MAX_SPRITE_HEIGHT):
            raise HeroCompileError(
                f"Hero sprite '{expected_name}' (set {sid}): height must be integer 1..{HERO_MAX_SPRITE_HEIGHT}, got {height!r}."
            )
        if common_height is None:
            common_height = height
        elif height != common_height:
            raise HeroCompileError(
                f"Hero sprite '{expected_name}' (set {sid}): inconsistent height {height} (expected {common_height})."
            )

        color_mode = entry.get("color_mode")
        if color_mode != 4:
            raise HeroCompileError(
                f"Hero sprite '{expected_name}' (set {sid}): expected color_mode=4, got {color_mode!r}."
            )

        c0 = _validate_color_byte(entry.get("color"), sid, expected_name, "color")
        c1 = _validate_color_byte(entry.get("color2"), sid, expected_name, "color2")
        if common_colors is None:
            common_colors = (c0, c1)
        elif (c0, c1) != common_colors:
            raise HeroCompileError(
                f"Hero sprite '{expected_name}' (set {sid}): inconsistent colors (${c0:02X}, ${c1:02X}) "
                f"(expected ${common_colors[0]:02X}, ${common_colors[1]:02X})."
            )

        anim = entry.get("animation")
        frame_dur = HERO_DEFAULT_FRAME_TICKS
        if anim is not None:
            if not isinstance(anim, Mapping):
                raise HeroCompileError(f"Hero sprite '{expected_name}' (set {sid}): 'animation' must be an object.")
            raw_dur = anim.get("frame_duration")
            if raw_dur is not None:
                if isinstance(raw_dur, bool) or not isinstance(raw_dur, int) or not (1 <= raw_dur <= 255):
                    raise HeroCompileError(
                        f"Hero sprite '{expected_name}' (set {sid}): animation.frame_duration must be 1..255, got {raw_dur!r}."
                    )
                frame_dur = raw_dur

        raw_frames = entry.get("frames")
        if not isinstance(raw_frames, list) or len(raw_frames) == 0:
            raise HeroCompileError(f"Hero sprite '{expected_name}' (set {sid}): must contain at least 1 frame.")
        frames = tuple(_parse_frame_pixels(rf, sid, fi, height) for fi, rf in enumerate(raw_frames))
        compiled.append(
            CompiledHeroSet(
                set_id=sid,
                name=expected_name,
                const_name=const_name,
                height=height,
                color0=c0,
                color1=c1,
                frame_duration=frame_dur,
                frames=frames,
            )
        )

    # Cross-check paired shoot sets: engine uses one animation timeline for both facings
    by_compiled = {hset.name: hset for hset in compiled}
    shoot_r = by_compiled["shoot-right"]
    shoot_l = by_compiled["shoot-left"]
    if len(shoot_r.frames) != len(shoot_l.frames):
        raise HeroCompileError(
            f"Paired shoot sets must have the same frame count: "
            f"'shoot-right' has {len(shoot_r.frames)}, 'shoot-left' has {len(shoot_l.frames)}."
        )
    if shoot_r.frame_duration != shoot_l.frame_duration:
        raise HeroCompileError(
            f"Paired shoot sets must have the same frame_duration: "
            f"'shoot-right' has {shoot_r.frame_duration}, 'shoot-left' has {shoot_l.frame_duration}."
        )
    return compiled


def compile_hero_sprites(input_path: Path, out_dir: Path) -> HeroCompileReport:
    """Validate input JSON and deterministically emit hero_defs.asm & hero_sprites.asm."""
    if not input_path.exists():
        raise HeroCompileError(f"Hero sprite file not found: {input_path}")
    raw_bytes = input_path.read_bytes()
    input_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        raw_doc = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HeroCompileError(f"Invalid JSON in {input_path}: {exc}") from exc

    sets = _validate_and_load_hero_sets(raw_doc)
    sprite_height = sets[0].height
    color0 = sets[0].color0
    color1 = sets[0].color1

    # Deterministically deduplicate individual height-byte planes in ascending (set_id 1..8, frame_idx, plane) order
    plane_map: dict[bytes, str] = {}
    unique_planes: list[tuple[str, bytes]] = []
    unique_frame_pairs: set[tuple[bytes, bytes]] = set()
    p0_refs: list[str] = []
    p1_refs: list[str] = []
    set_bases: list[int] = []
    total_frames = 0

    for hset in sets:
        set_bases.append(total_frames)
        for p0_bytes, p1_bytes in hset.frames:
            unique_frame_pairs.add((p0_bytes, p1_bytes))
            for plane_bytes, ref_list in ((p0_bytes, p0_refs), (p1_bytes, p1_refs)):
                lbl = plane_map.get(plane_bytes)
                if lbl is None:
                    lbl = f"hero_plane_{len(unique_planes)}"
                    plane_map[plane_bytes] = lbl
                    unique_planes.append((lbl, plane_bytes))
                ref_list.append(lbl)
            total_frames += 1

    if total_frames > 255:
        raise HeroCompileError(f"Total hero frame pointers ({total_frames}) exceed 255.")

    source_label = input_path.as_posix()
    defs_lines = [
        "; ==============================================================================",
        "; HERO_DEFS.ASM -- GENERATED - DO NOT EDIT",
        f"; Source: {source_label} (sha256: {input_sha256})",
        "; Compiler: scripts/compile_hero_sprites.py",
        "; Equates only (0 emitted bytes).",
        "; ==============================================================================",
        "",
        "; --- Hero Animation Set IDs (1..HERO_SET_COUNT) ---",
    ]
    for hset in sets:
        defs_lines.append(f"{hset.const_name:<24}= {hset.set_id} ; '{hset.name}'")
    defs_lines.extend(
        [
            "",
            "; --- Hero Geometry, Colors & Timing Constants ---",
            f"HERO_NUM_SETS           = {len(sets)}",
            f"HERO_SPRITE_HEIGHT      = {sprite_height}",
            f"HERO_SPRITE_WIDTH_CC    = {HERO_SPRITE_WIDTH_CC}",
            f"HERO_COLOR0             = ${color0:02X} ; Player 0 hardware color ({color0})",
            f"HERO_COLOR1             = ${color1:02X} ; Player 1 hardware color ({color1})",
            f"HERO_DEFAULT_FRAME_TICKS = {HERO_DEFAULT_FRAME_TICKS}",
            f"HERO_TOTAL_FRAMES       = {total_frames}",
            f"HERO_UNIQUE_FRAMES      = {len(unique_frame_pairs)}",
            f"HERO_UNIQUE_PLANES      = {len(unique_planes)}",
            "",
        ]
    )

    sprites_lines = [
        "; ==============================================================================",
        "; HERO_SPRITES.ASM -- GENERATED - DO NOT EDIT",
        f"; Source: {source_label} (sha256: {input_sha256})",
        f"; Sets: {len(sets)} | Height: {sprite_height} | Total frames: {total_frames} | Unique planes: {len(unique_planes)}",
        "; ==============================================================================",
        "",
        "; --- Per-Set SoA Metadata (1-based indexed by set ID 1..HERO_NUM_SETS) ---",
        "hero_set_count_base",
        f"    dta {', '.join(str(len(s.frames)) for s in sets)}",
        "hero_set_count          = hero_set_count_base - 1",
        "",
        "hero_set_dur_base",
        f"    dta {', '.join(str(s.frame_duration) for s in sets)}",
        "hero_set_dur            = hero_set_dur_base - 1",
        "",
        "hero_set_base_base",
        f"    dta {', '.join(str(b) for b in set_bases)}",
        "hero_set_base           = hero_set_base_base - 1",
        "",
        "; --- Flat Dual-Plane Frame Pointer Tables (SoA: P0 lo/hi, then P1 lo/hi) ---",
        "hero_frame_p0_lo",
    ]
    for hset, base in zip(sets, set_bases):
        refs = p0_refs[base : base + len(hset.frames)]
        sprites_lines.append(
            f"    dta {', '.join(f'<{r}' for r in refs)} ; id {hset.set_id} ({hset.name}) P0"
        )
    sprites_lines.extend(["", "hero_frame_p0_hi"])
    for hset, base in zip(sets, set_bases):
        refs = p0_refs[base : base + len(hset.frames)]
        sprites_lines.append(
            f"    dta {', '.join(f'>{r}' for r in refs)} ; id {hset.set_id} ({hset.name}) P0"
        )
    sprites_lines.extend(["", "hero_frame_p1_lo"])
    for hset, base in zip(sets, set_bases):
        refs = p1_refs[base : base + len(hset.frames)]
        sprites_lines.append(
            f"    dta {', '.join(f'<{r}' for r in refs)} ; id {hset.set_id} ({hset.name}) P1"
        )
    sprites_lines.extend(["", "hero_frame_p1_hi"])
    for hset, base in zip(sets, set_bases):
        refs = p1_refs[base : base + len(hset.frames)]
        sprites_lines.append(
            f"    dta {', '.join(f'>{r}' for r in refs)} ; id {hset.set_id} ({hset.name}) P1"
        )

    sprites_lines.extend(["", "; --- Per-Set Frame Pointer Table Aliases (0 bytes) ---"])
    for hset, base in zip(sets, set_bases):
        sprites_lines.append(f"hero_set_{hset.set_id}_p0_lo       = hero_frame_p0_lo + {base}")
        sprites_lines.append(f"hero_set_{hset.set_id}_p0_hi       = hero_frame_p0_hi + {base}")
        sprites_lines.append(f"hero_set_{hset.set_id}_p1_lo       = hero_frame_p1_lo + {base}")
        sprites_lines.append(f"hero_set_{hset.set_id}_p1_hi       = hero_frame_p1_hi + {base}")

    sprites_lines.extend(
        ["", f"; --- Deduplicated Plane Bitmaps ({sprite_height} bytes each, MSB-first) ---"]
    )
    for lbl, pbytes in unique_planes:
        sprites_lines.append(lbl)
        hex_str = ", ".join(f"${b:02X}" for b in pbytes)
        sprites_lines.append(f"    dta {hex_str}")
    sprites_lines.append("")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "hero_defs.asm").write_text("\n".join(defs_lines), encoding="utf-8")
    (out_dir / "hero_sprites.asm").write_text("\n".join(sprites_lines), encoding="utf-8")

    meta_bytes = len(sets) * 3 + total_frames * 4
    frame_bytes = len(unique_planes) * sprite_height
    return HeroCompileReport(
        source_json=input_path,
        input_sha256=input_sha256,
        set_count=len(sets),
        sprite_height=sprite_height,
        color0=color0,
        color1=color1,
        total_frames=total_frames,
        unique_frames=len(unique_frame_pairs),
        unique_planes=len(unique_planes),
        meta_bytes=meta_bytes,
        frame_bytes=frame_bytes,
        total_bytes=meta_bytes + frame_bytes,
        sets=tuple(sets),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile hero sprite JSON to MADS assembly.")
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("sprites/project.sprite.json"),
        help="Input Sprite Studio JSON file.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("gen"),
        help="Output directory for generated .asm files.",
    )
    args = parser.parse_args(argv)

    try:
        report = compile_hero_sprites(args.input, args.out_dir)
    except HeroCompileError as err:
        sys.stderr.write(f"ERROR: {err}\n")
        return 1

    print(
        f"Compiled {report.source_json.as_posix()} (sha256: {report.input_sha256[:16]}): "
        f"{report.set_count} sets ({report.sprite_height} lines, colors ${report.color0:02X}/${report.color1:02X}), "
        f"{report.total_frames} total frames -> {report.unique_planes} unique planes | "
        f"meta={report.meta_bytes} B, planes={report.frame_bytes} B, total={report.total_bytes} B"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
