"""Enemy Areas & Enemy Placements panel and sprite chooser dialog for Room Editor."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from room_editor.model.commands import (
    AddEnemyAreaCommand,
    AddEnemyCommand,
    DeleteEnemyAreaCommand,
    DuplicateEnemyAreaCommand,
    RemoveEnemyCommand,
    RenameEnemyAreaCommand,
    ReorderEnemyCommand,
    ResizeEnemyAreaCommand,
    UndoStack,
    UpdateEnemyCommand,
)
from room_editor.model.enemies import (
    DEFAULT_ENEMY_COLOR,
    ENEMY_AREA_MAX_PLAYERS,
    MAX_ENEMY_PAUSE,
    EnemyArea,
    EnemyPlacement,
    EnemySpeed,
    EnemySpriteDef,
    EnemySpriteLibrary,
    check_area_enemy_budget,
    default_colors_for_sprite,
    validate_area_rows,
    validate_new_enemy_area,
)
from room_editor.model.palette import PalPaletteTable
from room_editor.model.project import ROOM_HEIGHT, ROOM_PIXEL_WIDTH, Project, Room
from room_editor.ui.color_picker import ColorSwatchButton
from room_editor.ui.rendering_qt import QtRenderer


class EnemySpriteChooserDialog(QDialog):
    """Modal chooser displaying enemy sprites with thumbnails, IDs, names, player counts, and initial Y."""

    def __init__(
        self,
        library: EnemySpriteLibrary,
        renderer: QtRenderer,
        parent: QWidget | None = None,
        *,
        max_y: int = 0,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Choose Enemy Sprite")
        self.resize(420, 410)
        self._library = library
        self._selected: EnemySpriteDef | None = None
        self._selected_y = 0

        layout = QVBoxLayout(self)
        self._list = QListWidget()
        self._list.setIconSize(QSize(48, 48))
        for sdef in library.sprites:
            pix = renderer.render_enemy_sprite_pixmap(sdef, sdef.default_colors, scale=2)
            mode_str = "4-color (2P)" if sdef.color_mode == 4 else "2-color (1P)"
            label = f"#{sdef.id} {sdef.name} — {sdef.width}x{sdef.height}, {mode_str}"
            item = QListWidgetItem(QIcon(pix), label)
            item.setData(Qt.ItemDataRole.UserRole, sdef.id)
            self._list.addItem(item)
        if self._list.count() > 0:
            self._list.setCurrentRow(0)
        self._list.itemDoubleClicked.connect(self._on_accept)
        layout.addWidget(self._list, 1)

        y_form = QFormLayout()
        self._spin_y = QSpinBox()
        self._spin_y.setRange(0, max(0, int(max_y)))
        self._spin_y.setValue(0)
        y_form.addRow("Y (above area bottom, scanlines):", self._spin_y)
        layout.addLayout(y_form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def selected_sprite(self) -> EnemySpriteDef | None:
        return self._selected

    @property
    def selected_y(self) -> int:
        return self._selected_y

    def _on_accept(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        sid = int(item.data(Qt.ItemDataRole.UserRole))
        self._selected = self._library.get(sid)
        self._selected_y = self._spin_y.value()
        if self._selected is not None:
            self.accept()


class AddEnemyAreaDialog(QDialog):
    """Modal dialog for creating a new EnemyArea with Name, Start, and End row fields."""

    def __init__(
        self,
        room: Room,
        default_name: str,
        initial_first_row: int,
        initial_last_row: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add Enemy Area")
        self.setMinimumWidth(360)
        self._room = room
        self._result_name = str(default_name).strip()
        self._result_first_row = max(0, min(ROOM_HEIGHT - 1, int(initial_first_row)))
        self._result_last_row = max(0, min(ROOM_HEIGHT - 1, int(initial_last_row)))

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._edit_name = QLineEdit(default_name)
        self._edit_name.returnPressed.connect(self._on_accept)
        self._edit_name.textChanged.connect(self._on_fields_changed)
        form.addRow("Name:", self._edit_name)

        self._spin_first = QSpinBox()
        self._spin_first.setRange(0, ROOM_HEIGHT - 1)
        self._spin_first.setValue(self._result_first_row)
        self._spin_first.valueChanged.connect(self._on_fields_changed)
        form.addRow(f"Start row (0..{ROOM_HEIGHT - 1}):", self._spin_first)

        self._spin_last = QSpinBox()
        self._spin_last.setRange(0, ROOM_HEIGHT - 1)
        self._spin_last.setValue(self._result_last_row)
        self._spin_last.valueChanged.connect(self._on_fields_changed)
        form.addRow(f"End row (0..{ROOM_HEIGHT - 1}):", self._spin_last)

        layout.addLayout(form)

        self._lbl_error = QLabel("")
        self._lbl_error.setWordWrap(True)
        self._lbl_error.setStyleSheet("color: #ee6666; font-weight: bold;")
        self._lbl_error.setVisible(False)
        layout.addWidget(self._lbl_error)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._btn_ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self._btn_ok is not None:
            self._btn_ok.setDefault(True)
            self._btn_ok.setAutoDefault(True)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for spin in (self._spin_first, self._spin_last):
            spin.installEventFilter(self)
            le = spin.lineEdit()
            if le is not None:
                le.installEventFilter(self)

        self._edit_name.selectAll()
        self._edit_name.setFocus()

    @property
    def area_name(self) -> str:
        return self._result_name

    @property
    def first_row(self) -> int:
        return self._result_first_row

    @property
    def last_row(self) -> int:
        return self._result_last_row

    @property
    def error_message(self) -> str:
        return self._lbl_error.text() if self._lbl_error.isVisible() else ""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._on_accept()
                return True
        return super().eventFilter(watched, event)

    def _on_fields_changed(self) -> None:
        if not self._lbl_error.isVisible():
            return
        res = validate_new_enemy_area(
            self._room,
            self._edit_name.text(),
            self._spin_first.value(),
            self._spin_last.value(),
        )
        if res.valid:
            self._lbl_error.setVisible(False)
            self._lbl_error.setText("")
        else:
            self._lbl_error.setText(res.message)

    def _focus_field(self, field_name: str) -> None:
        if field_name == "name":
            self._edit_name.setFocus()
            self._edit_name.selectAll()
        elif field_name == "first_row":
            self._spin_first.setFocus()
            self._spin_first.selectAll()
        elif field_name == "last_row":
            self._spin_last.setFocus()
            self._spin_last.selectAll()

    def _on_accept(self) -> None:
        self._spin_first.interpretText()
        self._spin_last.interpretText()
        res = validate_new_enemy_area(
            self._room,
            self._edit_name.text(),
            self._spin_first.value(),
            self._spin_last.value(),
        )
        if not res.valid:
            self._lbl_error.setText(res.message)
            self._lbl_error.setVisible(True)
            self._focus_field(res.field)
            return
        self._result_name = res.name
        self._result_first_row = res.first_row
        self._result_last_row = res.last_row
        self._lbl_error.setVisible(False)
        super().accept()


class EnemyAreasPanel(QWidget):
    """Right-hand panel inside Room Editor managing enemy areas and enemy placements."""

    model_changed = Signal()
    selection_changed = Signal(int, int)  # (area_index, enemy_index; -1 for none)

    def __init__(
        self,
        renderer: QtRenderer,
        pal_table: PalPaletteTable,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._renderer = renderer
        self._pal_table = pal_table
        self._project = Project()
        self._undo_stack = UndoStack()
        self._room: Room | None = None
        self._selected_area_idx: int = -1
        self._selected_enemy_idx: int = -1
        self._last_enemy_slot: tuple[int, int, int] | None = None
        self._block_signals = False
        self.setMinimumWidth(260)
        self.setMaximumWidth(340)
        self._setup_ui()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)

        # --- Enemy Areas section ---
        areas_box = QGroupBox("Enemy Areas")
        areas_layout = QVBoxLayout(areas_box)

        self._area_list = QListWidget()
        self._area_list.currentRowChanged.connect(self._on_area_row_changed)
        areas_layout.addWidget(self._area_list, 1)

        area_btns = QHBoxLayout()
        self._btn_add_area = QPushButton("+ Add")
        self._btn_add_area.clicked.connect(self._on_add_area)
        self._btn_ren_area = QPushButton("Rename")
        self._btn_ren_area.clicked.connect(self._on_rename_area)
        self._btn_dup_area = QPushButton("Duplicate")
        self._btn_dup_area.clicked.connect(self._on_duplicate_area)
        self._btn_del_area = QPushButton("Delete")
        self._btn_del_area.clicked.connect(self._on_delete_area)
        for b in (
            self._btn_add_area,
            self._btn_ren_area,
            self._btn_dup_area,
            self._btn_del_area,
        ):
            area_btns.addWidget(b)
        areas_layout.addLayout(area_btns)

        row_form = QFormLayout()
        row_spin_box = QHBoxLayout()
        self._spin_first_row = QSpinBox()
        self._spin_first_row.setRange(0, ROOM_HEIGHT - 1)
        self._spin_first_row.valueChanged.connect(self._on_area_rows_edited)
        self._spin_last_row = QSpinBox()
        self._spin_last_row.setRange(0, ROOM_HEIGHT - 1)
        self._spin_last_row.valueChanged.connect(self._on_area_rows_edited)
        row_spin_box.addWidget(QLabel("Start:"))
        row_spin_box.addWidget(self._spin_first_row)
        row_spin_box.addWidget(QLabel("End:"))
        row_spin_box.addWidget(self._spin_last_row)
        row_form.addRow("Rows (0..23):", row_spin_box)
        areas_layout.addLayout(row_form)
        root.addWidget(areas_box, 1)

        # --- Enemies in selected area ---
        enemies_box = QGroupBox("Enemies in Area")
        enemies_layout = QVBoxLayout(enemies_box)

        self._lbl_budget = QLabel("Players used: 0/2")
        enemies_layout.addWidget(self._lbl_budget)

        self._enemy_list = QListWidget()
        self._enemy_list.setIconSize(QSize(32, 32))
        self._enemy_list.currentRowChanged.connect(self._on_enemy_row_changed)
        enemies_layout.addWidget(self._enemy_list, 1)

        en_btns = QHBoxLayout()
        self._btn_add_enemy = QPushButton("+ Add...")
        self._btn_add_enemy.clicked.connect(self._on_add_enemy)
        self._btn_del_enemy = QPushButton("Remove")
        self._btn_del_enemy.clicked.connect(self._on_remove_enemy)
        self._btn_up_enemy = QPushButton("Up")
        self._btn_up_enemy.clicked.connect(lambda: self._on_move_enemy(-1))
        self._btn_dn_enemy = QPushButton("Down")
        self._btn_dn_enemy.clicked.connect(lambda: self._on_move_enemy(1))
        for b in (
            self._btn_add_enemy,
            self._btn_del_enemy,
            self._btn_up_enemy,
            self._btn_dn_enemy,
        ):
            en_btns.addWidget(b)
        enemies_layout.addLayout(en_btns)

        prop_form = QFormLayout()
        pos_row = QHBoxLayout()
        self._spin_x = QSpinBox()
        self._spin_x.setRange(0, ROOM_PIXEL_WIDTH - 1)
        self._spin_x.setSingleStep(1)
        self._spin_x.setToolTip("Horizontal start position in colour clocks (0..160 - width)")
        self._spin_x.valueChanged.connect(self._on_enemy_x_changed)

        self._spin_y = QSpinBox()
        self._spin_y.setRange(0, 7)
        self._spin_y.setSingleStep(1)
        self._spin_y.setToolTip("Height of enemy's bottom edge above area bottom in scanlines (0..band height - 1)")
        self._spin_y.valueChanged.connect(self._on_enemy_y_changed)

        pos_row.addWidget(QLabel("X:"))
        pos_row.addWidget(self._spin_x)
        pos_row.addWidget(QLabel("Y:"))
        pos_row.addWidget(self._spin_y)
        prop_form.addRow("X / Y (clocks / above bottom):", pos_row)

        self._combo_strategy = QComboBox()
        self._combo_strategy.currentIndexChanged.connect(self._on_enemy_strategy_changed)
        prop_form.addRow("Strategy:", self._combo_strategy)

        self._combo_speed = QComboBox()
        for spd in (EnemySpeed.SLOW, EnemySpeed.MEDIUM, EnemySpeed.FAST):
            self._combo_speed.addItem(spd.label, spd.value)
        self._combo_speed.setCurrentIndex(1)
        self._combo_speed.currentIndexChanged.connect(self._on_enemy_speed_changed)
        prop_form.addRow("Speed:", self._combo_speed)

        pause_row = QHBoxLayout()
        self._chk_pause = QCheckBox("Pause")
        self._chk_pause.toggled.connect(self._on_enemy_pause_toggled)
        self._spin_pause = QSpinBox()
        self._spin_pause.setRange(0, MAX_ENEMY_PAUSE)
        self._spin_pause.setValue(1)
        self._spin_pause.setEnabled(False)
        self._spin_pause.valueChanged.connect(self._on_enemy_pause_value_changed)
        pause_row.addWidget(self._chk_pause)
        pause_row.addWidget(self._spin_pause)
        pause_row.addWidget(QLabel("s"))
        pause_row.addStretch(1)
        prop_form.addRow("Pause:", pause_row)

        self._btn_color0 = ColorSwatchButton(self._pal_table, DEFAULT_ENEMY_COLOR, self)
        self._btn_color0.color_changed.connect(lambda c: self._on_enemy_color_changed(0, c))
        self._lbl_color0 = QLabel("Player 1 color:")
        prop_form.addRow(self._lbl_color0, self._btn_color0)

        self._btn_color1 = ColorSwatchButton(self._pal_table, DEFAULT_ENEMY_COLOR, self)
        self._btn_color1.color_changed.connect(lambda c: self._on_enemy_color_changed(1, c))
        self._lbl_color1 = QLabel("Player 2 color:")
        prop_form.addRow(self._lbl_color1, self._btn_color1)

        enemies_layout.addLayout(prop_form)
        root.addWidget(enemies_box, 2)

    def set_context(self, project: Project, undo_stack: UndoStack, room: Room | None) -> None:
        room_changed = self._room is not room
        self._project = project
        self._undo_stack = undo_stack
        self._room = room
        if room_changed:
            self._selected_area_idx = 0 if (room is not None and room.enemy_areas) else -1
            self._selected_enemy_idx = -1
            self._last_enemy_slot = None
        self.refresh()

    def select_area_enemy(self, area_idx: int, enemy_idx: int) -> None:
        """Synchronize panel selection when user clicks an area or enemy on the room canvas."""
        if self._room is None:
            return
        if not (0 <= area_idx < len(self._room.enemy_areas)):
            self._selected_area_idx = -1
            self._selected_enemy_idx = -1
        else:
            self._selected_area_idx = area_idx
            area = self._room.enemy_areas[area_idx]
            if 0 <= enemy_idx < len(area.enemies):
                self._selected_enemy_idx = enemy_idx
            else:
                self._selected_enemy_idx = -1
        self.refresh()

    def refresh(self) -> None:
        self._block_signals = True
        try:
            room = self._room
            self._area_list.clear()
            has_room = room is not None
            self._btn_add_area.setEnabled(has_room)

            if room is not None:
                for area in room.enemy_areas:
                    used = area.players_used(self._project.enemy_sprites)
                    self._area_list.addItem(
                        f"{area.name} [{area.first_row}..{area.last_row}] ({used}/{ENEMY_AREA_MAX_PLAYERS})"
                    )
                if not room.enemy_areas:
                    self._selected_area_idx = -1
                elif not (0 <= self._selected_area_idx < len(room.enemy_areas)):
                    self._selected_area_idx = 0
                if self._selected_area_idx >= 0:
                    self._area_list.setCurrentRow(self._selected_area_idx)
            else:
                self._selected_area_idx = -1

            area = (
                room.enemy_areas[self._selected_area_idx]
                if (room is not None and 0 <= self._selected_area_idx < len(room.enemy_areas))
                else None
            )
            has_area = area is not None
            self._btn_ren_area.setEnabled(has_area)
            self._btn_dup_area.setEnabled(has_area)
            self._btn_del_area.setEnabled(has_area)
            self._spin_first_row.setEnabled(has_area)
            self._spin_last_row.setEnabled(has_area)
            self._btn_add_enemy.setEnabled(
                has_area
                and self._project.enemy_sprites is not None
                and len(self._project.enemy_sprites) > 0
            )

            self._enemy_list.clear()
            if area is not None:
                self._spin_first_row.setValue(max(0, min(ROOM_HEIGHT - 1, area.first_row)))
                self._spin_last_row.setValue(max(0, min(ROOM_HEIGHT - 1, area.last_row)))
                used = area.players_used(self._project.enemy_sprites)
                self._lbl_budget.setText(f"Players used: {used}/{ENEMY_AREA_MAX_PLAYERS}")
                if used > ENEMY_AREA_MAX_PLAYERS:
                    self._lbl_budget.setStyleSheet("color: #ee6666; font-weight: bold;")
                elif used == ENEMY_AREA_MAX_PLAYERS:
                    self._lbl_budget.setStyleSheet("color: #e6b84c; font-weight: bold;")
                else:
                    self._lbl_budget.setStyleSheet("color: #88d888;")

                for idx, enemy in enumerate(area.enemies):
                    sdef = self._project.get_enemy_sprite(enemy.sprite_id)
                    strat_disp = enemy.strategy or "(none)"
                    speed_disp = (
                        enemy.speed.label
                        if isinstance(enemy.speed, EnemySpeed)
                        else str(enemy.speed)
                    )
                    pause_disp = f", Pause {enemy.pause} s" if enemy.pause is not None else ""
                    meta_disp = f"{strat_disp}, {speed_disp}{pause_disp}"
                    if sdef is not None:
                        pix = self._renderer.render_enemy_sprite_pixmap(
                            sdef, enemy.colors, scale=2
                        )
                        p_cnt = sdef.players_used
                        lbl = f"{idx + 1}. #{sdef.id} {sdef.name} ({p_cnt}P) x={enemy.x} y={enemy.y} [{meta_disp}]"
                        item = QListWidgetItem(QIcon(pix), lbl)
                    else:
                        lbl = f"{idx + 1}. [ERR unknown #{enemy.sprite_id}] x={enemy.x} y={enemy.y} [{meta_disp}]"
                        item = QListWidgetItem(lbl)
                    self._enemy_list.addItem(item)

                if not area.enemies:
                    self._selected_enemy_idx = -1
                elif self._selected_enemy_idx >= len(area.enemies):
                    self._selected_enemy_idx = len(area.enemies) - 1
                if self._selected_enemy_idx >= 0:
                    self._enemy_list.setCurrentRow(self._selected_enemy_idx)
            else:
                self._spin_first_row.setValue(0)
                self._spin_last_row.setValue(0)
                self._lbl_budget.setText(f"Players used: 0/{ENEMY_AREA_MAX_PLAYERS}")
                self._lbl_budget.setStyleSheet("")
                self._selected_enemy_idx = -1

            self._refresh_enemy_properties(area)
        finally:
            self._block_signals = False

    def _refresh_enemy_properties(self, area: EnemyArea | None) -> None:
        enemy = (
            area.enemies[self._selected_enemy_idx]
            if (area is not None and 0 <= self._selected_enemy_idx < len(area.enemies))
            else None
        )
        has_enemy = enemy is not None
        self._btn_del_enemy.setEnabled(has_enemy)
        self._btn_up_enemy.setEnabled(has_enemy and self._selected_enemy_idx > 0)
        self._btn_dn_enemy.setEnabled(
            has_enemy and area is not None and self._selected_enemy_idx < len(area.enemies) - 1
        )
        self._spin_x.setEnabled(has_enemy)
        self._spin_y.setEnabled(has_enemy)
        self._combo_strategy.setEnabled(has_enemy)
        self._combo_speed.setEnabled(has_enemy)
        self._chk_pause.setEnabled(has_enemy)

        self._combo_strategy.clear()
        self._combo_strategy.addItem("(none)", "")
        for strat in self._project.strategies:
            self._combo_strategy.addItem(strat, strat)

        max_y = area.max_enemy_y if area is not None else 7
        if enemy is None:
            self._last_enemy_slot = None
            self._spin_x.setRange(0, ROOM_PIXEL_WIDTH - 1)
            self._spin_x.setValue(0)
            self._spin_y.setRange(0, max_y)
            self._spin_y.setValue(0)
            self._combo_speed.setCurrentIndex(1)
            self._chk_pause.setChecked(False)
            self._spin_pause.setEnabled(False)
            self._spin_pause.setValue(1)
            self._lbl_color0.setVisible(False)
            self._btn_color0.setVisible(False)
            self._lbl_color1.setVisible(False)
            self._btn_color1.setVisible(False)
            return

        slot_key = (id(self._room), self._selected_area_idx, self._selected_enemy_idx)
        slot_changed = self._last_enemy_slot != slot_key
        self._last_enemy_slot = slot_key

        sdef = self._project.get_enemy_sprite(enemy.sprite_id)
        max_x = sdef.max_x if sdef is not None else (ROOM_PIXEL_WIDTH - 1)
        self._spin_x.setRange(0, max_x)
        self._spin_x.setValue(max(0, min(max_x, enemy.x)))
        self._spin_y.setRange(0, max_y)
        self._spin_y.setValue(
            max(0, min(max_y, enemy.y)) if isinstance(enemy.y, int) and not isinstance(enemy.y, bool) else 0
        )

        if enemy.strategy and enemy.strategy not in self._project.strategies:
            self._combo_strategy.addItem(f"[ERR: {enemy.strategy}]", enemy.strategy)
        idx = self._combo_strategy.findData(enemy.strategy)
        self._combo_strategy.setCurrentIndex(idx if idx >= 0 else 0)

        speed_val = enemy.speed.value if isinstance(enemy.speed, EnemySpeed) else str(enemy.speed)
        spd_idx = self._combo_speed.findData(speed_val)
        self._combo_speed.setCurrentIndex(spd_idx if spd_idx >= 0 else 1)

        if enemy.pause is None:
            self._chk_pause.setChecked(False)
            self._spin_pause.setEnabled(False)
            if slot_changed:
                self._spin_pause.setValue(1)
        else:
            self._chk_pause.setChecked(True)
            self._spin_pause.setEnabled(True)
            self._spin_pause.setValue(max(0, min(MAX_ENEMY_PAUSE, int(enemy.pause))))

        need_colors = sdef.players_used if sdef is not None else max(1, len(enemy.colors))
        c0 = enemy.colors[0] if len(enemy.colors) >= 1 else DEFAULT_ENEMY_COLOR
        self._lbl_color0.setVisible(True)
        self._btn_color0.setVisible(True)
        self._btn_color0.set_color_value(c0)

        if need_colors >= 2:
            c1 = enemy.colors[1] if len(enemy.colors) >= 2 else DEFAULT_ENEMY_COLOR
            self._lbl_color1.setVisible(True)
            self._btn_color1.setVisible(True)
            self._btn_color1.set_color_value(c1)
        else:
            self._lbl_color1.setVisible(False)
            self._btn_color1.setVisible(False)

    def _on_area_row_changed(self, row: int) -> None:
        if self._block_signals:
            return
        self._selected_area_idx = row
        self._selected_enemy_idx = 0 if (
            self._room is not None
            and 0 <= row < len(self._room.enemy_areas)
            and self._room.enemy_areas[row].enemies
        ) else -1
        self.refresh()
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_enemy_row_changed(self, row: int) -> None:
        if self._block_signals:
            return
        self._selected_enemy_idx = row
        area = (
            self._room.enemy_areas[self._selected_area_idx]
            if (self._room is not None and 0 <= self._selected_area_idx < len(self._room.enemy_areas))
            else None
        )
        self._block_signals = True
        try:
            self._refresh_enemy_properties(area)
        finally:
            self._block_signals = False
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_add_area(self) -> None:
        if self._room is None:
            return
        default_name = self._room.next_free_enemy_area_name()
        dlg = AddEnemyAreaDialog(
            self._room,
            default_name,
            self._spin_first_row.value(),
            self._spin_last_row.value(),
            self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cmd = AddEnemyAreaCommand(
            self._room,
            EnemyArea(name=dlg.area_name, first_row=dlg.first_row, last_row=dlg.last_row),
        )
        self._undo_stack.push_and_execute(cmd)
        self._selected_area_idx = cmd.result_index
        self._selected_enemy_idx = -1
        self._last_enemy_slot = None
        self.refresh()
        self.model_changed.emit()
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_rename_area(self) -> None:
        if self._room is None or not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return
        area = self._room.enemy_areas[self._selected_area_idx]
        text, ok = QInputDialog.getText(
            self, "Rename Enemy Area", "Area name:", text=area.name
        )
        if not ok:
            return
        new_name = text.strip()
        if new_name == area.name:
            return
        try:
            cmd = RenameEnemyAreaCommand(self._room, self._selected_area_idx, new_name)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Area Name", str(exc))
            return
        self._undo_stack.push_and_execute(cmd)
        self.refresh()
        self.model_changed.emit()

    def _find_free_span(self, room: Room, desired_len: int) -> tuple[int, int] | None:
        span = max(1, desired_len)
        for start in range(ROOM_HEIGHT - span + 1):
            ok, _ = validate_area_rows(room.enemy_areas, start, start + span - 1)
            if ok:
                return start, start + span - 1
        free_row = room.find_free_enemy_area_row()
        if free_row is not None:
            return free_row, free_row
        return None

    def _on_duplicate_area(self) -> None:
        if self._room is None or not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return
        src = self._room.enemy_areas[self._selected_area_idx]
        span = self._find_free_span(self._room, src.row_count)
        if span is None:
            QMessageBox.warning(
                self,
                "Cannot Duplicate Area",
                "No free rows available in this room for the duplicated area.",
            )
            return
        default_name = self._room.next_free_enemy_area_name(f"{src.name}_copy")
        text, ok = QInputDialog.getText(
            self,
            "Duplicate Enemy Area",
            f"New area name (rows {span[0]}..{span[1]}):",
            text=default_name,
        )
        if not ok:
            return
        try:
            cmd = DuplicateEnemyAreaCommand(
                self._room,
                self._selected_area_idx,
                text.strip(),
                span[0],
                span[1],
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot Duplicate Area", str(exc))
            return
        self._undo_stack.push_and_execute(cmd)
        self._selected_area_idx = cmd.result_index
        self._selected_enemy_idx = 0 if self._room.enemy_areas[cmd.result_index].enemies else -1
        self._last_enemy_slot = None
        self.refresh()
        self.model_changed.emit()
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_delete_area(self) -> None:
        if self._room is None or not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return
        area = self._room.enemy_areas[self._selected_area_idx]
        if area.enemies:
            ans = QMessageBox.question(
                self,
                "Delete Enemy Area",
                f"Delete enemy area '{area.name}' and its {len(area.enemies)} enemy placement(s)?",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self._undo_stack.push_and_execute(
            DeleteEnemyAreaCommand(self._room, self._selected_area_idx)
        )
        self._selected_area_idx = min(self._selected_area_idx, len(self._room.enemy_areas) - 1)
        self._selected_enemy_idx = -1
        self._last_enemy_slot = None
        self.refresh()
        self.model_changed.emit()
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_area_rows_edited(self, _val: int) -> None:
        if self._block_signals or self._room is None:
            return
        if not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return
        area = self._room.enemy_areas[self._selected_area_idx]
        new_first = self._spin_first_row.value()
        new_last = self._spin_last_row.value()
        if new_first == area.first_row and new_last == area.last_row:
            return
        try:
            cmd = ResizeEnemyAreaCommand(
                self._room,
                self._selected_area_idx,
                new_first,
                new_last,
                library=self._project.enemy_sprites,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Area Rows", str(exc))
            self._block_signals = True
            try:
                self._spin_first_row.setValue(max(0, min(ROOM_HEIGHT - 1, area.first_row)))
                self._spin_last_row.setValue(max(0, min(ROOM_HEIGHT - 1, area.last_row)))
            finally:
                self._block_signals = False
            return
        self._undo_stack.push_and_execute(cmd)
        self._selected_area_idx = cmd.result_index
        self._last_enemy_slot = None
        self.refresh()
        self.model_changed.emit()
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_add_enemy(self) -> None:
        if self._room is None or not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return
        lib = self._project.enemy_sprites
        if lib is None or not lib:
            QMessageBox.warning(
                self,
                "No Enemy Sprites",
                "Link a valid enemy sprites JSON file in Settings first.",
            )
            return
        area = self._room.enemy_areas[self._selected_area_idx]
        dlg = EnemySpriteChooserDialog(lib, self._renderer, self, max_y=area.max_enemy_y)
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.selected_sprite is None:
            return
        sdef = dlg.selected_sprite
        ok, _used, err = check_area_enemy_budget(area, lib, add_sprite=sdef)
        if not ok:
            QMessageBox.warning(self, "Hardware Player Limit Reached", err)
            return
        placement = EnemyPlacement(
            sprite_id=sdef.id,
            x=min(64, sdef.max_x),
            y=dlg.selected_y,
            strategy="",
            colors=default_colors_for_sprite(sdef),
        )
        try:
            cmd = AddEnemyCommand(self._project, self._room, self._selected_area_idx, placement)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot Add Enemy", str(exc))
            return
        self._undo_stack.push_and_execute(cmd)
        self._selected_enemy_idx = len(area.enemies) - 1
        self._last_enemy_slot = None
        self.refresh()
        self.model_changed.emit()
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_remove_enemy(self) -> None:
        if self._room is None or not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return
        area = self._room.enemy_areas[self._selected_area_idx]
        if not (0 <= self._selected_enemy_idx < len(area.enemies)):
            return
        self._undo_stack.push_and_execute(
            RemoveEnemyCommand(self._room, self._selected_area_idx, self._selected_enemy_idx)
        )
        self._selected_enemy_idx = min(self._selected_enemy_idx, len(area.enemies) - 1)
        self._last_enemy_slot = None
        self.refresh()
        self.model_changed.emit()
        self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _on_move_enemy(self, delta: int) -> None:
        if self._room is None or not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return
        area = self._room.enemy_areas[self._selected_area_idx]
        idx = self._selected_enemy_idx
        target = idx + delta
        if not (0 <= idx < len(area.enemies)) or not (0 <= target < len(area.enemies)):
            return
        cmd = ReorderEnemyCommand(self._room, self._selected_area_idx, idx, target)
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self._selected_enemy_idx = target
            self._last_enemy_slot = None
            self.refresh()
            self.model_changed.emit()
            self.selection_changed.emit(self._selected_area_idx, self._selected_enemy_idx)

    def _active_area_enemy(self) -> tuple[EnemyArea, EnemyPlacement] | None:
        """Return (area, enemy) for current selection when editing an enemy, else None."""
        if self._block_signals or self._room is None:
            return None
        if not (0 <= self._selected_area_idx < len(self._room.enemy_areas)):
            return None
        area = self._room.enemy_areas[self._selected_area_idx]
        if not (0 <= self._selected_enemy_idx < len(area.enemies)):
            return None
        return area, area.enemies[self._selected_enemy_idx]

    def _on_enemy_x_changed(self, value: int) -> None:
        pair = self._active_area_enemy()
        if pair is None or self._room is None:
            return
        try:
            cmd = UpdateEnemyCommand(
                self._project,
                self._room,
                self._selected_area_idx,
                self._selected_enemy_idx,
                x=value,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Enemy Position", str(exc))
            return
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self.refresh()
            self.model_changed.emit()

    def _on_enemy_y_changed(self, value: int) -> None:
        pair = self._active_area_enemy()
        if pair is None or self._room is None:
            return
        try:
            cmd = UpdateEnemyCommand(
                self._project,
                self._room,
                self._selected_area_idx,
                self._selected_enemy_idx,
                y=value,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Enemy Vertical Position", str(exc))
            return
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self.refresh()
            self.model_changed.emit()

    def _on_enemy_strategy_changed(self, _idx: int) -> None:
        if self._active_area_enemy() is None or self._room is None:
            return
        strat = str(self._combo_strategy.currentData() or "")
        cmd = UpdateEnemyCommand(
            self._project,
            self._room,
            self._selected_area_idx,
            self._selected_enemy_idx,
            strategy=strat,
        )
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self.refresh()
            self.model_changed.emit()

    def _on_enemy_speed_changed(self, _idx: int) -> None:
        if self._active_area_enemy() is None or self._room is None:
            return
        speed_val = str(self._combo_speed.currentData() or EnemySpeed.MEDIUM.value)
        cmd = UpdateEnemyCommand(
            self._project,
            self._room,
            self._selected_area_idx,
            self._selected_enemy_idx,
            speed=EnemySpeed(speed_val),
        )
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self.refresh()
            self.model_changed.emit()

    def _on_enemy_pause_toggled(self, checked: bool) -> None:
        if self._active_area_enemy() is None or self._room is None:
            return
        self._spin_pause.setEnabled(checked)
        new_pause = int(self._spin_pause.value()) if checked else None
        cmd = UpdateEnemyCommand(
            self._project,
            self._room,
            self._selected_area_idx,
            self._selected_enemy_idx,
            pause=new_pause,
        )
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self.refresh()
            self.model_changed.emit()

    def _on_enemy_pause_value_changed(self, value: int) -> None:
        if self._active_area_enemy() is None or self._room is None:
            return
        if not self._chk_pause.isChecked():
            return
        cmd = UpdateEnemyCommand(
            self._project,
            self._room,
            self._selected_area_idx,
            self._selected_enemy_idx,
            pause=int(value),
        )
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self.refresh()
            self.model_changed.emit()

    def _on_enemy_color_changed(self, slot: int, color_val: int) -> None:
        pair = self._active_area_enemy()
        if pair is None or self._room is None:
            return
        _area, enemy = pair
        sdef = self._project.get_enemy_sprite(enemy.sprite_id)
        needed = sdef.players_used if sdef is not None else max(1, len(enemy.colors))
        new_colors = list(enemy.colors)
        while len(new_colors) < needed:
            new_colors.append(DEFAULT_ENEMY_COLOR)
        new_colors[slot] = int(color_val) & 0xFF
        cmd = UpdateEnemyCommand(
            self._project,
            self._room,
            self._selected_area_idx,
            self._selected_enemy_idx,
            colors=new_colors[:needed],
        )
        if cmd.has_change:
            self._undo_stack.push_and_execute(cmd)
            self.refresh()
            self.model_changed.emit()
