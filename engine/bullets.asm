; ==============================================================================
; ENGINE/BULLETS.ASM — Hero Shooting Projectiles (GTIA Missiles M0 & M1)
; Target: MOS 6502 (official opcodes only), Single-Line PMG (PMG_BASE+$300..+$3FF)
;
; Hardware notes:
;   - Hero uses Players P0+P1, Enemies use Players P2+P3.
;   - Bullets use GTIA Missiles M0 (slot 0) and M1 (slot 1).
;   - GAME_PRIOR ($21) keeps bit 4 CLEAR globally (5th-player mode OFF), so
;     hero/enemies/playfield are untouched; on each active bullet's 2 scanlines
;     (scanlines 0..1 of its cell row), room_dli_handler briefly enables 5th
;     player (PRIOR = GAME_PRIOR | $10) with COLPF3 = BULLET_COLOR (red), then
;     restores GAME_PRIOR and the row's normal style_colpf3 on scanline 2.
;   - PMG_MISSILES (PMG_BASE+$300..+$3FF): 1 byte per scanline, bits:
;       M0 = bits 1..0 ($03), M1 = bits 3..2 ($0C),
;       M2 = bits 5..4 ($30, unused), M3 = bits 7..6 ($C0, unused).
;   - All writes to PMG_MISSILES during active gameplay happen ONLY in VBI
;     (bullets_vbi_blit) using read-modify-write preserving other missiles' bits.
;   - Horizontal motion updates HPOSM0/HPOSM1 (and SIZEM on stage change) only.
;   - M0PL/M1PL are read in hazard_update (engine/pickups.asm) at the exact same
;     single point per frame as P0PF/P1PF and P0PL/P1PL, followed by one HITCLR.
; ==============================================================================

; --- Bullet Tunable Constants (single source of truth) ---
BULLET_MAX              = 2         ; Max simultaneous bullets in flight (slot 0=M0, slot 1=M1)
BULLET_HEIGHT           = 2         ; Bullet vertical height in PMG scanlines (1..8)
BULLET_SPAWN_Y_OFFSET   = 9         ; Scanlines below zp_hero_y (aligns PMG Y with DLI scanlines 0..1 of row)
BULLET_SPAWN_X_RIGHT    = HERO_SPRITE_WIDTH_CC ; Leading-edge X offset from zp_hero_x facing right (+8 cc)
BULLET_SPAWN_X_LEFT     = 0         ; Leading-edge X offset from zp_hero_x facing left (0 cc)

; Stage widths in colour clocks (GTIA SIZEM: %00=x1=2cc, %01=x2=4cc, %11=x4=8cc)
BULLET_WIDTH_1          = 2         ; Stage 1 width (SIZEM x1)
BULLET_WIDTH_2          = 4         ; Stage 2 width (SIZEM x2)
BULLET_WIDTH_3          = 8         ; Stage 3 width (SIZEM x4)

; Stage speeds in colour clocks/frame (must satisfy BULLET_SPEED_n <= BULLET_WIDTH_n)
BULLET_SPEED_1          = 2         ; Stage 1 speed (cc/frame)
BULLET_SPEED_2          = 4         ; Stage 2 speed (cc/frame)
BULLET_SPEED_3          = 6         ; Stage 3 speed (cc/frame)

; Distance thresholds (colour clocks travelled from spawn) for stage growth
BULLET_STAGE2_DIST      = 24        ; Dist >= 24 cc -> Stage 2 (width 4, speed 4)
BULLET_STAGE3_DIST      = 56        ; Dist >= 56 cc -> Stage 3 (width 8, speed 6)

; GTIA SIZEM 2-bit stage codes
BULLET_SIZEM_1          = $00       ; %00 = x1 (2 colour clocks)
BULLET_SIZEM_2          = $01       ; %01 = x2 (4 colour clocks)
BULLET_SIZEM_3          = $03       ; %11 = x4 (8 colour clocks)

; GTIA M0PL/M1PL enemy collision bit mask (P2/P3 only; ignores hero P0/P1)
BULLET_ENEMY_COL_MASK   = (PL_COL_P2 | PL_COL_P3) ; $0C

; PMG_MISSILES per-slot RMW bit masks (M2/M3 bits 7..4 always preserved)
BULLET_M0_SET_MASK      = $03       ; %00000011 (bits 1..0)
BULLET_M0_CLR_MASK      = $FC       ; %11111100
BULLET_M1_SET_MASK      = $0C       ; %00001100 (bits 3..2)
BULLET_M1_CLR_MASK      = $F3       ; %11110011

; --- Assembly-Time Safety & Swept-Path Invariants ---
    .if BULLET_MAX <> 2
        .error 'BULLET_MAX must be 2 (hardware missiles M0 and M1)'
    .endif
    .if (BULLET_HEIGHT < 1) || (BULLET_HEIGHT > 8)
        .error 'BULLET_HEIGHT must be in 1..8 scanlines'
    .endif
    .if (BULLET_SPEED_1 < 1) || (BULLET_SPEED_1 > BULLET_WIDTH_1)
        .error 'BULLET_SPEED_1 must be in 1..BULLET_WIDTH_1 so swept path is always covered'
    .endif
    .if (BULLET_SPEED_2 < 1) || (BULLET_SPEED_2 > BULLET_WIDTH_2)
        .error 'BULLET_SPEED_2 must be in 1..BULLET_WIDTH_2 so swept path is always covered'
    .endif
    .if (BULLET_SPEED_3 < 1) || (BULLET_SPEED_3 > BULLET_WIDTH_3)
        .error 'BULLET_SPEED_3 must be in 1..BULLET_WIDTH_3 so swept path is always covered'
    .endif
    .if (BULLET_STAGE2_DIST < 1) || (BULLET_STAGE3_DIST <= BULLET_STAGE2_DIST)
        .error 'Require 0 < BULLET_STAGE2_DIST < BULLET_STAGE3_DIST'
    .endif
    .if (GAME_PRIOR & $10) <> 0
        .error 'GAME_PRIOR must NOT have bit 4 set (5th player off -> missiles keep COLPM0/1)'
    .endif
    .if BULLET_SPAWN_X_RIGHT < BULLET_WIDTH_3
        .error 'BULLET_SPAWN_X_RIGHT must be >= BULLET_WIDTH_3 to prevent HPOSM underflow'
    .endif

; --- Bullet Lookup Tables (SoA) ---
bul_speed_tbl
    dta BULLET_SPEED_1, BULLET_SPEED_2, BULLET_SPEED_3
bul_width_tbl
    dta BULLET_WIDTH_1, BULLET_WIDTH_2, BULLET_WIDTH_3
bul_sizem_m0_tbl
    dta BULLET_SIZEM_1, BULLET_SIZEM_2, BULLET_SIZEM_3
bul_sizem_m1_tbl
    dta (BULLET_SIZEM_1 << 2), (BULLET_SIZEM_2 << 2), (BULLET_SIZEM_3 << 2)
bul_set_mask_tbl
    dta BULLET_M0_SET_MASK, BULLET_M1_SET_MASK
bul_clr_mask_tbl
    dta BULLET_M0_CLR_MASK, BULLET_M1_CLR_MASK
bul_en_slot_mask_tbl
    dta PL_COL_P2, PL_COL_P3, (PL_COL_P2 | PL_COL_P3)

; ------------------------------------------------------------------------------
; bullets_reset — Fast reset for room transitions: RMW-erases only currently
;                 drawn bullet scanlines (preserving M2/M3), clears all bullet
;                 slots, HPOSM0/1, SIZEM, and VBI dirty flag (~100 cyc).
; Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc bullets_reset
    ; Erase any currently drawn M0/M1 scanlines in PMG_MISSILES (RMW, keeps M2/M3)
    ldx #0
@erase_slot
    lda bul_drawn,x
    beq @next_erase
    lda bul_clr_mask_tbl,x
    sta bul_tmp
    lda bul_draw_y,x
    tay                         ; Y = old PMG Y top
    lda #BULLET_HEIGHT
    sta bul_tmp2
@erase_lines
    lda PMG_MISSILES,y
    and bul_tmp
    sta PMG_MISSILES,y
    iny
    dec bul_tmp2
    bne @erase_lines
@next_erase
    inx
    cpx #BULLET_MAX
    bcc @erase_slot

    lda #0
    sta zp_bul_vbi_dirty
    sta bul_sizem_shadow
    sta bul_m0pl_latch
    sta bul_m1pl_latch
    sta HPOSM0
    sta HPOSM1
    sta SIZEM

    ldx #(BULLET_MAX - 1)
@clr_slots
    sta bul_active,x
    sta bul_dir,x
    sta bul_lead,x
    sta bul_dist,x
    sta bul_stage,x
    sta bul_y,x
    sta bul_draw_y,x
    sta bul_drawn,x
    sta bul_vbi_req,x
    dex
    bpl @clr_slots
    rts
.endp

; ------------------------------------------------------------------------------
; bullets_reset_full — Full reset for game start / game over / title screen:
;                      resets all slots & registers AND RMW-clears M0/M1 bits
;                      across all 256 bytes of PMG_MISSILES (preserving M2/M3).
; Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc bullets_reset_full
    jsr bullets_reset
    ldx #0
@clr_pmg
    lda PMG_MISSILES,x
    and #$F0
    sta PMG_MISSILES,x
    inx
    bne @clr_pmg
    rts
.endp

; ------------------------------------------------------------------------------
; bullets_has_free_slot — Checks whether at least one bullet slot (M0/M1) is free
; Outputs:
;   C = 1 if free slot available (X = free slot index 0 or 1)
;   C = 0 if both slots are currently in flight
; Clobbers: A, X
; ------------------------------------------------------------------------------
.proc bullets_has_free_slot
    ldx #0                      ; 2  (2)
    lda bul_active              ; 4  (6)
    beq @free                   ; 2/3(8/9)
    inx                         ; 2  (10)
    lda bul_active + 1          ; 4  (14)
    beq @free                   ; 2/3(16/17)
    clc                         ; 2  (18) Both slots occupied
    rts                         ; 6  (24)
@free
    sec                         ; 2  (11/19) C = 1, X = free slot (0 or 1)
    rts                         ; 6  (17/25)
.endp

; ------------------------------------------------------------------------------
; _bul_apply_hw — Updates SIZEM (only this slot's 2 bits) and HPOSM0/1 from
;                 bul_lead, bul_stage, and bul_dir. Zero PMG_MISSILES writes.
; Input:  X = slot index (0 or 1)
; Clobbers: A, Y | Preserves: X
; ------------------------------------------------------------------------------
.proc _bul_apply_hw
    ldy bul_stage,x             ; 4  (4)  Y = stage (0..2)
    cpx #0                      ; 2  (6)
    bne @sizem_m1               ; 2/3(8/9)
    lda bul_sizem_shadow        ; 4  (12) Update M0 bits (1..0) only
    and #BULLET_M0_CLR_MASK     ; 2  (14)
    ora bul_sizem_m0_tbl,y      ; 4  (18)
    jmp @write_sizem            ; 3  (21)
@sizem_m1
    lda bul_sizem_shadow        ; 4  (13) Update M1 bits (3..2) only
    and #BULLET_M1_CLR_MASK     ; 2  (15)
    ora bul_sizem_m1_tbl,y      ; 4  (19)
@write_sizem
    sta bul_sizem_shadow        ; 4  (25)
    sta SIZEM                   ; 4  (29)

    ; Compute HPOSM from leading edge & width (no leading-edge jump on widening):
    ;   LEFT  (dir=1): HPOSM = PLAYFIELD_LEFT_CC + bul_lead
    ;   RIGHT (dir=0): HPOSM = PLAYFIELD_LEFT_CC + bul_lead - width
    lda bul_dir,x               ; 4  (33)
    bne @hpos_left              ; 2/3(35/36)
    lda bul_lead,x              ; 4  (39)
    sec                         ; 2  (41) Explicit SEC before SBC
    sbc bul_width_tbl,y         ; 4  (45) left_edge = leading - width
    jmp @add_pf_left            ; 3  (48)
@hpos_left
    lda bul_lead,x              ; 4  (40) left_edge = leading
@add_pf_left
    clc                         ; 2  (50) Explicit CLC before ADC
    adc #PLAYFIELD_LEFT_CC      ; 2  (52) Hardware colour clock (48..207)
    cpx #0                      ; 2  (54)
    bne @write_hpos1            ; 2/3(56/57)
    sta HPOSM0                  ; 4  (60)
    rts                         ; 6  (66)
@write_hpos1
    sta HPOSM1                  ; 4  (61)
    rts                         ; 6  (67)
.endp

; ------------------------------------------------------------------------------
; _bul_kill_slot — Terminates bullet slot X, hides hardware HPOSM/SIZEM bits
;                  immediately, and requests VBI RMW erasure from PMG_MISSILES.
; Input:  X = slot index (0 or 1)
; Clobbers: A | Preserves: X
; ------------------------------------------------------------------------------
.proc _bul_kill_slot
    lda #0                      ; 2  (2)
    sta bul_active,x            ; 5  (7)  Free slot immediately
    cpx #0                      ; 2  (9)
    bne @kill_m1                ; 2/3(11/12)
    sta HPOSM0                  ; 4  (15) Hide M0 immediately
    lda bul_sizem_shadow        ; 4  (19)
    and #BULLET_M0_CLR_MASK     ; 2  (21) Reset M0 SIZEM bits to 00
    jmp @save_sz                ; 3  (24)
@kill_m1
    sta HPOSM1                  ; 4  (16) Hide M1 immediately
    lda bul_sizem_shadow        ; 4  (20)
    and #BULLET_M1_CLR_MASK     ; 2  (22) Reset M1 SIZEM bits to 00
@save_sz
    sta bul_sizem_shadow        ; 4  (28)
    sta SIZEM                   ; 4  (32)
    lda #1                      ; 2  (34)
    sta bul_vbi_req,x           ; 5  (39) Schedule VBI RMW erase of PMG_MISSILES
    sta zp_bul_vbi_dirty        ; 3  (42)
    rts                         ; 6  (48)
.endp

; ------------------------------------------------------------------------------
; bullets_spawn — Spawns a bullet in the first free slot (M0 or M1) at the
;                 hero's front edge & BULLET_SPAWN_Y_OFFSET using zp_hero_facing.
; Inputs:
;   zp_hero_x, zp_hero_y, zp_hero_facing (0=RIGHT, 1=LEFT)
; Outputs:
;   C = 1 if spawned (X = slot index 0 or 1), C = 0 if no free slot
; Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc bullets_spawn
    jsr bullets_has_free_slot   ; 6+      X = free slot (0 or 1) if C=1
    bcs @have_slot              ; 2/3
    rts                         ; 6       C = 0 (both slots busy)

@have_slot
    lda #1
    sta bul_active,x
    lda #0
    sta bul_dist,x
    sta bul_stage,x

    lda zp_hero_facing
    sta bul_dir,x
    bne @spawn_left

    ; Facing RIGHT: leading edge = zp_hero_x + BULLET_SPAWN_X_RIGHT
    lda zp_hero_x
    clc
    adc #BULLET_SPAWN_X_RIGHT
    jmp @store_lead

@spawn_left
    ; Facing LEFT: leading edge = zp_hero_x + BULLET_SPAWN_X_LEFT
    lda zp_hero_x
    clc
    adc #BULLET_SPAWN_X_LEFT

@store_lead
    sta bul_lead,x

    ; Vertical spawn position: zp_hero_y + BULLET_SPAWN_Y_OFFSET (clamped to playfield)
    lda zp_hero_y
    clc
    adc #BULLET_SPAWN_Y_OFFSET
    cmp #PLAYFIELD_TOP_PMG_Y
    bcs @y_min_ok
    lda #PLAYFIELD_TOP_PMG_Y
@y_min_ok
    cmp #(PLAYFIELD_BOTTOM_PMG_Y - BULLET_HEIGHT + 1)
    bcc @y_ok
    lda #(PLAYFIELD_BOTTOM_PMG_Y - BULLET_HEIGHT)
@y_ok
    sta bul_y,x

    ; Schedule VBI RMW write of PMG_MISSILES bits and commit initial HPOSM/SIZEM
    lda #1
    sta bul_vbi_req,x
    sta zp_bul_vbi_dirty
    jsr _bul_apply_hw
    sec                         ; C = 1 (spawned)
    rts
.endp

; ------------------------------------------------------------------------------
; bullets_vbi_blit — VBI-only PMG_MISSILES RMW blitter for slots M0 and M1.
;                    Called ONLY from game_vbi_deferred when zp_bul_vbi_dirty != 0.
;                    Uses ONLY zp_bul_vbi_* ($93..$95) and A/X/Y (VBI-safe!).
;                    Preserves the other bullet's bits and unused M2/M3 bits.
;
; Cycle budget (BULLET_HEIGHT = 2):
;   - Idle (in game_vbi_deferred): 6 cyc (LDA zp + BEQ taken), 0 writes.
;   - 1 slot draw or erase only: ~72 cyc.
;   - 1 slot erase + draw: ~122 cyc.
;   - Worst case (both M0 & M1 erase + draw): ~245 cyc (<< PAL VBLANK budget).
; ------------------------------------------------------------------------------
.proc bullets_vbi_blit
    lda #0                      ; 2  (2)
    sta zp_bul_vbi_slot         ; 3  (5)

@slot_loop
    ldx zp_bul_vbi_slot         ; 3  (8)
    lda bul_vbi_req,x           ; 4  (12) Pending RMW update for this slot?
    beq @next_slot              ; 2/3(14/15)
    lda #0                      ; 2  (16)
    sta bul_vbi_req,x           ; 5  (21) Clear pending request

    ; 1. Erase previous scanlines if currently drawn in PMG_MISSILES
    lda bul_drawn,x             ; 4  (25)
    beq @maybe_draw             ; 2/3(27/28)
    lda bul_clr_mask_tbl,x      ; 4  (31) $FC for M0, $F3 for M1
    sta zp_bul_vbi_tmp          ; 3  (34)
    lda bul_draw_y,x            ; 4  (38)
    tax                         ; 2  (40) X = old PMG Y top
    ldy #BULLET_HEIGHT          ; 2  (42) Y = scanline count
@erase_loop
    lda PMG_MISSILES,x          ; 4  (46) Read-modify-write preserving other missiles
    and zp_bul_vbi_tmp          ; 3  (49)
    sta PMG_MISSILES,x          ; 5  (54)
    inx                         ; 2  (56)
    dey                         ; 2  (58)
    bne @erase_loop             ; 2/3(61) ~19 cyc/scanline
    ldx zp_bul_vbi_slot         ; 3  (64)
    lda #0                      ; 2  (66)
    sta bul_drawn,x             ; 5  (71)

@maybe_draw
    ; 2. Draw new scanlines if bullet is still active
    lda bul_active,x            ; 4  (75)
    beq @next_slot              ; 2/3(77/78)
    lda bul_set_mask_tbl,x      ; 4  (81) $03 for M0, $0C for M1
    sta zp_bul_vbi_tmp          ; 3  (84)
    lda bul_y,x                 ; 4  (88)
    sta bul_draw_y,x            ; 5  (93) Record drawn Y for future erase
    tax                         ; 2  (95) X = new PMG Y top
    ldy #BULLET_HEIGHT          ; 2  (97) Y = scanline count
@draw_loop
    lda PMG_MISSILES,x          ; 4  (101) Read-modify-write preserving other missiles
    ora zp_bul_vbi_tmp          ; 3  (104)
    sta PMG_MISSILES,x          ; 5  (109)
    inx                         ; 2  (111)
    dey                         ; 2  (113)
    bne @draw_loop              ; 2/3(116) ~19 cyc/scanline
    ldx zp_bul_vbi_slot         ; 3  (119)
    lda #1                      ; 2  (121)
    sta bul_drawn,x             ; 5  (126)

@next_slot
    inc zp_bul_vbi_slot         ; 5
    lda zp_bul_vbi_slot         ; 3
    cmp #BULLET_MAX             ; 2
    bcc @slot_loop              ; 2/3

    .ifdef room_dlist
    jsr bullets_sync_dli        ; Rebuild room_dlist / room_dli_* with active bullet rows
    .endif

    lda #0                      ; 2
    sta zp_bul_vbi_dirty        ; 3  All missile slots & DLI flags synced
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; bullets_sync_dli — VBI-only rebuild of room_dlist DLI bits & room_dli_* tables
;                    merging static cur_row_style / cur_row_en_area transitions
;                    with active bullet rows (M0/M1 -> DLI_FLAG_BULLET).
;                    Called ONLY from bullets_vbi_blit when zp_bul_vbi_dirty != 0.
;                    Uses ONLY A/X/Y and bul_dli_r0/r1/tmp (100% VBI-safe!).
; ------------------------------------------------------------------------------
    .ifdef room_dlist
.proc bullets_sync_dli
    lda #$FF
    sta bul_dli_r0
    sta bul_dli_r1

    lda bul_active
    beq @chk_r1
    lda bul_y
    sec
    sbc #PLAYFIELD_TOP_PMG_Y
    lsr
    lsr
    lsr
    sta bul_dli_r0
@chk_r1
    lda bul_active + 1
    beq @build_dli0
    lda bul_y + 1
    sec
    sbc #PLAYFIELD_TOP_PMG_Y
    lsr
    lsr
    lsr
    sta bul_dli_r1

@build_dli0
    ; DLI #0 (status line -> row 0) always restores cur_row_style[0]
    lda cur_row_style + 0
    sta room_dli_style + 0
    .ifdef ENEMY_RAM_START
    lda cur_row_en_area + 0
    sta room_dli_en_area + 0
    bmi @dli0_no_en
    lda #DLI_MODE_STYLE_EN_PRE
    bne @dli0_chk_bul
@dli0_no_en
    lda #DLI_MODE_STYLE_ONLY
@dli0_chk_bul
    ldx bul_dli_r0
    beq @dli0_has_bul
    ldx bul_dli_r1
    bne @dli0_store
@dli0_has_bul
    ora #DLI_FLAG_BULLET
@dli0_store
    sta room_dli_flags + 0
    .endif

    ldy #1                      ; Y = DLI entry index (starts at 1)
    ldx #0                      ; X = row 0..22 (schedules DLI for row X+1)
@row_loop
    lda #0
    sta bul_dli_tmp             ; Bit 0=style, Bit 1=enemy area, Bit 7=bullet on row X+1
    lda cur_row_style,x
    cmp cur_row_style + 1,x
    beq @chk_en
    inc bul_dli_tmp
@chk_en
    .ifdef ENEMY_RAM_START
    lda cur_row_en_area,x
    cmp cur_row_en_area + 1,x
    beq @chk_bul
    lda bul_dli_tmp
    ora #$02
    sta bul_dli_tmp
    .endif
@chk_bul
    txa
    clc
    adc #1                      ; A = target row (X + 1)
    cmp bul_dli_r0
    beq @mark_bul
    cmp bul_dli_r1
    bne @decide
@mark_bul
    lda bul_dli_tmp
    ora #DLI_FLAG_BULLET
    sta bul_dli_tmp

@decide
    lda bul_dli_tmp
    beq @no_dli

    ; Record merged DLI entry Y for target row (X + 1)
    lda cur_row_style + 1,x
    sta room_dli_style,y
    .ifdef ENEMY_RAM_START
    lda cur_row_en_area + 1,x
    sta room_dli_en_area,y
    lda bul_dli_tmp
    and #$03                    ; Base change bits (0=bullet-only, 1=style, 2=enemy, 3=both)
    beq @mode_bul_only
    cmp #$01
    beq @mode_style
    cmp #$02
    beq @mode_en
    lda cur_row_en_area,x
    bpl @mode_style_en_post
    lda #DLI_MODE_STYLE_EN_PRE
    bne @combine_flag
@mode_bul_only
    lda #DLI_MODE_BULLET_ONLY
    bne @combine_flag
@mode_style
    lda #DLI_MODE_STYLE_ONLY
    beq @combine_flag
@mode_en
    lda #DLI_MODE_ENEMY_ONLY
    bne @combine_flag
@mode_style_en_post
    lda #DLI_MODE_STYLE_EN_POST
@combine_flag
    bit bul_dli_tmp             ; Bit 7 -> N flag
    bpl @store_flag
    ora #DLI_FLAG_BULLET
@store_flag
    sta room_dli_flags,y
    .endif
    iny
    cpx #0
    bne @set_dli_mid
    lda #(DL_MODE_4 | DL_LMS | DL_DLI)
    sta room_dlist + 7
    bne @next_row
@set_dli_mid
    lda #(DL_MODE_4 | DL_DLI)
    sta room_dlist + 9,x
    bne @next_row

@no_dli
    cpx #0
    bne @clr_dli_mid
    lda #(DL_MODE_4 | DL_LMS)
    sta room_dlist + 7
    bne @next_row
@clr_dli_mid
    lda #DL_MODE_4
    sta room_dlist + 9,x

@next_row
    inx
    cpx #(ROOM_HEIGHT - 1)      ; 23
    bcs @rows_done
    jmp @row_loop

@rows_done
    sty room_dli_count
    rts
.endp
    .endif

; ------------------------------------------------------------------------------
; _bul_resolve_enemy_hit — Software resolution when hardware M0PL/M1PL flagged
;                          a P2/P3 collision for slot bul_slot_idx.
;                          Tests all alive enemies in the room for player-bit
;                          match + AABB overlap against the bullet's swept box
;                          [bul_sw_x1, bul_sw_x2) x [bul_sw_y1, bul_sw_y2).
;                          If multiple match, prefers nearest to bullet origin.
;                          On confirmed hit, calls enemy_kill and returns C=1.
;                          If no enemy box matches, ignores hit and returns C=0.
; Inputs:
;   A = masked hardware latch (bul_m0pl_latch or bul_m1pl_latch, non-zero)
;   bul_slot_idx = 0 or 1
;   bul_sw_x1, bul_sw_x2, bul_sw_y1, bul_sw_y2 = bullet swept box in PF coords
; Outputs:
;   C = 1 if an enemy was hit & killed; C = 0 if no match (bullet continues)
; Clobbers: A, X, Y, bul_best_en, bul_best_x, bul_tmp2, bul_tmp3
; ------------------------------------------------------------------------------
.proc _bul_resolve_enemy_hit
    .if ENEMY_COUNT > 0
    sta bul_tmp3                ; Save masked hardware collision bits ($04/$08/$0C)
    lda en_room_count
    bne @has_enemies
    clc
    rts
@has_enemies
    lda #$FF
    sta bul_best_en             ; $FF = no matching enemy yet

    ldy #0                      ; Y = local enemy index (0..en_room_count-1)
@en_loop
    lda en_alive,y
    beq @next_en                ; Dead enemies cannot be hit

    ; Check hardware player-bit compatibility (P2=$04, P3=$08, 4c=$0C)
    ldx en_slot,y
    lda bul_en_slot_mask_tbl,x
    and bul_tmp3
    beq @next_en

    ; Horizontal overlap: bul_sw_x1 < ex2 && ex1 < bul_sw_x2
    lda en_x,y
    cmp bul_sw_x2               ; ex1 >= bul_sw_x2 -> miss
    bcs @next_en
    clc
    adc #ENEMY_SPRITE_WIDTH_CC  ; A = ex2 = ex1 + 8
    cmp bul_sw_x1               ; ex2 <= bul_sw_x1 -> miss (strict: eq is miss)
    beq @next_en
    bcc @next_en

    ; Vertical overlap against band-clipped enemy box [ey1, ey2)
    ; ey2 = en_band_bot[y] - en_y[y]
    lda en_band_bot,y
    sec
    sbc en_y,y                  ; A = ey2 (exclusive bottom PF scanline)
    cmp bul_sw_y1               ; ey2 <= bul_sw_y1 -> miss
    beq @next_en
    bcc @next_en
    sta bul_tmp2                ; bul_tmp2 = ey2

    ; avail = ey2 - en_clip_top[y]; if avail <= 0 -> invisible -> miss
    sec
    sbc en_clip_top,y
    bcc @next_en
    beq @next_en
    ; Compare espr_height[en_sprite[y]] vs avail
    ldx en_sprite,y
    cmp espr_height,x           ; avail vs spr_h
    bcc @en_clipped             ; avail < spr_h -> ey1 = en_clip_top[y]
    ; Unclipped: ey1 = ey2 - spr_h
    lda bul_tmp2
    sec
    sbc espr_height,x
    jmp @chk_ey1
@en_clipped
    lda en_clip_top,y
@chk_ey1
    cmp bul_sw_y2               ; ey1 >= bul_sw_y2 -> miss
    bcs @next_en

    ; Confirmed overlap! Prefer nearest enemy to bullet origin:
    ;   RIGHT (dir=0): smallest en_x
    ;   LEFT  (dir=1): largest en_x
    lda bul_best_en
    bmi @take_best              ; First candidate ($FF)
    ldx bul_slot_idx
    lda bul_dir,x
    bne @prefer_largest
    lda en_x,y
    cmp bul_best_x              ; en_x < bul_best_x?
    bcc @take_best
    bcs @next_en
@prefer_largest
    lda bul_best_x
    cmp en_x,y                  ; bul_best_x < en_x (i.e. en_x > bul_best_x)?
    bcs @next_en

@take_best
    sty bul_best_en
    lda en_x,y
    sta bul_best_x

@next_en
    iny
    cpy en_room_count
    bcs @loop_done
    jmp @en_loop
@loop_done

    ldx bul_best_en
    bmi @no_match               ; $FF -> no matching enemy -> ignore hardware hit
    jsr enemy_kill              ; Mark dead, clear area HPOS, schedule VBI PMG erase
    sec                         ; C = 1 (confirmed hit)
    rts
@no_match
    .endif
    clc                         ; C = 0 (no match -> ignore)
    rts
.endp

; ------------------------------------------------------------------------------
; _bul_check_wall — Tests all swept leading-edge cell columns against
;                   room_block_map over all cell rows covered by the bullet.
;                   Prevents tunnelling through 1-cell walls at speed > 4 cc.
; Inputs:
;   bul_slot_idx = 0 or 1
;   bul_old_lead, bul_new_lead = old & new leading edge (both in bounds)
;   bul_sw_y1, bul_sw_y2 = bullet PF scanline span [y1, y2)
; Output:
;   C = 1 if any swept cell is blocked; C = 0 if clear
; Clobbers: A, X, Y, bul_tmp2, bul_tmp3, zp_room_*
; ------------------------------------------------------------------------------
.proc _bul_check_wall
    ; Compute row_top = bul_sw_y1 >> 3, row_bot = (bul_sw_y2 - 1) >> 3
    lda bul_sw_y1
    lsr
    lsr
    lsr
    sta bul_tmp2                ; bul_tmp2 = row_top (0..23)

    lda bul_sw_y2
    sec
    sbc #1
    lsr
    lsr
    lsr
    sta bul_tmp3                ; bul_tmp3 = row_bot (0..23)

    ; Compute swept column range [col_lo .. col_hi]:
    ;   RIGHT: [bul_old_lead >> 2 .. (bul_new_lead - 1) >> 2]
    ;   LEFT : [bul_new_lead >> 2 .. (bul_old_lead - 1) >> 2]
    ldx bul_slot_idx
    lda bul_dir,x
    bne @cols_left

    lda bul_new_lead
    sec
    sbc #1
    lsr
    lsr
    pha                         ; Stack: [col_hi]
    lda bul_old_lead
    lsr
    lsr
    tax                         ; X = cur_col = col_lo
    jmp @col_loop

@cols_left
    lda bul_old_lead
    sec
    sbc #1
    lsr
    lsr
    pha                         ; Stack: [col_hi]
    lda bul_new_lead
    lsr
    lsr
    tax                         ; X = cur_col = col_lo

@col_loop
    txa
    pha                         ; Stack: [col_hi, cur_col]
    lda bul_tmp2                ; A = row_top
    ldy bul_tmp3                ; Y = row_bot
    jsr col_range_blocked       ; Tests cells [row_top..row_bot] at col X
    bcs @hit_wall
    pla                         ; A = cur_col
    tax
    pla                         ; A = col_hi
    stx bul_tmp                 ; Save cur_col temporarily
    cmp bul_tmp                 ; col_hi == cur_col?
    beq @clear
    bcc @clear
    pha                         ; Push col_hi back
    inx                         ; cur_col++
    bne @col_loop               ; Unconditional (cur_col >= 1)

@hit_wall
    pla                         ; Discard cur_col
    pla                         ; Discard col_hi
    sec                         ; C = 1 (wall hit)
    rts
@clear
    clc                         ; C = 0 (path clear)
    rts
.endp

; ------------------------------------------------------------------------------
; bullets_update — Advances all active bullets (M0, M1) once per frame:
;                  1) Computes swept box for this frame;
;                  2) If hardware M0PL/M1PL flagged a P2/P3 hit, resolves in
;                     software against alive enemies (nearest to origin);
;                  3) Checks screen-edge exit (leading edge outside 0..159);
;                  4) Checks room_block_map wall collision (swept columns);
;                  5) Updates leading edge, distance, growth stage, SIZEM, HPOSM.
; Clobbers: A, X, Y, bul_*, zp_room_*
; ------------------------------------------------------------------------------
.proc bullets_update
    lda #0
    sta bul_slot_idx

@slot_loop
    ldx bul_slot_idx
    lda bul_active,x
    bne @is_active
    jmp @next_slot

@is_active
    ; Compute bullet vertical PF span [bul_sw_y1, bul_sw_y2)
    lda bul_y,x
    sec
    sbc #PLAYFIELD_TOP_PMG_Y
    sta bul_sw_y1
    clc
    adc #BULLET_HEIGHT
    sta bul_sw_y2

    ; Load old leading edge, old stage width, and current step speed
    lda bul_lead,x
    sta bul_old_lead
    ldy bul_stage,x             ; Y = current stage (0..2)

    lda #0
    sta bul_tmp                 ; bul_tmp = offscreen flag (0=in bounds, 1=exited)

    lda bul_dir,x
    bne @step_left

    ; --- RIGHT-flying bullet ---
    ; Swept left = old_lead - old_width
    lda bul_old_lead
    sec
    sbc bul_width_tbl,y
    sta bul_sw_x1

    ; Tentative new_lead = old_lead + speed
    lda bul_old_lead
    clc
    adc bul_speed_tbl,y
    bcs @right_offscreen
    cmp #(PLAYFIELD_WIDTH_CC + 1) ; new_lead > 160 -> rightmost pixel >= 160
    bcs @right_offscreen
    sta bul_new_lead
    sta bul_sw_x2
    jmp @check_enemy

@right_offscreen
    lda #1
    sta bul_tmp                 ; Mark off-screen
    lda #PLAYFIELD_WIDTH_CC
    sta bul_new_lead
    sta bul_sw_x2
    jmp @check_enemy

@step_left
    ; --- LEFT-flying bullet ---
    ; Swept right = min(old_lead + old_width, PLAYFIELD_WIDTH_CC)
    lda bul_old_lead
    clc
    adc bul_width_tbl,y
    bcs @left_clamp_r
    cmp #PLAYFIELD_WIDTH_CC
    bcc @left_r_ok
@left_clamp_r
    lda #PLAYFIELD_WIDTH_CC
@left_r_ok
    sta bul_sw_x2

    ; Tentative new_lead = old_lead - speed
    lda bul_old_lead
    sec
    sbc bul_speed_tbl,y
    bcc @left_offscreen
    sta bul_new_lead
    sta bul_sw_x1
    jmp @check_enemy

@left_offscreen
    lda #1
    sta bul_tmp                 ; Mark off-screen
    lda #0
    sta bul_new_lead
    sta bul_sw_x1

@check_enemy
    ; 1. Check hardware M0PL/M1PL latch captured by hazard_update
    ldx bul_slot_idx
    cpx #0
    bne @latch_m1
    lda bul_m0pl_latch
    jmp @test_latch
@latch_m1
    lda bul_m1pl_latch
@test_latch
    beq @check_edge
    jsr _bul_resolve_enemy_hit
    bcc @check_edge             ; Hardware hit had no matching enemy box -> ignore!
    ldx bul_slot_idx
    jsr _bul_kill_slot          ; Confirmed enemy hit -> remove bullet & free slot
    jmp @next_slot

@check_edge
    ; 2. Screen-edge termination (leading edge left 0..159)
    lda bul_tmp
    beq @check_wall
    ldx bul_slot_idx
    jsr _bul_kill_slot
    jmp @next_slot

@check_wall
    ; 3. Wall termination (blockable cells only via room_block_map)
    jsr _bul_check_wall
    bcc @commit_move
    ldx bul_slot_idx
    jsr _bul_kill_slot
    jmp @next_slot

@commit_move
    ; 4. Commit leading edge, distance, growth stage, and hardware SIZEM/HPOSM
    ldx bul_slot_idx
    ldy bul_stage,x
    lda bul_new_lead
    sta bul_lead,x

    ; Saturating 8-bit distance += speed
    lda bul_dist,x
    clc
    adc bul_speed_tbl,y
    bcc @dist_ok
    lda #$FF
@dist_ok
    sta bul_dist,x

    ; Evaluate stage from total distance travelled
    cmp #BULLET_STAGE3_DIST
    bcs @stage3
    cmp #BULLET_STAGE2_DIST
    bcs @stage2
    lda #0
    beq @set_stage
@stage2
    lda #1
    bne @set_stage
@stage3
    lda #2
@set_stage
    sta bul_stage,x
    jsr _bul_apply_hw           ; Updates SIZEM (this slot only) & HPOSM0/1

@next_slot
    inc bul_slot_idx
    lda bul_slot_idx
    cmp #BULLET_MAX
    bcs @done
    jmp @slot_loop

@done
    lda #0
    sta bul_m0pl_latch
    sta bul_m1pl_latch
    rts
.endp
