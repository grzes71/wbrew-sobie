from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from sprite_studio.main import MainWindow
from sprite_studio.models import Frame, Sprite


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["-platform", "offscreen"])
    return app


def _mouse_event(event_type: QEvent.Type, x: int, y: int, button: Qt.MouseButton) -> QMouseEvent:
    pt = QPointF(float(x), float(y))
    buttons = button if event_type != QEvent.MouseButtonRelease else Qt.NoButton
    return QMouseEvent(event_type, pt, pt, button, buttons, Qt.NoModifier)


def test_select_copy_and_paste_region_with_undo_redo(qapp: QApplication) -> None:
    MainWindow.clipboard_frame_pixels = None
    MainWindow.clipboard_is_partial = False

    win = MainWindow()
    spr = Sprite(id=1, height=4, color_mode=4)
    f0 = Frame(pixels=[
        "01230000",
        "03210000",
        "00000000",
        "00000000",
    ])
    f1 = Frame(pixels=[
        "00000000",
        "00000000",
        "00000000",
        "00000000",
    ])
    spr.frames = [f0, f1]
    win.project.sprites.append(spr)
    win._on_sprite_selected(spr)
    win._on_frame_selected(0)

    canvas = win.pixel_editor.canvas
    z = canvas.zoom

    # Switch to Select tool and drag-select (1,0)..(3,1) -> 3x2 region ("123", "321")
    win.pixel_editor.set_tool_mode("select")
    canvas.mousePressEvent(_mouse_event(QEvent.MouseButtonPress, 1 * z + 1, 0 * z + 1, Qt.LeftButton))
    canvas.mouseMoveEvent(_mouse_event(QEvent.MouseMove, 3 * z + 1, 1 * z + 1, Qt.LeftButton))
    canvas.mouseReleaseEvent(_mouse_event(QEvent.MouseButtonRelease, 3 * z + 1, 1 * z + 1, Qt.LeftButton))

    assert win.pixel_editor.get_selection() == QRect(1, 0, 3, 2)

    # Copy selection
    win._on_copy_frame(0)
    assert MainWindow.clipboard_is_partial is True
    assert MainWindow.clipboard_frame_pixels == ["123", "321"]

    # Switch to frame 1 -> selection clears; trigger Paste -> enters paste preview mode
    win._on_frame_selected(1)
    assert win.pixel_editor.get_selection() is None

    win._on_paste_frame(1)
    assert canvas.is_paste_mode() is True

    # Move preview to (4, 2) and click to commit
    canvas.mouseMoveEvent(_mouse_event(QEvent.MouseMove, 4 * z + 1, 2 * z + 1, Qt.NoButton))
    assert canvas.paste_preview_pos == (4, 2)
    canvas.mousePressEvent(_mouse_event(QEvent.MouseButtonPress, 4 * z + 1, 2 * z + 1, Qt.LeftButton))

    assert canvas.is_paste_mode() is False
    assert f1.pixels == [
        "00000000",
        "00000000",
        "00001230",
        "00003210",
    ]

    # Undo restores original frame, Redo reapplies paste
    win._undo()
    assert f1.pixels == ["00000000"] * 4
    win._redo()
    assert f1.pixels == [
        "00000000",
        "00000000",
        "00001230",
        "00003210",
    ]


def test_partial_paste_clips_at_bounds_and_clamps_2color_and_cancels(qapp: QApplication) -> None:
    MainWindow.clipboard_frame_pixels = ["123", "320"]
    MainWindow.clipboard_is_partial = True

    win = MainWindow()
    spr = Sprite(id=2, height=3, color_mode=2)
    spr.frames = [Frame(pixels=["00000000", "00000000", "00000000"])]
    win.project.sprites.append(spr)
    win._on_sprite_selected(spr)
    win._on_frame_selected(0)

    canvas = win.pixel_editor.canvas
    z = canvas.zoom

    # Start paste and cancel via Escape
    win._on_paste_frame(0)
    assert canvas.is_paste_mode() is True
    canvas.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    assert canvas.is_paste_mode() is False
    assert spr.frames[0].pixels == ["00000000"] * 3

    # Start paste and place near bottom-right corner (6, 2) -> clipped to 2x1 and clamped to 2-color ('1','1')
    win._on_paste_frame(0)
    canvas.mousePressEvent(_mouse_event(QEvent.MouseButtonPress, 6 * z + 1, 2 * z + 1, Qt.LeftButton))
    assert spr.frames[0].pixels == [
        "00000000",
        "00000000",
        "00000011",
    ]


def test_copy_paste_without_selection_still_copies_full_frame(qapp: QApplication) -> None:
    MainWindow.clipboard_frame_pixels = None
    MainWindow.clipboard_is_partial = False

    win = MainWindow()
    spr = Sprite(id=3, height=2, color_mode=2)
    spr.frames = [
        Frame(pixels=["11000011", "00111100"]),
        Frame(pixels=["00000000", "00000000"]),
    ]
    win.project.sprites.append(spr)
    win._on_sprite_selected(spr)
    win._on_frame_selected(0)

    win._on_copy_frame(0)
    assert MainWindow.clipboard_is_partial is False
    assert MainWindow.clipboard_frame_pixels == ["11000011", "00111100"]

    win._on_frame_selected(1)
    win._on_paste_frame(1)
    assert win.pixel_editor.canvas.is_paste_mode() is False
    assert spr.frames[1].pixels == ["11000011", "00111100"]


def test_selection_scoped_transforms_in_select_mode(qapp: QApplication) -> None:
    win = MainWindow()
    spr = Sprite(id=4, height=4, color_mode=4)
    base = [
        "11111111",
        "10123001",
        "10300101",
        "11111111",
    ]
    spr.frames = [Frame(pixels=list(base))]
    win.project.sprites.append(spr)
    win._on_sprite_selected(spr)
    win._on_frame_selected(0)

    # Select interior 4x2 region x=2..5, y=1..2: ["1230", "3001"]
    win.pixel_editor.set_tool_mode("select")
    win.pixel_editor.canvas.selection_rect = QRect(2, 1, 4, 2)

    # H Mirror inside selection
    win._on_mirror_h_frame(0)
    assert spr.frames[0].pixels == [
        "11111111",
        "10032101",
        "10100301",
        "11111111",
    ]
    win._undo()
    assert spr.frames[0].pixels == base

    # V Mirror inside selection
    win._on_mirror_v_frame(0)
    assert spr.frames[0].pixels == [
        "11111111",
        "10300101",
        "10123001",
        "11111111",
    ]
    win._undo()

    # Inverse inside selection (4-color: 0<->3, 1<->2)
    win._on_inverse_frame(0)
    assert spr.frames[0].pixels == [
        "11111111",
        "10210301",
        "10033201",
        "11111111",
    ]
    win._undo()

    # Clear inside selection
    win._on_clear_frame(0)
    assert spr.frames[0].pixels == [
        "11111111",
        "10000001",
        "10000001",
        "11111111",
    ]
    win._undo()

    # Shift Left / Right / Up / Down inside selection
    win._on_shift_frame("left")
    assert spr.frames[0].pixels == [
        "11111111",
        "10230001",
        "10001001",
        "11111111",
    ]
    win._undo()

    win._on_shift_frame("right")
    assert spr.frames[0].pixels == [
        "11111111",
        "10012301",
        "10030001",
        "11111111",
    ]
    win._undo()

    win._on_shift_frame("up")
    assert spr.frames[0].pixels == [
        "11111111",
        "10300101",
        "10000001",
        "11111111",
    ]
    win._undo()

    win._on_shift_frame("down")
    assert spr.frames[0].pixels == [
        "11111111",
        "10000001",
        "10123001",
        "11111111",
    ]
    win._undo()

    # In Draw mode, even if a selection_rect exists, transforms apply to the full frame
    win.pixel_editor.set_tool_mode("draw")
    win._on_clear_frame(0)
    assert spr.frames[0].pixels == ["00000000"] * 4

