"""Architecture isolation, undo/redo depth, tools, and offscreen PySide6 GUI tests."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from room_editor.io.png import load_png
from room_editor.io.yaml_io import load_project, save_project
from room_editor.model.commands import AddInstancesCommand, SetInstancesAmountCommand, UndoStack, UpdateObjectCommand
from room_editor.model.glyphs import IndexedImage, StampRegion
from room_editor.model.graph import compute_room_groups
from room_editor.model.palette import NamedPalette, Palette
from room_editor.model.project import (
    ROOM_DISPLAY_HEIGHT,
    ROOM_DISPLAY_WIDTH,
    ROOM_HEIGHT,
    GameObject,
    ObjectGroup,
    ObjectInstance,
    Project,
    Room,
    StartPosition,
    Teleport,
    TeleportEndpoint,
)
from room_editor.model.tools import (
    compute_fill_placements,
    compute_line_placements,
    compute_rect_placements,
)
from room_editor.ui.main_window import MainWindow


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["-platform", "offscreen"])
    return app


def test_model_and_io_do_not_import_pyside6_and_model_has_no_pil() -> None:
    root = Path(__file__).resolve().parent.parent
    for subpkg in ("model", "io"):
        for py_file in (root / subpkg).rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not alias.name.startswith("PySide6"), f"{py_file} imports {alias.name}"
                        if subpkg == "model":
                            assert not alias.name.startswith("PIL"), f"{py_file} imports {alias.name}"
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    assert not mod.startswith("PySide6"), f"{py_file} imports from {mod}"
                    if subpkg == "model":
                        assert not mod.startswith("PIL"), f"{py_file} imports from {mod}"


def test_undo_redo_over_120_steps_and_dirty_tracking() -> None:
    img = IndexedImage(width=4, height=8, pixels=bytes([1] * 32))
    proj = Project(
        object_groups=[ObjectGroup(name="g", image_path="g.png", image=img)],
        objects=[GameObject(id=1, name="dot", group="g", region=StampRegion(0, 0, 1, 1))],
        rooms=[Room(id=1, name="K1", pos=(0, 0), row_groups=["g"] * ROOM_HEIGHT)],
    )
    room = proj.rooms[0]

    stack = UndoStack(max_depth=250)
    assert not stack.is_dirty

    for i in range(120):
        x = i % 40
        y = i // 40
        stack.push_and_execute(AddInstancesCommand(room, [ObjectInstance(1, x, y)]))

    assert len(room.instances) == 120
    assert stack.is_dirty

    for _ in range(120):
        stack.undo()
    assert len(room.instances) == 0
    assert not stack.is_dirty

    for _ in range(120):
        stack.redo()
    assert len(room.instances) == 120


def test_room_tools_line_rect_fill() -> None:
    img = IndexedImage(width=4, height=8, pixels=bytes([1] * 32))
    proj = Project(
        object_groups=[ObjectGroup(name="g", image_path="g.png", image=img)],
        objects=[GameObject(id=1, name="dot", group="g", region=StampRegion(0, 0, 1, 1))],
        rooms=[Room(id=1, name="K1", pos=(0, 0), row_groups=["g"] * ROOM_HEIGHT)],
    )
    dot = proj.objects[0]
    room = proj.rooms[0]

    line_items = compute_line_placements(proj, room, dot, 0, 0, 3, 0)
    assert [(i.x, i.y) for i in line_items] == [(0, 0), (1, 0), (2, 0), (3, 0)]

    rect_items = compute_rect_placements(proj, room, dot, 1, 1, 3, 2)
    assert len(rect_items) == 6

    for x in range(5):
        room.instances.append(ObjectInstance(1, x, 0))
        room.instances.append(ObjectInstance(1, x, 4))
    for y in range(1, 4):
        room.instances.append(ObjectInstance(1, 0, y))
        room.instances.append(ObjectInstance(1, 4, y))

    fill_items = compute_fill_placements(proj, room, dot, 2, 2)
    assert len(fill_items) == 9


def _make_png(path: Path, seed: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("P", (8, 8))
    img.putpalette([0, 0, 0, 200, 100, 50, 50, 200, 100, 50, 100, 200] + [0] * (768 - 12))
    img.putdata([((x + y + seed) % 3) + 1 for y in range(8) for x in range(8)])
    img.save(path, format="PNG")
    return path


def test_gui_smoke_acceptance_workflow(qapp: QApplication, tmp_path: Path) -> None:
    png_a = _make_png(tmp_path / "images" / "a.png", 1)
    png_b = _make_png(tmp_path / "images" / "b.png", 2)

    win = MainWindow()
    proj = win.project
    proj.tags = ["wall", "deco"]
    proj.object_groups = [
        ObjectGroup(
            name="g1",
            image_path="images/a.png",
            palettes=[NamedPalette("default", Palette(colbk=0, colpf0=40, colpf1=202, colpf2=148, colpf3=15))],
            image=load_png(png_a),
        ),
        ObjectGroup(
            name="g2",
            image_path="images/b.png",
            palettes=[NamedPalette("default", Palette(colbk=0, colpf0=60, colpf1=180, colpf2=132, colpf3=14))],
            image=load_png(png_b),
        ),
    ]
    proj.objects = [
        GameObject(id=1, name="brick", group="g1", tags=["wall"], region=StampRegion(0, 0, 1, 1)),
        GameObject(id=2, name="trim", group="g2", tags=["deco"], non_blockable=True, pickable=True, colpf3=True, region=StampRegion(1, 0, 1, 1)),
    ]
    assert proj.objects[0].pickable is False
    assert not win.objects_view._chk_pickable.isChecked()
    r1 = Room(
        id=1,
        name="K1",
        pos=(0, 0),
        row_groups=["g1"] * 12 + ["g2"] * 12,
        instances=[ObjectInstance(1, x, 0) for x in range(10)] + [ObjectInstance(2, 5, 12)],
    )
    r2 = Room(id=2, name="K2", pos=(3, 0), row_groups=["g1"] * ROOM_HEIGHT)
    r3 = Room(id=3, name="K3", pos=(6, 0), row_groups=["g2"] * ROOM_HEIGHT)
    proj.rooms = [r1, r2, r3]
    proj.teleports = [
        Teleport(TeleportEndpoint(1, 2, 2), TeleportEndpoint(2, 2, 2)),
        Teleport(TeleportEndpoint(2, 4, 4), TeleportEndpoint(3, 4, 4)),
    ]
    proj.start = StartPosition(room_id=1, x=1, y=1)
    proj.rebuild_glyph_tables()

    assert len(compute_room_groups(proj)) == 3
    win._bind_context()
    win._open_room_in_editor(1)
    rendered = win.renderer.render_room_image(proj, r1)
    assert (rendered.width(), rendered.height()) == (ROOM_DISPLAY_WIDTH, ROOM_DISPLAY_HEIGHT)
    win.canvas_view.repaint()
    win.room_editor_view.repaint()
    win.objects_view.repaint()

    proj_file = tmp_path / "acceptance.yaml"
    save_project(proj, proj_file)
    yaml_text = proj_file.read_text(encoding="utf-8")
    assert "version: 8" in yaml_text
    assert "repeat-x: 10" in yaml_text

    reloaded = load_project(proj_file)
    assert reloaded.missing_images == []
    assert reloaded.invalid_images == []
    assert reloaded.glyph_table_mismatches == []
    assert reloaded.project == proj
    win.close()


def test_pickable_amount_commands_and_gui_spinbox(qapp: QApplication, tmp_path: Path) -> None:
    """Verify Amount spin box enablement, Mode (a) placement, Mode (b) edit, copy/paste, and Undo/Redo."""
    png_a = _make_png(tmp_path / "images" / "a.png", 1)
    win = MainWindow()
    proj = win.project
    proj.object_groups = [
        ObjectGroup(
            name="g1",
            image_path="images/a.png",
            palettes=[NamedPalette("default", Palette(colbk=0, colpf0=40, colpf1=202, colpf2=148, colpf3=15))],
            image=load_png(png_a),
        )
    ]
    wall = GameObject(id=1, name="wall", group="g1", non_blockable=False, pickable=False, region=StampRegion(0, 0, 1, 1))
    potion = GameObject(id=2, name="health", group="g1", non_blockable=False, pickable=True, region=StampRegion(1, 0, 1, 1))
    proj.objects = [wall, potion]
    room = Room(id=1, name="K1", pos=(0, 0), row_groups=["g1"] * ROOM_HEIGHT)
    proj.rooms = [room]
    proj.start = StartPosition(room_id=1, x=0, y=0)
    proj.rebuild_glyph_tables()

    win._bind_context()
    win._open_room_in_editor(1)
    rev = win.room_editor_view
    canvas = rev._canvas

    # Non-pickable active object -> Amount spin box disabled and stays 0
    rev._object_list.setCurrentRow(0)
    assert not rev._amount_spin.isEnabled()
    assert rev._amount_spin.value() == 0

    # Pickable active object -> Amount spin box enabled; Mode (a) placement sets amount
    rev._object_list.setCurrentRow(1)
    assert rev._amount_spin.isEnabled()
    assert rev._amount_spin.value() == 0
    rev._amount_spin.setValue(35)
    assert canvas._placement_amount == 35

    # Place instance via command using canvas placement amount + copy/paste
    win.undo_stack.push_and_execute(
        AddInstancesCommand(room, [ObjectInstance(2, 5, 5, amount=canvas._placement_amount)])
    )
    assert room.instances[0].amount == 35

    # Copy/paste preserves amount
    canvas.select_indices({0})
    assert rev._amount_spin.isEnabled()
    assert rev._amount_spin.value() == 35
    canvas.copy_selection()
    canvas._hover_cell = (7, 5)
    canvas.paste_clipboard()
    assert len(room.instances) == 2
    assert room.instances[1].amount == 35

    # Mode (b) editing selected pickable instance creates undoable SetInstancesAmountCommand
    canvas.select_indices({1})
    rev._amount_spin.setValue(90)
    assert room.instances[1].amount == 90
    win.action_undo()
    assert room.instances[1].amount == 35
    win.action_redo()
    assert room.instances[1].amount == 90

    # Repaint canvas with overlay badge and confirm clean offscreen render size matches unmodified room
    canvas.repaint()
    img = win.renderer.render_room_image(proj, room)
    assert (img.width(), img.height()) == (ROOM_DISPLAY_WIDTH, ROOM_DISPLAY_HEIGHT)

    # SetInstancesAmountCommand rejects non-pickable objects with non-zero amount
    win.undo_stack.push_and_execute(AddInstancesCommand(room, [ObjectInstance(1, 0, 0)]))
    with pytest.raises(ValueError):
        SetInstancesAmountCommand(proj, room, [2], 10)

    # Toggling pickable OFF on GameObject clears placed amounts cleanly (undoable)
    cmd_unpick = UpdateObjectCommand(proj, potion, pickable=False)
    win.undo_stack.push_and_execute(cmd_unpick)
    assert all(inst.amount == 0 for inst in room.instances if inst.object_id == 2)
    win.action_undo()
    assert room.instances[0].amount == 35
    assert room.instances[1].amount == 90

    win.undo_stack.mark_clean()
    win.close()


def test_enemy_areas_panel_and_settings_strategies_offscreen_smoke(qapp: QApplication, tmp_path: Path) -> None:
    """Offscreen smoke test: MainWindow exposes EnemyAreasPanel and SettingsView strategy/sprite controls."""
    from room_editor.model.commands import AddEnemyAreaCommand, AddStrategyCommand
    from room_editor.model.enemies import EnemyArea

    win = MainWindow()
    proj = win.project
    proj.rooms.append(Room(id=1, name="K1", pos=(0, 0)))
    win._bind_context()
    win._open_room_in_editor(1)

    win.undo_stack.push_and_execute(AddStrategyCommand(proj, "patrol"))
    win.undo_stack.push_and_execute(
        AddEnemyAreaCommand(proj.rooms[0], EnemyArea(name="top", first_row=2, last_row=5))
    )
    win._refresh_all_views()

    assert win.settings_view._strategy_list.count() == 1
    assert win.room_editor_view._enemy_panel._area_list.count() == 1
    win.room_editor_view.repaint()
    win.settings_view.repaint()
    win.undo_stack.mark_clean()
    win.close()


def test_add_enemy_area_dialog_speed_and_pause_gui(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Offscreen GUI tests for AddEnemyAreaDialog (Enter/validation/focus/undo), Speed, and Pause."""
    from room_editor.io.enemy_sprites import load_enemy_sprites
    from room_editor.model.commands import AddEnemyAreaCommand, AddEnemyCommand
    from room_editor.model.enemies import EnemyArea, EnemyPlacement, EnemySpeed
    from room_editor.ui.enemy_areas_panel import AddEnemyAreaDialog

    import json

    spr_path = tmp_path / "sprites" / "enemies.sprite.json"
    spr_path.parent.mkdir(parents=True, exist_ok=True)
    spr_path.write_text(
        json.dumps(
            {
                "version": 1,
                "sprites": [
                    {
                        "id": 1,
                        "description": "robo",
                        "width": 8,
                        "height": 7,
                        "color": 30,
                        "frames": [{"pixels": ["00111100"] * 7}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    lib = load_enemy_sprites(spr_path)

    win = MainWindow()
    proj = win.project
    proj.enemy_sprites = lib
    proj.enemy_sprites_status = "ok"
    proj.settings.enemy_sprites_path = "sprites/enemies.sprite.json"
    room = Room(id=1, name="K1", pos=(0, 0))
    proj.rooms.append(room)
    win._bind_context()
    win._open_room_in_editor(1)

    panel = win.room_editor_view._enemy_panel
    # Seed one existing area at rows 5..8
    win.undo_stack.push_and_execute(
        AddEnemyAreaCommand(room, EnemyArea(name="mid", first_row=5, last_row=8))
    )
    win._refresh_all_views()
    assert (panel._spin_first_row.value(), panel._spin_last_row.value()) == (5, 8)

    # 1. Dialog prefills Start/End from panel spin boxes, handles Enter in all fields & inline validation
    dlg = AddEnemyAreaDialog(
        room,
        "new_band",
        panel._spin_first_row.value(),
        panel._spin_last_row.value(),
        panel,
    )
    assert (dlg._spin_first.value(), dlg._spin_last.value()) == (5, 8)
    dlg.show()
    qapp.processEvents()

    # Empty name + Enter in name field -> stays open, inline message, focus on _edit_name
    dlg._edit_name.setText("   ")
    dlg._edit_name.setFocus()
    QTest.keyClick(dlg._edit_name, Qt.Key.Key_Return)
    qapp.processEvents()
    assert dlg.result() != int(QDialog.DialogCode.Accepted)
    assert "empty" in dlg.error_message.lower()
    assert dlg._edit_name.hasFocus()

    # Duplicate name + OK click -> stays open, inline message, focus on _edit_name
    dlg._edit_name.setText("mid")
    assert dlg._btn_ok is not None
    dlg._btn_ok.click()
    qapp.processEvents()
    assert dlg.result() != int(QDialog.DialogCode.Accepted)
    assert "mid" in dlg.error_message
    assert dlg._edit_name.hasFocus()

    # Overlap + Enter in Start spin box -> stays open, message names conflicting area + rows, focus on Start
    dlg._edit_name.setText("lower")
    dlg._spin_first.setValue(4)
    dlg._spin_last.setValue(5)
    dlg._spin_first.setFocus()
    QTest.keyClick(dlg._spin_first, Qt.Key.Key_Return)
    qapp.processEvents()
    assert dlg.result() != int(QDialog.DialogCode.Accepted)
    assert "mid" in dlg.error_message and "5..8" in dlg.error_message
    assert dlg._spin_first.hasFocus() or (
        dlg._spin_first.lineEdit() is not None and dlg._spin_first.lineEdit().hasFocus()
    )

    # Start > End + Enter in End spin box -> stays open, inline message, focus on Start
    dlg._spin_first.setValue(12)
    dlg._spin_last.setValue(9)
    dlg._spin_last.setFocus()
    QTest.keyClick(dlg._spin_last, Qt.Key.Key_Return)
    qapp.processEvents()
    assert dlg.result() != int(QDialog.DialogCode.Accepted)
    assert "<=" in dlg.error_message
    assert dlg._spin_first.hasFocus() or (
        dlg._spin_first.lineEdit() is not None and dlg._spin_first.lineEdit().hasFocus()
    )

    # Valid touching 1-row area (9..9) + Enter in End spin box -> accepted & closes
    dlg._spin_first.setValue(9)
    dlg._spin_last.setValue(9)
    dlg._spin_last.setFocus()
    QTest.keyClick(dlg._spin_last, Qt.Key.Key_Return)
    qapp.processEvents()
    assert dlg.result() == int(QDialog.DialogCode.Accepted)
    assert (dlg.area_name, dlg.first_row, dlg.last_row) == ("lower", 9, 9)
    dlg.close()

    # 2. Panel _on_add_area Cancel leaves areas & undo stack untouched
    undo_len_before = len(win.undo_stack._undo_stack)
    monkeypatch.setattr(AddEnemyAreaDialog, "exec", lambda self: int(QDialog.DialogCode.Rejected))
    panel._on_add_area()
    assert len(room.enemy_areas) == 1
    assert len(win.undo_stack._undo_stack) == undo_len_before

    # 3. Panel _on_add_area Accept creates area in ONE undo step and selects it
    def _accept_upper(self: AddEnemyAreaDialog) -> int:
        # Panel spin boxes are still 5..8, but dialog edits independently to 0..4 (touching 5..8)
        self._edit_name.setText("upper")
        self._spin_first.setValue(0)
        self._spin_last.setValue(4)
        self._on_accept()
        return self.result()

    monkeypatch.setattr(AddEnemyAreaDialog, "exec", _accept_upper)
    panel._on_add_area()
    assert [(a.name, a.first_row, a.last_row) for a in room.enemy_areas] == [
        ("upper", 0, 4),
        ("mid", 5, 8),
    ]
    assert panel._area_list.currentRow() == 0
    assert (panel._spin_first_row.value(), panel._spin_last_row.value()) == (0, 4)

    # Single undo removes 'upper'; single redo restores it
    win.action_undo()
    assert [a.name for a in room.enemy_areas] == ["mid"]
    win.action_redo()
    assert [(a.name, a.first_row, a.last_row) for a in room.enemy_areas] == [
        ("upper", 0, 4),
        ("mid", 5, 8),
    ]

    # Editing Start/End of existing area in panel continues working
    panel._spin_last_row.setValue(3)
    assert (room.enemy_areas[0].first_row, room.enemy_areas[0].last_row) == (0, 3)

    # 4. Enemy Speed and Pause UI controls + undo/redo + enemy list text
    win.undo_stack.push_and_execute(
        AddEnemyCommand(proj, room, 0, EnemyPlacement(sprite_id=1, x=40, strategy="", colors=[30]))
    )
    panel.select_area_enemy(0, 0)
    assert panel._combo_speed.isEnabled()
    assert panel._combo_speed.currentData() == "medium"
    assert not panel._chk_pause.isChecked()
    assert not panel._spin_pause.isEnabled()
    assert "Medium" in panel._enemy_list.item(0).text()
    assert "Pause" not in panel._enemy_list.item(0).text()

    # Change speed to Fast (even without strategy)
    panel._combo_speed.setCurrentIndex(2)
    enemy = room.enemy_areas[0].enemies[0]
    assert enemy.speed == EnemySpeed.FAST
    assert "Fast" in panel._enemy_list.item(0).text()

    # Check Pause for the first time -> starts at 1 and enables spin box
    panel._chk_pause.setChecked(True)
    enemy = room.enemy_areas[0].enemies[0]
    assert panel._spin_pause.isEnabled()
    assert panel._spin_pause.value() == 1
    assert enemy.pause == 1
    assert "Pause 1 s" in panel._enemy_list.item(0).text()

    # Set Pause spin box to 0 -> valid distinct state ("Pause 0 s")
    panel._spin_pause.setValue(0)
    enemy = room.enemy_areas[0].enemies[0]
    assert enemy.pause == 0
    assert "Pause 0 s" in panel._enemy_list.item(0).text()

    # Uncheck Pause -> disabled, pause is None, list omits Pause
    panel._chk_pause.setChecked(False)
    enemy = room.enemy_areas[0].enemies[0]
    assert not panel._spin_pause.isEnabled()
    assert enemy.pause is None
    assert "Pause" not in panel._enemy_list.item(0).text()

    # Undo back through Pause None -> 0 -> 1 -> None -> Fast -> Medium
    win.action_undo()
    assert room.enemy_areas[0].enemies[0].pause == 0
    assert panel._chk_pause.isChecked() and panel._spin_pause.value() == 0
    win.action_undo()
    assert room.enemy_areas[0].enemies[0].pause == 1
    win.action_undo()
    assert room.enemy_areas[0].enemies[0].pause is None
    win.action_undo()
    assert room.enemy_areas[0].enemies[0].speed == EnemySpeed.MEDIUM

    win.undo_stack.mark_clean()
    win.close()


def test_enemy_vertical_y_spinbox_resize_refusal_and_2d_canvas_drag(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Offscreen GUI test for Enemy Y spinbox, chooser Y=0 default, shrink refusal, and 2D canvas drag."""
    import json

    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QMessageBox

    from room_editor.io.enemy_sprites import load_enemy_sprites
    from room_editor.model.commands import AddEnemyAreaCommand, AddEnemyCommand
    from room_editor.model.enemies import EnemyArea, EnemyPlacement
    from room_editor.ui.enemy_areas_panel import EnemySpriteChooserDialog

    spr_path = tmp_path / "sprites" / "enemies.sprite.json"
    spr_path.parent.mkdir(parents=True, exist_ok=True)
    spr_path.write_text(
        json.dumps(
            {
                "version": 1,
                "sprites": [
                    {
                        "id": 1,
                        "description": "drone",
                        "width": 8,
                        "height": 7,
                        "color": 30,
                        "frames": [{"pixels": ["00111100"] * 7}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    lib = load_enemy_sprites(spr_path)

    win = MainWindow()
    proj = win.project
    proj.enemy_sprites = lib
    proj.enemy_sprites_status = "ok"
    room = Room(id=1, name="K1", pos=(0, 0))
    proj.rooms.append(room)
    win._bind_context()
    win._open_room_in_editor(1)

    panel = win.room_editor_view._enemy_panel
    canvas = win.room_editor_view._canvas

    # 1. Add 4-row area (rows 2..5 -> 32 scanlines -> Y range 0..31), verify chooser Y defaults to 0
    win.undo_stack.push_and_execute(
        AddEnemyAreaCommand(room, EnemyArea(name="sky", first_row=2, last_row=5))
    )
    win._refresh_all_views()

    chooser = EnemySpriteChooserDialog(lib, win.renderer, panel, max_y=room.enemy_areas[0].max_enemy_y)
    assert (chooser._spin_y.minimum(), chooser._spin_y.maximum()) == (0, 31)
    assert chooser._spin_y.value() == 0
    chooser.close()

    win.undo_stack.push_and_execute(
        AddEnemyCommand(proj, room, 0, EnemyPlacement(sprite_id=1, x=40, y=0, colors=[30]))
    )
    win._refresh_all_views()
    panel.select_area_enemy(0, 0)
    assert (panel._spin_y.minimum(), panel._spin_y.maximum()) == (0, 31)
    assert panel._spin_y.value() == 0
    assert "x=40 y=0" in panel._enemy_list.item(0).text()

    # 2. Spin box Y edit + undo/redo
    panel._spin_y.setValue(20)
    assert room.enemy_areas[0].enemies[0].y == 20
    assert "y=20" in panel._enemy_list.item(0).text()
    win.action_undo()
    assert room.enemy_areas[0].enemies[0].y == 0
    win.action_redo()
    assert room.enemy_areas[0].enemies[0].y == 20

    # 3. Shrinking area via panel spin box below y=20 (e.g. 2 rows = 16 scanlines) is refused without clamping
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, msg: warnings.append(msg))
    panel._spin_last_row.setValue(3)  # rows 2..3 = 16 scanlines < y=20
    assert warnings and "drone" in warnings[0] and "y=20" in warnings[0]
    assert (room.enemy_areas[0].first_row, room.enemy_areas[0].last_row) == (2, 5)
    assert room.enemy_areas[0].enemies[0].y == 20
    assert (panel._spin_first_row.value(), panel._spin_last_row.value()) == (2, 5)

    # Lowering Y to 10 allows shrink to 2 rows (2..3 -> height 16 -> Y range updates to 0..15)
    panel._spin_y.setValue(10)
    panel._spin_last_row.setValue(3)
    assert (room.enemy_areas[0].first_row, room.enemy_areas[0].last_row) == (2, 3)
    assert (panel._spin_y.minimum(), panel._spin_y.maximum()) == (0, 15)

    # Expand back to 4 rows (2..5) for 2D drag tests
    panel._spin_last_row.setValue(5)
    assert (panel._spin_y.minimum(), panel._spin_y.maximum()) == (0, 31)
    panel._spin_y.setValue(0)
    canvas.repaint()

    # 4. 2D canvas drag in Select mode: snapped by default (4 clocks X, 8 scanlines Y), 1 undo step
    win.room_editor_view.set_tool("select")
    # Enemy at x=40, y=0 in area rows 2..5 (bottom_scanline = 48). At zoom=2, px_scale_x=4, px_scale_y=2.
    # Center of sprite: x_px = (40 + 4) * 4 = 176, y_px = (48 - 3) * 2 = 90
    start_pos = QPointF(176.0, 90.0)
    press_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        start_pos,
        start_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mousePressEvent(press_ev)
    assert canvas._enemy_drag_mode == "enemy"

    # Drag right by 13 clocks (+52 px -> snaps to +12 clocks = 52) and up by 15 scanlines (-30 px -> snaps to 16)
    move_pos = QPointF(start_pos.x() + 13 * 4, start_pos.y() - 15 * 2)
    move_ev = QMouseEvent(
        QEvent.Type.MouseMove,
        move_pos,
        move_pos,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mouseMoveEvent(move_ev)
    assert (canvas._enemy_drag_preview_x, canvas._enemy_drag_preview_y) == (52, 16)

    rel_ev = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        move_pos,
        move_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mouseReleaseEvent(rel_ev)
    assert (room.enemy_areas[0].enemies[0].x, room.enemy_areas[0].enemies[0].y) == (52, 16)

    # Single undo reverts BOTH x and y!
    win.action_undo()
    assert (room.enemy_areas[0].enemies[0].x, room.enemy_areas[0].enemies[0].y) == (40, 0)
    win.action_redo()
    assert (room.enemy_areas[0].enemies[0].x, room.enemy_areas[0].enemies[0].y) == (52, 16)

    # 5. Fine drag with Shift modifier (1-clock X, 1-scanline Y)
    start2 = QPointF((52 + 4) * 4, (48 - 16 - 3) * 2)
    canvas.mousePressEvent(
        QMouseEvent(
            QEvent.Type.MouseButtonPress,
            start2,
            start2,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ShiftModifier,
        )
    )
    fine_move = QPointF(start2.x() + 3 * 4, start2.y() - 5 * 2)
    canvas.mouseMoveEvent(
        QMouseEvent(
            QEvent.Type.MouseMove,
            fine_move,
            fine_move,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert (canvas._enemy_drag_preview_x, canvas._enemy_drag_preview_y) == (55, 21)
    canvas.mouseReleaseEvent(
        QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            fine_move,
            fine_move,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert (room.enemy_areas[0].enemies[0].x, room.enemy_areas[0].enemies[0].y) == (55, 21)

    win.undo_stack.mark_clean()
    win.close()


def test_objects_panel_filters_by_selected_group_and_clears_stale_selection(
    qapp: QApplication, tmp_path: Path
) -> None:
    """GUI test: switching groups in ObjectsView & RoomEditorView filters objects and clears stale state."""
    png_a = _make_png(tmp_path / "images" / "a.png", 1)
    png_b = _make_png(tmp_path / "images" / "b.png", 2)

    win = MainWindow()
    proj = win.project
    proj.tags = ["shared", "only_g1"]
    proj.object_groups = [
        ObjectGroup(
            name="g1",
            image_path="images/a.png",
            palettes=[NamedPalette("default", Palette())],
            image=load_png(png_a),
        ),
        ObjectGroup(
            name="g2",
            image_path="images/b.png",
            palettes=[NamedPalette("default", Palette())],
            image=load_png(png_b),
        ),
        ObjectGroup(
            name="g3_empty",
            image_path="",
            palettes=[NamedPalette("default", Palette())],
            image=None,
        ),
    ]
    proj.objects = [
        GameObject(id=1, name="brick", group="g1", tags=["shared", "only_g1"], region=StampRegion(0, 0, 1, 1)),
        GameObject(id=2, name="pillar", group="g1", tags=[], region=StampRegion(1, 0, 1, 1)),
        GameObject(id=3, name="crystal", group="g2", tags=["shared"], region=StampRegion(0, 0, 1, 1)),
    ]
    proj.rooms = [Room(id=1, name="K1", pos=(0, 0), row_groups=["g1"] * ROOM_HEIGHT)]
    proj.rebuild_glyph_tables()
    win._bind_context()

    ov = win.objects_view

    def _listed_ids() -> list[int]:
        return [
            int(ov._obj_list.item(i).data(Qt.ItemDataRole.UserRole))
            for i in range(ov._obj_list.count())
        ]

    # Initially g1 is selected -> lists only g1's objects [1, 2]
    assert ov._selected_group_name == "g1"
    assert _listed_ids() == [1, 2]

    # Select object #1 in g1 -> properties panel populated
    ov._obj_list.setCurrentRow(0)
    assert ov._selected_object_id == 1
    assert ov._edit_obj_name.text() == "brick"
    assert ov._btn_del_obj.isEnabled()
    assert ov._btn_apply_obj.isEnabled()
    assert ov._tag_checkboxes["shared"].isChecked()

    # Switch to g2 in the real QListWidget -> lists only g2's object [3], clears stale selection
    ov._group_list.setCurrentRow(1)
    assert ov._selected_group_name == "g2"
    assert _listed_ids() == [3]
    assert ov._selected_object_id is None
    assert ov._obj_list.currentRow() == -1
    assert ov._edit_obj_name.text() == ""
    assert not ov._btn_del_obj.isEnabled()
    assert not ov._btn_apply_obj.isEnabled()
    assert not ov._tag_checkboxes["shared"].isChecked()
    assert ov._stamp_widget._selected_object is None

    # Global tag filter persists across group switches and intersects with group
    idx_only_g1 = ov._combo_tag_filter.findData("only_g1")
    assert idx_only_g1 > 0
    ov._combo_tag_filter.setCurrentIndex(idx_only_g1)
    assert _listed_ids() == []  # g2 has no object tagged only_g1
    ov._group_list.setCurrentRow(0)  # switch back to g1 -> tag filter preserved!
    assert ov._combo_tag_filter.currentData() == "only_g1"
    assert _listed_ids() == [1]

    # Clear tag filter and switch to empty group g3_empty -> empty list, +Add Object still enabled
    ov._combo_tag_filter.setCurrentIndex(0)
    ov._group_list.setCurrentRow(2)
    assert _listed_ids() == []
    assert ov._btn_add_obj.isEnabled()

    # RoomEditorView: no "All Groups", scoped to selected group, cancels placement tool on group switch,
    # preserves global tag filter, leaves placed instances of other groups editable, disables placement when empty.
    rev = win.room_editor_view
    assert rev._filter_group.findData("") == -1  # No "All Groups" entry
    assert rev._filter_group.currentData() == "g1"
    assert [
        int(rev._object_list.item(i).data(Qt.ItemDataRole.UserRole))
        for i in range(rev._object_list.count())
    ] == [1, 2]

    # Place a g1 instance on canvas, activate stamp tool with obj #1
    proj.rooms[0].instances.append(ObjectInstance(1, 4, 4))
    rev.set_tool("stamp")
    rev._object_list.setCurrentRow(0)
    rev._canvas._hover_cell = (6, 6)
    assert rev._canvas._active_object is not None and rev._canvas._active_object.id == 1
    assert len(rev._canvas._preview_instances()) == 1

    # Switch to g2 -> lists only [3], cancels stamp tool -> "select", clears active object & ghost preview
    rev._filter_group.setCurrentIndex(rev._filter_group.findData("g2"))
    assert rev._canvas._active_object is None
    assert rev._canvas._tool == "select"
    assert rev._canvas._preview_instances() == []
    assert [
        int(rev._object_list.item(i).data(Qt.ItemDataRole.UserRole))
        for i in range(rev._object_list.count())
    ] == [3]
    # Placed g1 instance remains on canvas and selectable
    assert len(proj.rooms[0].instances) == 1
    rev._canvas.select_indices({0})
    assert rev._canvas.selected_indices() == {0}

    # Global tag filter in RoomEditorView persists across group switch and intersects with group
    rev._filter_tag.setCurrentIndex(rev._filter_tag.findData("only_g1"))
    assert rev._object_list.count() == 0
    rev._filter_group.setCurrentIndex(rev._filter_group.findData("g1"))
    assert rev._filter_tag.currentData() == "only_g1"
    assert [
        int(rev._object_list.item(i).data(Qt.ItemDataRole.UserRole))
        for i in range(rev._object_list.count())
    ] == [1]

    # Clear tag filter and switch to empty group g3_empty -> empty list
    rev._filter_tag.setCurrentIndex(0)
    rev._filter_group.setCurrentIndex(rev._filter_group.findData("g3_empty"))
    assert rev._object_list.count() == 0

    # Deleting all groups empties Objects panel and RoomEditorView palette, disables placement tools
    proj.object_groups.clear()
    ov.refresh()
    rev.refresh()
    assert _listed_ids() == []
    assert not ov._btn_add_obj.isEnabled()
    assert not ov._btn_del_obj.isEnabled()
    assert not ov._btn_apply_obj.isEnabled()
    assert rev._object_list.count() == 0
    assert not rev._tool_buttons["stamp"].isEnabled()
    assert not rev._tool_buttons["fill"].isEnabled()
    assert not rev._tool_buttons["line"].isEnabled()
    assert not rev._tool_buttons["rect"].isEnabled()
    rev.set_tool("stamp")
    assert rev._canvas._tool == "select"

    win.undo_stack.mark_clean()
    win.close()
