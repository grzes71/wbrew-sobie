"""Command pattern and Undo/Redo stack for all Project mutations."""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from typing import Literal

_UNSET = object()

from room_editor.model.enemies import (
    ENEMY_AREA_MAX_PLAYERS,
    MAX_ENEMY_PAUSE,
    EnemyArea,
    EnemyPlacement,
    EnemySpeed,
    EnemySpriteLibrary,
    EnemySpritesStatus,
    check_area_enemy_budget,
    is_valid_enemy_pause,
    is_valid_enemy_y,
    is_valid_strategy_name,
    validate_area_resize_enemies,
    validate_area_rows,
    validate_new_enemy_area,
)
from room_editor.model.glyphs import (
    MAX_ANIMATION_SPEED,
    MAX_FRAME_DURATION,
    MAX_GROUP_REPEAT,
    MAX_OBJECT_FRAMES,
    FrameGroup,
    IndexedImage,
    StampRegion,
)
from room_editor.model.palette import NamedPalette, Palette, clamp_atari_color
from room_editor.model.project import (
    MAX_INSTANCE_AMOUNT,
    ROOM_PIXEL_WIDTH,
    GameObject,
    ImageStatus,
    ObjectGroup,
    ObjectInstance,
    Project,
    Room,
    RowAssignment,
    EndPosition,
    StartPosition,
    Teleport,
    TeleportEndpoint,
    adjust_groups_on_remove,
    adjust_groups_on_reorder,
)


class Command(ABC):
    """Base class for reversible project mutations."""

    description: str = ""

    @abstractmethod
    def execute(self) -> None:
        """Apply the command to the model."""

    @abstractmethod
    def undo(self) -> None:
        """Revert the command on the model."""


class UndoStack:
    """Bounded undo/redo command history with clean-state tracking."""

    def __init__(self, max_depth: int = 250) -> None:
        self.max_depth = max_depth
        self._undo_stack: list[Command] = []
        self._redo_stack: list[Command] = []
        self._clean_index: int = 0
        self._listeners: list[Callable[[], None]] = []

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Register a callback invoked whenever stack state changes."""
        self._listeners.append(callback)

    def _notify(self) -> None:
        for cb in self._listeners:
            cb()

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    @property
    def is_dirty(self) -> bool:
        return len(self._undo_stack) != self._clean_index

    def mark_clean(self) -> None:
        """Record the current stack depth as saved/clean."""
        self._clean_index = len(self._undo_stack)
        self._notify()

    def clear(self) -> None:
        """Reset both stacks and mark clean."""
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._clean_index = 0
        self._notify()

    def push_and_execute(self, cmd: Command) -> None:
        """Execute a command and push it onto the undo stack."""
        cmd.execute()
        self._undo_stack.append(cmd)
        if len(self._undo_stack) > self.max_depth:
            self._undo_stack.pop(0)
            self._clean_index -= 1
        self._redo_stack.clear()
        self._notify()

    def undo(self) -> Command | None:
        """Undo the most recent command, returning it if one existed."""
        if not self._undo_stack:
            return None
        cmd = self._undo_stack.pop()
        cmd.undo()
        self._redo_stack.append(cmd)
        self._notify()
        return cmd

    def redo(self) -> Command | None:
        """Redo the most recently undone command, returning it if one existed."""
        if not self._redo_stack:
            return None
        cmd = self._redo_stack.pop()
        cmd.execute()
        self._undo_stack.append(cmd)
        self._notify()
        return cmd


# ---------------------------------------------------------------------------
# Room commands
# ---------------------------------------------------------------------------


class AddRoomCommand(Command):
    def __init__(self, project: Project, room: Room) -> None:
        self.description = f"Add room '{room.name}'"
        self._project = project
        self._room = room
        self._old_start: StartPosition | None = None

    def execute(self) -> None:
        self._project.rooms.append(self._room)
        if self._project.start is None:
            self._old_start = None
            self._project.start = StartPosition(room_id=self._room.id, x=1, y=1)
        else:
            self._old_start = copy.deepcopy(self._project.start)

    def undo(self) -> None:
        if self._room in self._project.rooms:
            self._project.rooms.remove(self._room)
        self._project.start = copy.deepcopy(self._old_start)


class DeleteRoomCommand(Command):
    def __init__(self, project: Project, room_id: int) -> None:
        self.description = f"Delete room {room_id}"
        self._project = project
        self._room_id = room_id
        self._removed_room: Room | None = None
        self._removed_index: int = -1
        self._old_teleports: list[Teleport] = []
        self._old_start: StartPosition | None = None
        self._old_end: EndPosition | None = None

    def execute(self) -> None:
        self._old_teleports = list(self._project.teleports)
        self._old_start = copy.deepcopy(self._project.start)
        self._old_end = copy.deepcopy(self._project.end)
        for idx, r in enumerate(self._project.rooms):
            if r.id == self._room_id:
                self._removed_room = r
                self._removed_index = idx
                self._project.rooms.pop(idx)
                break
        self._project.teleports = [
            tp
            for tp in self._project.teleports
            if tp.a.room_id != self._room_id and tp.b.room_id != self._room_id
        ]
        if self._project.start and self._project.start.room_id == self._room_id:
            self._project.start = None
        if self._project.end and self._project.end.room_id == self._room_id:
            self._project.end = None

    def undo(self) -> None:
        if self._removed_room is not None and self._removed_room not in self._project.rooms:
            idx = max(0, min(self._removed_index, len(self._project.rooms)))
            self._project.rooms.insert(idx, self._removed_room)
        self._project.teleports = list(self._old_teleports)
        self._project.start = copy.deepcopy(self._old_start)
        self._project.end = copy.deepcopy(self._old_end)


class MoveRoomsCommand(Command):
    def __init__(self, project: Project, room_ids: set[int], dx: int, dy: int) -> None:
        self.description = "Move room(s)"
        self._project = project
        self._room_ids = set(room_ids)
        self._dx = int(dx)
        self._dy = int(dy)

    def execute(self) -> None:
        for room in self._project.rooms:
            if room.id in self._room_ids:
                room.pos = (room.pos[0] + self._dx, room.pos[1] + self._dy)

    def undo(self) -> None:
        for room in self._project.rooms:
            if room.id in self._room_ids:
                room.pos = (room.pos[0] - self._dx, room.pos[1] - self._dy)


class UpdateRoomMetaCommand(Command):
    def __init__(self, project: Project, room: Room, new_id: int, new_name: str) -> None:
        self.description = f"Update room '{room.name}'"
        self._project = project
        self._room = room
        self._old_id = room.id
        self._old_name = room.name
        self._new_id = int(new_id)
        self._new_name = new_name

    def _apply_id(self, from_id: int, to_id: int) -> None:
        self._room.id = to_id
        if from_id != to_id:
            for tp in self._project.teleports:
                if tp.a.room_id == from_id:
                    tp.a.room_id = to_id
                if tp.b.room_id == from_id:
                    tp.b.room_id = to_id
            if self._project.start and self._project.start.room_id == from_id:
                self._project.start.room_id = to_id
            if self._project.end and self._project.end.room_id == from_id:
                self._project.end.room_id = to_id

    def execute(self) -> None:
        self._room.name = self._new_name
        self._apply_id(self._old_id, self._new_id)

    def undo(self) -> None:
        self._room.name = self._old_name
        self._apply_id(self._new_id, self._old_id)


class SetRoomRowGroupsCommand(Command):
    def __init__(self, room: Room, new_row_groups: list[RowAssignment | str]) -> None:
        self.description = f"Update row groups/palettes for '{room.name}'"
        self._room = room
        self._old_row_groups = list(room.row_groups)
        self._new_row_groups = [RowAssignment.coerce(item) for item in new_row_groups]

    def execute(self) -> None:
        self._room.row_groups = list(self._new_row_groups)

    def undo(self) -> None:
        self._room.row_groups = list(self._old_row_groups)


# ---------------------------------------------------------------------------
# Room instance commands
# ---------------------------------------------------------------------------


class AddInstancesCommand(Command):
    def __init__(
        self,
        room: Room,
        instances: list[ObjectInstance],
        description: str = "Place object(s)",
    ) -> None:
        self.description = description
        self._room = room
        self._instances = [copy.deepcopy(i) for i in instances]

    def execute(self) -> None:
        self._room.instances.extend(copy.deepcopy(i) for i in self._instances)

    def undo(self) -> None:
        count = len(self._instances)
        if count > 0:
            del self._room.instances[-count:]


class RemoveInstancesCommand(Command):
    def __init__(
        self,
        room: Room,
        indices: list[int],
        description: str = "Remove object(s)",
    ) -> None:
        self.description = description
        self._room = room
        self._old_instances = [copy.deepcopy(i) for i in room.instances]
        remove_set = set(indices)
        self._new_instances = [
            copy.deepcopy(inst)
            for idx, inst in enumerate(room.instances)
            if idx not in remove_set
        ]

    def execute(self) -> None:
        self._room.instances = [copy.deepcopy(i) for i in self._new_instances]

    def undo(self) -> None:
        self._room.instances = [copy.deepcopy(i) for i in self._old_instances]


class ReplaceRoomInstancesCommand(Command):
    def __init__(
        self,
        room: Room,
        new_instances: list[ObjectInstance],
        description: str = "Edit room layout",
    ) -> None:
        self.description = description
        self._room = room
        self._old_instances = [copy.deepcopy(i) for i in room.instances]
        self._new_instances = [copy.deepcopy(i) for i in new_instances]

    def execute(self) -> None:
        self._room.instances = [copy.deepcopy(i) for i in self._new_instances]

    def undo(self) -> None:
        self._room.instances = [copy.deepcopy(i) for i in self._old_instances]


class SetInstancesAmountCommand(Command):
    """Undoable update of per-instance `amount` for one or more pickable instances."""

    def __init__(
        self,
        project: Project,
        room: Room,
        indices: Sequence[int],
        new_amount: int,
    ) -> None:
        amt = int(new_amount)
        if not (0 <= amt <= MAX_INSTANCE_AMOUNT):
            raise ValueError(
                f"Instance amount ({amt}) must be in 0..{MAX_INSTANCE_AMOUNT}."
            )
        self._room = room
        self._new_amount = amt
        valid_indices = sorted({int(i) for i in indices if 0 <= int(i) < len(room.instances)})
        self._old_amounts: list[tuple[int, int]] = []
        for idx in valid_indices:
            inst = room.instances[idx]
            obj = project.get_object(inst.object_id)
            if amt > 0 and (obj is None or not obj.pickable):
                name = obj.name if obj is not None else f"ID {inst.object_id}"
                raise ValueError(f"Non-pickable object '{name}' cannot have amount {amt}.")
            self._old_amounts.append((idx, inst.amount))
        self.description = f"Set instance amount to {amt}"
        self.has_change = any(old != amt for _, old in self._old_amounts)

    def execute(self) -> None:
        for idx, _old in self._old_amounts:
            self._room.instances[idx].amount = self._new_amount

    def undo(self) -> None:
        for idx, old in self._old_amounts:
            self._room.instances[idx].amount = old


ZOrderAction = Literal["bring_to_front", "send_to_back", "move_up", "move_down"]


class ReorderNonBlockableCommand(Command):
    """Reorder selected non-blockable instances within the non-blockable z-order."""

    def __init__(
        self,
        project: Project,
        room: Room,
        indices: set[int],
        action: ZOrderAction,
    ) -> None:
        self.description = f"Z-order: {action.replace('_', ' ')}"
        self._room = room
        self._old_instances = [copy.deepcopy(i) for i in room.instances]

        objects_by_id = {o.id: o for o in project.objects}
        nb_slots = [
            idx
            for idx, inst in enumerate(room.instances)
            if (obj := objects_by_id.get(inst.object_id)) is not None and obj.non_blockable
        ]
        selected_nb_slots = [idx for idx in nb_slots if idx in indices]

        if not selected_nb_slots or len(nb_slots) <= 1:
            self._new_instances = [copy.deepcopy(i) for i in room.instances]
            self.result_indices: set[int] = set(indices)
            self.has_change = False
            return

        selected_positions = [nb_slots.index(idx) for idx in selected_nb_slots]
        nb_items = [copy.deepcopy(room.instances[idx]) for idx in nb_slots]
        tagged = [(pos, pos in selected_positions, item) for pos, item in enumerate(nb_items)]

        if action == "bring_to_front":
            reordered = [t for t in tagged if not t[1]] + [t for t in tagged if t[1]]
        elif action == "send_to_back":
            reordered = [t for t in tagged if t[1]] + [t for t in tagged if not t[1]]
        elif action == "move_up":
            reordered = list(tagged)
            for pos in range(len(reordered) - 2, -1, -1):
                if reordered[pos][1] and not reordered[pos + 1][1]:
                    reordered[pos], reordered[pos + 1] = reordered[pos + 1], reordered[pos]
        elif action == "move_down":
            reordered = list(tagged)
            for pos in range(1, len(reordered)):
                if reordered[pos][1] and not reordered[pos - 1][1]:
                    reordered[pos - 1], reordered[pos] = reordered[pos], reordered[pos - 1]
        else:
            raise ValueError(f"Unknown z-order action: {action!r}")

        new_list = [copy.deepcopy(i) for i in room.instances]
        new_selected_indices: set[int] = set()
        for slot_pos, (_orig_pos, is_sel, item) in zip(nb_slots, reordered):
            new_list[slot_pos] = item
            if is_sel:
                new_selected_indices.add(slot_pos)

        # Preserve any non-nb selected indices unchanged
        for idx in indices:
            if idx not in nb_slots and 0 <= idx < len(new_list):
                new_selected_indices.add(idx)

        self._new_instances = new_list
        self.result_indices = new_selected_indices
        self.has_change = [t[0] for t in reordered] != list(range(len(nb_items)))

    def execute(self) -> None:
        self._room.instances = [copy.deepcopy(i) for i in self._new_instances]

    def undo(self) -> None:
        self._room.instances = [copy.deepcopy(i) for i in self._old_instances]


class BringToFrontCommand(ReorderNonBlockableCommand):
    def __init__(self, project: Project, room: Room, indices: set[int]) -> None:
        super().__init__(project, room, indices, "bring_to_front")


class SendToBackCommand(ReorderNonBlockableCommand):
    def __init__(self, project: Project, room: Room, indices: set[int]) -> None:
        super().__init__(project, room, indices, "send_to_back")


class MoveInstanceUpCommand(ReorderNonBlockableCommand):
    def __init__(self, project: Project, room: Room, indices: set[int]) -> None:
        super().__init__(project, room, indices, "move_up")


class MoveInstanceDownCommand(ReorderNonBlockableCommand):
    def __init__(self, project: Project, room: Room, indices: set[int]) -> None:
        super().__init__(project, room, indices, "move_down")


# ---------------------------------------------------------------------------
# Object Group commands
# ---------------------------------------------------------------------------


class AddGroupCommand(Command):
    def __init__(self, project: Project, group: ObjectGroup) -> None:
        self.description = f"Add group '{group.name}'"
        self._project = project
        self._group = group

    def execute(self) -> None:
        self._project.object_groups.append(self._group)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        if self._group in self._project.object_groups:
            self._project.object_groups.remove(self._group)
        self._project.rebuild_glyph_tables()


class DeleteGroupCommand(Command):
    def __init__(
        self,
        project: Project,
        group_name: str,
        fallback_group: str = "",
        fallback_palette: str = "",
    ) -> None:
        self.description = f"Delete group '{group_name}'"
        self._project = project
        self._group_name = group_name
        self._fallback_group = fallback_group
        self._fallback_palette = fallback_palette
        self._removed_group: ObjectGroup | None = None
        self._removed_index: int = -1
        self._old_object_groups: dict[int, str] = {}
        self._old_object_names: dict[int, str] = {}
        self._old_room_rows: dict[int, list[RowAssignment]] = {}

    def execute(self) -> None:
        for idx, g in enumerate(self._project.object_groups):
            if g.name == self._group_name:
                self._removed_group = g
                self._removed_index = idx
                self._project.object_groups.pop(idx)
                break
        fb_pal = self._fallback_palette
        if not fb_pal and self._fallback_group:
            fb_grp = self._project.get_group(self._fallback_group)
            if fb_grp is not None:
                fb_pal = fb_grp.default_palette_name
        fallback_entry = RowAssignment(self._fallback_group, fb_pal)

        self._old_object_groups = {}
        self._old_object_names = {}
        fb_names = (
            {o.name for o in self._project.objects if o.group == self._fallback_group}
            if self._fallback_group
            else set()
        )
        for obj in self._project.objects:
            if obj.group == self._group_name:
                self._old_object_groups[obj.id] = obj.group
                obj.group = self._fallback_group
                if self._fallback_group:
                    if obj.name in fb_names:
                        self._old_object_names[obj.id] = obj.name
                        suffix = 2
                        while f"{obj.name}_{suffix}" in fb_names:
                            suffix += 1
                        obj.name = f"{obj.name}_{suffix}"
                    fb_names.add(obj.name)
        self._old_room_rows = {}
        for room in self._project.rooms:
            if any(ra.group == self._group_name for ra in room.row_groups):
                self._old_room_rows[room.id] = list(room.row_groups)
                room.row_groups = [
                    fallback_entry if ra.group == self._group_name else ra
                    for ra in room.row_groups
                ]
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        if self._removed_group is not None and self._removed_group not in self._project.object_groups:
            idx = max(0, min(self._removed_index, len(self._project.object_groups)))
            self._project.object_groups.insert(idx, self._removed_group)
        for obj in self._project.objects:
            if obj.id in self._old_object_groups:
                obj.group = self._old_object_groups[obj.id]
            if obj.id in self._old_object_names:
                obj.name = self._old_object_names[obj.id]
        for room in self._project.rooms:
            if room.id in self._old_room_rows:
                room.row_groups = list(self._old_room_rows[room.id])
        self._project.rebuild_glyph_tables()


class UpdateGroupCommand(Command):
    def __init__(
        self,
        project: Project,
        group: ObjectGroup,
        *,
        name: str | None = None,
        image_path: str | None = None,
        image: IndexedImage | None = None,
        update_image: bool = False,
        image_status: ImageStatus | None = None,
        image_error: str | None = None,
        pixel_mapping: tuple[int, int, int, int] | None = None,
        palettes: list[NamedPalette] | None = None,
    ) -> None:
        self.description = f"Update group '{group.name}'"
        self._project = project
        self._group = group
        self._old_name = group.name
        self._new_name = name if name is not None else group.name
        self._old_image_path = group.image_path
        self._new_image_path = image_path if image_path is not None else group.image_path
        self._old_image = group.image
        self._new_image = image if update_image else group.image
        self._old_image_status: ImageStatus = group.image_status
        if update_image:
            if image is not None:
                self._new_image_status: ImageStatus = "ok"
            elif image_status is not None:
                self._new_image_status = image_status
            else:
                self._new_image_status = "none"
        else:
            self._new_image_status = (
                image_status if image_status is not None else group.image_status
            )
        self._old_image_error = group.image_error
        self._new_image_error = (
            ""
            if (update_image and image is not None)
            else (image_error if image_error is not None else group.image_error)
        )
        self._old_pixel_mapping = tuple(group.pixel_mapping)
        self._new_pixel_mapping = (
            tuple(pixel_mapping) if pixel_mapping is not None else tuple(group.pixel_mapping)
        )
        self._old_palettes = [p.copy() for p in group.palettes]
        self._new_palettes = (
            [p.copy() for p in palettes]
            if palettes is not None
            else [p.copy() for p in group.palettes]
        )

    def _rename_references(self, from_name: str, to_name: str) -> None:
        if from_name == to_name:
            return
        for obj in self._project.objects:
            if obj.group == from_name:
                obj.group = to_name
        for room in self._project.rooms:
            room.row_groups = [
                RowAssignment(to_name, ra.palette) if ra.group == from_name else ra
                for ra in room.row_groups
            ]

    def execute(self) -> None:
        self._group.name = self._new_name
        self._group.image_path = self._new_image_path
        self._group.image = self._new_image
        self._group.image_status = self._new_image_status
        self._group.image_error = self._new_image_error
        self._group.pixel_mapping = self._new_pixel_mapping  # type: ignore[assignment]
        self._group.palettes = [p.copy() for p in self._new_palettes]
        self._rename_references(self._old_name, self._new_name)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        self._group.name = self._old_name
        self._group.image_path = self._old_image_path
        self._group.image = self._old_image
        self._group.image_status = self._old_image_status
        self._group.image_error = self._old_image_error
        self._group.pixel_mapping = self._old_pixel_mapping  # type: ignore[assignment]
        self._group.palettes = [p.copy() for p in self._old_palettes]
        self._rename_references(self._new_name, self._old_name)
        self._project.rebuild_glyph_tables()


class AddGroupPaletteCommand(Command):
    def __init__(
        self,
        group: ObjectGroup,
        named_palette: NamedPalette,
        description: str | None = None,
    ) -> None:
        self.description = description or f"Add palette '{named_palette.name}' to '{group.name}'"
        self._group = group
        self._palette = named_palette.copy()

    def execute(self) -> None:
        self._group.palettes.append(self._palette.copy())

    def undo(self) -> None:
        for idx in range(len(self._group.palettes) - 1, -1, -1):
            if self._group.palettes[idx].name == self._palette.name:
                self._group.palettes.pop(idx)
                break


class RenameGroupPaletteCommand(Command):
    def __init__(
        self,
        project: Project,
        group: ObjectGroup,
        old_name: str,
        new_name: str,
    ) -> None:
        self.description = f"Rename palette '{old_name}' -> '{new_name}'"
        self._project = project
        self._group = group
        self._old_name = old_name
        self._new_name = new_name

    def _apply_rename(self, from_name: str, to_name: str) -> None:
        for pal in self._group.palettes:
            if pal.name == from_name:
                pal.name = to_name
                break
        for room in self._project.rooms:
            room.row_groups = [
                RowAssignment(ra.group, to_name)
                if ra.group == self._group.name and ra.palette == from_name
                else ra
                for ra in room.row_groups
            ]

    def execute(self) -> None:
        cleaned = self._new_name.strip()
        if not cleaned:
            raise ValueError("Palette name cannot be empty.")
        if cleaned != self._old_name and self._group.get_named_palette(cleaned) is not None:
            raise ValueError(f"Duplicate palette name '{cleaned}' in group '{self._group.name}'.")
        self._new_name = cleaned
        self._apply_rename(self._old_name, self._new_name)

    def undo(self) -> None:
        self._apply_rename(self._new_name, self._old_name)


class DeleteGroupPaletteCommand(Command):
    def __init__(
        self,
        project: Project,
        group: ObjectGroup,
        palette_name: str,
    ) -> None:
        self.description = f"Delete palette '{palette_name}' from '{group.name}'"
        self._project = project
        self._group = group
        self._palette_name = palette_name
        self._removed_palette: NamedPalette | None = None
        self._removed_index: int = -1
        self._old_room_rows: dict[int, list[RowAssignment]] = {}

    def execute(self) -> None:
        if len(self._group.palettes) <= 1:
            raise ValueError("Cannot delete the last palette of an object group.")
        for idx, pal in enumerate(self._group.palettes):
            if pal.name == self._palette_name:
                self._removed_palette = pal.copy()
                self._removed_index = idx
                self._group.palettes.pop(idx)
                break
        if self._removed_palette is None:
            return
        fallback_pal = self._group.default_palette_name
        self._old_room_rows = {}
        for room in self._project.rooms:
            if any(
                ra.group == self._group.name and ra.palette == self._palette_name
                for ra in room.row_groups
            ):
                self._old_room_rows[room.id] = list(room.row_groups)
                room.row_groups = [
                    RowAssignment(self._group.name, fallback_pal)
                    if ra.group == self._group.name and ra.palette == self._palette_name
                    else ra
                    for ra in room.row_groups
                ]

    def undo(self) -> None:
        if self._removed_palette is not None:
            idx = max(0, min(self._removed_index, len(self._group.palettes)))
            self._group.palettes.insert(idx, self._removed_palette.copy())
        for room in self._project.rooms:
            if room.id in self._old_room_rows:
                room.row_groups = list(self._old_room_rows[room.id])


class ReorderGroupPaletteCommand(Command):
    def __init__(self, group: ObjectGroup, from_index: int, to_index: int) -> None:
        self.description = f"Reorder palettes in '{group.name}'"
        self._group = group
        self._from_index = int(from_index)
        self._to_index = int(to_index)

    def execute(self) -> None:
        if (
            0 <= self._from_index < len(self._group.palettes)
            and 0 <= self._to_index < len(self._group.palettes)
            and self._from_index != self._to_index
        ):
            item = self._group.palettes.pop(self._from_index)
            self._group.palettes.insert(self._to_index, item)

    def undo(self) -> None:
        if (
            0 <= self._from_index < len(self._group.palettes)
            and 0 <= self._to_index < len(self._group.palettes)
            and self._from_index != self._to_index
        ):
            item = self._group.palettes.pop(self._to_index)
            self._group.palettes.insert(self._from_index, item)


class UpdateGroupPaletteColorsCommand(Command):
    def __init__(
        self,
        group: ObjectGroup,
        palette_name: str,
        new_colors: Palette,
    ) -> None:
        self.description = f"Edit palette '{palette_name}' in '{group.name}'"
        self._group = group
        self._palette_name = palette_name
        np = group.get_named_palette(palette_name)
        self._old_colors = np.colors.copy() if np is not None else Palette()
        self._new_colors = new_colors.copy()

    def execute(self) -> None:
        np = self._group.get_named_palette(self._palette_name)
        if np is not None:
            np.colors = self._new_colors.copy()

    def undo(self) -> None:
        np = self._group.get_named_palette(self._palette_name)
        if np is not None:
            np.colors = self._old_colors.copy()


# ---------------------------------------------------------------------------
# Object commands
# ---------------------------------------------------------------------------


class AddObjectCommand(Command):
    def __init__(self, project: Project, obj: GameObject) -> None:
        for other in project.objects:
            if other.group == obj.group and other.name == obj.name:
                raise ValueError(
                    f"Object name '{obj.name}' already exists in group '{obj.group}'."
                )
        self.description = f"Add object '{obj.group}/{obj.name}'" if obj.group else f"Add object '{obj.name}'"
        self._project = project
        self._obj = obj

    def execute(self) -> None:
        self._project.objects.append(self._obj)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        if self._obj in self._project.objects:
            self._project.objects.remove(self._obj)
        self._project.rebuild_glyph_tables()


class DeleteObjectCommand(Command):
    def __init__(self, project: Project, obj_id: int) -> None:
        dependents = project.objects_using_as_alternative(obj_id)
        if dependents:
            names = ", ".join(
                f"#{o.id} {o.group}/{o.name}" if o.group else f"#{o.id} {o.name}"
                for o in dependents
            )
            raise ValueError(
                f"Cannot delete object #{obj_id}: it is set as the alternative for {names}."
            )
        self.description = f"Delete object {obj_id}"
        self._project = project
        self._obj_id = obj_id
        self._removed_obj: GameObject | None = None
        self._removed_index: int = -1
        self._old_room_instances: dict[int, list[ObjectInstance]] = {}
        self._old_teleports: list[Teleport] = []

    def execute(self) -> None:
        self._old_teleports = list(self._project.teleports)
        for idx, obj in enumerate(self._project.objects):
            if obj.id == self._obj_id:
                self._removed_obj = obj
                self._removed_index = idx
                self._project.objects.pop(idx)
                break
        self._old_room_instances = {}
        for room in self._project.rooms:
            if any(inst.object_id == self._obj_id for inst in room.instances):
                self._old_room_instances[room.id] = [copy.deepcopy(i) for i in room.instances]
                room.instances = [
                    inst for inst in room.instances if inst.object_id != self._obj_id
                ]
        self._project.teleports = [
            tp
            for tp in self._project.teleports
            if tp.a.object_id != self._obj_id and tp.b.object_id != self._obj_id
        ]
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        if self._removed_obj is not None and self._removed_obj not in self._project.objects:
            idx = max(0, min(self._removed_index, len(self._project.objects)))
            self._project.objects.insert(idx, self._removed_obj)
        for room in self._project.rooms:
            if room.id in self._old_room_instances:
                room.instances = [copy.deepcopy(i) for i in self._old_room_instances[room.id]]
        self._project.teleports = list(self._old_teleports)
        self._project.rebuild_glyph_tables()


class UpdateObjectCommand(Command):
    def __init__(
        self,
        project: Project,
        obj: GameObject,
        *,
        id: int | None = None,
        name: str | None = None,
        group: str | None = None,
        tags: list[str] | None = None,
        non_blockable: bool | None = None,
        pickable: bool | None = None,
        colpf3: bool | None = None,
        region: StampRegion | None = None,
        frames: list[StampRegion] | None = None,
        animation_speed: int | None = None,
        alternative: int | None | object = _UNSET,
    ) -> None:
        self.description = f"Update object '{obj.name}'"
        self._project = project
        self._obj = obj
        if frames is not None:
            new_frames = list(frames)
        elif region is not None:
            old_dur = obj.frames[0].duration if obj.frames else 0
            f0 = StampRegion(
                region.x,
                region.y,
                region.w,
                region.h,
                duration=old_dur if region.duration == 0 else region.duration,
            )
            new_frames = [f0] + list(obj.frames[1:])
        else:
            new_frames = list(obj.frames)
        new_id = obj.id if id is None else int(id)
        new_group = obj.group if group is None else group
        new_w = new_frames[0].w if new_frames else 0
        new_h = new_frames[0].h if new_frames else 0
        new_tags = list(obj.tags) if tags is None else list(tags)
        if alternative is _UNSET:
            new_alt = obj.alternative
            if new_alt is not None:
                alt_obj = project.get_object(new_alt)
                if (
                    alt_obj is None
                    or alt_obj is obj
                    or alt_obj.group != new_group
                    or (alt_obj.w, alt_obj.h) != (new_w, new_h)
                    or set(alt_obj.tags) != set(new_tags)
                ):
                    new_alt = None
        else:
            new_alt = int(alternative) if alternative is not None else None
            if new_alt is not None:
                if new_alt == new_id or new_alt == obj.id:
                    raise ValueError("Object cannot be its own alternative.")
                alt_obj = project.get_object(new_alt)
                if alt_obj is None:
                    raise ValueError(f"Unknown alternative object ID {new_alt}.")
                if alt_obj.group != new_group:
                    raise ValueError(
                        f"Alternative object '{alt_obj.name}' belongs to group '{alt_obj.group}', "
                        f"expected '{new_group}'."
                    )
                if (alt_obj.w, alt_obj.h) != (new_w, new_h):
                    raise ValueError(
                        f"Alternative object '{alt_obj.name}' size ({alt_obj.w}×{alt_obj.h}) "
                        f"does not match ({new_w}×{new_h})."
                    )
                if set(alt_obj.tags) != set(new_tags):
                    raise ValueError(
                        f"Alternative object '{alt_obj.name}' tags {alt_obj.tags} "
                        f"do not match {new_tags}."
                    )
        self._old_state = (
            obj.id,
            obj.name,
            obj.group,
            list(obj.tags),
            obj.non_blockable,
            obj.pickable,
            obj.colpf3,
            list(obj.frames),
            int(obj.animation_speed),
            obj.alternative,
        )
        self._new_state = (
            new_id,
            obj.name if name is None else name,
            new_group,
            new_tags,
            obj.non_blockable if non_blockable is None else bool(non_blockable),
            obj.pickable if pickable is None else bool(pickable),
            obj.colpf3 if colpf3 is None else bool(colpf3),
            new_frames,
            int(obj.animation_speed if animation_speed is None else animation_speed),
            new_alt,
        )
        target_name = self._new_state[1]
        target_group = self._new_state[2]
        for other in project.objects:
            if other is not obj and other.group == target_group and other.name == target_name:
                raise ValueError(
                    f"Object name '{target_name}' already exists in group '{target_group}'."
                )
        # Clear non-zero instance amounts when pickable is turned OFF (restorable on undo)
        self._cleared_amounts: list[tuple[Room, int, int]] = []
        if self._old_state[5] and not self._new_state[5]:
            old_oid = self._old_state[0]
            for room in project.rooms:
                for idx, inst in enumerate(room.instances):
                    if inst.object_id == old_oid and inst.amount > 0:
                        self._cleared_amounts.append((room, idx, inst.amount))
        # Track other objects whose `alternative` references this object if its group, size, or tags change
        old_w = obj.w
        old_h = obj.h
        old_oid = self._old_state[0]
        self._cleared_incoming_alts: list[tuple[GameObject, int]] = []
        if (
            obj.group != new_group
            or (old_w, old_h) != (new_w, new_h)
            or set(obj.tags) != set(new_tags)
        ):
            for other in project.objects:
                if other is not obj and other.alternative == old_oid:
                    self._cleared_incoming_alts.append((other, old_oid))

    def _apply(
        self,
        state: tuple[int, str, str, list[str], bool, bool, bool, list[StampRegion], int, int | None],
        prev_id: int,
    ) -> None:
        nid, nname, ngroup, ntags, nnb, npick, ncolpf3, nframes, nspeed, nalt = state
        self._obj.id = nid
        self._obj.name = nname
        self._obj.group = ngroup
        self._obj.tags = list(ntags)
        self._obj.non_blockable = nnb
        self._obj.pickable = npick
        self._obj.colpf3 = ncolpf3
        self._obj.frames = list(nframes)
        self._obj.animation_speed = nspeed
        self._obj.alternative = nalt
        if prev_id != nid:
            for room in self._project.rooms:
                for inst in room.instances:
                    if inst.object_id == prev_id:
                        inst.object_id = nid
            for other in self._project.objects:
                if other is not self._obj and other.alternative == prev_id:
                    other.alternative = nid
            for tp in self._project.teleports:
                if tp.a.object_id == prev_id:
                    tp.a.object_id = nid
                if tp.b.object_id == prev_id:
                    tp.b.object_id = nid
        self._project.rebuild_glyph_tables()

    def execute(self) -> None:
        for room, idx, _amt in self._cleared_amounts:
            if idx < len(room.instances):
                room.instances[idx].amount = 0
        for other, _alt_id in self._cleared_incoming_alts:
            other.alternative = None
        self._apply(self._new_state, self._old_state[0])

    def undo(self) -> None:
        self._apply(self._old_state, self._new_state[0])
        for other, alt_id in self._cleared_incoming_alts:
            other.alternative = alt_id
        for room, idx, amt in self._cleared_amounts:
            if idx < len(room.instances):
                room.instances[idx].amount = amt


class AddObjectFrameCommand(Command):
    """Append a new animation frame to a GameObject."""

    def __init__(self, project: Project, obj: GameObject, region: StampRegion) -> None:
        self.description = f"Add frame to '{obj.name}'"
        self._project = project
        self._obj = obj
        self._old_frames = list(obj.frames)
        if len(obj.frames) >= MAX_OBJECT_FRAMES:
            raise ValueError(f"Object '{obj.name}' already has the maximum {MAX_OBJECT_FRAMES} frames.")
        if obj.frames and (region.w, region.h) != (obj.w, obj.h):
            raise ValueError(
                f"Frame size {region.w}x{region.h} does not match object size {obj.w}x{obj.h}."
            )
        new_frame = StampRegion(region.x, region.y, region.w, region.h, duration=0)
        self._new_frames = list(obj.frames) + [new_frame]

    def execute(self) -> None:
        self._obj.frames = list(self._new_frames)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        self._obj.frames = list(self._old_frames)
        self._project.rebuild_glyph_tables()


class RemoveObjectFrameCommand(Command):
    """Remove a frame from a GameObject (keeping at least 1 frame; removing 0 promotes 1)."""

    def __init__(self, project: Project, obj: GameObject, frame_index: int) -> None:
        self.description = f"Remove frame {frame_index} from '{obj.name}'"
        self._project = project
        self._obj = obj
        if len(obj.frames) <= 1:
            raise ValueError("Cannot remove the last remaining frame of an object.")
        if not (0 <= frame_index < len(obj.frames)):
            raise ValueError(f"Frame index out of range: {frame_index}.")
        self._old_frames = list(obj.frames)
        self._new_frames = [
            f for idx, f in enumerate(obj.frames) if idx != frame_index
        ]
        self._old_groups = list(obj.groups)
        self._new_groups = adjust_groups_on_remove(obj.groups, frame_index)

    def execute(self) -> None:
        self._obj.frames = list(self._new_frames)
        self._obj.groups = list(self._new_groups)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        self._obj.frames = list(self._old_frames)
        self._obj.groups = list(self._old_groups)
        self._project.rebuild_glyph_tables()


class ReorderObjectFrameCommand(Command):
    """Move a frame from `from_index` to `to_index` on a GameObject."""

    def __init__(
        self,
        project: Project,
        obj: GameObject,
        from_index: int,
        to_index: int,
    ) -> None:
        self.description = f"Reorder frames of '{obj.name}'"
        self._project = project
        self._obj = obj
        if not (0 <= from_index < len(obj.frames) and 0 <= to_index < len(obj.frames)):
            raise ValueError(f"Frame index out of range ({from_index} -> {to_index}).")
        self._old_frames = list(obj.frames)
        reordered = list(obj.frames)
        item = reordered.pop(from_index)
        reordered.insert(to_index, item)
        self._new_frames = reordered
        self._old_groups = list(obj.groups)
        self._new_groups = adjust_groups_on_reorder(obj.groups, from_index, to_index)

    def execute(self) -> None:
        self._obj.frames = list(self._new_frames)
        self._obj.groups = list(self._new_groups)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        self._obj.frames = list(self._old_frames)
        self._obj.groups = list(self._old_groups)
        self._project.rebuild_glyph_tables()


class ReplaceObjectFrameCommand(Command):
    """Replace the region of frame `frame_index` on a GameObject."""

    def __init__(
        self,
        project: Project,
        obj: GameObject,
        frame_index: int,
        new_region: StampRegion,
    ) -> None:
        self.description = f"Replace frame {frame_index} of '{obj.name}'"
        self._project = project
        self._obj = obj
        if not (0 <= frame_index < len(obj.frames)):
            raise ValueError(f"Frame index out of range: {frame_index}.")
        if (new_region.w, new_region.h) != (obj.w, obj.h):
            raise ValueError(
                f"Frame size {new_region.w}x{new_region.h} does not match object size {obj.w}x{obj.h}."
            )
        self._old_frames = list(obj.frames)
        updated = list(obj.frames)
        old_dur = obj.frames[frame_index].duration
        updated[frame_index] = StampRegion(
            new_region.x, new_region.y, new_region.w, new_region.h, duration=old_dur
        )
        self._new_frames = updated

    def execute(self) -> None:
        self._obj.frames = list(self._new_frames)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        self._obj.frames = list(self._old_frames)
        self._project.rebuild_glyph_tables()


class SetObjectFrameDurationCommand(Command):
    """Set the per-frame PAL duration (0..255 ticks) on one frame of a GameObject."""

    def __init__(
        self,
        project: Project,
        obj: GameObject,
        frame_index: int,
        duration: int,
    ) -> None:
        if not (0 <= frame_index < len(obj.frames)):
            raise ValueError(f"Frame index out of range: {frame_index}.")
        if isinstance(duration, bool) or not isinstance(duration, int):
            raise ValueError(
                f"Frame duration must be an integer 0..{MAX_FRAME_DURATION}; got {duration!r}."
            )
        dur_int = int(duration)
        if not (0 <= dur_int <= MAX_FRAME_DURATION):
            raise ValueError(f"Frame duration {dur_int} out of range 0..{MAX_FRAME_DURATION}.")
        self.description = f"Set frame {frame_index} duration of '{obj.name}'"
        self._project = project
        self._obj = obj
        self._old_frames = list(obj.frames)
        updated = list(obj.frames)
        f = updated[frame_index]
        updated[frame_index] = StampRegion(f.x, f.y, f.w, f.h, duration=dur_int)
        self._new_frames = updated

    def execute(self) -> None:
        self._obj.frames = list(self._new_frames)

    def undo(self) -> None:
        self._obj.frames = list(self._old_frames)


class AddFrameGroupCommand(Command):
    """Add a flat contiguous frame group `[first..last]` with `repeat` (1..255)."""

    def __init__(
        self,
        project: Project,
        obj: GameObject,
        first: int,
        last: int,
        repeat: int = 1,
    ) -> None:
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (first, last, repeat)):
            raise ValueError("Frame group bounds and repeat must be integers.")
        if first < 0 or last >= len(obj.frames) or last - first + 1 < 2:
            raise ValueError(
                f"Invalid frame group range ({first}..{last}) for {len(obj.frames)} frame(s)."
            )
        if not (1 <= repeat <= MAX_GROUP_REPEAT):
            raise ValueError(f"Group repeat {repeat} out of range 1..{MAX_GROUP_REPEAT}.")
        for existing in obj.groups:
            if not (last < existing.first or first > existing.last):
                raise ValueError(
                    f"Frame group ({first}..{last}) overlaps existing group ({existing.first}..{existing.last})."
                )
        self.description = f"Group frames {first}..{last} of '{obj.name}'"
        self._project = project
        self._obj = obj
        self._old_groups = list(obj.groups)
        self._new_groups = sorted(
            list(obj.groups) + [FrameGroup(first, last, repeat)],
            key=lambda gr: (gr.first, gr.last),
        )

    def execute(self) -> None:
        self._obj.groups = list(self._new_groups)

    def undo(self) -> None:
        self._obj.groups = list(self._old_groups)


class RemoveFrameGroupCommand(Command):
    """Remove frame group at `group_index` without modifying frames."""

    def __init__(self, project: Project, obj: GameObject, group_index: int) -> None:
        if not (0 <= group_index < len(obj.groups)):
            raise ValueError(f"Frame group index out of range: {group_index}.")
        self.description = f"Ungroup frames of '{obj.name}'"
        self._project = project
        self._obj = obj
        self._old_groups = list(obj.groups)
        self._new_groups = [g for idx, g in enumerate(obj.groups) if idx != group_index]

    def execute(self) -> None:
        self._obj.groups = list(self._new_groups)

    def undo(self) -> None:
        self._obj.groups = list(self._old_groups)


class SetFrameGroupRepeatCommand(Command):
    """Update loop repeat (1..255) on frame group `group_index`."""

    def __init__(
        self, project: Project, obj: GameObject, group_index: int, repeat: int
    ) -> None:
        if not (0 <= group_index < len(obj.groups)):
            raise ValueError(f"Frame group index out of range: {group_index}.")
        if isinstance(repeat, bool) or not isinstance(repeat, int):
            raise ValueError(f"Group repeat must be integer 1..{MAX_GROUP_REPEAT}; got {repeat!r}.")
        if not (1 <= repeat <= MAX_GROUP_REPEAT):
            raise ValueError(f"Group repeat {repeat} out of range 1..{MAX_GROUP_REPEAT}.")
        self.description = f"Set group repeat on '{obj.name}'"
        self._project = project
        self._obj = obj
        self._old_groups = list(obj.groups)
        updated = list(obj.groups)
        g = updated[group_index]
        updated[group_index] = FrameGroup(g.first, g.last, int(repeat))
        self._new_groups = updated

    def execute(self) -> None:
        self._obj.groups = list(self._new_groups)

    def undo(self) -> None:
        self._obj.groups = list(self._old_groups)


class MoveFrameGroupCommand(Command):
    """Move an entire contiguous frame group `group_index` left (-1) or right (+1) as a unit."""

    def __init__(
        self, project: Project, obj: GameObject, group_index: int, direction: int
    ) -> None:
        if not (0 <= group_index < len(obj.groups)):
            raise ValueError(f"Frame group index out of range: {group_index}.")
        if direction not in (-1, 1):
            raise ValueError(f"Group move direction must be -1 or +1; got {direction!r}.")
        g = obj.groups[group_index]
        if direction == -1 and g.first <= 0:
            raise ValueError("Cannot move frame group before index 0.")
        if direction == 1 and g.last >= len(obj.frames) - 1:
            raise ValueError("Cannot move frame group past last frame.")

        self.description = f"Move frame group of '{obj.name}'"
        self._project = project
        self._obj = obj
        self._old_frames = list(obj.frames)
        self._old_groups = list(obj.groups)

        new_frames = list(obj.frames)
        new_groups = list(obj.groups)

        if direction == -1:
            adj = obj.group_ending_at(g.first - 1)
            if adj is not None:
                adj_idx = obj.groups.index(adj)
                span_a = new_frames[adj.first : adj.last + 1]
                span_b = new_frames[g.first : g.last + 1]
                new_frames[adj.first : g.last + 1] = span_b + span_a
                new_g = FrameGroup(adj.first, adj.first + g.frame_count - 1, g.repeat)
                new_adj = FrameGroup(new_g.last + 1, g.last, adj.repeat)
                new_groups[group_index] = new_g
                new_groups[adj_idx] = new_adj
                self.result_range = (new_g.first, new_g.last)
            else:
                u = g.first - 1
                span = new_frames[g.first : g.last + 1]
                new_frames[u : g.last + 1] = span + [new_frames[u]]
                new_g = FrameGroup(g.first - 1, g.last - 1, g.repeat)
                new_groups[group_index] = new_g
                self.result_range = (new_g.first, new_g.last)
        else:
            adj = obj.group_starting_at(g.last + 1)
            if adj is not None:
                adj_idx = obj.groups.index(adj)
                span_a = new_frames[g.first : g.last + 1]
                span_b = new_frames[adj.first : adj.last + 1]
                new_frames[g.first : adj.last + 1] = span_b + span_a
                new_adj = FrameGroup(g.first, g.first + adj.frame_count - 1, adj.repeat)
                new_g = FrameGroup(new_adj.last + 1, adj.last, g.repeat)
                new_groups[group_index] = new_g
                new_groups[adj_idx] = new_adj
                self.result_range = (new_g.first, new_g.last)
            else:
                u = g.last + 1
                span = new_frames[g.first : g.last + 1]
                new_frames[g.first : u + 1] = [new_frames[u]] + span
                new_g = FrameGroup(g.first + 1, g.last + 1, g.repeat)
                new_groups[group_index] = new_g
                self.result_range = (new_g.first, new_g.last)

        self._new_frames = new_frames
        self._new_groups = sorted(new_groups, key=lambda gr: (gr.first, gr.last))

    def execute(self) -> None:
        self._obj.frames = list(self._new_frames)
        self._obj.groups = list(self._new_groups)
        self._project.rebuild_glyph_tables()

    def undo(self) -> None:
        self._obj.frames = list(self._old_frames)
        self._obj.groups = list(self._old_groups)
        self._project.rebuild_glyph_tables()


# ---------------------------------------------------------------------------
# Tag commands
# ---------------------------------------------------------------------------


class AddTagCommand(Command):
    def __init__(self, project: Project, tag: str) -> None:
        self.description = f"Add tag '{tag}'"
        self._project = project
        self._tag = tag

    def execute(self) -> None:
        if self._tag not in self._project.tags:
            self._project.tags.append(self._tag)

    def undo(self) -> None:
        if self._tag in self._project.tags:
            self._project.tags.remove(self._tag)


class RenameTagCommand(Command):
    def __init__(self, project: Project, old_tag: str, new_tag: str) -> None:
        self.description = f"Rename tag '{old_tag}' -> '{new_tag}'"
        self._project = project
        self._old_tag = old_tag
        self._new_tag = new_tag
        self._old_tags = list(project.tags)
        self._old_obj_tags: dict[int, list[str]] = {}

    def execute(self) -> None:
        self._old_tags = list(self._project.tags)
        self._old_obj_tags = {o.id: list(o.tags) for o in self._project.objects}
        self._project.tags = [
            self._new_tag if t == self._old_tag else t for t in self._project.tags
        ]
        # Deduplicate while preserving order
        dedup: list[str] = []
        for t in self._project.tags:
            if t not in dedup:
                dedup.append(t)
        self._project.tags = dedup
        for obj in self._project.objects:
            if self._old_tag in obj.tags:
                updated = [self._new_tag if t == self._old_tag else t for t in obj.tags]
                obj.tags = list(dict.fromkeys(updated))

    def undo(self) -> None:
        self._project.tags = list(self._old_tags)
        for obj in self._project.objects:
            if obj.id in self._old_obj_tags:
                obj.tags = list(self._old_obj_tags[obj.id])


class DeleteTagCommand(Command):
    def __init__(self, project: Project, tag: str) -> None:
        self.description = f"Delete tag '{tag}'"
        self._project = project
        self._tag = tag
        self._old_tags: list[str] = []
        self._old_obj_tags: dict[int, list[str]] = {}

    def execute(self) -> None:
        self._old_tags = list(self._project.tags)
        self._old_obj_tags = {o.id: list(o.tags) for o in self._project.objects}
        self._project.tags = [t for t in self._project.tags if t != self._tag]
        for obj in self._project.objects:
            if self._tag in obj.tags:
                obj.tags = [t for t in obj.tags if t != self._tag]

    def undo(self) -> None:
        self._project.tags = list(self._old_tags)
        for obj in self._project.objects:
            if obj.id in self._old_obj_tags:
                obj.tags = list(self._old_obj_tags[obj.id])


# ---------------------------------------------------------------------------
# Teleport, Start, Settings commands
# ---------------------------------------------------------------------------


class AddTeleportCommand(Command):
    def __init__(self, project: Project, teleport: Teleport) -> None:
        self.description = "Add teleport"
        self._project = project
        self._teleport = teleport

    def execute(self) -> None:
        self._project.teleports.append(self._teleport)

    def undo(self) -> None:
        if self._teleport in self._project.teleports:
            self._project.teleports.remove(self._teleport)


class UpdateTeleportCommand(Command):
    def __init__(
        self,
        teleport: Teleport,
        new_a: TeleportEndpoint,
        new_b: TeleportEndpoint,
    ) -> None:
        self.description = "Edit teleport"
        self._teleport = teleport
        self._old_a = copy.deepcopy(teleport.a)
        self._old_b = copy.deepcopy(teleport.b)
        self._new_a = copy.deepcopy(new_a)
        self._new_b = copy.deepcopy(new_b)

    def execute(self) -> None:
        self._teleport.a = copy.deepcopy(self._new_a)
        self._teleport.b = copy.deepcopy(self._new_b)

    def undo(self) -> None:
        self._teleport.a = copy.deepcopy(self._old_a)
        self._teleport.b = copy.deepcopy(self._old_b)


class DeleteTeleportCommand(Command):
    def __init__(self, project: Project, index: int) -> None:
        self.description = "Delete teleport"
        self._project = project
        self._index = index
        self._removed: Teleport | None = None

    def execute(self) -> None:
        if 0 <= self._index < len(self._project.teleports):
            self._removed = self._project.teleports.pop(self._index)

    def undo(self) -> None:
        if self._removed is not None:
            idx = max(0, min(self._index, len(self._project.teleports)))
            self._project.teleports.insert(idx, self._removed)


class SetStartPositionCommand(Command):
    def __init__(self, project: Project, new_start: StartPosition | None) -> None:
        self.description = "Set start position"
        self._project = project
        self._old_start = copy.deepcopy(project.start)
        self._new_start = copy.deepcopy(new_start)

    def execute(self) -> None:
        self._project.start = copy.deepcopy(self._new_start)

    def undo(self) -> None:
        self._project.start = copy.deepcopy(self._old_start)


class SetEndPositionCommand(Command):
    def __init__(self, project: Project, new_end: EndPosition | None) -> None:
        self.description = "Set end position"
        self._project = project
        self._old_end = copy.deepcopy(project.end)
        self._new_end = copy.deepcopy(new_end)

    def execute(self) -> None:
        self._project.end = copy.deepcopy(self._new_end)

    def undo(self) -> None:
        self._project.end = copy.deepcopy(self._old_end)


class UpdateDefaultPaletteCommand(Command):
    def __init__(self, project: Project, new_palette: Palette) -> None:
        self.description = "Update default palette"
        self._project = project
        self._old_palette = project.settings.default_palette.copy()
        self._new_palette = new_palette.copy()

    def execute(self) -> None:
        self._project.settings.default_palette = self._new_palette.copy()

    def undo(self) -> None:
        self._project.settings.default_palette = self._old_palette.copy()


# ---------------------------------------------------------------------------
# Strategy, Enemy Sprites, Enemy Area & Enemy Placement commands
# ---------------------------------------------------------------------------


class AddStrategyCommand(Command):
    """Add a movement strategy to the global project list."""

    def __init__(self, project: Project, strategy: str) -> None:
        strat = str(strategy).strip()
        if not is_valid_strategy_name(strat):
            raise ValueError(f"Invalid strategy name {strategy!r}.")
        conflict = project.find_strategy_conflict(strat)
        if conflict is not None:
            raise ValueError(f"Strategy '{strat}' conflicts with existing strategy '{conflict}'.")
        self.description = f"Add strategy '{strat}'"
        self._project = project
        self._strategy = strat

    def execute(self) -> None:
        if self._strategy not in self._project.strategies:
            self._project.strategies.append(self._strategy)

    def undo(self) -> None:
        if self._strategy in self._project.strategies:
            self._project.strategies.remove(self._strategy)


class RenameStrategyCommand(Command):
    """Rename a global movement strategy and update all enemy references."""

    def __init__(self, project: Project, old_name: str, new_name: str) -> None:
        new_clean = str(new_name).strip()
        if not is_valid_strategy_name(new_clean):
            raise ValueError(f"Invalid strategy name {new_name!r}.")
        conflict = project.find_strategy_conflict(new_clean, exclude=old_name)
        if conflict is not None:
            raise ValueError(f"Strategy '{new_clean}' conflicts with existing strategy '{conflict}'.")
        self.description = f"Rename strategy '{old_name}' -> '{new_clean}'"
        self._project = project
        self._old_name = old_name
        self._new_name = new_clean
        self._old_strategies = list(project.strategies)
        self._old_enemy_strategies: list[tuple[int, int, int, str]] = []

    def execute(self) -> None:
        self._old_strategies = list(self._project.strategies)
        self._old_enemy_strategies = []
        self._project.strategies = [
            self._new_name if s == self._old_name else s for s in self._project.strategies
        ]
        for r_idx, room in enumerate(self._project.rooms):
            for a_idx, area in enumerate(room.enemy_areas):
                for e_idx, enemy in enumerate(area.enemies):
                    if enemy.strategy == self._old_name:
                        self._old_enemy_strategies.append((r_idx, a_idx, e_idx, enemy.strategy))
                        enemy.strategy = self._new_name

    def undo(self) -> None:
        self._project.strategies = list(self._old_strategies)
        for r_idx, a_idx, e_idx, old_strat in self._old_enemy_strategies:
            self._project.rooms[r_idx].enemy_areas[a_idx].enemies[e_idx].strategy = old_strat


class DeleteStrategyCommand(Command):
    """Delete a global movement strategy and clear references on affected enemies."""

    def __init__(self, project: Project, strategy: str) -> None:
        self.description = f"Delete strategy '{strategy}'"
        self._project = project
        self._strategy = strategy
        self._old_strategies = list(project.strategies)
        self._old_enemy_strategies: list[tuple[int, int, int, str]] = []

    def execute(self) -> None:
        self._old_strategies = list(self._project.strategies)
        self._old_enemy_strategies = []
        self._project.strategies = [s for s in self._project.strategies if s != self._strategy]
        for r_idx, room in enumerate(self._project.rooms):
            for a_idx, area in enumerate(room.enemy_areas):
                for e_idx, enemy in enumerate(area.enemies):
                    if enemy.strategy == self._strategy:
                        self._old_enemy_strategies.append((r_idx, a_idx, e_idx, enemy.strategy))
                        enemy.strategy = ""

    def undo(self) -> None:
        self._project.strategies = list(self._old_strategies)
        for r_idx, a_idx, e_idx, old_strat in self._old_enemy_strategies:
            self._project.rooms[r_idx].enemy_areas[a_idx].enemies[e_idx].strategy = old_strat


class SetEnemySpritesCommand(Command):
    """Undoably change the linked enemy sprites file path and runtime library."""

    def __init__(
        self,
        project: Project,
        path: str,
        library: EnemySpriteLibrary | None,
        status: EnemySpritesStatus,
        error: str = "",
    ) -> None:
        self.description = "Update enemy sprites file"
        self._project = project
        self._old_path = project.settings.enemy_sprites_path
        self._old_lib = project.enemy_sprites
        self._old_status = project.enemy_sprites_status
        self._old_error = project.enemy_sprites_error
        self._new_path = str(path)
        self._new_lib = library
        self._new_status = status
        self._new_error = str(error)

    def execute(self) -> None:
        self._project.settings.enemy_sprites_path = self._new_path
        self._project.enemy_sprites = self._new_lib
        self._project.enemy_sprites_status = self._new_status
        self._project.enemy_sprites_error = self._new_error

    def undo(self) -> None:
        self._project.settings.enemy_sprites_path = self._old_path
        self._project.enemy_sprites = self._old_lib
        self._project.enemy_sprites_status = self._old_status
        self._project.enemy_sprites_error = self._old_error


class AddEnemyAreaCommand(Command):
    """Add a new non-overlapping EnemyArea to a room."""

    def __init__(self, room: Room, area: EnemyArea) -> None:
        res = validate_new_enemy_area(room, area.name, area.first_row, area.last_row)
        if not res.valid:
            raise ValueError(res.message)
        self.description = f"Add enemy area '{res.name}'"
        self._room = room
        self._area = EnemyArea(
            name=res.name,
            first_row=res.first_row,
            last_row=res.last_row,
            enemies=[e.copy() for e in area.enemies],
        )
        self._old_areas = [a.copy() for a in room.enemy_areas]
        self.result_index: int = 0

    def execute(self) -> None:
        new_list = [a.copy() for a in self._old_areas]
        added = self._area.copy()
        new_list.append(added)
        new_list.sort(key=lambda a: (a.first_row, a.last_row, a.name))
        self._room.enemy_areas = new_list
        self.result_index = next(i for i, a in enumerate(new_list) if a.name == added.name)

    def undo(self) -> None:
        self._room.enemy_areas = [a.copy() for a in self._old_areas]


class RenameEnemyAreaCommand(Command):
    """Rename an EnemyArea within a room."""

    def __init__(self, room: Room, area_index: int, new_name: str) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        clean = str(new_name).strip()
        if not clean:
            raise ValueError("Enemy area name cannot be empty.")
        for idx, other in enumerate(room.enemy_areas):
            if idx != area_index and other.name == clean:
                raise ValueError(f"Enemy area '{clean}' already exists in room '{room.name}'.")
        self.description = f"Rename enemy area '{room.enemy_areas[area_index].name}' -> '{clean}'"
        self._room = room
        self._index = area_index
        self._old_name = room.enemy_areas[area_index].name
        self._new_name = clean

    def execute(self) -> None:
        self._room.enemy_areas[self._index].name = self._new_name

    def undo(self) -> None:
        self._room.enemy_areas[self._index].name = self._old_name


class DuplicateEnemyAreaCommand(Command):
    """Duplicate an EnemyArea onto a free row range inside the same room."""

    def __init__(
        self,
        room: Room,
        area_index: int,
        new_name: str,
        first_row: int,
        last_row: int,
    ) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        clean = str(new_name).strip()
        if not clean:
            raise ValueError("Enemy area name cannot be empty.")
        if any(a.name == clean for a in room.enemy_areas):
            raise ValueError(f"Enemy area '{clean}' already exists in room '{room.name}'.")
        ok, err = validate_area_rows(room.enemy_areas, first_row, last_row)
        if not ok:
            raise ValueError(err)
        src = room.enemy_areas[area_index]
        self.description = f"Duplicate enemy area '{src.name}' as '{clean}'"
        self._room = room
        self._old_areas = [a.copy() for a in room.enemy_areas]
        self._dup = EnemyArea(
            name=clean,
            first_row=first_row,
            last_row=last_row,
            enemies=[e.copy() for e in src.enemies],
        )
        self.result_index: int = 0

    def execute(self) -> None:
        new_list = [a.copy() for a in self._old_areas]
        dup = self._dup.copy()
        new_list.append(dup)
        new_list.sort(key=lambda a: (a.first_row, a.last_row, a.name))
        self._room.enemy_areas = new_list
        self.result_index = next(i for i, a in enumerate(new_list) if a.name == dup.name)

    def undo(self) -> None:
        self._room.enemy_areas = [a.copy() for a in self._old_areas]


class DeleteEnemyAreaCommand(Command):
    """Delete an EnemyArea from a room."""

    def __init__(self, room: Room, area_index: int) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        self.description = f"Delete enemy area '{room.enemy_areas[area_index].name}'"
        self._room = room
        self._index = area_index
        self._old_areas = [a.copy() for a in room.enemy_areas]

    def execute(self) -> None:
        new_list = [a.copy() for a in self._old_areas]
        new_list.pop(self._index)
        self._room.enemy_areas = new_list

    def undo(self) -> None:
        self._room.enemy_areas = [a.copy() for a in self._old_areas]


class ResizeEnemyAreaCommand(Command):
    """Update first_row..last_row of an EnemyArea while enforcing non-overlap, 0..23 bounds, and enemy Y limits."""

    def __init__(
        self,
        room: Room,
        area_index: int,
        first_row: int,
        last_row: int,
        *,
        library: EnemySpriteLibrary | None = None,
    ) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        ok, err = validate_area_rows(
            room.enemy_areas,
            first_row,
            last_row,
            exclude_area_index=area_index,
        )
        if not ok:
            raise ValueError(err)
        ok_y, err_y = validate_area_resize_enemies(
            room.enemy_areas[area_index],
            first_row,
            last_row,
            library,
        )
        if not ok_y:
            raise ValueError(err_y)
        self.description = f"Resize enemy area '{room.enemy_areas[area_index].name}'"
        self._room = room
        self._area_name = room.enemy_areas[area_index].name
        self._old_areas = [a.copy() for a in room.enemy_areas]
        self._index = area_index
        self._new_first = int(first_row)
        self._new_last = int(last_row)
        self.result_index: int = area_index

    def execute(self) -> None:
        new_list = [a.copy() for a in self._old_areas]
        target = new_list[self._index]
        target.first_row = self._new_first
        target.last_row = self._new_last
        new_list.sort(key=lambda a: (a.first_row, a.last_row, a.name))
        self._room.enemy_areas = new_list
        self.result_index = next(i for i, a in enumerate(new_list) if a.name == self._area_name)

    def undo(self) -> None:
        self._room.enemy_areas = [a.copy() for a in self._old_areas]


def _coerce_enemy_speed(speed: EnemySpeed | str) -> EnemySpeed:
    if isinstance(speed, EnemySpeed):
        return speed
    if isinstance(speed, str) and speed in (
        EnemySpeed.SLOW.value,
        EnemySpeed.MEDIUM.value,
        EnemySpeed.FAST.value,
    ):
        return EnemySpeed(speed)
    raise ValueError(f"Invalid enemy speed {speed!r} (expected 'slow', 'medium', or 'fast').")


class AddEnemyCommand(Command):
    """Append an EnemyPlacement to an EnemyArea while enforcing the 2-player hardware budget."""

    def __init__(
        self,
        project: Project,
        room: Room,
        area_index: int,
        enemy: EnemyPlacement,
    ) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        _coerce_enemy_speed(enemy.speed)
        if enemy.pause is not None and not is_valid_enemy_pause(enemy.pause):
            raise ValueError(
                f"Enemy pause ({enemy.pause!r}) must be an integer in 0..{MAX_ENEMY_PAUSE}."
            )
        area = room.enemy_areas[area_index]
        if not is_valid_enemy_y(enemy.y, area):
            raise ValueError(
                f"Enemy Y ({enemy.y!r}) must be an integer in 0..{area.max_enemy_y} "
                f"for area '{area.name}' ({area.height_scanlines} scanlines)."
            )
        sdef = project.get_enemy_sprite(enemy.sprite_id)
        if sdef is not None:
            ok, _used, err = check_area_enemy_budget(area, project.enemy_sprites, add_sprite=sdef)
            if not ok:
                raise ValueError(err)
            if not (0 <= enemy.x <= sdef.max_x):
                raise ValueError(f"Enemy X ({enemy.x}) must be in 0..{sdef.max_x}.")
        else:
            needed = 2 if len(enemy.colors) >= 2 else 1
            cur_used = area.players_used(project.enemy_sprites)
            if cur_used + needed > ENEMY_AREA_MAX_PLAYERS:
                raise ValueError(
                    f"Enemy area '{area.name}' would use {cur_used + needed}/{ENEMY_AREA_MAX_PLAYERS} players."
                )
            if not (0 <= enemy.x < ROOM_PIXEL_WIDTH):
                raise ValueError(f"Enemy X ({enemy.x}) must be in 0..{ROOM_PIXEL_WIDTH - 1}.")
        self.description = f"Add enemy to '{area.name}'"
        self._room = room
        self._area_index = area_index
        self._enemy = enemy.copy()
        self._old_enemies = [e.copy() for e in area.enemies]

    def execute(self) -> None:
        area = self._room.enemy_areas[self._area_index]
        area.enemies = [e.copy() for e in self._old_enemies] + [self._enemy.copy()]

    def undo(self) -> None:
        area = self._room.enemy_areas[self._area_index]
        area.enemies = [e.copy() for e in self._old_enemies]


class RemoveEnemyCommand(Command):
    """Remove an EnemyPlacement from an EnemyArea."""

    def __init__(self, room: Room, area_index: int, enemy_index: int) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        area = room.enemy_areas[area_index]
        if not (0 <= enemy_index < len(area.enemies)):
            raise ValueError(f"Enemy index out of range: {enemy_index}.")
        self.description = f"Remove enemy from '{area.name}'"
        self._room = room
        self._area_index = area_index
        self._enemy_index = enemy_index
        self._old_enemies = [e.copy() for e in area.enemies]

    def execute(self) -> None:
        area = self._room.enemy_areas[self._area_index]
        updated = [e.copy() for e in self._old_enemies]
        updated.pop(self._enemy_index)
        area.enemies = updated

    def undo(self) -> None:
        area = self._room.enemy_areas[self._area_index]
        area.enemies = [e.copy() for e in self._old_enemies]


class ReorderEnemyCommand(Command):
    """Move an EnemyPlacement within an area's ordered enemy list (preserves player slots)."""

    def __init__(self, room: Room, area_index: int, from_index: int, to_index: int) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        area = room.enemy_areas[area_index]
        if not (0 <= from_index < len(area.enemies)) or not (0 <= to_index < len(area.enemies)):
            raise ValueError("Enemy reorder index out of range.")
        self.description = f"Reorder enemy in '{area.name}'"
        self._room = room
        self._area_index = area_index
        self._old_enemies = [e.copy() for e in area.enemies]
        updated = [e.copy() for e in area.enemies]
        moved = updated.pop(from_index)
        updated.insert(to_index, moved)
        self._new_enemies = updated
        self.has_change = from_index != to_index

    def execute(self) -> None:
        self._room.enemy_areas[self._area_index].enemies = [e.copy() for e in self._new_enemies]

    def undo(self) -> None:
        self._room.enemy_areas[self._area_index].enemies = [e.copy() for e in self._old_enemies]


class UpdateEnemyCommand(Command):
    """Update an EnemyPlacement's sprite, x position, strategy, speed, pause, or colors."""

    def __init__(
        self,
        project: Project,
        room: Room,
        area_index: int,
        enemy_index: int,
        *,
        sprite_id: int | None = None,
        x: int | None = None,
        y: int | None = None,
        strategy: str | None = None,
        speed: EnemySpeed | str | None = None,
        pause: int | None | object = _UNSET,
        colors: Sequence[int] | None = None,
    ) -> None:
        if not (0 <= area_index < len(room.enemy_areas)):
            raise ValueError(f"Enemy area index out of range: {area_index}.")
        area = room.enemy_areas[area_index]
        if not (0 <= enemy_index < len(area.enemies)):
            raise ValueError(f"Enemy index out of range: {enemy_index}.")
        old_enemy = area.enemies[enemy_index]
        new_enemy = old_enemy.copy()
        if sprite_id is not None:
            new_enemy.sprite_id = int(sprite_id)
        if x is not None:
            new_enemy.x = int(x)
        if y is not None:
            if not is_valid_enemy_y(y, area):
                raise ValueError(
                    f"Enemy Y ({y!r}) must be an integer in 0..{area.max_enemy_y} "
                    f"for area '{area.name}' ({area.height_scanlines} scanlines)."
                )
            new_enemy.y = int(y)
        if strategy is not None:
            new_enemy.strategy = str(strategy)
        if speed is not None:
            new_enemy.speed = _coerce_enemy_speed(speed)
        if pause is not _UNSET:
            if pause is not None and not is_valid_enemy_pause(pause):
                raise ValueError(
                    f"Enemy pause ({pause!r}) must be an integer in 0..{MAX_ENEMY_PAUSE}."
                )
            new_enemy.pause = int(pause) if pause is not None else None
        if colors is not None:
            new_enemy.colors = [clamp_atari_color(c) for c in colors]

        sdef = project.get_enemy_sprite(new_enemy.sprite_id)
        if sprite_id is not None and sdef is not None:
            ok, _used, err = check_area_enemy_budget(
                area, project.enemy_sprites, add_sprite=sdef, replace_index=enemy_index
            )
            if not ok:
                raise ValueError(err)
        max_x = sdef.max_x if sdef is not None else (ROOM_PIXEL_WIDTH - 1)
        if not (0 <= new_enemy.x <= max_x):
            raise ValueError(f"Enemy X ({new_enemy.x}) must be in 0..{max_x}.")

        self.description = f"Update enemy in '{area.name}'"
        self._room = room
        self._area_index = area_index
        self._enemy_index = enemy_index
        self._old_enemy = old_enemy.copy()
        self._new_enemy = new_enemy.copy()
        self.has_change = self._old_enemy != self._new_enemy

    def execute(self) -> None:
        self._room.enemy_areas[self._area_index].enemies[self._enemy_index] = self._new_enemy.copy()

    def undo(self) -> None:
        self._room.enemy_areas[self._area_index].enemies[self._enemy_index] = self._old_enemy.copy()
