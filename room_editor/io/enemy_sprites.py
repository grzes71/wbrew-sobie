"""Enemy Sprite Studio JSON loader and path helpers (no Qt imports)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from room_editor.model.enemies import (
    DEFAULT_ENEMY_COLOR,
    DEFAULT_ENEMY_SPRITES_PATH,
    ENEMY_DEFAULT_FRAME_TICKS,
    EnemySpriteDef,
    EnemySpriteFrame,
    EnemySpriteLibrary,
)
from room_editor.model.project import ROOM_PIXEL_WIDTH


class EnemySpritesLoadError(Exception):
    """Raised when an enemy sprite JSON file is unreadable or malformed."""


class EnemySpritesMissingError(EnemySpritesLoadError):
    """Raised when the linked enemy sprite JSON file does not exist on disk."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _req_int(value: Any, label: str, *, min_val: int | None = None, max_val: int | None = None) -> int:
    if not _is_int(value):
        raise EnemySpritesLoadError(f"{label} must be an integer, got {value!r}.")
    if min_val is not None and value < min_val:
        raise EnemySpritesLoadError(f"{label} ({value}) must be >= {min_val}.")
    if max_val is not None and value > max_val:
        raise EnemySpritesLoadError(f"{label} ({value}) must be <= {max_val}.")
    return int(value)


def _opt_color(value: Any, label: str) -> int:
    if value is None:
        return DEFAULT_ENEMY_COLOR
    return _req_int(value, label, min_val=0, max_val=255)


def load_enemy_sprites(path: Path) -> EnemySpriteLibrary:
    """Load and validate an enemy Sprite Studio JSON file."""
    if not path.exists():
        raise EnemySpritesMissingError(f"Enemy sprites file does not exist: {path}")
    if not path.is_file():
        raise EnemySpritesLoadError(f"Enemy sprites path is not a file: {path}")

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise EnemySpritesLoadError(f"Failed to read enemy sprites '{path}': {exc}") from exc

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EnemySpritesLoadError(f"Invalid JSON in '{path}': {exc}") from exc

    if not isinstance(raw, dict):
        raise EnemySpritesLoadError(f"Enemy sprites root in '{path}' must be a JSON object.")

    raw_sprites = raw.get("sprites")
    if not isinstance(raw_sprites, list):
        raise EnemySpritesLoadError(f"Enemy sprites file '{path}' must contain a 'sprites' list.")

    seen_ids: set[int] = set()
    defs: list[EnemySpriteDef] = []
    for s_idx, entry in enumerate(raw_sprites):
        if not isinstance(entry, dict):
            raise EnemySpritesLoadError(f"sprites[{s_idx}] must be a JSON object.")
        sid = _req_int(entry.get("id"), f"sprites[{s_idx}].id", min_val=0)
        if sid in seen_ids:
            raise EnemySpritesLoadError(f"Duplicate enemy sprite ID {sid} in '{path}'.")
        seen_ids.add(sid)

        name = str(entry.get("description", "")).strip() or f"sprite_{sid}"
        width = _req_int(entry.get("width"), f"sprite {sid} width", min_val=1, max_val=ROOM_PIXEL_WIDTH)
        height = _req_int(entry.get("height"), f"sprite {sid} height", min_val=1)

        raw_frames = entry.get("frames")
        if not isinstance(raw_frames, list) or not raw_frames:
            raise EnemySpritesLoadError(f"Sprite {sid} must define a non-empty 'frames' list.")

        frames: list[EnemySpriteFrame] = []
        has_2_or_3 = False
        for f_idx, f_raw in enumerate(raw_frames):
            if not isinstance(f_raw, dict):
                raise EnemySpritesLoadError(f"Sprite {sid} frames[{f_idx}] must be an object.")
            raw_pixels = f_raw.get("pixels")
            if not isinstance(raw_pixels, list) or len(raw_pixels) != height:
                got = len(raw_pixels) if isinstance(raw_pixels, list) else type(raw_pixels).__name__
                raise EnemySpritesLoadError(
                    f"Sprite {sid} frame {f_idx}: expected {height} pixel rows, got {got}."
                )
            rows: list[str] = []
            for r_idx, row_str in enumerate(raw_pixels):
                if not isinstance(row_str, str) or len(row_str) != width:
                    raise EnemySpritesLoadError(
                        f"Sprite {sid} frame {f_idx} row {r_idx}: expected {width}-char pixel string."
                    )
                for ch in row_str:
                    if ch not in ("0", "1", "2", "3"):
                        raise EnemySpritesLoadError(
                            f"Sprite {sid} frame {f_idx} row {r_idx}: invalid pixel char {ch!r}."
                        )
                    if ch in ("2", "3"):
                        has_2_or_3 = True
                rows.append(row_str)
            frames.append(
                EnemySpriteFrame(
                    pixels=tuple(rows),
                    description=str(f_raw.get("description", "")),
                )
            )

        raw_mode = entry.get("color_mode")
        if raw_mode is not None:
            color_mode = _req_int(raw_mode, f"sprite {sid} color_mode")
            if color_mode not in (2, 4):
                raise EnemySpritesLoadError(
                    f"Sprite {sid} color_mode must be 2 or 4, got {color_mode}."
                )
            if color_mode == 2 and has_2_or_3:
                raise EnemySpritesLoadError(
                    f"Sprite {sid} declares color_mode=2 but uses pixel values '2' or '3'."
                )
        else:
            color_mode = 4 if has_2_or_3 else 2

        c1 = _opt_color(entry.get("color"), f"sprite {sid} color")
        if color_mode == 4:
            c2 = _opt_color(entry.get("color2"), f"sprite {sid} color2")
            default_colors: tuple[int, ...] = (c1, c2)
        else:
            default_colors = (c1,)

        anim_raw = entry.get("animation")
        frame_duration = ENEMY_DEFAULT_FRAME_TICKS
        loop = True
        if anim_raw is not None:
            if not isinstance(anim_raw, dict):
                raise EnemySpritesLoadError(f"Sprite {sid} 'animation' must be an object.")
            if "frame_duration" in anim_raw and anim_raw["frame_duration"] is not None:
                frame_duration = _req_int(
                    anim_raw["frame_duration"],
                    f"sprite {sid} animation.frame_duration",
                    min_val=1,
                )
            if "loop" in anim_raw and anim_raw["loop"] is not None:
                if not isinstance(anim_raw["loop"], bool):
                    raise EnemySpritesLoadError(f"Sprite {sid} animation.loop must be a boolean.")
                loop = bool(anim_raw["loop"])

        defs.append(
            EnemySpriteDef(
                id=sid,
                name=name,
                width=width,
                height=height,
                color_mode=color_mode,
                default_colors=default_colors,
                frame_duration=frame_duration,
                loop=loop,
                frames=tuple(frames),
            )
        )

    return EnemySpriteLibrary(sprites=tuple(defs))


def resolve_enemy_sprites_path(rel_path: str, base_dir: Path) -> Path:
    """Resolve an enemy sprites path relative to a project directory."""
    p = Path(rel_path)
    if p.is_absolute():
        return p
    return (base_dir / p).resolve()


def detect_default_enemy_sprites_path(base_dir: Path) -> str:
    """Return DEFAULT_ENEMY_SPRITES_PATH if it exists under base_dir, else ''."""
    candidate = base_dir / DEFAULT_ENEMY_SPRITES_PATH
    if candidate.is_file():
        return DEFAULT_ENEMY_SPRITES_PATH
    return ""
