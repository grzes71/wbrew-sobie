# Option C — VBLANK-Synchronized Display Commit for Room Transitions

> **Status:** PROPOSED — not yet implemented.
> **Type:** Engine fix (root cause), follow-up to *Option A — Post-Switch Hazard Grace* (implemented, see [`HISTORY.md`](../HISTORY.md)).
> **Audience:** the agent who will implement this task.
> **Estimated effort:** ~10 lines of 6502 asm, test-harness stubs in 3 files, docs sync. Risk: LOW.

## 1. TL;DR

Room transitions (and `game_enter`) blank the display mid-frame, rebuild the room (~77,239 cycles ≈ 2.18 PAL frames), and re-enable DMA **mid-display**. For the remainder of that frame ANTIC replays the Display List from its top, so the room renders **vertically misaligned** (shifted down by up to ~5 character rows) for one partial frame. This produces two artefacts:

1. **Phantom GTIA collision latches** — the misaligned room content sweeps through the hero PMG sprite and latches `P0PF`/`P1PF` bit 3 (`PF_COL_PF3`) for collisions that never existed visually. *Already neutralised by Option A (`hazard_grace`)*.
2. **A visible ~40 ms "ghost" frame** — the room appears shifted down for one frame before snapping into place. *Still present after Option A; this is what Option C removes.*

**Option C:** before `game_commit_display`, wait for the next VBLANK (`wait_frame`), then enable DMA. The first displayed frame after any switch is complete and correctly aligned — no partial frames, ever.

## 2. Background — measured evidence (AltirraBridge, PAL)

Instrumented runs of `funky_koval.xex` (breakpoint on `GAME_UPDATE`, watchpoints on `$D400`/`hero_energy`, per-frame sampling) established:

| Observation | Value |
| --- | --- |
| Blank start (`game_begin_display_blank` `sta DMACTL`, A=0, post-PC `$8E2D`) | VCOUNT `4`/`13`/`26`/`49` → scanline **8–98** |
| Commit (`game_commit_display` `sta DMACTL`, A=`$3A`, post-PC `$8E63`) | VCOUNT `24` → scanline **48** (animated target rooms), VCOUNT `101`/`123` → scanline **202–246** (static targets) |
| Rebuild cost (probe→blank→`room_draw`→setup→anim→`hero_pmg_draw`) | **77,239 cycles ≈ 2.18 PAL frames** (`35,468` cyc/frame) |
| Phantom latch at first post-entry tick | `p0pf = p1pf = $0A` (`PF_COL_PF3` + `PF_COL_PF1`) in 8/12 K2→K4 crossings |
| Damage before Option A (`HAZARD_TICK_FRAMES=1`, `HAZARD_DAMAGE=2`) | `100 → 98` on the first post-entry frame |

The misalignment magnitude is `(commit_scanline − 8)` scanlines: with a commit at scanline ~48, the room's row content renders ~40 lines (~5 rows) below its true position while the hero PMG keeps its true scanline window — hence the overlap sweep.

The commit lands early (scanline ~48) whenever the pre-blank work runs longer (animated rooms add VBI `anim_tick` overhead inside the same frame), and late (~202–246) for static rooms — which is why the artefact is intermittent in practice.

## 3. What Option A already fixed — and what remains

Option A (`hazard_grace`, `$33F6`) makes the **first `game_update` after a switch flush all GTIA latches exactly once** before `hazard_update` runs. Verified E2E: the phantom latch still occurs (`p0pf = $0A` at the entry tick) but deals 0 damage.

Remaining issues Option A does **not** address (and never claimed to):

- the misaligned partial frame is still **visible** (~40 ms ghost),
- phantom latches still **occur** (harmless today, but any future latch consumer — enemies, projectiles, doors — would have to re-derive this defensive pattern),
- DLI/status-bar color restore happens only after the first full frame, so the partial frame may also show wrong row colors.

Option C removes the partial frame itself; Option A's grace then becomes a cheap **defense-in-depth** fallback (keep it).

## 4. Goal & non-goals

**Goal:** after every accepted room transition and `game_enter`, DMA is re-enabled only at the top of VBLANK, so the first displayed frame is always the full, correctly aligned room (hero included). Zero partial frames, zero phantom latches, zero visual ghosts.

**Non-goals:**

- no change to transition *logic* (probing, acceptance/refusal, hero placement, support checks),
- no change to `hazard_grace` semantics (Option A stays as-is, re-purposed as safety net),
- no change to `room_redraw_rect` / pickup repair (those never blank the display),
- no change to `game_leave` / Game Over screens (no VRAM rebuild there),
- no multi-frame state-machine rework (see §10 "Alternatives considered").

## 5. Proposed change

### 5.1. Reuse the existing `wait_frame`

[`main.asm`](../main.asm) already provides exactly the needed primitive (RTCLOK poll; `RTCLOK` = `$0012`, `zp_last_rtclok` in [`zeropage.asm`](../zeropage.asm)):

```asm
.proc wait_frame            ; $200D — returns at the next VBLANK boundary
    lda RTCLOK+2
@wait_tick
    cmp RTCLOK+2
    beq @wait_tick
    lda RTCLOK+2
    sta zp_last_rtclok
    rts
.endp
```

During the blank, `NMIEN = $40` keeps VBI (and therefore `RTCLOK`) alive, so the poll works mid-transition. Because `main.asm` includes `scenes/game.asm` *after* defining `wait_frame`, the call resolves without new includes.

### 5.2. `scenes/game.asm` — accepted room transition (`@commit_draw`, currently ~line 279)

Insert one call between the grace arm and the commit:

```asm
@commit_draw
    lda #1
    sta zp_hero_dirty
    jsr hero_pmg_draw
    lda #0
    sta hazard_timer            ; Clear hazard cadence & stale GTIA collision latches on room entry
    sta HITCLR
    lda #1
    sta hazard_grace
    jsr wait_frame              ; NEW: hold the blank until the next VBLANK top,
                                ;      so the commit below never produces a partial frame
    jsr game_commit_display
```

### 5.3. `scenes/game.asm` — `game_enter` (step 4/5, currently ~line 112)

Same treatment before the tail call (game_enter also commits mid-frame — same partial-frame exposure on a fresh game start):

```asm
    lda #0
    sta HITCLR
    lda #1
    sta hazard_grace
    jsr wait_frame              ; NEW
    jmp game_commit_display
```

### 5.4. Resulting timing

The commit's `sta DMACTL` executes a few hundred cycles into VBLANK; ANTIC starts the new Display List at scanline 8 with the LMS already installed — a perfectly aligned first frame, every time. The blank window grows from ~2.18 to **2.2–3.2 PAL frames (~44–64 ms)** (one extra `wait_frame`, worst case +1 frame). This remains a single clean black flash — the same UX class as today.

**Do NOT** add a second `HITCLR` after the wait: while DMA is off, GTIA accumulates no collisions, so latches stay clean through the commit (the armed `hazard_grace` remains as a belt-and-braces fallback).

## 6. Test plan (py65 harnesses)

The py65 suites execute `game_enter` / `game_update` / `game_try_room_transition` directly, and `RTCLOK` does not tick in the emulator — an inline poll would spin forever. Therefore **every synthetic harness that assembles `scenes/game.asm` must define a stub `wait_frame`**. Find them with:

```
grep -l "icl.*scenes/game.asm" tests/*.py
```

Currently: `tests/test_pickups_and_hazards.py`, `tests/test_room_transitions.py`, `tests/test_status.py` (verify at implementation time).

1. **Stub:** add to each harness's stub area (next to `main_stub rts`):

   ```asm
   wait_frame rts
   ```

   This deliberately skips the timing aspect in py65; the synced-vs-unsynced difference is a wall-clock property verified E2E instead.
2. **Cycle budget (`tests/test_room_transitions.py`, `switch_cyc < 90_000`):** unchanged — with the stubbed `rts`, the measured cost stays ~77.2k cycles. Update the nearby comment to state that the measured span deliberately excludes the real-hardware VBLANK wait (+≤1 frame).
3. **New contract test (recommended):** replace the stub in one harness with a counting variant so the sync call itself is asserted:

   ```asm
   sync_stub_count  .byte 0
   wait_frame  inc sync_stub_count
               rts
   ```

   Assert: `sync_stub_count == 1` after an accepted transition, `== 0` after a refused one, `== 1` after `game_enter`. Place it in `tests/test_room_transitions.py` next to the refused/accepted probe tests.
4. Existing grace tests (`hazard_grace` armed/consumed) must pass unchanged — Option C does not touch them.

## 7. E2E verification plan (AltirraBridge, PAL)

Per project rules (`.agents/rules/06-altirra-sdl-rules.md`), verify the built `funky_koval.xex` in `AltirraSDL --bridge` after implementation. Reuse the proven harness pattern (used for the Option A investigation): breakpoint at `GAME_UPDATE`, watchpoint on `$D400` (`sta DMACTL` writes), per-frame sampling of `hero_energy`, `hazard_grace`, `cur_room_id`, `P0PF`/`P1PF`, and `VCOUNT` at each halt.

Drive the hero left through both transition pairs (K1→K2, K2→K4) on all three floor heights (`y ∈ {61, 125, 189}`) and multiple idle phases, exactly as the Option A repro did.

**Expected after Option C:**

| Metric | Before (mid-frame commit) | After (VBLANK commit) |
| --- | --- | --- |
| Commit `sta DMACTL` (post-PC `$8E63`, A=`$3A`) lands at | VCOUNT `24` / `101` / `123` (scanline 48–246) | **VCOUNT ≥ ~124** (inside VBLANK) |
| `P0PF`/`P1PF` bit 3 at first post-entry tick | `$0A` in 8/12 crossings | **always `0`** |
| `hero_energy` across crossings | 100 (grace absorbs it) | 100 (structurally clean) |
| First shown frame | shifted ~5 rows for 1 frame | fully aligned |

Also grab screenshots at the first post-entry tick (Altirra `screenshot()` at the breakpoint) to eyeball the aligned room.

## 8. Docs sync checklist (required with the code change)

- [`scenes/game.asm`](../scenes/game.asm) — comment both new `jsr wait_frame` call sites (why the wait exists).
- [`.agents/AGENTS.md`](../.agents/AGENTS.md) §6 ENGINE NOTES — `game_update`/commit description: commit is VBLANK-synchronized; `hazard_grace` re-described as a safety net rather than the primary guard.
- [`docs/rooms-data-format.md`](rooms-data-format.md) §State Flow (items 3–4) — update `game_enter`/transition commit description; optionally note the old partial-frame behaviour in "Known Limitations" only if it remains relevant elsewhere (it should not).
- [`MECHANIKA.md`](../MECHANIKA.md) §6 — reword the grace bullet to *defense-in-depth*.
- [`HISTORY.md`](../HISTORY.md) — prepend the implementation entry (format per the file's header instructions), including measured commit scanlines before/after.

## 9. Acceptance criteria

1. `make all` passes (pytest green, `scripts/check_memory.py` OK; new code ≈ +6 bytes, no RAM map change).
2. py65 contract test: `wait_frame` stub called exactly once per accepted transition and per `game_enter`, zero per refused transition.
3. E2E: commit `sta DMACTL` observed only inside VBLANK; `P0PF`/`P1PF` bit 3 never latched at entry; energy stable; aligned first frame on screenshots.
4. All docs from §8 updated; `HISTORY.md` entry prepended.

## 10. Alternatives considered (rejected)

**C2 — Split the switch across frames (mini state machine).** Probe+blank+rebuild in frame N, commit at the top of frame N+1 via a pending flag consumed by `game_update`. Eliminates the busy-wait but is far more invasive: the transition becomes asynchronous (hero control frozen mid-update, input handling across the split, `zp_next_state`-like phase bookkeeping, new reentrancy questions for `game_enter`). Rejected for complexity disproportionate to a 1-line wait.

**C3 — Commit mid-frame but keep Players invisible until VBLANK (`GRACTL = 0` dance).** Prevents the phantom *player* latches, but leaves the visible misalignment untouched and reintroduces the Option-B pop-in. Rejected: fixes neither root cause nor visuals.

**Bounded RTCLOK wait instead of `wait_frame`.** Any deadline reintroduces a partial frame exactly at the timeout edge — nondeterministic by design. Rejected.

## 11. Risks & edge cases

| Risk | Mitigation |
| --- | --- |
| Blank window grows to ~3.2 PAL frames (~64 ms) worst case | Acceptable single black flash; measured and documented in HISTORY |
| Harness `wait_frame` stub forgotten in a new test file → infinite loop in py65 | §6 grep checklist + contract test; assembly-time nothing prevents it, so document loudly in `.agents/AGENTS.md` test notes |
| OS VBI re-asserts `SDMCTL → DMACTL` every VBLANK (`$E803`) during the extended blank | Harmless: `SDMCTL` is `0` throughout the blank; commit writes both registers `$3A` together |
| VBI `anim_tick` fires mid-rebuild once `room_anim_init` re-arms `zp_anim_active` | Harmless: charset/VRAM writes only, invisible while DMA is off; unchanged from today |
| Double-wait pathology in the main loop | None: after the transition returns, the outer `wait_frame` sees `RTCLOK` already advanced and returns immediately |
| `zp_last_rtclok` shared usage | Benign: it only records the last tick for main-loop diagnostics |

## 12. Appendix — key anchors & constants

- Code: `scenes/game.asm` — `game_begin_display_blank` (post-PC `$8E2D`), `game_commit_display` (post-PC `$8E63`), `game_enter` step 4/5, `game_try_room_transition.@commit_draw`; `main.asm` — `wait_frame` (`$200D`), `hazard_grace` (`$33F6`).
- Timing: PAL frame = 312 lines × 114 cyc ≈ **35,468 cycles**; VBLANK begins at scanline 248 (VCOUNT 124); measured full switch ≈ 77,239 cyc (2.18 f) + worst-case +1 f for the sync.
- Evidence source: AltirraBridge runs from 2026-11-29 (Option A investigation) — methodology and numbers in [`HISTORY.md`](../HISTORY.md) entries "Persistent Pickables and COLPF3 Hazard Damage" and "Post-Switch Hazard Grace".

