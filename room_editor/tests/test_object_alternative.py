"""Tests for GameObject.alternative: model, commands, YAML round-trip, validation, and ObjectsView UI."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from room_editor.io.yaml_io import load_project, save_project
from room_editor.model import (
    ROOM_HEIGHT,
    DeleteObjectCommand,
    GameObject,
    ObjectGroup,
    Project,
    Room,
    StampRegion,
    UndoStack,
    UpdateObjectCommand,
    validate_project,
)
from room_editor.model.glyphs import IndexedImage
from room_editor.model.palette import load_default_pal_palette
from room_editor.ui.objects_view import ObjectsView
from room_editor.ui.rendering_qt import QtRenderer


def _make_group(name: str = "castle") -> ObjectGroup:
    pixels = bytes([((x + y) % 3) + 1 for y in range(64) for x in range(64)])
    img = IndexedImage(width=64, height=64, pixels=pixels)
    return ObjectGroup(name=name, image_path="", image=img)


def _make_project() -> Project:
    g1 = _make_group("castle")
    g2 = _make_group("cave")
    proj = Project(
        object_groups=[g1, g2],
        objects=[
            GameObject(id=1, name="door_closed", group="castle", region=StampRegion(0, 0, 2, 3)),
            GameObject(id=2, name="door_open", group="castle", region=StampRegion(2, 0, 2, 3)),
            GameObject(id=3, name="wide_gate", group="castle", region=StampRegion(4, 0, 3, 3)),
            GameObject(id=4, name="tall_gate", group="castle", region=StampRegion(0, 3, 2, 4)),
            GameObject(id=5, name="cave_door", group="cave", region=StampRegion(0, 0, 2, 3)),
            GameObject(id=6, name="door_locked", group="castle", region=StampRegion(4, 3, 2, 3)),
        ],
        rooms=[Room(id=1, name="R1", pos=(0, 0), row_groups=["castle"] * ROOM_HEIGHT)],
    )
    proj.rebuild_glyph_tables()
    return proj


def test_valid_alternative_objects_filters_by_exact_dimensions_and_excludes_self() -> None:
    proj = _make_project()
    door = proj.get_object(1)
    assert door is not None

    alts = proj.valid_alternative_objects(door)
    assert [o.id for o in alts] == [2, 6]

    # Override dimensions to 3x3: only wide_gate (#3) matches
    alts_3x3 = proj.valid_alternative_objects(door, width=3, height=3)
    assert [o.id for o in alts_3x3] == [3]

    # Objects with different tags are excluded (order-independent)
    door.tags = ["door", "interactive"]
    door_open = proj.get_object(2)
    assert door_open is not None
    door_open.tags = ["interactive", "door"]
    assert [o.id for o in proj.valid_alternative_objects(door)] == [2]


def test_update_and_delete_object_commands_maintain_alternative_and_undo() -> None:
    proj = _make_project()
    stack = UndoStack()
    door = proj.get_object(1)
    door_open = proj.get_object(2)
    wide = proj.get_object(3)
    assert door is not None and door_open is not None and wide is not None

    # Invalid assignments are rejected
    with pytest.raises(ValueError, match="own alternative"):
        UpdateObjectCommand(proj, door, alternative=1)
    with pytest.raises(ValueError, match="Unknown alternative"):
        UpdateObjectCommand(proj, door, alternative=99)
    with pytest.raises(ValueError, match="does not match"):
        UpdateObjectCommand(proj, door, alternative=3)
    with pytest.raises(ValueError, match="group"):
        UpdateObjectCommand(proj, door, alternative=5)

    # Set alternative to door_open (#2)
    stack.push_and_execute(UpdateObjectCommand(proj, door, alternative=2))
    assert door.alternative == 2

    # Renaming target's ID updates incoming alternative reference and undoes cleanly
    stack.push_and_execute(UpdateObjectCommand(proj, door_open, id=12))
    assert door.alternative == 12
    stack.undo()
    assert door.alternative == 2

    # Changing target's dimensions clears incoming alternative reference and undoes cleanly
    stack.push_and_execute(UpdateObjectCommand(proj, door_open, region=StampRegion(2, 0, 1, 3)))
    assert door.alternative is None
    stack.undo()
    assert door.alternative == 2

    # Changing target's tags clears incoming alternative reference and undoes cleanly
    stack.push_and_execute(UpdateObjectCommand(proj, door_open, tags=["open"]))
    assert door.alternative is None
    stack.undo()
    assert door.alternative == 2

    # Setting alternative to object with mismatched tags is rejected
    with pytest.raises(ValueError, match="tags"):
        UpdateObjectCommand(proj, door, tags=["closed"], alternative=2)

    # Changing target's group clears incoming alternative reference and undoes cleanly
    stack.push_and_execute(UpdateObjectCommand(proj, door_open, group="cave"))
    assert door.alternative is None
    stack.undo()
    assert door.alternative == 2

    # Deleting target while referenced as alternative is refused
    with pytest.raises(ValueError, match="alternative"):
        DeleteObjectCommand(proj, 2)
    assert proj.get_object(2) is not None
    assert door.alternative == 2

    # Explicitly clearing alternative to None allows deletion (and undo restores)
    stack.push_and_execute(UpdateObjectCommand(proj, door, alternative=None))
    assert door.alternative is None
    stack.push_and_execute(DeleteObjectCommand(proj, 2))
    assert proj.get_object(2) is None
    stack.undo()
    assert proj.get_object(2) is not None
    stack.undo()
    assert door.alternative == 2


def test_yaml_round_trip_preserves_alternative(tmp_path: Path) -> None:
    proj = _make_project()
    door = proj.get_object(1)
    assert door is not None
    door.alternative = 2

    yaml_path = tmp_path / "rooms.yaml"
    save_project(proj, yaml_path)
    text = yaml_path.read_text(encoding="utf-8")
    assert "alternative: 2" in text

    loaded = load_project(yaml_path).project
    loaded_door = loaded.get_object(1)
    loaded_open = loaded.get_object(2)
    assert loaded_door is not None and loaded_open is not None
    assert loaded_door.alternative == 2
    assert loaded_open.alternative is None


def test_validation_checks_object_alternative() -> None:
    proj = _make_project()
    door = proj.get_object(1)
    assert door is not None

    door.alternative = 2
    issues = [i for i in validate_project(proj) if i.code == "INVALID_OBJECT_ALTERNATIVE"]
    assert issues == []

    door.alternative = 99
    issues = [i for i in validate_project(proj) if i.code == "INVALID_OBJECT_ALTERNATIVE"]
    assert len(issues) == 1 and "unknown" in issues[0].message.lower()

    door.alternative = 1
    issues = [i for i in validate_project(proj) if i.code == "INVALID_OBJECT_ALTERNATIVE"]
    assert len(issues) == 1 and "own alternative" in issues[0].message.lower()

    door.alternative = 3  # 3x3 vs 2x3
    issues = [i for i in validate_project(proj) if i.code == "INVALID_OBJECT_ALTERNATIVE"]
    assert len(issues) == 1 and "does not match" in issues[0].message.lower()

    door.tags = ["door"]
    door.alternative = 2  # same size, different tags
    issues = [i for i in validate_project(proj) if i.code == "INVALID_OBJECT_ALTERNATIVE"]
    assert len(issues) == 1 and "tags" in issues[0].message.lower()

    door.tags = []
    door.alternative = 5  # same size & tags, different group
    issues = [i for i in validate_project(proj) if i.code == "INVALID_OBJECT_ALTERNATIVE"]
    assert len(issues) == 1 and "group" in issues[0].message.lower()


def test_objects_view_alternative_combobox_filters_and_applies(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert qapp is not None

    def _no_modal(parent: object, title: str, text: str) -> None:
        raise AssertionError(f"Unexpected QMessageBox: {title}: {text}")

    monkeypatch.setattr(QMessageBox, "warning", _no_modal)

    proj = _make_project()
    stack = UndoStack()
    pal_table = load_default_pal_palette()
    renderer = QtRenderer(pal_table)
    ov = ObjectsView(renderer, pal_table)
    ov.set_context(proj, stack)

    # Select group and object #1 (door_closed, 2x3 in castle) -> excludes #5 (cave)
    ov.select_group("castle")
    ov.select_object(1)
    alt_items = [ov._combo_obj_alt.itemData(i) for i in range(ov._combo_obj_alt.count())]
    assert alt_items == [None, 2, 6]
    assert ov._combo_obj_alt.currentData() is None

    # Changing region width spinbox to 3 updates available alternatives to 3x3 objects
    ov._spin_reg_w.setValue(3)
    alt_items_3x3 = [ov._combo_obj_alt.itemData(i) for i in range(ov._combo_obj_alt.count())]
    assert alt_items_3x3 == [None, 3]

    # Restore width to 2, select door_open (#2), and apply
    ov._spin_reg_w.setValue(2)
    idx_2 = ov._combo_obj_alt.findData(2)
    assert idx_2 > 0
    ov._combo_obj_alt.setCurrentIndex(idx_2)
    ov._on_apply_object_props()

    door = proj.get_object(1)
    assert door is not None
    assert door.alternative == 2

    # Undo restores alternative to None and refreshes combo
    stack.undo()
    ov.refresh()
    assert door.alternative is None
    assert ov._combo_obj_alt.currentData() is None
    ov.close()


def test_objects_view_delete_blocked_when_used_as_alternative(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert qapp is not None

    warnings: list[tuple[str, str]] = []

    def _capture_warning(parent: object, title: str, text: str) -> None:
        warnings.append((title, text))

    monkeypatch.setattr(QMessageBox, "warning", _capture_warning)

    proj = _make_project()
    door = proj.get_object(1)
    door_locked = proj.get_object(6)
    assert door is not None and door_locked is not None
    door.alternative = 2
    door_locked.alternative = 2

    stack = UndoStack()
    pal_table = load_default_pal_palette()
    renderer = QtRenderer(pal_table)
    ov = ObjectsView(renderer, pal_table)
    ov.set_context(proj, stack)

    # Attempting to delete object #2 (door_open) is blocked and lists #1 and #6
    ov.select_group("castle")
    ov.select_object(2)
    ov._on_delete_object()

    assert proj.get_object(2) is not None
    assert len(warnings) == 1
    title, msg = warnings[0]
    assert "Cannot Delete" in title
    assert "#1 castle/door_closed" in msg
    assert "#6 castle/door_locked" in msg

    # Clearing both alternative references allows deletion
    stack.push_and_execute(UpdateObjectCommand(proj, door, alternative=None))
    stack.push_and_execute(UpdateObjectCommand(proj, door_locked, alternative=None))
    ov._on_delete_object()
    assert proj.get_object(2) is None
    ov.close()
