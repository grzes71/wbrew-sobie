#!/usr/bin/env python3
"""Report free usable RAM regions and total free RAM for the Atari 800XL/65XE build."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Mapping, Sequence

try:
    from scripts.check_memory import XexSegment, parse_lab_symbols, parse_xex_segments
except ImportError:  # pragma: no cover - direct CLI execution (`python scripts/report_free_ram.py`)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scripts.check_memory import XexSegment, parse_lab_symbols, parse_xex_segments

# Game RAM starts at $1000: $1000..$1FFF holds the runtime-only RAM block
# (screen, status, room buffers, PMG), written only after the XEX has loaded.
# $0800..$0FFF is the LZB scene unpack buffer, $0700..$07FF is unused
# (see docs/memory-audit.md).
DEFAULT_RAM_START = 0x1000
DEFAULT_RAM_END = 0xBFFF

SCREEN_VRAM_SIZE = 960
BITMAP_MAP_SIZE = 120
PMG_UNUSED_OFFSET = 0x0300
PMG_ACTIVE_SIZE = 0x0500  # Missiles ($300) + P0..P3 ($400..$7FF) = 1280 B


@dataclass(frozen=True)
class MemoryRegion:
    """Inclusive [start..end] memory region with a label and category."""

    start: int
    end: int
    label: str
    kind: str  # "xex" | "runtime_ram"

    @property
    def size(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True)
class FreeRegion:
    """Inclusive [start..end] contiguous free RAM region."""

    start: int
    end: int
    prev_label: str
    next_label: str

    @property
    def size(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True)
class FreeRamReport:
    """Aggregated free RAM analysis within [ram_start..ram_end]."""

    ram_start: int
    ram_end: int
    xex_bytes: int
    runtime_ram_bytes: int
    occupied_regions: tuple[MemoryRegion, ...]
    free_regions: tuple[FreeRegion, ...]

    @property
    def total_ram(self) -> int:
        return self.ram_end - self.ram_start + 1

    @property
    def total_free_bytes(self) -> int:
        return sum(region.size for region in self.free_regions)

    @property
    def largest_free_region(self) -> FreeRegion | None:
        if not self.free_regions:
            return None
        return max(self.free_regions, key=lambda r: (r.size, -r.start))


def extract_xex_regions(
    segments: Sequence[XexSegment],
    ram_start: int = DEFAULT_RAM_START,
    ram_end: int = DEFAULT_RAM_END,
) -> list[MemoryRegion]:
    """Convert non-vector XEX load segments into MemoryRegion entries clipped to game RAM."""
    regions: list[MemoryRegion] = []
    for seg in segments:
        if 0x02E0 <= seg.start <= 0x02E3 and seg.end <= 0x02E3:
            continue
        lo = max(seg.start, ram_start)
        hi = min(seg.end, ram_end)
        if lo <= hi:
            regions.append(
                MemoryRegion(
                    start=lo,
                    end=hi,
                    label=f"XEX ${seg.start:04X}..${seg.end:04X}",
                    kind="xex",
                )
            )
    return regions


def extract_runtime_ram_regions(
    labels: Mapping[str, int],
    ram_start: int = DEFAULT_RAM_START,
    ram_end: int = DEFAULT_RAM_END,
) -> list[MemoryRegion]:
    """Derive fixed runtime RAM buffers (not stored in XEX) from MADS .lab symbols."""
    candidates: list[tuple[int, int, str]] = []

    if "SCREEN_VRAM" in labels:
        base = labels["SCREEN_VRAM"]
        candidates.append((base, base + SCREEN_VRAM_SIZE - 1, "SCREEN_VRAM"))

    if "STATUS_LINE_VRAM" in labels and "STATUS_RAM_END" in labels:
        base = labels["STATUS_LINE_VRAM"]
        end = labels["STATUS_RAM_END"] - 1
        if base <= end:
            candidates.append((base, end, "status/runtime vars"))

    if "ROOM_DLIST" in labels:
        base = labels["ROOM_DLIST"]
        if "PICKUP_COLLECTED_BITS" in labels and "PICKUP_BITMAP_CAP" in labels:
            cap = max(1, labels["PICKUP_BITMAP_CAP"])
            end = labels["PICKUP_COLLECTED_BITS"] + cap - 1
        elif "CUR_ROOM_ID" in labels:
            end = labels["CUR_ROOM_ID"]
        else:
            end = base + labels.get("ROOM_DLIST_LEN", 36) - 1
        if base <= end:
            candidates.append((base, end, "room_dlist/pickups RAM"))

    if "ANIM_ROOM_COUNT" in labels:
        base = labels["ANIM_ROOM_COUNT"]
        end_sym = (
            labels.get("TELEPORT_RAM_END")
            or labels.get("BULLET_RAM_END")
            or labels.get("ENEMY_RAM_END")
            or labels.get("RECT_REPAIR_RAM_END")
            or labels.get("ANIM_RAM_END")
        )
        if end_sym is not None and base < end_sym:
            candidates.append((base, end_sym - 1, "anim..teleport RAM"))

    if "ROOM_BLOCK_MAP" in labels:
        base = labels["ROOM_BLOCK_MAP"]
        candidates.append((base, base + BITMAP_MAP_SIZE - 1, "room_block_map"))

    if "ROOM_LADDER_MAP" in labels:
        base = labels["ROOM_LADDER_MAP"]
        candidates.append((base, base + BITMAP_MAP_SIZE - 1, "room_ladder_map"))

    if "PMG_MISSILES" in labels:
        base = labels["PMG_MISSILES"]
        candidates.append((base, base + PMG_ACTIVE_SIZE - 1, "PMG buffers (M+P0..P3)"))
    elif "PMG_BASE" in labels:
        base = labels["PMG_BASE"] + PMG_UNUSED_OFFSET
        candidates.append((base, base + PMG_ACTIVE_SIZE - 1, "PMG buffers (M+P0..P3)"))

    regions: list[MemoryRegion] = []
    for start, end, label in candidates:
        lo = max(start, ram_start)
        hi = min(end, ram_end)
        if lo <= hi:
            regions.append(MemoryRegion(start=lo, end=hi, label=label, kind="runtime_ram"))
    return regions


def _union_byte_count(intervals: Sequence[tuple[int, int]]) -> int:
    """Count distinct bytes covered by a list of inclusive [start..end] intervals."""
    if not intervals:
        return 0
    ordered = sorted(intervals)
    total = 0
    cur_lo, cur_hi = ordered[0]
    for lo, hi in ordered[1:]:
        if lo <= cur_hi + 1:
            if hi > cur_hi:
                cur_hi = hi
        else:
            total += cur_hi - cur_lo + 1
            cur_lo, cur_hi = lo, hi
    total += cur_hi - cur_lo + 1
    return total


def compute_free_ram_report(
    occupied: Sequence[MemoryRegion],
    ram_start: int = DEFAULT_RAM_START,
    ram_end: int = DEFAULT_RAM_END,
) -> FreeRamReport:
    """Compute sorted free RAM gaps and occupancy totals inside [ram_start..ram_end]."""
    if ram_end < ram_start:
        raise ValueError(f"Invalid RAM bounds: ${ram_start:04X}..${ram_end:04X}")

    clipped: list[MemoryRegion] = []
    for reg in occupied:
        lo = max(reg.start, ram_start)
        hi = min(reg.end, ram_end)
        if lo <= hi:
            clipped.append(MemoryRegion(start=lo, end=hi, label=reg.label, kind=reg.kind))

    clipped.sort(key=lambda r: (r.start, r.end))

    xex_intervals = [(r.start, r.end) for r in clipped if r.kind == "xex"]
    all_intervals = [(r.start, r.end) for r in clipped]
    xex_bytes = _union_byte_count(xex_intervals)
    total_occupied_bytes = _union_byte_count(all_intervals)
    runtime_ram_bytes = total_occupied_bytes - xex_bytes

    free_regions: list[FreeRegion] = []
    cursor = ram_start
    prev_label = f"RAM start (${ram_start:04X})"

    for reg in clipped:
        if reg.start > cursor:
            free_regions.append(
                FreeRegion(
                    start=cursor,
                    end=reg.start - 1,
                    prev_label=prev_label,
                    next_label=reg.label,
                )
            )
        if reg.end + 1 > cursor:
            cursor = reg.end + 1
            prev_label = reg.label

    if cursor <= ram_end:
        free_regions.append(
            FreeRegion(
                start=cursor,
                end=ram_end,
                prev_label=prev_label,
                next_label=f"OS ROM (${ram_end + 1:04X})",
            )
        )

    return FreeRamReport(
        ram_start=ram_start,
        ram_end=ram_end,
        xex_bytes=xex_bytes,
        runtime_ram_bytes=runtime_ram_bytes,
        occupied_regions=tuple(clipped),
        free_regions=tuple(free_regions),
    )


def build_free_ram_report(
    xex_path: Path,
    lab_path: Path | None = None,
    ram_start: int = DEFAULT_RAM_START,
    ram_end: int = DEFAULT_RAM_END,
) -> FreeRamReport:
    """Load XEX segments and .lab runtime buffers and compute the FreeRamReport."""
    segments = parse_xex_segments(xex_path)
    resolved_lab = lab_path if lab_path is not None else (xex_path.parent / "gen" / "main.lab")
    labels = parse_lab_symbols(resolved_lab) if resolved_lab.exists() else {}

    occupied = extract_xex_regions(segments, ram_start=ram_start, ram_end=ram_end)
    occupied.extend(extract_runtime_ram_regions(labels, ram_start=ram_start, ram_end=ram_end))
    return compute_free_ram_report(occupied, ram_start=ram_start, ram_end=ram_end)


def format_free_ram_report(
    report: FreeRamReport,
    binary_name: str,
    min_gap: int = 1,
) -> str:
    """Format a detailed human-readable Free RAM report."""
    total = report.total_ram
    xex_pct = (report.xex_bytes / total) * 100.0 if total else 0.0
    rt_pct = (report.runtime_ram_bytes / total) * 100.0 if total else 0.0
    free_bytes = report.total_free_bytes
    free_pct = (free_bytes / total) * 100.0 if total else 0.0
    free_kb = free_bytes / 1024.0

    visible = [r for r in report.free_regions if r.size >= min_gap]
    hidden_count = len(report.free_regions) - len(visible)
    hidden_bytes = sum(r.size for r in report.free_regions if r.size < min_gap)

    lines = [
        f"Free RAM Report: {binary_name} "
        f"(Game RAM ${report.ram_start:04X}..${report.ram_end:04X} = {total} bytes)",
        f"  Occupied (XEX code/data): {report.xex_bytes:5d} bytes ({xex_pct:5.1f}%)",
        f"  Occupied (runtime RAM)  : {report.runtime_ram_bytes:5d} bytes ({rt_pct:5.1f}%)",
        f"  Free RAM regions        : {len(visible)} region(s)",
    ]
    for idx, reg in enumerate(visible, start=1):
        lines.append(
            f"    {idx:2d}. ${reg.start:04X}..${reg.end:04X} ({reg.size:5d} B)  "
            f"[{reg.prev_label} -> {reg.next_label}]"
        )
    if hidden_count > 0:
        lines.append(
            f"    (+ {hidden_count} smaller gap(s) < {min_gap} B totaling {hidden_bytes} B)"
        )

    largest = report.largest_free_region
    if largest is not None:
        lines.append(
            f"  Largest contiguous free block: "
            f"${largest.start:04X}..${largest.end:04X} ({largest.size} bytes)"
        )
    lines.append(
        f"  Total free RAM (${report.ram_start:04X}..${report.ram_end:04X}): "
        f"{free_bytes} bytes ({free_kb:.2f} KB, {free_pct:.1f}%)"
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Report free usable RAM regions and total free RAM in Atari XEX build."
    )
    parser.add_argument("xex", type=Path, help="Path to the .xex binary.")
    parser.add_argument(
        "--lab",
        type=Path,
        default=None,
        help="Optional MADS .lab file (defaults to <xex_dir>/gen/main.lab if present).",
    )
    parser.add_argument(
        "--min-gap",
        type=int,
        default=1,
        help="Minimum free region size in bytes to list individually (default: 1).",
    )
    args = parser.parse_args(argv)

    if not args.xex.exists():
        sys.stderr.write(f"ERROR: File not found: {args.xex}\n")
        return 1
    if args.min_gap < 1:
        sys.stderr.write("ERROR: --min-gap must be >= 1.\n")
        return 1

    try:
        report = build_free_ram_report(args.xex, lab_path=args.lab)
    except ValueError as err:
        sys.stderr.write(f"{err}\n")
        return 1

    print(format_free_ram_report(report, binary_name=args.xex.name, min_gap=args.min_gap))
    return 0


if __name__ == "__main__":
    sys.exit(main())
