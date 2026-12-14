"""Dialogs for editing bidirectional object-linked teleports and hero start position."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from room_editor.model.project import (
    ROOM_HEIGHT,
    ROOM_WIDTH,
    Project,
    Room,
    EndPosition,
    StartPosition,
    Teleport,
    TeleportEndpoint,
)


class TeleportDialog(QDialog):
    """Create or edit a bidirectional teleport between two placed object instances."""

    def __init__(
        self,
        project: Project,
        teleport: Teleport | None = None,
        initial_room_a: int | None = None,
        initial_room_b: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Teleport Endpoints")
        self._project = project
        self._rooms = sorted(project.rooms, key=lambda r: r.id)
        self._rooms_by_id = {r.id: r for r in self._rooms}
        self._objects_by_id = {o.id: o for o in project.objects}

        layout = QVBoxLayout(self)
        row = QHBoxLayout()

        self._a_room, self._a_obj = self._build_endpoint_box("Endpoint A", row)
        self._b_room, self._b_obj = self._build_endpoint_box("Endpoint B", row)
        layout.addLayout(row)

        self._lbl_hint = QLabel("")
        self._lbl_hint.setStyleSheet("color: #c88;")
        layout.addWidget(self._lbl_hint)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)

        self._a_room.currentIndexChanged.connect(self._on_room_a_changed)
        self._b_room.currentIndexChanged.connect(self._on_room_b_changed)
        self._a_obj.currentIndexChanged.connect(self._sync_ok_button)
        self._b_obj.currentIndexChanged.connect(self._sync_ok_button)

        if teleport is not None:
            self._set_combo_room(self._a_room, teleport.a.room_id)
            self._populate_objects(self._a_room, self._a_obj, teleport.a)
            self._set_combo_room(self._b_room, teleport.b.room_id)
            self._populate_objects(self._b_room, self._b_obj, teleport.b)
        else:
            if initial_room_a is not None:
                self._set_combo_room(self._a_room, initial_room_a)
            if initial_room_b is not None:
                self._set_combo_room(self._b_room, initial_room_b)
            self._populate_objects(self._a_room, self._a_obj)
            self._populate_objects(self._b_room, self._b_obj)
            # If both endpoints default to the same instance, advance B to the 2nd object if available
            if (
                self._a_room.currentData() == self._b_room.currentData()
                and self._a_obj.currentData() is not None
                and self._a_obj.currentData() == self._b_obj.currentData()
                and self._b_obj.count() > 1
            ):
                self._b_obj.setCurrentIndex(1)

        self._sync_ok_button()

    def _build_endpoint_box(
        self,
        title: str,
        parent_layout: QHBoxLayout,
    ) -> tuple[QComboBox, QComboBox]:
        box = QGroupBox(title)
        form = QFormLayout(box)

        room_combo = QComboBox()
        for r in self._rooms:
            room_combo.addItem(f"{r.id}: {r.name}", r.id)

        obj_combo = QComboBox()
        obj_combo.setMinimumWidth(220)

        form.addRow("Room:", room_combo)
        form.addRow("Object:", obj_combo)
        parent_layout.addWidget(box)
        return room_combo, obj_combo

    def _populate_objects(
        self,
        room_combo: QComboBox,
        obj_combo: QComboBox,
        select_ep: TeleportEndpoint | None = None,
    ) -> None:
        obj_combo.blockSignals(True)
        obj_combo.clear()
        room_id = room_combo.currentData()
        room = self._rooms_by_id.get(room_id) if isinstance(room_id, int) else None
        if room is not None and room.instances:
            sorted_insts = sorted(
                room.instances,
                key=lambda inst: (inst.y, inst.x, inst.object_id),
            )
            for inst in sorted_insts:
                obj = self._objects_by_id.get(inst.object_id)
                if obj is not None:
                    olabel = f"{obj.group}/{obj.name}" if obj.group else obj.name
                else:
                    olabel = f"#{inst.object_id}"
                obj_combo.addItem(
                    f"#{inst.object_id} {olabel} @ ({inst.x}, {inst.y})",
                    (inst.object_id, inst.x, inst.y),
                )
            if select_ep is not None and select_ep.object_id > 0:
                target = (select_ep.object_id, select_ep.x, select_ep.y)
                idx = obj_combo.findData(target)
                if idx >= 0:
                    obj_combo.setCurrentIndex(idx)
        else:
            obj_combo.addItem("(no objects in room)", None)
        obj_combo.blockSignals(False)
        self._sync_ok_button()

    def _on_room_a_changed(self, _idx: int = 0) -> None:
        self._populate_objects(self._a_room, self._a_obj)

    def _on_room_b_changed(self, _idx: int = 0) -> None:
        self._populate_objects(self._b_room, self._b_obj)

    def _sync_ok_button(self, _idx: int = 0) -> None:
        ok_btn = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is None:
            return
        ra = self._a_room.currentData()
        rb = self._b_room.currentData()
        da = self._a_obj.currentData()
        db = self._b_obj.currentData()
        if da is None or db is None:
            ok_btn.setEnabled(False)
            self._lbl_hint.setText("Both endpoints must select a placed object.")
        elif ra == rb and da == db:
            ok_btn.setEnabled(False)
            self._lbl_hint.setText("Endpoint A and Endpoint B cannot be the same object instance.")
        else:
            ok_btn.setEnabled(True)
            self._lbl_hint.setText("")

    @staticmethod
    def _set_combo_room(combo: QComboBox, room_id: int) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == room_id:
                combo.setCurrentIndex(i)
                return

    def build_teleport(self) -> Teleport:
        da = self._a_obj.currentData()
        db = self._b_obj.currentData()
        if da is None or db is None:
            raise ValueError("Both teleport endpoints must select a placed object.")
        a_obj_id, a_x, a_y = da
        b_obj_id, b_x, b_y = db
        return Teleport(
            a=TeleportEndpoint(
                room_id=int(self._a_room.currentData()),
                x=int(a_x),
                y=int(a_y),
                object_id=int(a_obj_id),
            ),
            b=TeleportEndpoint(
                room_id=int(self._b_room.currentData()),
                x=int(b_x),
                y=int(b_y),
                object_id=int(b_obj_id),
            ),
        )


class StartPositionDialog(QDialog):
    """Choose the unique hero start room and (x, y) coordinates."""

    def __init__(
        self,
        rooms: list[Room],
        current: StartPosition | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Hero Start Position")
        self._rooms = sorted(rooms, key=lambda r: r.id)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._room_combo = QComboBox()
        for r in self._rooms:
            self._room_combo.addItem(f"{r.id}: {r.name}", r.id)

        self._sx = QSpinBox()
        self._sx.setRange(0, ROOM_WIDTH - 1)
        self._sy = QSpinBox()
        self._sy.setRange(0, ROOM_HEIGHT - 1)

        if current is not None:
            TeleportDialog._set_combo_room(self._room_combo, current.room_id)
            self._sx.setValue(current.x)
            self._sy.setValue(current.y)
        else:
            self._sx.setValue(2)
            self._sy.setValue(17)

        form.addRow("Room:", self._room_combo)
        form.addRow(f"X (0..{ROOM_WIDTH - 1}):", self._sx)
        form.addRow(f"Y (0..{ROOM_HEIGHT - 1}):", self._sy)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def build_start_position(self) -> StartPosition:
        return StartPosition(
            room_id=int(self._room_combo.currentData()),
            x=self._sx.value(),
            y=self._sy.value(),
        )


class EndPositionDialog(QDialog):
    """Choose (or clear) the optional hero end/finish room and (x, y) coordinates."""

    def __init__(
        self,
        rooms: list[Room],
        current: EndPosition | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Hero End Position")
        self._rooms = sorted(rooms, key=lambda r: r.id)
        self._cleared = False

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._room_combo = QComboBox()
        for r in self._rooms:
            self._room_combo.addItem(f"{r.id}: {r.name}", r.id)

        self._ex = QSpinBox()
        self._ex.setRange(0, ROOM_WIDTH - 1)
        self._ey = QSpinBox()
        self._ey.setRange(0, ROOM_HEIGHT - 1)

        if current is not None:
            TeleportDialog._set_combo_room(self._room_combo, current.room_id)
            self._ex.setValue(current.x)
            self._ey.setValue(current.y)
        else:
            self._ex.setValue(2)
            self._ey.setValue(17)

        form.addRow("Room:", self._room_combo)
        form.addRow(f"X (0..{ROOM_WIDTH - 1}):", self._ex)
        form.addRow(f"Y (0..{ROOM_HEIGHT - 1}):", self._ey)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        clear_btn = buttons.addButton("Clear", QDialogButtonBox.ButtonRole.DestructiveRole)
        clear_btn.setEnabled(current is not None)
        clear_btn.clicked.connect(self._on_clear)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_clear(self) -> None:
        self._cleared = True
        self.accept()

    def build_end_position(self) -> EndPosition | None:
        if self._cleared:
            return None
        return EndPosition(
            room_id=int(self._room_combo.currentData()),
            x=self._ex.value(),
            y=self._ey.value(),
        )
