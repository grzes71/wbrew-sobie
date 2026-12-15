; ==============================================================================
; ENGINE/PICKUPS.ASM — Pickable Objects Collection & COLPF3 Hazard Damage
; Target: MOS 6502 (official opcodes only), fixed RAM bitmap (pickup_collected_bits)
; ==============================================================================

; --- Tunable COLPF3 Hazard Constants ---
; HAZARD_DAMAGE energy points are lost every HAZARD_TICK_FRAMES of CONTINUOUS
; COLPF3 contact (currently 2 pts per PAL frame, i.e. 100 pts/s -> 1.0 s from
; 100 to 0). NOTE: the first game_update after game_enter or an accepted room
; transition never counts: game_update consumes hazard_grace there and flushes
; all GTIA latches (see scenes/game.asm step 0) because the mid-frame commit
; renders one vertically misaligned partial frame that can latch phantom
; COLPF3 collisions against the hero sprite that are not real on-screen contact.
HAZARD_DAMAGE           = 2         ; Energy lost per hazard tick (1..HERO_ENERGY_MAX)
HAZARD_TICK_FRAMES      = 1         ; Continuous COLPF3 collision frames per damage tick
HAZARD_ENEMY_DAMAGE     = 5         ; Energy lost per enemy-contact tick (1..HERO_ENERGY_MAX)
HAZARD_ENEMY_TICK_FRAMES = 1        ; Continuous hero-enemy collision frames per damage tick
HAZARD_ENEMY_COL_MASK   = (PL_COL_P2 | PL_COL_P3) ; Bits 2..3 ($0C) of P0PL/P1PL: hero (P0/P1) vs enemies (P2/P3)

; --- Assembly-Time Safety & Generous-Overlap Invariants ---
    .if (HAZARD_DAMAGE < 1) || (HAZARD_DAMAGE > HERO_ENERGY_MAX)
        .error 'HAZARD_DAMAGE must be in 1..HERO_ENERGY_MAX'
    .endif
    .if (HAZARD_TICK_FRAMES < 1) || (HAZARD_TICK_FRAMES > 255)
        .error 'HAZARD_TICK_FRAMES must be in 1..255'
    .endif
    .if (HAZARD_ENEMY_DAMAGE < 1) || (HAZARD_ENEMY_DAMAGE > HERO_ENERGY_MAX)
        .error 'HAZARD_ENEMY_DAMAGE must be in 1..HERO_ENERGY_MAX'
    .endif
    .if (HAZARD_ENEMY_TICK_FRAMES < 1) || (HAZARD_ENEMY_TICK_FRAMES > 255)
        .error 'HAZARD_ENEMY_TICK_FRAMES must be in 1..255'
    .endif
    ; Guarantee pickup box covers >= hero PMG sprite width so COLPF3 pixel collision
    ; with any pickable is always caught by the pickup test before hazard_update runs.
    .if HERO_COLLISION_WIDTH_CC < HERO_SPRITE_WIDTH_CC
        .error 'HERO_COLLISION_WIDTH_CC must be >= HERO_SPRITE_WIDTH_CC for pickup/COLPF3 priority'
    .endif
    .if PLAYFIELD_WIDTH_CC > 255
        .error 'PLAYFIELD_WIDTH_CC must fit in 8-bit unsigned coordinates'
    .endif
    .if (PLAYFIELD_BOTTOM_PMG_Y - HERO_TOP_TO_PF_BOTTOM) > 255
        .error 'Hero box bottom PF scanline must fit in 8-bit unsigned coordinates'
    .endif

    .ifndef hero_keys
hero_keys               = $3466     ; Fallback for standalone test harnesses
    .endif
    .ifndef opened_doors
opened_doors            = $3467     ; Fallback for standalone test harnesses
    .endif

; ------------------------------------------------------------------------------
; pickups_reset — Clears persistent collected-pickables bitmap, global key/door
;                 bitmasks, and hazard timers.
; Called ONLY on new game start (game_enter), NEVER on room transitions.
; Clobbers: A, X
; ------------------------------------------------------------------------------
.proc pickups_reset
    lda #0                          ; 2  (2)
    sta hazard_timer                ; 4  (6)
    sta hazard_enemy_timer          ; 4  (10)
    sta pickup_took_flag            ; 4  (14)
    sta hero_keys                   ; 4  (18) Reset collected keys bitmask (new game)
    sta opened_doors                ; 4  (22) Reset opened doors bitmask (new game)
    ldx #(PICKUP_BITMAP_CAP - 1)    ; 2  (24)
@clr_loop
    sta pickup_collected_bits,x     ; 5  (17)
    dex                             ; 2  (19)
    bpl @clr_loop                   ; 2/3(22)
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; pickup_compute_hero_box — Computes hero playfield bounding box [hx1,hx2) x [hy1,hy2)
; Inputs:
;   zp_hero_x (0..152 cc), zp_hero_y (PMG scanline)
; Outputs:
;   C = 1 if hero box overlaps playfield rows 0..23; sets pickup_hx1/hx2/hy1/hy2
;   C = 0 if hero lies entirely above row 0 or at/below row 23 bottom
; Clobbers: A
; ------------------------------------------------------------------------------
.proc pickup_compute_hero_box
    lda zp_hero_y                   ; 3  (3)
    cmp #PLAYFIELD_BOTTOM_PMG_Y     ; 2  (5)  >= 229 -> completely below playfield
    bcs @outside                    ; 2/3(7/8)
    sec                             ; 2  (9)  Explicit SEC before SBC
    sbc #HERO_TOP_TO_PF_BOTTOM      ; 2  (11) A = hy2 = zp_hero_y - 13 (exclusive)
    bcc @outside                    ; 2/3(13) Underflow -> above playfield
    beq @outside                    ; 2/3(15) hy2 == 0 -> above row 0
    sta pickup_hy2                  ; 4  (19)

    lda zp_hero_y                   ; 3  (22)
    sec                             ; 2  (24) Explicit SEC before SBC
    sbc #PLAYFIELD_TOP_PMG_Y        ; 2  (26) A = hy1 = zp_hero_y - 37
    bcs @hy1_ok                     ; 2/3(29)
    lda #0                          ; 2  (30) Clamp head above row 0 to 0
@hy1_ok
    sta pickup_hy1                  ; 4  (34)

    lda zp_hero_x                   ; 3  (37)
    sta pickup_hx1                  ; 4  (41)
    clc                             ; 2  (43) Explicit CLC before ADC
    adc #HERO_COLLISION_WIDTH_CC    ; 2  (45) A = hx2 = zp_hero_x + 8 (exclusive)
    sta pickup_hx2                  ; 4  (49)
    sec                             ; 2  (51) C = 1 (valid hero box)
    rts                             ; 6  (57)
@outside
    clc                             ; 2
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; pickup_check_touch — Tests hero box (pickup_hx1..hy2) against pickable X
; Rules:
;   - Non-blockable (PICKUP_KIND_BLOCKABLE == 0): strict half-open rectangle overlap
;     (hx1 < px2 && px1 < hx2 && hy1 < py2 && py1 < hy2). Edge adjacency is FALSE.
;   - Blockable (PICKUP_KIND_BLOCKABLE != 0): strict overlap OR face contact
;     (X_closed && Y_closed && (X_strict || Y_strict)), so hero stopped flush
;     against a solid pickable by room_block_map still picks it up while
;     diagonal-corner-only touch remains FALSE.
; Inputs:
;   X = global pickable index (0..PICKUP_COUNT-1)
;   pickup_hx1, pickup_hx2, pickup_hy1, pickup_hy2 populated by pickup_compute_hero_box
; Output:
;   C = 1 if touched, C = 0 otherwise
; Preserves: X | Clobbers: A
; ------------------------------------------------------------------------------
.proc pickup_check_touch
    lda pickup_kind,x               ; 4  (4)
    and #PICKUP_KIND_BLOCKABLE      ; 2  (6)
    bne @blockable                  ; 2/3(8/9)

    ; --- Non-blockable: strict overlap (36 cyc worst-case hit) ---
    lda pickup_hx1                  ; 4  (12)
    cmp pickup_x2,x                 ; 4  (16) hx1 >= px2 -> miss
    bcs @miss                       ; 2/3(18)
    lda pickup_x1,x                 ; 4  (22)
    cmp pickup_hx2                  ; 4  (26) px1 >= hx2 -> miss
    bcs @miss                       ; 2/3(28)
    lda pickup_hy1                  ; 4  (32)
    cmp pickup_y2,x                 ; 4  (36) hy1 >= py2 -> miss
    bcs @miss                       ; 2/3(38)
    lda pickup_y1,x                 ; 4  (42)
    cmp pickup_hy2                  ; 4  (46) py1 >= hy2 -> miss
    bcs @miss                       ; 2/3(48)
@hit
    sec                             ; 2  (50) C = 1 (touched)
    rts                             ; 6  (56)

@blockable
    ; --- Blockable: closed bounds first (px2>=hx1, hx2>=px1, py2>=hy1, hy2>=py1) ---
    lda pickup_x2,x                 ; 4  (13)
    cmp pickup_hx1                  ; 4  (17) px2 < hx1 -> miss
    bcc @miss                       ; 2/3(19)
    lda pickup_hx2                  ; 4  (23)
    cmp pickup_x1,x                 ; 4  (27) hx2 < px1 -> miss
    bcc @miss                       ; 2/3(29)
    lda pickup_y2,x                 ; 4  (33)
    cmp pickup_hy1                  ; 4  (37) py2 < hy1 -> miss
    bcc @miss                       ; 2/3(39)
    lda pickup_hy2                  ; 4  (43)
    cmp pickup_y1,x                 ; 4  (47) hy2 < py1 -> miss
    bcc @miss                       ; 2/3(49)

    ; Reject diagonal-corner-only contact: require X_strict OR Y_strict
    lda pickup_hx1                  ; 4  (53)
    cmp pickup_x2,x                 ; 4  (57)
    bcs @chk_y_strict               ; 2/3(59) hx1 == px2 -> need strict Y
    lda pickup_x1,x                 ; 4  (63)
    cmp pickup_hx2                  ; 4  (67)
    bcc @hit                        ; 2/3(70) X_strict && Y_closed -> touched!
@chk_y_strict
    lda pickup_hy1                  ; 4  (64)
    cmp pickup_y2,x                 ; 4  (68)
    bcs @miss                       ; 2/3(70) hy1 == py2 -> corner only -> miss
    lda pickup_y1,x                 ; 4  (74)
    cmp pickup_hy2                  ; 4  (78)
    bcc @hit                        ; 2/3(81) Y_strict && X_closed -> touched!
@miss
    clc                             ; 2
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; pickup_repair_rect — Derives cell rectangle (col, row, w, h) for global
;                      pickable X and repairs it in place via room_redraw_rect
; Input:
;   X = global pickable index (0..PICKUP_COUNT-1), cur_room_id = active room
; Clobbers: A, X, Y, zp_room_* ($B0..$CE), rect_*
; Preserves: pickup_hx1..pickup_tmp
; ------------------------------------------------------------------------------
.proc pickup_repair_rect
    lda pickup_x1,x                 ; 4  (4)
    lsr                             ; 2  (6)
    lsr                             ; 2  (8)  col = x1 / 4
    sta rect_x                      ; 4  (12)
    lda pickup_x2,x                 ; 4  (16)
    lsr                             ; 2  (18)
    lsr                             ; 2  (20) col_end = x2 / 4
    sec                             ; 2  (22) Explicit SEC before SBC
    sbc rect_x                      ; 4  (26) w = col_end - col
    sta rect_w                      ; 4  (30)

    lda pickup_y1,x                 ; 4  (34)
    lsr                             ; 2  (36)
    lsr                             ; 2  (38)
    lsr                             ; 2  (40) row = y1 / 8
    sta rect_y                      ; 4  (44)
    lda pickup_y2,x                 ; 4  (48)
    lsr                             ; 2  (50)
    lsr                             ; 2  (52)
    lsr                             ; 2  (54) row_end = y2 / 8
    sec                             ; 2  (56) Explicit SEC before SBC
    sbc rect_y                      ; 4  (60) h = row_end - row
    sta rect_h                      ; 4  (64)

    ldx cur_room_id                 ; 4  (68)
    jmp room_redraw_rect            ; 3+ (71) Tail call: local flicker-free repair
.endp

; ------------------------------------------------------------------------------
; pickups_update — Checks all uncollected pickables in cur_room_id against hero
; Marks touched pickables permanently collected, applies energy/ammo rewards,
; and repairs each collected copy's cell rectangle in place (zero display blank).
; Caller (game_update) resets hazard_timer and writes HITCLR when pickup_took_flag != 0.
; Outputs:
;   pickup_took_flag = 1 if >= 1 item collected this frame, else 0
;   A = pickup_took_flag (Z = 0 iff any collected)
; Clobbers: A, X, Y, pickup_*, status_tmp, status_tmp2, zp_room_*, rect_*
; ------------------------------------------------------------------------------
.proc pickups_update
    lda #0                          ; 2  (2)
    sta pickup_took_flag            ; 4  (6)
    .if PICKUP_COUNT == 0
    rts                             ; 6  (12) Fast exit when project has 0 pickables
    .else
    ldx cur_room_id                 ; 4  (10)
    beq @done                       ; 2/3(12)
    lda room_pickup_count,x         ; 4  (16)
    beq @done                       ; 2/3(18) No pickables in this room -> fast exit

    clc                             ; 2  (20) Explicit CLC before ADC
    adc room_pickup_start,x         ; 4  (24) A = start + count (<= 255)
    sta pickup_end_idx              ; 4  (28)
    lda room_pickup_start,x         ; 4  (32)
    tax                             ; 2  (34) X = current global pickable index

    jsr pickup_compute_hero_box     ; 6+      Compute hero box once for whole room loop
    bcc @done                       ; 2/3

@loop
    jsr pickup_is_collected         ; 6+      Preserves X; C=1 if already collected
    bcs @next                       ; 2/3
    jsr pickup_check_touch          ; 6+      Preserves X; C=1 if hero touches pickable X
    bcc @next                       ; 2/3

    ; Collected! Mark bit persistently and apply tag effects (energy and/or ammo)
    jsr pickup_mark_collected       ; 6+      Preserves X
    lda #1                          ; 2
    sta pickup_took_flag            ; 4
    stx pickup_tmp                  ; 4       Save global pickable index across status/repair calls

    lda pickup_kind,x               ; 4
    and #PICKUP_KIND_ENERGY         ; 2
    beq @chk_ammo                   ; 2/3
    lda pickup_amount,x             ; 4
    beq @chk_ammo                   ; 2/3     Amount 0 -> no energy change
    jsr status_energy_add           ; 6+      Clamps to HERO_ENERGY_MAX & redraws digits

@chk_ammo
    ldx pickup_tmp                  ; 4       Restore X
    lda pickup_kind,x               ; 4
    and #PICKUP_KIND_AMMO           ; 2
    beq @chk_key                    ; 2/3
    lda pickup_amount,x             ; 4
    beq @chk_key                    ; 2/3     Amount 0 -> no ammo change
    jsr status_ammo_add             ; 6+      Clamps to HERO_AMMO_MAX (999) & redraws digits

@chk_key
    .ifdef PICKUP_KIND_KEY_MASK
    ldx pickup_tmp                  ; 4       Restore X
    lda pickup_kind,x               ; 4
    and #PICKUP_KIND_KEY_MASK       ; 2       Upper nibble ($F0): bits 4..7 = keys 1..4
    beq @after_apply                ; 2/3
    lsr                             ; 2       Shift bits 4..7 -> bits 0..3 ($01/$02/$04/$08)
    lsr                             ; 2
    lsr                             ; 2
    lsr                             ; 2
    pha                             ; 3       Save key_mask for same-room door visual refresh
    ora hero_keys                   ; 4       Set bit in global key inventory (never cleared on room switch)
    sta hero_keys                   ; 4
    jsr status_draw_keys            ; 6+      Immediately update central key HUD slots
    pla                             ; 4       Restore key_mask ($01/$02/$04/$08)
    .ifdef TELEPORT_RAM_START
    jsr teleport_refresh_room_doors ; 6+      Immediately switch any matching door in cur_room_id to alternative
    .endif
    .endif

@after_apply
    ldx pickup_tmp                  ; 4       Restore global pickable index
    jsr pickup_repair_rect          ; 6+      Repair single collected copy in place (no DMA blank)
    ldx pickup_tmp                  ; 4       Restore X for next pickable in room

@next
    inx                             ; 2
    cpx pickup_end_idx              ; 4
    bne @loop                       ; 2/3

@done
    lda pickup_took_flag            ; 4       Return flag in A (Z=0 iff collected)
    rts                             ; 6
    .endif
.endp

; ------------------------------------------------------------------------------
; hazard_update — Unified GTIA collision check & single HITCLR per frame
; Reads ALL needed GTIA collision registers (P0PF|P1PF for COLPF3 hazards,
; P0PL|P1PL for P2/P3 enemy contact) at one defined point per frame, then
; issues HITCLR once so the two mechanisms never clear each other's flags.
;
; Chosen point & timing:
;   Called from game_update right after pickups_update. main_loop calls
;   wait_frame before state_machine_step -> game_update, so this runs at the
;   start of VBLANK after the entire previous frame (including all 24 Mode 4
;   rows and all DLI-driven enemy bands) has finished scanning out. Issuing
;   HITCLR once here clears all latches cleanly before the next active frame,
;   while game_enter / room transitions + hazard_grace (game_update step 0)
;   ensure no stale flags from before the room was drawn can reach here.
;
; Semantics:
;   - When pickup_took_flag != 0, COLPF3 hazard is skipped and hazard_timer is
;     reset (pickup priority over COLPF3), while enemy contact still applies.
;   - If both COLPF3 hazard and enemy contact trigger on the same frame, both
;     apply additively through status_energy_dec (clamped at 0).
; Clobbers: A, X, Y, status_tmp, pickup_tmp
; ------------------------------------------------------------------------------
.proc hazard_update
    .ifdef BULLET_RAM_START
    lda M0PL                        ; 4       Read GTIA Missile 0 -> Player collisions
    and #BULLET_ENEMY_COL_MASK      ; 2       Mask P2/P3 bits only ($0C), ignore hero P0/P1
    sta bul_m0pl_latch              ; 4       Save for bullets_update software resolution
    lda M1PL                        ; 4       Read GTIA Missile 1 -> Player collisions
    and #BULLET_ENEMY_COL_MASK      ; 2       Mask P2/P3 bits only ($0C), ignore hero P0/P1
    sta bul_m1pl_latch              ; 4       Save for bullets_update software resolution
    .endif
    lda P0PF                        ; 4  (4)  Read GTIA Player 0 -> Playfield collisions
    ora P1PF                        ; 4  (8)  Merge GTIA Player 1 -> Playfield collisions
    tay                             ; 2  (10) Y = latched P0PF | P1PF
    lda P0PL                        ; 4  (14) Read GTIA Player 0 -> Player collisions
    ora P1PL                        ; 4  (18) Merge GTIA Player 1 -> Player collisions
    ldx #0                          ; 2  (20)
    stx HITCLR                      ; 4  (24) Clear ALL GTIA collision latches once for next frame

    and #HAZARD_ENEMY_COL_MASK      ; 2  (26) Bits 2..3 ($0C) = P2/P3 pixel overlap
    sta pickup_tmp                  ; 4  (30) Preserve across status_energy_dec (clobbers status_tmp)

    ; --- 1. COLPF3 Playfield Hazard (skipped on pickup frames) ---
    lda pickup_took_flag            ; 4  (34) Pickup has priority over COLPF3
    bne @no_hazard                  ; 2/3(36)
    tya                             ; 2  (38)
    and #PF_COL_PF3                 ; 2  (40) Bit 3 ($08) = COLPF3 pixel overlap
    beq @no_hazard                  ; 2/3(42) No COLPF3 collision -> reset cadence counter

    inc hazard_timer                ; 6  (48) Accumulate continuous hazard contact frames
    lda hazard_timer                ; 4  (52)
    cmp #HAZARD_TICK_FRAMES         ; 2  (54) Reached cadence threshold?
    bcc @chk_enemy                  ; 2/3(56) Not yet -> wait for next tick
    lda #0                          ; 2  (58)
    sta hazard_timer                ; 4  (62) Reset cadence counter for next interval
    lda #HAZARD_DAMAGE              ; 2  (64)
    jsr status_energy_dec           ; 6+      Subtract energy & redraw digits (preserves pickup_tmp)
    jmp @chk_enemy                  ; 3

@no_hazard
    lda #0                          ; 2
    sta hazard_timer                ; 4

@chk_enemy
    ; --- 2. Hero-Enemy Pixel Contact (P0PL/P1PL bits 2..3) ---
    ; HOOK: invulnerability frames / knockback / enemy-contact SFX can be checked/triggered here
    lda pickup_tmp                  ; 4       Latched (P0PL | P1PL) & HAZARD_ENEMY_COL_MASK
    beq @no_enemy                   ; 2/3     No P2/P3 overlap -> reset cadence counter

    inc hazard_enemy_timer          ; 6       Accumulate continuous enemy contact frames
    lda hazard_enemy_timer          ; 4
    cmp #HAZARD_ENEMY_TICK_FRAMES   ; 2       Reached cadence threshold?
    bcc @done                       ; 2/3     Not yet -> wait for next tick
    lda #0                          ; 2
    sta hazard_enemy_timer          ; 4       Reset cadence counter for next interval
    lda #HAZARD_ENEMY_DAMAGE        ; 2
    jmp status_energy_dec           ; 3+      Subtract energy, clamp at 0 & redraw digits (tail call)

@no_enemy
    lda #0                          ; 2
    sta hazard_enemy_timer          ; 4
@done
    rts                             ; 6
.endp
