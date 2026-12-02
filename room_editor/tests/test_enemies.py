"""Unit and integration tests for Enemy Areas, Enemy Placements, Sprites, and Strategies (no GUI)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from PIL import Image

from room_editor.io.enemy_sprites import (
    EnemySpritesLoadError,
    EnemySpritesMissingError,
    detect_default_enemy_sprites_path,
    load_enemy_sprites,
)
from room_editor.io.yaml_io import (
    ProjectIOError,
    UnsupportedVersionError,
    deserialize_project_from_yaml,
    load_project,
    save_project,
    serialize_project_to_yaml,
)
from room_editor.model.commands import (
    AddEnemyAreaCommand,
    AddEnemyCommand,
    AddStrategyCommand,
    DeleteEnemyAreaCommand,
    DeleteStrategyCommand,
    DuplicateEnemyAreaCommand,
    RemoveEnemyCommand,
    RenameEnemyAreaCommand,
    RenameStrategyCommand,
    ReorderEnemyCommand,
    ResizeEnemyAreaCommand,
    SetEnemySpritesCommand,
    UndoStack,
    UpdateEnemyCommand,
)
from room_editor.model.enemies import (
    DEFAULT_ENEMY_COLOR,
    MAX_ENEMY_PAUSE,
    EnemyArea,
    EnemyPlacement,
    EnemySpeed,
    EnemySpriteLibrary,
    check_area_enemy_budget,
    compute_enemy_preview_geometry,
    default_colors_for_sprite,
    is_valid_enemy_pause,
    is_valid_enemy_y,
    is_valid_strategy_name,
    sanitize_strategy_identifier,
    snap_enemy_x,
    snap_enemy_y,
    validate_area_resize_enemies,
    validate_area_rows,
    validate_new_enemy_area,
)
from room_editor.model.glyphs import IndexedImage, StampRegion
from room_editor.model.palette import load_default_pal_palette
from room_editor.model.project import (
    PROJECT_VERSION,
    ROOM_HEIGHT,
    ROOM_PIXEL_WIDTH,
    GameObject,
    ObjectGroup,
    Project,
    Room,
    Settings,
    StartPosition,
)
from room_editor.model.validation import validate_project

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_fixture_sprites(path: Path) -> Path:
    """Write a small synthetic enemy sprites JSON fixture (2c, tall 2c, 4c, wide 2c without color)."""
    data = {
        "version": 1,
        "sprites": [
            {
                "id": 1,
                "description": "grunt-2c",
                "width": 8,
                "height": 7,
                "color": 30,
                "animation": {"frame_duration": 5, "loop": True},
                "frames": [
                    {"pixels": ["00111100"] * 7},
                    {"pixels": ["11000011"] * 7},
                ],
            },
            {
                "id": 2,
                "description": "tall-2c",
                "width": 8,
                "height": 20,
                "color": 78,
                "animation": {"frame_duration": 4, "loop": True},
                "frames": [{"pixels": ["01111110"] * 20}],
            },
            {
                "id": 3,
                "description": "boss-4c",
                "width": 8,
                "height": 12,
                "color": 0x44,
                "color_mode": 4,
                "color2": 0x98,
                "animation": {"frame_duration": 6, "loop": False},
                "frames": [{"pixels": ["01233210"] * 12}],
            },
            {
                "id": 4,
                "description": "wide-nocolor",
                "width": 16,
                "height": 4,
                "frames": [{"pixels": ["1111000011110000"] * 4}],
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _make_base_project(tmp_path: Path) -> tuple[Project, EnemySpriteLibrary]:
    spr_path = _write_fixture_sprites(tmp_path / "sprites" / "enemies.sprite.json")
    lib = load_enemy_sprites(spr_path)
    png_path = tmp_path / "g.png"
    pil_img = Image.new("P", (4, 8), 1)
    pil_img.putpalette([0, 0, 0, 80, 80, 80, 160, 160, 160, 240, 240, 240] + [0] * (252 * 3))
    pil_img.save(png_path)
    img = IndexedImage(width=4, height=8, pixels=bytes([1] * 32))
    proj = Project(
        settings=Settings(enemy_sprites_path="sprites/enemies.sprite.json"),
        object_groups=[ObjectGroup(name="g", image_path="g.png", image=img)],
        objects=[GameObject(id=1, name="floor", group="g", region=StampRegion(0, 0, 1, 1))],
        rooms=[
            Room(id=1, name="K1", pos=(0, 0), row_groups=["g"] * ROOM_HEIGHT),
            Room(id=2, name="K2", pos=(1, 0), row_groups=["g"] * ROOM_HEIGHT),
        ],
        start=StartPosition(1, 0, 0),
        enemy_sprites=lib,
        enemy_sprites_status="ok",
    )
    return proj, lib


def test_fixture_and_real_enemy_sprite_library_loading(tmp_path: Path) -> None:
    spr_path = _write_fixture_sprites(tmp_path / "enemies.sprite.json")
    lib = load_enemy_sprites(spr_path)
    assert len(lib) == 4
    s1 = lib.get(1)
    assert s1 is not None and s1.color_mode == 2 and s1.players_used == 1
    assert s1.default_colors == (30,) and s1.width == 8 and s1.height == 7 and s1.is_animated

    s3 = lib.get(3)
    assert s3 is not None and s3.color_mode == 4 and s3.players_used == 2
    assert s3.default_colors == (0x44, 0x98)

    s4 = lib.get(4)
    assert s4 is not None and s4.color_mode == 2 and s4.width == 16
    assert default_colors_for_sprite(s4) == [DEFAULT_ENEMY_COLOR]
    assert s4.max_x == ROOM_PIXEL_WIDTH - 16 == 144

    # Rendering RGBA 2:1 works for both 2-color and 4-color overlap
    pal_table = load_default_pal_palette()
    rgba = s3.render_frame_rgba_2x1(0, [0x44, 0x98], pal_table)
    assert len(rgba) == (s3.width * 2) * s3.height * 4

    with pytest.raises(EnemySpritesMissingError):
        load_enemy_sprites(tmp_path / "does_not_exist.json")

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(EnemySpritesLoadError):
        load_enemy_sprites(bad)

    # Read-only check against real sprites/enemies.sprite.json if present
    real_path = REPO_ROOT / "sprites" / "enemies.sprite.json"
    if real_path.is_file():
        real_lib = load_enemy_sprites(real_path)
        assert len(real_lib) >= 1
        for s in real_lib.sprites:
            assert s.color_mode in (2, 4)
            assert 1 <= s.width <= ROOM_PIXEL_WIDTH
            assert s.height >= 1
            assert len(s.frames) >= 1
        assert detect_default_enemy_sprites_path(REPO_ROOT) == "sprites/enemies.sprite.json"


def test_area_row_rules_touching_and_same_name_across_rooms(tmp_path: Path) -> None:
    proj, _ = _make_base_project(tmp_path)
    r1, r2 = proj.rooms[0], proj.rooms[1]
    stack = UndoStack()

    # 1-row area is valid
    cmd1 = AddEnemyAreaCommand(r1, EnemyArea(name="band", first_row=5, last_row=5))
    stack.push_and_execute(cmd1)
    assert len(r1.enemy_areas) == 1

    # Touching rows (4..4 and 6..10) are allowed
    stack.push_and_execute(AddEnemyAreaCommand(r1, EnemyArea(name="above", first_row=4, last_row=4)))
    stack.push_and_execute(AddEnemyAreaCommand(r1, EnemyArea(name="below", first_row=6, last_row=10)))
    assert [(a.name, a.first_row, a.last_row) for a in r1.enemy_areas] == [
        ("above", 4, 4),
        ("band", 5, 5),
        ("below", 6, 10),
    ]

    # Same name in different room is valid
    stack.push_and_execute(AddEnemyAreaCommand(r2, EnemyArea(name="band", first_row=0, last_row=23)))
    assert r2.enemy_areas[0].name == "band"

    # Overlapping, first > last, out-of-range, and duplicate in same room are refused
    for bad_first, bad_last in ((5, 4), (-1, 2), (20, 24), (5, 7), (10, 12)):
        ok, _ = validate_area_rows(r1.enemy_areas, bad_first, bad_last)
        assert not ok
        with pytest.raises(ValueError):
            AddEnemyAreaCommand(r1, EnemyArea(name="bad", first_row=bad_first, last_row=bad_last))

    with pytest.raises(ValueError):
        AddEnemyAreaCommand(r1, EnemyArea(name="band", first_row=0, last_row=1))


def test_hardware_player_budget_all_combinations(tmp_path: Path) -> None:
    proj, lib = _make_base_project(tmp_path)
    room = proj.rooms[0]
    stack = UndoStack()
    stack.push_and_execute(AddEnemyAreaCommand(room, EnemyArea(name="a", first_row=0, last_row=5)))
    area = room.enemy_areas[0]

    s2c = lib.get(1)
    s4c = lib.get(3)
    assert s2c is not None and s4c is not None

    # Empty: 0/2
    ok, used, _ = check_area_enemy_budget(area, lib)
    assert ok and used == 0

    # 2c: 1/2
    stack.push_and_execute(AddEnemyCommand(proj, room, 0, EnemyPlacement(1, 16, colors=[30])))
    assert area.players_used(lib) == 1

    # Adding 4c to existing 2c -> 3/2 -> refused
    ok_2_4, used_2_4, _ = check_area_enemy_budget(area, lib, add_sprite=s4c)
    assert not ok_2_4 and used_2_4 == 3
    with pytest.raises(ValueError):
        AddEnemyCommand(proj, room, 0, EnemyPlacement(3, 40, colors=[0x44, 0x98]))

    # 2c + 2c: 2/2 -> allowed
    stack.push_and_execute(AddEnemyCommand(proj, room, 0, EnemyPlacement(2, 64, colors=[78])))
    assert area.players_used(lib) == 2

    # 3rd 2c enemy -> 3/2 -> refused
    ok_3x2, used_3x2, _ = check_area_enemy_budget(area, lib, add_sprite=s2c)
    assert not ok_3x2 and used_3x2 == 3
    with pytest.raises(ValueError):
        AddEnemyCommand(proj, room, 0, EnemyPlacement(1, 96, colors=[30]))

    # Clear and test 4c alone -> 2/2 -> allowed
    stack.push_and_execute(RemoveEnemyCommand(room, 0, 1))
    stack.push_and_execute(RemoveEnemyCommand(room, 0, 0))
    stack.push_and_execute(AddEnemyCommand(proj, room, 0, EnemyPlacement(3, 32, colors=[0x44, 0x98])))
    assert area.players_used(lib) == 2

    # 4c + 2c -> refused; 4c + 4c -> refused
    with pytest.raises(ValueError):
        AddEnemyCommand(proj, room, 0, EnemyPlacement(1, 80, colors=[30]))
    with pytest.raises(ValueError):
        AddEnemyCommand(proj, room, 0, EnemyPlacement(3, 80, colors=[0x44, 0x98]))


def test_x_range_snap_and_vertical_clipping_geometry(tmp_path: Path) -> None:
    proj, lib = _make_base_project(tmp_path)
    room = proj.rooms[0]
    s8 = lib.get(1)
    s16 = lib.get(4)
    assert s8 is not None and s16 is not None
    assert s8.max_x == 152
    assert s16.max_x == 144

    assert snap_enemy_x(13, 8, snap_to_cell=True) == 12
    assert snap_enemy_x(15, 8, snap_to_cell=True) == 16
    assert snap_enemy_x(13, 8, snap_to_cell=False) == 13
    assert snap_enemy_x(999, 16, snap_to_cell=True) == 144
    assert snap_enemy_x(-5, 8, snap_to_cell=True) == 0

    # 1-row area (8 scanlines): short sprite (h=7) fits, tall sprite (h=20) clips top cleanly with 0 errors
    area = EnemyArea(
        name="short_band",
        first_row=10,
        last_row=10,
        enemies=[EnemyPlacement(sprite_id=2, x=40, colors=[78])],
    )
    room.enemy_areas.append(area)
    g_short = compute_enemy_preview_geometry(area, 7)
    assert (g_short.band_top, g_short.band_bottom) == (80, 88)
    assert (g_short.sprite_top, g_short.sprite_bottom) == (81, 88)
    assert not g_short.is_clipped
    assert g_short.src_row_start == 0 and g_short.visible_height == 7

    g_tall = compute_enemy_preview_geometry(area, 20)
    assert (g_tall.band_top, g_tall.band_bottom) == (80, 88)
    assert (g_tall.sprite_top, g_tall.sprite_bottom) == (68, 88)
    assert g_tall.is_clipped
    assert (g_tall.visible_top, g_tall.visible_bottom) == (80, 88)
    assert g_tall.src_row_start == 12 and g_tall.visible_height == 8

    issues = validate_project(proj)
    assert [i for i in issues if i.severity == "error"] == []


def test_strategies_and_all_commands_undo_redo_and_order_preserved(tmp_path: Path) -> None:
    proj, lib = _make_base_project(tmp_path)
    room = proj.rooms[0]
    stack = UndoStack()

    assert sanitize_strategy_identifier("Patrol L-R!") == "PATROL_L_R"
    assert sanitize_strategy_identifier("Łowca 1") == "LOWCA_1"
    assert sanitize_strategy_identifier("1st") == "_1ST"
    assert not is_valid_strategy_name("   ")
    assert not is_valid_strategy_name("!!!")

    # AddStrategyCommand & duplicate rejection (case-insensitive & sanitized)
    stack.push_and_execute(AddStrategyCommand(proj, "Patrol"))
    stack.push_and_execute(AddStrategyCommand(proj, "Sentry"))
    with pytest.raises(ValueError):
        AddStrategyCommand(proj, "patrol")
    with pytest.raises(ValueError):
        AddStrategyCommand(proj, "Patrol!")
    assert proj.strategies == ["Patrol", "Sentry"]

    # AddEnemyAreaCommand, RenameEnemyAreaCommand, ResizeEnemyAreaCommand, DuplicateEnemyAreaCommand, DeleteEnemyAreaCommand
    stack.push_and_execute(AddEnemyAreaCommand(room, EnemyArea(name="top", first_row=2, last_row=4)))
    stack.push_and_execute(RenameEnemyAreaCommand(room, 0, "upper"))
    assert room.enemy_areas[0].name == "upper"
    stack.push_and_execute(ResizeEnemyAreaCommand(room, 0, 1, 5))
    assert (room.enemy_areas[0].first_row, room.enemy_areas[0].last_row) == (1, 5)

    # AddEnemyCommand (2 enemies) & ReorderEnemyCommand preserves order
    stack.push_and_execute(AddEnemyCommand(proj, room, 0, EnemyPlacement(1, 20, strategy="Patrol", colors=[30])))
    stack.push_and_execute(AddEnemyCommand(proj, room, 0, EnemyPlacement(2, 80, strategy="Sentry", colors=[78])))
    assert [e.sprite_id for e in room.enemy_areas[0].enemies] == [1, 2]
    stack.push_and_execute(ReorderEnemyCommand(room, 0, 0, 1))
    assert [e.sprite_id for e in room.enemy_areas[0].enemies] == [2, 1]

    # UpdateEnemyCommand
    stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, x=84, colors=[0x28]))
    assert room.enemy_areas[0].enemies[0].x == 84
    assert room.enemy_areas[0].enemies[0].colors == [0x28]

    # RenameStrategyCommand updates references
    stack.push_and_execute(RenameStrategyCommand(proj, "Patrol", "Guard"))
    assert proj.strategies == ["Guard", "Sentry"]
    assert room.enemy_areas[0].enemies[1].strategy == "Guard"

    # DuplicateEnemyAreaCommand
    stack.push_and_execute(DuplicateEnemyAreaCommand(room, 0, "lower", 10, 14))
    assert len(room.enemy_areas) == 2
    assert room.enemy_areas[1].enemies[1].strategy == "Guard"

    # DeleteStrategyCommand sets affected enemies to ""
    stack.push_and_execute(DeleteStrategyCommand(proj, "Guard"))
    assert proj.strategies == ["Sentry"]
    assert room.enemy_areas[0].enemies[1].strategy == ""
    assert room.enemy_areas[1].enemies[1].strategy == ""

    # DeleteEnemyAreaCommand & SetEnemySpritesCommand
    stack.push_and_execute(DeleteEnemyAreaCommand(room, 1))
    assert len(room.enemy_areas) == 1
    stack.push_and_execute(SetEnemySpritesCommand(proj, "", None, "none", ""))
    assert proj.enemy_sprites is None

    # Undo all the way back to clean state
    while stack.can_undo:
        stack.undo()
    assert not stack.is_dirty
    assert proj.strategies == []
    assert room.enemy_areas == []
    assert proj.enemy_sprites is lib

    # Redo all the way forward
    while stack.can_redo:
        stack.redo()
    assert proj.strategies == ["Sentry"]
    assert len(room.enemy_areas) == 1
    assert proj.enemy_sprites is None


def test_yaml_v6_roundtrip_determinism_omissions_and_version_rejection(tmp_path: Path) -> None:
    proj, _ = _make_base_project(tmp_path)
    proj.strategies = ["patrol", "sentry"]
    proj.rooms[0].enemy_areas = [
        EnemyArea(
            name="lower",
            first_row=12,
            last_row=15,
            enemies=[
                EnemyPlacement(sprite_id=3, x=40, strategy="", colors=[0x44, 0x98]),
            ],
        ),
        EnemyArea(
            name="upper",
            first_row=2,
            last_row=5,
            enemies=[
                EnemyPlacement(sprite_id=2, x=96, strategy="sentry", colors=[78]),
                EnemyPlacement(sprite_id=1, x=16, strategy="patrol", colors=[30]),
            ],
        ),
    ]

    yfile = tmp_path / "proj.yaml"
    save_project(proj, yfile)
    text1 = yfile.read_text(encoding="utf-8")
    doc = yaml.safe_load(text1)

    assert doc["version"] == PROJECT_VERSION == 8
    assert doc["settings"]["enemy_sprites"] == "sprites/enemies.sprite.json"
    assert doc["strategies"] == ["patrol", "sentry"]

    # Room 1 areas sorted by first_row ("upper" first, then "lower")
    r1_areas = doc["rooms"][0]["enemy_areas"]
    assert [a["name"] for a in r1_areas] == ["upper", "lower"]
    # Enemy order inside "upper" preserved verbatim (sprite 2 then sprite 1)
    assert [e["sprite"] for e in r1_areas[0]["enemies"]] == [2, 1]
    # Strategy omitted when empty
    assert "strategy" not in r1_areas[1]["enemies"][0]
    # Room 2 omits enemy_areas when empty
    assert "enemy_areas" not in doc["rooms"][1]

    loaded = load_project(yfile)
    assert loaded.missing_enemy_sprites == ""
    assert loaded.invalid_enemy_sprites is None
    assert loaded.project == proj

    yfile2 = tmp_path / "proj2.yaml"
    save_project(loaded.project, yfile2)
    assert yfile2.read_text(encoding="utf-8") == text1

    # Project without strategies, enemy_sprites, or enemy_areas omits those keys completely
    plain = Project(
        object_groups=proj.object_groups,
        objects=proj.objects,
        rooms=[Room(id=1, name="K1", pos=(0, 0), row_groups=["g"] * ROOM_HEIGHT)],
        start=StartPosition(1, 0, 0),
    )
    plain_text = serialize_project_to_yaml(plain)
    plain_doc = yaml.safe_load(plain_text)
    assert "strategies" not in plain_doc
    assert "enemy_sprites" not in plain_doc["settings"]
    assert "enemy_areas" not in plain_doc["rooms"][0]

    # Version rejection for 1..5, 9, 99, missing (6 and 7 are accepted for migration)
    for bad_ver in (1, 2, 3, 4, 5, 9, 99):
        with pytest.raises(UnsupportedVersionError):
            deserialize_project_from_yaml(f"version: {bad_ver}\nrooms: []\n")
    with pytest.raises(UnsupportedVersionError):
        deserialize_project_from_yaml("rooms: []\n")


def test_unknown_sprite_and_missing_invalid_sprite_file_kept_and_flagged(tmp_path: Path) -> None:
    proj, _ = _make_base_project(tmp_path)
    proj.rooms[0].enemy_areas = [
        EnemyArea(
            name="band",
            first_row=2,
            last_row=5,
            enemies=[EnemyPlacement(sprite_id=999, x=24, strategy="", colors=[0x0E])],
        )
    ]
    yfile = tmp_path / "proj.yaml"
    save_project(proj, yfile)

    # Unknown sprite ID is flagged as ENEMY_UNKNOWN_SPRITE and preserved on load
    res_ok = load_project(yfile)
    assert res_ok.project.rooms[0].enemy_areas[0].enemies[0].sprite_id == 999
    codes = {i.code for i in validate_project(res_ok.project)}
    assert "ENEMY_UNKNOWN_SPRITE" in codes

    # Corrupt sprite file -> invalid status, placements preserved, ENEMY_SPRITES_INVALID error
    spr_file = tmp_path / "sprites" / "enemies.sprite.json"
    spr_file.write_text("{corrupt", encoding="utf-8")
    res_inv = load_project(yfile)
    assert res_inv.invalid_enemy_sprites is not None
    assert res_inv.project.enemy_sprites_status == "invalid"
    assert res_inv.project.rooms[0].enemy_areas[0].enemies[0].sprite_id == 999
    assert "ENEMY_SPRITES_INVALID" in {i.code for i in validate_project(res_inv.project)}

    # Delete sprite file -> missing warning, placements preserved, ENEMY_SPRITES_MISSING warning
    spr_file.unlink()
    res_miss = load_project(yfile)
    assert res_miss.missing_enemy_sprites == "sprites/enemies.sprite.json"
    assert res_miss.project.enemy_sprites_status == "missing"
    assert res_miss.project.rooms[0].enemy_areas[0].enemies[0].sprite_id == 999
    issues_miss = validate_project(res_miss.project)
    assert any(i.severity == "warning" and i.code == "ENEMY_SPRITES_MISSING" for i in issues_miss)


def test_validation_positive_and_negative_enemy_checks(tmp_path: Path) -> None:
    # Baseline valid project with 1 area + 1 enemy using 1 strategy -> 0 errors, 0 enemy warnings
    proj, _ = _make_base_project(tmp_path)
    proj.strategies = ["patrol"]
    proj.rooms[0].enemy_areas = [
        EnemyArea(
            name="band",
            first_row=0,
            last_row=3,
            enemies=[EnemyPlacement(sprite_id=1, x=16, strategy="patrol", colors=[30])],
        )
    ]
    baseline = validate_project(proj)
    assert not [i for i in baseline if i.severity == "error"]
    assert not [i for i in baseline if i.code in ("ENEMY_AREA_EMPTY", "UNUSED_STRATEGY", "ENEMY_SPRITES_MISSING")]

    def _codes(mutate_fn) -> set[str]:
        p, _ = _make_base_project(tmp_path)
        mutate_fn(p)
        return {i.code for i in validate_project(p)}

    # Strategy errors & warning
    assert "INVALID_STRATEGY_NAME" in _codes(lambda p: p.strategies.append("!!!"))
    assert "DUPLICATE_STRATEGY_NAME" in _codes(lambda p: p.strategies.extend(["Patrol", "patrol"]))
    assert "DUPLICATE_STRATEGY_NAME" in _codes(lambda p: p.strategies.extend(["Patrol", "Patrol!"]))
    assert "UNUSED_STRATEGY" in _codes(lambda p: p.strategies.append("unused_one"))

    # Area errors & warning
    assert "ENEMY_AREA_EMPTY_NAME" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(EnemyArea(name="  ", first_row=0, last_row=1))
    )
    assert "ENEMY_AREA_DUPLICATE_NAME" in _codes(
        lambda p: p.rooms[0].enemy_areas.extend([
            EnemyArea(name="dup", first_row=0, last_row=1),
            EnemyArea(name="dup", first_row=2, last_row=3),
        ])
    )
    assert "ENEMY_AREA_INVALID_ROWS" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(EnemyArea(name="bad", first_row=5, last_row=3))
    )
    assert "ENEMY_AREA_INVALID_ROWS" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(EnemyArea(name="bad", first_row=20, last_row=24))
    )
    assert "ENEMY_AREA_OVERLAP" in _codes(
        lambda p: p.rooms[0].enemy_areas.extend([
            EnemyArea(name="a", first_row=2, last_row=5),
            EnemyArea(name="b", first_row=5, last_row=8),
        ])
    )
    assert "ENEMY_AREA_EMPTY" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(EnemyArea(name="empty", first_row=0, last_row=2))
    )
    assert "ENEMY_AREA_BUDGET_EXCEEDED" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(
            EnemyArea(
                name="over",
                first_row=0,
                last_row=3,
                enemies=[
                    EnemyPlacement(sprite_id=3, x=0, colors=[0x44, 0x98]),
                    EnemyPlacement(sprite_id=1, x=40, colors=[30]),
                ],
            )
        )
    )
    assert "ENEMY_UNKNOWN_STRATEGY" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(
            EnemyArea(
                name="a",
                first_row=0,
                last_row=3,
                enemies=[EnemyPlacement(sprite_id=1, x=0, strategy="missing_strat", colors=[30])],
            )
        )
    )
    assert "ENEMY_X_OUT_OF_BOUNDS" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(
            EnemyArea(
                name="a",
                first_row=0,
                last_row=3,
                enemies=[EnemyPlacement(sprite_id=4, x=145, colors=[0x0E])],
            )
        )
    )
    assert "ENEMY_INVALID_COLORS" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(
            EnemyArea(
                name="a",
                first_row=0,
                last_row=3,
                enemies=[EnemyPlacement(sprite_id=3, x=0, colors=[0x0E])],
            )
        )
    )
    assert "ENEMY_INVALID_SPEED" in _codes(
        lambda p: p.rooms[0].enemy_areas.append(
            EnemyArea(
                name="a",
                first_row=0,
                last_row=3,
                enemies=[EnemyPlacement(sprite_id=1, x=0, speed="turbo", colors=[30])],
            )
        )
    )
    for bad_pause in (-1, 256, True, False, 1.5, "3"):
        assert "ENEMY_INVALID_PAUSE" in _codes(
            lambda p, bp=bad_pause: p.rooms[0].enemy_areas.append(
                EnemyArea(
                    name="a",
                    first_row=0,
                    last_row=3,
                    enemies=[EnemyPlacement(sprite_id=1, x=0, pause=bp, colors=[30])],  # type: ignore[arg-type]
                )
            )
        )


def test_validate_new_enemy_area_shared_dialog_model_rules(tmp_path: Path) -> None:
    proj, _ = _make_base_project(tmp_path)
    room = proj.rooms[0]
    room.enemy_areas.append(EnemyArea(name="existing", first_row=5, last_row=8))

    # Empty / whitespace name -> focuses 'name'
    r_empty = validate_new_enemy_area(room, "   ", 0, 2)
    assert not r_empty.valid and r_empty.field == "name" and "empty" in r_empty.message.lower()

    # Duplicate name -> focuses 'name'
    r_dup = validate_new_enemy_area(room, " existing ", 0, 2)
    assert not r_dup.valid and r_dup.field == "name" and "existing" in r_dup.message

    # Out of range -> focuses offending row field
    r_lo = validate_new_enemy_area(room, "a", -1, 2)
    assert not r_lo.valid and r_lo.field == "first_row"
    r_hi = validate_new_enemy_area(room, "a", 20, 24)
    assert not r_hi.valid and r_hi.field == "last_row"

    # Start > End -> focuses 'first_row'
    r_inv = validate_new_enemy_area(room, "a", 4, 2)
    assert not r_inv.valid and r_inv.field == "first_row" and "<=" in r_inv.message

    # Overlap -> message names conflicting area and rows, focuses 'first_row'
    r_ov = validate_new_enemy_area(room, "a", 3, 5)
    assert not r_ov.valid and r_ov.field == "first_row"
    assert "existing" in r_ov.message and "5..8" in r_ov.message

    # Touching rows accepted (0..4, 9..12) and one-row area accepted (23..23)
    assert validate_new_enemy_area(room, "above", 0, 4).valid
    assert validate_new_enemy_area(room, "below", 9, 12).valid
    r_one = validate_new_enemy_area(room, " bottom ", 23, 23)
    assert r_one.valid and r_one.name == "bottom" and (r_one.first_row, r_one.last_row) == (23, 23)


def test_enemy_speed_pause_commands_yaml_v7_and_v6_migration(tmp_path: Path) -> None:
    proj, _ = _make_base_project(tmp_path)
    room = proj.rooms[0]
    stack = UndoStack()
    stack.push_and_execute(AddEnemyAreaCommand(room, EnemyArea(name="band", first_row=2, last_row=6)))
    stack.push_and_execute(AddEnemyCommand(proj, room, 0, EnemyPlacement(1, 24, colors=[30])))

    enemy = room.enemy_areas[0].enemies[0]
    assert enemy.speed == EnemySpeed.MEDIUM
    assert enemy.pause is None
    assert not is_valid_enemy_pause(True)
    assert not is_valid_enemy_pause(-1)
    assert not is_valid_enemy_pause(MAX_ENEMY_PAUSE + 1)
    assert is_valid_enemy_pause(0) and is_valid_enemy_pause(MAX_ENEMY_PAUSE)

    # All three speeds + pause 0 distinct from None, undoable via UpdateEnemyCommand
    for spd in (EnemySpeed.SLOW, EnemySpeed.FAST, EnemySpeed.MEDIUM):
        stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, speed=spd))
        assert room.enemy_areas[0].enemies[0].speed == spd

    stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, speed=EnemySpeed.FAST, pause=0))
    assert room.enemy_areas[0].enemies[0].pause == 0
    assert room.enemy_areas[0].enemies[0].pause is not None

    stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, pause=255))
    assert room.enemy_areas[0].enemies[0].pause == 255

    stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, pause=None))
    assert room.enemy_areas[0].enemies[0].pause is None

    # Undo back to pause=255 -> pause=0 -> default None & Medium
    stack.undo()
    assert room.enemy_areas[0].enemies[0].pause == 255
    stack.undo()
    assert room.enemy_areas[0].enemies[0].pause == 0
    assert room.enemy_areas[0].enemies[0].speed == EnemySpeed.FAST

    # Add two more enemies to test YAML emit/omit rules for medium & pause=None vs 0/255/slow/fast
    stack.push_and_execute(
        AddEnemyCommand(
            proj,
            room,
            0,
            EnemyPlacement(2, 80, strategy="", speed=EnemySpeed.SLOW, pause=None, colors=[78]),
        )
    )
    area = room.enemy_areas[0]
    yfile = tmp_path / "v7.yaml"
    save_project(proj, yfile)
    text1 = yfile.read_text(encoding="utf-8")
    doc = yaml.safe_load(text1)

    assert doc["version"] == 8
    e0_doc, e1_doc = doc["rooms"][0]["enemy_areas"][0]["enemies"]
    assert e0_doc["speed"] == "fast" and e0_doc["pause"] == 0
    assert e1_doc["speed"] == "slow" and "pause" not in e1_doc

    # When medium and no pause, both keys are omitted
    stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, speed=EnemySpeed.MEDIUM, pause=None))
    yfile_default = tmp_path / "v7_defaults.yaml"
    save_project(proj, yfile_default)
    doc_def = yaml.safe_load(yfile_default.read_text(encoding="utf-8"))
    e0_def = doc_def["rooms"][0]["enemy_areas"][0]["enemies"][0]
    assert "speed" not in e0_def and "pause" not in e0_def

    # Restore enemy 0 back to FAST + pause=0 and verify byte-for-byte roundtrip
    stack.undo()
    loaded_v8 = load_project(yfile)
    assert loaded_v8.project == proj
    assert loaded_v8.project.rooms[0].enemy_areas[0].enemies[0].speed == EnemySpeed.FAST
    assert loaded_v8.project.rooms[0].enemy_areas[0].enemies[0].pause == 0
    yfile_b2 = tmp_path / "v8_roundtrip.yaml"
    save_project(loaded_v8.project, yfile_b2)
    assert yfile_b2.read_text(encoding="utf-8") == text1

    # Loading previous version (v6) without speed/pause/y succeeds with defaults and saves as v8
    v6_doc = yaml.safe_load(yfile_default.read_text(encoding="utf-8"))
    v6_doc["version"] = 6
    v6_doc["rooms"][0]["enemy_areas"][0]["enemies"][1].pop("speed", None)
    v6_path = tmp_path / "old_v6.yaml"
    v6_path.write_text(yaml.safe_dump(v6_doc, sort_keys=False), encoding="utf-8")
    loaded_v6 = load_project(v6_path)
    assert loaded_v6.project.version == 8
    for e in loaded_v6.project.rooms[0].enemy_areas[0].enemies:
        assert e.y == 0
        assert e.speed == EnemySpeed.MEDIUM
        assert e.pause is None
    v6_resaved = tmp_path / "migrated_v8.yaml"
    save_project(loaded_v6.project, v6_resaved)
    assert yaml.safe_load(v6_resaved.read_text(encoding="utf-8"))["version"] == 8

    # Invalid YAML speed / pause raise ProjectIOError
    bad_speed = yaml.safe_load(yfile.read_text(encoding="utf-8"))
    bad_speed["rooms"][0]["enemy_areas"][0]["enemies"][0]["speed"] = "turbo"
    with pytest.raises(ProjectIOError, match="speed"):
        deserialize_project_from_yaml(yaml.safe_dump(bad_speed, sort_keys=False), base_dir=tmp_path)

    for bad_p in (-1, 256, True, "fast"):
        bad_pause_doc = yaml.safe_load(yfile.read_text(encoding="utf-8"))
        bad_pause_doc["rooms"][0]["enemy_areas"][0]["enemies"][0]["pause"] = bad_p
        with pytest.raises(ProjectIOError, match="pause"):
            deserialize_project_from_yaml(yaml.safe_dump(bad_pause_doc, sort_keys=False), base_dir=tmp_path)


def test_enemy_vertical_y_geometry_resize_validation_and_yaml_v8(tmp_path: Path) -> None:
    proj, lib = _make_base_project(tmp_path)
    room = proj.rooms[0]
    stack = UndoStack()

    # 1-row band (0..0 -> height 8 -> valid y in 0..7); 4-row band (4..7 -> height 32 -> valid y in 0..31)
    stack.push_and_execute(AddEnemyAreaCommand(room, EnemyArea(name="one", first_row=0, last_row=0)))
    stack.push_and_execute(AddEnemyAreaCommand(room, EnemyArea(name="four", first_row=4, last_row=7)))
    area_one = room.enemy_areas[0]
    area_four = room.enemy_areas[1]
    assert area_one.height_scanlines == 8 and area_one.max_enemy_y == 7
    assert area_four.height_scanlines == 32 and area_four.max_enemy_y == 31

    assert is_valid_enemy_y(0, area_one) and is_valid_enemy_y(7, area_one)
    assert not is_valid_enemy_y(8, area_one) and not is_valid_enemy_y(-1, area_one)
    assert not is_valid_enemy_y(True, area_one) and not is_valid_enemy_y(1.5, area_one)

    # Default y == 0 and out-of-range refused by AddEnemyCommand / UpdateEnemyCommand
    stack.push_and_execute(AddEnemyCommand(proj, room, 0, EnemyPlacement(1, 16, colors=[30])))
    assert room.enemy_areas[0].enemies[0].y == 0
    with pytest.raises(ValueError, match="Enemy Y"):
        UpdateEnemyCommand(proj, room, 0, 0, y=8)
    with pytest.raises(ValueError, match="Enemy Y"):
        UpdateEnemyCommand(proj, room, 0, 0, y=-1)
    with pytest.raises(ValueError, match="Enemy Y"):
        AddEnemyCommand(proj, room, 1, EnemyPlacement(1, 20, y=32, colors=[30]))

    # 4-row band accepts y in 0..31 and undo/redo restores cleanly (independent of strategy)
    stack.push_and_execute(AddEnemyCommand(proj, room, 1, EnemyPlacement(1, 32, y=16, strategy="", colors=[30])))
    assert room.enemy_areas[1].enemies[0].y == 16
    stack.push_and_execute(UpdateEnemyCommand(proj, room, 1, 0, y=28))
    assert room.enemy_areas[1].enemies[0].y == 28
    stack.undo()
    assert room.enemy_areas[1].enemies[0].y == 16
    stack.redo()
    assert room.enemy_areas[1].enemies[0].y == 28

    # Preview geometry: bottom edge = band_bottom - y, clips sprite sticking above band without error
    g_stick_out = compute_enemy_preview_geometry(area_four, 7, y_offset=28)
    assert (g_stick_out.band_top, g_stick_out.band_bottom) == (32, 64)
    assert g_stick_out.sprite_bottom == 64 - 28 == 36
    assert g_stick_out.sprite_top == 36 - 7 == 29
    assert g_stick_out.is_clipped
    assert (g_stick_out.visible_top, g_stick_out.visible_bottom) == (32, 36)
    assert g_stick_out.src_row_start == 3 and g_stick_out.visible_height == 4

    # Taller-than-band sprite (h=20 on 1-row band) with y=4 clips cleanly and has 0 validation errors
    stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, sprite_id=2, y=4))
    g_tall_y = compute_enemy_preview_geometry(area_one, 20, y_offset=4)
    assert (g_tall_y.band_top, g_tall_y.band_bottom) == (0, 8)
    assert (g_tall_y.sprite_top, g_tall_y.sprite_bottom) == (-16, 4)
    assert (g_tall_y.visible_top, g_tall_y.visible_bottom) == (0, 4)
    assert g_tall_y.visible_height == 4 and g_tall_y.src_row_start == 16 and g_tall_y.is_clipped
    assert [i for i in validate_project(proj) if i.severity == "error"] == []

    # snap_enemy_y: 8-line cells by default, 1-line fine steps
    assert snap_enemy_y(11, 31, snap_to_cell=True) == 8
    assert snap_enemy_y(13, 31, snap_to_cell=True) == 16
    assert snap_enemy_y(31, 31, snap_to_cell=True) == 24
    assert snap_enemy_y(31, 31, snap_to_cell=False) == 31
    assert snap_enemy_y(-3, 7, snap_to_cell=False) == 0

    # Resizing area below enemy's y (y=28 requires >= 29 scanlines -> 4 rows) is refused with affected enemy name & y
    ok_res, msg_res = validate_area_resize_enemies(room.enemy_areas[1], 5, 7, lib)
    assert not ok_res and "grunt-2c" in msg_res and "y=28" in msg_res
    with pytest.raises(ValueError) as exc_info:
        ResizeEnemyAreaCommand(room, 1, 5, 7, library=lib)
    assert "grunt-2c" in str(exc_info.value) and "y=28" in str(exc_info.value)
    assert (room.enemy_areas[1].first_row, room.enemy_areas[1].last_row) == (4, 7)

    # Lowering y allows shrink, and standing enemy (y=0) remains anchored to new band bottom
    stack.push_and_execute(UpdateEnemyCommand(proj, room, 1, 0, y=12))
    stack.push_and_execute(ResizeEnemyAreaCommand(room, 1, 6, 7, library=lib))
    assert (room.enemy_areas[1].first_row, room.enemy_areas[1].last_row) == (6, 7)

    # Reset enemy 0 to y=0 to verify omit-when-0 vs emit non-zero y in YAML v8
    stack.push_and_execute(UpdateEnemyCommand(proj, room, 0, 0, y=0))
    yfile_v8 = tmp_path / "proj_v8.yaml"
    save_project(proj, yfile_v8)
    text_v8 = yfile_v8.read_text(encoding="utf-8")
    doc_v8 = yaml.safe_load(text_v8)
    assert doc_v8["version"] == 8
    assert "y" not in doc_v8["rooms"][0]["enemy_areas"][0]["enemies"][0]
    assert doc_v8["rooms"][0]["enemy_areas"][1]["enemies"][0]["y"] == 12

    loaded_v8 = load_project(yfile_v8)
    assert loaded_v8.project == proj
    yfile_v8_rt = tmp_path / "proj_v8_rt.yaml"
    save_project(loaded_v8.project, yfile_v8_rt)
    assert yfile_v8_rt.read_text(encoding="utf-8") == text_v8

    # Previous version v7 loads with y=0 default and saves as v8
    v7_doc = yaml.safe_load(text_v8)
    v7_doc["version"] = 7
    v7_doc["rooms"][0]["enemy_areas"][1]["enemies"][0].pop("y")
    v7_file = tmp_path / "prev_v7.yaml"
    v7_file.write_text(yaml.safe_dump(v7_doc, sort_keys=False), encoding="utf-8")
    loaded_v7 = load_project(v7_file)
    assert loaded_v7.project.version == 8
    assert loaded_v7.project.rooms[0].enemy_areas[1].enemies[0].y == 0

    # Hand-edited out-of-range y in YAML is caught by validate_project as ENEMY_Y_OUT_OF_BOUNDS
    bad_y_doc = yaml.safe_load(text_v8)
    bad_y_doc["rooms"][0]["enemy_areas"][0]["enemies"][0]["y"] = 8  # area 'one' is 1 row -> max 7
    bad_y_file = tmp_path / "hand_bad_y.yaml"
    bad_y_file.write_text(yaml.safe_dump(bad_y_doc, sort_keys=False), encoding="utf-8")
    loaded_bad = load_project(bad_y_file)
    assert "ENEMY_Y_OUT_OF_BOUNDS" in {i.code for i in validate_project(loaded_bad.project)}

    # Programmatic non-int / bool y also caught by validate_project
    for bad_y in (-1, 100, True, False, 2.5, "4"):
        p_bad, _ = _make_base_project(tmp_path)
        p_bad.rooms[0].enemy_areas.append(
            EnemyArea(
                name="a",
                first_row=0,
                last_row=0,
                enemies=[EnemyPlacement(sprite_id=1, x=0, y=bad_y, colors=[30])],  # type: ignore[arg-type]
            )
        )
        assert "ENEMY_Y_OUT_OF_BOUNDS" in {i.code for i in validate_project(p_bad)}
