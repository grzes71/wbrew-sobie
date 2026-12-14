"""Tests for EndPosition model, YAML round-trip, commands, validation, and EndPositionDialog."""

from __future__ import annotations

from PySide6.QtWidgets import QDialogButtonBox

from room_editor.io.yaml_io import deserialize_project_from_yaml, serialize_project_to_yaml
from room_editor.model.commands import (
    DeleteRoomCommand,
    SetEndPositionCommand,
    UndoStack,
    UpdateRoomMetaCommand,
)
from room_editor.model.project import (
    EndPosition,
    Project,
    Room,
    StartPosition,
)
from room_editor.model.validation import validate_project
from room_editor.ui.teleport_dialog import EndPositionDialog


def _sample_project() -> Project:
    return Project(
        rooms=[
            Room(id=1, name="StartRoom", pos=(0, 0)),
            Room(id=2, name="GoalRoom", pos=(1, 0)),
        ],
        start=StartPosition(room_id=1, x=2, y=10),
        end=EndPosition(room_id=2, x=35, y=18),
    )


def test_end_position_yaml_round_trip_present_and_omitted() -> None:
    proj = _sample_project()
    text = serialize_project_to_yaml(proj)
    assert "end: {room: 2, x: 35, y: 18}" in text
    loaded = deserialize_project_from_yaml(text).project
    assert loaded.end == EndPosition(room_id=2, x=35, y=18)

    # When end is None, YAML omits 'end' and loads back as None
    proj.end = None
    text_none = serialize_project_to_yaml(proj)
    assert "\nend:" not in text_none
    loaded_none = deserialize_project_from_yaml(text_none).project
    assert loaded_none.end is None


def test_end_position_commands_undo_redo_delete_and_rename() -> None:
    proj = _sample_project()
    stack = UndoStack()

    # SetEndPositionCommand: change -> undo -> redo -> clear -> undo
    stack.push_and_execute(SetEndPositionCommand(proj, EndPosition(room_id=1, x=10, y=5)))
    assert proj.end == EndPosition(room_id=1, x=10, y=5)
    stack.undo()
    assert proj.end == EndPosition(room_id=2, x=35, y=18)
    stack.redo()
    assert proj.end == EndPosition(room_id=1, x=10, y=5)

    stack.push_and_execute(SetEndPositionCommand(proj, None))
    assert proj.end is None
    stack.undo()
    assert proj.end == EndPosition(room_id=1, x=10, y=5)

    # UpdateRoomMetaCommand propagates room ID rename to project.end
    room1 = proj.get_room(1)
    assert room1 is not None
    stack.push_and_execute(UpdateRoomMetaCommand(proj, room1, 7, "Renamed"))
    assert proj.end == EndPosition(room_id=7, x=10, y=5)
    stack.undo()
    assert proj.end == EndPosition(room_id=1, x=10, y=5)

    # DeleteRoomCommand clears project.end if its room is deleted, restores on undo
    stack.push_and_execute(DeleteRoomCommand(proj, 1))
    assert proj.end is None
    stack.undo()
    assert proj.end == EndPosition(room_id=1, x=10, y=5)


def test_end_position_validation() -> None:
    proj = _sample_project()
    codes = {i.code for i in validate_project(proj)}
    assert not (codes & {"END_ROOM_MISSING", "END_OUT_OF_BOUNDS", "END_EQUALS_START"})

    # Omitted end is valid (no error)
    proj.end = None
    codes = {i.code for i in validate_project(proj)}
    assert not (codes & {"END_ROOM_MISSING", "END_OUT_OF_BOUNDS", "END_EQUALS_START"})

    # Missing room -> error
    proj.end = EndPosition(room_id=99, x=5, y=5)
    assert "END_ROOM_MISSING" in {i.code for i in validate_project(proj)}

    # Out of bounds -> error
    proj.end = EndPosition(room_id=2, x=40, y=24)
    assert "END_OUT_OF_BOUNDS" in {i.code for i in validate_project(proj)}

    # Same as start -> warning
    proj.end = EndPosition(room_id=1, x=2, y=10)
    issues = [i for i in validate_project(proj) if i.code == "END_EQUALS_START"]
    assert len(issues) == 1 and issues[0].severity == "warning"


def test_end_position_dialog_set_and_clear(qapp) -> None:  # type: ignore[no-untyped-def]
    proj = _sample_project()
    dlg = EndPositionDialog(proj.rooms, proj.end)
    try:
        assert dlg.build_end_position() == EndPosition(room_id=2, x=35, y=18)
        dlg._ex.setValue(12)
        dlg._ey.setValue(6)
        assert dlg.build_end_position() == EndPosition(room_id=2, x=12, y=6)

        # Clicking Clear marks position as None
        box = dlg.findChild(QDialogButtonBox)
        assert box is not None
        clear_btns = [b for b in box.buttons() if b.text() == "Clear"]
        assert len(clear_btns) == 1
        assert clear_btns[0].isEnabled()
        clear_btns[0].click()
        assert dlg.build_end_position() is None
    finally:
        dlg.close()
