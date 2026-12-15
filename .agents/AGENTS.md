# Project Context — Funky Koval: Wbrew Sobie (Atari 800XL / 65XE)

> **Note to Agent:** Generic 6502 hardware rules, Zero Page limits, syntax restrictions and cycle-counting are in `.agents/rules/`. This file describes the **actual** layout, build pipeline and tooling of THIS project. If it disagrees with the code, trust the code and fix this file.

## 1. ROLE & SCOPE
- You act as a Senior Embedded Systems Architect and Python Tooling Engineer.
- The project is an adventure/action game (see `MECHANIKA.md`) built from 6502 assembly (MADS) for the engine, plus Python (PyYAML, Pillow, PySide6, pytest, py65) for data compilers, editors and tests.
- Target: stock 64 KB Atari 800XL/65XE (no extended RAM, no VBXE).
- Before changing an unfamiliar subsystem read, as relevant:
  - `MECHANIKA.md` — game rules and hero movement (Polish),
  - `README.md` — build pipeline and tools,
  - `docs/rooms-data-format.md` — `rooms.yaml` format (objects, tags, rooms, animations, teleports),
  - `room_editor/SPECIFICATION.md` — room editor spec,
  - `HISTORY.md` — recent changes.
- There are no `ARCHITECTURE.md` or `MEMORY_USAGE.md` files. Memory facts come from `main.asm` and `scripts/check_memory.py`.

---

## 2. DEVELOPMENT WORKFLOW (CRITICAL)
- After modifying any code or data file (`.asm`, Python, `rooms.yaml`, sprites, music, texts), run:
  ```bash
  make all
  ```
- Target chain: `assets → data → audio → xex → tests → check_memory`.
  Other targets: `make run` (launch in AltirraSDL), `make clean` (removes `gen/` and `funky_koval.xex`).
- Prerequisites: MADS (path in `Makefile`, override with `MADS=...`), Python 3.10+ with `.venv` and `requirements.txt`, GNU Make.
- Resolve all errors, warnings and test failures before proposing further edits.
- All tests must pass before a task is complete. Where possible, py65 tests should check that the Python model and the 6502 routine give identical results.

---

## 3. MEMORY LAYOUT
- OS ROM stays enabled: all code, graphics and data **MUST end at or below `$BFFF`**. `$C000`–`$DFFF` is never RAM.
- Fixed runtime-only RAM (`$1000`–`$1FFF`, below the XEX load range; written only after the program starts, so whatever DOS/loader was resident there is overwritten and `main` sets `COLDST=1` so RESET cold-boots). `$0700`–`$07FF` is still unused, `$0800`–`$0FFF` is the scene buffer (below):
  - `$1000..$13BF`: `SCREEN_VRAM` (`960` B, `40×24` ANTIC Mode 4).
  - `$13C0..$13FF`: `STATUS_LINE_VRAM` (`40` B, `$13C0..$13E7` ANTIC Mode 2 status bar), `hero_energy` (`$13E8`), `hero_ammo` (`$13E9..$13EA`), `status_tmp`/`status_tmp2` (`$13EB..$13EC`), `hazard_timer` (`$13ED`), `room_cur_pick_idx` (`$13EE`), `pickup_hx1..pickup_tmp` (`$13EF..$13F5`), `hazard_grace` (`$13F6`), `hero_prev_up` (`$13F7`), `game_consol_prev` (`$13F8`), `sfx_shot_idx` (`$13F9`), `sfx_pickup_idx` (`$13FA`), `sfx_step_idx` (`$13FB`), `sfx_jump_idx` (`$13FC`), `hero_hurt_timer` (`$13FD`), `hero_hurt_phase` (`$13FE`), `hazard_enemy_timer` (`$13FF`).
  - `$1440..$1499` + `$149A..`: `room_dlist` (`$1440..$1463`, `36` B), `hero_jump_cooldown` (`$1464`, `1` B), `hero_fall_start_y` (`$1465`, `1` B; guarded `< cur_row_style`, `$1466..$1467` free), `cur_row_style` (`$1468..$147F`), `room_dli_style` (`$1480..$1497`, `24` B), `room_dli_count` (`$1498`, `1..24`), `cur_room_id` (`$1499`), `pickup_collected_bits` (`$149A..`, `PICKUP_BITMAP_CAP` B persistent collected-pickables bitmap, guarded `< $14E0`).
  - `$14E0..`: room animation runtime state, followed by local rectangle repair scratch (`rect_x..rect_buf_row`, `10` B) and `rect_repair_buf` (`RECT_REPAIR_BUF_CAP = MAX_OBJ_CELLS` B), followed by enemy DLI & runtime state SoA (`ENEMY_RAM_START..ENEMY_RAM_END`: `room_dli_flags`, `room_dli_en_area`, `cur_row_en_area`, `en_area_hpos2/3`, `en_area_col2/3`, `en_rng_vec`, and per-enemy state incl. `en_alive` sized by `MAX_ROOM_ENEMIES` / `MAX_ROOM_ENEMY_AREAS`), followed by hero bullets runtime state SoA (`BULLET_RAM_START..BULLET_RAM_END`, `33` B for `M0`/`M1`, guarded `< $1700`); `$1700..$17EF`: `room_block_map` / `room_ladder_map`; `$1800..$1FFF`: 2 KB single-line PMG buffer (`PMG_MISSILES` `$1B00` M0/M1 bullets, `PMG_P0`/`PMG_P1` hero, `PMG_P2`/`PMG_P3` enemies).
- `main.asm` is one flowing segment from `org $2000` (only `.align` gaps; entry point is `run main`):
  - `$2000`: `gen/charsets.asm` (room charsets, 1 KB each), then `gen/title_screen_data.asm`, which starts with the resident `title_charset_N` (last title charset: game font + status bar, 1 KB aligned with no padding because it follows the room charsets), the title RLE map, `title_dlist`/`game_dlist` (kept in one 1 KB page by an `.align` guard).
  - Then `main` and the state machine, `lib/rle.asm`, `lib/lzb.asm`, `lib/pmg.asm`, `engine/input.asm`, `engine/dli.asm`, `scenes/title.asm`, `gen/gameover_success_data.asm`, `lib/player.asm`, `gen/title_music.asm`, `gen/scene_packs.asm` (LZB blobs), then `gen/*` game data and the engine/scenes.
- Scene buffer `$0800..$0FFF` (runtime only, written after load): `title_enter` unpacks title charsets `0..N-2` there; `gameover_success_enter` unpacks its ANTIC 2 charset (`$0800`) and victory music (`$0C00`, assembled for that address by `gen/gameover_success_music_reloc.asm`). Packing: `scripts/pack_scene_assets.py` + `scripts/lzb.py` (`make pack`). `gen/gameover_success_charset.asm` is still generated by the game-over compiler but is no longer included by `main.asm`.
- Free-RAM report (`scripts/report_free_ram.py`, `make free_ram`) covers `$1000..$BFFF`. Full audit and further options: `docs/memory-audit.md`.
- Keep audio player code and song data isolated from dynamic buffers, sprite tables and graphics data.
- `scripts/check_memory.py` is the single source of truth for segment bounds and headroom. It runs in `make all`.
- Do not keep the whole world in RAM: load the current room only (see `MECHANIKA.md` §8.2).

---

## 4. PROJECT STRUCTURE

| Path | Purpose |
| --- | --- |
| `main.asm` | Entry point; includes all modules in ascending `org` order |
| `hardware.asm`, `colors.asm` | Hardware equates (ANTIC/GTIA/POKEY/PIA) and color constants |
| `zeropage.asm` | Zero-page allocations (`$80`–`$FF` only) |
| `engine/` | `input.asm`, `dli.asm`, `room.asm` (room rendering/logic & pickup bitmap helpers), `anim.asm` (object animations), `hero.asm` (hero movement/state/sprites), `enemies.asm` (enemy strategies, alive/kill state, animation & VBI PMG P2/P3 blitter), `bullets.asm` (hero M0/M1 bullets, VBI RMW missile blitter & enemy hit resolution), `sfx.asm` (4-channel POKEY SFX), `status.asm` (ANTIC 2 status bar energy/ammo), `pickups.asm` (persistent pickups & unified GTIA collision/hazard handler) |
| `lib/` | `rle.asm` (RLE decompressor), `pmg.asm` (PMG helpers), `player.asm` (POKEY music player) |
| `scenes/` | `title.asm`, `intro.asm`, `game.asm`, `gameover.asm` |
| `gen/` | Generated ASM/data/`.lab`/`.lst` — **never edit by hand**; recreated by `make` |
| `rooms.yaml` | SSOT for rooms, object groups, tags, animations, teleports |
| `sprites/` | `project.sprite.json` (hero sprites SSOT), `enemies.sprite.json` |
| `music/` | `title.dsl`, `title.arrangement.json` (music SSOT) |
| `texts/intro.txt` | Intro text SSOT |
| `images/`, `fonts/` | `title.png`, `castle.png`, `game-over-success.png`; `font.fnt` (game charset) |
| `scripts/` | Compilers and tools: `rooms_compile.py`, `compile_enemies.py`, `compile_hero_sprites.py`, `compile_title_screen.py`, `compile_gameover_success.py`, `compile_intro.py`, `compile_music.py`, `png_to_charset.py`, `check_memory.py` |
| `room_editor/` | PySide6 room editor; writes `rooms.yaml` |
| `sprite_studio/` | PySide6 sprite/animation editor; writes `sprites/project.sprite.json` |
| `tools/` | `render_room_png.py` |
| `tests/` | pytest + py65 tests (`test_engine.py`, `test_hero.py`, `test_hero_move.py`, `test_room_*.py`, `test_rooms_compile.py`, ...) |
| `docs/` | Data format docs |
| `.github/workflows/` | `portal-deploy.yml`, `release.yml` |

---

## 5. DATA PIPELINE
- **SSOT:** `rooms.yaml`, `sprites/*.sprite.json`, `music/*`, `texts/intro.txt`, `images/*.png`, `fonts/font.fnt`. Compilers in `scripts/` turn them into `gen/*.asm`.
- **Do not modify SSOT files without user permission** (scripts are fine). The editors (`room_editor`, `sprite_studio`) write the SSOT directly.
- **Structure-of-Arrays** for all generated tables, so the 6502 can index with `LDA table,X`.
- **Build-time validation** in the Python compilers (bounds, references, tags/flags) before ASM generation.
- Makefile dependencies must regenerate `gen/` whenever sources or compilers change.

---

## 6. ENGINE NOTES
- Game scenes are state-like modules in `scenes/` (title → intro → game → game over), each with `*_enter` / `*_update` procs. `zp_next_state` requests a scene change.
- `game_update` (`scenes/game.asm`) runs once per frame in strict order: reset `zp_dli_idx`, consume the post-switch hazard grace (step 0: once after `game_enter`/an accepted room transition, when `hazard_grace` is set, flush all GTIA latches with `HITCLR` — defense-in-depth: the commit is VBLANK-synchronized via `wait_frame`, so no partial frame should occur, but any stray `P0PF|P1PF` COLPF3 or `P0PL|P1PL` latch must never deal damage), call `hero_update` (movement, collision, PMG draw, consumes `zp_fire_pressed`) and check `zp_hero_fell_out`, run `enemies_update`, run `pickups_update` (collects touched pickables, applies `status_energy_add`/`status_ammo_add`, repairs each taken copy's cell rectangle in place via `pickup_repair_rect` → `room_redraw_rect` with zero display blanking; if any collected: set `sfx_pickup_idx = 1`), run unified `hazard_update` (reads `P0PF|P1PF` and `P0PL|P1PL` once at top of VBLANK, writes `HITCLR` once, skips COLPF3 and resets `hazard_timer` when `pickup_took_flag != 0`, otherwise subtracts `HAZARD_DAMAGE=2` every `HAZARD_TICK_FRAMES=1` frames, and applies `HAZARD_ENEMY_DAMAGE=5` every `HAZARD_ENEMY_TICK_FRAMES=1` frames on `HAZARD_ENEMY_COL_MASK = PL_COL_P2|PL_COL_P3` contact via `hazard_enemy_timer`), run `sfx_update` (`engine/sfx.asm`, POKEY CH4 shot `sfx_shot_freq`/`sfx_shot_ctl` `SFX_SHOT_LEN = 10` started by `hero_enter_shoot`, CH3 pickup `sfx_pickup_freq`/`sfx_pickup_ctl` `SFX_PICKUP_LEN = 9` `$A0` `$2F->$1F` peak `8 < 10` started on `pickup_took_flag != 0`, plus CH2 footstep `sfx_step_freq`/`sfx_step_ctl` `SFX_STEP_LEN = 3` `$80` `$A0->$C0->$00` peak `3 < 8 < 10` started in `hero_tick_walk_anim` on entry into `hero_step_snd_tbl` (`1, 0, 0, 1, 0`) while grounded/supported, and CH1 jump `sfx_jump_freq`/`sfx_jump_ctl` `SFX_JUMP_LEN = 9` `$A0` `$60->$38->$00` peak `6` (`3 < 6 < 8 < 10`) started in `hero_launch_jump` (no free POKEY channel remains); `game_enter` calls `sfx_init` setting `AUDCTL=0`, `SKCTL=$03`, `AUDC1..4=0`, `game_leave` calls `sfx_stop` silencing CH1..4), run `hero_hurt_update` at `@check_energy` (visual-only red blink triggered by `status_energy_dec` when energy decreases: `hero_hurt_timer` `$33FD` = `HERO_HURT_TAIL_FRAMES=12`, `hero_hurt_phase` `$33FE` cycling `1..2*HERO_HURT_BLINK_FRAMES=8` writing `HERO_HURT_COLOR0=$34`/`HERO_HURT_COLOR1=$38` or restoring `HERO_COLOR0/1` to `PCOLR0/1`+`COLPM0/1` only on colour changes; cleared/restored in `hero_init` and `hero_pmg_disable`), check `hero_energy == 0` (leaving via shared `game_leave`), handle pending room transitions, then handle the temporary `CONSOL` debug exits (`START` → success, `SELECT` → failure, edge-detected via `game_consol_prev`).
- Status bar (`engine/status.asm`): 40-column ANTIC Mode 2 line (`STATUS_LINE_VRAM = $33C0`, `title_charset_2` at `$4800` embedding `fonts/font.fnt[0:82*8]` at `GAME_FONT_GLYPH_OFFSET = 46`, `CHACT = $02`) showing a 3-digit numeric energy readout (`STATUS_CH_ENERGY = 109` at col 0, `STATUS_CH_EMPTY = 46` space at col 1, `000..100` using `STATUS_CH_DIGIT0 = 62` at cols 2..4, `HERO_ENERGY_MAX = 100`), 4 fixed 2-char key slots at cols 16..23 (`STATUS_CH_KEY_BASE = 120..127`), and ammo counter (`STATUS_CH_AMMO = 110` at col 35, `000..999` at cols 37..39), followed by a 1-scanline `DL_BLANK1` gap above the 24-row ANTIC Mode 4 room in the 36-byte `room_dlist` (`DL_BLANK8, DL_BLANK8, DL_BLANK4, DL_MODE_2|DL_LMS|DL_DLI, DL_BLANK1, 24×DL_MODE_4, DL_JVB`; `PLAYFIELD_TOP_PMG_Y = 37`). Initialized once in `game_enter` (`status_init`, preserved across room switches); exposes `status_energy_dec`, `status_energy_add`, `status_ammo_set`, `status_ammo_add`, `status_ammo_dec` (decrements 16-bit `hero_ammo_lo/hi` by 1 saturated at `0`, redraws cols `37..39` via `status_draw_ammo`, returns `A = hero_ammo_lo | hero_ammo_hi`, `Z = 1` iff `0`, clobbers `A, X, Y, status_tmp, status_tmp2`), `status_draw_energy`, `status_draw_energy_digits`, `status_draw_ammo`, `status_draw_keys`.
- Pickables & COLPF3 hazards (`engine/pickups.asm`, `engine/room.asm`): global pickable copies (including `repeat-*` copies) are indexed in `room_draw` order (`room_pickup_start`, `room_pickup_count`, `pickup_x1/x2/y1/y2/kind/amount`); animated pickables are supported (all uncollected copies animate in lockstep via their dedicated charset slots while collected copies are erased from `SCREEN_VRAM` by `room_redraw_rect`). `pickup_collected_bits` in fixed RAM persists across room switches and resets only in `game_enter` (`pickups_reset`). Both `room_draw` and `room_build_maps` skip collected pickables. On pickup, `room_redraw_rect` (sharing `_room_render_core` with `room_draw`) composes the single taken copy's final cell rectangle in `rect_repair_buf`, updates `room_block_map`/`room_ladder_map` inside the rectangle only, and copies the finished rectangle into `SCREEN_VRAM` in one tight pass without touching `SDMCTL`/`DMACTL`/`NMIEN`/`DLISTL`/`zp_anim_active` or hero PMG. `pickup_check_touch` uses strict overlap for non-blockables and overlap-or-face-contact (no diagonal corners) for blockables, always `>=` PMG pixel overlap so COLPF3 pickables never deal hazard damage. The first frame after `game_enter` / an accepted room switch never counts hazards: `game_update` step 0 consumes `hazard_grace` and flushes all GTIA latches before `hazard_update` runs (safety net; `game_enter`/accepted transitions call `wait_frame` before `game_commit_display`, so DMA restarts at the VBLANK top and the first shown frame is complete and aligned; py65 harnesses must provide `wait_frame` — stub `rts` or the `tests/conftest.py` RTCLOK ticker).
- Hero is a state machine in `engine/hero.asm`: standing/walk (`hero_update_walk`), `hero_update_jump`, `hero_update_fall`, `hero_update_squat`, `hero_update_ladder`, `hero_update_shoot` (`HERO_STATE_SHOOTING = 5`, grounded `FIRE` gated on `hero_ammo_lo | hero_ammo_hi != 0` in `hero_update_state.@check_ammo_shoot`, calling `status_ammo_dec` at `hero_enter_shoot`; `0` ammo falls through to `@no_ladder_fire` as if `FIRE` were not pressed; ladder `FIRE` jump ignores ammo; `hero_update` precedes `pickups_update` so frame-N ammo pickup enables shooting on frame N+1). Jump cooldown: `hero_jump_cooldown` (`$3464`) is armed to `HERO_JUMP_COOLDOWN_FRAMES = 50` (1.0 s PAL, assembly-guarded `1..255` in `engine/hero.asm` — edit constant to retune) inside `hero_launch_jump`, decremented once per frame in `hero_update` after `hero_update_state` only while not airborne (`STANDING`, `SQUATTING`, `ON_LADDER`, `SHOOTING`; frozen in `JUMPING`/`FALLING`), cleared in `hero_init`/`hero_pmg_disable`, and preserved across room transitions; during cooldown `UP+L/R` walks normally, fresh `UP` (no ladder) stays idle with 0 PMG writes, and ladder `FIRE` is silently ignored and consumed without shooting. Vertical jump headroom: in `hero_update_state.@maybe_vjump` (after `hero_prev_up` and `hero_jump_cooldown`), `hero_check_vjump_headroom` checks the `HERO_VJUMP_HEADROOM_ROWS = HERO_JUMP_HEIGHT / 8` (`3`) rows strictly above the hero's head over `hero_footprint_cols` via `row_range_blocked` (allowing a `< 8`-scanline ceiling bump in `hero_update_jump`; rows above row 0 are clear/clamped as before; non-blockables/ladders never block); denied `UP` branches to `@cmd_idle` (no launch, sound, cooldown, buffering, or PMG writes). Zero-rise ceiling gate & safety net: diagonal `UP+L/R` (`@cmd_jump`) and ladder `FIRE` (`@supported` & `hero_update_ladder`) call `hero_check_jump_clearance_1` (denies launch iff `(zp_hero_y - PLAYFIELD_TOP_PMG_Y) & 7 == 0` and `head_row - 1` is blocked over `hero_footprint_cols`; unaligned mid-ladder & `head_row == 0` allowed; denied `UP+L/R` walks, denied ladder `FIRE` ignored/consumed without shooting), backed by `@zero_rise_chk` in `hero_update_jump` (zero-rise ceiling snap or `HERO_MIN_PMG_Y` while `hero_check_support` is true returns to `STANDING` instead of `FALLING`). Fall damage: `hero_fall_start_y` (`$3465`, preserved across horizontal room transitions) is recorded once in `hero_update_fall` when `zp_hero_fall_idx == 0` before vertical movement; on landing (blockable or ladder rung), `distance = landed zp_hero_y - hero_fall_start_y`, `excess = max(0, distance - HERO_FALL_SAFE_SCANLINES)` (`32` = 4 cells, guarded `> HERO_JUMP_HEIGHT (27)` and `<= 255`), `damage = min(255, (excess >> 3) * HERO_FALL_DMG_PER_CELL)` (`5`, guarded `1..255`), calling `status_energy_dec` once iff `damage > 0` (retune constants in `engine/hero.asm`). Transitions use `hero_enter_*` procs. Collision uses per-room block and ladder bitmaps (`engine/room.asm`: `cell_blocked`, `row_range_blocked`, `col_range_blocked`, `cell_ladder`, `row_range_ladder`, `row_range_support`).
- Modules communicate through shared variables/flags (zero page or fixed RAM); the consumer handles and clears the request in its own phase (e.g. `zp_anim_pending` / `zp_anim_active` for object animations).
- Deferred VBI (`game_vbi_deferred` in `engine/dli.asm`, installed in `game_enter` via `VVBLKD`): runs `anim_tick` only when `zp_anim_active` is set, resets `zp_dli_idx`, exits via `XITVBV`. DLI (`room_dli_handler`): always enabled in `STATE_GAME` (`NMIEN = $C0`, `room_dli_count = 1..24`); DLI #0 fires on scanline 7 of the ANTIC 2 status line to restore room row 0's `CHBASE` and colors (OS shadows hold status-line style for VBI top-of-frame reload), followed by any mid-room style transitions.
- Keep hero movement/collision logic tied to the data model of `rooms.yaml` objects (blockable flag, tags, per-instance pickable `amount` via `room_get_pickable_amount` in `engine/room.asm`); see `docs/rooms-data-format.md`.

---

## 7. PYTHON & TESTING
- Type hints everywhere; dataclasses or Pydantic v2 for parsing. Keep `requirements.txt` minimal.
- Run tests with `make tests` or `python -m pytest -v` (use the `.venv` interpreter).
- py65 pattern: assemble a harness with MADS, load the binary into `py65.devices.mpu6502.MPU` memory, set inputs, run until `BRK`, assert against the Python model.
- Test design rules: `.agents/rules/05-tests.md` (no hardcoded asset counts).

---

## 8. EMULATOR VERIFICATION
- Use AltirraSDL/AltirraBridge to verify `funky_koval.xex` — rules and pitfalls in `.agents/rules/06-altirra-sdl-rules.md`, usage in the `altirra-bridge` skill.

---

## 9. AVAILABLE AGENT SKILLS
Under `.agents/skills/`:

| Skill | Path | Use for |
| --- | --- | --- |
| `atari8bit` | `.agents/skills/atari8bit/SKILL.md` | Atari hardware/OS reference (router to topic files) |
| `mads` | `.agents/skills/mads/SKILL.md` | MADS syntax, directives, macros |
| `py65` | `.agents/skills/py65/SKILL.md` | py65 test harnesses |
| `altirra-bridge` | `.agents/skills/altirra-bridge/SKILL.md` | Driving AltirraSDL from Python |
| `atari-image-converter` | `.agents/skills/atari-image-converter/SKILL.md` | Image → ANTIC graphics converter |
| `atari-music-composer` | `.agents/skills/atari-music-composer/SKILL.md` | POKEY music DSL and tooling |
