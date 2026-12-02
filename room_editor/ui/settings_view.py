"""Settings tab: global default palette, global tags, movement strategies, and enemy sprites."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from room_editor.io.enemy_sprites import (
    EnemySpritesLoadError,
    EnemySpritesMissingError,
    load_enemy_sprites,
    resolve_enemy_sprites_path,
)
from room_editor.io.png import to_relative_posix_path
from room_editor.model.commands import (
    AddStrategyCommand,
    AddTagCommand,
    DeleteStrategyCommand,
    DeleteTagCommand,
    RenameStrategyCommand,
    RenameTagCommand,
    SetEnemySpritesCommand,
    UndoStack,
    UpdateDefaultPaletteCommand,
)
from room_editor.model.enemies import is_valid_strategy_name
from room_editor.model.palette import PalPaletteTable, Palette
from room_editor.model.project import Project
from room_editor.ui.color_picker import PaletteEditorWidget


class SettingsView(QWidget):
    """Tab widget for global default palette, tags, movement strategies, and enemy sprites link."""

    model_changed = Signal()

    def __init__(self, pal_table: PalPaletteTable, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pal_table = pal_table
        self._project = Project()
        self._undo_stack = UndoStack()
        self._project_file_provider = lambda: None
        self._block_signals = False

        self._setup_ui()

    def set_project_file_provider(self, provider) -> None:
        self._project_file_provider = provider

    def _setup_ui(self) -> None:
        root = QHBoxLayout(self)

        # Column 1: Global default palette + Enemy sprites file link
        col1 = QVBoxLayout()

        pal_box = QGroupBox("Default Palette (copied to new Object Groups)")
        pal_layout = QVBoxLayout(pal_box)
        self._palette_editor = PaletteEditorWidget(self._pal_table, self)
        self._palette_editor.palette_changed.connect(self._on_default_palette_changed)
        pal_layout.addWidget(self._palette_editor)
        col1.addWidget(pal_box)

        sprites_box = QGroupBox("Enemy Sprites File (.sprite.json)")
        sprites_layout = QVBoxLayout(sprites_box)
        self._lbl_enemy_sprites_path = QLabel("(none)")
        self._lbl_enemy_sprites_path.setWordWrap(True)
        self._lbl_enemy_sprites_status = QLabel("Status: none")
        self._lbl_enemy_sprites_status.setWordWrap(True)
        sprites_layout.addWidget(self._lbl_enemy_sprites_path)
        sprites_layout.addWidget(self._lbl_enemy_sprites_status)

        spr_btns = QHBoxLayout()
        btn_browse_spr = QPushButton("Browse...")
        btn_browse_spr.clicked.connect(self._on_browse_enemy_sprites)
        self._btn_reload_spr = QPushButton("Reload")
        self._btn_reload_spr.clicked.connect(self.reload_enemy_sprites)
        self._btn_clear_spr = QPushButton("Clear")
        self._btn_clear_spr.clicked.connect(self._on_clear_enemy_sprites)
        spr_btns.addWidget(btn_browse_spr)
        spr_btns.addWidget(self._btn_reload_spr)
        spr_btns.addWidget(self._btn_clear_spr)
        sprites_layout.addLayout(spr_btns)
        col1.addWidget(sprites_box)
        col1.addStretch()
        root.addLayout(col1, 1)

        # Column 2: Global tags
        tag_box = QGroupBox("Global Tags")
        tag_layout = QVBoxLayout(tag_box)
        self._tag_list = QListWidget()
        tag_layout.addWidget(self._tag_list, 1)

        btns = QHBoxLayout()
        btn_add = QPushButton("Add Tag...")
        btn_add.clicked.connect(self._on_add_tag)
        btn_rename = QPushButton("Rename Tag...")
        btn_rename.clicked.connect(self._on_rename_tag)
        btn_del = QPushButton("Delete Tag")
        btn_del.clicked.connect(self._on_delete_tag)
        btns.addWidget(btn_add)
        btns.addWidget(btn_rename)
        btns.addWidget(btn_del)
        tag_layout.addLayout(btns)
        root.addWidget(tag_box, 1)

        # Column 3: Movement strategies
        strat_box = QGroupBox("Movement Strategies")
        strat_layout = QVBoxLayout(strat_box)
        self._strategy_list = QListWidget()
        strat_layout.addWidget(self._strategy_list, 1)

        s_btns = QHBoxLayout()
        btn_add_s = QPushButton("Add Strategy...")
        btn_add_s.clicked.connect(self._on_add_strategy)
        btn_ren_s = QPushButton("Rename Strategy...")
        btn_ren_s.clicked.connect(self._on_rename_strategy)
        btn_del_s = QPushButton("Delete Strategy")
        btn_del_s.clicked.connect(self._on_delete_strategy)
        s_btns.addWidget(btn_add_s)
        s_btns.addWidget(btn_ren_s)
        s_btns.addWidget(btn_del_s)
        strat_layout.addLayout(s_btns)
        root.addWidget(strat_box, 1)

    def set_context(self, project: Project, undo_stack: UndoStack) -> None:
        self._project = project
        self._undo_stack = undo_stack
        self.refresh()

    def refresh(self) -> None:
        self._block_signals = True
        try:
            self._palette_editor.set_palette(self._project.settings.default_palette)

            cur = self._tag_list.currentItem().text() if self._tag_list.currentItem() else None
            self._tag_list.clear()
            for tag in self._project.tags:
                self._tag_list.addItem(tag)
            if cur is not None:
                for i in range(self._tag_list.count()):
                    if self._tag_list.item(i).text() == cur:
                        self._tag_list.setCurrentRow(i)
                        break

            cur_s = (
                self._strategy_list.currentItem().text()
                if self._strategy_list.currentItem()
                else None
            )
            self._strategy_list.clear()
            for strat in self._project.strategies:
                self._strategy_list.addItem(strat)
            if cur_s is not None:
                for i in range(self._strategy_list.count()):
                    if self._strategy_list.item(i).text() == cur_s:
                        self._strategy_list.setCurrentRow(i)
                        break

            ep = self._project.settings.enemy_sprites_path
            self._lbl_enemy_sprites_path.setText(ep or "(none)")
            st = self._project.enemy_sprites_status
            if st == "ok" and self._project.enemy_sprites is not None:
                self._lbl_enemy_sprites_status.setText(
                    f"Status: OK ({len(self._project.enemy_sprites)} sprite(s))"
                )
                self._lbl_enemy_sprites_status.setStyleSheet("color: #6fd96f;")
            elif st == "missing":
                self._lbl_enemy_sprites_status.setText("Status: MISSING on disk")
                self._lbl_enemy_sprites_status.setStyleSheet("color: #e6b84c;")
            elif st == "invalid":
                self._lbl_enemy_sprites_status.setText(
                    f"Status: INVALID — {self._project.enemy_sprites_error}"
                )
                self._lbl_enemy_sprites_status.setStyleSheet("color: #ee6666;")
            else:
                self._lbl_enemy_sprites_status.setText("Status: none")
                self._lbl_enemy_sprites_status.setStyleSheet("color: #aaaaaa;")
            self._btn_reload_spr.setEnabled(bool(ep))
            self._btn_clear_spr.setEnabled(bool(ep))
        finally:
            self._block_signals = False

    def _base_dir(self) -> Path:
        proj_file = self._project_file_provider()
        if proj_file is not None:
            return Path(proj_file).resolve().parent
        return Path.cwd()

    def _on_default_palette_changed(self, palette: Palette) -> None:
        if self._block_signals:
            return
        self._undo_stack.push_and_execute(
            UpdateDefaultPaletteCommand(self._project, palette)
        )
        self.model_changed.emit()

    def _on_add_tag(self) -> None:
        text, ok = QInputDialog.getText(self, "Add Tag", "Tag name:")
        if not ok:
            return
        tag = text.strip()
        if not tag:
            QMessageBox.warning(self, "Invalid Tag", "Tag name cannot be empty.")
            return
        if tag in self._project.tags:
            QMessageBox.warning(self, "Duplicate Tag", f"Tag '{tag}' already exists.")
            return
        self._undo_stack.push_and_execute(AddTagCommand(self._project, tag))
        self.model_changed.emit()

    def _on_rename_tag(self) -> None:
        item = self._tag_list.currentItem()
        if item is None:
            return
        old_tag = item.text()
        text, ok = QInputDialog.getText(self, "Rename Tag", "New tag name:", text=old_tag)
        if not ok:
            return
        new_tag = text.strip()
        if not new_tag:
            QMessageBox.warning(self, "Invalid Tag", "Tag name cannot be empty.")
            return
        if new_tag == old_tag:
            return
        if new_tag in self._project.tags:
            QMessageBox.warning(self, "Duplicate Tag", f"Tag '{new_tag}' already exists.")
            return
        self._undo_stack.push_and_execute(RenameTagCommand(self._project, old_tag, new_tag))
        self.model_changed.emit()

    def _on_delete_tag(self) -> None:
        item = self._tag_list.currentItem()
        if item is None:
            return
        tag = item.text()
        used_count = sum(1 for o in self._project.objects if tag in o.tags)
        msg = (
            f"Delete tag '{tag}'? It is assigned to {used_count} object(s) and will be removed from them."
            if used_count
            else f"Delete tag '{tag}'?"
        )
        if QMessageBox.question(self, "Delete Tag", msg) != QMessageBox.StandardButton.Yes:
            return
        self._undo_stack.push_and_execute(DeleteTagCommand(self._project, tag))
        self.model_changed.emit()

    def _on_add_strategy(self) -> None:
        text, ok = QInputDialog.getText(self, "Add Strategy", "Strategy name:")
        if not ok:
            return
        strat = text.strip()
        if not is_valid_strategy_name(strat):
            QMessageBox.warning(
                self,
                "Invalid Strategy",
                "Strategy name must contain at least one ASCII letter or digit.",
            )
            return
        conflict = self._project.find_strategy_conflict(strat)
        if conflict is not None:
            QMessageBox.warning(
                self,
                "Duplicate Strategy",
                f"Strategy '{strat}' conflicts with existing strategy '{conflict}'.",
            )
            return
        self._undo_stack.push_and_execute(AddStrategyCommand(self._project, strat))
        self.model_changed.emit()

    def _on_rename_strategy(self) -> None:
        item = self._strategy_list.currentItem()
        if item is None:
            return
        old_strat = item.text()
        text, ok = QInputDialog.getText(
            self, "Rename Strategy", "New strategy name:", text=old_strat
        )
        if not ok:
            return
        new_strat = text.strip()
        if not is_valid_strategy_name(new_strat):
            QMessageBox.warning(
                self,
                "Invalid Strategy",
                "Strategy name must contain at least one ASCII letter or digit.",
            )
            return
        if new_strat == old_strat:
            return
        conflict = self._project.find_strategy_conflict(new_strat, exclude=old_strat)
        if conflict is not None:
            QMessageBox.warning(
                self,
                "Duplicate Strategy",
                f"Strategy '{new_strat}' conflicts with existing strategy '{conflict}'.",
            )
            return
        self._undo_stack.push_and_execute(
            RenameStrategyCommand(self._project, old_strat, new_strat)
        )
        self.model_changed.emit()

    def _on_delete_strategy(self) -> None:
        item = self._strategy_list.currentItem()
        if item is None:
            return
        strat = item.text()
        usages = self._project.find_strategy_usage(strat)
        msg = (
            f"Delete strategy '{strat}'? It is used by {len(usages)} enemy placement(s), "
            "which will be set to no strategy."
            if usages
            else f"Delete strategy '{strat}'?"
        )
        if QMessageBox.question(self, "Delete Strategy", msg) != QMessageBox.StandardButton.Yes:
            return
        self._undo_stack.push_and_execute(DeleteStrategyCommand(self._project, strat))
        self.model_changed.emit()

    def _on_browse_enemy_sprites(self) -> None:
        base_dir = self._base_dir()
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Select Enemy Sprites File",
            str(base_dir),
            "Sprite Studio JSON (*.sprite.json *.json);;All Files (*)",
        )
        if not path_str:
            return
        chosen = Path(path_str)
        try:
            lib = load_enemy_sprites(chosen)
        except EnemySpritesLoadError as exc:
            QMessageBox.critical(self, "Invalid Enemy Sprites File", str(exc))
            return

        proj_file = self._project_file_provider()
        if proj_file is not None:
            rel_path = to_relative_posix_path(chosen, Path(proj_file))
        else:
            rel_path = to_relative_posix_path(chosen, base_dir / "rooms.yaml")
        self._undo_stack.push_and_execute(
            SetEnemySpritesCommand(self._project, rel_path, lib, "ok", "")
        )
        self.model_changed.emit()

    def reload_enemy_sprites(self) -> None:
        """Reload the linked enemy sprites file from disk (never drops unknown enemy IDs)."""
        rel_path = self._project.settings.enemy_sprites_path
        if not rel_path:
            QMessageBox.information(
                self, "No Enemy Sprites File", "No enemy sprites file is linked in Settings."
            )
            return
        resolved = resolve_enemy_sprites_path(rel_path, self._base_dir())
        try:
            lib = load_enemy_sprites(resolved)
        except EnemySpritesMissingError:
            self._project.enemy_sprites = None
            self._project.enemy_sprites_status = "missing"
            self._project.enemy_sprites_error = ""
            self.model_changed.emit()
            QMessageBox.warning(
                self,
                "Missing Enemy Sprites File",
                f"Enemy sprites file not found on disk:\n{rel_path}",
            )
            return
        except EnemySpritesLoadError as exc:
            self._project.enemy_sprites = None
            self._project.enemy_sprites_status = "invalid"
            self._project.enemy_sprites_error = str(exc)
            self.model_changed.emit()
            QMessageBox.critical(self, "Invalid Enemy Sprites File", str(exc))
            return

        self._project.enemy_sprites = lib
        self._project.enemy_sprites_status = "ok"
        self._project.enemy_sprites_error = ""
        self.model_changed.emit()

    def _on_clear_enemy_sprites(self) -> None:
        if not self._project.settings.enemy_sprites_path:
            return
        self._undo_stack.push_and_execute(
            SetEnemySpritesCommand(self._project, "", None, "none", "")
        )
        self.model_changed.emit()
