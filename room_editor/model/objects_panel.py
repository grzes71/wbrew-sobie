"""Pure-Python view-model for filtering and selecting Objects per Object Group (no Qt/PIL imports)."""

from __future__ import annotations

from room_editor.model.commands import (
    AddObjectCommand,
    DeleteGroupCommand,
    DeleteObjectCommand,
    UndoStack,
    UpdateGroupCommand,
)
from room_editor.model.glyphs import StampRegion
from room_editor.model.project import GameObject, ObjectGroup, Project


def filter_objects(
    project: Project,
    *,
    group_name: str | None = None,
    tag: str | None = None,
    require_group: bool = False,
) -> list[GameObject]:
    """Return objects sorted by ascending ID, filtered by group and optional global tag.

    - Preserves existing ID ordering (`sorted(project.objects, key=lambda o: o.id)`).
    - When `require_group` is True and `group_name` is None/empty, returns an empty list.
    - When `group_name` is non-empty, keeps only objects with `obj.group == group_name`.
    - When `tag` is non-empty, applies `tag in obj.tags` on top of the group filter (AND).
    """
    if require_group and not group_name:
        return []
    result: list[GameObject] = []
    for obj in sorted(project.objects, key=lambda o: o.id):
        if group_name and obj.group != group_name:
            continue
        if tag and tag not in obj.tags:
            continue
        result.append(obj)
    return result


class ObjectsPanelViewModel:
    """View-model backing the Objects & Groups panel (group-scoped objects + global tag filter).

    Invariants:
    - `visible_objects()` only ever returns objects whose `group == selected_group_name`
      (and matching `tag_filter` when active). When `selected_group_name` is None, it is empty.
    - `available_tags()` is always project-global (`list(project.tags)`), unaffected by group.
    - Changing `selected_group_name` does NOT clear `tag_filter`, and clears `selected_object_id`
      if the selected object does not belong to the new group.
    - Adding an object always targets `selected_group_name` and is disabled when no group is selected.
    """

    def __init__(self, project: Project | None = None) -> None:
        self._project: Project = project if project is not None else Project()
        self._selected_group_name: str | None = None
        self._selected_object_id: int | None = None
        self._tag_filter: str = ""
        self._explicit_deselect: bool = False
        self.reconcile(auto_select_first=True)

    @property
    def project(self) -> Project:
        return self._project

    @property
    def selected_group_name(self) -> str | None:
        return self._selected_group_name

    @property
    def selected_object_id(self) -> int | None:
        return self._selected_object_id

    @property
    def tag_filter(self) -> str:
        return self._tag_filter

    @property
    def explicit_deselect(self) -> bool:
        return self._explicit_deselect

    def set_project(self, project: Project) -> None:
        """Bind a new or loaded project and reconcile selection and filter state."""
        self._project = project
        self._explicit_deselect = False
        self.reconcile(auto_select_first=True)

    def available_tags(self) -> list[str]:
        """Return project-global tags (shared across all object groups)."""
        return list(self._project.tags)

    def selected_group(self) -> ObjectGroup | None:
        """Return the currently selected ObjectGroup, or None."""
        if self._selected_group_name is None:
            return None
        return self._project.get_group(self._selected_group_name)

    def visible_objects(self) -> list[GameObject]:
        """Return objects belonging to the selected group and matching the global tag filter."""
        return filter_objects(
            self._project,
            group_name=self._selected_group_name,
            tag=self._tag_filter or None,
            require_group=True,
        )

    def selected_object(self) -> GameObject | None:
        """Return the currently selected GameObject iff it belongs to the selected group."""
        if self._selected_object_id is None or self._selected_group_name is None:
            return None
        obj = self._project.get_object(self._selected_object_id)
        if obj is None or obj.group != self._selected_group_name:
            return None
        return obj

    def can_add_object(self) -> bool:
        """True iff a valid group is currently selected."""
        return self.selected_group() is not None

    def can_edit_object(self) -> bool:
        """True iff a valid object in the selected group is currently selected."""
        return self.selected_object() is not None

    def select_group(self, group_name: str | None) -> None:
        """Select an object group (or None). Preserves tag_filter; clears stale object selection."""
        target: str | None = None
        if group_name is not None and self._project.get_group(group_name) is not None:
            target = group_name
        changed = target != self._selected_group_name
        self._selected_group_name = target
        if changed:
            self._explicit_deselect = False
        self._clear_stale_object_selection()

    def set_tag_filter(self, tag: str | None) -> None:
        """Set or clear (`''` / `None`) the global tag filter (does not change selected group)."""
        cleaned = (tag or "").strip()
        if cleaned and cleaned not in self._project.tags:
            cleaned = ""
        self._tag_filter = cleaned
        self._clear_stale_object_selection()

    def select_object(self, obj_id: int | None) -> None:
        """Select an object by ID (switching to its group if valid), or clear selection if None."""
        if obj_id is None:
            self._explicit_deselect = True
            self._selected_object_id = None
            return
        obj = self._project.get_object(obj_id)
        if obj is None:
            self._selected_object_id = None
            return
        if self._project.get_group(obj.group) is not None:
            self._selected_group_name = obj.group
        self._explicit_deselect = False
        self._selected_object_id = obj.id
        self._clear_stale_object_selection()

    def clear_object_selection(self) -> None:
        """Explicitly deselect the current object (e.g. to create a new object from Stamp Image)."""
        self._explicit_deselect = True
        self._selected_object_id = None

    def reconcile(self, *, auto_select_first: bool = False) -> None:
        """Re-validate group, tag filter, and object selection after any model mutation or load."""
        if (
            self._selected_group_name is None
            or self._project.get_group(self._selected_group_name) is None
        ):
            self._selected_group_name = (
                self._project.object_groups[0].name if self._project.object_groups else None
            )

        if self._tag_filter and self._tag_filter not in self._project.tags:
            self._tag_filter = ""

        self._clear_stale_object_selection()
        if auto_select_first and not self._explicit_deselect and self._selected_object_id is None:
            visible = self.visible_objects()
            if visible:
                self._selected_object_id = visible[0].id

    def _clear_stale_object_selection(self) -> None:
        if self._selected_object_id is None:
            return
        if self._selected_group_name is None:
            self._selected_object_id = None
            return
        visible_ids = {o.id for o in self.visible_objects()}
        if self._selected_object_id not in visible_ids:
            self._selected_object_id = None

    def add_object(
        self,
        undo_stack: UndoStack,
        *,
        region: StampRegion | None = None,
        name: str | None = None,
        tags: list[str] | None = None,
    ) -> GameObject | None:
        """Add a new GameObject to the currently selected group via UndoStack.

        Returns the created GameObject, or None if no group is selected or object IDs are exhausted.
        """
        grp = self.selected_group()
        if grp is None:
            return None
        new_id = self._project.next_free_object_id()
        if new_id is None:
            return None
        if name is None:
            existing_names = {o.name for o in self._project.objects if o.group == grp.name}
            idx = new_id
            while f"obj_{idx}" in existing_names:
                idx += 1
            obj_name = f"obj_{idx}"
        else:
            obj_name = name
        obj = GameObject(
            id=new_id,
            name=obj_name,
            group=grp.name,
            tags=list(tags) if tags is not None else [],
            region=region if region is not None else StampRegion(0, 0, 1, 1),
        )
        undo_stack.push_and_execute(AddObjectCommand(self._project, obj))
        self._explicit_deselect = False
        self._selected_object_id = obj.id
        self._clear_stale_object_selection()
        return obj

    def delete_selected_object(self, undo_stack: UndoStack) -> bool:
        """Delete the currently selected object via UndoStack and clear selection."""
        obj = self.selected_object()
        if obj is None:
            return False
        if self._project.objects_using_as_alternative(obj.id):
            return False
        undo_stack.push_and_execute(DeleteObjectCommand(self._project, obj.id))
        self._selected_object_id = None
        return True

    def rename_selected_group(self, undo_stack: UndoStack, new_name: str) -> bool:
        """Rename the currently selected group via UndoStack and keep it selected."""
        grp = self.selected_group()
        cleaned = new_name.strip()
        if grp is None or not cleaned or cleaned == grp.name:
            return False
        if self._project.get_group(cleaned) is not None:
            return False
        undo_stack.push_and_execute(UpdateGroupCommand(self._project, grp, name=cleaned))
        self._selected_group_name = cleaned
        self.reconcile()
        return True

    def delete_selected_group(self, undo_stack: UndoStack) -> bool:
        """Delete the currently selected group via UndoStack and reconcile selection."""
        grp = self.selected_group()
        if grp is None:
            return False
        remaining = [g for g in self._project.object_groups if g.name != grp.name]
        fallback_group = remaining[0].name if remaining else ""
        fallback_palette = remaining[0].default_palette_name if remaining else ""
        undo_stack.push_and_execute(
            DeleteGroupCommand(
                self._project,
                grp.name,
                fallback_group=fallback_group,
                fallback_palette=fallback_palette,
            )
        )
        self._selected_group_name = None
        self._selected_object_id = None
        self.reconcile()
        return True


PLACEMENT_TOOLS: tuple[str, ...] = ("stamp", "fill", "line", "rect")


class RoomPaletteViewModel(ObjectsPanelViewModel):
    """View-model for the Room Editor tab's object palette & placement tool state.

    Inherits all per-group and global-tag filtering directly from `ObjectsPanelViewModel`
    (single source of truth). Adds placement tool cancellation/disablement when the
    selected group changes or becomes empty, without touching placed room instances.
    """

    def __init__(self, project: Project | None = None, initial_tool: str = "stamp") -> None:
        self._active_tool: str = initial_tool
        super().__init__(project)
        if not self.placement_tools_enabled() and self._active_tool in PLACEMENT_TOOLS:
            self._active_tool = "select"

    @property
    def active_tool(self) -> str:
        return self._active_tool

    def placement_tools_enabled(self) -> bool:
        """True iff a valid ObjectGroup is selected in the Room Editor tab."""
        return self.selected_group() is not None

    def can_place(self) -> bool:
        """True iff a valid group and an object belonging to that group are selected."""
        return self.selected_group() is not None and self.selected_object() is not None

    def set_tool(self, tool: str) -> None:
        """Activate a tool; refuses placement tools when no group is selected."""
        if tool in PLACEMENT_TOOLS and not self.placement_tools_enabled():
            self._active_tool = "select"
            return
        self._active_tool = tool

    def _clear_stale_object_selection(self) -> None:
        prev_id = self._selected_object_id
        super()._clear_stale_object_selection()
        if (
            (prev_id is not None and self._selected_object_id is None)
            or self.selected_group() is None
        ) and self._active_tool in PLACEMENT_TOOLS:
            self._active_tool = "select"
