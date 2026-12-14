"""Project validation returning structured errors and warnings (Section 3.6)."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal
import unicodedata

from room_editor.model.enemies import (
    ENEMY_AREA_MAX_PLAYERS,
    MAX_ENEMY_PAUSE,
    EnemySpeed,
    is_valid_enemy_pause,
    is_valid_enemy_y,
    is_valid_strategy_name,
    sanitize_strategy_identifier,
)
from room_editor.model.glyphs import (
    MAX_ANIMATION_SPEED,
    MAX_FRAME_DURATION,
    MAX_GLYPHS_PER_GROUP,
    MAX_GROUP_REPEAT,
    MAX_OBJECT_FRAMES,
    is_valid_pixel_mapping,
)
from room_editor.model.graph import (
    compute_edge_passages,
    compute_reachable_rooms,
    get_adjacent_rooms,
)
from room_editor.model.project import (
    MAX_INSTANCE_AMOUNT,
    MAX_OBJECT_CELLS,
    MAX_OBJECTS,
    MAX_ROOMS,
    ROOM_HEIGHT,
    ROOM_PIXEL_WIDTH,
    ROOM_WIDTH,
    GameObject,
    Project,
)

Severity = Literal["error", "warning"]

_POLISH_TRANS = str.maketrans(
    {
        "ą": "a",
        "ć": "c",
        "ę": "e",
        "ł": "l",
        "ń": "n",
        "ó": "o",
        "ś": "s",
        "ź": "z",
        "ż": "z",
        "Ą": "A",
        "Ć": "C",
        "Ę": "E",
        "Ł": "L",
        "Ń": "N",
        "Ó": "O",
        "Ś": "S",
        "Ź": "Z",
        "Ż": "Z",
    }
)


def sanitize_identifier(name: str, *, upper: bool = True) -> str:
    """Convert a project identifier to an ASCII MADS-safe symbol fragment.

    Matches `scripts/rooms_compile.py:sanitize_identifier` exactly.
    """
    text = name.strip().translate(_POLISH_TRANS)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    if not text:
        text = "UNNAMED"
    if text[0].isdigit():
        text = f"_{text}"
    return text.upper() if upper else text.lower()


def object_symbol(group: str, name: str) -> str:
    """Return the sanitized uppercase `<GROUP>_<NAME>` symbol stem for an object."""
    return f"{sanitize_identifier(group, upper=True)}_{sanitize_identifier(name, upper=True)}"


def _obj_label(obj: GameObject) -> str:
    return f"{obj.group}/{obj.name}" if obj.group else obj.name


@dataclass(frozen=True)
class ValidationIssue:
    """A single validation error or warning with navigation metadata."""

    severity: Severity
    code: str
    message: str
    target_type: str = "project"
    target_id: int | str | None = None
    x: int | None = None
    y: int | None = None


def validate_project(project: Project) -> list[ValidationIssue]:
    """Validate project integrity and return errors followed by warnings."""
    project.resolve_row_assignments()
    project.rebuild_glyph_tables()
    issues: list[ValidationIssue] = []

    # --- Project-level limits ---
    if len(project.rooms) > MAX_ROOMS:
        issues.append(
            ValidationIssue(
                severity="error",
                code="TOO_MANY_ROOMS",
                message=f"Project has {len(project.rooms)} rooms; maximum is {MAX_ROOMS}.",
                target_type="project",
            )
        )
    if len(project.objects) > MAX_OBJECTS:
        issues.append(
            ValidationIssue(
                severity="error",
                code="TOO_MANY_OBJECTS",
                message=f"Project has {len(project.objects)} objects; maximum is {MAX_OBJECTS}.",
                target_type="project",
            )
        )

    # --- Enemy sprites file & movement strategies ---
    if project.enemy_sprites_status == "invalid":
        issues.append(
            ValidationIssue(
                severity="error",
                code="ENEMY_SPRITES_INVALID",
                message=(
                    f"Enemy sprites file '{project.settings.enemy_sprites_path}' is invalid: "
                    f"{project.enemy_sprites_error or 'validation failed'}."
                ),
                target_type="settings",
                target_id="enemy_sprites",
            )
        )
    elif project.enemy_sprites_status == "missing":
        issues.append(
            ValidationIssue(
                severity="warning",
                code="ENEMY_SPRITES_MISSING",
                message=(
                    f"Enemy sprites file is missing on disk: '{project.settings.enemy_sprites_path}'."
                ),
                target_type="settings",
                target_id="enemy_sprites",
            )
        )

    valid_strategies: set[str] = set()
    seen_strat_lower: set[str] = set()
    seen_strat_idents: set[str] = set()
    for strat in project.strategies:
        if not is_valid_strategy_name(strat):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_STRATEGY_NAME",
                    message=f"Movement strategy '{strat}' is empty or produces no valid identifier.",
                    target_type="settings",
                    target_id=strat,
                )
            )
            continue
        low = strat.strip().lower()
        ident = sanitize_strategy_identifier(strat)
        if low in seen_strat_lower or ident in seen_strat_idents:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DUPLICATE_STRATEGY_NAME",
                    message=f"Duplicate movement strategy name '{strat}' (identifier '{ident}').",
                    target_type="settings",
                    target_id=strat,
                )
            )
        else:
            seen_strat_lower.add(low)
            seen_strat_idents.add(ident)
            valid_strategies.add(strat)

    # --- Object groups ---
    seen_group_names: set[str] = set()
    groups_by_name = {}
    for grp in project.object_groups:
        if not grp.name.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="EMPTY_GROUP_NAME",
                    message="Object group has an empty name.",
                    target_type="group",
                    target_id=grp.name,
                )
            )
        elif grp.name in seen_group_names:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DUPLICATE_GROUP_NAME",
                    message=f"Duplicate object group name '{grp.name}'.",
                    target_type="group",
                    target_id=grp.name,
                )
            )
        else:
            seen_group_names.add(grp.name)
            groups_by_name[grp.name] = grp

        if not grp.palettes:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="GROUP_NO_PALETTES",
                    message=f"Object group '{grp.name}' must have at least one palette.",
                    target_type="group",
                    target_id=grp.name,
                )
            )
        else:
            seen_pal_names: set[str] = set()
            for pal in grp.palettes:
                if not pal.name.strip():
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="EMPTY_PALETTE_NAME",
                            message=f"Object group '{grp.name}' has a palette with an empty name.",
                            target_type="group",
                            target_id=grp.name,
                        )
                    )
                elif pal.name in seen_pal_names:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="DUPLICATE_PALETTE_NAME",
                            message=(
                                f"Object group '{grp.name}' has duplicate palette name '{pal.name}'."
                            ),
                            target_type="group",
                            target_id=grp.name,
                        )
                    )
                else:
                    seen_pal_names.add(pal.name)

        if not is_valid_pixel_mapping(grp.pixel_mapping):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="GROUP_INVALID_PIXEL_MAPPING",
                    message=(
                        f"Object group '{grp.name}' has invalid pixel mapping {grp.pixel_mapping!r}; "
                        "must be a permutation of (0, 1, 2, 3)."
                    ),
                    target_type="group",
                    target_id=grp.name,
                )
            )

        if grp.image is None:
            if grp.image_status == "invalid":
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="GROUP_INVALID_IMAGE",
                        message=(
                            f"Object group '{grp.name}' has invalid PNG '{grp.image_path}': "
                            f"{grp.image_error or 'validation failed'}."
                        ),
                        target_type="group",
                        target_id=grp.name,
                    )
                )
            elif grp.image_status == "missing":
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="GROUP_IMAGE_MISSING",
                        message=(
                            f"Object group '{grp.name}' PNG file is missing on disk: '{grp.image_path}'."
                        ),
                        target_type="group",
                        target_id=grp.name,
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="GROUP_NO_IMAGE",
                        message=f"Object group '{grp.name}' has no PNG image assigned.",
                        target_type="group",
                        target_id=grp.name,
                    )
                )
        elif (
            grp.glyph_analysis is not None
            and grp.glyph_analysis.total_unique_needed > MAX_GLYPHS_PER_GROUP
        ):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="GROUP_GLYPH_LIMIT_EXCEEDED",
                    message=(
                        f"Object group '{grp.name}' requires {grp.glyph_analysis.total_unique_needed} "
                        f"unique non-empty glyphs; maximum is {MAX_GLYPHS_PER_GROUP}."
                    ),
                    target_type="group",
                    target_id=grp.name,
                )
            )

    # --- Objects ---
    seen_obj_ids: set[int] = set()
    seen_obj_names: set[tuple[str, str]] = set()
    seen_obj_symbols: dict[str, tuple[str, str, int]] = {}
    objects_by_id = {}
    for obj in project.objects:
        olabel = _obj_label(obj)
        if not (1 <= obj.id <= MAX_OBJECTS):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_OBJECT_ID",
                    message=f"Object '{olabel}' has invalid ID {obj.id} (must be 1..{MAX_OBJECTS}).",
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif obj.id in seen_obj_ids:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DUPLICATE_OBJECT_ID",
                    message=f"Duplicate object ID {obj.id} ('{olabel}').",
                    target_type="object",
                    target_id=obj.id,
                )
            )
        else:
            seen_obj_ids.add(obj.id)
            objects_by_id[obj.id] = obj

        stripped_name = obj.name.strip()
        stripped_group = obj.group.strip()
        if not stripped_name:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="EMPTY_OBJECT_NAME",
                    message=f"Object ID {obj.id} has an empty name.",
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif (obj.group, obj.name) in seen_obj_names:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DUPLICATE_OBJECT_NAME",
                    message=f"Duplicate object name '{obj.name}' in group '{obj.group}'.",
                    target_type="object",
                    target_id=obj.id,
                )
            )
        else:
            seen_obj_names.add((obj.group, obj.name))
            if stripped_group:
                sym = object_symbol(stripped_group, stripped_name)
                if sym in seen_obj_symbols:
                    prev_grp, prev_name, prev_id = seen_obj_symbols[sym]
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="DUPLICATE_OBJECT_SYMBOL",
                            message=(
                                f"Duplicate compiled object symbol 'OBJ_{sym}': "
                                f"'{prev_grp}/{prev_name}' (ID {prev_id}) collides with "
                                f"'{olabel}' (ID {obj.id})."
                            ),
                            target_type="object",
                            target_id=obj.id,
                        )
                    )
                else:
                    seen_obj_symbols[sym] = (obj.group, obj.name, obj.id)

        if len(obj.frames) < 1 or len(obj.frames) > MAX_OBJECT_FRAMES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="OBJECT_INVALID_FRAME_COUNT",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) has {len(obj.frames)} frame(s); "
                        f"must be 1..{MAX_OBJECT_FRAMES}."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        if not (0 <= obj.animation_speed <= MAX_ANIMATION_SPEED):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="OBJECT_INVALID_ANIMATION_SPEED",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) has invalid animation_speed "
                        f"{obj.animation_speed} (must be 0..{MAX_ANIMATION_SPEED})."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        for f_idx, freg in enumerate(obj.frames):
            if not (0 <= freg.duration <= MAX_FRAME_DURATION):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_INVALID_FRAME_DURATION",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) frame {f_idx} has invalid duration "
                            f"{freg.duration} (must be 0..{MAX_FRAME_DURATION})."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
        if obj.w < 1 or obj.h < 1 or obj.w * obj.h > MAX_OBJECT_CELLS:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="OBJECT_TOO_MANY_CELLS",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) has size {obj.w}x{obj.h} "
                        f"({obj.w * obj.h} cells); must be 1..{MAX_OBJECT_CELLS}."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        if len(obj.frames) > 1 and any((f.w, f.h) != (obj.w, obj.h) for f in obj.frames[1:]):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="OBJECT_FRAME_SIZE_MISMATCH",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) has frames whose dimensions "
                        f"differ from frame 0 ({obj.w}x{obj.h})."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )

        if obj.animation_speed > 0 and len(obj.frames) == 1:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="ANIM_SPEED_SINGLE_FRAME",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) has animation_speed={obj.animation_speed} "
                        "with only 1 frame (no animation effect)."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif obj.animation_speed == 0 and len(obj.frames) > 1:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="ANIM_FRAMES_SPEED_ZERO",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) has {len(obj.frames)} frames with "
                        "animation_speed=0 (extra frames are unused)."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        if obj.animation_speed == 0 and any(f.duration > 0 for f in obj.frames):
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="ANIM_FRAME_DURATION_SPEED_ZERO",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) has frame duration override(s) > 0 "
                        "with animation_speed=0 (ignored)."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )

        sorted_groups = sorted(obj.groups, key=lambda gr: (gr.first, gr.last))
        for grp_item in sorted_groups:
            if not (1 <= grp_item.repeat <= MAX_GROUP_REPEAT):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_INVALID_GROUP_REPEAT",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) frame group ({grp_item.first}..{grp_item.last}) "
                            f"has invalid repeat {grp_item.repeat} (must be 1..{MAX_GROUP_REPEAT})."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
            if grp_item.last - grp_item.first + 1 < 2:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_GROUP_TOO_SHORT",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) frame group ({grp_item.first}..{grp_item.last}) "
                            "must cover at least 2 consecutive frames."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
            if (
                grp_item.first < 0
                or grp_item.last < 0
                or grp_item.first >= len(obj.frames)
                or grp_item.last >= len(obj.frames)
            ):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_GROUP_OUT_OF_BOUNDS",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) frame group ({grp_item.first}..{grp_item.last}) "
                            f"is outside frame range 0..{len(obj.frames) - 1}."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
            if grp_item.repeat == 1:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="ANIM_GROUP_REPEAT_ONE",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) frame group ({grp_item.first}..{grp_item.last}) "
                            "has repeat=1 (no repetition)."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
        for prev_g, cur_g in zip(sorted_groups, sorted_groups[1:]):
            if prev_g.last >= cur_g.first:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_OVERLAPPING_GROUPS",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) has overlapping/nested frame groups "
                            f"({prev_g.first}..{prev_g.last}) and ({cur_g.first}..{cur_g.last})."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
                break
        if obj.groups and not obj.is_animated:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="ANIM_GROUPS_NOT_ANIMATED",
                    message=(
                        f"Object '{obj.name}' (ID {obj.id}) defines frame group(s) while not animated "
                        "(requires >= 2 frames and animation_speed > 0; ignored)."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )

        grp = groups_by_name.get(obj.group)
        if grp is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="OBJECT_MISSING_GROUP",
                    message=f"Object '{obj.name}' (ID {obj.id}) has missing or unknown group '{obj.group}'.",
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif grp.image is not None and grp.glyph_analysis is not None:
            analysis = grp.glyph_analysis
            if obj.id in analysis.invalid_region_object_ids and 1 <= obj.cell_count <= MAX_OBJECT_CELLS:
                bad_frames = [
                    idx
                    for idx, f in enumerate(obj.frames)
                    if not f.is_within_image(grp.image)
                ]
                f_idx = bad_frames[0] if bad_frames else 0
                bad_reg = obj.frames[f_idx] if f_idx < len(obj.frames) else obj.region
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_REGION_OUT_OF_IMAGE",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) frame {f_idx} region "
                            f"({bad_reg.x}, {bad_reg.y}) {bad_reg.w}x{bad_reg.h} "
                            f"lies outside group '{grp.name}' image "
                            f"({grp.image.glyph_cols}x{grp.image.glyph_rows} glyphs)."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
            if obj.id in analysis.empty_object_ids:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_EMPTY",
                        message=f"Object '{obj.name}' (ID {obj.id}) contains only empty (00) glyphs.",
                        target_type="object",
                        target_id=obj.id,
                    )
                )
            if obj.id in analysis.overflow_object_ids:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="OBJECT_EXCEEDS_GLYPH_LIMIT",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) exceeds the {MAX_GLYPHS_PER_GROUP}-glyph "
                            f"limit for group '{grp.name}'."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
            if obj.id in analysis.colpf3_no_effect_object_ids:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="OBJECT_COLPF3_NO_EFFECT",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) has COLPF3 enabled, "
                            "but none of its glyphs use pixel value 11 (COLPF2/COLPF3)."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )
            if obj.id in analysis.no_varying_cells_object_ids:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="ANIM_NO_VARYING_CELLS",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}): animated object without any varying cell "
                            "(all frames identical)."
                        ),
                        target_type="object",
                        target_id=obj.id,
                    )
                )

    for obj in project.objects:
        if obj.alternative is None:
            continue
        olabel = _obj_label(obj)
        alt_obj = objects_by_id.get(obj.alternative)
        if alt_obj is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_OBJECT_ALTERNATIVE",
                    message=(
                        f"Object '{olabel}' (ID {obj.id}) references unknown "
                        f"alternative object ID {obj.alternative}."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif alt_obj.id == obj.id:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_OBJECT_ALTERNATIVE",
                    message=f"Object '{olabel}' (ID {obj.id}) cannot be its own alternative.",
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif alt_obj.group != obj.group:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_OBJECT_ALTERNATIVE",
                    message=(
                        f"Object '{olabel}' (ID {obj.id}) group '{obj.group}' does not match "
                        f"alternative '{_obj_label(alt_obj)}' (ID {alt_obj.id}) group '{alt_obj.group}'."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif (alt_obj.w, alt_obj.h) != (obj.w, obj.h):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_OBJECT_ALTERNATIVE",
                    message=(
                        f"Object '{olabel}' (ID {obj.id}) size {obj.w}×{obj.h} does not match "
                        f"alternative '{_obj_label(alt_obj)}' (ID {alt_obj.id}) size {alt_obj.w}×{alt_obj.h}."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )
        elif set(alt_obj.tags) != set(obj.tags):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_OBJECT_ALTERNATIVE",
                    message=(
                        f"Object '{olabel}' (ID {obj.id}) tags {obj.tags} do not match "
                        f"alternative '{_obj_label(alt_obj)}' (ID {alt_obj.id}) tags {alt_obj.tags}."
                    ),
                    target_type="object",
                    target_id=obj.id,
                )
            )

    # --- Rooms ---
    seen_room_ids: set[int] = set()
    seen_room_names: set[str] = set()
    seen_room_pos: dict[tuple[int, int], int] = {}
    rooms_by_id = {}
    used_object_ids: set[int] = set()
    used_group_names: set[str] = {o.group for o in project.objects if o.group in groups_by_name}
    used_palettes: set[tuple[str, str]] = set()
    used_strategies: set[str] = set()

    for room in project.rooms:
        if not (1 <= room.id <= MAX_ROOMS):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="INVALID_ROOM_ID",
                    message=f"Room '{room.name}' has invalid ID {room.id} (must be 1..{MAX_ROOMS}).",
                    target_type="room",
                    target_id=room.id,
                )
            )
        elif room.id in seen_room_ids:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DUPLICATE_ROOM_ID",
                    message=f"Duplicate room ID {room.id} ('{room.name}').",
                    target_type="room",
                    target_id=room.id,
                )
            )
        else:
            seen_room_ids.add(room.id)
            rooms_by_id[room.id] = room

        if not room.name.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="EMPTY_ROOM_NAME",
                    message=f"Room ID {room.id} has an empty name.",
                    target_type="room",
                    target_id=room.id,
                )
            )
        elif room.name in seen_room_names:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DUPLICATE_ROOM_NAME",
                    message=f"Duplicate room name '{room.name}'.",
                    target_type="room",
                    target_id=room.id,
                )
            )
        else:
            seen_room_names.add(room.name)

        if room.pos in seen_room_pos:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DUPLICATE_ROOM_POS",
                    message=(
                        f"Room '{room.name}' (ID {room.id}) overlaps room ID {seen_room_pos[room.pos]} "
                        f"at canvas cell {room.pos}."
                    ),
                    target_type="room",
                    target_id=room.id,
                )
            )
        else:
            seen_room_pos[room.pos] = room.id

        # Row groups and row palettes
        invalid_rows: list[int] = []
        invalid_pal_rows: list[int] = []
        for r_idx, ra in enumerate(room.row_groups):
            row_grp = groups_by_name.get(ra.group)
            if row_grp is None:
                invalid_rows.append(r_idx)
            else:
                used_group_names.add(ra.group)
                if row_grp.palettes:
                    pal_name = ra.palette if ra.palette else row_grp.default_palette_name
                    if row_grp.get_named_palette(pal_name) is None:
                        invalid_pal_rows.append(r_idx)
                    else:
                        used_palettes.add((ra.group, pal_name))
        if invalid_rows:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="ROOM_INVALID_ROW_GROUP",
                    message=(
                        f"Room '{room.name}' (ID {room.id}) has unassigned/unknown group on row(s) "
                        f"{invalid_rows[0]}..{invalid_rows[-1]}."
                    ),
                    target_type="room",
                    target_id=room.id,
                    y=invalid_rows[0],
                )
            )
        if invalid_pal_rows:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="ROOM_INVALID_ROW_PALETTE",
                    message=(
                        f"Room '{room.name}' (ID {room.id}) references unknown palette on row(s) "
                        f"{invalid_pal_rows[0]}..{invalid_pal_rows[-1]}."
                    ),
                    target_type="room",
                    target_id=room.id,
                    y=invalid_pal_rows[0],
                )
            )

        # Instances: unknown object, bounds, blockable-only overlap, row-group mismatch
        occupied_blockable: dict[tuple[int, int], int] = {}
        mismatch_reported: set[tuple[int, int, int]] = set()
        for inst in room.instances:
            used_object_ids.add(inst.object_id)
            obj = objects_by_id.get(inst.object_id)
            if obj is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="INSTANCE_UNKNOWN_OBJECT",
                        message=(
                            f"Room '{room.name}' (ID {room.id}) references unknown object ID "
                            f"{inst.object_id} at ({inst.x}, {inst.y})."
                        ),
                        target_type="room",
                        target_id=room.id,
                        x=inst.x,
                        y=inst.y,
                    )
                )
                continue

            if not (0 <= inst.amount <= MAX_INSTANCE_AMOUNT):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="INSTANCE_INVALID_AMOUNT",
                        message=(
                            f"Object '{obj.name}' (ID {obj.id}) at ({inst.x}, {inst.y}) in room '{room.name}' "
                            f"has invalid amount {inst.amount} (must be 0..{MAX_INSTANCE_AMOUNT})."
                        ),
                        target_type="room",
                        target_id=room.id,
                        x=inst.x,
                        y=inst.y,
                    )
                )
            elif inst.amount > 0 and not obj.pickable:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="INSTANCE_AMOUNT_NOT_PICKABLE",
                        message=(
                            f"Non-pickable object '{obj.name}' (ID {obj.id}) at ({inst.x}, {inst.y}) "
                            f"in room '{room.name}' cannot have amount {inst.amount}."
                        ),
                        target_type="room",
                        target_id=room.id,
                        x=inst.x,
                        y=inst.y,
                    )
                )

            if (
                inst.x < 0
                or inst.y < 0
                or inst.x + obj.w > ROOM_WIDTH
                or inst.y + obj.h > ROOM_HEIGHT
            ):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="INSTANCE_OUT_OF_BOUNDS",
                        message=(
                            f"Object '{obj.name}' at ({inst.x}, {inst.y}) in room '{room.name}' "
                            f"extends beyond {ROOM_WIDTH}x{ROOM_HEIGHT}."
                        ),
                        target_type="room",
                        target_id=room.id,
                        x=inst.x,
                        y=inst.y,
                    )
                )

            offsets = obj.occupied_offsets()
            for dx, dy in offsets:
                cx = inst.x + dx
                cy = inst.y + dy
                if 0 <= cx < ROOM_WIDTH and 0 <= cy < ROOM_HEIGHT:
                    if not obj.non_blockable:
                        if (cx, cy) in occupied_blockable:
                            issues.append(
                                ValidationIssue(
                                    severity="error",
                                    code="INSTANCE_OVERLAP",
                                    message=(
                                        f"Overlapping blockable object instances at ({cx}, {cy}) in room '{room.name}' "
                                        f"(objects {occupied_blockable[(cx, cy)]} and {obj.id})."
                                    ),
                                    target_type="room",
                                    target_id=room.id,
                                    x=cx,
                                    y=cy,
                                )
                            )
                        else:
                            occupied_blockable[(cx, cy)] = obj.id

                    row_ra = room.row_groups[cy]
                    if (
                        row_ra.group in groups_by_name
                        and obj.group in groups_by_name
                        and row_ra.group != obj.group
                        and (obj.id, inst.x, cy) not in mismatch_reported
                    ):
                        mismatch_reported.add((obj.id, inst.x, cy))
                        if obj.is_animated:
                            issues.append(
                                ValidationIssue(
                                    severity="error",
                                    code="ANIMATED_OBJECT_ROW_GROUP_MISMATCH",
                                    message=(
                                        f"Animated object '{obj.name}' (group '{obj.group}') in room '{room.name}' "
                                        f"at row {cy} uses incompatible row group '{row_ra.group}'."
                                    ),
                                    target_type="room",
                                    target_id=room.id,
                                    x=inst.x,
                                    y=cy,
                                )
                            )
                        else:
                            issues.append(
                                ValidationIssue(
                                    severity="warning",
                                    code="OBJECT_ROW_GROUP_MISMATCH",
                                    message=(
                                        f"Object '{obj.name}' (group '{obj.group}') in room '{room.name}' "
                                        f"at row {cy} uses row group '{row_ra.group}'."
                                    ),
                                    target_type="room",
                                    target_id=room.id,
                                    x=inst.x,
                                    y=cy,
                                )
                            )

            # Also check animated object rows if offsets was empty (e.g., invalid/overflowing object)
            if obj.is_animated and not offsets:
                for dy in range(obj.h):
                    cy = inst.y + dy
                    if 0 <= cy < ROOM_HEIGHT:
                        row_ra = room.row_groups[cy]
                        if (
                            row_ra.group in groups_by_name
                            and obj.group in groups_by_name
                            and row_ra.group != obj.group
                            and (obj.id, inst.x, cy) not in mismatch_reported
                        ):
                            mismatch_reported.add((obj.id, inst.x, cy))
                            issues.append(
                                ValidationIssue(
                                    severity="error",
                                    code="ANIMATED_OBJECT_ROW_GROUP_MISMATCH",
                                    message=(
                                        f"Animated object '{obj.name}' (group '{obj.group}') in room '{room.name}' "
                                        f"at row {cy} uses incompatible row group '{row_ra.group}'."
                                    ),
                                    target_type="room",
                                    target_id=room.id,
                                    x=inst.x,
                                    y=cy,
                                )
                            )

        # Informational warning: non-blockable instance completely hidden by other instances
        _, sources = project.compose_room_with_sources(room)
        visible_indices = {
            src for row in sources for src in row if src is not None
        }
        for inst_idx, inst in enumerate(room.instances):
            obj = objects_by_id.get(inst.object_id)
            if obj is None or not obj.non_blockable:
                continue
            has_in_bounds_char = any(
                0 <= inst.x + dx < ROOM_WIDTH and 0 <= inst.y + dy < ROOM_HEIGHT
                for dx, dy in obj.occupied_offsets()
            )
            if has_in_bounds_char and inst_idx not in visible_indices:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="HIDDEN_NON_BLOCKABLE_INSTANCE",
                        message=(
                            f"Non-blockable object '{obj.name}' at ({inst.x}, {inst.y}) in room "
                            f"'{room.name}' is completely hidden by other instances."
                        ),
                        target_type="room",
                        target_id=room.id,
                        x=inst.x,
                        y=inst.y,
                    )
                )

        # Enemy areas
        seen_area_names: set[str] = set()
        valid_row_areas = []
        for area in room.enemy_areas:
            safe_y = max(0, min(ROOM_HEIGHT - 1, area.first_row))
            if not area.name.strip():
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="ENEMY_AREA_EMPTY_NAME",
                        message=f"Room '{room.name}' (ID {room.id}) has an enemy area with an empty name.",
                        target_type="room",
                        target_id=room.id,
                        y=safe_y,
                    )
                )
            elif area.name in seen_area_names:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="ENEMY_AREA_DUPLICATE_NAME",
                        message=(
                            f"Room '{room.name}' (ID {room.id}) has duplicate enemy area name '{area.name}'."
                        ),
                        target_type="room",
                        target_id=room.id,
                        y=safe_y,
                    )
                )
            else:
                seen_area_names.add(area.name)

            rows_valid = (
                0 <= area.first_row < ROOM_HEIGHT
                and 0 <= area.last_row < ROOM_HEIGHT
                and area.first_row <= area.last_row
            )
            if not rows_valid:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="ENEMY_AREA_INVALID_ROWS",
                        message=(
                            f"Enemy area '{area.name}' in room '{room.name}' has invalid rows "
                            f"[{area.first_row}..{area.last_row}] (must be 0..{ROOM_HEIGHT - 1} with first <= last)."
                        ),
                        target_type="room",
                        target_id=room.id,
                        y=safe_y,
                    )
                )
            else:
                valid_row_areas.append(area)

            if not area.enemies:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="ENEMY_AREA_EMPTY",
                        message=f"Enemy area '{area.name}' in room '{room.name}' has no enemies.",
                        target_type="room",
                        target_id=room.id,
                        y=safe_y,
                    )
                )

            players = area.players_used(project.enemy_sprites)
            if players > ENEMY_AREA_MAX_PLAYERS:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="ENEMY_AREA_BUDGET_EXCEEDED",
                        message=(
                            f"Enemy area '{area.name}' in room '{room.name}' uses {players} hardware players "
                            f"(maximum is {ENEMY_AREA_MAX_PLAYERS})."
                        ),
                        target_type="room",
                        target_id=room.id,
                        y=safe_y,
                    )
                )

            for enemy in area.enemies:
                y_bad_type_or_neg = (
                    isinstance(enemy.y, bool) or not isinstance(enemy.y, int) or enemy.y < 0
                )
                if y_bad_type_or_neg or (rows_valid and not is_valid_enemy_y(enemy.y, area)):
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="ENEMY_Y_OUT_OF_BOUNDS",
                            message=(
                                f"Enemy in area '{area.name}' (room '{room.name}') has invalid y={enemy.y!r}; "
                                f"must be an integer in 0..{area.max_enemy_y}."
                            ),
                            target_type="room",
                            target_id=room.id,
                            y=safe_y,
                        )
                    )
                if not isinstance(enemy.speed, EnemySpeed) and enemy.speed not in (
                    EnemySpeed.SLOW.value,
                    EnemySpeed.MEDIUM.value,
                    EnemySpeed.FAST.value,
                ):
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="ENEMY_INVALID_SPEED",
                            message=(
                                f"Enemy in area '{area.name}' (room '{room.name}') has invalid "
                                f"speed {enemy.speed!r} (must be slow, medium, or fast)."
                            ),
                            target_type="room",
                            target_id=room.id,
                            y=safe_y,
                        )
                    )
                if enemy.pause is not None and not is_valid_enemy_pause(enemy.pause):
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="ENEMY_INVALID_PAUSE",
                            message=(
                                f"Enemy in area '{area.name}' (room '{room.name}') has invalid "
                                f"pause {enemy.pause!r} (must be an integer in 0..{MAX_ENEMY_PAUSE})."
                            ),
                            target_type="room",
                            target_id=room.id,
                            y=safe_y,
                        )
                    )
                if enemy.strategy:
                    if enemy.strategy in valid_strategies:
                        used_strategies.add(enemy.strategy)
                    else:
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                code="ENEMY_UNKNOWN_STRATEGY",
                                message=(
                                    f"Enemy in area '{area.name}' (room '{room.name}') references "
                                    f"unknown strategy '{enemy.strategy}'."
                                ),
                                target_type="room",
                                target_id=room.id,
                                y=safe_y,
                            )
                        )

                sdef = project.get_enemy_sprite(enemy.sprite_id)
                if sdef is None:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="ENEMY_UNKNOWN_SPRITE",
                            message=(
                                f"Enemy in area '{area.name}' (room '{room.name}') references "
                                f"unknown sprite ID {enemy.sprite_id}."
                            ),
                            target_type="room",
                            target_id=room.id,
                            y=safe_y,
                        )
                    )
                    if not (0 <= enemy.x < ROOM_PIXEL_WIDTH):
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                code="ENEMY_X_OUT_OF_BOUNDS",
                                message=(
                                    f"Enemy (sprite {enemy.sprite_id}) in area '{area.name}' (room '{room.name}') "
                                    f"has x={enemy.x} outside 0..{ROOM_PIXEL_WIDTH - 1}."
                                ),
                                target_type="room",
                                target_id=room.id,
                                y=safe_y,
                            )
                        )
                else:
                    if not (0 <= enemy.x <= sdef.max_x):
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                code="ENEMY_X_OUT_OF_BOUNDS",
                                message=(
                                    f"Enemy '{sdef.name}' (ID {sdef.id}) in area '{area.name}' (room '{room.name}') "
                                    f"has x={enemy.x} outside 0..{sdef.max_x}."
                                ),
                                target_type="room",
                                target_id=room.id,
                                y=safe_y,
                            )
                        )
                    if len(enemy.colors) != sdef.players_used:
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                code="ENEMY_INVALID_COLORS",
                                message=(
                                    f"Enemy '{sdef.name}' (ID {sdef.id}) in area '{area.name}' (room '{room.name}') "
                                    f"has {len(enemy.colors)} color(s); expected {sdef.players_used}."
                                ),
                                target_type="room",
                                target_id=room.id,
                                y=safe_y,
                            )
                        )

        sorted_areas = sorted(valid_row_areas, key=lambda a: (a.first_row, a.last_row, a.name))
        for prev_a, cur_a in zip(sorted_areas, sorted_areas[1:]):
            if prev_a.overlaps_rows(cur_a.first_row, cur_a.last_row):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="ENEMY_AREA_OVERLAP",
                        message=(
                            f"Enemy areas '{prev_a.name}' ({prev_a.first_row}..{prev_a.last_row}) and "
                            f"'{cur_a.name}' ({cur_a.first_row}..{cur_a.last_row}) overlap in room '{room.name}'."
                        ),
                        target_type="room",
                        target_id=room.id,
                        y=cur_a.first_row,
                    )
                )

    # --- Start position ---
    if project.start is None:
        issues.append(
            ValidationIssue(
                severity="error",
                code="NO_START_ROOM",
                message="Project has no hero start position defined.",
                target_type="start",
            )
        )
    else:
        start_room = rooms_by_id.get(project.start.room_id)
        if start_room is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="NO_START_ROOM",
                    message=f"Start position references non-existent room ID {project.start.room_id}.",
                    target_type="start",
                    target_id=project.start.room_id,
                )
            )
        if not (0 <= project.start.x < ROOM_WIDTH and 0 <= project.start.y < ROOM_HEIGHT):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="START_OUT_OF_BOUNDS",
                    message=(
                        f"Start position ({project.start.x}, {project.start.y}) is outside "
                        f"{ROOM_WIDTH}x{ROOM_HEIGHT}."
                    ),
                    target_type="start",
                    target_id=project.start.room_id,
                    x=project.start.x,
                    y=project.start.y,
                )
            )

    # --- End position (optional) ---
    if project.end is not None:
        end_room = rooms_by_id.get(project.end.room_id)
        if end_room is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="END_ROOM_MISSING",
                    message=f"End position references non-existent room ID {project.end.room_id}.",
                    target_type="end",
                    target_id=project.end.room_id,
                )
            )
        if not (0 <= project.end.x < ROOM_WIDTH and 0 <= project.end.y < ROOM_HEIGHT):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="END_OUT_OF_BOUNDS",
                    message=(
                        f"End position ({project.end.x}, {project.end.y}) is outside "
                        f"{ROOM_WIDTH}x{ROOM_HEIGHT}."
                    ),
                    target_type="end",
                    target_id=project.end.room_id,
                    x=project.end.x,
                    y=project.end.y,
                )
            )
        if (
            project.start is not None
            and project.end.room_id == project.start.room_id
            and project.end.x == project.start.x
            and project.end.y == project.start.y
        ):
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="END_EQUALS_START",
                    message=(
                        f"End position ({project.end.x}, {project.end.y}) in room "
                        f"{project.end.room_id} matches the hero start position."
                    ),
                    target_type="end",
                    target_id=project.end.room_id,
                    x=project.end.x,
                    y=project.end.y,
                )
            )

    # --- Teleports ---
    for idx, tp in enumerate(project.teleports):
        if tp.a == tp.b:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="TELEPORT_SAME_ENDPOINT",
                    message=f"Teleport #{idx + 1} connects an object instance to itself.",
                    target_type="teleport",
                    target_id=idx,
                )
            )
        for label, ep in (("A", tp.a), ("B", tp.b)):
            room = rooms_by_id.get(ep.room_id)
            if room is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="TELEPORT_INVALID_ROOM",
                        message=(
                            f"Teleport #{idx + 1} endpoint {label} references unknown room ID "
                            f"{ep.room_id}."
                        ),
                        target_type="teleport",
                        target_id=idx,
                    )
                )
            if not (0 <= ep.x < ROOM_WIDTH and 0 <= ep.y < ROOM_HEIGHT):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="TELEPORT_OUT_OF_BOUNDS",
                        message=(
                            f"Teleport #{idx + 1} endpoint {label} position ({ep.x}, {ep.y}) "
                            f"is outside {ROOM_WIDTH}x{ROOM_HEIGHT}."
                        ),
                        target_type="teleport",
                        target_id=idx,
                        x=ep.x,
                        y=ep.y,
                    )
                )
            obj = objects_by_id.get(ep.object_id)
            if ep.object_id <= 0 or obj is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="TELEPORT_INVALID_OBJECT",
                        message=(
                            f"Teleport #{idx + 1} endpoint {label} references unknown or missing "
                            f"object ID {ep.object_id}."
                        ),
                        target_type="teleport",
                        target_id=idx,
                    )
                )
            elif room is not None:
                has_inst = any(
                    inst.object_id == ep.object_id and inst.x == ep.x and inst.y == ep.y
                    for inst in room.instances
                )
                if not has_inst:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="TELEPORT_MISSING_INSTANCE",
                            message=(
                                f"Teleport #{idx + 1} endpoint {label} references object "
                                f"'{_obj_label(obj)}' (ID {ep.object_id}) at ({ep.x}, {ep.y}), "
                                f"which is not placed in room '{room.name}' (ID {room.id})."
                            ),
                            target_type="teleport",
                            target_id=idx,
                            x=ep.x,
                            y=ep.y,
                        )
                    )

    # --- Warnings: unreachable rooms ---
    if project.start is not None and project.start.room_id in rooms_by_id:
        reachable = compute_reachable_rooms(project)
        for room in project.rooms:
            if room.id not in reachable:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="UNREACHABLE_ROOM",
                        message=(
                            f"Room '{room.name}' (ID {room.id}) is not reachable from the start room "
                            "via adjacency or teleports."
                        ),
                        target_type="room",
                        target_id=room.id,
                    )
                )

    # --- Warnings: adjacent edges with no common free space ---
    checked_pairs: set[tuple[int, int]] = set()
    for room in project.rooms:
        for nb in get_adjacent_rooms(project, room).values():
            pair = (min(room.id, nb.id), max(room.id, nb.id))
            if pair in checked_pairs or room.id == nb.id:
                continue
            checked_pairs.add(pair)
            if not compute_edge_passages(project, room, nb):
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="ADJACENT_NO_PASSAGE",
                        message=(
                            f"Adjacent rooms '{room.name}' (ID {room.id}) and '{nb.name}' (ID {nb.id}) "
                            "have no common free space along their shared edge."
                        ),
                        target_type="room",
                        target_id=room.id,
                    )
                )

    # --- Warnings: unused objects, groups, and palettes ---
    for obj in project.objects:
        if obj.id not in used_object_ids:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="UNUSED_OBJECT",
                    message=f"Object '{_obj_label(obj)}' (ID {obj.id}) is not placed in any room.",
                    target_type="object",
                    target_id=obj.id,
                )
            )

    for grp in project.object_groups:
        if grp.name not in used_group_names:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="UNUSED_GROUP",
                    message=f"Object group '{grp.name}' is not used by any object or room row.",
                    target_type="group",
                    target_id=grp.name,
                )
            )
        for pal in grp.palettes:
            if pal.name.strip() and (grp.name, pal.name) not in used_palettes:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="UNUSED_PALETTE",
                        message=(
                            f"Palette '{pal.name}' in group '{grp.name}' is not assigned to any room row."
                        ),
                        target_type="group",
                        target_id=grp.name,
                    )
                )

    for strat in sorted(valid_strategies):
        if strat not in used_strategies:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="UNUSED_STRATEGY",
                    message=f"Movement strategy '{strat}' is not assigned to any enemy.",
                    target_type="settings",
                    target_id=strat,
                )
            )

    issues.sort(key=lambda i: 0 if i.severity == "error" else 1)
    return issues
