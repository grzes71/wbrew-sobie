"""Pure view-model unit tests (no GUI) for group-scoped Objects panel & global tag filter."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from room_editor.io.png import load_png
from room_editor.io.yaml_io import load_project, save_project
from room_editor.model.commands import AddGroupCommand, AddInstancesCommand, AddObjectCommand, UndoStack
from room_editor.model.glyphs import IndexedImage, StampRegion
from room_editor.model.objects_panel import (
    PLACEMENT_TOOLS,
    ObjectsPanelViewModel,
    RoomPaletteViewModel,
    filter_objects,
)
from room_editor.model.palette import NamedPalette, Palette
from room_editor.model.project import (
    ROOM_HEIGHT,
    GameObject,
    ObjectGroup,
    ObjectInstance,
    Project,
    Room,
)


def _img(seed: int = 1) -> IndexedImage:
    return IndexedImage(
        width=8,
        height=8,
        pixels=bytes([((x + y + seed) % 3) + 1 for y in range(8) for x in range(8)]),
    )


def _two_group_project() -> Project:
    g1 = ObjectGroup(name="castle", image_path="castle.png", image=_img(1))
    g2 = ObjectGroup(name="cave", image_path="cave.png", image=_img(2))
    g3 = ObjectGroup(name="empty_grp", image_path="empty.png", image=_img(3))
    proj = Project(
        tags=["solid", "hazard", "shared", "cave_only"],
        object_groups=[g1, g2, g3],
        objects=[
            GameObject(id=5, name="wall_top", group="castle", tags=["solid"], region=StampRegion(0, 0, 1, 1)),
            GameObject(id=1, name="brick", group="castle", tags=["solid", "shared"], region=StampRegion(1, 0, 1, 1)),
            GameObject(id=3, name="stalactite", group="cave", tags=["hazard", "shared", "cave_only"], region=StampRegion(0, 0, 1, 1)),
            GameObject(id=2, name="rock", group="cave", tags=["solid"], region=StampRegion(1, 0, 1, 1)),
        ],
        rooms=[Room(id=1, name="K1", pos=(0, 0), row_groups=["castle"] * ROOM_HEIGHT)],
    )
    return proj


def test_group_filtering_preserves_id_order_and_empty_group_is_empty() -> None:
    proj = _two_group_project()
    vm = ObjectsPanelViewModel(proj)

    # Defaults to first group ("castle"), sorted by ascending ID (1, 5)
    assert vm.selected_group_name == "castle"
    assert [o.id for o in vm.visible_objects()] == [1, 5]
    assert all(o.group == "castle" for o in vm.visible_objects())

    # Switching to "cave" lists only cave objects in ascending ID order (2, 3)
    vm.select_group("cave")
    assert vm.selected_group_name == "cave"
    assert [o.id for o in vm.visible_objects()] == [2, 3]
    assert all(o.group == "cave" for o in vm.visible_objects())

    # Switching to an empty group yields an empty list
    vm.select_group("empty_grp")
    assert vm.selected_group_name == "empty_grp"
    assert vm.visible_objects() == []
    assert vm.can_add_object() is True
    assert vm.can_edit_object() is False


def test_global_tags_shared_and_group_and_tag_filtering() -> None:
    proj = _two_group_project()
    vm = ObjectsPanelViewModel(proj)

    # Global tag list is identical regardless of selected group
    tags_castle = vm.available_tags()
    vm.select_group("cave")
    tags_cave = vm.available_tags()
    vm.select_group("empty_grp")
    tags_empty = vm.available_tags()
    assert tags_castle == tags_cave == tags_empty == ["solid", "hazard", "shared", "cave_only"]

    # Group AND tag filtering; switching group preserves tag_filter
    vm.select_group("castle")
    vm.set_tag_filter("shared")
    assert [o.name for o in vm.visible_objects()] == ["brick"]

    vm.select_group("cave")
    assert vm.tag_filter == "shared"
    assert [o.name for o in vm.visible_objects()] == ["stalactite"]

    # Tag that has no objects in current group is still listed and yields empty result
    vm.set_tag_filter("cave_only")
    assert [o.name for o in vm.visible_objects()] == ["stalactite"]
    vm.select_group("castle")
    assert "cave_only" in vm.available_tags()
    assert vm.tag_filter == "cave_only"
    assert vm.visible_objects() == []

    # Clearing tag filter restores current group's objects
    vm.set_tag_filter("")
    assert [o.id for o in vm.visible_objects()] == [1, 5]


def test_stale_selected_object_cleared_on_group_switch_and_tag_filter() -> None:
    proj = _two_group_project()
    vm = ObjectsPanelViewModel(proj)

    vm.select_object(1)
    assert vm.selected_group_name == "castle"
    assert vm.selected_object() is not None
    assert vm.selected_object().id == 1

    # Switching to another group clears the stale object selection
    vm.select_group("cave")
    assert vm.selected_object_id is None
    assert vm.selected_object() is None
    assert vm.can_edit_object() is False

    # Selecting an object in cave, then filtering it out by tag clears selection
    vm.select_object(2)  # rock (tags=["solid"])
    assert vm.selected_object_id == 2
    vm.set_tag_filter("hazard")
    assert vm.selected_object_id is None
    assert vm.selected_object() is None


def test_add_object_targets_selected_group_and_undo_redo_restores_lists() -> None:
    proj = _two_group_project()
    stack = UndoStack()
    vm = ObjectsPanelViewModel(proj)

    # Add object while "cave" is selected -> belongs to "cave"
    vm.select_group("cave")
    added = vm.add_object(stack, region=StampRegion(0, 0, 1, 1), name="crystal")
    assert added is not None
    assert added.group == "cave"
    assert [o.name for o in vm.visible_objects()] == ["rock", "stalactite", "crystal"]
    assert vm.selected_object_id == added.id

    # Castle group does not see the new cave object
    vm.select_group("castle")
    assert [o.name for o in vm.visible_objects()] == ["brick", "wall_top"]

    # Undo add -> cave returns to original objects
    vm.select_group("cave")
    stack.undo()
    vm.reconcile()
    assert [o.name for o in vm.visible_objects()] == ["rock", "stalactite"]
    assert vm.selected_object_id is None

    # Redo add -> crystal reappears in cave only
    stack.redo()
    vm.reconcile()
    assert [o.name for o in vm.visible_objects()] == ["rock", "stalactite", "crystal"]

    # Delete selected object and undo/redo
    vm.select_object(added.id)
    assert vm.delete_selected_object(stack) is True
    vm.reconcile()
    assert [o.name for o in vm.visible_objects()] == ["rock", "stalactite"]

    stack.undo()
    vm.reconcile()
    assert [o.name for o in vm.visible_objects()] == ["rock", "stalactite", "crystal"]


def test_rename_and_delete_last_group_disables_object_actions() -> None:
    proj = Project(
        object_groups=[ObjectGroup(name="only", image_path="o.png", image=_img(1))],
        objects=[GameObject(id=1, name="item", group="only", region=StampRegion(0, 0, 1, 1))],
    )
    stack = UndoStack()
    vm = ObjectsPanelViewModel(proj)
    vm.select_object(1)
    assert vm.can_add_object() is True
    assert vm.can_edit_object() is True

    # Rename group keeps objects visible under renamed group
    assert vm.rename_selected_group(stack, "renamed") is True
    assert vm.selected_group_name == "renamed"
    assert [o.id for o in vm.visible_objects()] == [1]

    # Delete last group -> empty objects list, add/edit disabled, add_object refuses
    assert vm.delete_selected_group(stack) is True
    assert vm.selected_group_name is None
    assert vm.visible_objects() == []
    assert vm.selected_object() is None
    assert vm.can_add_object() is False
    assert vm.can_edit_object() is False
    assert vm.add_object(stack) is None

    # Undo delete -> group & objects restored
    stack.undo()
    vm.reconcile()
    assert vm.selected_group_name == "renamed"
    assert [o.id for o in vm.visible_objects()] == [1]

    # Add a brand-new group and select it -> empty list, no stale objects
    new_grp = ObjectGroup(name="second", image_path="", image=None)
    stack.push_and_execute(AddGroupCommand(proj, new_grp))
    vm.select_group("second")
    assert vm.visible_objects() == []


def test_project_load_and_older_yaml_v6_refresh_per_group(tmp_path: Path) -> None:
    png_a = tmp_path / "a.png"
    png_b = tmp_path / "b.png"
    for p, seed in ((png_a, 1), (png_b, 2)):
        im = Image.new("P", (8, 8))
        im.putpalette([0, 0, 0, 200, 100, 50, 50, 200, 100, 50, 100, 200] + [0] * (768 - 12))
        im.putdata([((x + y + seed) % 3) + 1 for y in range(8) for x in range(8)])
        im.save(p, format="PNG")

    proj = Project(
        tags=["wall", "shared"],
        object_groups=[
            ObjectGroup(
                name="g1",
                image_path="a.png",
                palettes=[NamedPalette("default", Palette())],
                image=load_png(png_a),
            ),
            ObjectGroup(
                name="g2",
                image_path="b.png",
                palettes=[NamedPalette("default", Palette())],
                image=load_png(png_b),
            ),
        ],
        objects=[
            GameObject(id=1, name="a_obj", group="g1", tags=["wall", "shared"], region=StampRegion(0, 0, 1, 1)),
            GameObject(id=2, name="b_obj", group="g2", tags=["shared"], region=StampRegion(0, 0, 1, 1)),
        ],
        rooms=[Room(id=1, name="K1", pos=(0, 0), row_groups=["g1"] * ROOM_HEIGHT)],
    )
    proj.rebuild_glyph_tables()
    yaml_path = tmp_path / "proj.yaml"
    save_project(proj, yaml_path)

    # Load current YAML version (v8)
    loaded = load_project(yaml_path).project
    vm = ObjectsPanelViewModel()
    vm.set_project(loaded)
    assert vm.selected_group_name == "g1"
    assert [o.name for o in vm.visible_objects()] == ["a_obj"]
    vm.select_group("g2")
    assert [o.name for o in vm.visible_objects()] == ["b_obj"]

    # Load older YAML version (v6)
    v6_text = yaml_path.read_text(encoding="utf-8").replace("version: 8", "version: 6", 1)
    v6_path = tmp_path / "proj_v6.yaml"
    v6_path.write_text(v6_text, encoding="utf-8")
    loaded_v6 = load_project(v6_path).project
    vm.set_project(loaded_v6)
    assert vm.selected_group_name == "g2"
    assert [o.name for o in vm.visible_objects()] == ["b_obj"]
    vm.select_group("g1")
    assert [o.name for o in vm.visible_objects()] == ["a_obj"]


def test_filter_objects_helper_all_groups_vs_require_group() -> None:
    proj = _two_group_project()
    assert [o.id for o in filter_objects(proj, group_name=None, require_group=False)] == [1, 2, 3, 5]
    assert filter_objects(proj, group_name=None, require_group=True) == []
    assert [o.id for o in filter_objects(proj, group_name=None, tag="shared", require_group=False)] == [1, 3]
    assert [o.id for o in filter_objects(proj, group_name="cave", tag="shared", require_group=True)] == [3]


def test_room_palette_vm_group_tag_filter_and_placement_cancellation() -> None:
    proj = _two_group_project()
    room = proj.rooms[0]
    room.instances = [ObjectInstance(1, 2, 3), ObjectInstance(3, 5, 6)]

    vm = RoomPaletteViewModel(proj, initial_tool="stamp")
    assert vm.selected_group_name == "castle"
    assert [o.id for o in vm.visible_objects()] == [1, 5]
    assert vm.selected_object_id == 1
    assert vm.active_tool == "stamp"
    assert vm.can_place() is True
    assert vm.placement_tools_enabled() is True

    # Switching group cancels placement tool, clears active object, leaves room instances intact
    vm.select_group("cave")
    assert [o.id for o in vm.visible_objects()] == [2, 3]
    assert vm.selected_object() is None
    assert vm.active_tool == "select"
    assert vm.can_place() is False
    assert [(i.object_id, i.x, i.y) for i in room.instances] == [(1, 2, 3), (3, 5, 6)]

    # Empty group -> empty list, placement tool cancelled
    vm.select_object(2)
    vm.set_tool("rect")
    assert vm.active_tool == "rect"
    vm.select_group("empty_grp")
    assert vm.visible_objects() == []
    assert vm.selected_object() is None
    assert vm.active_tool == "select"

    # Global tag filter persists across group switches and cancels placement if active object filtered out
    vm.select_group("castle")
    vm.select_object(5)  # wall_top, tags=["solid"]
    vm.set_tool("line")
    vm.set_tag_filter("shared")  # only brick (id=1) matches in castle -> id=5 filtered out
    assert [o.id for o in vm.visible_objects()] == [1]
    assert vm.selected_object() is None
    assert vm.active_tool == "select"

    vm.select_group("cave")
    assert vm.tag_filter == "shared"
    assert [o.id for o in vm.visible_objects()] == [3]
    # Eraser tool is NOT a placement tool -> stays active across group switch
    vm.set_tool("eraser")
    vm.select_group("castle")
    assert vm.active_tool == "eraser"


def test_room_palette_vm_no_group_disables_placement_and_undo_redo_load(tmp_path: Path) -> None:
    empty_proj = Project()
    vm = RoomPaletteViewModel(empty_proj, initial_tool="stamp")
    assert vm.selected_group() is None
    assert vm.visible_objects() == []
    assert vm.placement_tools_enabled() is False
    assert vm.can_place() is False
    assert vm.active_tool == "select"
    for tool in PLACEMENT_TOOLS:
        vm.set_tool(tool)
        assert vm.active_tool == "select"

    # Load project with two groups, add/undo/redo object in cave
    proj = _two_group_project()
    stack = UndoStack()
    vm.set_project(proj)
    assert vm.selected_group_name == "castle"
    assert [o.id for o in vm.visible_objects()] == [1, 5]
    assert vm.placement_tools_enabled() is True

    vm.select_group("cave")
    new_obj = GameObject(id=9, name="moss", group="cave", tags=["shared"], region=StampRegion(0, 0, 1, 1))
    stack.push_and_execute(AddObjectCommand(proj, new_obj))
    vm.reconcile()
    assert [o.id for o in vm.visible_objects()] == [2, 3, 9]

    stack.undo()
    vm.reconcile()
    assert [o.id for o in vm.visible_objects()] == [2, 3]

    stack.redo()
    vm.reconcile()
    assert [o.id for o in vm.visible_objects()] == [2, 3, 9]

    # Placed instances of castle remain intact in room after group switch & undo/redo
    room = proj.rooms[0]
    stack.push_and_execute(AddInstancesCommand(room, [ObjectInstance(1, 0, 0)]))
    assert len(room.instances) == 1
    assert room.instances[0].object_id == 1


def test_default_object_name_per_group_and_move_conflict_rejected() -> None:
    """Default `obj_<n>` naming is scoped per group, and moving into a conflicting group fails."""
    import pytest
    from room_editor.model import UpdateObjectCommand

    proj = Project(
        object_groups=[
            ObjectGroup(name="castle", image_path="", image=None),
            ObjectGroup(name="cave", image_path="", image=None),
        ],
        objects=[
            GameObject(id=1, name="obj_2", group="castle", region=StampRegion(0, 0, 1, 1)),
            GameObject(id=3, name="wall", group="castle", region=StampRegion(0, 0, 1, 1)),
            GameObject(id=4, name="wall", group="cave", region=StampRegion(0, 0, 1, 1)),
        ],
    )
    stack = UndoStack()
    vm = ObjectsPanelViewModel(proj)

    # In 'cave', 'obj_2' does NOT exist (only in 'castle'), so next free ID=2 gets 'obj_2'.
    vm.select_group("cave")
    created = vm.add_object(stack)
    assert created is not None
    assert created.id == 2
    assert created.name == "obj_2"
    assert created.group == "cave"

    # Moving 'castle/wall' (id=3) into 'cave' where 'wall' already exists is rejected.
    castle_wall = proj.get_object(3)
    assert castle_wall is not None
    with pytest.raises(ValueError, match="already exists in group 'cave'"):
        UpdateObjectCommand(proj, castle_wall, group="cave")

    # Adding an explicit duplicate name in the same group is rejected, but allowed in another group.
    with pytest.raises(ValueError, match="already exists in group 'cave'"):
        vm.add_object(stack, name="wall")
    vm.select_group("castle")
    # Renaming castle/wall to 'pillar' and moving to 'cave' succeeds.
    stack.push_and_execute(UpdateObjectCommand(proj, castle_wall, name="pillar", group="cave"))
    assert castle_wall.group == "cave"
    assert castle_wall.name == "pillar"
