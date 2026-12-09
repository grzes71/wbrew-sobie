"""Tests for object-linked teleports: TeleportDialog, YAML round-trip, commands, and compiler."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from room_editor.io.yaml_io import load_project, save_project
from room_editor.model import (
    ROOM_HEIGHT,
    DeleteObjectCommand,
    GameObject,
    ObjectGroup,
    ObjectInstance,
    Project,
    Room,
    StampRegion,
    StartPosition,
    Teleport,
    TeleportEndpoint,
    UndoStack,
    UpdateObjectCommand,
    validate_project,
)
from room_editor.model.glyphs import IndexedImage
from room_editor.ui.teleport_dialog import TeleportDialog
from scripts.rooms_compile import compile_rooms


def _make_project() -> Project:
    pixels = bytes([((x + y) % 3) + 1 for y in range(64) for x in range(64)])
    grp = ObjectGroup(name="castle", image_path="", image=IndexedImage(64, 64, pixels))
    proj = Project(
        tags=["door", "1"],
        object_groups=[grp],
        objects=[
            GameObject(id=1, name="door_a", group="castle", tags=["door", "1"], region=StampRegion(0, 0, 2, 3)),
            GameObject(id=2, name="door_b", group="castle", tags=["door", "1"], region=StampRegion(2, 0, 2, 3)),
        ],
        rooms=[
            Room(
                id=1,
                name="Hall",
                pos=(0, 0),
                row_groups=["castle"] * ROOM_HEIGHT,
                instances=[
                    ObjectInstance(object_id=1, x=4, y=10),
                    ObjectInstance(object_id=2, x=20, y=10),
                ],
            ),
            Room(
                id=2,
                name="Tower",
                pos=(3, 0),
                row_groups=["castle"] * ROOM_HEIGHT,
                instances=[
                    ObjectInstance(object_id=2, x=8, y=12),
                ],
            ),
            Room(
                id=3,
                name="EmptyRoom",
                pos=(6, 0),
                row_groups=["castle"] * ROOM_HEIGHT,
                instances=[],
            ),
        ],
        start=StartPosition(room_id=1, x=2, y=2),
    )
    proj.rebuild_glyph_tables()
    return proj


def test_teleport_dialog_selects_placed_objects_and_guards_invalid(
    qapp: QApplication,
) -> None:
    assert qapp is not None

    proj = _make_project()
    dlg = TeleportDialog(proj, initial_room_a=1, initial_room_b=2)
    ok_btn = dlg._buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert ok_btn is not None
    assert ok_btn.isEnabled()

    # Room 1 has 2 placed objects, Room 2 has 1
    assert dlg._a_obj.count() == 2
    assert dlg._b_obj.count() == 1

    tp = dlg.build_teleport()
    assert tp.a == TeleportEndpoint(room_id=1, x=4, y=10, object_id=1)
    assert tp.b == TeleportEndpoint(room_id=2, x=8, y=12, object_id=2)

    # Selecting EmptyRoom disables OK button
    idx_empty = dlg._b_room.findData(3)
    assert idx_empty >= 0
    dlg._b_room.setCurrentIndex(idx_empty)
    assert not ok_btn.isEnabled()

    # Selecting same room & same instance on both endpoints disables OK button
    idx_r1 = dlg._b_room.findData(1)
    dlg._b_room.setCurrentIndex(idx_r1)
    dlg._b_obj.setCurrentIndex(0)
    assert not ok_btn.isEnabled()

    # Selecting different instance in same room re-enables OK button
    dlg._b_obj.setCurrentIndex(1)
    assert ok_btn.isEnabled()

    # Editing an existing teleport pre-selects the matching rooms and instances
    edit_dlg = TeleportDialog(proj, teleport=tp)
    assert edit_dlg.build_teleport() == tp
    edit_dlg.close()
    dlg.close()


def test_object_teleport_yaml_round_trip_commands_and_compile(tmp_path: Path) -> None:
    proj = _make_project()
    proj.rooms.pop()  # remove EmptyRoom so validation has no UNREACHABLE_ROOM warning
    tp = Teleport(
        a=TeleportEndpoint(room_id=1, x=4, y=10, object_id=1),
        b=TeleportEndpoint(room_id=2, x=8, y=12, object_id=2),
    )
    proj.teleports.append(tp)
    assert validate_project(proj) == []

    # Write an indexed PNG so rooms_compile.py can compile the saved YAML
    png_path = tmp_path / "castle.png"
    pil_img = Image.new("P", (64, 64), 0)
    pil_img.putpalette([0, 0, 0, 80, 80, 80, 160, 160, 160, 240, 240, 240] + [0] * (252 * 3))
    pil_img.putdata([((x + y) % 3) + 1 for y in range(64) for x in range(64)])
    pil_img.save(png_path)
    proj.object_groups[0].image_path = "castle.png"

    # YAML round-trip preserves object IDs
    yaml_path = tmp_path / "rooms.yaml"
    save_project(proj, yaml_path)
    text = yaml_path.read_text(encoding="utf-8")
    assert "object: 1" in text and "object: 2" in text

    loaded = load_project(yaml_path).project
    assert loaded.teleports == [tp]

    # Compiler accepts object-linked teleports and emits tp_a_obj / tp_b_obj
    out_dir = tmp_path / "gen"
    res = compile_rooms(yaml_path, out_dir=out_dir)
    assert "TELEPORT_COUNT          = 1" in res.files["rooms_defs.asm"]
    tp_asm = (out_dir / "teleports.asm").read_text(encoding="utf-8")
    assert "tp_a_obj" in tp_asm and "tp_b_obj" in tp_asm

    # Renaming object ID updates teleport endpoint and undoes cleanly
    stack = UndoStack()
    door_a = proj.get_object(1)
    assert door_a is not None
    stack.push_and_execute(UpdateObjectCommand(proj, door_a, id=11))
    assert proj.teleports[0].a.object_id == 11
    stack.undo()
    assert proj.teleports[0].a.object_id == 1

    # Deleting object removes teleports referencing it and undoes cleanly
    stack.push_and_execute(DeleteObjectCommand(proj, 1))
    assert proj.teleports == []
    stack.undo()
    assert proj.teleports == [tp]
