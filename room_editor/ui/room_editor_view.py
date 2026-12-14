"""Room Editor tab: 40x24 layout editing, per-row groups, tools, and selection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from room_editor.model.commands import (
    AddInstancesCommand,
    RemoveInstancesCommand,
    ReorderNonBlockableCommand,
    ResizeEnemyAreaCommand,
    SetInstancesAmountCommand,
    SetRoomRowGroupsCommand,
    UndoStack,
    UpdateEnemyCommand,
    ZOrderAction,
)
from room_editor.model.enemies import (
    ENEMY_AREA_MAX_PLAYERS,
    EnemyArea,
    EnemySpriteDef,
    compute_enemy_preview_geometry,
    snap_enemy_x,
    snap_enemy_y,
    validate_area_resize_enemies,
    validate_area_rows,
)
from room_editor.model.graph import compute_edge_passages, get_adjacent_rooms
from room_editor.model.objects_panel import PLACEMENT_TOOLS, RoomPaletteViewModel
from room_editor.model.palette import PalPaletteTable
from room_editor.model.project import (
    ANTIC4_PIXEL_ASPECT_X,
    MAX_INSTANCE_AMOUNT,
    ROOM_HEIGHT,
    ROOM_PIXEL_WIDTH,
    ROOM_WIDTH,
    GameObject,
    ObjectInstance,
    Project,
    Room,
    RowAssignment,
)
from room_editor.model.tools import (
    compute_fill_placements,
    compute_line_placements,
    compute_rect_placements,
)
from room_editor.ui.enemy_areas_panel import EnemyAreasPanel
from room_editor.ui.rendering_qt import CHAR_PX_H, CHAR_PX_W, QtRenderer

ToolName = Literal["stamp", "eraser", "fill", "line", "rect", "select"]


class RowGroupGutter(QWidget):
    """24-row interactive gutter showing each row's (group, palette) and color chip."""

    row_clicked = Signal(int, bool)  # (row_index, shift_held)

    def __init__(self, pal_table: PalPaletteTable, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pal_table = pal_table
        self._project: Project | None = None
        self._room: Room | None = None
        self._zoom = 2
        self._selected_row: int | None = None
        self.setFixedWidth(196)
        self._update_height()

    def set_context(self, project: Project | None, room: Room | None) -> None:
        self._project = project
        self._room = room
        self.update()

    def set_zoom(self, zoom: int) -> None:
        self._zoom = zoom
        self._update_height()
        self.update()

    def set_selected_row(self, row: int | None) -> None:
        self._selected_row = row
        self.update()

    def _update_height(self) -> None:
        self.setFixedHeight(ROOM_HEIGHT * CHAR_PX_H * self._zoom)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(34, 36, 42))
        row_h = CHAR_PX_H * self._zoom
        font = painter.font()
        font.setPointSize(8)
        painter.setFont(font)

        chip_w = 24
        for r in range(ROOM_HEIGHT):
            y = r * row_h
            rect = QRect(0, y, self.width() - 1, row_h)
            if r == self._selected_row:
                painter.fillRect(rect, QColor(65, 95, 145))
            elif r % 2 == 1:
                painter.fillRect(rect, QColor(40, 42, 50))
            painter.setPen(QColor(70, 74, 86))
            painter.drawRect(rect)

            ra = self._room.row_groups[r] if self._room else RowAssignment()
            grp = (
                self._project.get_group(ra.group)
                if self._project is not None and ra.group
                else None
            )
            pal = grp.get_palette(ra.palette) if grp is not None else None
            valid = grp is not None and pal is not None

            # Palette swatch chip (COLBK + 4 PF bars)
            chip_rect = QRect(3, y + 2, chip_w, max(4, row_h - 4))
            if valid and pal is not None:
                bg_rgb = self._pal_table.rgb(pal.colbk)
                painter.fillRect(chip_rect, QColor(*bg_rgb))
                sub_w = max(1, (chip_rect.width() - 2) // 4)
                for slot in range(1, 5):
                    s_rgb = self._pal_table.rgb(pal.color_for_slot(slot))
                    painter.fillRect(
                        chip_rect.left() + 1 + (slot - 1) * sub_w,
                        chip_rect.top() + 2,
                        sub_w,
                        max(2, chip_rect.height() - 4),
                        QColor(*s_rgb),
                    )
                painter.setPen(QColor(110, 115, 130))
                painter.drawRect(chip_rect)
            else:
                painter.fillRect(chip_rect, QColor(125, 50, 50))

            if not ra.group:
                label = f"{r:02d}: (none)"
            elif grp is not None and (not ra.palette or ra.palette == grp.default_palette_name):
                label = f"{r:02d}: {ra.group}"
            else:
                label = f"{r:02d}: {ra.group}/{ra.palette}"

            painter.setPen(QColor(225, 225, 230) if valid else QColor(235, 95, 95))
            painter.drawText(
                rect.adjusted(chip_w + 8, 0, -4, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label,
            )
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            row = int(event.position().y() // (CHAR_PX_H * self._zoom))
            if 0 <= row < ROOM_HEIGHT:
                shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self.row_clicked.emit(row, shift)


class RoomGridCanvas(QWidget):
    """40x24 interactive ANTIC 4 room layout canvas with tool previews, enemy areas, and selection."""

    cursor_moved = Signal(int, int, int, str, str)  # (x, y, char_code, row_group, row_palette)
    zoom_changed = Signal(int)
    model_changed = Signal()
    selection_changed = Signal()
    enemy_selection_changed = Signal(int, int)  # (area_idx, enemy_idx)

    _AREA_BAND_COLORS = (
        QColor(70, 195, 220),
        QColor(235, 165, 55),
        QColor(180, 110, 240),
        QColor(95, 215, 130),
        QColor(235, 100, 145),
    )

    def __init__(self, renderer: QtRenderer, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._renderer = renderer
        self._project = Project()
        self._undo_stack = UndoStack()
        self._room: Room | None = None
        self._active_object: GameObject | None = None
        self._placement_amount: int = 0
        self._tool: ToolName = "stamp"
        self._zoom = 2
        self._show_grid = True

        self._hover_cell: tuple[int, int] | None = None
        self._last_stamp_cell: tuple[int, int] | None = None
        self._drag_start_cell: tuple[int, int] | None = None
        self._drag_current_cell: tuple[int, int] | None = None
        self._selected_indices: set[int] = set()
        self._clipboard: list[tuple[int, int, int, int]] = []  # (object_id, dx, dy, amount)
        self._frame_overrides: dict[int, int] = {}
        self._enemy_frame_overrides: dict[int, int] = {}
        self._selected_enemy_area: int = -1
        self._selected_enemy_idx: int = -1
        self._enemy_drag_mode: str | None = None
        self._enemy_drag_area_idx: int = -1
        self._enemy_drag_enemy_idx: int = -1
        self._enemy_drag_preview_rows: tuple[int, int] | None = None
        self._enemy_drag_preview_x: int | None = None
        self._enemy_drag_preview_y: int | None = None
        self._enemy_drag_x_offset: float = 0.0
        self._enemy_drag_y_bottom_offset: float = 0.0

        self.setMouseTracking(True)
        self._update_size()

    def set_frame_overrides(self, overrides: Mapping[int, int] | None) -> None:
        self._frame_overrides = dict(overrides) if overrides else {}
        self.update()

    def set_enemy_frame_overrides(self, overrides: Mapping[int, int] | None) -> None:
        self._enemy_frame_overrides = dict(overrides) if overrides else {}
        self.update()

    def set_selected_enemy_area_and_enemy(self, area_idx: int, enemy_idx: int) -> None:
        self._selected_enemy_area = int(area_idx)
        self._selected_enemy_idx = int(enemy_idx)
        self.update()

    def set_context(self, project: Project, undo_stack: UndoStack, room: Room | None) -> None:
        self._project = project
        self._undo_stack = undo_stack
        selection_cleared = False
        if self._room is not room:
            selection_cleared = bool(self._selected_indices)
            self._selected_indices.clear()
            self._selected_enemy_area = 0 if (room is not None and room.enemy_areas) else -1
            self._selected_enemy_idx = -1
        self._room = room
        self.update()
        if selection_cleared:
            self.selection_changed.emit()

    def set_active_object(self, obj: GameObject | None) -> None:
        self._active_object = obj
        if obj is None:
            self._drag_start_cell = None
            self._drag_current_cell = None
            self._last_stamp_cell = None
        self.update()

    def set_placement_amount(self, amount: int) -> None:
        self._placement_amount = max(0, min(MAX_INSTANCE_AMOUNT, int(amount)))

    def select_indices(self, indices: set[int]) -> None:
        if self._room is None:
            new_sel: set[int] = set()
        else:
            n = len(self._room.instances)
            new_sel = {i for i in indices if 0 <= i < n}
        if new_sel != self._selected_indices:
            self._selected_indices = new_sel
            self.update()
            self.selection_changed.emit()

    def set_tool(self, tool: ToolName) -> None:
        self._tool = tool
        self._drag_start_cell = None
        self._drag_current_cell = None
        self.update()

    def set_show_grid(self, show: bool) -> None:
        self._show_grid = show
        self.update()

    def set_zoom(self, zoom: int) -> None:
        self._zoom = max(1, min(6, int(zoom)))
        self._update_size()
        self.zoom_changed.emit(self._zoom)
        self.update()

    def selected_indices(self) -> set[int]:
        return set(self._selected_indices)

    def _cell_w(self) -> int:
        return CHAR_PX_W * self._zoom

    def _cell_h(self) -> int:
        return CHAR_PX_H * self._zoom

    def _update_size(self) -> None:
        self.setFixedSize(ROOM_WIDTH * self._cell_w(), ROOM_HEIGHT * self._cell_h())

    def _point_to_cell(self, pos) -> tuple[int, int]:
        cx = max(0, min(ROOM_WIDTH - 1, int(pos.x() // self._cell_w())))
        cy = max(0, min(ROOM_HEIGHT - 1, int(pos.y() // self._cell_h())))
        return cx, cy

    def _preview_instances(self) -> list[ObjectInstance]:
        if self._room is None or self._active_object is None:
            return []
        if self._tool == "stamp" and self._hover_cell is not None:
            eff_amt = self._placement_amount if self._active_object.pickable else 0
            return [ObjectInstance(self._active_object.id, self._hover_cell[0], self._hover_cell[1], amount=eff_amt)]
        if self._tool == "line" and self._drag_start_cell and self._drag_current_cell:
            return compute_line_placements(
                self._project,
                self._room,
                self._active_object,
                self._drag_start_cell[0],
                self._drag_start_cell[1],
                self._drag_current_cell[0],
                self._drag_current_cell[1],
                amount=self._placement_amount,
            )
        if self._tool == "rect" and self._drag_start_cell and self._drag_current_cell:
            return compute_rect_placements(
                self._project,
                self._room,
                self._active_object,
                self._drag_start_cell[0],
                self._drag_start_cell[1],
                self._drag_current_cell[0],
                self._drag_current_cell[1],
                amount=self._placement_amount,
            )
        return []

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(24, 24, 28))
        if self._room is None:
            painter.setPen(QColor(170, 170, 180))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No room selected.")
            painter.end()
            return

        cw = self._cell_w()
        ch = self._cell_h()

        # Render faithful ANTIC 4 room image (with optional UI-only animation frame overrides)
        room_img = self._renderer.render_room_image(
            self._project, self._room, frame_overrides=self._frame_overrides or None
        )
        painter.drawImage(self.rect(), room_img)

        # Grid overlay
        if self._show_grid:
            painter.setPen(QPen(QColor(255, 255, 255, 38), 1))
            for x in range(1, ROOM_WIDTH):
                painter.drawLine(x * cw, 0, x * cw, self.height())
            for y in range(1, ROOM_HEIGHT):
                painter.drawLine(0, y * ch, self.width(), y * ch)

        # Edge passage markers against adjacent rooms (F-4, 3.6)
        neighbors = get_adjacent_rooms(self._project, self._room)
        for direction, nb in neighbors.items():
            open_set = set(compute_edge_passages(self._project, self._room, nb))
            if direction in ("left", "right"):
                px = 0 if direction == "left" else self.width() - 4
                for y in range(ROOM_HEIGHT):
                    color = QColor(70, 240, 110, 200) if y in open_set else QColor(220, 60, 60, 150)
                    painter.fillRect(px, y * ch + 1, 4, ch - 2, color)
            else:
                py = 0 if direction == "top" else self.height() - 4
                for x in range(ROOM_WIDTH):
                    color = QColor(70, 240, 110, 200) if x in open_set else QColor(220, 60, 60, 150)
                    painter.fillRect(x * cw + 1, py, cw - 2, 4, color)

        # Teleport and Start overlays
        for tp in self._project.teleports:
            for ep in (tp.a, tp.b):
                if ep.room_id == self._room.id:
                    obj = self._project.get_object(ep.object_id) if ep.object_id > 0 else None
                    ow = obj.w if obj is not None else 1
                    oh = obj.h if obj is not None else 1
                    r = QRect(ep.x * cw + 2, ep.y * ch + 2, ow * cw - 4, oh * ch - 4)
                    painter.setPen(QPen(QColor(255, 95, 220), 2))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(r)

        if self._project.start and self._project.start.room_id == self._room.id:
            sx, sy = self._project.start.x, self._project.start.y
            r = QRect(sx * cw + 1, sy * ch + 1, cw - 2, ch - 2)
            painter.setPen(QPen(QColor(255, 225, 40), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(r)

        if self._project.end and self._project.end.room_id == self._room.id:
            ex, ey = self._project.end.x, self._project.end.y
            r = QRect(ex * cw + 1, ey * ch + 1, cw - 2, ch - 2)
            painter.setPen(QPen(QColor(70, 235, 110), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(r)

        # Pickable instance amount badges (UI-only overlay; never affects exported render)
        objects_by_id = {o.id: o for o in self._project.objects}
        badge_font = QFont(painter.font())
        badge_font.setPointSize(max(7, min(10, ch // 2)))
        badge_font.setBold(True)
        painter.setFont(badge_font)
        fm = painter.fontMetrics()
        for inst in self._room.instances:
            if inst.amount <= 0:
                continue
            obj = objects_by_id.get(inst.object_id)
            if obj is None or not obj.pickable:
                continue
            label = str(inst.amount)
            text_w = fm.horizontalAdvance(label)
            text_h = fm.height()
            box_w = text_w + 4
            box_h = max(10, text_h)
            bx = inst.x * cw + 1
            by = inst.y * ch + 1
            badge_rect = QRect(bx, by, box_w, box_h)
            painter.fillRect(badge_rect, QColor(0, 0, 0, 195))
            painter.setPen(QColor(255, 240, 110))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, label)

        # Selected instances highlight
        for idx in self._selected_indices:
            if 0 <= idx < len(self._room.instances):
                inst = self._room.instances[idx]
                obj = objects_by_id.get(inst.object_id)
                w_cells = obj.w if obj else 1
                h_cells = obj.h if obj else 1
                painter.setPen(QPen(QColor(90, 200, 255), 2))
                painter.setBrush(QBrush(QColor(90, 200, 255, 50)))
                painter.drawRect(inst.x * cw, inst.y * ch, w_cells * cw, h_cells * ch)

        # Enemy areas and enemy sprites (bottom-aligned to band bottom, clipped to band)
        self._paint_enemy_areas(painter, ch)

        # Select marquee
        if self._tool == "select" and self._drag_start_cell and self._drag_current_cell:
            x0 = min(self._drag_start_cell[0], self._drag_current_cell[0])
            y0 = min(self._drag_start_cell[1], self._drag_current_cell[1])
            x1 = max(self._drag_start_cell[0], self._drag_current_cell[0])
            y1 = max(self._drag_start_cell[1], self._drag_current_cell[1])
            painter.setPen(QPen(QColor(120, 210, 255), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(QBrush(QColor(120, 210, 255, 40)))
            painter.drawRect(x0 * cw, y0 * ch, (x1 - x0 + 1) * cw, (y1 - y0 + 1) * ch)

        # Stamp / line / rect hover preview
        if self._active_object is not None:
            for inst in self._preview_instances():
                ok, _ = self._project.can_place_instance(
                    self._room, inst.object_id, inst.x, inst.y
                )
                color = QColor(80, 235, 120) if ok else QColor(245, 70, 70)
                painter.setPen(QPen(color, 2))
                painter.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 60)))
                painter.drawRect(
                    inst.x * cw,
                    inst.y * ch,
                    self._active_object.w * cw,
                    self._active_object.h * ch,
                )

        painter.end()

    def _paint_enemy_areas(self, painter: QPainter, ch: int) -> None:
        if self._room is None:
            return
        px_scale_x = ANTIC4_PIXEL_ASPECT_X * self._zoom
        px_scale_y = self._zoom
        lbl_font = QFont(painter.font())
        lbl_font.setPointSize(max(7, min(10, ch // 2)))
        lbl_font.setBold(True)
        painter.setFont(lbl_font)
        fm = painter.fontMetrics()

        for a_idx, area in enumerate(self._room.enemy_areas):
            r0 = max(0, min(ROOM_HEIGHT - 1, area.first_row))
            r1 = max(r0, min(ROOM_HEIGHT - 1, area.last_row))
            band_top = r0 * ch
            band_h = (r1 - r0 + 1) * ch
            band_rect = QRect(0, band_top, self.width(), band_h)
            base_col = self._AREA_BAND_COLORS[a_idx % len(self._AREA_BAND_COLORS)]
            is_sel_area = a_idx == self._selected_enemy_area

            fill_col = QColor(base_col.red(), base_col.green(), base_col.blue(), 55 if is_sel_area else 34)
            painter.fillRect(band_rect, fill_col)

            # Draw enemies clipped to band_rect, bottom-aligned at band bottom minus y
            painter.save()
            painter.setClipRect(band_rect)
            for e_idx, enemy in enumerate(area.enemies):
                is_dragging_this = (
                    self._enemy_drag_mode == "enemy"
                    and a_idx == self._enemy_drag_area_idx
                    and e_idx == self._enemy_drag_enemy_idx
                )
                draw_x_clocks = (
                    self._enemy_drag_preview_x
                    if is_dragging_this and self._enemy_drag_preview_x is not None
                    else enemy.x
                )
                draw_y_scanlines = (
                    self._enemy_drag_preview_y
                    if is_dragging_this and self._enemy_drag_preview_y is not None
                    else (enemy.y if isinstance(enemy.y, int) and not isinstance(enemy.y, bool) else 0)
                )
                sdef = self._project.get_enemy_sprite(enemy.sprite_id)
                if sdef is not None:
                    geom = compute_enemy_preview_geometry(area, sdef.height, draw_y_scanlines)
                    f_idx = self._enemy_frame_overrides.get(sdef.id, 0)
                    qimg = self._renderer.enemy_frame_qimage(sdef, f_idx, enemy.colors)
                    dst_rect = QRect(
                        draw_x_clocks * px_scale_x,
                        geom.sprite_top * px_scale_y,
                        sdef.width * px_scale_x,
                        sdef.height * px_scale_y,
                    )
                    if not qimg.isNull():
                        painter.drawImage(dst_rect, qimg)
                    if is_sel_area and e_idx == self._selected_enemy_idx:
                        vis_rect = QRect(
                            draw_x_clocks * px_scale_x,
                            geom.visible_top * px_scale_y,
                            sdef.width * px_scale_x,
                            max(2, geom.visible_height * px_scale_y),
                        )
                        painter.setPen(QPen(QColor(255, 235, 80), 2))
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawRect(vis_rect)
                else:
                    geom = compute_enemy_preview_geometry(area, 8, draw_y_scanlines)
                    ph_rect = QRect(
                        draw_x_clocks * px_scale_x,
                        geom.sprite_top * px_scale_y,
                        8 * px_scale_x,
                        8 * px_scale_y,
                    )
                    painter.fillRect(ph_rect, QColor(220, 50, 50, 170))
                    painter.setPen(QColor(255, 255, 255))
                    painter.drawText(ph_rect, Qt.AlignmentFlag.AlignCenter, "?")
            painter.restore()

            # Band border + label pill
            border_pen = QPen(base_col, 2 if is_sel_area else 1)
            painter.setPen(border_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(band_rect.adjusted(0, 0, -1, -1))
            if is_sel_area:
                mid_x = self.width() // 2
                painter.fillRect(mid_x - 14, band_top, 28, 3, base_col)
                painter.fillRect(mid_x - 14, band_top + band_h - 3, 28, 3, base_col)

            used = area.players_used(self._project.enemy_sprites)
            pill_text = f" {area.name} ({used}/{ENEMY_AREA_MAX_PLAYERS}) "
            pw = fm.horizontalAdvance(pill_text) + 4
            ph = max(12, fm.height())
            pill_rect = QRect(2, band_top + 1, pw, ph)
            painter.fillRect(pill_rect, QColor(15, 18, 24, 195))
            painter.setPen(base_col.lighter(130))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, pill_text)

        # Edge-resize drag preview
        if self._enemy_drag_mode in ("edge_top", "edge_bottom") and self._enemy_drag_preview_rows is not None:
            pr0, pr1 = self._enemy_drag_preview_rows
            ok, _ = validate_area_rows(
                self._room.enemy_areas,
                pr0,
                pr1,
                exclude_area_index=self._enemy_drag_area_idx,
            )
            if ok and 0 <= self._enemy_drag_area_idx < len(self._room.enemy_areas):
                ok, _ = validate_area_resize_enemies(
                    self._room.enemy_areas[self._enemy_drag_area_idx],
                    pr0,
                    pr1,
                    self._project.enemy_sprites,
                )
            p_col = QColor(80, 235, 120) if ok else QColor(245, 70, 70)
            p_rect = QRect(0, pr0 * ch, self.width() - 1, (pr1 - pr0 + 1) * ch - 1)
            painter.setPen(QPen(p_col, 2, Qt.PenStyle.DashLine))
            painter.setBrush(QBrush(QColor(p_col.red(), p_col.green(), p_col.blue(), 45)))
            painter.drawRect(p_rect)

    def _hit_test_enemy_edge(self, pos) -> tuple[int, str] | None:
        if self._room is None:
            return None
        ch = self._cell_h()
        tol = 5.0
        for a_idx, area in enumerate(self._room.enemy_areas):
            y_top = area.first_row * ch
            y_bot = (area.last_row + 1) * ch
            if abs(pos.y() - y_top) <= tol:
                return a_idx, "edge_top"
            if abs(pos.y() - y_bot) <= tol:
                return a_idx, "edge_bottom"
        return None

    def _hit_test_enemy_sprite(self, pos) -> tuple[int, int] | None:
        if self._room is None:
            return None
        px_scale_x = ANTIC4_PIXEL_ASPECT_X * self._zoom
        px_scale_y = self._zoom
        for a_idx, area in enumerate(self._room.enemy_areas):
            for e_idx in range(len(area.enemies) - 1, -1, -1):
                enemy = area.enemies[e_idx]
                y_off = enemy.y if isinstance(enemy.y, int) and not isinstance(enemy.y, bool) else 0
                sdef = self._project.get_enemy_sprite(enemy.sprite_id)
                spr_w = sdef.width if sdef is not None else 8
                spr_h = sdef.height if sdef is not None else 8
                geom = compute_enemy_preview_geometry(area, spr_h, y_off)
                rect = QRect(
                    enemy.x * px_scale_x,
                    geom.visible_top * px_scale_y,
                    spr_w * px_scale_x,
                    max(4, geom.visible_height * px_scale_y),
                )
                if rect.contains(int(pos.x()), int(pos.y())):
                    return a_idx, e_idx
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._room is None:
            return
        cx, cy = self._point_to_cell(event.position())

        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint(), cx, cy)
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._tool == "stamp" and self._active_object is not None:
            self._last_stamp_cell = (cx, cy)
            ok, _ = self._project.can_place_instance(self._room, self._active_object.id, cx, cy)
            if ok:
                eff_amt = self._placement_amount if self._active_object.pickable else 0
                self._undo_stack.push_and_execute(
                    AddInstancesCommand(
                        self._room,
                        [ObjectInstance(self._active_object.id, cx, cy, amount=eff_amt)],
                        f"Stamp '{self._active_object.name}'",
                    )
                )
                self.model_changed.emit()
        elif self._tool == "eraser":
            idx = self._project.find_instance_at(self._room, cx, cy)
            if idx is not None:
                self._undo_stack.push_and_execute(
                    RemoveInstancesCommand(self._room, [idx], "Erase object")
                )
                self._selected_indices.clear()
                self.selection_changed.emit()
                self.model_changed.emit()
        elif self._tool == "fill" and self._active_object is not None:
            items = compute_fill_placements(
                self._project,
                self._room,
                self._active_object,
                cx,
                cy,
                amount=self._placement_amount,
            )
            if items:
                self._undo_stack.push_and_execute(
                    AddInstancesCommand(
                        self._room,
                        items,
                        f"Fill '{self._active_object.name}' ({len(items)})",
                    )
                )
                self.model_changed.emit()
        elif self._tool in ("line", "rect", "select"):
            if self._tool == "select":
                edge_hit = self._hit_test_enemy_edge(event.position())
                if edge_hit is not None:
                    a_idx, mode = edge_hit
                    area = self._room.enemy_areas[a_idx]
                    self._enemy_drag_mode = mode
                    self._enemy_drag_area_idx = a_idx
                    self._enemy_drag_preview_rows = (area.first_row, area.last_row)
                    self._selected_enemy_area = a_idx
                    self._selected_enemy_idx = -1
                    self.enemy_selection_changed.emit(a_idx, -1)
                    self.update()
                    return
                enemy_hit = self._hit_test_enemy_sprite(event.position())
                if enemy_hit is not None:
                    a_idx, e_idx = enemy_hit
                    area = self._room.enemy_areas[a_idx]
                    enemy = area.enemies[e_idx]
                    y_off = enemy.y if isinstance(enemy.y, int) and not isinstance(enemy.y, bool) else 0
                    px_scale_x = ANTIC4_PIXEL_ASPECT_X * self._zoom
                    px_scale_y = self._zoom
                    self._enemy_drag_mode = "enemy"
                    self._enemy_drag_area_idx = a_idx
                    self._enemy_drag_enemy_idx = e_idx
                    self._enemy_drag_preview_x = enemy.x
                    self._enemy_drag_preview_y = y_off
                    self._enemy_drag_x_offset = event.position().x() - enemy.x * px_scale_x
                    self._enemy_drag_y_bottom_offset = (
                        event.position().y() - (area.bottom_scanline - y_off) * px_scale_y
                    )
                    self._selected_enemy_area = a_idx
                    self._selected_enemy_idx = e_idx
                    self.enemy_selection_changed.emit(a_idx, e_idx)
                    self.update()
                    return
            self._drag_start_cell = (cx, cy)
            self._drag_current_cell = (cx, cy)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._room is None:
            return
        if self._enemy_drag_mode in ("edge_top", "edge_bottom"):
            row = max(0, min(ROOM_HEIGHT - 1, int(event.position().y() // self._cell_h())))
            area = self._room.enemy_areas[self._enemy_drag_area_idx]
            if self._enemy_drag_mode == "edge_top":
                self._enemy_drag_preview_rows = (min(row, area.last_row), area.last_row)
            else:
                self._enemy_drag_preview_rows = (area.first_row, max(row, area.first_row))
            self.update()
            return
        if self._enemy_drag_mode == "enemy":
            area = self._room.enemy_areas[self._enemy_drag_area_idx]
            enemy = area.enemies[self._enemy_drag_enemy_idx]
            sdef = self._project.get_enemy_sprite(enemy.sprite_id)
            width = sdef.width if sdef is not None else 8
            px_scale_x = ANTIC4_PIXEL_ASPECT_X * self._zoom
            px_scale_y = self._zoom
            raw_x = int(round((event.position().x() - self._enemy_drag_x_offset) / px_scale_x))
            raw_y = int(
                round(
                    area.bottom_scanline
                    - (event.position().y() - self._enemy_drag_y_bottom_offset) / px_scale_y
                )
            )
            fine = bool(
                event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier)
            )
            self._enemy_drag_preview_x = snap_enemy_x(raw_x, width, snap_to_cell=not fine)
            self._enemy_drag_preview_y = snap_enemy_y(raw_y, area.max_enemy_y, snap_to_cell=not fine)
            self.update()
            return

        if self._tool == "select":
            if self._hit_test_enemy_edge(event.position()) is not None:
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif self._hit_test_enemy_sprite(event.position()) is not None:
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.unsetCursor()
        else:
            self.unsetCursor()

        cx, cy = self._point_to_cell(event.position())
        self._hover_cell = (cx, cy)
        if self._drag_start_cell is not None:
            self._drag_current_cell = (cx, cy)

        # Continuous drag stamping (once per cell entered) or erasing
        if event.buttons() & Qt.MouseButton.LeftButton:
            if self._tool == "stamp" and self._active_object is not None:
                if (cx, cy) != self._last_stamp_cell:
                    self._last_stamp_cell = (cx, cy)
                    ok, _ = self._project.can_place_instance(
                        self._room, self._active_object.id, cx, cy
                    )
                    if ok:
                        eff_amt = self._placement_amount if self._active_object.pickable else 0
                        self._undo_stack.push_and_execute(
                            AddInstancesCommand(
                                self._room,
                                [ObjectInstance(self._active_object.id, cx, cy, amount=eff_amt)],
                                f"Stamp '{self._active_object.name}'",
                            )
                        )
                        self.model_changed.emit()
            elif self._tool == "eraser":
                idx = self._project.find_instance_at(self._room, cx, cy)
                if idx is not None:
                    self._undo_stack.push_and_execute(
                        RemoveInstancesCommand(self._room, [idx], "Erase object")
                    )
                    self._selected_indices.clear()
                    self.selection_changed.emit()
                    self.model_changed.emit()

        hover_idx = self._project.find_instance_at(self._room, cx, cy)
        if hover_idx is not None:
            h_inst = self._room.instances[hover_idx]
            h_obj = self._project.get_object(h_inst.object_id)
            if h_obj is not None and h_obj.pickable and h_inst.amount > 0:
                self.setToolTip(f"{h_obj.group}/{h_obj.name} — Amount: {h_inst.amount}")
            else:
                self.setToolTip("")
        else:
            self.setToolTip("")

        grid = self._project.compose_room(self._room)
        char_code = grid[cy][cx]
        ra = self._room.row_groups[cy] if 0 <= cy < ROOM_HEIGHT else RowAssignment()
        self.cursor_moved.emit(cx, cy, char_code, ra.group, ra.palette)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._room is None:
            return
        self._last_stamp_cell = None
        if self._enemy_drag_mode in ("edge_top", "edge_bottom"):
            a_idx = self._enemy_drag_area_idx
            rows = self._enemy_drag_preview_rows
            self._enemy_drag_mode = None
            self._enemy_drag_area_idx = -1
            self._enemy_drag_preview_rows = None
            if rows is not None and 0 <= a_idx < len(self._room.enemy_areas):
                area = self._room.enemy_areas[a_idx]
                if rows != (area.first_row, area.last_row):
                    try:
                        cmd = ResizeEnemyAreaCommand(
                            self._room,
                            a_idx,
                            rows[0],
                            rows[1],
                            library=self._project.enemy_sprites,
                        )
                    except ValueError as exc:
                        QMessageBox.warning(self, "Invalid Enemy Area Rows", str(exc))
                        self.update()
                        return
                    self._undo_stack.push_and_execute(cmd)
                    self._selected_enemy_area = cmd.result_index
                    self.model_changed.emit()
                    self.enemy_selection_changed.emit(self._selected_enemy_area, -1)
            self.update()
            return

        if self._enemy_drag_mode == "enemy":
            a_idx = self._enemy_drag_area_idx
            e_idx = self._enemy_drag_enemy_idx
            new_x = self._enemy_drag_preview_x
            new_y = self._enemy_drag_preview_y
            self._enemy_drag_mode = None
            self._enemy_drag_area_idx = -1
            self._enemy_drag_enemy_idx = -1
            self._enemy_drag_preview_x = None
            self._enemy_drag_preview_y = None
            if new_x is not None and new_y is not None and 0 <= a_idx < len(self._room.enemy_areas):
                area = self._room.enemy_areas[a_idx]
                if 0 <= e_idx < len(area.enemies) and (
                    area.enemies[e_idx].x != new_x or area.enemies[e_idx].y != new_y
                ):
                    cmd = UpdateEnemyCommand(
                        self._project, self._room, a_idx, e_idx, x=new_x, y=new_y
                    )
                    if cmd.has_change:
                        self._undo_stack.push_and_execute(cmd)
                        self.model_changed.emit()
            self.update()
            return

        if not (self._drag_start_cell and self._drag_current_cell):
            return

        x0, y0 = self._drag_start_cell
        x1, y1 = self._drag_current_cell
        self._drag_start_cell = None
        self._drag_current_cell = None

        if self._tool == "line" and self._active_object is not None:
            items = compute_line_placements(
                self._project,
                self._room,
                self._active_object,
                x0,
                y0,
                x1,
                y1,
                amount=self._placement_amount,
            )
            if items:
                self._undo_stack.push_and_execute(
                    AddInstancesCommand(self._room, items, f"Line '{self._active_object.name}'")
                )
                self.model_changed.emit()
        elif self._tool == "rect" and self._active_object is not None:
            items = compute_rect_placements(
                self._project,
                self._room,
                self._active_object,
                x0,
                y0,
                x1,
                y1,
                amount=self._placement_amount,
            )
            if items:
                self._undo_stack.push_and_execute(
                    AddInstancesCommand(self._room, items, f"Rectangle '{self._active_object.name}'")
                )
                self.model_changed.emit()
        elif self._tool == "select":
            if x0 == x1 and y0 == y1:
                top_idx = self._project.find_instance_at(self._room, x0, y0)
                self._selected_indices = {top_idx} if top_idx is not None else set()
                self.update()
                self.selection_changed.emit()
                return
            rx0, rx1 = min(x0, x1), max(x0, x1)
            ry0, ry1 = min(y0, y1), max(y0, y1)
            selected: set[int] = set()
            objects_by_id = {o.id: o for o in self._project.objects}
            for idx, inst in enumerate(self._room.instances):
                obj = objects_by_id.get(inst.object_id)
                ow = obj.w if obj else 1
                oh = obj.h if obj else 1
                if (
                    inst.x + ow - 1 >= rx0
                    and inst.x <= rx1
                    and inst.y + oh - 1 >= ry0
                    and inst.y <= ry1
                ):
                    selected.add(idx)
            self._selected_indices = selected
            self.update()
            self.selection_changed.emit()

    def _has_non_blockable(self, indices: set[int]) -> bool:
        if self._room is None:
            return False
        for idx in indices:
            if 0 <= idx < len(self._room.instances):
                obj = self._project.get_object(self._room.instances[idx].object_id)
                if obj is not None and obj.non_blockable:
                    return True
        return False

    def _show_context_menu(self, global_pos: QPoint, cx: int, cy: int) -> None:
        if self._room is None:
            return
        top_idx = self._project.find_instance_at(self._room, cx, cy)
        target_indices = (
            set(self._selected_indices)
            if self._has_non_blockable(self._selected_indices)
            else ({top_idx} if top_idx is not None else set())
        )
        can_reorder = self._has_non_blockable(target_indices)

        menu = QMenu(self)
        act_front = menu.addAction("Bring to Front\tCtrl+Shift+]")
        act_up = menu.addAction("Move Up\tCtrl+]")
        act_down = menu.addAction("Move Down\tCtrl+[")
        act_back = menu.addAction("Send to Back\tCtrl+Shift+[")
        for act in (act_front, act_up, act_down, act_back):
            act.setEnabled(can_reorder)

        menu.addSeparator()
        act_select = menu.addAction("Select Topmost Instance")
        act_erase = menu.addAction("Erase Topmost Instance")
        act_select.setEnabled(top_idx is not None)
        act_erase.setEnabled(top_idx is not None)

        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen == act_front:
            self.reorder_selection("bring_to_front", target_indices)
        elif chosen == act_up:
            self.reorder_selection("move_up", target_indices)
        elif chosen == act_down:
            self.reorder_selection("move_down", target_indices)
        elif chosen == act_back:
            self.reorder_selection("send_to_back", target_indices)
        elif chosen == act_select and top_idx is not None:
            self._selected_indices = {top_idx}
            self.update()
            self.selection_changed.emit()
        elif chosen == act_erase and top_idx is not None:
            self._undo_stack.push_and_execute(
                RemoveInstancesCommand(self._room, [top_idx], "Erase object")
            )
            self._selected_indices.clear()
            self.selection_changed.emit()
            self.model_changed.emit()

    def reorder_selection(
        self,
        action: ZOrderAction,
        target_indices: set[int] | None = None,
    ) -> None:
        if self._room is None:
            return
        indices = set(self._selected_indices if target_indices is None else target_indices)
        if not indices:
            return
        cmd = ReorderNonBlockableCommand(self._project, self._room, indices, action)
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self._selected_indices = set(cmd.result_indices)
            self.selection_changed.emit()
            self.model_changed.emit()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            self.set_zoom(self._zoom + (1 if delta > 0 else -1))
            event.accept()
            return
        super().wheelEvent(event)

    def copy_selection(self) -> None:
        if self._room is None or not self._selected_indices:
            return
        chosen = [self._room.instances[i] for i in sorted(self._selected_indices) if i < len(self._room.instances)]
        if not chosen:
            return
        min_x = min(i.x for i in chosen)
        min_y = min(i.y for i in chosen)
        self._clipboard = [(i.object_id, i.x - min_x, i.y - min_y, i.amount) for i in chosen]

    def cut_selection(self) -> None:
        if self._room is None or not self._selected_indices:
            return
        self.copy_selection()
        self.delete_selection()

    def paste_clipboard(self) -> None:
        if self._room is None or not self._clipboard:
            return
        ax, ay = self._hover_cell if self._hover_cell is not None else (0, 0)
        to_add: list[ObjectInstance] = []
        # Ensure pasted objects don't collide with existing room or each other
        temp_room = Room(
            id=self._room.id,
            name=self._room.name,
            pos=self._room.pos,
            row_groups=list(self._room.row_groups),
            instances=list(self._room.instances),
        )
        for obj_id, dx, dy, amt in self._clipboard:
            px, py = ax + dx, ay + dy
            ok, _ = self._project.can_place_instance(temp_room, obj_id, px, py)
            if ok:
                obj = self._project.get_object(obj_id)
                eff_amt = amt if (obj is not None and obj.pickable) else 0
                inst = ObjectInstance(obj_id, px, py, amount=eff_amt)
                to_add.append(inst)
                temp_room.instances.append(inst)
        if to_add:
            start_idx = len(self._room.instances)
            self._undo_stack.push_and_execute(
                AddInstancesCommand(self._room, to_add, f"Paste {len(to_add)} instance(s)")
            )
            self._selected_indices = set(range(start_idx, start_idx + len(to_add)))
            self.selection_changed.emit()
            self.model_changed.emit()

    def delete_selection(self) -> None:
        if self._room is None or not self._selected_indices:
            return
        self._undo_stack.push_and_execute(
            RemoveInstancesCommand(self._room, sorted(self._selected_indices), "Delete selection")
        )
        self._selected_indices.clear()
        self.selection_changed.emit()
        self.model_changed.emit()


class RoomEditorView(QWidget):
    """Tab widget for editing a single 40x24 room's layout and per-row (group, palette)."""

    cursor_status = Signal(int, int, int, str, str)
    model_changed = Signal()

    def __init__(self, renderer: QtRenderer, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._renderer = renderer
        self._project = Project()
        self._undo_stack = UndoStack()
        self._palette_vm = RoomPaletteViewModel(self._project, initial_tool="stamp")
        self._current_room_id: int | None = None
        self._last_clicked_row: int | None = None
        self._preview_palette_by_group: dict[str, str] = {}
        self._placement_amount_by_obj: dict[int, int] = {}
        self._syncing_amount: bool = False
        self._anim_counters: dict[int, int] = {}
        self._anim_frames: dict[int, int] = {}
        self._anim_passes: dict[int, int] = {}
        self._enemy_anim_counters: dict[int, int] = {}
        self._enemy_anim_frames: dict[int, int] = {}
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self._setup_ui()

    def _setup_ui(self) -> None:
        root = QHBoxLayout(self)

        # Left Panel: Room selector, row-group/palette controls, filterable object palette
        left = QWidget()
        left.setMaximumWidth(330)
        left_layout = QVBoxLayout(left)

        left_layout.addWidget(QLabel("Active Room:"))
        self._room_combo = QComboBox()
        self._room_combo.currentIndexChanged.connect(self._on_room_combo_changed)
        left_layout.addWidget(self._room_combo)

        left_layout.addWidget(QLabel("Group & Palette for Row Assignment:"))
        self._row_group_combo = QComboBox()
        self._row_group_combo.currentIndexChanged.connect(self._on_row_group_combo_changed)
        self._row_palette_combo = QComboBox()
        row_grp_bar = QHBoxLayout()
        row_grp_bar.addWidget(self._row_group_combo, 1)
        row_grp_bar.addWidget(self._row_palette_combo, 1)
        left_layout.addLayout(row_grp_bar)

        btn_all_rows = QPushButton(f"Set All {ROOM_HEIGHT} Rows")
        btn_all_rows.clicked.connect(self._on_set_all_rows)
        left_layout.addWidget(btn_all_rows)

        hint_lbl = QLabel("Tip: Click a row in the left gutter to assign its (group, palette); Shift+Click for a range.")
        hint_lbl.setWordWrap(True)
        hint_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        left_layout.addWidget(hint_lbl)

        # Filters (F-20): group-scoped object list + project-global tag filter
        filter_row = QHBoxLayout()
        self._filter_group = QComboBox()
        self._filter_group.currentIndexChanged.connect(self._on_filter_group_changed)
        self._filter_tag = QComboBox()
        self._filter_tag.currentIndexChanged.connect(self._on_filter_tag_changed)
        filter_row.addWidget(self._filter_group)
        filter_row.addWidget(self._filter_tag)
        left_layout.addLayout(filter_row)

        prev_row = QHBoxLayout()
        prev_row.addWidget(QLabel("Preview Palette:"))
        self._preview_pal_combo = QComboBox()
        self._preview_pal_combo.currentIndexChanged.connect(self._on_preview_pal_combo_changed)
        prev_row.addWidget(self._preview_pal_combo, 1)
        left_layout.addLayout(prev_row)

        left_layout.addWidget(QLabel("Objects:"))
        self._object_list = QListWidget()
        self._object_list.currentRowChanged.connect(self._on_object_selected)
        left_layout.addWidget(self._object_list, 1)

        amount_row = QHBoxLayout()
        self._lbl_amount = QLabel("Amount:")
        self._amount_spin = QSpinBox()
        self._amount_spin.setRange(0, MAX_INSTANCE_AMOUNT)
        self._amount_spin.setValue(0)
        self._amount_spin.setEnabled(False)
        self._amount_spin.setToolTip(
            "Per-instance amount (0..255) for pickable objects: sets initial amount when placing, or edits selected pickable instance(s)."
        )
        self._amount_spin.valueChanged.connect(self._on_amount_spin_changed)
        amount_row.addWidget(self._lbl_amount)
        amount_row.addWidget(self._amount_spin, 1)
        left_layout.addLayout(amount_row)

        root.addWidget(left, 1)

        # Center Panel: Tools bar + Gutter + 40x24 Canvas
        center = QVBoxLayout()
        tools_bar = QHBoxLayout()
        self._tool_group = QButtonGroup(self)
        self._tool_buttons: dict[ToolName, QPushButton] = {}
        for tool_id, label in (
            ("stamp", "Stamp (S)"),
            ("eraser", "Eraser (E)"),
            ("fill", "Fill (F)"),
            ("line", "Line (L)"),
            ("rect", "Rect (R)"),
            ("select", "Select (V)"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked=False, t=tool_id: self.set_tool(t))  # type: ignore[arg-type]
            self._tool_group.addButton(btn)
            self._tool_buttons[tool_id] = btn  # type: ignore[index]
            tools_bar.addWidget(btn)
        self._tool_buttons["stamp"].setChecked(True)

        self._chk_grid = QCheckBox("Grid (G)")
        self._chk_grid.setChecked(True)
        self._chk_grid.toggled.connect(self._on_toggle_grid)
        tools_bar.addWidget(self._chk_grid)

        self._chk_animate = QCheckBox("Animate preview")
        self._chk_animate.setChecked(False)
        self._chk_animate.setToolTip(
            "Play animated objects in this room at their PAL (50 Hz) animation speed (preview only)"
        )
        self._chk_animate.toggled.connect(self._on_toggle_animate_preview)
        tools_bar.addWidget(self._chk_animate)

        btn_zoom_out = QPushButton("-")
        btn_zoom_out.setFixedWidth(26)
        btn_zoom_out.clicked.connect(lambda: self._set_zoom(self._canvas._zoom - 1))
        btn_zoom_in = QPushButton("+")
        btn_zoom_in.setFixedWidth(26)
        btn_zoom_in.clicked.connect(lambda: self._set_zoom(self._canvas._zoom + 1))
        self._lbl_zoom = QLabel("2x")
        tools_bar.addWidget(btn_zoom_out)
        tools_bar.addWidget(self._lbl_zoom)
        tools_bar.addWidget(btn_zoom_in)
        tools_bar.addStretch()
        center.addLayout(tools_bar)

        editor_body = QHBoxLayout()
        editor_body.setSpacing(2)
        self._gutter = RowGroupGutter(self._renderer.pal_table, self)
        self._gutter.row_clicked.connect(self._on_gutter_row_clicked)
        self._canvas = RoomGridCanvas(self._renderer, self)
        self._canvas.cursor_moved.connect(self.cursor_status)
        self._canvas.zoom_changed.connect(self._on_canvas_zoom_changed)
        self._canvas.model_changed.connect(self.model_changed)
        self._canvas.selection_changed.connect(self._sync_amount_control)

        editor_container = QWidget()
        container_layout = QHBoxLayout(editor_container)
        container_layout.setContentsMargins(4, 4, 4, 4)
        container_layout.setSpacing(4)
        container_layout.addWidget(self._gutter, 0, Qt.AlignmentFlag.AlignTop)
        container_layout.addWidget(self._canvas, 0, Qt.AlignmentFlag.AlignTop)
        container_layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidget(editor_container)
        scroll.setWidgetResizable(True)
        editor_body.addWidget(scroll)
        center.addLayout(editor_body, 1)

        root.addLayout(center, 3)

        self._enemy_panel = EnemyAreasPanel(self._renderer, self._renderer.pal_table, self)
        self._enemy_panel.model_changed.connect(self.model_changed)
        self._enemy_panel.selection_changed.connect(
            self._canvas.set_selected_enemy_area_and_enemy
        )
        self._canvas.enemy_selection_changed.connect(self._enemy_panel.select_area_enemy)
        root.addWidget(self._enemy_panel, 1)

    def set_context(self, project: Project, undo_stack: UndoStack) -> None:
        self._project = project
        self._undo_stack = undo_stack
        self._palette_vm.set_project(project)
        self.refresh()

    def set_current_room(self, room_id: int) -> None:
        self._current_room_id = room_id
        self.refresh()

    def set_tool(self, tool: ToolName) -> None:
        self._palette_vm.set_tool(tool)
        self._sync_tool_controls()

    def _sync_tool_controls(self) -> None:
        placement_ok = self._palette_vm.placement_tools_enabled()
        for t in PLACEMENT_TOOLS:
            if t in self._tool_buttons:
                self._tool_buttons[t].setEnabled(placement_ok)  # type: ignore[index]
        active = self._palette_vm.active_tool
        if active in self._tool_buttons:
            self._tool_buttons[active].setChecked(True)  # type: ignore[index]
        self._canvas.set_tool(active)  # type: ignore[arg-type]

    def set_grid_visible(self, visible: bool) -> None:
        self._chk_grid.setChecked(visible)

    def copy_selection(self) -> None:
        self._canvas.copy_selection()

    def cut_selection(self) -> None:
        self._canvas.cut_selection()

    def paste_clipboard(self) -> None:
        self._canvas.paste_clipboard()

    def delete_selection(self) -> None:
        self._canvas.delete_selection()

    def reorder_selection(self, action: ZOrderAction) -> None:
        self._canvas.reorder_selection(action)

    def refresh(self) -> None:
        # Rooms combo
        self._room_combo.blockSignals(True)
        self._room_combo.clear()
        for r in sorted(self._project.rooms, key=lambda rm: rm.id):
            self._room_combo.addItem(f"#{r.id}: {r.name}", r.id)
        if self._current_room_id is not None:
            for i in range(self._room_combo.count()):
                if self._room_combo.itemData(i) == self._current_room_id:
                    self._room_combo.setCurrentIndex(i)
                    break
        if self._room_combo.count() > 0 and self._room_combo.currentIndex() < 0:
            self._room_combo.setCurrentIndex(0)
        self._current_room_id = (
            int(self._room_combo.currentData()) if self._room_combo.count() > 0 else None
        )
        self._room_combo.blockSignals(False)

        # Row group & palette combos
        prev_row_grp = self._row_group_combo.currentData()
        prev_row_pal = self._row_palette_combo.currentData()
        self._row_group_combo.blockSignals(True)
        self._row_group_combo.clear()
        for grp in self._project.object_groups:
            self._row_group_combo.addItem(grp.name, grp.name)
        if prev_row_grp is not None:
            idx = self._row_group_combo.findData(prev_row_grp)
            if idx >= 0:
                self._row_group_combo.setCurrentIndex(idx)
        self._row_group_combo.blockSignals(False)
        self._populate_row_palette_combo(preferred=prev_row_pal)

        # Reconcile palette view-model (group-scoped objects + global tag filter)
        self._palette_vm.reconcile()

        # Filter combos
        self._filter_group.blockSignals(True)
        self._filter_group.clear()
        for grp in self._project.object_groups:
            self._filter_group.addItem(grp.name, grp.name)
        if self._palette_vm.selected_group_name is not None:
            idx = self._filter_group.findData(self._palette_vm.selected_group_name)
            self._filter_group.setCurrentIndex(idx if idx >= 0 else -1)
        else:
            self._filter_group.setCurrentIndex(-1)
        self._filter_group.setEnabled(bool(self._project.object_groups))
        self._filter_group.blockSignals(False)

        self._filter_tag.blockSignals(True)
        self._filter_tag.clear()
        self._filter_tag.addItem("All Tags", "")
        for tag in self._palette_vm.available_tags():
            self._filter_tag.addItem(tag, tag)
        idx = self._filter_tag.findData(self._palette_vm.tag_filter)
        self._filter_tag.setCurrentIndex(idx if idx >= 0 else 0)
        self._filter_tag.blockSignals(False)

        room = (
            self._project.get_room(self._current_room_id)
            if self._current_room_id is not None
            else None
        )
        self._gutter.set_context(self._project, room)
        self._canvas.set_context(self._project, self._undo_stack, room)
        self._enemy_panel.set_context(self._project, self._undo_stack, room)
        self._reset_anim_preview_state()
        self._sync_animate_timer()
        self._sync_preview_pal_combo()
        self._refresh_object_list()
        self._sync_tool_controls()
        self._sync_animate_timer()

    def set_preview_palette(self, group_name: str, palette_name: str) -> None:
        if group_name and palette_name:
            self._preview_palette_by_group[group_name] = palette_name
            self._sync_preview_pal_combo()
            self._refresh_object_list()

    def _populate_row_palette_combo(self, preferred: str | None = None) -> None:
        grp_name = self._row_group_combo.currentData()
        grp = self._project.get_group(grp_name) if grp_name else None
        self._row_palette_combo.blockSignals(True)
        self._row_palette_combo.clear()
        if grp is not None and grp.palettes:
            for pal in grp.palettes:
                self._row_palette_combo.addItem(pal.name, pal.name)
            idx = self._row_palette_combo.findData(preferred) if preferred else -1
            self._row_palette_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._row_palette_combo.setEnabled(True)
        else:
            self._row_palette_combo.setEnabled(False)
        self._row_palette_combo.blockSignals(False)

    def _on_row_group_combo_changed(self, _idx: int) -> None:
        # Preserve same-named palette if the newly selected group also defines it; else first palette
        prev_pal = self._row_palette_combo.currentData()
        self._populate_row_palette_combo(preferred=prev_pal)

    def _preview_target_group_name(self) -> str:
        return self._palette_vm.selected_group_name or ""

    def _sync_preview_pal_combo(self) -> None:
        grp_name = self._preview_target_group_name()
        grp = self._project.get_group(grp_name) if grp_name else None
        self._preview_pal_combo.blockSignals(True)
        self._preview_pal_combo.clear()
        if grp is not None and grp.palettes:
            for p in grp.palettes:
                self._preview_pal_combo.addItem(p.name, p.name)
            pref = self._preview_palette_by_group.get(grp.name, grp.default_palette_name)
            idx = self._preview_pal_combo.findData(pref)
            self._preview_pal_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._preview_pal_combo.setEnabled(True)
        else:
            self._preview_pal_combo.setEnabled(False)
        self._preview_pal_combo.blockSignals(False)

    def _on_filter_group_changed(self, _idx: int) -> None:
        grp_data = self._filter_group.currentData()
        grp_name = str(grp_data) if grp_data else None
        self._palette_vm.select_group(grp_name)
        self._sync_preview_pal_combo()
        self._refresh_object_list()
        self._sync_tool_controls()

    def _on_filter_tag_changed(self, _idx: int) -> None:
        tag = str(self._filter_tag.currentData() or "")
        self._palette_vm.set_tag_filter(tag)
        self._refresh_object_list()
        self._sync_tool_controls()

    def _on_preview_pal_combo_changed(self, _idx: int) -> None:
        grp_name = self._preview_target_group_name()
        pal_name = self._preview_pal_combo.currentData() or ""
        if grp_name and pal_name:
            self._preview_palette_by_group[grp_name] = str(pal_name)
            self._refresh_object_list()

    def _refresh_object_list(self) -> None:
        visible = self._palette_vm.visible_objects()
        selected_id = self._palette_vm.selected_object_id

        self._object_list.blockSignals(True)
        self._object_list.clear()
        matched_item: QListWidgetItem | None = None
        for obj in visible:
            grp = self._project.get_group(obj.group)
            preview_pal = None
            if grp is not None:
                pal_name = self._preview_palette_by_group.get(grp.name, grp.default_palette_name)
                preview_pal = grp.get_palette(pal_name)
            pix = self._renderer.render_object_pixmap(
                obj, grp, scale=2, project=self._project, palette=preview_pal
            )
            flags = []
            if obj.non_blockable:
                flags.append("non-block")
            if obj.pickable:
                flags.append("pick")
            if obj.colpf3:
                flags.append("COLPF3")
            if self._project.object_placement_error(obj):
                flags.append("ERR")
            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            item = QListWidgetItem(
                pix,
                f"#{obj.id} {obj.name} ({obj.w}x{obj.h}){flag_str}",
            )
            item.setData(Qt.ItemDataRole.UserRole, obj.id)
            self._object_list.addItem(item)
            if obj.id == selected_id:
                matched_item = item

        if matched_item is not None:
            self._object_list.setCurrentItem(matched_item)
        else:
            self._object_list.clearSelection()
            self._object_list.setCurrentRow(-1)
        self._object_list.blockSignals(False)
        self._canvas.set_active_object(self._palette_vm.selected_object())
        self._sync_amount_control()

    def _on_room_combo_changed(self, _idx: int) -> None:
        data = self._room_combo.currentData()
        self._current_room_id = int(data) if data is not None else None
        room = (
            self._project.get_room(self._current_room_id)
            if self._current_room_id is not None
            else None
        )
        self._gutter.set_context(self._project, room)
        self._canvas.set_context(self._project, self._undo_stack, room)
        self._enemy_panel.set_context(self._project, self._undo_stack, room)
        self._palette_vm.reconcile()
        self._refresh_object_list()
        self._sync_tool_controls()
        self._reset_anim_preview_state()
        self._sync_animate_timer()

    def _on_object_selected(self, row: int) -> None:
        if row < 0 or self._object_list.item(row) is None:
            self._palette_vm.clear_object_selection()
            self._canvas.set_active_object(None)
            self._sync_amount_control()
            return
        item = self._object_list.item(row)
        obj_id = int(item.data(Qt.ItemDataRole.UserRole))
        self._palette_vm.select_object(obj_id)
        self._canvas.set_active_object(self._palette_vm.selected_object())
        self._sync_amount_control()

    def _active_room(self) -> Room | None:
        if self._current_room_id is None:
            return None
        return self._project.get_room(self._current_room_id)

    def _sync_amount_control(self) -> None:
        self._syncing_amount = True
        try:
            room = self._active_room()
            sel = (
                sorted(i for i in self._canvas.selected_indices() if 0 <= i < len(room.instances))
                if room is not None
                else []
            )
            if sel and room is not None:
                objs = [self._project.get_object(room.instances[i].object_id) for i in sel]
                if all(o is not None and o.pickable for o in objs):
                    self._amount_spin.setEnabled(True)
                    self._amount_spin.setValue(room.instances[sel[0]].amount)
                else:
                    self._amount_spin.setEnabled(False)
                    self._amount_spin.setValue(0)
                return

            active = self._canvas._active_object
            if active is not None and active.pickable:
                amt = self._placement_amount_by_obj.get(active.id, 0)
                self._amount_spin.setEnabled(True)
                self._amount_spin.setValue(amt)
                self._canvas.set_placement_amount(amt)
            else:
                self._amount_spin.setEnabled(False)
                self._amount_spin.setValue(0)
                self._canvas.set_placement_amount(0)
        finally:
            self._syncing_amount = False

    def _on_amount_spin_changed(self, value: int) -> None:
        if self._syncing_amount:
            return
        room = self._active_room()
        sel = (
            sorted(i for i in self._canvas.selected_indices() if 0 <= i < len(room.instances))
            if room is not None
            else []
        )
        if sel and room is not None:
            objs = [self._project.get_object(room.instances[i].object_id) for i in sel]
            if not all(o is not None and o.pickable for o in objs):
                return
            cmd = SetInstancesAmountCommand(self._project, room, sel, value)
            if cmd.has_change:
                self._undo_stack.push_and_execute(cmd)
                self.model_changed.emit()
            return

        active = self._canvas._active_object
        if active is not None and active.pickable:
            self._placement_amount_by_obj[active.id] = int(value)
            self._canvas.set_placement_amount(int(value))

    def _on_gutter_row_clicked(self, row: int, shift_held: bool) -> None:
        room = (
            self._project.get_room(self._current_room_id)
            if self._current_room_id is not None
            else None
        )
        grp_name = self._row_group_combo.currentData()
        pal_name = self._row_palette_combo.currentData() or ""
        if room is None or not grp_name:
            return
        entry = RowAssignment(str(grp_name), str(pal_name))
        new_rows = list(room.row_groups)
        if shift_held and self._last_clicked_row is not None:
            lo = min(self._last_clicked_row, row)
            hi = max(self._last_clicked_row, row)
            for r in range(lo, hi + 1):
                new_rows[r] = entry
        else:
            new_rows[row] = entry
        self._last_clicked_row = row
        self._gutter.set_selected_row(row)
        if new_rows != room.row_groups:
            self._undo_stack.push_and_execute(SetRoomRowGroupsCommand(room, new_rows))
            self.model_changed.emit()

    def _on_set_all_rows(self) -> None:
        room = (
            self._project.get_room(self._current_room_id)
            if self._current_room_id is not None
            else None
        )
        grp_name = self._row_group_combo.currentData()
        pal_name = self._row_palette_combo.currentData() or ""
        if room is None or not grp_name:
            return
        new_rows = [RowAssignment(str(grp_name), str(pal_name))] * ROOM_HEIGHT
        if new_rows != room.row_groups:
            self._undo_stack.push_and_execute(SetRoomRowGroupsCommand(room, new_rows))
            self.model_changed.emit()

    def _on_toggle_grid(self, checked: bool) -> None:
        self._canvas.set_show_grid(checked)

    def _reset_anim_preview_state(self) -> None:
        self._anim_counters.clear()
        self._anim_frames.clear()
        self._anim_passes.clear()
        self._enemy_anim_counters.clear()
        self._enemy_anim_frames.clear()
        self._canvas.set_frame_overrides(None)
        self._canvas.set_enemy_frame_overrides(None)

    def _active_room_anim_objects(self) -> list[GameObject]:
        if self._current_room_id is None:
            return []
        room = self._project.get_room(self._current_room_id)
        if room is None:
            return []
        obj_ids = sorted({inst.object_id for inst in room.instances})
        res: list[GameObject] = []
        for oid in obj_ids:
            obj = self._project.get_object(oid)
            if obj is not None and obj.is_animated:
                res.append(obj)
        return res

    def _active_room_anim_enemies(self) -> list[EnemySpriteDef]:
        if self._current_room_id is None:
            return []
        room = self._project.get_room(self._current_room_id)
        if room is None:
            return []
        sprite_ids = sorted(
            {enemy.sprite_id for area in room.enemy_areas for enemy in area.enemies}
        )
        res: list[EnemySpriteDef] = []
        for sid in sprite_ids:
            sdef = self._project.get_enemy_sprite(sid)
            if sdef is not None and sdef.is_animated:
                res.append(sdef)
        return res

    def _sync_animate_timer(self) -> None:
        if not self._chk_animate.isChecked():
            self._anim_timer.stop()
            self._reset_anim_preview_state()
            return
        anim_objs = self._active_room_anim_objects()
        anim_enemies = self._active_room_anim_enemies()
        if not anim_objs and not anim_enemies:
            self._anim_timer.stop()
            self._canvas.set_frame_overrides(None)
            self._canvas.set_enemy_frame_overrides(None)
            return
        active_ids = {o.id for o in anim_objs}
        for stale in [oid for oid in self._anim_counters if oid not in active_ids]:
            self._anim_counters.pop(stale, None)
            self._anim_frames.pop(stale, None)
            self._anim_passes.pop(stale, None)
        for obj in anim_objs:
            if obj.id not in self._anim_counters:
                self._anim_counters[obj.id] = obj.effective_frame_duration(0)
                self._anim_frames[obj.id] = 0
                self._anim_passes[obj.id] = obj.initial_pass_counter()
        self._canvas.set_frame_overrides(self._anim_frames)

        active_enemy_ids = {s.id for s in anim_enemies}
        for stale in [sid for sid in self._enemy_anim_counters if sid not in active_enemy_ids]:
            self._enemy_anim_counters.pop(stale, None)
            self._enemy_anim_frames.pop(stale, None)
        for sdef in anim_enemies:
            if sdef.id not in self._enemy_anim_counters:
                self._enemy_anim_counters[sdef.id] = sdef.frame_duration
                self._enemy_anim_frames[sdef.id] = 0
        self._canvas.set_enemy_frame_overrides(self._enemy_anim_frames)

        if not self._anim_timer.isActive():
            self._anim_timer.start(20)  # PAL 50 Hz ticks

    def _on_toggle_animate_preview(self, _checked: bool) -> None:
        self._reset_anim_preview_state()
        self._sync_animate_timer()

    def _on_anim_tick(self) -> None:
        anim_objs = self._active_room_anim_objects()
        anim_enemies = self._active_room_anim_enemies()
        if (not anim_objs and not anim_enemies) or not self._chk_animate.isChecked():
            self._sync_animate_timer()
            return
        changed = False
        for obj in anim_objs:
            cur_f = self._anim_frames.get(obj.id, 0)
            cur_p = self._anim_passes.get(obj.id, 0)
            cnt = self._anim_counters.get(obj.id, obj.effective_frame_duration(cur_f)) - 1
            if cnt <= 0:
                next_f, next_p = obj.step_animation_frame(cur_f, cur_p)
                self._anim_frames[obj.id] = next_f
                self._anim_passes[obj.id] = next_p
                cnt = obj.effective_frame_duration(next_f)
                changed = True
            self._anim_counters[obj.id] = cnt
        if changed:
            self._canvas.set_frame_overrides(self._anim_frames)

        enemy_changed = False
        for sdef in anim_enemies:
            cur_f = self._enemy_anim_frames.get(sdef.id, 0)
            cnt = self._enemy_anim_counters.get(sdef.id, sdef.frame_duration) - 1
            if cnt <= 0:
                if sdef.loop or cur_f + 1 < len(sdef.frames):
                    next_f = (cur_f + 1) % len(sdef.frames)
                else:
                    next_f = cur_f
                self._enemy_anim_frames[sdef.id] = next_f
                cnt = sdef.frame_duration
                enemy_changed = True
            self._enemy_anim_counters[sdef.id] = cnt
        if enemy_changed:
            self._canvas.set_enemy_frame_overrides(self._enemy_anim_frames)

    def _set_zoom(self, zoom: int) -> None:
        self._canvas.set_zoom(zoom)

    def _on_canvas_zoom_changed(self, zoom: int) -> None:
        self._gutter.set_zoom(zoom)
        self._lbl_zoom.setText(f"{zoom}x")
