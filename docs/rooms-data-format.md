# Room Data Format (MADS 6502 Assembly)

This document specifies the binary/assembly data format emitted into `gen/` by [`scripts/rooms_compile.py`](../scripts/rooms_compile.py) (with [`scripts/compile_enemies.py`](../scripts/compile_enemies.py)) from [`rooms.yaml`](../rooms.yaml) (YAML v6/v7/v8 + indexed group PNGs + `sprites/enemies.sprite.json`; PAL 50 Hz timing).

---

## 1. Compiler Invocation & Build Integration

### Automatic Build (`Makefile`)

The eight generated `.asm` files belong to `data` (and are prerequisites of `funky_koval.xex`):

```bash
make data     # Regenerates gen/title_screen_data.asm and gen/rooms_*.asm when inputs change
make all      # Runs assets -> data -> audio -> xex -> tests -> check_memory
make clean    # Removes gen/ (which is in .gitignore) and funky_koval.xex
```

`Makefile` automatically tracks `rooms.yaml`, `scripts/rooms_compile.py`, and all group PNG paths returned by `--list-deps`.

### Manual Invocation

```powershell
.venv\Scripts\python.exe scripts/rooms_compile.py rooms.yaml --out gen [--strict] [--align-charsets]
```

| Flag | Meaning |
|---|---|
| `--out <dir>` | Destination directory (default: `gen`). Outputs are written atomically via temp files; errors (or warnings with `--strict`) write **nothing**. |
| `--strict` | Promotes validation warnings (e.g. `UNUSED_OBJECT`, `OBJECT_ROW_GROUP_MISMATCH`) to errors and exits non-zero. |
| `--align-charsets` | Emits unconditional `.align $400` before every `charset_<group>` (without it, `.align $400` is wrapped in `.ifdef ROOMS_ALIGN_CHARSETS`). |
| `--list-deps` | Prints referenced group PNG paths for `Makefile` dependency tracking and exits. |

Every generated file starts with a deterministic `GENERATED - DO NOT EDIT` header and the SHA-256 hash of `rooms.yaml` plus all group PNG bytes (no timestamps).

---

## 2. Including Generated Files Across Segments (`icl`)

Each concern lives in a separate file under `gen/` so `main.asm` can place them into the appropriate memory segments (`org` strictly ascending, all below `$C000`):

```asm
; At top of main.asm (equates emit 0 bytes, can be included anywhere before use)
    icl 'gen/rooms_defs.asm'

; Inside game data segment (e.g. $2000+ or $6000+)
    icl 'gen/styles.asm'
    icl 'gen/objects.asm'
    icl 'gen/rooms.asm'
    icl 'gen/teleports.asm'
    icl 'gen/animations.asm'

; Inside 1 KB-aligned charset segment (e.g. org $4000 or assembled with -d:ROOMS_ALIGN_CHARSETS=1)
    org $4000
    icl 'gen/charsets.asm'
```

### Charset 1 KB (`$0400`) Alignment Note

ANTIC Mode 4 reads `CHBASE` high byte only (`bits 7..2` select a 1 KB boundary for 1024-byte charsets, so low 10 bits of `charset_<group>` MUST be `$000`).  
- If you place `icl 'gen/charsets.asm'` immediately at `org $4000` (each charset is 1024 bytes, so consecutive charsets remain 1 KB-aligned automatically), no extra padding is needed.
- If you link `gen/charsets.asm` inside another segment or pass `-d:ROOMS_ALIGN_CHARSETS=1` to MADS (or `--align-charsets` to the compiler), MADS inserts `.align $400` before each `charset_<group>`.

---

## 3. ID-Indexed Table Trick (`base - 1`)

Room IDs and object IDs use `1`-based numbering (`1..ROOM_MAX_ID`, `1..OBJ_MAX_ID`, at most `255`).  
To allow direct 6502 indexing (`lda room_left,x` or `lda obj_w,x` with `X = id`, zero `dex` instructions), each ID-indexed table emits `MAX_ID` bytes under `<label>_base` (unused gap IDs contain `$00`) and defines:

```asm
room_left_base
    .byte $02, $04, $01, $00
room_left = room_left_base - 1
```

Because `room_left` points 1 byte before `room_left_base`:
- `lda room_left,x` with `X = 1` reads `room_left_base + 0` (Room 1).
- `lda room_left,x` with `X = N` reads `room_left_base + (N - 1)` (Room N).
- Never index with `X = 0` (`X = 0` means "none").

---

## 4. Generated Files & Symbols Reference

### `gen/rooms_defs.asm` (0 bytes emitted — equates only)

| Symbol | Size | Meaning |
|---|---|---|
| `ROOM_WIDTH`, `ROOM_HEIGHT`, `ROOM_SCREEN_SIZE` | equate | `40`, `24`, `960` |
| `ROOM_COUNT`, `ROOM_MAX_ID` | equate | Active room count and highest room ID (`1..255`) |
| `OBJ_COUNT`, `OBJ_MAX_ID`, `MAX_OBJ_CELLS`, `MAX_PICKABLE_CELLS` | equate | Active object count, highest object ID (`1..255`), largest object `w*h` (sizes `rect_repair_buf`), and largest pickable `w*h` |
| `GROUP_COUNT`, `STYLE_COUNT` | equate | Group/charset count and count of unique `(group, palette)` row styles (`<= 256`) |
| `TAG_COUNT`, `TAG_PLANE_COUNT` | equate | Global tag count and byte planes required (`ceil(TAG_COUNT / 8)`) |
| `TELEPORT_COUNT` | equate | Bidirectional teleport entry count (`0..4`) |
| `PICKUP_COUNT`, `PICKUP_BITMAP_BYTES` | equate | Total expanded pickable copies across all rooms (`0..255`) and persistent bitmap bytes (`ceil(PICKUP_COUNT / 8)`) |
| `PICKUP_KIND_ENERGY`, `PICKUP_KIND_AMMO`, `PICKUP_KIND_BLOCKABLE`, `PICKUP_KIND_COLPF3`, `PICKUP_KIND_KEY1..4`, `PICKUP_KIND_KEY_MASK` | equate | Bit masks `$01`, `$02`, `$04`, `$08`, `$10..$80`, `$F0` for `pickup_kind` (upper nibble encodes key IDs `1..4` -> `hero_keys` bits `0..3`) |
| `ANIM_COUNT` | equate | Active animated object count (`0..255`) with `len(frames) >= 2`, `animation_speed > 0`, and `>= 1` varying cell |
| `ANIM_POOL_COUNT`, `ANIM_PATTERN_COUNT` | equate | Pattern-pool bank count (`ceil(pats / 256)` when `ANIM_COUNT > 0`) and deduplicated 8-byte pattern count |
| `ANIM_DUR_TABLE_COUNT`, `ANIM_DUR_BYTES`, `ANIM_DUR_WIDE` | equate | Deduplicated non-uniform duration table count, total duration bytes, and lookup mode (`0` = compact pool `<= 256 B`, `1` = `_lo/_hi` pointers) |
| `ANIM_GRP_TABLE_COUNT`, `ANIM_GRP_BYTES`, `ANIM_F2_GRP_COUNT` | equate | Deduplicated effective group table count, total group table bytes (`0` when no effective groups), and grouped Form 2 object count |
| `MAX_ROOM_ANIMS` | equate | Maximum unique animated objects present in any single room (`0..255`) |
| `MAX_ROOM_ANIM_SLOTS`, `MAX_ROOM_FORM1_SLOTS` | equate | Maximum combined dedicated slots (`S`) and Form-1 slots (`anim_slot_cur` RAM capacity) in any single room |
| `ANIM_PAL_HZ` | equate | `50` (PAL 50 Hz VBLANK timebase; PAL only) |
| `ANIM_FLAG_FORM2`, `ANIM_FLAG_VAR_DUR`, `ANIM_FLAG_GROUPS`, `ANIM_BANK_MASK` | equate | `anim_flags` bit 7 (`$80` = Form 2 cyclic delta), bit 6 (`$40` = per-frame duration table), bit 5 (`$20` = effective frame groups), and bits 4..0 (`$1F` = pool bank index) |
| `OBJ_FLAG_NON_BLOCKABLE`, `OBJ_FLAG_COLPF3`, `OBJ_FLAG_PICKABLE`, `OBJ_FLAG_DOOR` | equate | Bit masks `$01`, `$02`, `$04`, and `$08` for `obj_flags` |
| `ROOM_FLAG_UNIFORM_STYLE` | equate | Bit mask `$01` for `room_flags` |
| `INST_Y_REPEAT_MASK`, `INST_FLAG_AMOUNT`, `INST_Y_COORD_MASK` | equate | Bit masks `$80` (repeat), `$40` (non-zero `amount`), and `$1F` (`y` `0..23`) for instance `y_flag` byte |
| `START_ROOM`, `START_X`, `START_Y` | equate | Hero starting room ID and cell `(x, y)` (`0..39`, `0..23`) |
| `END_ROOM`, `END_X`, `END_Y` | equate | Optional hero finish/goal room ID (`0` = disabled, `1..255`) and cell `(x, y)` (`0..39`, `0..23`); reaching it transitions to `STATE_GAME_OVER_SUCCESS` |
| `GROUP_<NAME>` | equate | `0..GROUP_COUNT-1` (sanitized ASCII uppercase) |
| `STYLE_<GROUP>_<PALETTE>` | equate | `0..STYLE_COUNT-1` style ID |
| `TAG_<NAME>`, `TAG_<NAME>_IDX`, `TAG_<NAME>_PLANE` | equate | Single-bit mask (`$01..$80`), bit index, and `obj_tags<P>` plane index |
| `ANIM_<GROUP>_<NAME>` | equate | 0-based index `0..ANIM_COUNT-1` into `gen/animations.asm` tables (emitted for animated objects only; `<GROUP>` and `<NAME>` are sanitized uppercase ASCII) |
| `OBJ_<GROUP>_<NAME>` | equate | Object ID (`1..OBJ_MAX_ID`). Object names are unique **within their object group** (IDs remain globally unique); sanitized `OBJ_<GROUP>_<NAME>` / `ANIM_<GROUP>_<NAME>` symbols must be globally unique and must not collide case-insensitively with any other compiler-emitted symbol |
| `ROOM_<NAME>` | equate | Room ID (`1..ROOM_MAX_ID`) |

### `gen/charsets.asm`

| Label | Size | Indexing / Format |
|---|---|---|
| `charset_<group>` | `1024 B` each | `128` glyphs × `8` bytes. Glyph `0` is all `$00` (transparent). Codes `1..127` are assigned in one pass (ascending object ID, row-major): static cells and **constant cells** of animated objects share the deduplicated static pool, while **varying cells** of each animated object take dedicated slots shared only across identical per-frame sequences within that same object (`static_unique + dedicated_slots <= 127`), initialized with frame `0`. High bit (`128..255`) uses the exact same `8`-byte shapes in hardware (`COLPF3` instead of `COLPF2`). |

### `gen/styles.asm`

Each unique `(group, palette)` pair used by at least one room row receives a style ID `0..STYLE_COUNT-1`. Stored as SoA indexed directly by `Y` or `X = style_id`:

| Label | Size | Indexing | Meaning |
|---|---|---|---|
| `style_chbase` | `STYLE_COUNT B` | `[style_id]` | High byte of `charset_<group>` (`>charset_<group>`) for `CHBASE` |
| `style_colbk` | `STYLE_COUNT B` | `[style_id]` | PAL color byte for `COLBK` (`$D01A`) |
| `style_colpf0` | `STYLE_COUNT B` | `[style_id]` | PAL color byte for `COLPF0` (`$D016`) |
| `style_colpf1` | `STYLE_COUNT B` | `[style_id]` | PAL color byte for `COLPF1` (`$D017`) |
| `style_colpf2` | `STYLE_COUNT B` | `[style_id]` | PAL color byte for `COLPF2` (`$D018`) |
| `style_colpf3` | `STYLE_COUNT B` | `[style_id]` | PAL color byte for `COLPF3` (`$D019`) |

### `gen/objects.asm`

All `obj_*` tables are 1-based ID-indexed via `base - 1` (`1 <= X <= OBJ_MAX_ID`):

| Label | Size | Indexing | Meaning |
|---|---|---|---|
| `obj_w` (`obj_w_base - 1`) | `OBJ_MAX_ID B` | `[obj_id]` | Stamp width in cells (`1..40`) |
| `obj_h` (`obj_h_base - 1`) | `OBJ_MAX_ID B` | `[obj_id]` | Stamp height in cells (`1..24`) |
| `obj_flags` (`obj_flags_base - 1`) | `OBJ_MAX_ID B` | `[obj_id]` | Bit 0 (`$01`) = `non-blockable`; bit 1 (`$02`) = `colpf3`; bit 2 (`$04`) = `pickable`; bits 3..7 reserved (`0`) |
| `obj_anim` (`obj_anim_base - 1`) | `OBJ_MAX_ID B` | `[obj_id]` | `0` = static object; otherwise `anim_idx + 1` (`1..ANIM_COUNT`) |
| `obj_tags<P>` (`obj_tags<P>_base - 1`) | `OBJ_MAX_ID B` | `[obj_id]` | Tag bitmask plane `P` (`0..TAG_PLANE_COUNT-1`, 8 tags per byte). Omitted if `TAG_COUNT == 0`. |
| `obj_data_lo`, `obj_data_hi` | `OBJ_MAX_ID B` each | `[obj_id]` | 16-bit pointer to deduplicated row-major `w * h` cell code block |
| `obj_cells_<K>` | `w * h B` (`<= 255 B`) | `[dy * w + dx]` | Row-major cell codes. `0` = transparent (never drawn). If `colpf3` is enabled, all non-zero cells already include `+$80` (`129..255`). |

### `gen/rooms.asm`

All `room_*` tables are 1-based ID-indexed via `base - 1` (`1 <= X <= ROOM_MAX_ID`):

| Label | Size | Indexing | Meaning |
|---|---|---|---|
| `room_left`, `room_right`, `room_up`, `room_down` | `ROOM_MAX_ID B` each | `[room_id]` | Adjacent neighbour room ID (`0` = no neighbour) |
| `room_flags` | `ROOM_MAX_ID B` | `[room_id]` | Bit 0 (`$01`) = `ROOM_FLAG_UNIFORM_STYLE` (all 24 rows share one style ID); bits 1..7 reserved (`0`) |
| `room_rowstyle_lo` | `ROOM_MAX_ID B` | `[room_id]` | If `room_flags & $01`: single `style_id` directly. Else: low byte of 24-byte `room_rowstyle_tbl_<K>`. |
| `room_rowstyle_hi` | `ROOM_MAX_ID B` | `[room_id]` | If `room_flags & $01`: `$00`. Else: high byte of 24-byte `room_rowstyle_tbl_<K>`. |
| `room_inst_count` | `ROOM_MAX_ID B` | `[room_id]` | Total instance records `N` (`0..255`) in the room's draw block |
| `room_rep_count` | `ROOM_MAX_ID B` | `[room_id]` | Count `R` (`0..N`) of entries in the draw block that carry repeats (`y_flag` bit 7 set) |
| `room_inst_lo`, `room_inst_hi` | `ROOM_MAX_ID B` each | `[room_id]` | 16-bit pointer to deduplicated `room_inst_block_<K>` (`$0000` when `N == 0`) |
| `room_anim_count` (`_base - 1`) | `ROOM_MAX_ID B` | `[room_id]` | Count `A` (`0..ANIM_COUNT`) of unique animated objects placed in the room |
| `room_anim_lo`, `room_anim_hi` | `ROOM_MAX_ID B` each | `[room_id]` | 16-bit pointer to deduplicated `room_anim_list_<K>` (`$0000` when `A == 0`) |
| `room_pickup_start`, `room_pickup_count` | `ROOM_MAX_ID B` each | `[room_id]` | First global pickable index (`0..PICKUP_COUNT-1`) and copy count in room (`0..PICKUP_COUNT`) |
| `room_enemy_area_start`, `room_enemy_area_count` | `ROOM_MAX_ID B` each | `[room_id]` | First global enemy area index (`0..ENEMY_AREA_COUNT-1`) and area count in room (`0..24`) |
| `room_enemy_start`, `room_enemy_count` | `ROOM_MAX_ID B` each | `[room_id]` | First global enemy index (`0..ENEMY_COUNT-1`) and enemy count in room (`0..ENEMY_COUNT`) |
| `pickup_x1`, `pickup_x2`, `pickup_y1`, `pickup_y2` | `PICKUP_COUNT B` each | `[0..PICKUP_COUNT-1]` | Expanded pickable playfield bounds in color clocks (`x*4`, `(x+w)*4`) and scanlines (`y*8`, `(y+h)*8`), in exact `room_draw` copy order |
| `pickup_kind`, `pickup_amount` | `PICKUP_COUNT B` each | `[0..PICKUP_COUNT-1]` | Tag/flag bitmask (`PICKUP_KIND_*`) and per-instance `amount` (`0..255`, applied per copy) |
| `room_anim_list_<K>` | `A B` | `[0..A-1]` | Sorted unique 0-based `anim_idx` bytes present in the room (shared instances animate in sync) |
| `room_rowstyle_tbl_<K>` | `24 B` each | `[row 0..23]` | Deduplicated 24-byte table of `style_id`s for mixed-style rooms |
| `room_inst_block_<K>` | `3*N + 2*R + A B` | Plane-based SoA | See Section 5 below (`R` = repeats, `A` = non-zero `amount` entries) |

### `gen/animations.asm` (PAL 50 Hz Only)

All `anim_*` metadata arrays are **0-based SoA** (`0 <= Y < ANIM_COUNT`) so `room_anim_list_<K>` bytes index directly without adjustment. Constant cells are excluded completely (they remain in `obj_cells_*` using static pool codes and are never touched at runtime).

| Label | Size | Indexing | Meaning |
|---|---|---|---|
| `anim_speed` | `ANIM_COUNT B` | `[anim_idx]` | When `anim_flags & $40 == 0`: uniform effective duration (`1..255` PAL ticks). When `anim_flags & $40 != 0` and `ANIM_DUR_WIDE == 0`: byte offset into `anim_dur_pool` (`0` when `ANIM_DUR_WIDE == 1`). |
| `anim_frames` | `ANIM_COUNT B` | `[anim_idx]` | Frame count `F` (`2..16`) |
| `anim_slots` | `ANIM_COUNT B` | `[anim_idx]` | Number `S` (`>= 1`) of dedicated charset slots owned by varying cells |
| `anim_chbase` | `ANIM_COUNT B` | `[anim_idx]` | High byte of target charset (`>charset_<group>`) |
| `anim_flags` | `ANIM_COUNT B` | `[anim_idx]` | Bit 7 (`$80`) = Form 2 cyclic delta (`0` = Form 1); bit 6 (`$40`) = per-frame duration table (`0` = uniform); bit 5 (`$20`) = effective frame groups (`0` = ungrouped); bits 4..0 (`$1F`) = pool bank `b` (`0..ANIM_POOL_COUNT-1`) |
| `anim_scodes_lo`, `anim_scodes_hi` | `ANIM_COUNT B` each | `[anim_idx]` | 16-bit pointer to `anim_scodes_<K>` (`S` base char codes in `1..127`) |
| `anim_data_lo`, `anim_data_hi` | `ANIM_COUNT B` each | `[anim_idx]` | 16-bit pointer to `anim_f1_<K>` (Form 1) or `anim_f2_<K>` (Form 2) |
| `anim_dur_lo`, `anim_dur_hi` | `ANIM_COUNT B` each | `[anim_idx]` | 16-bit pointer to `anim_dur_<K>` (`$0000` if uniform); emitted **only** when `ANIM_DUR_WIDE == 1` (`> 256` unique duration bytes) |
| `anim_grp_lo`, `anim_grp_hi` | `ANIM_COUNT B` each | `[anim_idx]` | 16-bit pointer to `anim_grp_<K>` (`$0000` if no effective groups); emitted **only** when `ANIM_GRP_BYTES > 0` |
| `anim_dur_pool` / `anim_dur_<K>` | `ANIM_DUR_BYTES B` | `[offset + f]` / `[f]` | Deduplicated per-frame effective durations (`1..255` PAL ticks, 1 byte/frame), emitted **only** for non-uniform objects |
| `anim_grp_<K>` | `F + 2*G B` each | `[ctrl 0..F-1][rep_0, first_0, ...]` | Deduplicated effective group control+pair table (`ctrl[f] = 0` interior/outside, `F + 2*g` at group start, `$80 | g` at group end), emitted **only** when `ANIM_GRP_BYTES > 0` |
| `anim_scodes_<K>` | `S B` each | `[slot 0..S-1]` | Dedicated charset base codes (`1..127`) matching each slot in `anim_f1`/`anim_f2` |
| `anim_f1_<K>` | `S * F B` | `[frame * S + slot]` | **Form 1** (selected when `size_f2 >= size_f1`): frame-major pattern indices into pool bank `b` |
| `anim_f2_<K>` | `S + 2*F B` (ungrouped) or `S + 1 + 2*(F+G) B` (grouped) | `[f0_pats]([T])[<d..][>d..]` | **Form 2** (selected when `size_f2 < size_f1`): frame-0 patterns (`S B`), optional `T = F + G` transition count byte (`ANIM_FLAG_GROUPS` set), and split pointers to `anim_d_<K>` (deltas `0..F-1` for `(k-1)->k` plus `F..F+G-1` for `last_g->first_g` loop-backs) |
| `anim_d_<K>` | `1 + 2*C B` | `[C, s0, p0, ...]` | Deduplicated cyclic delta block (`C` changed `[slot, pat]` pairs) |
| `anim_pool<b>_b0..b7` | `P B` × 8 | `[pat_idx]` | Deduplicated cross-object pattern pool split across `8` byte planes (`P <= 256` per bank) |
| `anim_pb_lo`, `anim_pb_hi` | `8 * ANIM_POOL_COUNT B` | `[b * 8 + row]` | Plane lookup tables emitted **only** when `ANIM_POOL_COUNT > 1` (`> 256` total patterns) |

### `gen/teleports.asm`

| Label | Size | Indexing | Meaning |
|---|---|---|---|
| `tp_id_mask` | `TELEPORT_COUNT B` | `[0..TELEPORT_COUNT-1]` | Bitmask (`$01/$02/$04/$08`) for teleport ID `1..4` in `hero_keys` / `opened_doors` |
| `tp_a_room`, `tp_a_obj`, `tp_a_alt`, `tp_a_x`, `tp_a_y` | `TELEPORT_COUNT B` each | `[0..TELEPORT_COUNT-1]` | Endpoint A room ID, door object ID, OPEN alternative object ID, and cell `(x, y)` |
| `tp_b_room`, `tp_b_obj`, `tp_b_alt`, `tp_b_x`, `tp_b_y` | `TELEPORT_COUNT B` each | `[0..TELEPORT_COUNT-1]` | Endpoint B room ID, door object ID, OPEN alternative object ID, and cell `(x, y)` |

Build-time validation rules enforced by `scripts/rooms_compile.py`:
- At most `4` teleport entries (`TELEPORT_COUNT` in `0..4`).
- Both `a` and `b` endpoints must specify `object`, and that object must be placed at `(x, y)` in `room`.
- Each endpoint's object must carry the `door` tag and **exactly one** numeric tag in `'1'..'4'`; endpoint `a` and endpoint `b` must have the same numeric tag (pairing the door endpoints and determining the teleport ID).
- Teleport IDs (`'1'..'4'`) must be unique across all teleport entries.
- Same-room teleports (`a.room == b.room`) are allowed.
- Keys: any object carrying the `key` tag must have `pickable: true` and **exactly one** numeric tag in `'1'..'4'`, with at most one physical placement per key ID across all rooms.
- Runtime (`engine/teleports.asm`, `engine/room.asm`, `engine/status.asm`, `engine/pickups.asm`, `scenes/game.asm`): `hero_keys` (`$3466`) and `opened_doors` (`$3467`) persist across room/layer transitions and reset in `game_enter`; 4 fixed 2-char key slots render at `STATUS_LINE_VRAM` cols `16..23` using `title_charset_2` (`$4800`, `STATUS_CH_KEY_BASE = GAME_FONT_GLYPH_OFFSET + 74 = 120..127`, uncollected = `STATUS_CH_EMPTY = 46`); `_room_resolve_door_alt` substitutes `tp_a_alt`/`tp_b_alt` whenever the teleport's bit is set in `opened_doors | hero_keys` (and `teleport_refresh_room_doors` immediately redraws any matching door in `cur_room_id` on key pickup).

### `gen/enemies.asm` (Compiled by [`scripts/compile_enemies.py`](../scripts/compile_enemies.py))

All enemy sprite widths must equal `8` (`ENEMY_SPRITE_WIDTH_CC = 8`, `SIZEP2 = SIZEP3 = 0`). Older YAML v6–v8 files without enemy data compile cleanly to empty tables (`ENEMY_COUNT = 0`, `ENEMY_AREA_COUNT = 0`, `ENEMY_SPRITE_COUNT = 0`).

#### Canonical Strategy & Speed Equates (emitted in `gen/rooms_defs.asm`, SSOT in [`scripts/compile_enemies.py`](../scripts/compile_enemies.py))

| Strategy Name (`rooms.yaml`) | ASM Constant | ID | Behaviour |
|---|---|---|---|
| *(omitted / empty)* / `none` | `ENEMY_STRAT_NONE` | `0` | Stands still (frame `0`) |
| `left-right` | `ENEMY_STRAT_LEFT_RIGHT` | `1` | Moves left until blocked/border, then right, repeat |
| `right-left` | `ENEMY_STRAT_RIGHT_LEFT` | `2` | Moves right until blocked/border, then left, repeat |
| `up-down` | `ENEMY_STRAT_UP_DOWN` | `3` | Moves up (increasing `y` to `max_y`/obstacle), then down, repeat |
| `down-up` | `ENEMY_STRAT_DOWN_UP` | `4` | Moves down (decreasing `y` to `0`/obstacle), then up, repeat |
| `random` | `ENEMY_STRAT_RANDOM` | `5` | Uniform pick among `{L, R, U, D}` allowing `>= 1` step (`en_rng_next` -> `POKEY RANDOM` `$D20A`, injectable via `en_rng_vec`); if trapped, retries after `1 s` (`50` ticks) |

| Speed Name (`rooms.yaml`) | ASM Constant | ID | Fixed-Point 8.8 Step (`engine/enemies.asm`) | Effective Rate |
|---|---|---|---|---|
| `slow` | `ENEMY_SPEED_SLOW` | `0` | `ENEMY_SPEED_SLOW_HI = $00`, `ENEMY_SPEED_SLOW_LO = $80` | `0.5` px/frame |
| `medium` *(default)* | `ENEMY_SPEED_MEDIUM` | `1` | `ENEMY_SPEED_MEDIUM_HI = $01`, `ENEMY_SPEED_MEDIUM_LO = $00` | `1.0` px/frame |
| `fast` | `ENEMY_SPEED_FAST` | `2` | `ENEMY_SPEED_FAST_HI = $02`, `ENEMY_SPEED_FAST_LO = $00` | `2.0` px/frame |

#### Tables in `gen/enemies.asm`

| Label | Size | Indexing | Meaning |
|---|---|---|---|
| `earea_first_row`, `earea_last_row` | `ENEMY_AREA_COUNT B` each | `[0..ENEMY_AREA_COUNT-1]` | Inclusive text rows (`0..23`), grouped per room and sorted ascending by `first_row` |
| `earea_band_top`, `earea_band_h` | `ENEMY_AREA_COUNT B` each | `[0..ENEMY_AREA_COUNT-1]` | Band top (`first_row * 8`) and height (`(last_row - first_row + 1) * 8`) in playfield scanlines |
| `earea_enemy_start`, `earea_enemy_count` | `ENEMY_AREA_COUNT B` each | `[0..ENEMY_AREA_COUNT-1]` | First global enemy index and enemy count (`0..2`) in the area |
| `enemy_sprite`, `enemy_x`, `enemy_y` | `ENEMY_COUNT B` each | `[0..ENEMY_COUNT-1]` | Sprite ID (`1..ENEMY_SPRITE_MAX_ID`), initial X (`0..152` cc), initial Y above band bottom (`0..max(0, band_h - sprite_h)`, clamped with `ENEMY_Y_CLAMPED` warning if YAML `y` exceeded `max(0, band_h - sprite_h)`) |
| `enemy_strategy`, `enemy_speed`, `enemy_pause` | `ENEMY_COUNT B` each | `[0..ENEMY_COUNT-1]` | `ENEMY_STRAT_*` (`0..5`), `ENEMY_SPEED_*` (`0..2`), pause seconds (`0..255`; `0` = no waiting) |
| `enemy_color0`, `enemy_color1` | `ENEMY_COUNT B` each | `[0..ENEMY_COUNT-1]` | PAL colour byte(s): `color0` for primary player, `color1` for P3 in 4-colour mode (`$00` for 2-colour) |
| `enemy_area`, `enemy_slot` | `ENEMY_COUNT B` each | `[0..ENEMY_COUNT-1]` | Global area index (`0..ENEMY_AREA_COUNT-1`) and hardware player slot (`ENEMY_PLAYER_P2=0`, `ENEMY_PLAYER_P3=1`, `ENEMY_PLAYER_P2P3=2`) |
| `espr_width`, `espr_height`, `espr_mode` | `ENEMY_SPRITE_MAX_ID B` each | `[sprite_id]` (`base - 1`) | Width (`8`), height (`1..192` scanlines), colour mode (`ENEMY_MODE_2C=0`, `ENEMY_MODE_4C=1`) |
| `espr_frame_count`, `espr_frame_base`, `espr_frame_dur`, `espr_loop` | `ENEMY_SPRITE_MAX_ID B` each | `[sprite_id]` (`base - 1`) | Frame count, base index in `espr_frame_p0/p1_*`, PAL frame duration (`animation.frame_duration`), loop flag (`1`/`0`) |
| `espr_frame_p0_lo/hi`, `espr_frame_p1_lo/hi` | `ENEMY_SPRITE_FRAME_COUNT B` each | `[base + frame]` | 16-bit pointers to deduplicated pre-rendered `height`-byte single-line PMG strips (`espr_plane_<K>`, MSB = leftmost pixel, row 0 = top; P0 = `'1'|'3'`, P1 = `'2'|'3'` or `$0000` for 2c) |

---

## 5. Draw Semantics, COLPF3, and Compact Instance Layout

### Draw Order & Transparency
1. Clear the 960-byte screen buffer (`$3000..$33BF`) to `$00` (code `0`, pure `COLBK`).
2. Iterate `room_inst_block_<K>` entries `0..N-1` sequentially:
   - The compiler **always places all `non-blockable` instances first** (in exact YAML z-order), followed by **all `blockable` instances**.
   - Expand `repeat-w x repeat-h` in steps of `(obj_w[id], obj_h[id])`.
   - For each cell byte in `obj_cells_*`: **if the byte is `$00`, skip it** (transparent — preserves whatever was previously drawn, including underlying non-blockable layers or empty background). Write only non-zero bytes.

### How `COLPF3` Works
In ANTIC Mode 4, glyph shape bytes in `charsets.asm` only encode codes `0..127` (`1024` bytes). When screen RAM contains a byte with bit 7 set (`128..255`), ANTIC still fetches glyph `(code & $7F)` from the charset, **but substitutes `COLPF3` (`$D019`) instead of `COLPF2` (`$D018`) for pixel value `%11`**. Because the compiler already adds `+$80` to every non-zero cell in `obj_cells_*` for objects with `colpf3: true` (keeping empty `0` cells as `$00`), runtime draw code copies each non-zero cell byte directly to VRAM with zero runtime masking or branching.

### Compact Instance Layout vs 5-Plane Baseline
For a room with `N` entries where `R` entries have repeats (`rw > 1` or `rh > 1`) and `A` entries have a non-zero pickable `amount` (`1..255`), `room_inst_block_<K>` lays out up to 6 contiguous SoA byte planes:

| Offset from block start | Length | Contents |
|---|---|---|
| `0` | `N` bytes | `inst_obj[0..N-1]` (`obj_id`) |
| `N` | `N` bytes | `inst_x[0..N-1]` (`0..39`) |
| `2 * N` | `N` bytes | `inst_y_flag[0..N-1]`: bits `0..4` = `y` (`0..23`), bit 6 (`$40`, `INST_FLAG_AMOUNT`) = `1` if entry has `amount > 0`, bit 7 (`$80`, `INST_Y_REPEAT_MASK`) = `1` if entry has repeat counts |
| `3 * N` (present iff `R > 0`) | `R` bytes | `rep_w[0..R-1]` (`1..40`), one entry per entry whose bit 7 is set |
| `3 * N + R` (present iff `R > 0`) | `R` bytes | `rep_h[0..R-1]` (`1..24`), in the same repeat order |
| `3 * N + 2 * R` (present iff `A > 0`) | `A` bytes | `inst_amount[0..A-1]` (`1..255`), in order of entries whose bit 6 (`$40`) is set |

Runtime draw order (`non-blockable` in z-order, then `blockable`) is preserved unchanged (no reordering by `amount`). Every entry with bit 6 (`INST_FLAG_AMOUNT = $40`) set emits one byte in `inst_amount[0..A-1]` in that exact `0..N-1` entry order:
- Rooms without non-zero amounts (`A == 0`) pay **zero bytes** overhead (`inst_amount` is omitted).
- Runtime lookup (`room_get_pickable_amount`) walks `0..N-1` while tracking both repeat (`zp_room_rep_idx`) and amount (`zp_room_inst_idx`) cursors independently, skipping entries without bit 6 and indexing `inst_amount` directly by `zp_room_inst_idx`.
- On `rooms.yaml` (`K1`–`K4`), total instance payload drops from **550 B** (baseline) to **386 B** (`-164 B`, **29.8% reduction**, or `~11.3%` of a `960 B` uncompressed screen including rowstyles; `A = 0`, `+0 B`).

---

## 6. Example 6502 / MADS Reference Sketches (Illustrative Only — Not Part of Build)

> [!NOTE]
> The snippets below are documentation examples illustrating how runtime code should consume the generated tables. They are **not** included in the game build.

### Example: Resolving Row Styles into a 24-Byte Screen Cache & DLI

```asm
; Input: X = current room ID (1..ROOM_MAX_ID)
; Output: fills `cur_row_style` (24 bytes in RAM) with style IDs 0..STYLE_COUNT-1
.proc example_load_room_styles
    lda room_flags,x
    and #ROOM_FLAG_UNIFORM_STYLE
    beq @mixed

    lda room_rowstyle_lo,x      ; uniform style ID
    ldy #ROOM_HEIGHT-1
@fill_uniform
    sta cur_row_style,y
    dey
    bpl @fill_uniform
    rts

@mixed
    lda room_rowstyle_lo,x
    sta zp_ptr
    lda room_rowstyle_hi,x
    sta zp_ptr+1
    ldy #ROOM_HEIGHT-1
@copy_mixed
    lda (zp_ptr),y
    sta cur_row_style,y
    dey
    bpl @copy_mixed
    rts
.endp

; Example DLI triggered before each Mode 4 row (zp_dli_idx = 0..23)
.proc example_room_dli
    pha
    txa
    pha
    ldx zp_dli_idx
    ldy cur_row_style,x         ; style ID for row X
    sta WSYNC
    lda style_chbase,y
    sta CHBASE
    lda style_colbk,y
    sta COLBK
    lda style_colpf0,y
    sta COLPF0
    lda style_colpf1,y
    sta COLPF1
    lda style_colpf2,y
    sta COLPF2
    lda style_colpf3,y
    sta COLPF3
    inx
    cpx #ROOM_HEIGHT
    bcc @ok
    ldx #0
@ok stx zp_dli_idx
    pla
    tax
    pla
    rti
.endp
```

### Example: Decoding a Room's Instance Block

```asm
; Input: X = room ID (1..ROOM_MAX_ID)
; Computes 5 SoA plane ZP pointers once, then draws N instances in order:
;   zp_inst_obj = base, zp_inst_x = base + N, zp_inst_yf = base + 2*N,
;   zp_rep_w    = base + 3*N, zp_rep_h = base + 3*N + R
.proc example_draw_room
    ; Clear SCREEN_VRAM (960 bytes) to $00 first ...
    lda room_inst_count,x
    beq @done
    sta zp_inst_total
    lda room_inst_lo,x
    sta zp_inst_obj
    clc
    adc zp_inst_total
    sta zp_inst_x
    ; (propagate carry into zp_inst_x+1, repeat +N for zp_inst_yf and zp_rep_w, +R for zp_rep_h)
    ...
    ldy #0                      ; instance index 0..N-1
    sty zp_rep_idx              ; repeat plane index 0..R-1
@inst_loop
    lda (zp_inst_obj),y
    tax                         ; X = obj_id
    lda (zp_inst_x),y
    sta zp_cur_x
    lda (zp_inst_yf),y
    bpl @single_rep             ; bit 7 clear -> rw=1, rh=1
    and #INST_Y_COORD_MASK
    sta zp_cur_y
    sty zp_save_y
    ldy zp_rep_idx
    lda (zp_rep_w),y
    sta zp_rw
    lda (zp_rep_h),y
    sta zp_rh
    inc zp_rep_idx
    ldy zp_save_y
    jmp @draw_grid
@single_rep
    sta zp_cur_y
    lda #1
    sta zp_rw
    sta zp_rh
@draw_grid
    ; Draw zp_rw x zp_rh copies with step (obj_w[X], obj_h[X]); skip cell bytes == $00!
    ...
    iny
    cpy zp_inst_total
    bne @inst_loop
@done
    rts
.endp
```

### Example: Bidirectional Teleport Check

```asm
; Checks player position (zp_room, zp_px, zp_py) against TELEPORT_COUNT entries.
.proc example_check_teleport
    ldx #TELEPORT_COUNT
    beq @none
    dex
@loop
    lda tp_a_room,x
    cmp zp_room
    bne @check_b
    lda tp_a_x,x
    cmp zp_px
    bne @check_b
    lda tp_a_y,x
    cmp zp_py
    bne @check_b
    ; Matched A -> warp to B
    lda tp_b_room,x
    sta zp_next_room
    lda tp_b_x,x
    sta zp_next_x
    lda tp_b_y,x
    sta zp_next_y
    sec
    rts
@check_b
    lda tp_b_room,x
    cmp zp_room
    bne @next
    lda tp_b_x,x
    cmp zp_px
    bne @next
    lda tp_b_y,x
    cmp zp_py
    bne @next
    ; Matched B -> warp to A
    lda tp_a_room,x
    sta zp_next_room
    lda tp_a_x,x
    sta zp_next_x
    lda tp_a_y,x
    sta zp_next_y
    sec
    rts
@next
    dex
    bpl @loop
@none
    clc
    rts
.endp
```

---

## 7. Runtime Initial Room Screen (`STATE_GAME`)

### State Flow & Start Room Selection
1. `state_machine_init` in [`main.asm`](../main.asm) initializes input, clears `zp_anim_active`/`zp_anim_pending`, and enters `STATE_TITLE_SCREEN`.
2. Pressing FIRE on the title screen transitions through `STATE_INTRO` to `STATE_GAME` (`game_enter` in [`scenes/game.asm`](../scenes/game.asm)).
3. `game_enter` disables DLI/DMA/animations, silences title-screen PMG, clears the persistent collected-pickables bitmap (`pickups_reset`), selects `START_ROOM` from `gen/rooms_defs.asm`, calls `room_draw`, `room_setup_display`, and `room_anim_init` (`X = START_ROOM`), initializes Players `0` and `1` at `(START_X, START_Y)` via `hero_init`, initializes the ANTIC Mode 2 status bar (`status_init`, called only on `game_enter`, preserved across room switches), clears stale GTIA collision latches (`HITCLR`) and arms the post-switch hazard grace (`hazard_grace = 1`, consumed by `game_update` step 0 on the first frame), waits for the next VBLANK (`wait_frame`, display stays blanked meanwhile), then atomically installs the 36-byte `room_dlist`, `VDSLST = room_dli_handler`, and `VVBLKD = game_vbi_deferred` (`$0224`) with `NMIEN = $00`, enables playfield + single-line Players DMA (`GAME_DMACTL = $3A`, `GAME_GRACTL = $02`, `GAME_PRIOR = $21`), and enables `NMIEN = $C0` (status-line DLI #0 fires into the `DL_BLANK1` separator scanline and restores row 0's style before Mode 4 row 0).
4. `game_update` runs once per frame in strict order: step 0 post-switch hazard grace (when `hazard_grace` is set — armed by `game_enter` and accepted room transitions — flush all GTIA latches with `HITCLR` exactly once, a defense-in-depth fallback: the commit is VBLANK-synchronized, so no partial frame is displayed) → `hero_update` (movement + `zp_hero_fell_out` check) → `pickups_update` (touch test, persistent bit set, `status_energy_add`/`status_ammo_add`, local in-place `pickup_repair_rect` → `room_redraw_rect` with zero display blanking; on pickup, set `sfx_pickup_idx = 1`, reset `hazard_timer` + `HITCLR` + skip hazard) → `hazard_update` (`P0PF|P1PF` bit 3 `PF_COL_PF3` + `HITCLR`, subtracting `HAZARD_DAMAGE=2` every `HAZARD_TICK_FRAMES=1` frames via `status_energy_dec`) → `sfx_update` (advances CH4 shot SFX and CH3 pickup SFX once per frame, playing step 0 on the same frame) → `hero_energy == 0` check → `game_try_room_transition`, transitioning to `STATE_GAME_OVER_FAILURE` via shared `game_leave`.

### Blocking & Ladder Maps (`engine/room.asm`, `room_block_map`, `room_ladder_map`)
- During `room_draw`, `clear_room_block_map` and `clear_room_ladder_map` zero both `120`-byte bitmaps (`40 × 24` bits, `5` bytes/row, MSB-first: cell `(col, row)` is at `map[row * 5 + (col >> 3)]`, mask `$80 >> (col & 7)`).
- Blockable instances (`obj_flags & OBJ_FLAG_NON_BLOCKABLE == 0`) with non-zero cell codes set bits in `room_block_map`; non-blockable instances tagged `"ladder"` (`obj_tags<P> & TAG_LADDER != 0`) with non-zero cell codes set bits in `room_ladder_map`. [`scripts/rooms_compile.py`](../scripts/rooms_compile.py) enforces at build time that the `"ladder"` tag is only allowed on non-blockable objects.
- Helpers: `cell_blocked`, `row_range_blocked`, `col_range_blocked`, `cell_ladder`, `row_range_ladder`, `row_range_support` (`blocked | ladder`), `col_range_ladder`, and `room_get_pickable_amount`; rows `>= 24` and cols `>= 40` always return `C=0` (or `A=0, Z=1, C=0` for `room_get_pickable_amount`).
- `room_get_pickable_amount` (`X = room_id 1..ROOM_MAX_ID`, `A = anchor_x 0..39`, `Y = anchor_y 0..23`): scans entries `0..N-1` in `room_inst_block_<K>` (checking entries where `INST_FLAG_AMOUNT` (`$40`) is set while tracking `rep_idx` and `amt_idx` independently), checks whether `(anchor_x, anchor_y)` matches any copy anchor `(x + rx*w, y + ry*h)` (for both single-copy and `repeat-*` entries), and returns `A = inst_amount[amt_idx]` (`1..255`, `Z=0, C=1`) or `A = 0` (`Z=1, C=0`) when absent or `0`. Non-amount overlays at the same cell do not shadow an entry with `amount > 0`.

### Generated Hero Sprite Data ([`scripts/compile_hero_sprites.py`](../scripts/compile_hero_sprites.py))
- Validates [`sprites/project.sprite.json`](../sprites/project.sprite.json) (8 required `description` names matching canonical engine sets `1..8`, `color_mode = 4`, consistent `color` / `color2`, uniform height `8×24` pixel grids `0..3`, `frame_duration` `1..255` with fallback `HERO_DEFAULT_FRAME_TICKS = 4`) and deterministically emits [`gen/hero_defs.asm`](../gen/hero_defs.asm) (`0 B`: `HERO_WALK_RIGHT=1`..`HERO_FALL=8`, `HERO_NUM_SETS=8`, `HERO_SPRITE_HEIGHT=24`, `HERO_SPRITE_WIDTH_CC=8`, `HERO_COLOR0=$F4`, `HERO_COLOR1=$F8`) and [`gen/hero_sprites.asm`](../gen/hero_sprites.asm) (SoA 1-based metadata `hero_set_count`, `hero_set_dur`, `hero_set_base`, flat dual-plane pointer tables `hero_frame_p0_lo`/`p0_hi` & `hero_frame_p1_lo`/`p1_hi` + `hero_set_1..8_p0/p1_lo/hi`, and deduplicated 24-byte planes `hero_plane_0..`; currently `8` sets, `27` frames -> `54` unique planes, `1428 B` total).
- [`scripts/rooms_compile.py`](../scripts/rooms_compile.py) also emits warnings `START_FOOTPRINT_BLOCKED` (start footprint overlaps blockable cells using `HERO_SPRITE_HEIGHT = 24`) and `START_AT_BOTTOM_ROW` (`start.y == 23`).

### Hero Physics, Movement, 4-Color PMG (P0 + P1) & Trail-Free Draw ([`engine/hero.asm`](../engine/hero.asm))
- **Coordinates & Visuals:** Dual overlapping Players `0` and `1` (`P0 + P1`), normal width (`HERO_SIZE = 0`, `SIZEP0 = SIZEP1 = 0`), `PCOLR0 = COLPM0 = HERO_COLOR0` (`$F4`), `PCOLR1 = COLPM1 = HERO_COLOR1` (`$F8`), `GPRIOR = PRIOR = $21` (Players in front of playfield `$01` + GTIA overlap OR-color mixing `$20`: `'1'→P0`, `'2'→P1`, `'3'→P0|P1 = $FC`; bit 4 clear). Room DLIs do not touch `COLPM0` or `COLPM1`. Horizontal `HPOSP0 = HPOSP1 = PLAYFIELD_LEFT_CC (48) + zp_hero_x` (`zp_hero_x` in `0..HERO_MAX_X_CC (152)`, initialized to `4 * cell_x`, `8` colour clocks width). Vertical PMG top `zp_hero_y = (cell_y + 1) * 8 + HERO_TOP_TO_PF_BOTTOM` (`37 - 24 = 13`), so feet sit at `bottom_pf = (cell_y + 1) * 8` (`HERO_BOTTOM_EDGE_PMG_Y = 205`). Collision footprint: `8×24` (`HERO_COLLISION_WIDTH_CC = 8` colour clocks, `HERO_SPRITE_HEIGHT = 24` scanlines). Start facing: `HERO_FACING_RIGHT` (`0`); standing pose: `hero_stand_set_tbl[zp_hero_facing]`, frame `HERO_STAND_FRAME` (`0`).
- **Six-State Machine (`HERO_STATE_STANDING = 0`, `HERO_STATE_FALLING = 1`, `HERO_STATE_JUMPING = 2`, `HERO_STATE_SQUATTING = 3`, `HERO_STATE_ON_LADDER = 4`, `HERO_STATE_SHOOTING = 5`):**
  - **Standing (`0`):** Checks `hero_check_support` (`row_range_support`: supported iff `bottom_pf % 8 == 0` and row `bottom_pf / 8` is blocked **or** a ladder within `[col_left..col_right]`); falls if unsupported. Pressing `FIRE` (`zp_fire_pressed != 0`) while standing on a ladder (`hero_ladder_under_feet`) consumes `zp_fire_pressed` and launches a normal jump (`hero_jump_from_ladder`, regardless of ammo); pressing `FIRE` on solid ground (`hero_ladder_under_feet` false, idle or walking) checks `hero_ammo_lo | hero_ammo_hi != 0` — if `0`, `FIRE` is ignored and normal input handling (`@no_ladder_fire`) continues in the same frame; if `> 0`, it stops X (`zp_hero_walk_sub = 0`) and enters `HERO_STATE_SHOOTING` (`hero_enter_shoot`). Otherwise decodes active-low Joystick `0` (`zp_joy_curr` via `hero_read_input`): `LEFT`/`RIGHT` enters `hero_update_walk`, `UP+LEFT`/`UP+RIGHT` enters `HERO_STATE_JUMPING`, `UP` only (`HERO_CMD_CLIMB_UP = 8`) enters `HERO_STATE_ON_LADDER` when a ladder overlaps the hero's body (`hero_ladder_behind`), or on a fresh press (`hero_prev_up != 0`, UP released on the previous frame) launches a standing vertical jump (`zp_hero_jump_dir = HERO_JUMP_DIR_NONE = $FF`, preserving `zp_hero_facing`), or stays idle otherwise (preventing auto-hop at ladder tops or bunny-hopping while holding `UP`); `DOWN`/`DOWN+LEFT`/`DOWN+RIGHT` enters `HERO_STATE_ON_LADDER` when the support row has an unblocked ladder shaft (`hero_can_descend_ladder`) or enters `HERO_STATE_SQUATTING` otherwise, while centre/`UP+DOWN` resets `zp_hero_walk_sub = 0` and stays idle standing (`HERO_STAND_FRAME`, `zp_hero_dirty == 0` fast path). Note: a 1-frame skew when pressing `UP` + `LEFT`/`RIGHT` may trigger a vertical hop on the first `UP`-only frame. `hero_update` clears `zp_fire_pressed` after `hero_update_state` in all states so no `FIRE` edge leaks to `game_update`. Because `hero_update` runs before `pickups_update` in `game_update`, ammo collected on frame `N` is available for shooting from frame `N+1`.
  - **Shooting (`HERO_STATE_SHOOTING = 5`):** Grounded-only one-shot animation (`HERO_SHOOT_RIGHT` / `HERO_SHOOT_LEFT` selected via `hero_shoot_set_tbl[zp_hero_facing]`, ignoring Sprite Studio `loop`). Preserves `zp_hero_facing` and X/Y (ignores joystick directions and retrigger `FIRE` presses); still checks `hero_check_support` (falls if floor vanishes) and latches `hero_prev_up`. Plays frames `0..count-1` for `hero_set_dur` each and returns cleanly to `STANDING` (`hero_enter_standing`) when the final frame expires. On entry (`hero_enter_shoot`), calls `status_ammo_dec` (16-bit decrement saturated at `0`, redraws cols `37..39` via `status_draw_ammo`, returns `A = hero_ammo_lo | hero_ammo_hi`, `Z = 1` iff `0`; clobbers `A, X, Y, status_tmp, status_tmp2`) and starts the POKEY CH4 shot SFX (`sfx_shot_idx = 1`); ignored `FIRE` presses (including `0` ammo) stay silent. No projectile yet.
- **Shot, Pickup, Footstep & Jump Sound Effects (`engine/sfx.asm`, POKEY CH4, CH3, CH2 & CH1):** Table-driven SoA envelopes driven once per frame by `sfx_update` in `game_update` (after `pickups_update`/`hazard_update`, independent of hero state and preserved across falls and room transitions; `40` cyc idle incl. JSR/RTS with `0` POKEY writes (+7 cyc vs CH2/CH3/CH4 only), `68..69` cyc CH1-only active, `152..156` cyc all 4 active). After assigning CH1 to jump SFX, **no free POKEY channel remains** (CH1..CH4 are all in use):
  - **Shot (CH4, `AUDF4`/`AUDC4`):** `sfx_shot_freq`, `sfx_shot_ctl`, `SFX_SHOT_LEN = 10` PAL frames (~200 ms); 17-bit poly noise `$80`, `AUDF4` sweep `$12 -> $3C`, volume `10 -> 0` ending in `$00`. Started by `hero_enter_shoot` (`sfx_shot_idx = 1` at `$33F9`).
  - **Pickup (CH3, `AUDF3`/`AUDC3`):** `sfx_pickup_freq`, `sfx_pickup_ctl`, `SFX_PICKUP_LEN = 9` PAL frames (~180 ms); pure square tone `$A0`, two-note rising blip `$2F -> $1F` (~E5 -> ~B5), peak volume `8 < SFX_SHOT_PEAK_VOL (10)` decaying `8 -> 0` ending in `$00`. Started in `game_update` when `pickup_took_flag != 0` (`sfx_pickup_idx = 1` at `$33FA`). CH3 is free and independent because `sfx_init` sets `AUDCTL = 0` (no 16-bit joining or filtering).
  - **Footstep (CH2, `AUDF2`/`AUDC2`):** `sfx_step_freq`, `sfx_step_ctl`, `SFX_STEP_LEN = 3` PAL frames (~60 ms); 17-bit poly noise `$80`, `AUDF2` `$A0 -> $C0 -> $00`, peak volume `3 < SFX_PICKUP_PEAK_VOL (8) < SFX_SHOT_PEAK_VOL (10)` decaying `3 -> 1 -> 0`. Triggered in `hero_tick_walk_anim` (`engine/hero.asm`, called from `hero_update_walk` only when grounded/supported and not blocked) whenever `zp_hero_anim_frame` advances into a frame with `hero_step_snd_tbl[frame] != 0` (`1, 0, 0, 1, 0`, frames `0` and `3` shared by `walk-right`/`walk-left`), setting `sfx_step_idx = 1` at `$33FB`. CH2 is free and independent (`AUDCTL = 0`, never touched by `intro.asm` or gameplay).
  - **Jump (CH1, `AUDF1`/`AUDC1`):** `sfx_jump_freq`, `sfx_jump_ctl`, `SFX_JUMP_LEN = 9` PAL frames (~180 ms); pure square tone `$A0`, smooth upward hop glide `$60 -> $59 -> $52 -> $4C -> $46 -> $41 -> $3C -> $38 -> $00` (lower register than pickup), volume `4 -> 6 -> 6 -> 5 -> 4 -> 3 -> 2 -> 1 -> 0` (`SFX_STEP_PEAK_VOL (3) < SFX_JUMP_PEAK_VOL (6) < SFX_PICKUP_PEAK_VOL (8) < SFX_SHOT_PEAK_VOL (10)`). Started in `hero_launch_jump` (`engine/hero.asm`, shared by walking jump, standing vertical jump, and ladder `FIRE` jump), setting `sfx_jump_idx = 1` at `$33FC`. CH1 is the last free POKEY channel (`AUDCTL = 0`; `intro.asm` key-clicks and `title.asm` music reinitialize POKEY on scene entry).
  - `game_enter` calls `sfx_init` (`AUDCTL = 0`, `SKCTL = $03`, `AUDC1..4 = 0`, `sfx_shot_idx = 0`, `sfx_pickup_idx = 0`, `sfx_step_idx = 0`, `sfx_jump_idx = 0`); `game_leave` calls `sfx_stop` (`AUDC1..4 = 0`, `sfx_shot_idx = 0`, `sfx_pickup_idx = 0`, `sfx_step_idx = 0`, `sfx_jump_idx = 0`) covering all exits (`CONSOL_START`, `CONSOL_SELECT`, `hero_energy == 0`, `zp_hero_fell_out`). To tune by ear, edit `sfx_*` in [`engine/sfx.asm`](../engine/sfx.asm) or `hero_step_snd_tbl` in [`engine/hero.asm`](../engine/hero.asm).
  - **Damage Red Blink (`hero_hurt_update`, visual only):** Triggered inside `status_energy_dec` (`engine/status.asm`) strictly when `hero_energy` actually decreases (damage `> 0` and old energy `> 0`; ignored on `status_energy_add`, `hazard_grace`, or `game_enter`), setting `hero_hurt_timer = HERO_HURT_TAIL_FRAMES (12)` at `$33FD` without resetting `hero_hurt_phase` at `$33FE`. `hero_hurt_update` (`engine/hero.asm`, called once per frame in `game_update` at `@check_energy` right after `sfx_update` and before `hero_energy == 0` / room transitions, so both normal and pickup frames advance it) exits in `13` cyc incl. `JSR/RTS` when idle; when active, `hero_hurt_phase` advances `1..2*HERO_HURT_BLINK_FRAMES` (`HERO_HURT_BLINK_FRAMES = 4`), writing `HERO_HURT_COLOR0 = $34` / `HERO_HURT_COLOR1 = $38` (`$3C` OR-mix) to `PCOLR0/1` and `COLPM0/1` at phase `1` and restoring `HERO_COLOR0/1` at phase `BLINK+1` or when `hero_hurt_timer` reaches `0` (`0` register writes on steady frames). `hero_init` and `hero_pmg_disable` clear both bytes and restore `HERO_COLOR0/1`. Tune `HERO_HURT_COLOR0/1` in [`colors.asm`](../colors.asm) and `HERO_HURT_BLINK_FRAMES`/`HERO_HURT_TAIL_FRAMES` in [`engine/hero.asm`](../engine/hero.asm).
  - **Walking (`hero_update_walk`):** Updates `zp_hero_facing`, uses fractional speed `HERO_WALK_STEP_CC = 1` cc per `HERO_WALK_SPEED_SUBSTEPS = 3` frames (`1/3` cc/frame; steps immediately when `zp_hero_walk_sub == 0`, resets phase on stop, turn, wall/edge stop, or state exit) via `hero_try_step_x` (clamped to `[0..152]`, testing all body rows `[top_row..bot_row]` via `hero_body_rows`/`hero_blocked_at` + `col_range_blocked`, flushing to cell edge when `step > 1`), advances `HERO_WALK_RIGHT`/`HERO_WALK_LEFT` via `hero_tick_walk_anim` at `HERO_WALK_ANIM_TICKS = 5` PAL frames/sprite frame, resets to `HERO_STAND_FRAME` against walls/edges, and enters vertical `FALLING` (`zp_hero_jump_dir = HERO_JUMP_DIR_NONE = $FF`) when stepping off a ledge.
  - **Jumping (`HERO_STATE_JUMPING = 2`) & Jump Cooldown (`hero_jump_cooldown` at `$3464`):** Triggered from grounded `UP+LEFT`/`UP+RIGHT`, fresh grounded `UP` with no ladder behind (`zp_hero_jump_dir = $FF` vertical hop in place, additionally gated in `@maybe_vjump` — after `hero_prev_up` and `hero_jump_cooldown` — by `hero_check_vjump_headroom`, which verifies all `HERO_VJUMP_HEADROOM_ROWS = HERO_JUMP_HEIGHT / 8 = 3` rows (`24` scanlines, allowing a `< 8`-scanline ceiling bump in `hero_update_jump`) strictly above the hero's head over `hero_footprint_cols` are unblocked via `row_range_blocked`, with rows above row `0` treated as clear so top-of-screen clamp stays allowed; denied presses jump straight to `@cmd_idle` with 0 PMG/POKEY writes and no cooldown/buffering), or `FIRE` while on/atop a ladder (all sharing `hero_launch_jump`) **only when `hero_jump_cooldown == 0`**. Every real launch in `hero_launch_jump` arms `hero_jump_cooldown = HERO_JUMP_COOLDOWN_FRAMES` (`50` PAL frames = `1.0 s`; compile-time guarded `1..255` — retune by editing `HERO_JUMP_COOLDOWN_FRAMES` in [`engine/hero.asm`](../engine/hero.asm)). `hero_update` ticks `hero_jump_cooldown` down once per frame **after `hero_update_state`** strictly when `zp_hero_state` is not airborne (`STANDING`, `SQUATTING`, `ON_LADDER`, `SHOOTING`), leaving it frozen during `JUMPING` and `FALLING` so a jump + landing always enforces a full 50 grounded/ladder frames before the next jump; `hero_init` (and `hero_pmg_disable`) resets it to `0`, while room transitions preserve it. During cooldown (or when `hero_check_jump_clearance_1` fails because the hero is row-aligned `(zp_hero_y - PLAYFIELD_TOP_PMG_Y) & 7 == 0` with a blockable cell in `head_row - 1` over `hero_footprint_cols`; unaligned mid-ladder and `head_row == 0` remain allowed), `UP+LEFT`/`UP+RIGHT` falls through to plain walking (`hero_update_walk`, auto-launching once cooldown hits `0` / ceiling clears), fresh `UP` without a ladder is silently ignored (idle fast path, no buffering, `hero_prev_up` still updates), and `FIRE` on/atop a ladder is silently ignored and consumed (no jump, no shot, climbing works). In `hero_update_jump`, a defense-in-depth `@zero_rise_chk` safety net ensures that any zero-rise ceiling snap (`snapped_y == zp_hero_y`) or top-clamp (`zp_hero_y <= HERO_MIN_PMG_Y`) while `hero_check_support` is true returns to `HERO_STATE_STANDING` instead of entering `FALLING` and passing through the floor. Walking off a ledge neither arms nor blocks cooldown; a ceiling-hit jump still arms it. Committed ballistic arc (`hero_jump_steps = [4, 4, 3, 3, 3, 2, 2, 2, 1, 1, 1, 1]`, `HERO_JUMP_HEIGHT = 27` scanlines, max step `<= 8`), clamping Y at `HERO_MIN_PMG_Y = PLAYFIELD_TOP_PMG_Y (37)`, stopping head against blocked ceilings (`row_range_blocked` over `[col_left..col_right]`), passing freely through non-blockable ladders while rising unless pure `UP` (`HERO_CMD_CLIMB_UP`) is held after the launch frame (`zp_hero_jump_idx > 0`) to latch onto a ladder behind the body (`HERO_STATE_ON_LADDER`), moving horizontally by `HERO_JUMP_SPEED_CC = 1` cc/frame only when `zp_hero_jump_dir < $80` (side walls/edges stop X only; vertical hops never call `hero_try_step_x`), animating `HERO_JUMP_RIGHT`/`HERO_JUMP_LEFT` through rise and descent, and switching to `FALLING` at the apex (`zp_hero_fall_idx = 0`).
  - **Falling (`HERO_STATE_FALLING = 1`) & Fall Damage (`hero_fall_start_y` at `$3465`):** Allows mid-air ladder grab with pure `UP` (`HERO_CMD_CLIMB_UP`) whenever `hero_ladder_behind` is true (no damage); applies committed jump X velocity if `zp_hero_jump_dir != $FF` (walk-off falls ignore air input), records `hero_fall_start_y = zp_hero_y` once on frame 1 (`zp_hero_fall_idx == 0`, before any vertical movement, covering ledge walk-off, jump apex, ceiling-hit, and unsupported spawn; preserved across horizontal room transitions), steps vertically by `hero_fall_steps = [1, 1, 2, 2, 3, 3, 4]` (max `<= 8`), lands cleanly in `STANDING` on any crossed blocked **or** ladder row boundary (`row_range_support`), or sets `zp_hero_fell_out = 1` -> `STATE_GAME_OVER_FAILURE` when `zp_hero_y >= PLAYFIELD_BOTTOM_PMG_Y (229)`. On landing (after snapping `zp_hero_y`), computes `distance = landed zp_hero_y - hero_fall_start_y`, `excess = max(0, distance - HERO_FALL_SAFE_SCANLINES)` (`32` scanlines = 4 cells, compile-time guarded `> HERO_JUMP_HEIGHT (27)` and `<= 255`), and `damage = min(255, (excess >> 3) * HERO_FALL_DMG_PER_CELL)` (`HERO_FALL_DMG_PER_CELL = 5`, compile-time guarded `1..255`). If `damage > 0`, calls `status_energy_dec` once (updating `hero_energy`, status digits, and `hero_hurt_timer`); zero damage skips the call completely. Retune by editing `HERO_FALL_SAFE_SCANLINES` and `HERO_FALL_DMG_PER_CELL` in [`engine/hero.asm`](../engine/hero.asm).
  - **Squatting (`HERO_STATE_SQUATTING = 3`):** Grounded-only hold on `DOWN` (`HERO_CMD_SQUAT`, facing preserved) or `DOWN+LEFT`/`DOWN+RIGHT` (when not above an unblocked ladder shaft); keeps X stationary, plays `HERO_SQUAT_RIGHT`/`HERO_SQUAT_LEFT` as a one-shot crouch (`0 -> count-1`, holding final crouched frame with `zp_hero_dirty == 0`), supports mid-squat direction flips (`DOWN+LEFT` <-> `DOWN` <-> `DOWN+RIGHT`) without flicker, falls if support disappears, and returns to `STANDING` on release.
  - **On Ladder (`HERO_STATE_ON_LADDER = 4`):** Gravity disabled; uses `HERO_UP_DOWN` (4 frames, `hero_set_dur`) while moving and holds current frame with `zp_hero_dirty == 0` when stationary. `UP` climbs at `HERO_CLIMB_SPEED = 1` scanline/frame (stopping at blocked ceilings/`HERO_MIN_PMG_Y`, and transitioning cleanly to `STANDING` upon reaching the top rung where `ladder_under_feet` is true and `ladder_behind` is false — stacked vertical ladders climb seamlessly). `DOWN` descends at `HERO_CLIMB_SPEED = 1` scanline/frame (landing in `STANDING` on any crossed blockable floor below, or entering `FALLING` if descending off a hanging ladder). `LEFT`/`RIGHT` (including diagonal climb/descend) moves sideways within ladder columns via `hero_try_ladder_step_x` (enforcing screen edges, blockable walls, and `col_range_ladder` on the leading column). `FIRE` consumes `zp_fire_pressed` and launches a normal jump (`hero_jump_from_ladder`).
- **Partial PMG Clearing (`hero_pmg_draw`):** Skips all writes (`18` cyc incl. `JSR/RTS`) when `zp_hero_dirty == 0`. On move/frame change, clears **only vacated scanlines** on both `PMG_P0` and `PMG_P1` (`[old_y .. old_y + delta - 1]` when moving down by `delta < 24`, `[new_y + 24 .. new_y + 24 + delta - 1]` when moving up by `delta < 24`, or `24` bytes when jumping `>= 24` lines, hard-clipped `< 256`), copies 24-byte P0 and P1 planes into `PMG_P0 + zp_hero_y` and `PMG_P1 + zp_hero_y`, and updates `HPOSP0` and `HPOSP1`. Runs right after `wait_frame` (vertical blank / overscan before scanline `37`) without flicker.

### VBI Object Animation Engine (`engine/anim.asm`, PAL 50 Hz Only)
- **Deferred VBI (`game_vbi_deferred` via `VVBLKD`):** Tests `zp_anim_active` first; on static rooms (`zp_anim_active == 0`) `anim_tick` exits in `11` cycles (`bne @active / rts`; `19` cycles total for `game_vbi_deferred` up to `XITVBV`), resets `zp_dli_idx = 0`, and exits cleanly.
- **Minimal Real Copies Only & Budget (`ANIM_VBI_GLYPH_BUDGET = 12` slots/VBI = `<= 96` bytes):**
  - Pass 1 decrements all `anim_st_cnt[0..anim_room_count-1]` counters unconditionally (zero timer drift even when copies defer), advances `anim_st_frame` (applying `anim_grp_*` pass counters `anim_st_rep` when `ANIM_FLAG_GROUPS` is set: decrementing `anim_st_rep` on group end to jump to `first_g`, or initializing `anim_st_rep = repeat_g` when entering `first_g` from outside), and reloads `anim_st_cnt` with the entered frame's effective duration (`anim_speed[id]` when `ANIM_FLAG_VAR_DUR == 0`, else `anim_dur_pool[anim_speed[id] + frame]` in compact mode or `(anim_dur_lo/hi[id])[frame]` when `ANIM_DUR_WIDE == 1`).
  - Pass 2 services pending objects round-robin from `zp_anim_cursor`:
    - **Form 1:** Compares each slot's target pattern index against `anim_slot_cur[sbase + s]`, skipping unchanged slots with `0` charset writes and `0` budget cost.
    - **Form 2:** Walks `[count, slot, pat]` delta pairs transition-by-transition (`(anim_st_vis, anim_st_vrep)` -> `(anim_st_frame, anim_st_rep)` using `anim_grp_*` and loop-back deltas `F + g` when `ANIM_FLAG_GROUPS` is set), preserving any in-flight `anim_st_pos` if deferred mid-delta so no frame change is lost.
  - When `ANIM_POOL_COUNT <= 1`, `_anim_copy_pattern` uses unrolled `anim_pool0_b0..b7,X` loads (`~110` cycles/glyph); when `ANIM_POOL_COUNT > 1` (`> 256` unique patterns), it indexes `(anim_pb_lo/hi)` per bank.
- **Measured CPU Cost (`py65`, Room 1 production build `count_copies=False`):**
  - `game_vbi_deferred` (Room 1 animated: `anim_tick` + `zp_dli_idx = 0` + `XITVBV`): `134` cyc on countdown-only VBI ticks, `1,325`–`3,378` cyc on glyph-copy ticks. Static room (`zp_anim_active == 0`): `anim_tick` = `11` cyc (`bne @active / rts`).
  - `hero_update` (runs post-`wait_frame` each VBLANK): `221` cyc standing idle (0 PMG writes), `234` cyc walk wait frame (`1,855` cyc walk move frame), `234` cyc crouch hold (`661` cyc squat start/frame swap), `1,366`–`2,084` cyc jump rise/descent/landing, `338` cyc bottom-edge exit (`hero_pmg_erase_drawn`). Worst-case combined VBI + hero frame (`3,378 + 2,084 = 5,462` cyc, fitting comfortably within PAL frame budget).
  - Animation micro-benchmarks (`count_copies=False`): ungrouped idle = `40` cyc; 1-slot advance = `531` cyc (Form 1 ungrouped) / `618` cyc (Form 2 ungrouped); mixed ungrouped 1-slot = `552` / `676` cyc; grouped Form 1 1-slot = `565`–`662` cyc; grouped Form 2 = `773`–`1,033` cyc.
- **Room Re-entry Reset:** `room_anim_init` copies frame `0` bytes into each varying dedicated charset RAM slot, initializes `anim_slot_cur` for Form 1 objects, initializes `anim_st_rep`/`anim_st_vrep` to `repeat_0` when frame `0` begins an effective group (`0` otherwise), and resets `anim_st_cnt` to frame `0`'s effective duration and `anim_st_vis = anim_st_frame = anim_st_pos = 0`.

### Runtime Memory Map & Zero-Page Usage

| Region / Symbol | Address | Size | Purpose |
| --- | --- | --- | --- |
| Code Segment (Low) | `$2000..$269E` | `1695 B` | Entrypoint, state machine, RLE, PMG helpers, input, DLI/VBI, title scene |
| `SCREEN_VRAM` | `$3000..$33BF` | `960 B` | Shared `40×24` ANTIC Mode 4 screen buffer (does not cross 4 KB boundary) |
| `STATUS_LINE_VRAM`, status & pickup vars | `$33C0..$33FF` | `64 B` | `40` B ANTIC Mode 2 status line (`$33C0..$33E7`), `hero_energy` (`$33E8`), `hero_ammo` (`$33E9..$33EA`), `status_tmp`/`status_tmp2` (`$33EB..$33EC`), `hazard_timer` (`$33ED`), `room_cur_pick_idx` (`$33EE`), `pickup_hx1..pickup_tmp` (`$33EF..$33F5`), `hazard_grace` (`$33F6`), `hero_prev_up` (`$33F7`), `game_consol_prev` (`$33F8`), `sfx_shot_idx` (`$33F9`), `sfx_pickup_idx` (`$33FA`), `sfx_step_idx` (`$33FB`), `sfx_jump_idx` (`$33FC`), `hero_hurt_timer` (`$33FD`), `hero_hurt_phase` (`$33FE`), `hazard_enemy_timer` (`$33FF`) |
| `room_dlist` | `$3440..$3463` | `36 B` | Runtime Display List (`2×DL_BLANK8`, `DL_BLANK4`, `DL_MODE_2\|DL_LMS\|DL_DLI`, `DL_BLANK1`, `24×DL_MODE_4`, `LMS`, `JVB`; does not cross 1 KB boundary) |
| `hero_jump_cooldown` | `$3464` | `1 B` | Grounded/ladder jump cooldown (`0` = ready, `1..HERO_JUMP_COOLDOWN_FRAMES (50)`; armed in `hero_launch_jump`, ticked in `hero_update` when not airborne, cleared in `hero_init`, preserved across room transitions; guarded `< hero_fall_start_y`) |
| `hero_fall_start_y` | `$3465` | `1 B` | PMG Y recorded on frame 1 of fall (`zp_hero_fall_idx == 0` in `hero_update_fall`, before vertical movement; preserved across horizontal room transitions; used on landing to compute fall damage; guarded `< cur_row_style`, `$3466..$3467` free) |
| `cur_row_style` | `$3468..$347F` | `24 B` | Active room per-row style cache (`0..23`) |
| `room_dli_style` | `$3480..$3497` | `24 B` | Ordered target style IDs for DLI transitions (`[0]` = status→row 0, `[1..K]` = room row changes) |
| `room_dli_count` | `$3498` | `1 B` | Scheduled DLI transition count (`1..24`; always `>= 1` due to status-line DLI #0) |
| `cur_room_id` | `$3499` | `1 B` | Currently displayed 1-based room ID |
| `pickup_collected_bits` | `$349A..` | `PICKUP_BITMAP_CAP B` (`2 B` on `rooms.yaml`, max `32 B`) | Persistent bitmask of collected global pickables (`1` bit/copy, cleared in `game_enter` only; guarded `< $34E0`) |
| `anim_room_count`, `anim_st_*`, `anim_slot_cur`, `rect_*`, `rect_repair_buf` | `$34E0..` | `1 + (8 + (1 if ANIM_F2_GRP_COUNT > 0 else 0))*ANIM_STATE_CAP + ANIM_SLOT_CAP + 10 + RECT_REPAIR_BUF_CAP B` | Active-room animated object state, followed by local rectangle repair scratch (`rect_x..rect_buf_row`) and `rect_repair_buf` (`RECT_REPAIR_BUF_CAP = MAX_OBJ_CELLS = 30` B at `$3514..$3531`, guarded `< $3700`) |
| `room_block_map` | `$3700..$3777` | `120 B` | `40×24` cell blocking bitmap (5 B/row, built by `room_draw`) |
| `room_ladder_map` | `$3778..$37EF` | `120 B` | `40×24` cell ladder bitmap (5 B/row, built by `room_draw` for `"ladder"`-tagged objects) |
| `PMG_BASE` (`PMG_P0`, `PMG_P1`) | `$3800..$3FFF` (`$3C00..$3DFF`) | `2048 B` (`512 B`) | 2 KB-aligned single-line PMG buffer (`PMG_P0` + `PMG_P1` hold 4-color Hero sprite) |
| Title, Status Font & Music | `$4000..$4BFF`, `$5000..$5D3F` | `3072 B`, `3392 B` | Title charsets (`title_charset_2` at `$4800` also serves intro, gameover, title PMG, and the gameplay status bar) and isolated POKEY audio player/song segment |
| Room Data & Gameplay Engine | `$6000..$A5D2`, `$A5E0..$AAC5`, `$AAE0..$ABD1` | `19371 B` | `gen/charsets.asm` (`1 KB` aligned at `$6000`), `gen/styles.asm`, `objects.asm`, `rooms.asm`, `teleports.asm`, `animations.asm`, `intro_text.asm`, `hero_sprites.asm`, `enemies.asm`, plus `engine/room.asm`, `engine/anim.asm`, `engine/hero.asm`, `engine/enemies.asm`, `engine/bullets.asm`, `engine/sfx.asm`, `engine/status.asm`, `engine/pickups.asm`, `engine/teleports.asm`, `scenes/intro.asm`, `scenes/game.asm`, `scenes/gameover.asm` (`1024 B` freed by removing duplicate `status_font`) |
| `zp_hero_*` | `$98..$9F`, `$AA..$AF`, `$CF`, `$DA..$DF` | `21 B` | Hero coordinates, draw tracking, 4-state machine, facing, animation timer, fall/jump step indices, jump direction, decoded command, walk sub-step countdown, collision scratch, and frame pointer in [`zeropage.asm`](../zeropage.asm) |
| `zp_room_*` | `$B0..$CE` | `31 B` | Plane pointers, stamp cursor, repeat counters, and blocking-map scratch bytes in [`zeropage.asm`](../zeropage.asm) (`zp_dli_idx = $82` reused for DLI indexing) |
| `zp_anim_*` | `$E0..$FD` | `30 B` | VBI-safe animation state flags, budget, cursor, source/scode/dest/bank pointers, and Form 1/2/group scratch bytes in [`zeropage.asm`](../zeropage.asm) |

### Enemy Engine, Merged Band DLI & VBI PMG Blit (`engine/enemies.asm`, `engine/dli.asm`)
- **Hardware Players:** Hero uses `P0 + P1` (`GAME_PRIOR = $21`, bit 5 `$20` OR-mixing always enabled). Enemies use `P2` and `P3` (`PMG_P2 = $3E00`, `PMG_P3 = $3F00`, single-line resolution, `SIZEP2 = SIZEP3 = 0`). Allowed area combos: `[2c]` (P2), `[2c, 2c]` (P2 & P3), `[4c]` (P2 + P3 overlapped with GTIA OR-mix `COLPM2 | COLPM3`).
- **Merged Style + Enemy Band DLI (`room_dli_handler`):** `room_setup_display` builds `cur_row_en_area[0..23]` (`$FF` = gap) and merges enemy band boundaries with row-style changes via `room_dli_flags[k]` (`DLI_MODE_STYLE_ONLY=$00` keeping `pre_wsync=38 <= 40` & `post_wsync=40 <= 45`, `DLI_MODE_ENEMY_ONLY=$01` updating `HPOSP2/3`+`COLPM2/3` in `24` cyc post-WSYNC, `DLI_MODE_STYLE_EN_PRE=$02` committing `HPOSP2/3`+`COLPM2/3` pre-WSYNC on gap/status scanline 7 where `PMG_P2/P3 == $00`, and `DLI_MODE_STYLE_EN_POST=$03` committing playfield style first then `HPOSP2/3`+`COLPM2/3`). When two areas touch across a row-style change (`DLI_MODE_STYLE_EN_POST`), `enemies_init` enables a 1-scanline top clip guard (`en_clip_top = band_top + 1`) so scanline 0 of the new band stays `$00` while P2/P3 registers commit cleanly before scanline 1. `game_vbi_deferred` zeroes `HPOSP2`/`HPOSP3` at top of frame so enemies never appear over the status bar.
- **VBI-Only PMG Writes & Cycle Budget:** `enemies_update` (called in `game_update` step 1b after `hero_update`) NEVER writes to `PMG_P2`/`PMG_P3`. Horizontal movement updates `en_area_hpos2/3` only (zero PMG writes). Vertical movement and animation frame changes set `en_dirty[i]` + `zp_en_vbi_dirty = 1`, serviced strictly inside `game_vbi_deferred` -> `enemies_vbi_blit` with a round-robin budget of `ENEMY_VBI_LINE_BUDGET = 48` player-scanline copies per VBI (at least 1 dirty enemy always blitted). Graphics are clipped to `[en_clip_top, en_band_bot)` without 8-bit underflow even when `sprite_h > band_h`.
- **State Lifecycle, Collision & Out-of-Scope Hooks:** All per-room enemy state (`ENEMY_RAM_START..ENEMY_RAM_END`, including per-enemy `en_alive`, sized dynamically from `MAX_ROOM_ENEMIES` / `MAX_ROOM_ENEMY_AREAS` and guarded `< room_block_map = $3700`) resets on every room entry (`enemies_init` sets `en_alive[i] = 1`), with `enemies_reset_rng` called in `game_enter` (leaving `en_rng_vec` injectable for py65 tests). Hero–enemy pixel contact is checked in `hazard_update` (`engine/pickups.asm`) using `P0PL | P1PL` masked by `HAZARD_ENEMY_COL_MASK = PL_COL_P2 | PL_COL_P3` (`$0C`), with `HAZARD_ENEMY_DAMAGE = 5`, `HAZARD_ENEMY_TICK_FRAMES = 1`, and independent `hazard_enemy_timer` (`$33FF`, reset on game start, room entry, and no-contact frames). `M0PL` and `M1PL` (masked by `BULLET_ENEMY_COL_MASK = $0C`), `P0PF | P1PF` (COLPF3), and `P0PL | P1PL` (P2/P3) are ALL read once per frame in `hazard_update` at the start of VBLANK (after the full frame including DLI bands has drawn), followed by a single `HITCLR` write. `enemy_kill` marks `en_alive[i] = 0`, immediately clears the enemy's owned `en_area_hpos2/3` slot(s) (both for 4c enemies), schedules VBI PMG erasure via `_en_blit_one`, and leaves a marked `on-enemy-killed` hook for future scoring/FX.

### Hero Bullets Engine (`engine/bullets.asm`, GTIA Missiles `M0` / `M1`)
- **Hardware Assignment & PRIOR Policy:** Players `P0+P1` = hero, `P2+P3` = enemies; bullets use GTIA Missiles `M0` (slot 0, `COLPM0`) and `M1` (slot 1, `COLPM1`). `GAME_PRIOR = $21` keeps bit 4 CLEAR (5th-player mode OFF), so missiles keep hero colors and NEVER trigger `COLPF3` hazard logic. `GAME_DMACTL = $3E` enables Missile DMA (`$04`) and `GAME_GRACTL = $03` enables Missiles display (`$01`).
- **Missile Bit Layout (`PMG_MISSILES = $3B00..$3BFF`):** Single-line 256-byte buffer, 1 byte per scanline: `M0` = bits `1..0` (`$03` / `$FC`), `M1` = bits `3..2` (`$0C` / `$F3`), `M2` = bits `5..4` (`$30`, unused), `M3` = bits `7..6` (`$C0`, unused). During gameplay, writes to `PMG_MISSILES` happen ONLY in `game_vbi_deferred` -> `bullets_vbi_blit` using read-modify-write preserving the other bullet's bits and `M2`/`M3` (`6` cyc idle; `~72` cyc 1-slot draw/erase; `~245` cyc worst-case both slots erase+draw). Horizontal flight updates `HPOSM0`/`HPOSM1` (and `SIZEM` on stage change) only (`0` PMG writes). `SIZEM` bits are maintained independently per missile via `bul_sizem_shadow`.
- **Tunables & Swept-Path Invariants (`engine/bullets.asm`):** `BULLET_MAX = 2`, `BULLET_HEIGHT = 2`, `BULLET_SPAWN_Y_OFFSET = 7`, `BULLET_SPAWN_X_RIGHT = HERO_SPRITE_WIDTH_CC (8)`, `BULLET_SPAWN_X_LEFT = 0`, `BULLET_STAGE2_DIST = 24`, `BULLET_STAGE3_DIST = 56`, `BULLET_WIDTH_1/2/3 = 2/4/8`, `BULLET_SPEED_1/2/3 = 2/4/6` (compile-time asserted `BULLET_SPEED_n <= BULLET_WIDTH_n`), `BULLET_SIZEM_1/2/3 = $00/$01/$03`, `BULLET_ENEMY_COL_MASK = $0C`. `HPOSM` is computed from leading edge & width (`PLAYFIELD_LEFT_CC + lead` for LEFT, `PLAYFIELD_LEFT_CC + lead - width` for RIGHT) so widening produces no leading-edge jump.
- **Lifecycle, Termination & Memory:** Bullets occupy `33` B of fixed RAM (`BULLET_RAM_START..BULLET_RAM_END` after `ENEMY_RAM_END`, guarded `< $3700`) plus `3` VBI-safe zero-page bytes (`zp_bul_vbi_dirty/slot/tmp` at `$93..$95`). A shot requires `hero_ammo > 0`, `hero_energy > 0`, `zp_hero_fell_out == 0`, grounded state, and a free slot (`bullets_has_free_slot`). Bullets terminate on blockable walls (`room_block_map` swept columns over all covered rows; non-blockables ignored), screen edges (`0..159` cc), confirmed enemy hit (`M0PL`/`M1PL` software-resolved against alive enemies' band-clipped boxes, preferring nearest to origin; no-match ignored), or reset (`bullets_reset` on room transitions; `bullets_reset_full` on `game_enter`, `game_leave`, `gameover_*_enter`, `title_enter`).

### Known Limitations
- PAL-only timing (`50` Hz VBLANK ticks; NTSC timing is uncalibrated).
- **Overlapping `[2c, 2c]` enemies OR-mix colours:** Because the 4-colour hero on `P0 + P1` requires GTIA `PRIOR` bit 5 (`$20`) to remain enabled across all scanlines (`GAME_PRIOR = $21`), and bit 5 globally enables OR-colour mixing for both `P0|P1` and `P2|P3`, two separate 2-colour enemies sharing a band (`[2c, 2c]` on P2 and P3) will OR-mix (`COLPM2 | COLPM3`) on any overlapping pixels where they cross horizontally.
- **Enemy sprite width:** Enemy sprites must have `width == 8` (`SIZEP2 = SIZEP3 = 0`); wider sprites are rejected at compile time.
- Cross-room enemy persistence, scoring, enemy bullets/SFX, and invulnerability/knockback are not yet implemented — room-to-room transitions, key collection & HUD inventory, bidirectional door teleportation (with persistent `opened_doors` and `alternative` OPEN/CLOSED visuals), persistent pickables, COLPF3 hazard damage, enemies (all 6 movement strategies, speeds, pauses, 2c/4c rendering, band DLI & VBI blitting, hero-enemy damage, bullet hit/kill & removal), hero shooting (`M0`/`M1` bullets), grounded walking, jumping, squatting, ladder climbing, and falling are active.
