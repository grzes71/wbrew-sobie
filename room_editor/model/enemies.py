"""Pure enemy area, enemy placement, sprite library, and strategy model (no Qt/PIL)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal

from room_editor.model.glyphs import GLYPH_HEIGHT
from room_editor.model.palette import PalPaletteTable, clamp_atari_color

DEFAULT_ENEMY_SPRITES_PATH = "sprites/enemies.sprite.json"
DEFAULT_ENEMY_COLOR = 0x0E  # 14 (Atari PAL white)
ENEMY_AREA_MAX_PLAYERS = 2
ENEMY_DEFAULT_FRAME_TICKS = 4
ENEMY_CELL_CLOCKS = 4  # 1 ANTIC 4 cell = 4 colour clocks
MAX_ENEMY_PAUSE = 255

EnemySpritesStatus = Literal["none", "ok", "missing", "invalid"]
EnemyAreaField = Literal["", "name", "first_row", "last_row"]


class EnemySpeed(str, Enum):
    """Per-enemy movement speed level (plain data field; engine defines behaviour)."""

    SLOW = "slow"
    MEDIUM = "medium"
    FAST = "fast"

    @property
    def label(self) -> str:
        """Human-readable UI label ('Slow', 'Medium', 'Fast')."""
        return self.value.capitalize()


def is_valid_enemy_pause(value: Any) -> bool:
    """Return True iff value is an int (excluding bool) within 0..MAX_ENEMY_PAUSE."""
    return (
        not isinstance(value, bool)
        and isinstance(value, int)
        and 0 <= value <= MAX_ENEMY_PAUSE
    )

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


def sanitize_strategy_identifier(name: str) -> str:
    """Convert a strategy name to an ASCII MADS-safe identifier, or '' if empty/invalid."""
    text = str(name).strip().translate(_POLISH_TRANS)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    if not text:
        return ""
    if text[0].isdigit():
        text = f"_{text}"
    return text.upper()


def is_valid_strategy_name(name: str) -> bool:
    """Return True iff name is non-empty and produces a valid sanitized identifier."""
    return bool(str(name).strip()) and bool(sanitize_strategy_identifier(name))


@dataclass(frozen=True)
class EnemySpriteFrame:
    """Single animation frame of an enemy sprite (rows of '0'..'3' pixels)."""

    pixels: tuple[str, ...]
    description: str = ""


@dataclass(frozen=True)
class EnemySpriteDef:
    """Enemy sprite definition loaded from an enemy sprites JSON file."""

    id: int
    name: str
    width: int
    height: int
    color_mode: int
    default_colors: tuple[int, ...]
    frame_duration: int = ENEMY_DEFAULT_FRAME_TICKS
    loop: bool = True
    frames: tuple[EnemySpriteFrame, ...] = ()

    @property
    def players_used(self) -> int:
        """Hardware GTIA players consumed: 2 for 4-colour overlap, 1 for 2-colour."""
        return 2 if self.color_mode == 4 else 1

    @property
    def max_x(self) -> int:
        """Maximum valid horizontal start position in colour clocks within a room."""
        from room_editor.model.project import ROOM_PIXEL_WIDTH

        return max(0, ROOM_PIXEL_WIDTH - self.width)

    @property
    def is_animated(self) -> bool:
        """Return True iff the sprite has >= 2 frames with positive frame_duration."""
        return len(self.frames) >= 2 and self.frame_duration > 0

    def render_frame_rgba_2x1(
        self,
        frame_idx: int,
        colors: Sequence[int],
        pal_table: PalPaletteTable,
    ) -> bytes:
        """Render frame `frame_idx` as (width * 2) x height RGBA8888 bytes (2:1 ANTIC aspect)."""
        if not self.frames or self.width <= 0 or self.height <= 0:
            return b""
        frame = self.frames[frame_idx % len(self.frames)]
        c0 = clamp_atari_color(colors[0]) if len(colors) >= 1 else (
            self.default_colors[0] if self.default_colors else DEFAULT_ENEMY_COLOR
        )
        c1 = clamp_atari_color(colors[1]) if len(colors) >= 2 else (
            self.default_colors[1] if len(self.default_colors) >= 2 else c0
        )
        rgb1 = pal_table.rgb(c0)
        rgb2 = pal_table.rgb(c1)
        rgb3 = pal_table.rgb((c0 | c1) & 0xFF)

        w2x = self.width * 2
        out = bytearray(w2x * self.height * 4)
        p1 = bytes((rgb1[0], rgb1[1], rgb1[2], 255, rgb1[0], rgb1[1], rgb1[2], 255))
        p2 = bytes((rgb2[0], rgb2[1], rgb2[2], 255, rgb2[0], rgb2[1], rgb2[2], 255))
        p3 = bytes((rgb3[0], rgb3[1], rgb3[2], 255, rgb3[0], rgb3[1], rgb3[2], 255))

        idx = 0
        for row_idx in range(self.height):
            row_str = frame.pixels[row_idx] if row_idx < len(frame.pixels) else ""
            for col_idx in range(self.width):
                ch = row_str[col_idx] if col_idx < len(row_str) else "0"
                if ch == "1":
                    out[idx : idx + 8] = p1
                elif ch == "2":
                    out[idx : idx + 8] = p2
                elif ch == "3":
                    out[idx : idx + 8] = p3
                idx += 8
        return bytes(out)


@dataclass(frozen=True)
class EnemySpriteLibrary:
    """Immutable collection of enemy sprite definitions indexed by numeric ID."""

    sprites: tuple[EnemySpriteDef, ...] = ()

    def __post_init__(self) -> None:
        by_id = {s.id: s for s in self.sprites}
        object.__setattr__(self, "_by_id", by_id)

    def get(self, sprite_id: int) -> EnemySpriteDef | None:
        """Return EnemySpriteDef for numeric sprite_id, or None."""
        by_id: dict[int, EnemySpriteDef] = getattr(self, "_by_id", {})
        return by_id.get(int(sprite_id))

    def ids(self) -> list[int]:
        """Return ordered sprite IDs in library order."""
        return [s.id for s in self.sprites]

    def __len__(self) -> int:
        return len(self.sprites)

    def __bool__(self) -> bool:
        return bool(self.sprites)


@dataclass
class EnemyPlacement:
    """Placement of one enemy inside an EnemyArea."""

    sprite_id: int
    x: int
    y: int = 0
    strategy: str = ""
    speed: EnemySpeed | str = EnemySpeed.MEDIUM
    pause: int | None = None
    colors: list[int] = field(default_factory=lambda: [DEFAULT_ENEMY_COLOR])

    def __post_init__(self) -> None:
        self.sprite_id = int(self.sprite_id)
        self.x = int(self.x)
        # Keep invalid y/speed/pause values intact so validate_project() can report structured errors.
        self.strategy = str(self.strategy)
        if isinstance(self.speed, EnemySpeed):
            pass
        elif isinstance(self.speed, str) and self.speed in (
            EnemySpeed.SLOW.value,
            EnemySpeed.MEDIUM.value,
            EnemySpeed.FAST.value,
        ):
            self.speed = EnemySpeed(self.speed)
        self.colors = [clamp_atari_color(c) for c in self.colors]

    def copy(self) -> EnemyPlacement:
        """Return an independent copy of this EnemyPlacement."""
        return EnemyPlacement(
            sprite_id=self.sprite_id,
            x=self.x,
            y=self.y,
            strategy=self.strategy,
            speed=self.speed,
            pause=self.pause,
            colors=list(self.colors),
        )


@dataclass
class EnemyArea:
    """Horizontal band (`first_row..last_row` inclusive) in a room hosting up to 2 PMG players."""

    name: str
    first_row: int
    last_row: int
    enemies: list[EnemyPlacement] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.name = str(self.name)
        self.first_row = int(self.first_row)
        self.last_row = int(self.last_row)
        self.enemies = [
            e if isinstance(e, EnemyPlacement) else EnemyPlacement(**e)
            for e in self.enemies
        ]

    def copy(self) -> EnemyArea:
        """Return an independent deep copy of this EnemyArea."""
        return EnemyArea(
            name=self.name,
            first_row=self.first_row,
            last_row=self.last_row,
            enemies=[e.copy() for e in self.enemies],
        )

    @property
    def row_count(self) -> int:
        """Number of text rows spanned by this area."""
        return max(0, self.last_row - self.first_row + 1)

    @property
    def height_scanlines(self) -> int:
        """Band height in scanlines: (last_row - first_row + 1) * 8."""
        return self.row_count * GLYPH_HEIGHT

    @property
    def max_enemy_y(self) -> int:
        """Maximum valid enemy `y` height above area bottom (height_scanlines - 1)."""
        return max(0, self.height_scanlines - 1)

    @property
    def top_scanline(self) -> int:
        """Top scanline within the room (0..191)."""
        return self.first_row * GLYPH_HEIGHT

    @property
    def bottom_scanline(self) -> int:
        """Exclusive bottom scanline within the room (8..192)."""
        return (self.last_row + 1) * GLYPH_HEIGHT

    def overlaps_rows(self, first_row: int, last_row: int) -> bool:
        """Return True iff inclusive [first_row, last_row] overlaps this area (touching is False)."""
        return not (self.last_row < first_row or last_row < self.first_row)

    def players_used(self, library: EnemySpriteLibrary | None) -> int:
        """Return total hardware GTIA players consumed by enemies in this area."""
        total = 0
        for enemy in self.enemies:
            sdef = library.get(enemy.sprite_id) if library is not None else None
            if sdef is not None:
                total += sdef.players_used
            else:
                total += 2 if len(enemy.colors) >= 2 else 1
        return total


@dataclass(frozen=True)
class EnemyPreviewGeometry:
    """Bottom-aligned vertical placement & band clipping geometry in room scanlines."""

    band_top: int
    band_bottom: int
    sprite_top: int
    sprite_bottom: int
    visible_top: int
    visible_bottom: int
    src_row_start: int
    visible_height: int
    is_clipped: bool


def compute_enemy_preview_geometry(
    area: EnemyArea,
    sprite_height: int,
    y_offset: int = 0,
) -> EnemyPreviewGeometry:
    """Compute bottom-aligned vertical position (band_bottom - y_offset) and band-clipped slice."""
    h = max(0, int(sprite_height))
    y_off = int(y_offset)
    band_top = area.first_row * GLYPH_HEIGHT
    band_bottom = (area.last_row + 1) * GLYPH_HEIGHT
    sprite_bottom = band_bottom - y_off
    sprite_top = sprite_bottom - h
    visible_top = max(band_top, sprite_top)
    visible_bottom = min(band_bottom, sprite_bottom)
    if visible_bottom <= visible_top:
        visible_height = 0
        src_row_start = 0
    else:
        visible_height = visible_bottom - visible_top
        src_row_start = max(0, visible_top - sprite_top)
    is_clipped = sprite_top < band_top or sprite_bottom > band_bottom
    return EnemyPreviewGeometry(
        band_top=band_top,
        band_bottom=band_bottom,
        sprite_top=sprite_top,
        sprite_bottom=sprite_bottom,
        visible_top=visible_top,
        visible_bottom=visible_bottom,
        src_row_start=src_row_start,
        visible_height=visible_height,
        is_clipped=is_clipped,
    )


def is_valid_enemy_y(value: Any, area: EnemyArea) -> bool:
    """Return True iff `value` is an int (excluding bool) in 0 .. area.height_scanlines - 1."""
    return (
        not isinstance(value, bool)
        and isinstance(value, int)
        and 0 <= value < area.height_scanlines
    )


def validate_area_resize_enemies(
    area: EnemyArea,
    first_row: int,
    last_row: int,
    library: EnemySpriteLibrary | None = None,
) -> tuple[bool, str]:
    """Ensure resizing `area` to [first_row, last_row] keeps all enemies' `y` within new band height."""
    new_height = max(0, int(last_row) - int(first_row) + 1) * GLYPH_HEIGHT
    new_max_y = max(0, new_height - 1)
    too_high: list[str] = []
    for idx, enemy in enumerate(area.enemies):
        if not isinstance(enemy.y, bool) and isinstance(enemy.y, int) and enemy.y >= new_height:
            sdef = library.get(enemy.sprite_id) if library is not None else None
            label = f"{sdef.name} (#{enemy.sprite_id})" if sdef is not None else f"#{enemy.sprite_id}"
            too_high.append(f"#{idx + 1} {label} (y={enemy.y})")
    if too_high:
        return (
            False,
            f"Cannot shrink enemy area '{area.name}' to {new_height} scanlines "
            f"(rows {int(first_row)}..{int(last_row)}, max Y={new_max_y}): "
            f"enemy/enemies placed higher: {', '.join(too_high)}.",
        )
    return True, ""


def default_colors_for_sprite(sprite: EnemySpriteDef) -> list[int]:
    """Return initial PAL color bytes (length 1 or 2) from a sprite definition."""
    if sprite.default_colors:
        return [clamp_atari_color(c) for c in sprite.default_colors[: sprite.players_used]]
    return [DEFAULT_ENEMY_COLOR] * sprite.players_used


def snap_enemy_x(
    x_clocks: int,
    width_clocks: int,
    *,
    snap_to_cell: bool = True,
) -> int:
    """Clamp and optionally snap horizontal enemy position (colour clocks) to 4-clock cells."""
    from room_editor.model.project import ROOM_PIXEL_WIDTH

    max_x = max(0, ROOM_PIXEL_WIDTH - int(width_clocks))
    val = int(x_clocks)
    if snap_to_cell:
        snapped = int(round(val / ENEMY_CELL_CLOCKS)) * ENEMY_CELL_CLOCKS
        if snapped < 0:
            return 0
        if snapped > max_x:
            return (max_x // ENEMY_CELL_CLOCKS) * ENEMY_CELL_CLOCKS
        return snapped
    return max(0, min(max_x, val))


def snap_enemy_y(
    y_scanlines: int,
    max_y: int,
    *,
    snap_to_cell: bool = True,
) -> int:
    """Clamp and optionally snap vertical enemy offset (scanlines above bottom) to 8-line cells."""
    hi = max(0, int(max_y))
    val = int(y_scanlines)
    if snap_to_cell:
        snapped = int(round(val / GLYPH_HEIGHT)) * GLYPH_HEIGHT
        if snapped < 0:
            return 0
        if snapped > hi:
            return (hi // GLYPH_HEIGHT) * GLYPH_HEIGHT
        return snapped
    return max(0, min(hi, val))


@dataclass(frozen=True)
class NewEnemyAreaValidationResult:
    """Result of validating new EnemyArea dialog inputs using shared model rules."""

    valid: bool
    field: EnemyAreaField = ""
    message: str = ""
    name: str = ""
    first_row: int = 0
    last_row: int = 0


def _validate_area_rows_detailed(
    enemy_areas: Sequence[EnemyArea],
    first_row: int,
    last_row: int,
    *,
    exclude_area_index: int | None = None,
) -> tuple[bool, EnemyAreaField, str]:
    """Validate inclusive [first_row, last_row] and identify the offending field on failure."""
    from room_editor.model.project import ROOM_HEIGHT

    r0 = int(first_row)
    r1 = int(last_row)
    if r0 < 0 or r0 >= ROOM_HEIGHT:
        return False, "first_row", f"Start row ({r0}) must be within 0..{ROOM_HEIGHT - 1}."
    if r1 < 0 or r1 >= ROOM_HEIGHT:
        return False, "last_row", f"End row ({r1}) must be within 0..{ROOM_HEIGHT - 1}."
    if r0 > r1:
        return (
            False,
            "first_row",
            f"Start row ({r0}) must be <= end row ({r1}); minimum height is 1 row.",
        )
    for idx, other in enumerate(enemy_areas):
        if exclude_area_index is not None and idx == exclude_area_index:
            continue
        if other.overlaps_rows(r0, r1):
            return (
                False,
                "first_row",
                f"Rows {r0}..{r1} overlap existing area '{other.name}' ({other.first_row}..{other.last_row}).",
            )
    return True, "", ""


def validate_area_rows(
    enemy_areas: Sequence[EnemyArea],
    first_row: int,
    last_row: int,
    *,
    exclude_area_index: int | None = None,
) -> tuple[bool, str]:
    """Validate an inclusive row range [first_row, last_row] against room bounds and other areas."""
    ok, _field, msg = _validate_area_rows_detailed(
        enemy_areas,
        first_row,
        last_row,
        exclude_area_index=exclude_area_index,
    )
    return ok, msg


def validate_new_enemy_area(
    room: Any,
    name: str,
    first_row: int,
    last_row: int,
) -> NewEnemyAreaValidationResult:
    """Validate inputs for creating a new EnemyArea in `room` (single source of truth for dialog & command)."""
    clean = str(name).strip()
    r0 = int(first_row)
    r1 = int(last_row)
    if not clean:
        return NewEnemyAreaValidationResult(
            valid=False,
            field="name",
            message="Enemy area name cannot be empty.",
            name=clean,
            first_row=r0,
            last_row=r1,
        )
    if any(a.name == clean for a in room.enemy_areas):
        return NewEnemyAreaValidationResult(
            valid=False,
            field="name",
            message=f"Enemy area '{clean}' already exists in room '{room.name}'.",
            name=clean,
            first_row=r0,
            last_row=r1,
        )
    ok, err_field, err_msg = _validate_area_rows_detailed(room.enemy_areas, r0, r1)
    if not ok:
        return NewEnemyAreaValidationResult(
            valid=False,
            field=err_field,
            message=err_msg,
            name=clean,
            first_row=r0,
            last_row=r1,
        )
    return NewEnemyAreaValidationResult(
        valid=True,
        field="",
        message="",
        name=clean,
        first_row=r0,
        last_row=r1,
    )


def check_area_enemy_budget(
    area: EnemyArea,
    library: EnemySpriteLibrary | None,
    *,
    add_sprite: EnemySpriteDef | None = None,
    replace_index: int | None = None,
) -> tuple[bool, int, str]:
    """Check whether area players stay within the 2-player hardware budget."""
    used = 0
    for idx, enemy in enumerate(area.enemies):
        if replace_index is not None and idx == replace_index:
            continue
        sdef = library.get(enemy.sprite_id) if library is not None else None
        used += sdef.players_used if sdef is not None else (2 if len(enemy.colors) >= 2 else 1)
    if add_sprite is not None:
        used += add_sprite.players_used
    if used > ENEMY_AREA_MAX_PLAYERS:
        return (
            False,
            used,
            f"Enemy area '{area.name}' uses {used}/{ENEMY_AREA_MAX_PLAYERS} hardware players "
            f"(maximum is {ENEMY_AREA_MAX_PLAYERS}).",
        )
    return True, used, ""
