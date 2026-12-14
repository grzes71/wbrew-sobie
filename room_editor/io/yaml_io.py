"""Deterministic YAML v8 project serialization and deserialization (loads v6, v7, and v8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from room_editor.io.enemy_sprites import (
    EnemySpritesLoadError,
    EnemySpritesMissingError,
    load_enemy_sprites,
    resolve_enemy_sprites_path,
)
from room_editor.io.png import (
    PngLoadError,
    PngMissingError,
    load_png,
    resolve_image_path,
    to_relative_posix_path,
)
from room_editor.model.compression import (
    CompressedPlacement,
    compress_room_instances,
    decompress_placements,
)
from room_editor.model.enemies import (
    MAX_ENEMY_PAUSE,
    EnemyArea,
    EnemyPlacement,
    EnemySpeed,
    EnemySpriteLibrary,
    EnemySpritesStatus,
)
from room_editor.model.glyphs import (
    DEFAULT_PIXEL_MAPPING,
    MAX_ANIMATION_SPEED,
    MAX_FRAME_DURATION,
    MAX_GROUP_REPEAT,
    MAX_OBJECT_FRAMES,
    FrameGroup,
    StampRegion,
    is_valid_pixel_mapping,
)
from room_editor.model.palette import NamedPalette, Palette
from room_editor.model.project import (
    MAX_INSTANCE_AMOUNT,
    PROJECT_VERSION,
    ROOM_HEIGHT,
    GameObject,
    ImageStatus,
    ObjectGroup,
    Project,
    Room,
    RowAssignment,
    Settings,
    EndPosition,
    StartPosition,
    Teleport,
    TeleportEndpoint,
)


class ProjectIOError(Exception):
    """Raised when loading or saving a project fails."""


class UnsupportedVersionError(ProjectIOError):
    """Raised when a project file specifies an unsupported version."""


SUPPORTED_PROJECT_VERSIONS: tuple[int, ...] = (6, 7, PROJECT_VERSION)


@dataclass
class ProjectLoadResult:
    """Loaded Project along with missing/invalid image/sprite references and derived-data mismatches."""

    project: Project
    missing_images: list[tuple[str, str]] = field(default_factory=list)
    invalid_images: list[tuple[str, str, str]] = field(default_factory=list)
    glyph_table_mismatches: list[tuple[str, str]] = field(default_factory=list)
    missing_enemy_sprites: str = ""
    invalid_enemy_sprites: tuple[str, str] | None = None


class _FlowMap(dict):
    """Dict rendered in YAML flow style ({k: v, ...})."""


class _FlowList(list):
    """List rendered in YAML flow style ([a, b, ...])."""


class _QuotedStr(str):
    """String always emitted with double quotes in YAML (e.g. 16-char hex glyph data)."""


class CompactYamlDumper(yaml.SafeDumper):
    """SafeDumper preserving key order and rendering flow containers cleanly."""


def _represent_flow_map(dumper: yaml.SafeDumper, data: _FlowMap) -> yaml.MappingNode:
    return dumper.represent_mapping("tag:yaml.org,2002:map", data.items(), flow_style=True)


def _represent_flow_list(dumper: yaml.SafeDumper, data: _FlowList) -> yaml.SequenceNode:
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True)


def _represent_quoted_str(dumper: yaml.SafeDumper, data: _QuotedStr) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style='"')


CompactYamlDumper.add_representer(_FlowMap, _represent_flow_map)
CompactYamlDumper.add_representer(_FlowList, _represent_flow_list)
CompactYamlDumper.add_representer(_QuotedStr, _represent_quoted_str)


def _compress_entry_to_yaml(entry: CompressedPlacement) -> _FlowMap:
    item = _FlowMap({"object": entry.object_id, "x": entry.x, "y": entry.y})
    if entry.repeat_x > 1 and entry.repeat_y > 1:
        item["repeat-xy"] = _FlowList([entry.repeat_x, entry.repeat_y])
    elif entry.repeat_x > 1:
        item["repeat-x"] = entry.repeat_x
    elif entry.repeat_y > 1:
        item["repeat-y"] = entry.repeat_y
    if entry.amount > 0:
        item["amount"] = int(entry.amount)
    return item


def _encode_row_assignment(
    ra: RowAssignment,
    groups_by_name: dict[str, ObjectGroup],
) -> str | _FlowMap:
    """Emit compact group string when using the group's first (default) palette."""
    grp = groups_by_name.get(ra.group)
    if grp is not None and grp.palettes:
        if ra.palette == "" or ra.palette == grp.default_palette_name:
            return ra.group
        return _FlowMap({"group": ra.group, "palette": ra.palette})
    if ra.palette == "":
        return ra.group
    return _FlowMap({"group": ra.group, "palette": ra.palette})


def _project_to_yaml_dict(project: Project) -> dict[str, Any]:
    project.resolve_row_assignments()
    project.rebuild_glyph_tables()
    objects_by_id = {o.id: o for o in project.objects}
    groups_by_name = {g.name: g for g in project.object_groups}

    groups_list = []
    for grp in project.object_groups:
        glyphs_list = []
        for entry in grp.glyph_table.entries:
            if entry.is_dedicated:
                assert entry.object_id is not None and entry.cells and entry.frames
                glyphs_list.append(
                    _FlowMap(
                        {
                            "code": entry.code,
                            "data": _QuotedStr(entry.data_hex),
                            "object": entry.object_id,
                            "cells": _FlowList([_FlowList([cx, cy]) for cx, cy in entry.cells]),
                            "frames": _FlowList([_QuotedStr(hx) for hx in entry.frames_hex]),
                        }
                    )
                )
            else:
                assert entry.src is not None
                glyphs_list.append(
                    _FlowMap(
                        {
                            "code": entry.code,
                            "data": _QuotedStr(entry.data_hex),
                            "src": _FlowList([entry.src[0], entry.src[1]]),
                        }
                    )
                )
        palettes_list = [_FlowMap(p.to_dict()) for p in grp.palettes]
        groups_list.append(
            {
                "name": grp.name,
                "image": grp.image_path,
                "pixel_mapping": _FlowList(list(grp.pixel_mapping)),
                "palettes": palettes_list,
                "glyphs": glyphs_list,
            }
        )

    objects_list = []
    for obj in project.objects:
        frames_val = _FlowList([_FlowMap(f.to_dict()) for f in obj.frames])
        obj_dict: dict[str, Any] = {
            "id": obj.id,
            "name": obj.name,
            "group": obj.group,
            "tags": _FlowList(list(obj.tags)),
            "non-blockable": bool(obj.non_blockable),
            "pickable": bool(obj.pickable),
            "colpf3": bool(obj.colpf3),
            "animation_speed": int(obj.animation_speed),
            "frames": frames_val,
        }
        if obj.groups:
            obj_dict["groups"] = _FlowList(
                [_FlowMap(g.to_dict()) for g in sorted(obj.groups, key=lambda gr: gr.first)]
            )
        if obj.alternative is not None:
            obj_dict["alternative"] = int(obj.alternative)
        objects_list.append(_FlowMap(obj_dict))

    rooms_list = []
    for room in project.rooms:
        encoded_rows = [
            _encode_row_assignment(ra, groups_by_name) for ra in room.row_groups
        ]
        if len(set(room.row_groups)) == 1:
            row_groups_val = _FlowList([encoded_rows[0]])
        else:
            row_groups_val = _FlowList(encoded_rows)

        compressed = compress_room_instances(room, objects_by_id)
        placed_list = [_compress_entry_to_yaml(entry) for entry in compressed]

        room_dict: dict[str, Any] = {
            "id": room.id,
            "name": room.name,
            "pos": _FlowList([room.pos[0], room.pos[1]]),
            "row_groups": row_groups_val,
            "placed": placed_list,
        }
        if room.enemy_areas:
            areas_list: list[dict[str, Any]] = []
            for area in sorted(room.enemy_areas, key=lambda a: (a.first_row, a.last_row, a.name)):
                enemies_list = []
                for enemy in area.enemies:
                    e_dict: dict[str, Any] = {
                        "sprite": int(enemy.sprite_id),
                        "x": int(enemy.x),
                    }
                    if enemy.y != 0:
                        e_dict["y"] = int(enemy.y)
                    if enemy.strategy:
                        e_dict["strategy"] = str(enemy.strategy)
                    speed_val = (
                        enemy.speed.value
                        if isinstance(enemy.speed, EnemySpeed)
                        else str(enemy.speed)
                    )
                    if speed_val != EnemySpeed.MEDIUM.value:
                        e_dict["speed"] = speed_val
                    if enemy.pause is not None:
                        e_dict["pause"] = int(enemy.pause)
                    e_dict["colors"] = _FlowList([int(c) for c in enemy.colors])
                    enemies_list.append(_FlowMap(e_dict))
                areas_list.append(
                    {
                        "name": area.name,
                        "rows": _FlowList([int(area.first_row), int(area.last_row)]),
                        "enemies": enemies_list if enemies_list else _FlowList([]),
                    }
                )
            room_dict["enemy_areas"] = areas_list
        rooms_list.append(room_dict)

    def _tp_ep_map(ep: TeleportEndpoint) -> _FlowMap:
        d: dict[str, Any] = {"room": ep.room_id}
        if ep.object_id > 0:
            d["object"] = ep.object_id
        d["x"] = ep.x
        d["y"] = ep.y
        return _FlowMap(d)

    teleports_list = [
        _FlowMap(
            {
                "a": _tp_ep_map(tp.a),
                "b": _tp_ep_map(tp.b),
            }
        )
        for tp in project.teleports
    ]

    start_val: _FlowMap | None = None
    if project.start is not None:
        start_val = _FlowMap(
            {
                "room": project.start.room_id,
                "x": project.start.x,
                "y": project.start.y,
            }
        )

    settings_dict: dict[str, Any] = {
        "default_palette": _FlowMap(project.settings.default_palette.to_dict()),
    }
    if project.settings.enemy_sprites_path:
        settings_dict["enemy_sprites"] = project.settings.enemy_sprites_path

    root_dict: dict[str, Any] = {
        "version": int(project.version),
        "settings": settings_dict,
        "tags": _FlowList(list(project.tags)),
    }
    if project.strategies:
        root_dict["strategies"] = _FlowList(list(project.strategies))
    root_dict["object_groups"] = groups_list
    root_dict["objects"] = objects_list
    root_dict["rooms"] = rooms_list
    root_dict["teleports"] = teleports_list
    root_dict["start"] = start_val
    if project.end is not None:
        root_dict["end"] = _FlowMap(
            {
                "room": project.end.room_id,
                "x": project.end.x,
                "y": project.end.y,
            }
        )
    return root_dict


def serialize_project_to_yaml(project: Project) -> str:
    """Serialize a Project to deterministic YAML v6 text, regenerating glyph tables."""
    payload = _project_to_yaml_dict(project)
    return yaml.dump(
        payload,
        Dumper=CompactYamlDumper,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=10000,
    )


def save_project(project: Project, path: Path) -> None:
    """Save a Project to a .yaml file, normalizing any absolute image/sprite paths to relative."""
    for grp in project.object_groups:
        if grp.image_path:
            ip = Path(grp.image_path)
            if ip.is_absolute():
                grp.image_path = to_relative_posix_path(ip, path)
            else:
                grp.image_path = ip.as_posix()

    if project.settings.enemy_sprites_path:
        ep = Path(project.settings.enemy_sprites_path)
        if ep.is_absolute():
            project.settings.enemy_sprites_path = to_relative_posix_path(ep, path)
        else:
            project.settings.enemy_sprites_path = ep.as_posix()

    yaml_text = serialize_project_to_yaml(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml_text, encoding="utf-8", newline="\n")


def _parse_int(val: Any, field_name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ProjectIOError(f"Expected integer for '{field_name}', got {val!r}.")
    return int(val)


def _normalize_stored_glyphs(
    raw_glyphs: Any,
) -> tuple[list[tuple[Any, ...]] | None, str]:
    """Normalize stored YAML glyphs list (static + dedicated) for comparison."""
    if raw_glyphs is None:
        return None, "stored 'glyphs' table is missing"
    if not isinstance(raw_glyphs, list):
        return None, "stored 'glyphs' field is not a list"

    normalized: list[tuple[Any, ...]] = []
    for idx, entry in enumerate(raw_glyphs):
        if not isinstance(entry, dict):
            return None, f"stored glyphs[{idx}] is not a mapping"
        code = entry.get("code")
        data = entry.get("data")
        if isinstance(code, bool) or not isinstance(code, int) or not isinstance(data, str):
            return None, f"stored glyphs[{idx}] has malformed code/data: {entry!r}"
        data_hex = data.strip().upper()
        if "object" in entry or "cells" in entry or "frames" in entry:
            oid = entry.get("object")
            cells_raw = entry.get("cells")
            frames_raw = entry.get("frames")
            if (
                isinstance(oid, bool)
                or not isinstance(oid, int)
                or not isinstance(cells_raw, list)
                or not cells_raw
                or not isinstance(frames_raw, list)
                or len(frames_raw) < 2
                or not all(isinstance(s, str) for s in frames_raw)
            ):
                return None, f"stored dedicated glyphs[{idx}] has malformed fields: {entry!r}"
            norm_cells: list[tuple[int, int]] = []
            for cell_item in cells_raw:
                if (
                    not isinstance(cell_item, list)
                    or len(cell_item) != 2
                    or any(isinstance(v, bool) or not isinstance(v, int) for v in cell_item)
                ):
                    return None, f"stored dedicated glyphs[{idx}] has malformed cell coord: {entry!r}"
                norm_cells.append((int(cell_item[0]), int(cell_item[1])))
            norm_frames = tuple(s.strip().upper() for s in frames_raw)
            normalized.append((int(code), data_hex, "ded", int(oid), tuple(norm_cells), norm_frames))
        else:
            src = entry.get("src")
            if (
                not isinstance(src, list)
                or len(src) != 2
                or any(isinstance(v, bool) or not isinstance(v, int) for v in src)
            ):
                return None, f"stored static glyphs[{idx}] has malformed fields: {entry!r}"
            normalized.append((int(code), data_hex, "src", (int(src[0]), int(src[1]))))
    return normalized, ""


def _decode_row_entry(
    entry: Any,
    groups_by_name: dict[str, ObjectGroup],
) -> RowAssignment:
    """Decode and validate a single YAML row_groups entry (str or {group, palette})."""
    if isinstance(entry, str):
        if entry == "":
            return RowAssignment("", "")
        grp = groups_by_name.get(entry)
        if grp is None:
            raise ProjectIOError(f"Room row references unknown object group '{entry}'.")
        if not grp.palettes:
            raise ProjectIOError(
                f"Room row references object group '{entry}' which defines no palettes."
            )
        return RowAssignment(entry, grp.default_palette_name)

    if isinstance(entry, dict):
        if "group" not in entry:
            raise ProjectIOError(f"Row assignment mapping missing 'group': {entry!r}.")
        g_name = entry.get("group")
        p_name = entry.get("palette", "")
        if not isinstance(g_name, str) or not isinstance(p_name, str):
            raise ProjectIOError(
                f"Row assignment 'group' and 'palette' must be strings; got {entry!r}."
            )
        if g_name == "":
            return RowAssignment("", p_name)
        grp = groups_by_name.get(g_name)
        if grp is None:
            raise ProjectIOError(f"Room row references unknown object group '{g_name}'.")
        if not grp.palettes:
            raise ProjectIOError(
                f"Room row references object group '{g_name}' which defines no palettes."
            )
        resolved_pal = p_name if p_name else grp.default_palette_name
        if grp.get_named_palette(resolved_pal) is None:
            raise ProjectIOError(
                f"Room row references unknown palette '{resolved_pal}' in group '{g_name}'."
            )
        return RowAssignment(g_name, resolved_pal)

    raise ProjectIOError(f"Invalid room row_groups entry: {entry!r}.")


def deserialize_project_from_yaml(
    text: str,
    base_dir: Path | None = None,
) -> ProjectLoadResult:
    """Deserialize YAML v4 text into a Project, load PNGs, and verify glyph tables."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ProjectIOError(f"Invalid YAML syntax: {exc}") from exc

    if not isinstance(raw, dict):
        raise ProjectIOError("Project YAML root must be a mapping.")

    if "version" not in raw:
        raise UnsupportedVersionError("Project file is missing required 'version' field.")
    version = raw["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version not in SUPPORTED_PROJECT_VERSIONS:
        supported_str = ", ".join(str(v) for v in SUPPORTED_PROJECT_VERSIONS)
        raise UnsupportedVersionError(
            f"Unsupported project version {version!r}; supported versions: {supported_str}."
        )

    settings_raw = raw.get("settings") or {}
    if not isinstance(settings_raw, dict):
        raise ProjectIOError("'settings' must be a mapping.")
    enemy_sprites_raw = settings_raw.get("enemy_sprites")
    enemy_sprites_path = ""
    if enemy_sprites_raw is not None:
        if not isinstance(enemy_sprites_raw, str):
            raise ProjectIOError("'settings.enemy_sprites' must be a string path.")
        enemy_sprites_path = enemy_sprites_raw
    settings = Settings(
        default_palette=Palette.from_dict(settings_raw.get("default_palette")),
        enemy_sprites_path=enemy_sprites_path,
    )

    enemy_sprites_lib: EnemySpriteLibrary | None = None
    enemy_sprites_status: EnemySpritesStatus = "none"
    enemy_sprites_error = ""
    missing_enemy_sprites = ""
    invalid_enemy_sprites: tuple[str, str] | None = None
    if enemy_sprites_path:
        if base_dir is not None:
            resolved_es = resolve_enemy_sprites_path(enemy_sprites_path, base_dir)
            try:
                enemy_sprites_lib = load_enemy_sprites(resolved_es)
                enemy_sprites_status = "ok"
            except EnemySpritesMissingError:
                enemy_sprites_status = "missing"
                missing_enemy_sprites = enemy_sprites_path
            except EnemySpritesLoadError as exc:
                enemy_sprites_status = "invalid"
                enemy_sprites_error = str(exc)
                invalid_enemy_sprites = (enemy_sprites_path, str(exc))
        else:
            enemy_sprites_status = "missing"
            missing_enemy_sprites = enemy_sprites_path

    tags = [str(t) for t in (raw.get("tags") or [])]

    raw_strategies = raw.get("strategies")
    if raw_strategies is None:
        strategies: list[str] = []
    elif isinstance(raw_strategies, list):
        strategies = [str(s) for s in raw_strategies]
    else:
        raise ProjectIOError("'strategies' must be a list.")

    object_groups: list[ObjectGroup] = []
    missing_images: list[tuple[str, str]] = []
    invalid_images: list[tuple[str, str, str]] = []
    stored_glyphs_by_group: dict[str, Any] = {}

    for grp_raw in raw.get("object_groups") or []:
        name = str(grp_raw.get("name", ""))
        image_path = str(grp_raw.get("image", ""))
        pm_raw = grp_raw.get("pixel_mapping", list(DEFAULT_PIXEL_MAPPING))
        if isinstance(pm_raw, (list, tuple)):
            pixel_mapping = tuple(pm_raw)
        else:
            pixel_mapping = ()

        pals_raw = grp_raw.get("palettes")
        if not isinstance(pals_raw, list):
            raise ProjectIOError(
                f"Object group '{name}' must define a 'palettes' list."
            )
        try:
            palettes = [NamedPalette.from_dict(p) for p in pals_raw]
        except ValueError as exc:
            raise ProjectIOError(f"Invalid palette in group '{name}': {exc}") from exc

        image_data = None
        image_status: ImageStatus = "none"
        image_error = ""

        if image_path and base_dir is not None:
            resolved = resolve_image_path(image_path, base_dir)
            try:
                image_data = load_png(resolved)
                image_status = "ok"
            except PngMissingError:
                image_status = "missing"
                missing_images.append((name, image_path))
            except PngLoadError as exc:
                image_status = "invalid"
                image_error = str(exc)
                invalid_images.append((name, image_path, str(exc)))
        elif image_path:
            image_status = "missing"
            missing_images.append((name, image_path))

        stored_glyphs_by_group[name] = grp_raw.get("glyphs")
        object_groups.append(
            ObjectGroup(
                name=name,
                image_path=image_path,
                pixel_mapping=pixel_mapping,  # type: ignore[arg-type]
                palettes=palettes,
                image=image_data,
                image_status=image_status,
                image_error=image_error,
            )
        )

    groups_by_name = {g.name: g for g in object_groups}

    objects: list[GameObject] = []
    stored_frame_data_by_id: dict[int, Any] = {}
    has_frame_data_by_id: dict[int, bool] = {}
    for obj_raw in raw.get("objects") or []:
        oid = _parse_int(obj_raw.get("id"), "objects[].id")
        frames_raw = obj_raw.get("frames")
        if not isinstance(frames_raw, list) or not frames_raw:
            raise ProjectIOError(
                f"Object {oid} is missing required non-empty 'frames' list."
            )
        if len(frames_raw) > MAX_OBJECT_FRAMES:
            raise ProjectIOError(
                f"Object {oid} defines {len(frames_raw)} frames; maximum is {MAX_OBJECT_FRAMES}."
            )
        frames: list[StampRegion] = []
        for f_idx, freg_raw in enumerate(frames_raw):
            if not isinstance(freg_raw, dict):
                raise ProjectIOError(
                    f"Object {oid} frames[{f_idx}] must be a mapping."
                )
            fdur = _parse_int(
                freg_raw.get("duration", 0), f"objects[].frames[{f_idx}].duration"
            )
            if not (0 <= fdur <= MAX_FRAME_DURATION):
                raise ProjectIOError(
                    f"Object {oid} frames[{f_idx}].duration ({fdur}) must be in 0..{MAX_FRAME_DURATION}."
                )
            frames.append(
                StampRegion(
                    x=_parse_int(freg_raw.get("x", 0), f"objects[].frames[{f_idx}].x"),
                    y=_parse_int(freg_raw.get("y", 0), f"objects[].frames[{f_idx}].y"),
                    w=_parse_int(freg_raw.get("w", 1), f"objects[].frames[{f_idx}].w"),
                    h=_parse_int(freg_raw.get("h", 1), f"objects[].frames[{f_idx}].h"),
                    duration=fdur,
                )
            )
        anim_speed = _parse_int(
            obj_raw.get("animation_speed", 0), "objects[].animation_speed"
        )
        if not (0 <= anim_speed <= MAX_ANIMATION_SPEED):
            raise ProjectIOError(
                f"Object {oid} animation_speed ({anim_speed}) must be in 0..{MAX_ANIMATION_SPEED}."
            )
        parsed_groups: list[FrameGroup] = []
        raw_groups = obj_raw.get("groups")
        if raw_groups is not None:
            if not isinstance(raw_groups, list):
                raise ProjectIOError(f"Object {oid} 'groups' must be a list.")
            for g_idx, g_raw in enumerate(raw_groups):
                if not isinstance(g_raw, dict):
                    raise ProjectIOError(
                        f"Object {oid} groups[{g_idx}] must be a mapping."
                    )
                g_first = _parse_int(g_raw.get("first"), f"objects[].groups[{g_idx}].first")
                g_last = _parse_int(g_raw.get("last"), f"objects[].groups[{g_idx}].last")
                g_rep = _parse_int(
                    g_raw.get("repeat", 1), f"objects[].groups[{g_idx}].repeat"
                )
                if not (1 <= g_rep <= MAX_GROUP_REPEAT):
                    raise ProjectIOError(
                        f"Object {oid} groups[{g_idx}].repeat ({g_rep}) must be in 1..{MAX_GROUP_REPEAT}."
                    )
                if g_first < 0 or g_last < 0 or g_first >= len(frames) or g_last >= len(frames):
                    raise ProjectIOError(
                        f"Object {oid} groups[{g_idx}] ({g_first}..{g_last}) out of bounds for {len(frames)} frame(s)."
                    )
                if g_last - g_first + 1 < 2:
                    raise ProjectIOError(
                        f"Object {oid} groups[{g_idx}] ({g_first}..{g_last}) must have at least 2 frames."
                    )
                parsed_groups.append(FrameGroup(first=g_first, last=g_last, repeat=g_rep))
            parsed_groups.sort(key=lambda gr: gr.first)
            for pg, cg in zip(parsed_groups, parsed_groups[1:]):
                if pg.last >= cg.first:
                    raise ProjectIOError(
                        f"Object {oid} has overlapping frame groups ({pg.first}..{pg.last}) and ({cg.first}..{cg.last})."
                    )
        alt_raw = obj_raw.get("alternative")
        alternative = (
            _parse_int(alt_raw, "objects[].alternative") if alt_raw is not None else None
        )
        objects.append(
            GameObject(
                id=oid,
                name=str(obj_raw.get("name", "")),
                group=str(obj_raw.get("group", "")),
                tags=[str(t) for t in (obj_raw.get("tags") or [])],
                non_blockable=bool(obj_raw.get("non-blockable", False)),
                pickable=bool(obj_raw.get("pickable", False)),
                colpf3=bool(obj_raw.get("colpf3", False)),
                frames=frames,
                animation_speed=anim_speed,
                groups=parsed_groups,
                alternative=alternative,
            )
        )

    objects_by_id = {o.id: o for o in objects}

    rooms: list[Room] = []
    for room_raw in raw.get("rooms") or []:
        pos_raw = room_raw.get("pos") or [0, 0]
        if len(pos_raw) != 2:
            raise ProjectIOError(f"Room 'pos' must have 2 elements; got {pos_raw!r}.")
        pos = (_parse_int(pos_raw[0], "rooms[].pos[0]"), _parse_int(pos_raw[1], "rooms[].pos[1]"))

        rg_raw = room_raw.get("row_groups")
        if rg_raw is None:
            row_groups = [RowAssignment("", "")] * ROOM_HEIGHT
        elif isinstance(rg_raw, list):
            if len(rg_raw) == 1:
                row_groups = [_decode_row_entry(rg_raw[0], groups_by_name)] * ROOM_HEIGHT
            elif len(rg_raw) == ROOM_HEIGHT:
                row_groups = [_decode_row_entry(x, groups_by_name) for x in rg_raw]
            else:
                raise ProjectIOError(
                    f"Room 'row_groups' must have 1 or {ROOM_HEIGHT} entries; got {len(rg_raw)}."
                )
        else:
            row_groups = [_decode_row_entry(rg_raw, groups_by_name)] * ROOM_HEIGHT

        compressed_entries: list[CompressedPlacement] = []
        for p_raw in room_raw.get("placed") or []:
            obj_id = _parse_int(p_raw.get("object"), "placed[].object")
            px = _parse_int(p_raw.get("x"), "placed[].x")
            py = _parse_int(p_raw.get("y"), "placed[].y")
            rx = 1
            ry = 1
            if "repeat-xy" in p_raw:
                rxy = p_raw["repeat-xy"]
                if not isinstance(rxy, list) or len(rxy) != 2:
                    raise ProjectIOError(f"Invalid repeat-xy value: {rxy!r}.")
                rx = _parse_int(rxy[0], "placed[].repeat-xy[0]")
                ry = _parse_int(rxy[1], "placed[].repeat-xy[1]")
            elif "repeat-x" in p_raw:
                rx = _parse_int(p_raw["repeat-x"], "placed[].repeat-x")
            elif "repeat-y" in p_raw:
                ry = _parse_int(p_raw["repeat-y"], "placed[].repeat-y")

            if rx < 1 or ry < 1:
                raise ProjectIOError(f"Repeat counts must be >= 1; got ({rx}, {ry}).")

            amount = _parse_int(p_raw.get("amount", 0), "placed[].amount")
            if not (0 <= amount <= MAX_INSTANCE_AMOUNT):
                raise ProjectIOError(
                    f"Placement amount ({amount}) must be in 0..{MAX_INSTANCE_AMOUNT}."
                )

            compressed_entries.append(
                CompressedPlacement(
                    object_id=obj_id,
                    x=px,
                    y=py,
                    repeat_x=rx,
                    repeat_y=ry,
                    amount=amount,
                )
            )

        instances = decompress_placements(compressed_entries, objects_by_id)

        enemy_areas: list[EnemyArea] = []
        raw_areas = room_raw.get("enemy_areas")
        if raw_areas is not None:
            if not isinstance(raw_areas, list):
                raise ProjectIOError(f"Room '{room_raw.get('name', '')}' 'enemy_areas' must be a list.")
            for a_idx, a_raw in enumerate(raw_areas):
                if not isinstance(a_raw, dict):
                    raise ProjectIOError(f"enemy_areas[{a_idx}] must be a mapping.")
                if "name" not in a_raw or not isinstance(a_raw.get("name"), str):
                    raise ProjectIOError(f"enemy_areas[{a_idx}] is missing string 'name'.")
                rows_raw = a_raw.get("rows")
                if not isinstance(rows_raw, list) or len(rows_raw) != 2:
                    raise ProjectIOError(f"enemy_areas[{a_idx}].rows must be a 2-element list.")
                first_row = _parse_int(rows_raw[0], f"enemy_areas[{a_idx}].rows[0]")
                last_row = _parse_int(rows_raw[1], f"enemy_areas[{a_idx}].rows[1]")

                enemies_raw = a_raw.get("enemies")
                if enemies_raw is None:
                    enemies_raw = []
                elif not isinstance(enemies_raw, list):
                    raise ProjectIOError(f"enemy_areas[{a_idx}].enemies must be a list.")
                parsed_enemies: list[EnemyPlacement] = []
                for e_idx, e_raw in enumerate(enemies_raw):
                    if not isinstance(e_raw, dict):
                        raise ProjectIOError(f"enemy_areas[{a_idx}].enemies[{e_idx}] must be a mapping.")
                    sprite_id = _parse_int(
                        e_raw.get("sprite"),
                        f"enemy_areas[{a_idx}].enemies[{e_idx}].sprite",
                    )
                    ex = _parse_int(
                        e_raw.get("x"),
                        f"enemy_areas[{a_idx}].enemies[{e_idx}].x",
                    )
                    if "y" in e_raw:
                        ey = _parse_int(
                            e_raw["y"],
                            f"enemy_areas[{a_idx}].enemies[{e_idx}].y",
                        )
                    else:
                        ey = 0
                    strat_raw = e_raw.get("strategy", "")
                    if not isinstance(strat_raw, str):
                        raise ProjectIOError(
                            f"enemy_areas[{a_idx}].enemies[{e_idx}].strategy must be a string."
                        )
                    if "speed" in e_raw:
                        speed_raw = e_raw["speed"]
                        if not isinstance(speed_raw, str) or speed_raw not in (
                            EnemySpeed.SLOW.value,
                            EnemySpeed.MEDIUM.value,
                            EnemySpeed.FAST.value,
                        ):
                            raise ProjectIOError(
                                f"enemy_areas[{a_idx}].enemies[{e_idx}].speed {speed_raw!r} must be "
                                "'slow', 'medium', or 'fast'."
                            )
                        enemy_speed = EnemySpeed(speed_raw)
                    else:
                        enemy_speed = EnemySpeed.MEDIUM

                    if "pause" in e_raw:
                        pause_int = _parse_int(
                            e_raw["pause"],
                            f"enemy_areas[{a_idx}].enemies[{e_idx}].pause",
                        )
                        if not (0 <= pause_int <= MAX_ENEMY_PAUSE):
                            raise ProjectIOError(
                                f"Enemy pause ({pause_int}) must be in 0..{MAX_ENEMY_PAUSE}."
                            )
                        enemy_pause: int | None = pause_int
                    else:
                        enemy_pause = None

                    colors_raw = e_raw.get("colors")
                    if not isinstance(colors_raw, list) or not colors_raw:
                        raise ProjectIOError(
                            f"enemy_areas[{a_idx}].enemies[{e_idx}].colors must be a non-empty list."
                        )
                    parsed_colors: list[int] = []
                    for c_idx, c_val in enumerate(colors_raw):
                        c_int = _parse_int(
                            c_val,
                            f"enemy_areas[{a_idx}].enemies[{e_idx}].colors[{c_idx}]",
                        )
                        if not (0 <= c_int <= 255):
                            raise ProjectIOError(
                                f"Enemy color byte ({c_int}) must be in 0..255."
                            )
                        parsed_colors.append(c_int)
                    parsed_enemies.append(
                        EnemyPlacement(
                            sprite_id=sprite_id,
                            x=ex,
                            y=ey,
                            strategy=strat_raw,
                            speed=enemy_speed,
                            pause=enemy_pause,
                            colors=parsed_colors,
                        )
                    )
                enemy_areas.append(
                    EnemyArea(
                        name=a_raw["name"],
                        first_row=first_row,
                        last_row=last_row,
                        enemies=parsed_enemies,
                    )
                )

        rooms.append(
            Room(
                id=_parse_int(room_raw.get("id"), "rooms[].id"),
                name=str(room_raw.get("name", "")),
                pos=pos,
                row_groups=row_groups,
                instances=instances,
                enemy_areas=enemy_areas,
            )
        )

    teleports: list[Teleport] = []
    for tp_raw in raw.get("teleports") or []:
        a_raw = tp_raw.get("a") or {}
        b_raw = tp_raw.get("b") or {}
        teleports.append(
            Teleport(
                a=TeleportEndpoint(
                    room_id=_parse_int(a_raw.get("room"), "teleports[].a.room"),
                    x=_parse_int(a_raw.get("x", 0), "teleports[].a.x"),
                    y=_parse_int(a_raw.get("y", 0), "teleports[].a.y"),
                    object_id=_parse_int(a_raw.get("object", 0), "teleports[].a.object"),
                ),
                b=TeleportEndpoint(
                    room_id=_parse_int(b_raw.get("room"), "teleports[].b.room"),
                    x=_parse_int(b_raw.get("x", 0), "teleports[].b.x"),
                    y=_parse_int(b_raw.get("y", 0), "teleports[].b.y"),
                    object_id=_parse_int(b_raw.get("object", 0), "teleports[].b.object"),
                ),
            )
        )

    start_raw = raw.get("start")
    start: StartPosition | None = None
    if start_raw is not None:
        start = StartPosition(
            room_id=_parse_int(start_raw.get("room"), "start.room"),
            x=_parse_int(start_raw.get("x", 0), "start.x"),
            y=_parse_int(start_raw.get("y", 0), "start.y"),
        )

    end_raw = raw.get("end")
    end: EndPosition | None = None
    if end_raw is not None:
        end = EndPosition(
            room_id=_parse_int(end_raw.get("room"), "end.room"),
            x=_parse_int(end_raw.get("x", 0), "end.x"),
            y=_parse_int(end_raw.get("y", 0), "end.y"),
        )

    project = Project(
        version=PROJECT_VERSION,
        settings=settings,
        tags=tags,
        strategies=strategies,
        object_groups=object_groups,
        objects=objects,
        rooms=rooms,
        teleports=teleports,
        start=start,
        end=end,
        enemy_sprites=enemy_sprites_lib,
        enemy_sprites_status=enemy_sprites_status,
        enemy_sprites_error=enemy_sprites_error,
    )

    glyph_table_mismatches: list[tuple[str, str]] = []
    for grp in project.object_groups:
        if grp.image is None or not is_valid_pixel_mapping(grp.pixel_mapping):
            continue
        stored_norm, err_msg = _normalize_stored_glyphs(stored_glyphs_by_group.get(grp.name))
        if stored_norm is None:
            glyph_table_mismatches.append((grp.name, err_msg))
        else:
            derived_norm: list[tuple[Any, ...]] = []
            for entry in grp.glyph_table.entries:
                if entry.is_dedicated:
                    derived_norm.append(
                        (
                            entry.code,
                            entry.data_hex,
                            "ded",
                            entry.object_id,
                            entry.cells,
                            entry.frames_hex,
                        )
                    )
                else:
                    derived_norm.append((entry.code, entry.data_hex, "src", entry.src))
            if stored_norm != derived_norm:
                glyph_table_mismatches.append(
                    (
                        grp.name,
                        f"Stored glyph table ({len(stored_norm)} glyph(s)) does not match "
                        f"PNG-derived table ({len(derived_norm)} glyph(s)).",
                    )
                )

    return ProjectLoadResult(
        project=project,
        missing_images=missing_images,
        invalid_images=invalid_images,
        glyph_table_mismatches=glyph_table_mismatches,
        missing_enemy_sprites=missing_enemy_sprites,
        invalid_enemy_sprites=invalid_enemy_sprites,
    )


def load_project(path: Path) -> ProjectLoadResult:
    """Load a Project from a .yaml file on disk."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProjectIOError(f"Failed to read project file '{path}': {exc}") from exc
    return deserialize_project_from_yaml(text, base_dir=path.resolve().parent)
