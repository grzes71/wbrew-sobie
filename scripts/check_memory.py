#!/usr/bin/env python3
"""Validate Atari 8-bit XEX binary memory map and segment boundaries."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class XexSegment:
    """Single DOS binary load segment."""

    start: int
    end: int
    size: int


def parse_xex_segments(xex_path: Path) -> list[XexSegment]:
    """Parse Atari DOS .xex file into segments."""
    data = xex_path.read_bytes()
    if len(data) < 6 or data[0] != 0xFF or data[1] != 0xFF:
        raise ValueError(f"ERROR: '{xex_path}' is missing valid $FFFF XEX header.")

    idx = 2
    n = len(data)
    segments: list[XexSegment] = []

    while idx < n:
        if idx + 2 <= n and data[idx] == 0xFF and data[idx + 1] == 0xFF:
            idx += 2
            if idx == n:
                break

        if idx + 4 > n:
            raise ValueError(f"ERROR: Truncated segment header at offset {idx}.")

        start = data[idx] | (data[idx + 1] << 8)
        end = data[idx + 2] | (data[idx + 3] << 8)
        idx += 4

        if end < start:
            raise ValueError(f"ERROR: Invalid segment bounds ${start:04X}..${end:04X}.")

        size = end - start + 1
        if idx + size > n:
            raise ValueError(
                f"ERROR: Segment ${start:04X}..${end:04X} extends past EOF."
            )

        idx += size
        segments.append(XexSegment(start=start, end=end, size=size))

    return segments


def validate_memory_map(segments: Sequence[XexSegment]) -> None:
    """Validate OS ROM boundary ($BFFF), ascending order, and overlaps."""
    user_segments = [
        seg for seg in segments if not (0x02E0 <= seg.start <= 0x02E3 and seg.end <= 0x02E3)
    ]

    if not user_segments:
        raise ValueError("ERROR: No user code/data segments found in XEX.")

    prev_end = -1
    for seg in user_segments:
        if seg.start < 0x0400:
            raise ValueError(
                f"ERROR: Segment ${seg.start:04X}..${seg.end:04X} overlaps reserved low memory (< $0400)."
            )
        if seg.end >= 0xC000:
            raise ValueError(
                f"ERROR: Segment ${seg.start:04X}..${seg.end:04X} crosses OS ROM boundary ($C000)."
            )
        if seg.start <= prev_end:
            raise ValueError(
                f"ERROR: Non-ascending or overlapping segment ${seg.start:04X}..${seg.end:04X} "
                f"(previous ended at ${prev_end:04X})."
            )
        prev_end = seg.end


def parse_lab_symbols(lab_path: Path) -> dict[str, int]:
    """Parse MADS .lab file into upper-case symbol -> address mapping."""
    labels: dict[str, int] = {}
    pat = re.compile(r"^[0-9a-fA-F]{2}\t([0-9a-fA-F]{4})\t([A-Za-z0-9_.\@?]+)")
    for line in lab_path.read_text(encoding="utf-8").splitlines():
        m = pat.match(line.strip())
        if m:
            labels[m.group(2).upper()] = int(m.group(1), 16)
    return labels


def main(argv: Sequence[str] | None = None) -> int:
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(description="Validate Atari XEX memory map.")
    parser.add_argument("xex", type=Path, help="Path to the .xex binary.")
    parser.add_argument(
        "--lab",
        type=Path,
        default=None,
        help="Optional MADS .lab file for reporting fixed-RAM buffers (defaults to <xex_dir>/gen/main.lab if present).",
    )
    args = parser.parse_args(argv)

    if not args.xex.exists():
        sys.stderr.write(f"ERROR: File not found: {args.xex}\n")
        return 1

    try:
        segments = parse_xex_segments(args.xex)
        validate_memory_map(segments)
    except ValueError as err:
        sys.stderr.write(f"{err}\n")
        return 1

    print(f"Memory Map Check: {args.xex.name} (OK)")
    max_addr = 0
    for seg in segments:
        tag = "RUNAD/INITAD" if 0x02E0 <= seg.start <= 0x02E3 else "USER SEGMENT"
        print(f"  ${seg.start:04X}..${seg.end:04X} ({seg.size:5d} bytes) [{tag}]")
        if tag == "USER SEGMENT" and seg.end > max_addr:
            max_addr = seg.end

    headroom = 0xBFFF - max_addr
    print(f"  Highest user address: ${max_addr:04X} (headroom below $C000: {headroom} bytes)")

    lab_path = args.lab if args.lab is not None else (args.xex.parent / "gen" / "main.lab")
    if lab_path.exists():
        labels = parse_lab_symbols(lab_path)
        if "PICKUP_COLLECTED_BITS" in labels and "PICKUP_BITMAP_CAP" in labels:
            base = labels["PICKUP_COLLECTED_BITS"]
            cap = labels["PICKUP_BITMAP_CAP"]
            used = labels.get("PICKUP_BITMAP_BYTES", cap)
            count = labels.get("PICKUP_COUNT", 0)
            end = base + max(1, cap) - 1
            print(
                f"  Pickables bitmap (fixed RAM): ${base:04X}..${end:04X} "
                f"({used} byte(s) used / {cap} byte(s) reserved for {count} pickable(s))"
            )
        if "RECT_REPAIR_BUF" in labels and "RECT_REPAIR_BUF_CAP" in labels:
            rbase = labels["RECT_REPAIR_BUF"]
            rcap = labels["RECT_REPAIR_BUF_CAP"]
            rend = rbase + max(1, rcap) - 1
            print(
                f"  Rect repair scratch (fixed RAM): ${rbase:04X}..${rend:04X} "
                f"({rcap} byte(s), MAX_OBJ_CELLS={labels.get('MAX_OBJ_CELLS', rcap)})"
            )
        if "ENEMY_RAM_START" in labels and "ENEMY_RAM_END" in labels:
            ebase = labels["ENEMY_RAM_START"]
            eend = labels["ENEMY_RAM_END"] - 1
            esize = labels["ENEMY_RAM_END"] - ebase
            print(
                f"  Enemy runtime & DLI state (fixed RAM): ${ebase:04X}..${eend:04X} "
                f"({esize} byte(s), MAX_ROOM_ENEMIES={labels.get('MAX_ROOM_ENEMIES', 0)}, "
                f"MAX_ROOM_ENEMY_AREAS={labels.get('MAX_ROOM_ENEMY_AREAS', 0)})"
            )
        if "ENEMY_DEAD_BITS" in labels and "ENEMY_DEAD_BITMAP_CAP" in labels:
            dbase = labels["ENEMY_DEAD_BITS"]
            dcap = labels["ENEMY_DEAD_BITMAP_CAP"]
            dused = labels.get("ENEMY_DEAD_BITMAP_BYTES", dcap)
            dcount = labels.get("ENEMY_COUNT", 0)
            dend = dbase + max(1, dcap) - 1
            print(
                f"  Dead enemies bitmap (fixed RAM): ${dbase:04X}..${dend:04X} "
                f"({dused} byte(s) used / {dcap} byte(s) reserved for {dcount} enemy/enemies)"
            )
        if "BULLET_RAM_START" in labels and "BULLET_RAM_END" in labels:
            bbase = labels["BULLET_RAM_START"]
            bend = labels["BULLET_RAM_END"] - 1
            bsize = labels["BULLET_RAM_END"] - bbase
            print(
                f"  Bullet runtime state (fixed RAM): ${bbase:04X}..${bend:04X} "
                f"({bsize} byte(s), BULLET_MAX={labels.get('BULLET_MAX', 2)})"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())

