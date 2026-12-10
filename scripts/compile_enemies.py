#!/usr/bin/env python3
"""Enemy sprites, areas, placements, and strategies compiler for rooms_compile.py."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

# ---------------------------------------------------------------------------
# Single Source of Truth — Strategy, Speed & Hardware Constants
# ---------------------------------------------------------------------------

ENEMY_SPRITE_WIDTH_CC = 8
PLAYFIELD_WIDTH_CC = 160
ROOM_HEIGHT = 24
GLYPH_HEIGHT = 8
MAX_ENEMY_AREAS = 255
MAX_ENEMIES = 255
MAX_ENEMY_SPRITES = 255
MAX_ENEMY_FRAMES = 255
MAX_ENEMY_PAUSE = 255
MAX_PLAYERS_PER_AREA = 2
ENEMY_DEFAULT_FRAME_TICKS = 4

# Canonical movement strategy table: (yaml_name, asm_const_name, numeric_id)
# Single source of truth mirrored directly as equates in gen/rooms_defs.asm.
STRATEGY_TABLE: tuple[tuple[str, str, int], ...] = (
    ("none", "ENEMY_STRAT_NONE", 0),
    ("left-right", "ENEMY_STRAT_LEFT_RIGHT", 1),
    ("right-left", "ENEMY_STRAT_RIGHT_LEFT", 2),
    ("up-down", "ENEMY_STRAT_UP_DOWN", 3),
    ("down-up", "ENEMY_STRAT_DOWN_UP", 4),
    ("random", "ENEMY_STRAT_RANDOM", 5),
)
STRATEGY_NAME_TO_ID: dict[str, int] = {name: sid for name, _const, sid in STRATEGY_TABLE}

# Canonical speed table: (yaml_name, asm_const_name, numeric_id)
SPEED_TABLE: tuple[tuple[str, str, int], ...] = (
    ("slow", "ENEMY_SPEED_SLOW", 0),
    ("medium", "ENEMY_SPEED_MEDIUM", 1),
    ("fast", "ENEMY_SPEED_FAST", 2),
)
SPEED_NAME_TO_ID: dict[str, int] = {name: sid for name, _const, sid in SPEED_TABLE}

ENEMY_MODE_2C = 0
ENEMY_MODE_4C = 1
ENEMY_PLAYER_P2 = 0
ENEMY_PLAYER_P3 = 1
ENEMY_PLAYER_P2P3 = 2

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


class EnemyCompileError(Exception):
    """Raised when enemy sprite or placement compilation/validation fails."""


@dataclass(frozen=True)
class CompiledEnemySprite:
    """Validated enemy sprite definition with pre-rendered 1-bit PMG planes."""

    id: int
    name: str
    ident_upper: str
    width: int
    height: int
    color_mode: int  # 2 or 4
    frame_duration: int
    loop: bool
    frames: tuple[tuple[bytes, bytes | None], ...]  # per frame: (p0_bytes, p1_bytes_or_None)

    @property
    def players_used(self) -> int:
        return 2 if self.color_mode == 4 else 1

    @property
    def mode_id(self) -> int:
        return ENEMY_MODE_4C if self.color_mode == 4 else ENEMY_MODE_2C


@dataclass(frozen=True)
class CompiledEnemy:
    """Validated enemy placement inside an area."""

    global_index: int
    room_id: int
    room_name: str
    area_global_index: int
    area_name: str
    sprite_id: int
    sprite_name: str
    x: int
    y: int
    strategy_id: int
    strategy_name: str
    color0: int
    color1: int
    speed_id: int
    pause: int  # 0..255 seconds (0 = none)
    slot: int  # ENEMY_PLAYER_P2, ENEMY_PLAYER_P3, or ENEMY_PLAYER_P2P3


@dataclass(frozen=True)
class CompiledEnemyArea:
    """Validated horizontal enemy band in a room."""

    global_index: int
    room_id: int
    room_name: str
    name: str
    first_row: int
    last_row: int
    enemy_start: int
    enemy_count: int
    players_used: int

    @property
    def band_top(self) -> int:
        return self.first_row * GLYPH_HEIGHT

    @property
    def band_h(self) -> int:
        return (self.last_row - self.first_row + 1) * GLYPH_HEIGHT


@dataclass(frozen=True)
class CompiledRoomEnemySlice:
    """Per-room enemy area and enemy slice metadata."""

    area_start: int = 0
    area_count: int = 0
    enemy_start: int = 0
    enemy_count: int = 0


@dataclass
class CompiledEnemyData:
    """Complete compiled enemy sprites, areas, placements, and lookup tables."""

    sprites_rel_path: str = ""
    sprites_sha256: str = ""
    sprites: list[CompiledEnemySprite] = field(default_factory=list)
    areas: list[CompiledEnemyArea] = field(default_factory=list)
    enemies: list[CompiledEnemy] = field(default_factory=list)
    room_slices: dict[int, CompiledRoomEnemySlice] = field(default_factory=dict)
    max_room_areas: int = 0
    max_room_enemies: int = 0
    sprite_max_id: int = 0
    total_frames: int = 0
    unique_planes: int = 0


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _sanitize_ident(text: str) -> str:
    cleaned = str(text).strip().translate(_POLISH_TRANS)
    cleaned = unicodedata.normalize("NFKD", cleaned).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "SPRITE"
    if cleaned[0].isdigit():
        cleaned = f"_{cleaned}"
    return cleaned.upper()


def _parse_sprite_frame_planes(
    raw_frame: Any,
    sprite_id: int,
    sprite_name: str,
    frame_idx: int,
    width: int,
    height: int,
) -> tuple[bytes, bytes, bool]:
    """Convert one sprite frame's pixel strings into (p0, p1, has_2_or_3) MSB-first bitplanes."""
    if not isinstance(raw_frame, Mapping):
        raise EnemyCompileError(
            f"Enemy sprite '{sprite_name}' (ID {sprite_id}) frames[{frame_idx}] must be an object."
        )
    raw_pixels = raw_frame.get("pixels")
    if not isinstance(raw_pixels, list) or len(raw_pixels) != height:
        got = len(raw_pixels) if isinstance(raw_pixels, list) else type(raw_pixels).__name__
        raise EnemyCompileError(
            f"Enemy sprite '{sprite_name}' (ID {sprite_id}) frame {frame_idx}: "
            f"expected {height} pixel rows, got {got}."
        )
    p0 = bytearray(height)
    p1 = bytearray(height)
    has_2_or_3 = False
    for r_idx, row_str in enumerate(raw_pixels):
        if not isinstance(row_str, str) or len(row_str) != width:
            raise EnemyCompileError(
                f"Enemy sprite '{sprite_name}' (ID {sprite_id}) frame {frame_idx} row {r_idx}: "
                f"expected {width}-char pixel string, got {row_str!r}."
            )
        b0 = 0
        b1 = 0
        for ch in row_str:
            if ch == "0":
                bit0, bit1 = 0, 0
            elif ch == "1":
                bit0, bit1 = 1, 0
            elif ch == "2":
                bit0, bit1 = 0, 1
                has_2_or_3 = True
            elif ch == "3":
                bit0, bit1 = 1, 1
                has_2_or_3 = True
            else:
                raise EnemyCompileError(
                    f"Enemy sprite '{sprite_name}' (ID {sprite_id}) frame {frame_idx} row {r_idx}: "
                    f"invalid pixel char {ch!r} (expected '0'..'3')."
                )
            b0 = (b0 << 1) | bit0
            b1 = (b1 << 1) | bit1
        p0[r_idx] = b0
        p1[r_idx] = b1
    return bytes(p0), bytes(p1), has_2_or_3


def load_and_compile_enemy_sprites(path: Path) -> tuple[list[CompiledEnemySprite], bytes]:
    """Load, validate, and pre-render all enemy sprites from Sprite Studio JSON."""
    if not path.exists():
        raise EnemyCompileError(f"Enemy sprites file not found: '{path.as_posix()}'.")
    if not path.is_file():
        raise EnemyCompileError(f"Enemy sprites path is not a file: '{path.as_posix()}'.")
    try:
        raw_bytes = path.read_bytes()
        raw = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EnemyCompileError(f"Invalid enemy sprites JSON '{path.as_posix()}': {exc}") from exc

    if not isinstance(raw, Mapping):
        raise EnemyCompileError(f"Enemy sprites root in '{path.as_posix()}' must be a JSON object.")
    raw_sprites = raw.get("sprites")
    if not isinstance(raw_sprites, list):
        raise EnemyCompileError(f"Enemy sprites file '{path.as_posix()}' must contain a 'sprites' list.")

    seen_ids: set[int] = set()
    used_idents: set[str] = set()
    compiled: list[CompiledEnemySprite] = []

    for s_idx, entry in enumerate(raw_sprites):
        if not isinstance(entry, Mapping):
            raise EnemyCompileError(f"Enemy sprites[{s_idx}] must be a JSON object.")
        sid = entry.get("id")
        if not _is_int(sid) or not (1 <= sid <= MAX_ENEMY_SPRITES):
            raise EnemyCompileError(
                f"Enemy sprites[{s_idx}].id must be an integer in 1..{MAX_ENEMY_SPRITES}, got {sid!r}."
            )
        if sid in seen_ids:
            raise EnemyCompileError(f"Duplicate enemy sprite ID {sid} in '{path.as_posix()}'.")
        seen_ids.add(sid)

        name = str(entry.get("description", "")).strip() or f"sprite_{sid}"
        ident = _sanitize_ident(name)
        if ident in used_idents:
            ident = f"{ident}_{sid}"
        used_idents.add(ident)

        width = entry.get("width")
        if not _is_int(width) or width != ENEMY_SPRITE_WIDTH_CC:
            raise EnemyCompileError(
                f"Enemy sprite '{name}' (ID {sid}): width must be {ENEMY_SPRITE_WIDTH_CC} "
                f"(single GTIA player width), got {width!r}."
            )
        height = entry.get("height")
        if not _is_int(height) or not (1 <= height <= ROOM_HEIGHT * GLYPH_HEIGHT):
            raise EnemyCompileError(
                f"Enemy sprite '{name}' (ID {sid}): height must be an integer in 1..{ROOM_HEIGHT * GLYPH_HEIGHT}, "
                f"got {height!r}."
            )

        raw_frames = entry.get("frames")
        if not isinstance(raw_frames, list) or not raw_frames:
            raise EnemyCompileError(
                f"Enemy sprite '{name}' (ID {sid}): must define a non-empty 'frames' list."
            )

        parsed_planes: list[tuple[bytes, bytes]] = []
        any_2_or_3 = False
        for f_idx, rf in enumerate(raw_frames):
            p0, p1, has_23 = _parse_sprite_frame_planes(rf, sid, name, f_idx, width, height)
            if has_23:
                any_2_or_3 = True
            parsed_planes.append((p0, p1))

        raw_mode = entry.get("color_mode")
        if raw_mode is not None:
            if not _is_int(raw_mode) or raw_mode not in (2, 4):
                raise EnemyCompileError(
                    f"Enemy sprite '{name}' (ID {sid}): color_mode must be 2 or 4, got {raw_mode!r}."
                )
            if raw_mode == 2 and any_2_or_3:
                raise EnemyCompileError(
                    f"Enemy sprite '{name}' (ID {sid}): declares color_mode=2 but uses pixel values '2' or '3'."
                )
            color_mode = int(raw_mode)
        else:
            color_mode = 4 if any_2_or_3 else 2

        anim_raw = entry.get("animation")
        frame_duration = ENEMY_DEFAULT_FRAME_TICKS
        loop = True
        if anim_raw is not None:
            if not isinstance(anim_raw, Mapping):
                raise EnemyCompileError(
                    f"Enemy sprite '{name}' (ID {sid}): 'animation' must be a JSON object."
                )
            raw_dur = anim_raw.get("frame_duration")
            if raw_dur is not None:
                if not _is_int(raw_dur) or not (1 <= raw_dur <= 255):
                    raise EnemyCompileError(
                        f"Enemy sprite '{name}' (ID {sid}): animation.frame_duration must be 1..255, got {raw_dur!r}."
                    )
                frame_duration = int(raw_dur)
            raw_loop = anim_raw.get("loop")
            if raw_loop is not None:
                if not isinstance(raw_loop, bool):
                    raise EnemyCompileError(
                        f"Enemy sprite '{name}' (ID {sid}): animation.loop must be a boolean, got {raw_loop!r}."
                    )
                loop = bool(raw_loop)

        frames_tuple = tuple(
            (p0, p1 if color_mode == 4 else None)
            for p0, p1 in parsed_planes
        )
        compiled.append(
            CompiledEnemySprite(
                id=sid,
                name=name,
                ident_upper=ident,
                width=width,
                height=height,
                color_mode=color_mode,
                frame_duration=frame_duration,
                loop=loop,
                frames=frames_tuple,
            )
        )

    compiled.sort(key=lambda s: s.id)
    return compiled, raw_bytes


def compile_enemies(
    doc: Mapping[str, Any],
    base_dir: Path,
    rooms_meta: Sequence[tuple[int, str, Mapping[str, Any]]],
    warn_cb: Callable[[str, str], None],
    hasher: "hashlib._Hash",
) -> CompiledEnemyData:
    """Validate and compile enemy sprites, strategies, areas, and placements from YAML."""
    raw_settings = doc.get("settings")
    sprites_rel = ""
    if isinstance(raw_settings, Mapping):
        raw_path = raw_settings.get("enemy_sprites")
        if raw_path is not None:
            if not isinstance(raw_path, str):
                raise EnemyCompileError("'settings.enemy_sprites' must be a string path.")
            sprites_rel = raw_path.strip()

    # Validate top-level strategies list
    raw_strategies = doc.get("strategies")
    declared_strategies: list[str] = []
    declared_set: set[str] = set()
    if raw_strategies is not None:
        if not isinstance(raw_strategies, list):
            raise EnemyCompileError("'strategies' must be a list of strategy names.")
        for s_idx, item in enumerate(raw_strategies):
            if not isinstance(item, str) or not item.strip():
                raise EnemyCompileError(f"strategies[{s_idx}] must be a non-empty string.")
            sname = item.strip()
            if sname in declared_set:
                raise EnemyCompileError(f"Duplicate strategy name '{sname}' in 'strategies'.")
            declared_set.add(sname)
            declared_strategies.append(sname)

    # Check whether any room declares enemy areas or enemies
    has_any_enemy_areas = False
    has_any_enemies = False
    for _rid, _rname, rdoc in rooms_meta:
        raw_areas = rdoc.get("enemy_areas")
        if raw_areas is not None:
            if not isinstance(raw_areas, list):
                raise EnemyCompileError(f"Room '{_rname}' (ID {_rid}): 'enemy_areas' must be a list.")
            if raw_areas:
                has_any_enemy_areas = True
                for area_raw in raw_areas:
                    if isinstance(area_raw, Mapping) and area_raw.get("enemies"):
                        has_any_enemies = True

    # Load enemy sprites JSON if linked or required by enemies
    sprites: list[CompiledEnemySprite] = []
    sprites_by_id: dict[int, CompiledEnemySprite] = {}
    sprites_sha = ""
    if sprites_rel:
        sprites_path = Path(sprites_rel)
        if not sprites_path.is_absolute():
            sprites_path = (base_dir / sprites_path).resolve()
        if sprites_path.exists():
            sprites, sprite_raw_bytes = load_and_compile_enemy_sprites(sprites_path)
            sprites_sha = hashlib.sha256(sprite_raw_bytes).hexdigest()
            hasher.update(b"enemy_sprites\x00" + sprite_raw_bytes)
            sprites_by_id = {s.id: s for s in sprites}
        elif has_any_enemies:
            raise EnemyCompileError(
                f"Enemy sprites file '{sprites_rel}' does not exist (required by enemy placements)."
            )
        else:
            warn_cb(
                "ENEMY_SPRITES_MISSING",
                f"Linked enemy sprites file '{sprites_rel}' does not exist on disk.",
            )
    elif has_any_enemies:
        raise EnemyCompileError(
            "Rooms define enemies, but 'settings.enemy_sprites' is not configured."
        )

    total_frames = sum(len(s.frames) for s in sprites)
    if total_frames > MAX_ENEMY_FRAMES:
        raise EnemyCompileError(
            f"Total enemy sprite frames ({total_frames}) exceed maximum {MAX_ENEMY_FRAMES}."
        )

    # Compile per-room areas and placements
    areas: list[CompiledEnemyArea] = []
    enemies: list[CompiledEnemy] = []
    room_slices: dict[int, CompiledRoomEnemySlice] = {}
    used_strategies: set[str] = set()
    max_room_areas = 0
    max_room_enemies = 0

    for rid, rname, rdoc in sorted(rooms_meta, key=lambda x: x[0]):
        raw_areas = rdoc.get("enemy_areas") or []
        if not raw_areas:
            room_slices[rid] = CompiledRoomEnemySlice()
            continue

        # Parse and validate areas for this room first, then sort by (first_row, last_row)
        seen_area_names: set[str] = set()
        parsed_room_areas: list[tuple[int, int, str, list[Any]]] = []

        for a_idx, a_raw in enumerate(raw_areas):
            if not isinstance(a_raw, Mapping):
                raise EnemyCompileError(
                    f"Room '{rname}' (ID {rid}): enemy_areas[{a_idx}] must be a mapping."
                )
            aname = str(a_raw.get("name") or "").strip()
            if not aname:
                raise EnemyCompileError(
                    f"Room '{rname}' (ID {rid}): enemy_areas[{a_idx}] has an empty name."
                )
            if aname in seen_area_names:
                raise EnemyCompileError(
                    f"Room '{rname}' (ID {rid}): duplicate enemy area name '{aname}'."
                )
            seen_area_names.add(aname)

            raw_rows = a_raw.get("rows")
            if (
                not isinstance(raw_rows, list)
                or len(raw_rows) != 2
                or not _is_int(raw_rows[0])
                or not _is_int(raw_rows[1])
            ):
                raise EnemyCompileError(
                    f"Room '{rname}' / area '{aname}': 'rows' must be [first_row, last_row] integers."
                )
            first_row = int(raw_rows[0])
            last_row = int(raw_rows[1])
            if not (0 <= first_row < ROOM_HEIGHT and 0 <= last_row < ROOM_HEIGHT and first_row <= last_row):
                raise EnemyCompileError(
                    f"Room '{rname}' / area '{aname}': invalid rows [{first_row}, {last_row}] "
                    f"(must satisfy 0 <= first_row <= last_row <= {ROOM_HEIGHT - 1})."
                )

            raw_enemies = a_raw.get("enemies")
            if raw_enemies is None:
                raw_enemies = []
            if not isinstance(raw_enemies, list):
                raise EnemyCompileError(
                    f"Room '{rname}' / area '{aname}': 'enemies' must be a list."
                )
            parsed_room_areas.append((first_row, last_row, aname, raw_enemies))

        # Sort deterministically by (first_row, last_row, name) and verify no overlaps
        parsed_room_areas.sort(key=lambda t: (t[0], t[1], t[2]))
        for (f0, l0, n0, _), (f1, l1, n1, _) in zip(parsed_room_areas, parsed_room_areas[1:]):
            if l0 >= f1:
                raise EnemyCompileError(
                    f"Room '{rname}' (ID {rid}): enemy areas '{n0}' (rows {f0}..{l0}) and "
                    f"'{n1}' (rows {f1}..{l1}) overlap."
                )

        room_area_start = len(areas)
        room_enemy_start = len(enemies)

        for first_row, last_row, aname, raw_enemies in parsed_room_areas:
            band_h = (last_row - first_row + 1) * GLYPH_HEIGHT
            area_gidx = len(areas)
            area_enemy_start = len(enemies)
            players_used = 0
            modes_in_area: list[int] = []

            for e_idx, e_raw in enumerate(raw_enemies):
                enemy_ctx = f"Room '{rname}' / area '{aname}' / enemy #{e_idx + 1}"
                if not isinstance(e_raw, Mapping):
                    raise EnemyCompileError(f"{enemy_ctx}: must be a mapping.")

                raw_sid = e_raw.get("sprite")
                if not _is_int(raw_sid):
                    raise EnemyCompileError(f"{enemy_ctx}: 'sprite' must be an integer ID, got {raw_sid!r}.")
                sdef = sprites_by_id.get(int(raw_sid))
                if sdef is None:
                    raise EnemyCompileError(
                        f"{enemy_ctx}: references unknown enemy sprite ID {raw_sid}."
                    )
                enemy_label = f"{enemy_ctx} ('{sdef.name}' #{sdef.id})"

                # Hardware player budget check
                players_used += sdef.players_used
                modes_in_area.append(sdef.color_mode)
                if players_used > MAX_PLAYERS_PER_AREA or modes_in_area not in ([2], [2, 2], [4]):
                    raise EnemyCompileError(
                        f"Room '{rname}' / area '{aname}': hardware player budget exceeded "
                        f"({players_used} players, modes {modes_in_area}; allowed: [2c], [2c,2c], [4c])."
                    )

                # X coordinate
                raw_x = e_raw.get("x")
                max_x = PLAYFIELD_WIDTH_CC - sdef.width
                if not _is_int(raw_x) or not (0 <= raw_x <= max_x):
                    raise EnemyCompileError(
                        f"{enemy_label}: x={raw_x!r} out of bounds (must be integer 0..{max_x})."
                    )
                ex = int(raw_x)

                # Y coordinate (scanlines of sprite bottom above band bottom)
                raw_y = e_raw.get("y", 0)
                if not _is_int(raw_y) or raw_y < 0 or raw_y >= band_h:
                    raise EnemyCompileError(
                        f"{enemy_label}: y={raw_y!r} out of bounds (must be integer 0..{band_h - 1})."
                    )
                ey = int(raw_y)
                max_y_fit = max(0, band_h - sdef.height)
                if ey > max_y_fit:
                    warn_cb(
                        "ENEMY_Y_CLAMPED",
                        f"{enemy_label}: y={ey} exceeds max(0, band_h-sprite_h)={max_y_fit}; "
                        f"clamped to {max_y_fit}.",
                    )
                    ey = max_y_fit

                # Strategy
                raw_strat = e_raw.get("strategy")
                if raw_strat is None or (isinstance(raw_strat, str) and not raw_strat.strip()):
                    strat_name = "none"
                    strat_id = STRATEGY_NAME_TO_ID["none"]
                else:
                    if not isinstance(raw_strat, str):
                        raise EnemyCompileError(
                            f"{enemy_label}: 'strategy' must be a string, got {raw_strat!r}."
                        )
                    strat_name = raw_strat.strip()
                    if strat_name not in declared_set:
                        raise EnemyCompileError(
                            f"{enemy_label}: strategy '{strat_name}' is not declared in top-level 'strategies'."
                        )
                    used_strategies.add(strat_name)
                    if strat_name not in STRATEGY_NAME_TO_ID:
                        raise EnemyCompileError(
                            f"{enemy_label}: unknown strategy '{strat_name}' "
                            f"(supported: {', '.join(STRATEGY_NAME_TO_ID)})."
                        )
                    strat_id = STRATEGY_NAME_TO_ID[strat_name]

                # Colors
                raw_colors = e_raw.get("colors")
                if not isinstance(raw_colors, list) or len(raw_colors) != sdef.players_used:
                    got_desc = len(raw_colors) if isinstance(raw_colors, list) else type(raw_colors).__name__
                    raise EnemyCompileError(
                        f"{enemy_label}: expected {sdef.players_used} PAL color byte(s) for "
                        f"{sdef.color_mode}-color sprite, got {got_desc}."
                    )
                colors: list[int] = []
                for c_idx, c_val in enumerate(raw_colors):
                    if not _is_int(c_val) or not (0 <= c_val <= 255):
                        raise EnemyCompileError(
                            f"{enemy_label}: colors[{c_idx}] must be integer 0..255, got {c_val!r}."
                        )
                    colors.append(int(c_val))
                color0 = colors[0]
                color1 = colors[1] if len(colors) >= 2 else 0

                # Speed (default medium)
                raw_speed = e_raw.get("speed", "medium")
                if not isinstance(raw_speed, str) or raw_speed.strip() not in SPEED_NAME_TO_ID:
                    raise EnemyCompileError(
                        f"{enemy_label}: invalid speed {raw_speed!r} "
                        f"(expected one of: {', '.join(SPEED_NAME_TO_ID)})."
                    )
                speed_id = SPEED_NAME_TO_ID[raw_speed.strip()]

                # Pause (None -> 0, or int 0..255)
                raw_pause = e_raw.get("pause", None)
                if raw_pause is None:
                    pause_sec = 0
                else:
                    if not _is_int(raw_pause) or not (0 <= raw_pause <= MAX_ENEMY_PAUSE):
                        raise EnemyCompileError(
                            f"{enemy_label}: pause={raw_pause!r} invalid "
                            f"(must be None or integer 0..{MAX_ENEMY_PAUSE})."
                        )
                    pause_sec = int(raw_pause)

                # Hardware player slot assignment within area
                if sdef.color_mode == 4:
                    slot = ENEMY_PLAYER_P2P3
                elif len(modes_in_area) == 1:
                    slot = ENEMY_PLAYER_P2
                else:
                    slot = ENEMY_PLAYER_P3

                enemies.append(
                    CompiledEnemy(
                        global_index=len(enemies),
                        room_id=rid,
                        room_name=rname,
                        area_global_index=area_gidx,
                        area_name=aname,
                        sprite_id=sdef.id,
                        sprite_name=sdef.name,
                        x=ex,
                        y=ey,
                        strategy_id=strat_id,
                        strategy_name=strat_name,
                        color0=color0,
                        color1=color1,
                        speed_id=speed_id,
                        pause=pause_sec,
                        slot=slot,
                    )
                )

            area_enemy_count = len(enemies) - area_enemy_start
            areas.append(
                CompiledEnemyArea(
                    global_index=area_gidx,
                    room_id=rid,
                    room_name=rname,
                    name=aname,
                    first_row=first_row,
                    last_row=last_row,
                    enemy_start=area_enemy_start if area_enemy_count > 0 else 0,
                    enemy_count=area_enemy_count,
                    players_used=players_used,
                )
            )

        room_area_count = len(areas) - room_area_start
        room_enemy_count = len(enemies) - room_enemy_start
        max_room_areas = max(max_room_areas, room_area_count)
        max_room_enemies = max(max_room_enemies, room_enemy_count)
        room_slices[rid] = CompiledRoomEnemySlice(
            area_start=room_area_start if room_area_count > 0 else 0,
            area_count=room_area_count,
            enemy_start=room_enemy_start if room_enemy_count > 0 else 0,
            enemy_count=room_enemy_count,
        )

    if len(areas) > MAX_ENEMY_AREAS:
        raise EnemyCompileError(f"Total enemy areas ({len(areas)}) exceed maximum {MAX_ENEMY_AREAS}.")
    if len(enemies) > MAX_ENEMIES:
        raise EnemyCompileError(f"Total enemies ({len(enemies)}) exceed maximum {MAX_ENEMIES}.")

    # Warn on unknown declared-but-unused strategies
    for sname in declared_strategies:
        if sname not in STRATEGY_NAME_TO_ID and sname not in used_strategies:
            warn_cb(
                "UNKNOWN_UNUSED_STRATEGY",
                f"Declared strategy '{sname}' is unknown to the engine and unused by any enemy.",
            )

    sprite_max_id = max((s.id for s in sprites), default=0)
    return CompiledEnemyData(
        sprites_rel_path=Path(sprites_rel).as_posix() if sprites_rel else "",
        sprites_sha256=sprites_sha,
        sprites=sprites,
        areas=areas,
        enemies=enemies,
        room_slices=room_slices,
        max_room_areas=max_room_areas,
        max_room_enemies=max_room_enemies,
        sprite_max_id=sprite_max_id,
        total_frames=total_frames,
    )


def emit_enemy_defs(data: CompiledEnemyData) -> list[str]:
    """Emit enemy equates for gen/rooms_defs.asm (0 emitted bytes)."""
    dead_bitmap_bytes = (len(data.enemies) + 7) // 8
    lines: list[str] = [
        "; --- Enemy Counts, Strategy IDs & Speed IDs ---",
        f"ENEMY_SPRITE_WIDTH_CC   = {ENEMY_SPRITE_WIDTH_CC}",
        f"ENEMY_SPRITE_COUNT      = {len(data.sprites)}",
        f"ENEMY_SPRITE_MAX_ID     = {data.sprite_max_id}",
        f"ENEMY_SPRITE_FRAME_COUNT = {data.total_frames}",
        f"ENEMY_AREA_COUNT        = {len(data.areas)}",
        f"ENEMY_COUNT             = {len(data.enemies)}",
        f"ENEMY_DEAD_BITMAP_BYTES = {dead_bitmap_bytes}",
        f"MAX_ROOM_ENEMY_AREAS    = {data.max_room_areas}",
        f"MAX_ROOM_ENEMIES        = {data.max_room_enemies}",
        f"ENEMY_MODE_2C           = {ENEMY_MODE_2C}",
        f"ENEMY_MODE_4C           = {ENEMY_MODE_4C}",
        f"ENEMY_PLAYER_P2         = {ENEMY_PLAYER_P2}",
        f"ENEMY_PLAYER_P3         = {ENEMY_PLAYER_P3}",
        f"ENEMY_PLAYER_P2P3       = {ENEMY_PLAYER_P2P3}",
    ]
    for _yaml_name, const_name, sid in STRATEGY_TABLE:
        lines.append(f"{const_name:<23s} = {sid}")
    for _yaml_name, const_name, sid in SPEED_TABLE:
        lines.append(f"{const_name:<23s} = {sid}")
    lines.append("")
    if data.sprites:
        lines.append("; --- Enemy Sprite IDs (1..ENEMY_SPRITE_MAX_ID) ---")
        for spr in data.sprites:
            lines.append(
                f"ESPR_{spr.ident_upper:<18s} = {spr.id} ; '{spr.name}' "
                f"({spr.width}x{spr.height}, {spr.color_mode}c, {len(spr.frames)}f @ {spr.frame_duration})"
            )
        lines.append("")
    return lines


def _format_bytes(data: Sequence[int], per_line: int = 16) -> str:
    rows: list[str] = []
    for i in range(0, len(data), per_line):
        chunk = data[i : i + per_line]
        rows.append("    .byte " + ", ".join(f"${b:02X}" for b in chunk))
    return "\n".join(rows)


def _emit_id_table(
    lines: list[str],
    name: str,
    values: Sequence[int | str],
    comment: str,
) -> int:
    lines.append(f"; {comment}")
    lines.append(f"{name}_base")
    if values:
        for i in range(0, len(values), 16):
            chunk = values[i : i + 16]
            formatted = [v if isinstance(v, str) else f"${v:02X}" for v in chunk]
            lines.append(f"    .byte {', '.join(formatted)}")
    else:
        lines.append("    ; (empty)")
    lines.append(f"{name} = {name}_base - 1")
    lines.append("")
    return len(values)


def emit_enemies_asm(
    data: CompiledEnemyData,
    source_label: str,
    input_hash: str,
) -> tuple[str, int]:
    """Generate gen/enemies.asm containing SoA enemy/area/sprite tables and pre-rendered bitmaps."""
    lines: list[str] = [
        "; ==============================================================================",
        "; ENEMIES.ASM -- GENERATED - DO NOT EDIT",
        f"; Source: {source_label} (sha256: {input_hash})",
        "; Compiler: scripts/compile_enemies.py (via scripts/rooms_compile.py)",
        ";",
        "; Pre-rendered enemy sprite bitmap format:",
        ";   - Single-line PMG resolution, width = 8 pixels (1 byte per scanline, MSB = leftmost pixel).",
        ";   - Each plane block `espr_plane_<K>` stores `height` consecutive bytes (row 0 = top,",
        ";     row height-1 = bottom) ready for direct blit into PMG_P2 / PMG_P3.",
        ";   - 2-color sprites: plane 0 (`espr_frame_p0_lo/hi`) encodes pixel '1'; plane 1 pointer is $0000.",
        ";   - 4-color sprites (PRIOR bit 5 OR-mix): plane 0 encodes pixels '1'|'3' (P2),",
        ";     plane 1 (`espr_frame_p1_lo/hi`) encodes pixels '2'|'3' (P3).",
        ";   - Identical plane byte sequences are deduplicated across sprites and frames.",
        ";",
        "; Table indexing conventions:",
        ";   - Area tables (`earea_*`): 0-based [0..ENEMY_AREA_COUNT-1], grouped per room, sorted by first_row.",
        ";   - Enemy tables (`enemy_*`): 0-based [0..ENEMY_COUNT-1], grouped per room/area in YAML order.",
        ";   - Sprite metadata (`espr_*`): 1-based ID-indexed via base-1 (`lda espr_height,x` with X=sprite_id).",
        ";   - Frame pointers (`espr_frame_p0/p1_lo/hi`): 0-based [espr_frame_base[id] + frame].",
        "; ==============================================================================",
        "",
    ]

    total_bytes = 0

    # --- 1. Per-Area SoA (0..ENEMY_AREA_COUNT-1) ---
    lines.append("; --- Enemy Areas SoA (0..ENEMY_AREA_COUNT-1) ---")
    area_fields: list[tuple[str, list[int]]] = [
        ("earea_first_row", [a.first_row for a in data.areas]),
        ("earea_last_row", [a.last_row for a in data.areas]),
        ("earea_band_top", [a.band_top for a in data.areas]),
        ("earea_band_h", [a.band_h for a in data.areas]),
        ("earea_enemy_start", [a.enemy_start for a in data.areas]),
        ("earea_enemy_count", [a.enemy_count for a in data.areas]),
    ]
    for lbl, seq in area_fields:
        lines.append(lbl)
        if seq:
            lines.append(_format_bytes(seq))
            total_bytes += len(seq)
        else:
            lines.append("    ; (0 enemy areas)")
    lines.append("")

    # --- 2. Per-Enemy SoA (0..ENEMY_COUNT-1) ---
    lines.append("; --- Enemies SoA (0..ENEMY_COUNT-1) ---")
    enemy_fields: list[tuple[str, list[int]]] = [
        ("enemy_sprite", [e.sprite_id for e in data.enemies]),
        ("enemy_x", [e.x for e in data.enemies]),
        ("enemy_y", [e.y for e in data.enemies]),
        ("enemy_strategy", [e.strategy_id for e in data.enemies]),
        ("enemy_color0", [e.color0 for e in data.enemies]),
        ("enemy_color1", [e.color1 for e in data.enemies]),
        ("enemy_speed", [e.speed_id for e in data.enemies]),
        ("enemy_pause", [e.pause for e in data.enemies]),
        ("enemy_area", [e.area_global_index for e in data.enemies]),
        ("enemy_slot", [e.slot for e in data.enemies]),
    ]
    for lbl, seq in enemy_fields:
        lines.append(lbl)
        if seq:
            lines.append(_format_bytes(seq))
            total_bytes += len(seq)
        else:
            lines.append("    ; (0 enemies)")
    lines.append("")

    # --- 3. Deduplicate pre-rendered sprite bitmaps ---
    plane_by_bytes: dict[bytes, str] = {}
    unique_planes: list[tuple[str, bytes]] = []
    frame_p0_refs: list[str] = []
    frame_p1_refs: list[str] = []

    max_id = data.sprite_max_id
    spr_w = [0] * max_id
    spr_h = [0] * max_id
    spr_mode = [0] * max_id
    spr_fcnt = [0] * max_id
    spr_fbase = [0] * max_id
    spr_fdur = [0] * max_id
    spr_loop = [0] * max_id

    for spr in data.sprites:
        slot = spr.id - 1
        spr_w[slot] = spr.width
        spr_h[slot] = spr.height
        spr_mode[slot] = spr.mode_id
        spr_fcnt[slot] = len(spr.frames)
        spr_fbase[slot] = len(frame_p0_refs)
        spr_fdur[slot] = spr.frame_duration
        spr_loop[slot] = 1 if spr.loop else 0

        for p0_bytes, p1_bytes in spr.frames:
            lbl0 = plane_by_bytes.get(p0_bytes)
            if lbl0 is None:
                lbl0 = f"espr_plane_{len(unique_planes)}"
                plane_by_bytes[p0_bytes] = lbl0
                unique_planes.append((lbl0, p0_bytes))
            frame_p0_refs.append(lbl0)

            if p1_bytes is not None:
                lbl1 = plane_by_bytes.get(p1_bytes)
                if lbl1 is None:
                    lbl1 = f"espr_plane_{len(unique_planes)}"
                    plane_by_bytes[p1_bytes] = lbl1
                    unique_planes.append((lbl1, p1_bytes))
                frame_p1_refs.append(lbl1)
            else:
                frame_p1_refs.append("")

    data.unique_planes = len(unique_planes)

    # --- 4. Sprite metadata SoA (1-based ID-indexed via base-1) ---
    lines.append("; --- Enemy Sprite Metadata SoA (1-based ID-indexed via base-1) ---")
    total_bytes += _emit_id_table(lines, "espr_width", spr_w, "Sprite width in color clocks (always 8)")
    total_bytes += _emit_id_table(lines, "espr_height", spr_h, "Sprite height in scanlines (1..192)")
    total_bytes += _emit_id_table(lines, "espr_mode", spr_mode, "Color mode (0 = 2-color, 1 = 4-color)")
    total_bytes += _emit_id_table(lines, "espr_frame_count", spr_fcnt, "Animation frame count (1..255)")
    total_bytes += _emit_id_table(lines, "espr_frame_base", spr_fbase, "Base index in espr_frame_p0/p1 tables")
    total_bytes += _emit_id_table(lines, "espr_frame_dur", spr_fdur, "Animation frame duration in PAL ticks")
    total_bytes += _emit_id_table(lines, "espr_loop", spr_loop, "Animation loop flag (1 = loop, 0 = clamp)")

    # --- 5. Flat per-frame bitmap pointer tables (0..ENEMY_SPRITE_FRAME_COUNT-1) ---
    lines.append("; --- Per-Frame Pre-Rendered Plane Pointers (0..ENEMY_SPRITE_FRAME_COUNT-1) ---")
    ptr_fields: list[tuple[str, list[str]]] = [
        ("espr_frame_p0_lo", [f"<{lbl}" for lbl in frame_p0_refs]),
        ("espr_frame_p0_hi", [f">{lbl}" for lbl in frame_p0_refs]),
        ("espr_frame_p1_lo", [f"<{lbl}" if lbl else "$00" for lbl in frame_p1_refs]),
        ("espr_frame_p1_hi", [f">{lbl}" if lbl else "$00" for lbl in frame_p1_refs]),
    ]
    for lbl, seq in ptr_fields:
        lines.append(lbl)
        if seq:
            for i in range(0, len(seq), 16):
                lines.append("    .byte " + ", ".join(seq[i : i + 16]))
            total_bytes += len(seq)
        else:
            lines.append("    ; (0 frames)")
    lines.append("")

    # --- 6. Deduplicated pre-rendered plane bitmaps ---
    if unique_planes:
        lines.append("; --- Deduplicated Pre-Rendered PMG Plane Bitmaps (1 byte/scanline, MSB-first) ---")
        for lbl, payload in unique_planes:
            lines.append(f"{lbl} ; {len(payload)} scanline(s)")
            lines.append(_format_bytes(payload))
            total_bytes += len(payload)
        lines.append("")

    return "\n".join(lines), total_bytes
