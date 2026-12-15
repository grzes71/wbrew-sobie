"""Unit and live-build tests for scripts/report_free_ram.py."""

from __future__ import annotations

from pathlib import Path

import pytest
from py65.devices.mpu6502 import MPU

from scripts.check_memory import XexSegment, parse_lab_symbols, parse_xex_segments
from scripts.report_free_ram import (
    DEFAULT_RAM_END,
    DEFAULT_RAM_START,
    MemoryRegion,
    build_free_ram_report,
    compute_free_ram_report,
    extract_runtime_ram_regions,
    extract_xex_regions,
    format_free_ram_report,
    main as report_free_ram_main,
)
from tests.test_engine import LAB_PATH, XEX_PATH, load_xex, parse_labels, run_subroutine


def test_compute_free_ram_report_synthetic_gaps_and_overlaps() -> None:
    """Synthetic intervals produce exact sorted free gaps, largest block, and byte accounting."""
    occupied = [
        MemoryRegion(start=0x2000, end=0x20FF, label="segA", kind="xex"),
        MemoryRegion(start=0x2200, end=0x22FF, label="bufB", kind="runtime_ram"),
        # Overlapping runtime region with XEX region must not double-count bytes
        MemoryRegion(start=0x2280, end=0x237F, label="segC", kind="xex"),
        MemoryRegion(start=0x2400, end=0x24FF, label="segD", kind="xex"),
    ]
    report = compute_free_ram_report(occupied, ram_start=0x2000, ram_end=0x25FF)

    assert report.total_ram == 0x0600
    assert [(r.start, r.end, r.size) for r in report.free_regions] == [
        (0x2100, 0x21FF, 0x100),
        (0x2380, 0x23FF, 0x080),
        (0x2500, 0x25FF, 0x100),
    ]
    assert report.total_free_bytes == 0x280
    assert report.xex_bytes + report.runtime_ram_bytes + report.total_free_bytes == report.total_ram
    assert report.largest_free_region is not None
    assert (report.largest_free_region.start, report.largest_free_region.size) == (0x2100, 0x100)


def test_compute_free_ram_report_empty_and_full_boundaries() -> None:
    """Empty RAM reports one full free region; fully occupied RAM reports zero free bytes."""
    empty = compute_free_ram_report([], ram_start=0x2000, ram_end=0x20FF)
    assert len(empty.free_regions) == 1
    assert empty.total_free_bytes == 0x100
    assert empty.largest_free_region == empty.free_regions[0]

    full = compute_free_ram_report(
        [MemoryRegion(start=0x2000, end=0x20FF, label="full", kind="xex")],
        ram_start=0x2000,
        ram_end=0x20FF,
    )
    assert full.free_regions == ()
    assert full.total_free_bytes == 0
    assert full.largest_free_region is None


def test_extract_xex_regions_ignores_runad_vectors() -> None:
    """RUNAD/INITAD vector blocks ($02E0..$02E3) are excluded from game RAM occupancy."""
    segments = [
        XexSegment(start=0x2000, end=0x20FF, size=0x100),
        XexSegment(start=0x02E0, end=0x02E1, size=2),
    ]
    regions = extract_xex_regions(segments, ram_start=0x2000, ram_end=0xBFFF)
    assert len(regions) == 1
    assert (regions[0].start, regions[0].end, regions[0].kind) == (0x2000, 0x20FF, "xex")


def test_live_build_free_ram_invariants_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    """Live XEX + .lab free RAM report satisfies exact partition & non-overlap invariants."""
    assert XEX_PATH.exists(), f"Missing {XEX_PATH}; run 'make all' first."
    assert LAB_PATH.exists(), f"Missing {LAB_PATH}; run 'make all' first."

    report = build_free_ram_report(XEX_PATH, lab_path=LAB_PATH)
    assert report.ram_start == DEFAULT_RAM_START
    assert report.ram_end == DEFAULT_RAM_END
    assert report.total_ram == DEFAULT_RAM_END - DEFAULT_RAM_START + 1
    assert report.xex_bytes + report.runtime_ram_bytes + report.total_free_bytes == report.total_ram
    assert report.total_free_bytes > 0

    # Verify free regions are strictly ascending, inside [$1000..$BFFF], and disjoint from XEX + runtime RAM
    segments = parse_xex_segments(XEX_PATH)
    labels = parse_lab_symbols(LAB_PATH)
    occupied = extract_xex_regions(segments) + extract_runtime_ram_regions(labels)

    prev_end = DEFAULT_RAM_START - 1
    for free in report.free_regions:
        assert DEFAULT_RAM_START <= free.start <= free.end <= DEFAULT_RAM_END
        assert free.start > prev_end
        prev_end = free.end
        for occ in occupied:
            assert free.end < occ.start or free.start > occ.end, (
                f"Free region ${free.start:04X}..${free.end:04X} overlaps {occ.label} "
                f"(${occ.start:04X}..${occ.end:04X})"
            )

    # CLI exits cleanly and prints both detailed regions and total free RAM summary
    rc = report_free_ram_main([str(XEX_PATH)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Free RAM Report:" in out
    assert f"Total free RAM (${DEFAULT_RAM_START:04X}..${DEFAULT_RAM_END:04X}): {report.total_free_bytes} bytes" in out

    # format_free_ram_report min_gap filtering preserves total free RAM
    filtered = format_free_ram_report(report, binary_name=XEX_PATH.name, min_gap=64)
    assert f"Total free RAM (${DEFAULT_RAM_START:04X}..${DEFAULT_RAM_END:04X}): {report.total_free_bytes} bytes" in filtered

    # Hardware-unused 768 B below PMG_MISSILES (PMG_BASE..PMG_BASE+$2FF) must be reported as free RAM
    pmg_base = labels["PMG_BASE"]
    pmg_unused_end = labels["PMG_MISSILES"] - 1
    assert any(r.start <= pmg_base and r.end >= pmg_unused_end for r in report.free_regions)


def test_pmg_clear_preserves_unused_768b_and_clears_active_pmg() -> None:
    """Verify 6502 pmg_clear leaves PMG_BASE..+$2FF (768 B) untouched and zeroes PMG_MISSILES..PMG_P3."""
    mem = bytearray(65536)
    load_xex(XEX_PATH, mem)
    labels = parse_labels(LAB_PATH)
    mpu = MPU(memory=mem)
    mpu.reset()

    pmg_base = labels["PMG_BASE"]
    pmg_missiles = labels["PMG_MISSILES"]
    pmg_end = pmg_base + 0x07FF

    # Fill entire 2 KB aligned PMG area with non-zero sentinel bytes
    for addr in range(pmg_base, pmg_end + 1):
        mem[addr] = 0xA5

    run_subroutine(mpu, labels["PMG_CLEAR"])

    # Unused 768 B (PMG_BASE..PMG_BASE+$2FF) must remain intact
    assert all(mem[addr] == 0xA5 for addr in range(pmg_base, pmg_missiles))
    # Active hardware PMG buffers (PMG_MISSILES..PMG_BASE+$7FF, 1280 B) must be zeroed
    assert all(mem[addr] == 0x00 for addr in range(pmg_missiles, pmg_end + 1))
