from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from sprite_studio.image_import import import_raster_frames
from sprite_studio.io import load_project, save_project
from sprite_studio.models import Frame, Project, Sprite
from sprite_studio.validation import validate_project
from sprite_studio.widgets.import_dialog import ImageImportDialog
from sprite_studio.widgets.timeline import TimelineWidget


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["-platform", "offscreen"])
    return app


def _make_indexed_4color_strip(path: Path, frame_count: int = 3, height: int = 18) -> Path:
    width = 8 * frame_count
    img = Image.new("P", (width, height))
    palette = [0, 0, 0, 255, 0, 0, 0, 255, 0, 255, 255, 255] + [0] * (256 * 3 - 12)
    img.putpalette(palette)
    for f_idx in range(frame_count):
        for y in range(height):
            for x in range(8):
                img.putpixel((f_idx * 8 + x, y), (x + f_idx) % 4)
    img.save(path, format="PNG")
    return path


def test_import_raster_frames_sets_frame_descriptions(tmp_path: Path) -> None:
    png_path = _make_indexed_4color_strip(tmp_path / "strip.png", frame_count=3, height=18)
    frames = import_raster_frames(png_path, frame_count=3, direction="horizontal", target_height=18)
    assert len(frames) == 3
    assert [f.description for f in frames] == ["Frame #0", "Frame #1", "Frame #2"]
    assert all(any(c in ("2", "3") for row in f.pixels for c in row) for f in frames)


def test_import_dialog_sets_frame_descriptions(qapp: QApplication, tmp_path: Path) -> None:
    png_path = _make_indexed_4color_strip(tmp_path / "strip_dlg.png", frame_count=2, height=18)
    dlg = ImageImportDialog(image_path=png_path, target_height=18, sprite_color_mode=4)
    dlg.spin_count.setValue(2)
    frames = dlg.get_imported_frames()
    assert len(frames) == 2
    assert [f.description for f in frames] == ["Frame #0", "Frame #1"]


def test_frame_description_round_trip_and_timeline(qapp: QApplication, tmp_path: Path) -> None:
    f0 = Frame(pixels=["01230123", "32103210"], description="Frame #0")
    f1 = Frame(pixels=["00000000", "11111111"], description="")
    spr = Sprite(id=1, description="hero", height=2, color_mode=4, frames=[f0, f1])
    proj = Project(version=1, sprites=[spr])
    assert validate_project(proj) == []

    out_json = tmp_path / "proj.sprite.json"
    assert save_project(out_json, proj)
    raw = json.loads(out_json.read_text(encoding="utf-8"))
    assert raw["sprites"][0]["frames"][0]["description"] == "Frame #0"
    assert "description" not in raw["sprites"][0]["frames"][1]

    loaded = load_project(out_json)
    assert loaded.sprites[0].frames[0].description == "Frame #0"
    assert loaded.sprites[0].frames[1].description == ""

    timeline = TimelineWidget()
    timeline.set_frames(len(loaded.sprites[0].frames), 0, frames=loaded.sprites[0].frames)
    assert timeline.list_widget.item(0).text() == "Frame #0"
    assert timeline.list_widget.item(1).text() == "Frame 1"
