# Specification: Room Editor for an Atari 8-bit Game (PySide6)

Document version: 8.0

## 1. Purpose and scope

A desktop application written in Python with a PySide6 GUI, used to:

1. design the game's rooms ("komnaty") and the connections between them,
2. define object groups (indexed PNG image + pixel mapping + one or more named ANTIC 4 palettes) and objects (rectangular stamp regions cut from the group's PNG, with `1..16` animation frames and PAL 50 Hz `animation_speed`),
3. place objects in rooms (each room is 40×24 characters in ANTIC 4 text mode, 160×192 logical pixels) with layered z-order support and per-row `(group, palette)` DLI assignment,
4. define global movement strategies and per-room horizontal **enemy areas** populated with 2-colour/4-colour PMG enemies linked from an external Sprite Studio JSON file (`sprites/enemies.sprite.json` by default),
5. save and load the whole project to a `.yaml` (version 8, backwards-compatible load for versions 6 and 7) file with derived glyph tables (including dedicated animation `cells`/`frames` slots) and compact lossless compression of repeated patterns.

**Out of scope:** export to a binary / MADS `.fnt` format or enemy compiler output (done by separate game scripts from the YAML), the game's status panel (handled independently in game code), game emulation, and pixel-level image painting inside the editor (indexed PNG files and enemy sprite JSON files are loaded read-only from disk).

## 2. Glossary

| Term | Meaning |
|---|---|
| Room | A rectangle of fixed size 40×24 characters (ANTIC 4 mode, 160×192 logical pixels, 320×192 at 2:1 aspect). Has a name and an ID (1–255). Stores an ordered list of object instances, not raw characters. |
| Room group | A set of rooms linked by adjacency on the canvas (computed automatically). |
| Source image (PNG) | An indexed (palette, mode `P`) PNG using only palette indexes `0–3`, with width a positive multiple of `4` and height a positive multiple of `8`. |
| Pixel mapping | A permutation mapping PNG palette indexes `0–3` to ANTIC 4 2-bit pixel values (`00`=COLBK, `01`=COLPF0, `10`=COLPF1, `11`=COLPF2/COLPF3). |
| Glyph | A `4×8`-pixel ANTIC 4 character cell (8 bytes, 2 bits per pixel). |
| Glyph table | Derived per-group table assigning deterministic codes `1..127` (`static_unique + dedicated_slots <= 127`) in one pass across unique non-empty constant/static glyphs and dedicated animation slots owned by varying cells of animated objects. Code `0` is reserved and always empty (`0000000000000000`). |
| Object group | A unique name + one linked indexed PNG + one pixel mapping + ordered list of named 5-color ANTIC 4 palettes (`>= 1`, unique names within the group; first palette is the default) + derived glyph table (`≤ 127` glyphs total). |
| Named palette | A group palette entry (`name` + `COLBK, COLPF0..COLPF3` PAL colour bytes). Does not affect glyphs or the 127-glyph budget. |
| Row assignment | A per-row pair `(group, palette)` (`RowAssignment`) determining both the charset (`.fnt` / glyph table) and the 5 ANTIC 4 colours used to render that character row (`0..23`). |
| Object | A named rectangular stamp defined by `1..16` equal-sized `frames` (`{x, y, w, h, duration?}` in glyph units, optional `duration` `0..255` defaulting to `0`), optional flat non-overlapping frame `groups` (`[{first, last, repeat}]`), `animation_speed` (`0..255` PAL 50 Hz VBLANK ticks; animated iff `len(frames) >= 2 and animation_speed > 0`), ID (`1–255`), tags, `non-blockable`, `pickable`, and `colpf3`. |
| Object instance | A placement of an object in a room: `(object ID, x, y, amount)` where `x in 0..39`, `y in 0..23`, and optional `amount in 0..255` (default `0`, pickable objects only; omitted in YAML when `0`; for `repeat-x`/`repeat-y`/`repeat-xy`, `amount` applies to **each** repeated copy). |
| Tag | A globally defined label (e.g. `ladder`, `teleport`) assigned to objects. |
| Teleport | A bidirectional link between two points in rooms, independent of adjacency. |
| Enemy sprite library | External Sprite Studio v1 JSON file (`sprites/enemies.sprite.json` by default) linked by relative POSIX path in `settings.enemy_sprites`; read-only in the Room Editor; defines enemy sprites by numeric `id`, informational `description` name, `width`/`height`, 2-colour (`1` hardware player) or 4-colour (`2` hardware players, GTIA OR-mix `color | color2`), default PAL colour(s), and animation frames/timing. |
| Movement strategy | Globally defined strategy name (`strategies` list) assignable (`0` or `1`) to each enemy placement (empty = standing); unique case-insensitively and after the same Polish-safe identifier sanitization as tags; behaviour is defined by the game engine, not the editor. |
| Enemy area | Per-room horizontal band (`name`, inclusive `first_row..last_row` in `0..23`, full room width, minimum height `1` text row = `8` scanlines, non-overlapping with other areas in the room, touching rows allowed) holding an ordered list of enemy placements whose total hardware player budget is `<= 2`. |
| Enemy placement | Enemy inside an enemy area (`sprite` numeric ID, `x` in `0..160 - width` colour clocks, `y` height of bottom edge above area bottom in scanlines `0..band_height - 1` defaulting to `0`, optional `strategy`, plain-data `speed` enum `slow \| medium \| fast` defaulting to `medium`, optional plain-data `pause` integer `0..255` seconds or `None` when off, and `colors` list of `1` PAL byte for 2-colour or `2` PAL bytes for 4-colour sprites). |

## 3. Functional requirements

### 3.1 Rooms and connections (canvas)

- **F-1.** A canvas with a grid. Each room occupies one grid cell (cell size proportional to the 40×24 ANTIC 4 display aspect `320:192` = `5:3`). Rooms can be freely added, moved and deleted. While dragging, a room **snaps to the grid**, and therefore to its neighbours.
- **F-2.** Each room has a **name** (unique in the project) and a **numeric ID 1–255** (unique, assigned automatically as the lowest free value; the user may change it). The project cannot exceed 255 rooms.
- **F-3.** Two rooms whose edges touch (left/right/top/bottom) are connected. Each room edge has **at most one neighbour**; two rooms cannot occupy the same grid cell.
- **F-4.** **Passage condition:** the hero can cross an edge only where there is free space both in the room he leaves and in the room he enters (left/right edges span `24` rows `0..23`; top/bottom edges span `40` columns `0..39`). **Free space = a cell with no blocking object** (i.e. only blockable objects — `non-blockable = false` — block on cells with code ≠ 0; `non-blockable` objects and code `0` cells never block, regardless of whether they overlap). One-way passages do not exist: if a room has an "exit" but no room is attached on the other side, the game will not let the hero leave. The editor only **visualizes** potential passages (see 3.6); the game implements the logic.
- **F-5.** **Room groups** are computed automatically from adjacency (connected components). There may be any number of groups on the canvas, including single-room groups. Groups are not stored in the file (they are computed on load). The editor highlights them visually (e.g. with a frame color) and allows moving a whole group together.
- **F-6.** **Teleports:** a bidirectional link between two endpoints. Each endpoint = `(room ID, x, y)` within the `40×24` room (`x in 0..39`, `y in 0..23`). Endpoints may lie in rooms of different groups, in rooms of the same group, or in the same room (a teleport from a room to itself). Visualization: a line with arrows at both ends between rooms on the canvas.
- **F-7.** **Start room and hero start position:** exactly one per project (`room ID` + `x in 0..39, y in 0..23`). Marked on the canvas with an icon.

### 3.2 Indexed PNG images, pixel mapping, and palettes

- **F-8.** **PNG requirements & loading:** Each object group links **one indexed PNG** (mode `P`). Validated on import and every reload:
  - Must be a valid indexed PNG using **only palette indexes `0–3`**.
  - Width must be a positive multiple of `4` pixels and height a positive multiple of `8` pixels.
  - Colours stored in the PNG file's palette are ignored by the game (only used in the optional *"As in file"* editor preview).
  - Reloading an updated PNG re-validates the PNG, all object regions, the 127-glyph limit, and the glyph table; objects whose region became invalid or that exceed the limit are flagged as errors without automatically deleting data.
- **F-9.** **Character rendering mode (ANTIC 4):** Each glyph is `8` rows × `4` pixels of `2` bits each (pixels are `2:1` wide; a full `40×24` room is `160×192` logical pixels / `320×192` at 2:1 display aspect). Pixel value mapping: `00` → `COLBK`, `01` → `COLPF0`, `10` → `COLPF1`, `11` → `COLPF2` (codes `0–127`) or `COLPF3` (codes `128–255`).
- **F-10.** Each object group owns an ordered list of **named palettes** (always at least 1, never 0; unique names within the group). Each palette defines `COLBK` (default 0), `COLPF0`, `COLPF1`, `COLPF2`, `COLPF3`.
  - The **first palette** of the group is its default palette.
  - A newly created group gets one palette named `"default"` initialized from global application settings (`Settings.default_palette`).
  - Palettes support **Add** (initialized as a copy of the currently selected palette, or global default if none, with a unique free name), **Duplicate**, **Rename** (updates all `(group, palette)` room row references; undoable), **Reorder** (move up/down; preserves explicit room row palette names), and **Delete** (refused on the last remaining palette; if used by room rows, lists affected rooms/rows for confirmation and falls back those rows to the group's first palette; undoable).
  - Palettes are purely visual: they never change the glyph table, 127-glyph limit, regions, `colpf3`, or pixel mapping.
- **F-11.** Colors are chosen from the **Atari PAL palette** (256 values; bit 0 ignored) backed by `room_editor/data/pal_palette.json`.
- **F-12.** **Pixel mapping (per group):** Maps each PNG palette index `0..3` to a distinct ANTIC 4 pixel value (`00`, `01`, `10`, `11`). Must be a permutation of `(0, 1, 2, 3)` (default identity `[0, 1, 2, 3]`). Configurable in the PNG import dialog and later via **Pixel Mapping...** with a live 2:1 preview (rendered using the group's currently selected preview palette).
  - Whichever PNG index maps to `00` (`COLBK`) defines **empty pixels**. Any `4×8` glyph containing only `00` pixels becomes character code `0` (reserved empty glyph) and does **not** count toward the 127 limit.
  - **Transparency consequence:** A cell of pure `COLBK` (`00`) is code `0` and is always **transparent** in rooms (under both `non-blockable` and blockable overlap/draw-order rules, never overwriting cells beneath it and never blocking hero passage).
  - Changing the mapping re-evaluates all objects in the group; if the new mapping would make an object all-empty, exceed 127 unique glyphs, or create blockable room overlaps, the editor refuses the change and lists the conflicting objects.

### 3.3 Objects, glyph tables, and tags

- **F-13.** **Object:** name unique **within its group** (compiled `OBJ_<GROUP>_<NAME>` symbol globally unique), globally unique ID `1–255`, belongs to one group, defined by `1..16` equal-sized rectangular **frames** (`frames: [{x, y, w, h, duration?}, ...]` in **glyph units**; `1` unit = `4×8` pixels; `1 <= w * h <= 255`, all lying inside the group's PNG; `duration` `0..255` defaulting to `0`), `animation_speed` (`0..255` PAL 50 Hz VBLANK ticks; `50` = 1.00 s, `1` = every tick, `0` = static), zero or more tags, a `non-blockable` flag (default off), a `pickable` flag (default off), and a `colpf3` flag (default off). Total limit: `255` objects per project.
  - **Animation rule:** An object is **animated** iff `len(frames) >= 2 and animation_speed > 0`. Otherwise it is static (any extra frames, per-frame `duration` overrides, and frame `groups` are kept in YAML/editor UI, ignored at runtime, and consume 0 glyph slots). Looping order is `0 -> 1 -> ... -> N-1 -> 0` (all instances in a room stay synchronized via shared dedicated charset slots). Each frame `k` stays on screen for its effective duration (`duration` if `> 0`, else `animation_speed`) before transitioning (including wrap `N-1 -> 0`). Flat contiguous non-overlapping **frame groups** (`last - first + 1 >= 2`, `repeat` `1..255` total passes) repeat `[first..last]` `repeat` times before continuing; the group pass counter initializes to `repeat` whenever `first` is entered from outside the group (or at frame 0 / wrap) and is not reset on loop-backs inside the group. Neither durations nor frame groups affect glyph accounting, slots, or patterns.
  - **COLPF3 flag:** When `colpf3` is on, all non-empty cells of the object use codes `+128` (`129..255`), drawing the same glyph shapes with `COLPF3` instead of `COLPF2` for value `11`. Empty cells remain code `0` (never `128`). `colpf3` creates **no new glyphs** and has **no effect** on the 127-glyph limit.
- **F-14.** **Stamp Image window, frames & 127-glyph budget:**
  - Displays the group's indexed PNG at 2:1 pixel aspect with zoom/scroll, a `4×8`-pixel grid overlay, snapped drag selection (in glyph units), an *"As in file"* palette toggle, a *"Preview with COLPF3"* toggle, live group counter (`used/127`, showing static + dedicated breakdown), per-object breakdown (`constant`, `varying`, `dedicated slot(s)`), signed frame-selection delta (`+N`, `-N`, or `0` slots), a multi-select horizontal frame strip (`1..16`, `+ Add Frame`, `Replace Frame`, `Move Left`/`Right`, `Remove Frame`) with size-locking to frame 0, per-frame **"Frame time"** spin box (`0..255` ticks) with effective time readout (`= X.XX s` / `= object's X.XX s`), flat **frame groups** (`Group frames`, `"Loop repeat"` `1..255` spin box with tooltip `"number of passes through this group before continuing; 1 = once"`, `Select Group`, `Ungroup`, bracket/colour markers `[F..F]×R`, move whole group cleanly as a unit when the entire group is selected), total animation cycle length across group passes (ticks and seconds), and **Play/Stop Preview** following group playback and per-frame effective PAL 50 Hz durations.
  - **Frame operation rules for groups:** removing a frame inside a group shrinks it (groups `< 2` frames dissolve); reordering frames inside a group preserves bounds; moving a frame out of a group's range removes it from that group (dissolving if `< 2`); moving an outside frame strictly into the middle of a group (`first < to <= last`) adds it to the group (placing at `first` or `last + 1` leaves it outside); `+ Add Frame` appends outside any group; selecting all frames of a group and pressing `Move Left`/`Right` moves the entire group as a unit (or swaps two adjacent groups intact).
  - **Cell classification & single-pass deterministic glyph table (`1..127`):** For each group, cells of every object's active frames are classified using their mapped 8-byte ANTIC 4 bitmaps (all-zero = empty pattern):
    - **Constant cell:** identical 8-byte pattern in every frame (including empty in every frame → code `0`). Treated as an ordinary static cell: non-empty constant cells share the deduplicated static pool and consume `0` dedicated animation slots.
    - **Varying cell:** pattern differs across at least two frames (using all-zero on empty frames). Takes a dedicated slot never shared across objects or with the static pool; **varying cells of the same object with identical per-frame byte sequences share one dedicated slot**.
    - Assigning codes in **one pass** with one counter `1..127` (ascending object ID, cells row-major): first-seen static/constant bitmaps and first-seen varying sequence keys take the next code sequentially (`static_unique + dedicated_slots <= 127`), initialized with frame `0` in the charset. Budget is recomputed from scratch on every frame/object/PNG/mapping change (adding a frame may raise or lower usage).
  - An object consisting solely of empty (`00`) glyphs across its active frames is invalid and rejected. Creating/updating an object that would exceed `127` slots is rejected with a message showing needed vs free slots.
- **F-15.** **Tags:** global tag list (add, rename, delete with confirmation).

### 3.4 Room layout, draw order, and overlapping

- **F-16.** A room is a grid of **40×24 cells** (`x in 0..39`, `y in 0..23`) storing an **ordered list of object instances** `(object ID, x, y, amount)`. Pickable object instances support a per-instance `amount in 0..255` (default `0`; non-pickable instances must keep `amount == 0`). For `non-blockable` instances, list order is their **z-order** (later in the list = drawn later = on top). Newly placed non-blockable instances are appended at the top of the z-order.
- **F-17.** **Object group and palette per row:** each of the **24** rows (`0..23`) has an assigned pair **`(group, palette)`** (`RowAssignment`, 24 DLIs — glyph table + palette). Default for a new room: one `(group, palette)` pair for all 24 rows, individually changeable per row or row range. Changing the group selector in the Room Editor preserves a same-named palette if present in the new group, or falls back to the new group's first (default) palette otherwise.
- **F-18.** **Faithful rendering & draw order:** the room is composed into a **40×24** grid of character codes (`0..255`, derived from each object's region, glyph table, and `colpf3` flag) in two layers before rendering each row `y` using its assigned `room.row_groups[y].group` glyph table and `room.row_groups[y].palette` colors:
  1. **Layer 1 (background / non-blockable):** all `non-blockable` instances drawn in z-order (earlier → later).
  2. **Layer 2 (foreground / blockable):** all blockable instances drawn after (on top of) Layer 1. Because blockable instances never overlap each other, their relative order does not affect appearance.
  3. **Transparency:** character code `0` (including any pure-`COLBK` cell in an object) is transparent and never overwrites a non-zero character underneath, in either layer.
  4. **Cross-group rows:** each cell `(x, y)` is rendered using the glyph table of `room.row_groups[y].group` and the palette of `room.row_groups[y].palette` (even if the placed object belongs to a different group; exposed in pure model form as `render_room_row_rgb`). If the cell's base code `(code & 0x7F)` is not present in that row group's glyph table, the cell is drawn as empty (and validation emits `OBJECT_ROW_GROUP_MISMATCH`).
- **F-19.** **Editing tools:** Stamp (`S`), Eraser (`E` — removes the topmost visible instance with a non-zero cell under the cursor), Fill (`F`), Line (`L`), Rectangle (`R`), Select (`V` — click selects topmost visible instance, drag marquee selects intersecting instances) with Copy/Cut/Paste/Delete, Undo/Redo, Grid (`G`), Zoom (`Ctrl+wheel`), and **Z-order arrangement** for non-blockable instances (Bring to Front `Ctrl+Shift+]`, Move Up `Ctrl+]`, Move Down `Ctrl+[`, Send to Back `Ctrl+Shift+[`, also available via right-click context menu).
- **F-20.** Selection panel: object list with previews (including COLPF3 colors and synchronized UI-only **Preview Palette** selector; does not alter project data), filterable by group and tag; 24-row gutter displaying a 5-color swatch chip + group/palette label per row and supporting single-row, Shift-range, and *"Set All 24 Rows"* `(group, palette)` assignment (all undoable).
- **F-21.** **Overlapping rules:**
  - **Blockable + blockable:** MUST NOT overlap on active (non-empty in any frame for animated objects, or non-zero in frame 0 for static objects) cells and cannot extend beyond **40×24** (`x + w <= 40`, `y + h <= 24`).
  - **Animated objects & row groups:** An **animated** object (`len(frames) >= 2 and animation_speed > 0`) MUST NOT be placed on any row whose assigned `row_groups[y].group` differs from the object's group (`ANIMATED_OBJECT_ROW_GROUP_MISMATCH`).
  - **Non-blockable:** MAY overlap other non-blockable instances and MAY lie under/over blockable instances (checked only against **40×24** bounds and the animated row-group rule above).
  - Objects with validation errors (missing/invalid group PNG, region out of image, all-empty, or exceeding 127 glyphs) cannot be placed in rooms until fixed.
  - **Changing `non-blockable` from ON to OFF:** if existing room placements of that object would create blockable-vs-blockable overlaps on non-zero cells, the editor warns, lists the conflicting rooms and coordinates, and refuses the change until conflicts are resolved.
  - Deleting a used object requires confirmation and removes its instances.

### 3.4b Enemy areas, enemy placements, movement strategies, and sprite file link

- **F-21a.** **Enemy sprite file link (`settings.enemy_sprites`):**
  - Stored as a POSIX path relative to the project `.yaml` file (default `sprites/enemies.sprite.json` when present for newly created projects; omitted in YAML when empty).
  - Read-only Sprite Studio v1 JSON (`version: 1`, `sprites: [...]`). Supports a **Reload Enemy Sprites** action (`Project -> Reload Enemy Sprites` and in **Settings**).
  - If the linked file is missing or invalid, the editor warns clearly and preserves every enemy placement (marking unknown sprite IDs as errors; never silently dropping placements).
- **F-21b.** **Movement strategies (`strategies`):**
  - Global ordered list of strategy names configured in **Settings** (Add, Rename, Delete).
  - Names must be valid after the same Polish-safe identifier sanitization as tags (`sanitize_strategy_identifier`) and unique both case-insensitively and after sanitization.
  - Renaming a strategy updates all referencing enemies across all rooms (undoable). Deleting a used strategy asks for confirmation and clears `strategy` (to standing / `""`) on affected enemies (undoable). The editor does not define strategy runtime behaviour.
- **F-21c.** **Enemy areas (`rooms[].enemy_areas`):**
  - Each room defines zero or more horizontal **enemy areas** spanning the full `40`-cell (`160` colour clocks) width of the room: `name` (non-empty, unique within the room; names may repeat across different rooms), inclusive `first_row` and `last_row` (`0 <= first_row <= last_row <= 23`), and an ordered `enemies` list.
  - Minimum height is **1 text row** (`8` scanlines), matching row-based palette definitions; no minimum height is derived from enemy sprite height.
  - Areas within a room must be disjoint (non-overlapping row ranges; touching ranges such as `0..5` and `6..10` are valid). Operations that would overlap, exceed `0..23`, or shrink below 1 row are refused with a clear message.
- **F-21d.** **Enemy placements & hardware budget:**
  - Each placement inside an area has `sprite` (numeric sprite ID), `x` (horizontal position in colour clocks `0..160 - width`; UI snaps to 4-clock cell boundaries by default and allows 1-clock steps via `Shift`/`Alt` or spin box), `y` (height of the enemy's **bottom edge** above the bottom scanline of the area, in scanlines `0..(last_row - first_row + 1) * 8 - 1`, default `0`; UI snaps vertical drag to 8-scanline cells by default and 1-scanline steps via `Shift`/`Alt` or spin box; omitted in YAML when `0`), optional `strategy` (`0` or `1` name from `strategies`; omitted in YAML when empty = standing), `speed` (`slow`, `medium`, or `fast`, default `medium`; always editable even without a strategy; omitted in YAML when `medium`), `pause` (off/`None` by default, or integer `0..255` seconds; `0` is a valid checked state distinct from off/`None`; omitted in YAML when off), and `colors` (PAL bytes: `1` value for 2-colour sprites, `2` values for 4-colour sprites, defaulting to sprite definition colours if present or `$0E` white). Strategy, `y`, `speed`, and `pause` are independent plain data fields whose runtime behaviour is defined by the game engine, not the editor.
  - **Vertical placement (`y`), bottom anchor & preview clipping:** The enemy's bottom edge sits at `(last_row + 1) * 8 - y` scanlines (so `y = 0` places feet on the band bottom). Because the bottom edge is the anchor, standing (`y = 0`) enemies stay attached to the bottom when resizing the area; resizing an area so its new height in scanlines would become `<= enemy.y` is refused with a message naming the affected enemies and their `y` values (never silently clamped). If a sprite extends above the top of the band (because it is taller than the band or has a large `y`), the preview clips it to the band; this is never an error and there is no check of sprite height against band height.
  - **Hardware player budget:** A 2-colour enemy uses `1` hardware player; a 4-colour enemy uses `2` hardware players. Total players per area MUST be `<= 2` (valid: empty, one 2-colour, two 2-colour, or one 4-colour; invalid: 4-colour + anything, or `>= 3` enemies). Operations exceeding the budget are refused with a message.
  - Enemy list order is meaningful (determines future hardware player assignment) and is preserved verbatim on save/load.

### 3.5 Saving and loading the project (YAML v8)

- **F-22.** Single `.yaml` file written with integer `version: 8`. Loading `version: 6` or `version: 7` remains supported for backwards compatibility (missing `y` defaults to `0`, `speed` defaults to `medium`, `pause` defaults to `None`/off; saving writes `version: 8`). Any other version (including versions 1–5) or missing version fails with `UnsupportedVersionError`.
- **F-23.** Group PNG images and the optional enemy sprite JSON (`settings.enemy_sprites`) are **linked only**, as **POSIX paths relative** to the project `.yaml` file (never embedded). Missing PNG files trigger a warning and let the user point to a replacement PNG on load; missing or invalid enemy sprite files trigger a warning while keeping all enemy placements intact.
- **F-24.** Saved data: `settings` (including optional `enemy_sprites` omitted when empty), `tags`, optional `strategies` (omitted when empty), `object_groups` (each with `name`, `image`, `pixel_mapping`, ordered `palettes`, and derived `glyphs` table containing static `{code, data, src}` and dedicated `{code, data, object, cells, frames}` entries, where `frames[0] == data`), `objects` (each with `id`, `name`, `group`, `tags`, `non-blockable`, `pickable`, `colpf3`, `animation_speed`, `frames: [{x, y, w, h, duration?}, ...]` omitting `duration` when `0`, and optional `groups: [{first, last, repeat}, ...]` sorted by `first` and omitted when empty), `rooms` (`placed` entries omit `amount` when `0`; when present on a repeated entry, `amount` applies to **each** repeated copy; optional `enemy_areas` omitted when empty, sorted by `(first_row, last_row, name)`, with each area storing `name`, `rows: [first_row, last_row]`, and ordered `enemies` where `y` is omitted when `0`, `strategy` is omitted when empty, `speed` is omitted when `medium`, and `pause` is omitted when off/`None`), `teleports`, `start`. Room groups are computed on load and not saved.
  - On load, after loading PNGs, the editor recomputes each group's `glyphs` table (both static entries and dedicated `cells`/`frames` slots), flagging any discrepancies in `glyph_table_mismatches`.
  - Current game-side compiler ([`scripts/rooms_compile.py`](../scripts/rooms_compile.py)) accepts YAML v6, v7, and v8 and ignores `settings.enemy_sprites`, `strategies`, and `rooms[].enemy_areas` (including `y`, `speed`, and `pause`; enemy binary export is a separate future task).
- **F-25.** **Two-layer instance compression (lossless, deterministic):**
  - **Blockable instances** are written **first**, compressed per `(object_id, amount)` group via the greedy largest-rectangle algorithm (`repeat-x`, `repeat-y`, `repeat-xy` with step `(w, h)` across the `40×24` grid; tie-break: largest area, smallest `y`, smallest `x`, greater width), sorted by `(y, x, object)`.
  - **Non-blockable instances** are written **after** blockable instances in exact **z-order**. Only consecutive runs in z-order of the same `(object_id, amount)` forming a gapless row-major tiling (`repeat-x`, `repeat-y`, `repeat-xy`) are merged, preserving relative draw order verbatim.
- **F-26.** **Loading & round-trip:** entries in `placed` are expanded onto the `40×24` grid in file order without re-sorting non-blockable instances; `enemy_areas[].enemies` order is preserved verbatim. `save → load → save` yields an identical model (including z-order, 24 `(group, palette)` row assignments, named group palettes, glyph tables, strategies, and enemy areas with `y`/`speed`/`pause`) and a byte-for-byte identical file.

Example YAML v8 fragment:

```yaml
version: 8
settings:
  default_palette: {colbk: 0, colpf0: 40, colpf1: 202, colpf2: 148, colpf3: 15}
  enemy_sprites: sprites/enemies.sprite.json
tags: [ladder, teleport, wall]
strategies: [patrol, chase]
object_groups:
  - name: walls
    image: images/walls.png
    pixel_mapping: [0, 1, 2, 3]
    palettes:
      - {name: day, colbk: 0, colpf0: 40, colpf1: 202, colpf2: 148, colpf3: 15}
      - {name: night, colbk: 0, colpf0: 116, colpf1: 136, colpf2: 146, colpf3: 10}
    glyphs:
      - {code: 1, data: "55AA55AA55AA55AA", src: [0, 0]}
      - {code: 2, data: "FF00FF00FF00FF00", object: 3, cells: [[0, 0]], frames: ["FF00FF00FF00FF00", "00FF00FF00FF00FF"]}
objects:
  - {id: 1, name: brick, group: walls, tags: [wall], non-blockable: false, pickable: false, colpf3: false, animation_speed: 0, frames: [{x: 0, y: 0, w: 1, h: 1}]}
  - id: 3
    name: torch
    group: walls
    tags: []
    non-blockable: true
    pickable: false
    colpf3: true
    animation_speed: 8
    frames:
      - {x: 1, y: 0, w: 1, h: 1, duration: 12}
      - {x: 2, y: 0, w: 1, h: 1}
rooms:
  - id: 1
    name: K1
    pos: [0, 0]
    row_groups:             # 1 entry (all 24 rows) or 24 entries ("group" = first palette, or {group, palette})
      - walls
      - {group: walls, palette: night}
      # ... total 24 entries when mixed, or [walls] when uniform
    placed:
      - {object: 2, x: 0, y: 0, repeat-x: 40}
      - {object: 3, x: 0, y: 22, repeat-xy: [40, 2]}
      - {object: 1, x: 20, y: 10}
    enemy_areas:
      - name: corridor
        rows: [12, 18]
        enemies:
          - {sprite: 1, x: 40, y: 16, strategy: patrol, speed: fast, pause: 3, colors: [31]}
          - {sprite: 2, x: 96, colors: [79]}
teleports:
  - {a: {room: 1, x: 5, y: 10}, b: {room: 2, x: 30, y: 21}}
start: {room: 1, x: 3, y: 21}
```

#### Note for Game-Side Scripts: Glyph Table Format, `.fnt` Generation, and Room Composition

Game-side conversion/build scripts do **not** need to read PNG files; everything required to build `.fnt` charsets, animations, and room data is stored directly in the YAML v6/v7/v8 file:

1. **Generating the 1024-byte `.fnt` charset for each object group:**
   - Allocate `1024` zero bytes (`128` characters × `8` bytes).
   - **Code `0`** stays `8` zero bytes (`0000000000000000`) — reserved empty / transparent character.
   - For each entry (`{code, data, src}` or `{code, data, object, cells, frames}`) in `group.glyphs` (`1 <= code <= 127`):
     - Decode `data` (16 uppercase hex characters = 8 bytes, already mapped to ANTIC 4 bit pairs: bits `7..6` = pixel 0, `5..4` = pixel 1, `3..2` = pixel 2, `1..0` = pixel 3, row 0 first; equals `frames[0]` for dedicated entries).
     - Write those 8 bytes at byte offset `code * 8`.
   - At runtime in ANTIC 4, **codes `128..255`** automatically use the exact same `8`-byte shapes as `0..127` (`offset = (code & 0x7F) * 8`) with pixel value `%11` displayed using `COLPF3` instead of `COLPF2`.
2. **Computing each object's character matrix:**
   - Constant/static non-empty `4×8` cells match one `{code, data, src}` entry in the group's `glyphs` table (`code` in `1..127`); varying cells of an animated object take their shared dedicated entry's `code` matched by `(dx, dy)` in `cells`; an all-zero cell across all frames (`0000000000000000`) becomes code `0`.
   - If `object.colpf3` is `true`, add `128` to every non-zero cell (`code + 128` → `129..255`), leaving `0` cells as `0` (never `128`).
3. **Expanding and composing rooms (`40×24`):**
   - Each room's `placed` list contains **blockable entries first**, followed by **non-blockable entries in z-order**.
   - Expand `repeat-x: N`, `repeat-y: N`, and `repeat-xy: [W, H]` in row-major order (`for iy in 0..H-1: for ix in 0..W-1`) with step `(obj.region.w, obj.region.h)`.
   - Pass 1: draw all `non-blockable` instances in file order; Pass 2: draw all blockable instances on top. Skip code `0` cells. Render row `y` (`0..23`) with the `.fnt` of `row.group` and the `colbk, colpf0..colpf3` entry named `row.palette` (defaulting to `palettes[0].name` if shorthand string) in `group.palettes`.

### 3.6 Validation

- **Errors:**
  - project-level: no start room, start outside `40×24` (`x in 0..39`, `y in 0..23`), `> 255` rooms, `> 255` objects, duplicate names or IDs, invalid enemy sprites JSON file (`ENEMY_SPRITES_INVALID`), invalid strategy name (`INVALID_STRATEGY_NAME`), duplicate strategy name case-insensitively or after identifier sanitization (`DUPLICATE_STRATEGY_NAME`);
  - object groups: group without PNG image (`GROUP_NO_IMAGE`), group with invalid PNG format/mode/indexes/dimensions (`GROUP_INVALID_IMAGE`), invalid pixel mapping (`GROUP_INVALID_PIXEL_MAPPING`), group exceeding `127` unique glyphs (`GROUP_GLYPH_LIMIT_EXCEEDED`), group with empty palette list (`GROUP_NO_PALETTES`), empty palette name (`EMPTY_PALETTE_NAME`), duplicate palette name (`DUPLICATE_PALETTE_NAME`);
  - objects: duplicate object name within the same group (`DUPLICATE_OBJECT_NAME`), duplicate compiled `OBJ_<GROUP>_<NAME>` symbol after identifier sanitization (`DUPLICATE_OBJECT_SYMBOL`), missing/unknown group, `w * h > 255`, frame count `< 1` or `> 16` (`OBJECT_INVALID_FRAME_COUNT`), `animation_speed` outside `0..255` (`OBJECT_INVALID_ANIMATION_SPEED`), frame `duration` outside `0..255` (`OBJECT_INVALID_FRAME_DURATION`), frame group repeat outside `1..255` (`OBJECT_INVALID_GROUP_REPEAT`), group `< 2` frames (`OBJECT_GROUP_TOO_SHORT`), group indexes out of frame bounds (`OBJECT_GROUP_OUT_OF_BOUNDS`), overlapping/nested groups (`OBJECT_OVERLAPPING_GROUPS`), frame dimensions differing from frame 0 (`OBJECT_FRAME_SIZE_MISMATCH`), frame region outside group's PNG (`OBJECT_REGION_OUT_OF_IMAGE`), object consisting only of empty `00` glyphs (`OBJECT_EMPTY`), object exceeding `127` glyph limit (`OBJECT_EXCEEDS_GLYPH_LIMIT`), animated object placed in a foreign-group row (`ANIMATED_OBJECT_ROW_GROUP_MISMATCH`);
  - rooms & teleports: invalid/unassigned row group (`ROOM_INVALID_ROW_GROUP`), row palette not found in assigned group (`ROOM_INVALID_ROW_PALETTE`), overlapping **blockable** instances on active cells, instance outside `40×24`, unknown object reference, instance `amount` outside `0..255` (`INSTANCE_INVALID_AMOUNT`), non-zero `amount` on non-pickable object (`INSTANCE_AMOUNT_NOT_PICKABLE`), invalid teleport room/bounds (`y in 0..23`);
  - enemy areas & placements: empty enemy area name (`ENEMY_AREA_EMPTY_NAME`), duplicate enemy area name within a room (`ENEMY_AREA_DUPLICATE_NAME`), invalid area row bounds outside `0..23` or `first_row > last_row` (`ENEMY_AREA_INVALID_ROWS`), overlapping enemy areas within a room (`ENEMY_AREA_OVERLAP`), hardware player budget `> 2` in an area (`ENEMY_AREA_BUDGET_EXCEEDED`), unknown enemy sprite ID (`ENEMY_UNKNOWN_SPRITE`), unknown movement strategy (`ENEMY_UNKNOWN_STRATEGY`), speed not in `{slow, medium, fast}` (`ENEMY_INVALID_SPEED`), pause not an integer in `0..255` (`ENEMY_INVALID_PAUSE`), `x` outside `0..160 - width` (`ENEMY_X_OUT_OF_BOUNDS`), `y` not an integer or outside `0..band_height - 1` (`ENEMY_Y_OUT_OF_BOUNDS`), invalid/wrong-length PAL `colors` list (`ENEMY_INVALID_COLORS`).
- **Warnings:**
  - group PNG file missing on disk (`GROUP_IMAGE_MISSING`);
  - linked enemy sprites file missing on disk (`ENEMY_SPRITES_MISSING`);
  - empty enemy area with no enemy placements (`ENEMY_AREA_EMPTY`), unused movement strategy (`UNUSED_STRATEGY`);
  - animation configuration hints: 1 frame with `animation_speed > 0` (`ANIM_SPEED_SINGLE_FRAME`), `>1` frames with `animation_speed == 0` (`ANIM_FRAMES_SPEED_ZERO`), frame `duration > 0` with `animation_speed == 0` (`ANIM_FRAME_DURATION_SPEED_ZERO`), frame group with `repeat == 1` (`ANIM_GROUP_REPEAT_ONE`), frame group(s) on a non-animated object (`ANIM_GROUPS_NOT_ANIMATED`), or animated object without any varying cell (`ANIM_NO_VARYING_CELLS`);
  - object with `colpf3` enabled whose glyphs contain no value-`11` pixels (`OBJECT_COLPF3_NO_EFFECT`);
  - unreachable room (`UNREACHABLE_ROOM`);
  - object used in a row whose group differs from the object's group (`OBJECT_ROW_GROUP_MISMATCH`);
  - adjacent edges with no common free space (`ADJACENT_NO_PASSAGE`, checked over all `24` rows on left/right edges and `40` columns on top/bottom edges);
  - unused objects (`UNUSED_OBJECT`), unused groups (`UNUSED_GROUP`), and unused group palettes (`UNUSED_PALETTE`);
  - non-blockable instance completely hidden by other instances (`HIDDEN_NON_BLOCKABLE_INSTANCE`).
- **Passage visualization:** green segments along shared edges (`24` rows left/right, `40` columns top/bottom) where neither room has a blockable non-zero cell.

## 4. User interface

- Main window tabs: **Room Canvas**, **Room Editor**, **Objects & Groups**, **Settings** (global default palette, tags, movement strategies, and enemy sprites file link), plus **Project -> Reload Enemy Sprites** in the menu bar.
- **Room Canvas:** proportional `5:3` (`320:192`) room cells with group borders, 24-row left/right and 40-column top/bottom passage markers, teleport arrows, and start position marker.
- **Room Editor:** `40×24` interactive canvas with `24`-row `(group, palette)` gutter (5-color swatch chip + group/palette label per row), paired **Row Group** + **Palette** selectors (preserving matching palette name or falling back to first palette on group switch; **Set Selected Rows** & **Set All 24 Rows** undoable), **Preview Palette** selector for the object palette list, **Amount** spin box (`0..255`, default `0`, enabled only for pickable active/selected objects: Mode (a) sets the amount of newly placed instances before placing; Mode (b) displays and undoably edits selected pickable instances via `SetInstancesAmountCommand`; toggling `pickable` off on an object clears its non-zero placed amounts undoably via `UpdateObjectCommand`), numeric amount badge rendered on canvas for non-zero pickable instances with hover tooltip `"<name> — Amount: <N>"`, and status bar displaying `Row: <group> / <palette>`.
  - **Enemy Areas panel (right side):** lists the room's horizontal enemy areas (`name [first..last] (n/2)`), with **+ Add** (opens `"Add Enemy Area"` dialog with **Name**, **Start row** `0..23`, and **End row** `0..23` prefilled from the panel's Start/End spin boxes; pressing Enter in any field or OK runs shared model validation, shows an inline error message naming conflicting areas/rules and focuses the offending field if invalid, or creates the area as a single undoable command and selects it; Esc/Cancel makes no change), **Rename**, **Duplicate**, **Delete**, and **Start row** / **End row** (`0..23`) spin boxes refusing overlapping edits or shrinks below any enemy's `y` (naming affected enemies and `y` values). Selecting an area displays `"Players used: n/2"` and the ordered enemy list (thumbnail, name/ID, `x`, `y`, strategy, speed, optional pause e.g. `"Pause 3 s"`, plus **+ Add...** chooser with sprite list and `Y` spin box defaulting to `0`, **Remove**, **Up**, **Down**, paired `X` and `Y` spin boxes where `Y` range updates dynamically to `0..band_height - 1`, **Strategy** combo, **Speed** combo `"Slow" / "Medium" / "Fast"` defaulting to `"Medium"` and always editable, **Pause** checkbox + `0..255` second spin box enabled only when checked and starting at `1` on first check, and 1 or 2 PAL colour swatches using `PalColorDialog`).
  - **Canvas enemy overlay & interaction:** renders translucent enemy area bands, enemies positioned at `(x, band_bottom - y)` and clipped to the band (or red `?` placeholder for unknown sprite IDs), interactive band top/bottom edge vertical dragging and 2D `(X, Y)` enemy dragging in **Select (`V`)** tool (snapping to `4`-clock / `8`-scanline cells by default, `Shift`/`Alt` for `1`-clock / `1`-scanline steps; one undoable command), and optional animated enemy playback driven by the existing 50 Hz **"Animate preview"** toggle.
- **Objects & Groups** tab:
  - Left column: group list (`[OK]` / `[NO PNG]` / `[MISSING]` / `[INVALID]` + `used/127`), relative PNG path, **Load PNG...**, **Reload Image**, **Pixel Mapping...**, unique glyphs counter, **Named Palettes** list (**+ Add**, **Duplicate**, **Rename**, **Delete** with room/row confirmation, **Move Up**, **Move Down**), and 5-register PAL palette editor for the selected palette.
  - Center column: object list scoped strictly to the selected Object Group (backed by `ObjectsPanelViewModel` in `room_editor/model/objects_panel.py`, preserving ascending ID order), global **Tag filter** combo (`All Tags` + project-global tags, applied as `group AND tag` and preserved across group switches), previews (`[NB]`, `[PICK]`, `[COLPF3]`, `[ERR]`) rendered in the selectable **Preview Palette** (UI-only), metadata (`ID`, `Name`, `Group`), glyph `Region (x, y, w, h)`, `Non-blockable`, `Pickable`, and `COLPF3` toggles, and `Tags`. Switching groups clears any stale object selection (showing empty properties/preview state); when no group is selected, the list is empty and object actions (`+ Add Object`, `Delete Object`, `Apply Object Properties`) are disabled.
  - Right column (**Stamp Image** window): 2:1 PNG view with zoom/scroll, `4×8` grid overlay, snapped region drag selection, UI-only **Preview Palette** selector, *"Preview with COLPF3"* and *"As in file"* toggles, live `used/127` and `+N new` counters, and buttons to create an object or update the selected object's region.
- **Settings** tab: global default 5-colour palette, **Tags** management (add, rename, delete with confirmation), **Movement Strategies** management (add, rename with reference update, delete with confirmation clearing enemy strategies), and **Enemy Sprites File** box (relative path, status badge, **Browse...**, **Reload**, **Clear**).
- **PNG Import & Pixel Mapping** dialog (`PngImportDialog`): 4 PNG index swatches + permutation dropdowns with auto-swap, identity reset, live 2:1 preview (*"As in file"* / *"Preview with COLPF3"* using the active group palette), and validation against existing objects in the group.

## 5. Technical requirements

- Python **≥ 3.14**, `PySide6`, `PyYAML`, `Pillow` (dependencies declared in `pyproject.toml`).
- **Single source of truth for dimensions:** `ROOM_WIDTH = 40`, `ROOM_HEIGHT = 24`, and derived pixel constants (`ROOM_PIXEL_WIDTH = 160`, `ROOM_PIXEL_HEIGHT = 192`, `ROOM_DISPLAY_WIDTH = 320`, `ROOM_DISPLAY_HEIGHT = 192`) defined once in `room_editor/model/project.py` and used across model, IO, UI, and tests.
- **Strict layer separation:** `room_editor/model/` (`project.py`, `enemies.py`, `validation.py`, `commands.py`, etc.) must never import `PySide6` or `PIL`/`Pillow`; `room_editor/io/` handles PNG loading (`io/png.py`), enemy sprite JSON loading (`io/enemy_sprites.py`), and YAML serialization (`io/yaml_io.py`) without importing `PySide6`; `room_editor/ui/` renders via `QtRenderer` and mutates the model via `Command`s on `UndoStack`.

## 6. Tests (`room_editor/tests/`, pytest without GUI + offscreen smoke)

- **Room size constants & PNG/glyph rules (`test_png_and_glyphs.py`):** `40×24` dimensions and `160×192` / `320×192` derived pixel sizes; valid indexed PNG & rejection of non-indexed modes, indexes `> 3`, non-multiples of `4×8`, missing files; pixel mapping permutations & empty semantics; glyph splitting, deduplication, mirror distinctness, deterministic codes `1..127`, `127`-glyph limit; `colpf3` (`+128` for non-empty only, `0` preserved, `COLPF3` rendering); region bounds & `w * h <= 255`.
- **Named palettes, per-row assignments, YAML v8 (`test_palettes_and_rows.py`):** add/edit/rename/reorder/delete palettes (last-palette refusal, room/row fallback & undo/redo); per-row & range `(group, palette)` assignment and group deletion fallback; YAML shorthand vs `{group, palette}` normalization, rejection of older versions, unknown palette/group & wrong list lengths; pure model `render_room_row_rgb`; palette validation errors & `UNUSED_PALETTE`.
- **Canvas, groups, teleports, 24-cell passages (`test_canvas_and_graph.py`):** proportional grid snapping, adjacency, connected components, bidirectional teleports, 24-row left/right and 40-col top/bottom passage visualization, `w * h <= 255`.
- **Layering, z-order, compression (`test_layering_and_zorder.py`, `test_compression_and_yaml.py`):** blockable vs non-blockable overlap rules, two-layer composition, transparency of code `0`, z-order undo/redo, full `40×24` (`960`-cell) `repeat-xy: [40, 24]` and `repeat-y: 24` compression, and per-instance pickable `amount` compression grouping / non-blockable run splitting / YAML omission when `0`.
- **YAML v8 round-trip, versioning, row groups, consistency (`test_compression_and_yaml.py`):** save → load → save yields identical model, 24 `(group, palette)` row assignments, glyph tables, and file bytes; rejects versions `1`–`5`, `99`, and missing version; rejects `row_groups` lists of length `20` or `25`; relative PNG paths remain valid after moving project directory; glyph table mismatch detected and recomputed on load; preserves non-zero pickable `amount` across YAML round-trip and rejects invalid values (`< 0`, `> 255`, non-pickable `amount > 0`).
- **Validation (`test_validation.py`):** positive and negative tests for every error and warning in Section 3.6, including boundary checks at `y = 23` (valid) and `y = 24` (rejected) for instances, teleports, and start position, plus `INSTANCE_INVALID_AMOUNT` and `INSTANCE_AMOUNT_NOT_PICKABLE`.
- **Enemy areas, enemies & strategies (`test_enemies.py`):** Sprite Studio JSON loading (read-only `sprites/enemies.sprite.json` + synthetic fixture), 2-colour/4-colour derivation & OR-mix `2:1` rendering, area CRUD/row bounds/touching/non-overlap/cross-room names, shared `validate_new_enemy_area` rules, resize refusal when shrinking below an enemy's `y`, all hardware player budget combinations (`<= 2`), `x` bounds & 4-clock snap, `y` bounds (`0..band_height - 1`), 8-scanline cell & 1-scanline fine snap, `band_bottom - y` & band-clipping geometry, Polish-safe strategy sanitization/uniqueness/rename/delete, `speed` (`slow`/`medium`/`fast`) & `pause` (`None` vs `0..255`), undo/redo for all commands, preserved enemy ordering, YAML v8 round-trip & empty/default omissions, YAML v6/v7 migration defaults (`y=0`, `Medium`, `None`), missing/invalid sprite file & unknown sprite ID preservation, and all enemy/strategy validation errors (`ENEMY_Y_OUT_OF_BOUNDS`, `ENEMY_INVALID_SPEED`, `ENEMY_INVALID_PAUSE`, etc.) and warnings.
- **Architecture & GUI (`test_architecture_and_gui.py`):** AST checks (no `PySide6` in `model`/`io`, no `PIL` in `model`), >120 undo/redo steps, tools, offscreen `MainWindow` smoke workflow asserting rendered room image size `320×192` (`160×192` at 2:1 aspect), `Amount` spin box Mode (a)/(b), copy/paste preservation, `SetInstancesAmountCommand` / `UpdateObjectCommand` undo/redo, canvas overlay repaint, Enemy Areas panel / Settings strategies smoke test, `AddEnemyAreaDialog` (prefilled rows, Enter/OK validation, inline error + focus, single undo step, Cancel), `Speed` / `Pause` UI controls, and `Y` spin box / shrink refusal / 2D `(X, Y)` canvas drag with cell vs `Shift` fine snap.
- **Animation (`test_animation.py`):** `is_animated` rule (`len(frames) >= 2 and speed > 0`), per-frame `duration` defaults/overrides (`0..255`) and effective-duration timing, flat **frame groups** (`repeat 1..255`, playback sequences at start/middle/end/all/multiple groups, total cycle ticks, `ANIM_GROUP_REPEAT_ONE`/`ANIM_GROUPS_NOT_ANIMATED` warnings and `OBJECT_INVALID_GROUP_REPEAT`/`OBJECT_GROUP_TOO_SHORT`/`OBJECT_GROUP_OUT_OF_BOUNDS`/`OBJECT_OVERLAPPING_GROUPS` errors, frame remove/reorder/move-group adjustments, YAML omission & round-trip), constant-vs-varying cell classification, within-object dedicated slot sharing vs static pool isolation, one-pass code assignment, 127-glyph recomputation up/down, foreign-group animated placement error, `ANIM_NO_VARYING_CELLS`, undo/redo frame commands, and offscreen UI breakdown/frame-time/group/preview timing smoke tests.

**Acceptance criteria:** build a project with multiple room groups, teleports, multi-palette object groups, animated objects (`2..16` frames, `speed > 0`), mixed 24-row `(group, palette)` DLI assignments, movement strategies, linked enemy sprites, and horizontal enemy areas with 2-colour/4-colour placements (`y`, `speed`, `pause`); verify `160×192` logical (`320×192` 2:1) proportions on both the canvas and the room editor; verify live PAL 50 Hz room & enemy animation preview, `y = 23` boundary placements, `repeat-x`, `repeat-y: 24`, `repeat-xy: [40, 24]`, and deterministic `version: 8` round-trip.
