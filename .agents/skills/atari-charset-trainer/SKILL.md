---
name: atari-charset-trainer
description: Generate Atari 8-bit character sets (ANTIC 4/5 or ANTIC 2) and screen maps from PNG images with atari-charset-trainer. Use when a project needs charset.bin/MADS charset data, screen memory maps, or per-screen charsets built from artwork.
---

# Atari Charset Trainer

`atari-charset-trainer` turns indexed PNG artwork into an Atari 8-bit character set
(`charset.bin`, MADS `.asm`/`.dta`) plus screen maps (`*_screen.bin`, `*_screen.asm`) that
rebuild each image from those characters. It learns the glyphs (clustering + pixel-level
refinement), so it fits pictures that have more distinct 8-line cells than the charset holds.

Repository: https://github.com/grzes71/atari-charset-trainer (README in Polish, this file in English).

## 1. Install

Python 3.12+.

```bash
pip install "git+https://github.com/grzes71/atari-charset-trainer.git"
atari-charset-trainer --help
```

Or from a clone: `python main.py <command> ...` (same arguments). Dependencies: numpy, pillow.

## 2. Pick the mode

| `--mode`         | Atari mode                  | Cell  | Colours | PNG width multiple | Max glyphs |
|------------------|-----------------------------|-------|--------:|-------------------:|-----------:|
| `antic45`        | ANTIC 4/5 (GR.12/13)        | 4x8   | 4 (0..3)| 4                  | 128 usable |
| `antic45_strict` | ANTIC 4/5 with PF3 banking  | 4x8   | 4 (0..3)| 4                  | 128        |
| `antic2`         | ANTIC 2 (GR.0)              | 8x8   | 2 (0..1)| 8                  | 128        |

- `antic45`: pixel value 3 is PF2. `antic45_strict`: screen codes 128..255 reuse glyphs
  0..127 but draw value 3 as PF3; the screen map uses that bank when it fits better.
- Every mode uses 128 glyphs per 1 KB charset: screen code bit 7 selects PF3 (ANTIC 4/5) or
  inverse video (ANTIC 2), so keep `--glyphs` at 128 or less. Use `--inverse` in `antic2`
  to let the trainer use inverse video (needs CHACTL `$2F3` bit 1 set, the OS default).
- A full ANTIC 4 screen is 160x192 px = 40x24 characters; ANTIC 2 is 320x192 px.
- Pixels in ANTIC 4/5 are twice as wide as tall; artwork should be drawn at 160 px width.

## 3. Prepare the input images (strict validation)

All images go in one folder. Every PNG must be:

- **Indexed** (Pillow mode `"P"`), not RGB.
- Pixel values only `0..3` (`antic45*`) or `0..1` (`antic2`); the value is the colour register.
- Height a multiple of 8, width a multiple of 4 (`antic45*`) or 8 (`antic2`).
  `train-groups` and `benchmark` accept `--pad` / pad by default; `train` does not.
- **Same palette** in every file (first 4 or 2 RGB entries identical).

Converting RGB art to a valid indexed PNG (map each RGB colour to its register index):

```python
from PIL import Image
import numpy as np

# RGB of each colour register in order: index 0 (background), 1, 2, 3
PALETTE = [(0, 0, 0), (27, 78, 241), (248, 229, 20), (255, 255, 255)]

def to_indexed(src, dst):
    rgb = np.asarray(Image.open(src).convert("RGB"), dtype=int)
    pal = np.array(PALETTE)
    idx = np.argmin(((rgb[:, :, None, :] - pal[None, None]) ** 2).sum(-1), axis=2).astype(np.uint8)
    h, w = idx.shape
    idx = np.pad(idx, ((0, -h % 8), (0, -w % 4)))  # pad to block size with colour 0
    out = Image.fromarray(idx, mode="P")
    out.putpalette([c for rgb_ in PALETTE for c in rgb_] + [0] * (768 - 3 * len(PALETTE)))
    out.save(dst)
```

Use the game's real colour registers (COLBK/COLPF0..2) for the palette so previews match.

## 4. Workflow

### One charset for a set of images

```bash
atari-charset-trainer train  images/ out/ --mode antic45 --glyphs 128 \
    --algorithm kmeans --metric perceptual --refine
atari-charset-trainer export out/
atari-charset-trainer simulate images/ out/charset.model out/sim/
```

- `train` writes `out/charset.model` (JSON, holds glyphs, palette and metric).
- `export` writes into `out/`: `charset.bin` (8 bytes per glyph, 1024 B for 128),
  `charset_mads.asm` (`.byte`), `charset.dta` (`dta b(...)`), `charset.png` (preview),
  `glyph_usage.csv`, `training_report.txt`.
- `simulate` writes per image `<name>_screen.bin` (1 byte per character, row-major,
  width/4 or width/8 bytes per row), `<name>_screen.asm`, `<name>_reconstructed.png`,
  `<name>_overlay.png` (errors in red), difference maps.

### One charset per screen or per group of screens (multi-screen games)

```bash
atari-charset-trainer train-groups images/ out/ --metric perceptual --refine            # per screen
atari-charset-trainer train-groups images/ out/ --groups 3 --metric perceptual --refine # 3 auto groups
atari-charset-trainer train-groups images/ out/ --group-file groups.txt                 # by hand
```

`groups.txt`: one line per group, `name: screen1.png screen2.png`. Each group gets
`out/<group>/` with the model, all export files and `simulation/` screen maps;
`out/groups.json` / `groups_report.txt` list which images use which charset and their error.
Accepts every `train` option plus `--pattern` (filename glob) and `--pad`.

### Measuring quality

```bash
atari-charset-trainer benchmark images/ --pattern '*.png' --metric perceptual --refine --seeds 0,1,2
```

Reports `pixel_error_pct` (wrong pixels) and `perceptual_error` (blurred difference, 0..255);
lower is better. Use it to compare settings before committing assets.

## 5. Options that matter

| Option | Default | Use |
|---|---|---|
| `--glyphs N` | 128 | Charset size, including pinned glyphs. Max 128 on real hardware. |
| `--algorithm kmeans\|kmedoids` | kmeans | kmeans is best in benchmarks. |
| `--metric hamming\|perceptual` | hamming | `perceptual` for dithered/shaded art; `hamming` for crisp line art. |
| `--refine` | off | Pixel-level glyph improvement. Recommended. |
| `--pin FILE` | none | Keep font/digits/HUD glyphs unchanged: indexed `.png` in the target mode, or raw `.bin`/`.fnt`. They get screen codes `0..F-1`. |
| `--restarts N` | 1 | Train N times, keep the best (small gains, N times slower). |
| `--blur`, `--hamming-weight` | 1.5, 0.25 | Perceptual metric tuning; higher hamming weight keeps exact pixels. |
| `--cost-matrix "0,1;1,0"` | none | Custom per-colour error costs (not with `perceptual`). |
| `--glyph-grid WxH` | none | Learned glyphs made of WxH "fat pixels" (e.g. `2x2`: 4x4 cells per 8x8 glyph). Train once on many images, then reuse the charset via `--pin` for new images. |
| `--inverse` | off | `antic2` only: glyphs may also be shown in inverse video (screen codes 128..255), e.g. a solid block reuses the space glyph. Recommended for GR.0 art. |
| `--init kmeans++\|random` | kmeans++ | `random` reproduces pre-1.2.0 seeding. |

Training is randomised and `train` is not seeded, so two runs can differ slightly. For
reproducible output use the Python API with `np.random.seed(...)` (section 7).

## 6. Using the output on the Atari (MADS)

```asm
        org $4000              ; charset must start on a 1 KB boundary
charset ins 'out/charset.bin'

screen  ins 'out/sim/title_screen.bin'   ; 40x24 bytes for a full ANTIC 4 screen

        lda #>charset
        sta CHBAS              ; $2F4 (shadow of CHBASE $D409)
```

- Point the display list LMS at `screen` (mode line `$04` for ANTIC 4, `$05` for ANTIC 5,
  `$02` for ANTIC 2; add `$40` for LMS on the first line).
- Set COLBK/COLPF0..2 (and COLPF3 for `antic45_strict`) to the palette used in the PNGs.
- Per-screen charsets: load `out/<group>/charset.bin` for each group and switch CHBAS when
  the screen changes; mid-screen switching needs a DLI writing CHBASE (`$D409`).

## 7. Python API

```python
import numpy as np
from dataset import Dataset
from metrics import PerceptualMetric
from fit import fit_charset
from exporter import save_model, export_all
from simulator import run_simulation

np.random.seed(0)
ds = Dataset("images", mode="antic45")              # pad=True, pattern="*.png" also accepted
metric = PerceptualMetric(ds.colormap, ds.palette_size, pixel_aspect=ds.mode_spec.pixel_aspect)
glyphs, iters = fit_charset(ds.blocks, metric, 128, algorithm="kmeans", refine=True,
                            palette_size=ds.palette_size)
save_model("out/charset.model", glyphs, ds.colormap, "antic45", "kmeans", iters,
           {"total_blocks": len(ds.blocks)}, metric_config=metric.config())
export_all("out/charset.model", "out")
run_simulation("images", "out/charset.model", "out/sim")
```

Modules are top-level (`dataset`, `fit`, `metrics`, `exporter`, `simulator`, `groups`,
`benchmark`), installed by `pip install`.

## 8. Troubleshooting

| Error | Fix |
|---|---|
| `is not an indexed PNG (mode 'P')` | Convert with the snippet in section 3. |
| `Invalid image size` | Pad/crop to multiples of 8 (height) and 4/8 (width), or use `--pad` where available. |
| `pixel values outside 0..N` | Image uses more palette entries than the mode allows; remap colours. |
| `Palette mismatch` | All PNGs must share the same first 4 (or 2) palette entries. |
| `cost matrix size ... does not match` | 4x4 for `antic45*`, 2x2 for `antic2`. |
| `pinned glyphs do not fit` | More unique pinned blocks than `--glyphs`; trim the pin image. |
| Result looks blocky | Expected with 128 glyphs over many screens: use `train-groups` (per screen/group), `--metric perceptual --refine`, and check `*_overlay.png`. |
