"""Compiler unit and validation tests for enemy sprites, areas, placements, and strategies."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from PIL import Image

from scripts.compile_enemies import (
    ENEMY_MODE_2C,
    ENEMY_MODE_4C,
    ENEMY_PLAYER_P2,
    ENEMY_PLAYER_P2P3,
    ENEMY_PLAYER_P3,
    SPEED_TABLE,
    STRATEGY_TABLE,
)
from scripts.rooms_compile import RoomCompileError, compile_rooms, list_png_dependencies

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_test_png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("P", (8, 8), 0)
    img.putpalette([0, 0, 0, 80, 80, 80, 160, 160, 160, 240, 240, 240] + [0] * (252 * 3))
    for y in range(8):
        for x in range(4):
            img.putpixel((x, y), 1)
    img.save(path)


def _default_sprites_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "sprites": [
            {
                "id": 1,
                "description": "bot-2c",
                "width": 8,
                "height": 7,
                "color": 0x1E,
                "animation": {"frame_duration": 5, "loop": True},
                "frames": [
                    {"pixels": ["10000001"] * 7},
                    {"pixels": ["01111110"] * 7},
                ],
            },
            {
                "id": 2,
                "description": "tall-2c",
                "width": 8,
                "height": 20,
                "color": 0x4E,
                "animation": {"frame_duration": 6, "loop": False},
                "frames": [
                    {"pixels": ["00111100"] * 20},
                    {"pixels": ["11000011"] * 20},
                ],
            },
            {
                "id": 3,
                "description": "boss-4c",
                "width": 8,
                "height": 10,
                "color": 0x34,
                "color_mode": 4,
                "color2": 0x98,
                "animation": {"frame_duration": 8, "loop": True},
                "frames": [
                    {"pixels": ["01233210"] * 10},
                    {"pixels": ["32100123"] * 10},
                ],
            },
        ],
    }


def _make_base_project(
    tmp_path: Path,
    *,
    sprites_doc: dict[str, Any] | None = None,
    strategies: list[str] | None = None,
    enemy_areas: list[dict[str, Any]] | None = None,
    version: int = 8,
) -> Path:
    _write_test_png(tmp_path / "images" / "g.png")
    spr_path = tmp_path / "sprites" / "enemies.sprite.json"
    spr_path.parent.mkdir(parents=True, exist_ok=True)
    spr_doc = _default_sprites_doc() if sprites_doc is None else sprites_doc
    spr_path.write_text(json.dumps(spr_doc, indent=2), encoding="utf-8")

    doc: dict[str, Any] = {
        "version": version,
        "settings": {
            "default_palette": {"colbk": 0, "colpf0": 40, "colpf1": 202, "colpf2": 148, "colpf3": 15},
            "enemy_sprites": "sprites/enemies.sprite.json",
        },
        "tags": ["ladder"],
        "strategies": (
            ["left-right", "right-left", "up-down", "down-up", "random"]
            if strategies is None
            else strategies
        ),
        "object_groups": [
            {
                "name": "g",
                "image": "images/g.png",
                "pixel_mapping": [0, 1, 2, 3],
                "palettes": [
                    {"name": "default", "colbk": 0, "colpf0": 40, "colpf1": 202, "colpf2": 148, "colpf3": 15}
                ],
            }
        ],
        "objects": [
            {
                "id": 1,
                "name": "wall",
                "group": "g",
                "tags": [],
                "non-blockable": False,
                "pickable": False,
                "colpf3": False,
                "animation_speed": 0,
                "frames": [{"x": 0, "y": 0, "w": 1, "h": 1}],
            }
        ],
        "rooms": [
            {
                "id": 1,
                "name": "TestRoom",
                "pos": [0, 0],
                "row_groups": ["g"],
                "placed": [{"object": 1, "x": 0, "y": 23, "repeat-x": 40}],
                "enemy_areas": [] if enemy_areas is None else enemy_areas,
            }
        ],
        "teleports": [],
        "start": {"room": 1, "x": 1, "y": 1},
    }
    yp = tmp_path / "proj.yaml"
    yp.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return yp


def test_determinism_and_golden_structure(tmp_path: Path) -> None:
    """Re-running compilation produces byte-identical output and exact SoA tables for [2c], [2c,2c], [4c]."""
    areas = [
        {
            "name": "band_two_2c",
            "rows": [6, 9],
            "enemies": [
                {"sprite": 1, "x": 16, "y": 4, "strategy": "left-right", "speed": "slow", "pause": 2, "colors": [0x28]},
                {"sprite": 2, "x": 120, "strategy": "up-down", "speed": "fast", "pause": 0, "colors": [0x7C]},
            ],
        },
        {
            "name": "band_4c_touching",
            "rows": [10, 13],  # Touches band_two_2c (last_row=9 -> first_row=10)
            "enemies": [
                {"sprite": 3, "x": 64, "y": 8, "strategy": "random", "colors": [0x34, 0x98]},
            ],
        },
        {
            "name": "band_single_2c",
            "rows": [0, 2],  # Intentionally unsorted in YAML -> must sort before row 6
            "enemies": [
                {"sprite": 1, "x": 0, "colors": [0x0E]},
            ],
        },
    ]
    yp = _make_base_project(tmp_path, enemy_areas=areas)
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    r1 = compile_rooms(yp, out_dir=out1)
    r2 = compile_rooms(yp, out_dir=out2)

    assert set(r1.files.keys()) == set(r2.files.keys())
    assert "enemies.asm" in r1.files
    for fname in r1.files:
        assert (out1 / fname).read_bytes() == (out2 / fname).read_bytes(), f"{fname} not byte-identical"

    defs = r1.files["rooms_defs.asm"]
    for _yaml_name, const_name, sid in STRATEGY_TABLE:
        assert f"{const_name:<23s} = {sid}" in defs
    for _yaml_name, const_name, sid in SPEED_TABLE:
        assert f"{const_name:<23s} = {sid}" in defs
    assert "ENEMY_SPRITE_COUNT      = 3" in defs
    assert "ENEMY_AREA_COUNT        = 3" in defs
    assert "ENEMY_COUNT             = 4" in defs
    assert "MAX_ROOM_ENEMY_AREAS    = 3" in defs
    assert "MAX_ROOM_ENEMIES        = 4" in defs

    en_asm = r1.files["enemies.asm"]
    # Format documentation comment at top of generated file
    assert "Pre-rendered enemy sprite bitmap format:" in en_asm
    # Areas sorted by first_row: [0..2], [6..9], [10..13]
    assert "earea_first_row\n    .byte $00, $06, $0A" in en_asm
    assert "earea_last_row\n    .byte $02, $09, $0D" in en_asm
    # Slots: single 2c -> P2, pair 2c -> P2, P3, single 4c -> P2P3
    assert f"enemy_slot\n    .byte ${ENEMY_PLAYER_P2:02X}, ${ENEMY_PLAYER_P2:02X}, ${ENEMY_PLAYER_P3:02X}, ${ENEMY_PLAYER_P2P3:02X}" in en_asm
    # Color modes: sprite 1=2c, 2=2c, 3=4c
    assert f"espr_mode_base\n    .byte ${ENEMY_MODE_2C:02X}, ${ENEMY_MODE_2C:02X}, ${ENEMY_MODE_4C:02X}" in en_asm
    # Frame durations and loop flags straight from JSON: (5,6,8), (1,0,1)
    assert "espr_frame_dur_base\n    .byte $05, $06, $08" in en_asm
    assert "espr_loop_base\n    .byte $01, $00, $01" in en_asm
    # 4c bitmap verification: '01233210' -> P0 (1|3) = 01011010 ($5A), P1 (2|3) = 00111100 ($3C)
    assert "$5A, $5A, $5A, $5A, $5A, $5A, $5A, $5A, $5A, $5A" in en_asm
    assert "$3C, $3C, $3C, $3C, $3C, $3C, $3C, $3C, $3C, $3C" in en_asm


def test_y_clamping_warning_and_errors(tmp_path: Path) -> None:
    """y in (max(0, band_h-sprite_h), band_h) warns and clamps; y < 0, y >= band_h, or non-int errors."""
    # Band rows [0, 1] -> band_h = 16; sprite 1 height = 7 -> max_y_fit = 9; y = 12 warns & clamps to 9
    yp = _make_base_project(
        tmp_path / "clamp",
        enemy_areas=[
            {
                "name": "ClampBand",
                "rows": [0, 1],
                "enemies": [{"sprite": 1, "x": 10, "y": 12, "colors": [0x1E]}],
            }
        ],
    )
    res = compile_rooms(yp)
    assert any(w.code == "ENEMY_Y_CLAMPED" and "ClampBand" in w.message and "TestRoom" in w.message for w in res.report.warnings)
    assert "enemy_y\n    .byte $09" in res.files["enemies.asm"]

    # Tall sprite (height 20 > band_h 8): y=0 is valid (no warning), y=3 warns & clamps to 0
    yp_tall = _make_base_project(
        tmp_path / "tall_clamp",
        enemy_areas=[
            {
                "name": "ThinBand",
                "rows": [0, 0],
                "enemies": [{"sprite": 2, "x": 10, "y": 3, "colors": [0x4E]}],
            }
        ],
    )
    res_tall = compile_rooms(yp_tall)
    assert any(w.code == "ENEMY_Y_CLAMPED" and "ThinBand" in w.message for w in res_tall.report.warnings)
    assert "enemy_y\n    .byte $00" in res_tall.files["enemies.asm"]

    # Errors: y < 0, y == band_h, bool y
    for tag, bad_y in (("neg", -1), ("ge_band", 16), ("bool", True), ("str", "4")):
        yp_bad = _make_base_project(
            tmp_path / f"bad_y_{tag}",
            enemy_areas=[
                {
                    "name": "BadYBand",
                    "rows": [0, 1],
                    "enemies": [{"sprite": 1, "x": 10, "y": bad_y, "colors": [0x1E]}],
                }
            ],
        )
        with pytest.raises(RoomCompileError, match=r"TestRoom.*BadYBand.*y="):
            compile_rooms(yp_bad)


@pytest.mark.parametrize(
    "case_name,mutator,err_pattern",
    [
        (
            "unknown_sprite",
            lambda areas: areas.append(
                {"name": "A1", "rows": [0, 2], "enemies": [{"sprite": 99, "x": 10, "colors": [0x1E]}]}
            ),
            r"TestRoom.*A1.*unknown enemy sprite ID 99",
        ),
        (
            "x_negative",
            lambda areas: areas.append(
                {"name": "A1", "rows": [0, 2], "enemies": [{"sprite": 1, "x": -1, "colors": [0x1E]}]}
            ),
            r"TestRoom.*A1.*x=-1",
        ),
        (
            "x_too_large",
            lambda areas: areas.append(
                {"name": "A1", "rows": [0, 2], "enemies": [{"sprite": 1, "x": 153, "colors": [0x1E]}]}
            ),
            r"TestRoom.*A1.*x=153",
        ),
        (
            "rows_out_of_bounds",
            lambda areas: areas.append(
                {"name": "BadRow", "rows": [0, 24], "enemies": []}
            ),
            r"TestRoom.*BadRow.*invalid rows",
        ),
        (
            "rows_inverted",
            lambda areas: areas.append(
                {"name": "InvRow", "rows": [5, 3], "enemies": []}
            ),
            r"TestRoom.*InvRow.*invalid rows",
        ),
        (
            "rows_overlap",
            lambda areas: areas.extend(
                [
                    {"name": "BandA", "rows": [2, 6], "enemies": []},
                    {"name": "BandB", "rows": [6, 9], "enemies": []},
                ]
            ),
            r"TestRoom.*BandA.*BandB.*overlap",
        ),
        (
            "budget_three_2c",
            lambda areas: areas.append(
                {
                    "name": "Crowd",
                    "rows": [0, 3],
                    "enemies": [
                        {"sprite": 1, "x": 0, "colors": [0x1E]},
                        {"sprite": 1, "x": 20, "colors": [0x1E]},
                        {"sprite": 1, "x": 40, "colors": [0x1E]},
                    ],
                }
            ),
            r"TestRoom.*Crowd.*budget exceeded",
        ),
        (
            "budget_4c_plus_2c",
            lambda areas: areas.append(
                {
                    "name": "Crowd4",
                    "rows": [0, 3],
                    "enemies": [
                        {"sprite": 3, "x": 0, "colors": [0x34, 0x98]},
                        {"sprite": 1, "x": 40, "colors": [0x1E]},
                    ],
                }
            ),
            r"TestRoom.*Crowd4.*budget exceeded",
        ),
        (
            "colors_mismatch_2c",
            lambda areas: areas.append(
                {"name": "ColErr", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "colors": [0x1E, 0x2E]}]}
            ),
            r"TestRoom.*ColErr.*expected 1 PAL color",
        ),
        (
            "colors_mismatch_4c",
            lambda areas: areas.append(
                {"name": "ColErr4", "rows": [0, 3], "enemies": [{"sprite": 3, "x": 10, "colors": [0x1E]}]}
            ),
            r"TestRoom.*ColErr4.*expected 2 PAL color",
        ),
        (
            "invalid_speed",
            lambda areas: areas.append(
                {"name": "SpdErr", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "speed": "turbo", "colors": [0x1E]}]}
            ),
            r"TestRoom.*SpdErr.*invalid speed",
        ),
        (
            "invalid_pause_high",
            lambda areas: areas.append(
                {"name": "PauErr", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "pause": 256, "colors": [0x1E]}]}
            ),
            r"TestRoom.*PauErr.*pause=256",
        ),
        (
            "invalid_pause_bool",
            lambda areas: areas.append(
                {"name": "PauBool", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "pause": True, "colors": [0x1E]}]}
            ),
            r"TestRoom.*PauBool.*pause=True",
        ),
    ],
)
def test_validation_errors_name_context(
    tmp_path: Path,
    case_name: str,
    mutator: Any,
    err_pattern: str,
) -> None:
    """Every validation error fails compilation and names the room, area, and offending enemy."""
    areas: list[dict[str, Any]] = []
    mutator(areas)
    yp = _make_base_project(tmp_path / case_name, enemy_areas=areas)
    with pytest.raises(RoomCompileError, match=err_pattern):
        compile_rooms(yp)


def test_sprite_width_not_8_rejected(tmp_path: Path) -> None:
    """Any enemy sprite with width != 8 raises a compile error naming the sprite."""
    spr_doc = _default_sprites_doc()
    spr_doc["sprites"][0]["description"] = "wide-boss"
    spr_doc["sprites"][0]["width"] = 16
    spr_doc["sprites"][0]["frames"] = [{"pixels": ["0" * 16] * 7}]
    yp = _make_base_project(tmp_path, sprites_doc=spr_doc, enemy_areas=[])
    with pytest.raises(RoomCompileError, match=r"wide-boss.*width must be 8"):
        compile_rooms(yp)


def test_strategy_validation_rules(tmp_path: Path) -> None:
    """Unknown used strategy -> error; undeclared built-in -> error; unknown unused -> warning."""
    # 1. Unknown strategy declared AND used -> error naming room/area/enemy
    yp1 = _make_base_project(
        tmp_path / "unk_used",
        strategies=["patrol"],
        enemy_areas=[
            {"name": "Gate", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "strategy": "patrol", "colors": [0x1E]}]}
        ],
    )
    with pytest.raises(RoomCompileError, match=r"TestRoom.*Gate.*unknown strategy 'patrol'"):
        compile_rooms(yp1)

    # 2. Valid built-in strategy omitted from top-level strategies -> error naming room/area/enemy
    yp2 = _make_base_project(
        tmp_path / "undeclared",
        strategies=["up-down"],
        enemy_areas=[
            {"name": "Hall", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "strategy": "left-right", "colors": [0x1E]}]}
        ],
    )
    with pytest.raises(RoomCompileError, match=r"TestRoom.*Hall.*not declared in top-level 'strategies'"):
        compile_rooms(yp2)

    # 3. Unknown strategy declared but unused -> warning only
    yp3 = _make_base_project(
        tmp_path / "unk_unused",
        strategies=["left-right", "mystery-walk"],
        enemy_areas=[
            {"name": "Hall", "rows": [0, 3], "enemies": [{"sprite": 1, "x": 10, "strategy": "left-right", "colors": [0x1E]}]}
        ],
    )
    res3 = compile_rooms(yp3)
    assert any(
        w.code == "UNKNOWN_UNUSED_STRATEGY" and "mystery-walk" in w.message
        for w in res3.report.warnings
    )


def test_list_deps_includes_enemy_sprites_json() -> None:
    """--list-deps tracks settings.enemy_sprites alongside group PNGs for Makefile builds."""
    deps = list_png_dependencies(REPO_ROOT / "rooms.yaml")
    dep_names = {p.name for p in deps}
    assert "enemies.sprite.json" in dep_names
