; ==============================================================================
; ENGINE/ENEMIES.ASM — Enemy Movement Strategies, Animation & VBI PMG Renderer
; Target: MOS 6502 (official opcodes only), Single-Line PMG P2 ($3E00) & P3 ($3F00)
; Hero occupies P0+P1 with GAME_PRIOR=$21 (bit 5 OR-mix always enabled).
; ==============================================================================

; --- Enemy Speed Constants (8.8 fixed-point px/frame; single source of truth) ---
; slow = 0.50 px/frame ($00.80), medium = 1.00 px/frame ($01.00), fast = 2.00 px/frame ($02.00)
ENEMY_SPEED_SLOW_HI     = $00
ENEMY_SPEED_SLOW_LO     = $80
ENEMY_SPEED_MEDIUM_HI   = $01
ENEMY_SPEED_MEDIUM_LO   = $00
ENEMY_SPEED_FAST_HI     = $02
ENEMY_SPEED_FAST_LO     = $00

; --- Enemy Direction Codes ---
ENEMY_DIR_NONE          = 0
ENEMY_DIR_LEFT          = 1
ENEMY_DIR_RIGHT         = 2
ENEMY_DIR_UP            = 3
ENEMY_DIR_DOWN          = 4

; --- Enemy Geometry & VBI Budget Constants ---
ENEMY_MAX_X_CC          = PLAYFIELD_WIDTH_CC - ENEMY_SPRITE_WIDTH_CC ; 152 (0..152)
ENEMY_VBI_LINE_BUDGET   = 48    ; Max player-scanline copies per VBI tick (~1200 cyc worst-case)
ENEMY_RNG_RETRY_CAP     = 16    ; Safety cap for uniform 3-way rejection sampling

; --- Speed Lookup Tables (indexed by ENEMY_SPEED_SLOW/MEDIUM/FAST = 0..2) ---
enemy_speed_lo
    dta ENEMY_SPEED_SLOW_LO, ENEMY_SPEED_MEDIUM_LO, ENEMY_SPEED_FAST_LO
enemy_speed_hi
    dta ENEMY_SPEED_SLOW_HI, ENEMY_SPEED_MEDIUM_HI, ENEMY_SPEED_FAST_HI

; --- Strategy Phase Direction Tables (indexed by ENEMY_STRAT_* = 0..5) ---
; Phase 0 = initial direction on room entry; Phase 1 = alternating second phase.
; RANDOM uses ENEMY_DIR_NONE here so the first enemies_update invokes en_rng_next.
enemy_strat_dir0
    dta ENEMY_DIR_NONE          ; ENEMY_STRAT_NONE (0)
    dta ENEMY_DIR_LEFT          ; ENEMY_STRAT_LEFT_RIGHT (1)
    dta ENEMY_DIR_RIGHT         ; ENEMY_STRAT_RIGHT_LEFT (2)
    dta ENEMY_DIR_UP            ; ENEMY_STRAT_UP_DOWN (3)
    dta ENEMY_DIR_DOWN          ; ENEMY_STRAT_DOWN_UP (4)
    dta ENEMY_DIR_NONE          ; ENEMY_STRAT_RANDOM (5)

enemy_strat_dir1
    dta ENEMY_DIR_NONE          ; ENEMY_STRAT_NONE (0)
    dta ENEMY_DIR_RIGHT         ; ENEMY_STRAT_LEFT_RIGHT (1)
    dta ENEMY_DIR_LEFT          ; ENEMY_STRAT_RIGHT_LEFT (2)
    dta ENEMY_DIR_DOWN          ; ENEMY_STRAT_UP_DOWN (3)
    dta ENEMY_DIR_UP            ; ENEMY_STRAT_DOWN_UP (4)
    dta ENEMY_DIR_NONE          ; ENEMY_STRAT_RANDOM (5)

; --- Assembly-Time Safety Invariants ---
    .if ENEMY_SPRITE_WIDTH_CC <> 8
        .error 'ENEMY_SPRITE_WIDTH_CC must be 8 (single GTIA player width)'
    .endif
    .if ENEMY_STRAT_NONE <> 0
        .error 'ENEMY_STRAT_NONE must be 0'
    .endif
    .if ENEMY_STRAT_RANDOM <> 5
        .error 'ENEMY_STRAT_RANDOM must be 5'
    .endif
    .if ENEMY_VBI_LINE_BUDGET < 1
        .error 'ENEMY_VBI_LINE_BUDGET must be >= 1'
    .endif
    .ifndef ENEMY_DEAD_BITMAP_CAP
        .ifdef ENEMY_DEAD_BITMAP_BYTES
            .if ENEMY_DEAD_BITMAP_BYTES > 0
ENEMY_DEAD_BITMAP_CAP   = ENEMY_DEAD_BITMAP_BYTES
            .else
ENEMY_DEAD_BITMAP_CAP   = 1
            .endif
        .else
ENEMY_DEAD_BITMAP_CAP   = 1
        .endif
    .endif
    .if (ENEMY_DEAD_BITMAP_CAP < 1) || (ENEMY_DEAD_BITMAP_CAP > 32)
        .error 'ENEMY_DEAD_BITMAP_CAP must be in 1..32 (max 255 enemies)'
    .endif

; --- Persistent Dead-Enemy Bitmap Bit Masks (LSB-first: bit 0 = global idx 0) ---
enemy_bit_mask
    dta $01, $02, $04, $08, $10, $20, $40, $80

; ------------------------------------------------------------------------------
; enemies_reset_dead — Clears persistent killed-enemies bitmap.
;                      Called ONLY on new game start (game_enter), NEVER on
;                      room transitions or teleports.
; Clobbers: A, X
; ------------------------------------------------------------------------------
.proc enemies_reset_dead
    lda #0                      ; 2  (2)
    ldx #(ENEMY_DEAD_BITMAP_CAP - 1) ; 2 (4)
@clr_loop
    sta enemy_dead_bits,x       ; 5  (9)
    dex                         ; 2  (11)
    bpl @clr_loop               ; 2/3(14)
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; enemy_is_dead — Tests whether global enemy X is marked killed this playthrough
; Input:  X = global enemy index (0..ENEMY_COUNT-1)
; Output: C = 1 if dead, C = 0 if alive
; Preserves: X | Clobbers: A, Y
; ------------------------------------------------------------------------------
.proc enemy_is_dead
    txa                         ; 2  (2)
    and #$07                    ; 2  (4)
    tay                         ; 2  (6)
    lda enemy_bit_mask,y        ; 4  (10)
    pha                         ; 3  (13)
    txa                         ; 2  (15)
    lsr                         ; 2  (17)
    lsr                         ; 2  (19)
    lsr                         ; 2  (21)
    tay                         ; 2  (23) Y = byte index (X >> 3)
    pla                         ; 4  (27) A = bit mask
    and enemy_dead_bits,y       ; 4  (31)
    beq @alive                  ; 2/3(34)
    sec                         ; 2  (35) C = 1 (dead)
    rts                         ; 6  (41)
@alive
    clc                         ; 2  (36) C = 0 (alive)
    rts                         ; 6  (42)
.endp

; ------------------------------------------------------------------------------
; enemy_mark_dead — Marks global enemy X permanently dead for this playthrough
; Input:  X = global enemy index (0..ENEMY_COUNT-1)
; Preserves: X | Clobbers: A, Y
; ------------------------------------------------------------------------------
.proc enemy_mark_dead
    txa                         ; 2  (2)
    and #$07                    ; 2  (4)
    tay                         ; 2  (6)
    lda enemy_bit_mask,y        ; 4  (10)
    pha                         ; 3  (13)
    txa                         ; 2  (15)
    lsr                         ; 2  (17)
    lsr                         ; 2  (19)
    lsr                         ; 2  (21)
    tay                         ; 2  (23) Y = byte index (X >> 3)
    pla                         ; 4  (27) A = bit mask
    ora enemy_dead_bits,y       ; 4  (31)
    sta enemy_dead_bits,y       ; 5  (36)
    rts                         ; 6  (42)
.endp

; ------------------------------------------------------------------------------
; en_rng_pokey — Default RNG backend reading POKEY RANDOM ($D20A)
; Output: A = 8-bit pseudo-random byte
; ------------------------------------------------------------------------------
.proc en_rng_pokey
    lda RANDOM                  ; 4
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; enemies_reset_rng — Installs default en_rng_pokey into injectable en_rng_vec
; Called in game_enter (NOT overwritten by enemies_init so tests can inject).
; ------------------------------------------------------------------------------
.proc enemies_reset_rng
    lda #<en_rng_pokey
    sta en_rng_vec
    lda #>en_rng_pokey
    sta en_rng_vec+1
    rts
.endp

; ------------------------------------------------------------------------------
; en_rng_next — Calls injectable RNG routine via en_rng_vec
; Output: A = random byte
; ------------------------------------------------------------------------------
.proc en_rng_next
    jmp (en_rng_vec)            ; 5+
.endp

; ------------------------------------------------------------------------------
; enemies_pmg_clear — Clears all 256 bytes of PMG_P2 ($3E00) and PMG_P3 ($3F00)
; ------------------------------------------------------------------------------
.proc enemies_pmg_clear
    lda #0
    tax
@loop
    sta PMG_P2,x
    sta PMG_P3,x
    inx
    bne @loop
    rts
.endp

; ------------------------------------------------------------------------------
; enemies_disable — Stops enemy VBI blitting and clears P2/P3 hardware & RAM
; ------------------------------------------------------------------------------
.proc enemies_disable
    lda #0
    sta zp_en_vbi_active
    sta zp_en_vbi_dirty
    sta zp_en_vbi_cursor
    sta en_room_count
    sta en_area_count
    sta HPOSP2
    sta HPOSP3
    sta COLPM2
    sta COLPM3
    sta SIZEP2
    sta SIZEP3
    jmp enemies_pmg_clear
.endp

; ------------------------------------------------------------------------------
; _en_sync_hpos — Writes live HPOSP2/3 value for local enemy X into its area slot
; Input:  X = local enemy index (0..en_room_count-1)
; Clobbers: A, Y | Preserves: X
; ------------------------------------------------------------------------------
.proc _en_sync_hpos
    ldy en_larea,x              ; 4  Y = local area index
    lda en_x,x                  ; 4
    clc                         ; 2
    adc #PLAYFIELD_LEFT_CC      ; 2  A = hardware HPOS (48..200)
    pha                         ; 3
    lda en_slot,x               ; 4  0=P2, 1=P3, 2=P2+P3 (4c)
    beq @p2_only                ; 2/3
    cmp #ENEMY_PLAYER_P3        ; 2
    beq @p3_only                ; 2/3
    ; 4-color (P2 + P3 overlapped at same HPOS)
    pla                         ; 4
    sta en_area_hpos2,y         ; 5
    sta en_area_hpos3,y         ; 5
    rts                         ; 6
@p2_only
    pla                         ; 4
    sta en_area_hpos2,y         ; 5
    rts                         ; 6
@p3_only
    pla                         ; 4
    sta en_area_hpos3,y         ; 5
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; _en_blit_one — Erases previous drawn lines and blits clipped sprite frame for
;                local enemy zp_en_vbi_idx into PMG_P2 and/or PMG_P3.
;                Uses ONLY zp_en_vbi_* zero-page variables (VBI-safe!).
; Input:  zp_en_vbi_idx = local enemy index (0..en_room_count-1)
; Output: A = player-scanline copy cost (vis_len for 2c, 2*vis_len for 4c)
; Clobbers: A, X, Y, zp_en_vbi_src, zp_en_vbi_tmp, zp_en_vbi_tmp2
; ------------------------------------------------------------------------------
.proc _en_blit_one
    .if ENEMY_COUNT > 0
    ldx zp_en_vbi_idx           ; 3

    ; --- 1. Erase previous drawn strip for owned player(s) only ---
    ldy en_draw_len,x           ; 4
    beq @erase_done             ; 2/3
    lda en_slot,x               ; 4
    sta zp_en_vbi_tmp2          ; 3
    lda en_draw_top,x           ; 4
    tax                         ; 2  X = old PMG Y top
    lda #0                      ; 2
    ldy zp_en_vbi_idx           ; 3
    pha                         ; 3  Save 0
    lda en_draw_len,y           ; 4
    tay                         ; 2  Y = old_len (1..192)
    pla                         ; 4  A = 0
    lda zp_en_vbi_tmp2          ; 3  0=P2, 1=P3, 2=P2+P3
    beq @erase_p2               ; 2/3
    cmp #ENEMY_PLAYER_P3        ; 2
    beq @erase_p3               ; 2/3
    lda #0                      ; 2
@erase_p23_loop
    sta PMG_P2,x                ; 5
    sta PMG_P3,x                ; 5
    inx                         ; 2
    dey                         ; 2
    bne @erase_p23_loop         ; 2/3
    beq @erase_done             ; 3
@erase_p2
    lda #0                      ; 2
@erase_p2_loop
    sta PMG_P2,x                ; 5
    inx                         ; 2
    dey                         ; 2
    bne @erase_p2_loop          ; 2/3
    beq @erase_done             ; 3
@erase_p3
    lda #0                      ; 2
@erase_p3_loop
    sta PMG_P3,x                ; 5
    inx                         ; 2
    dey                         ; 2
    bne @erase_p3_loop          ; 2/3

@erase_done
    ldx zp_en_vbi_idx           ; 3  Restore X = local enemy index
    lda en_alive,x              ; 4  Dead enemy?
    bne @alive_blit             ; 2/3
    jmp @fully_clipped          ; 3  Erase-only: clear draw_len/top/dirty & return 0
@alive_blit

    ; --- 2. Compute band-clipped PMG range [vis_top_pmg, vis_top_pmg + vis_len) ---
    ; band_top_pmg = en_clip_top[x] + PLAYFIELD_TOP_PMG_Y
    ; spr_bot_pmg  = en_band_bot[x] + PLAYFIELD_TOP_PMG_Y - en_y[x]
    ; avail        = spr_bot_pmg - band_top_pmg
    lda en_band_bot,x           ; 4
    sec                         ; 2
    sbc en_y,x                  ; 4  A = spr_bot_pf (exclusive)
    sec                         ; 2
    sbc en_clip_top,x           ; 4  A = avail = spr_bot_pf - clip_top_pf
    bcc @fully_clipped          ; 2/3 spr_bot_pf < clip_top_pf -> nothing visible
    beq @fully_clipped          ; 2/3 avail == 0 -> nothing visible
    sta zp_en_vbi_tmp           ; 3  zp_en_vbi_tmp = avail

    ldy en_sprite,x             ; 4  Y = sprite_id (1..ENEMY_SPRITE_MAX_ID)
    lda espr_height,y           ; 4  A = spr_h
    cmp zp_en_vbi_tmp           ; 3  spr_h vs avail
    beq @fits_unclipped         ; 2/3
    bcs @top_clipped            ; 2/3 spr_h > avail -> top-clipped to en_clip_top

@fits_unclipped
    ; vis_len = spr_h, src_off = 0, vis_top_pmg = (band_bot - y - spr_h) + PLAYFIELD_TOP_PMG_Y
    sta en_draw_len,x           ; 5  vis_len = spr_h
    lda en_band_bot,x           ; 4
    sec                         ; 2
    sbc en_y,x                  ; 4
    sec                         ; 2
    sbc en_draw_len,x           ; 4  A = spr_top_pf
    clc                         ; 2
    adc #PLAYFIELD_TOP_PMG_Y    ; 2
    sta en_draw_top,x           ; 5  vis_top_pmg
    lda #0                      ; 2
    sta zp_en_vbi_tmp2          ; 3  src_off = 0
    beq @have_clip              ; 3  Unconditional

@top_clipped
    ; vis_len = avail, src_off = spr_h - avail, vis_top_pmg = clip_top + PLAYFIELD_TOP_PMG_Y
    sec                         ; 2
    sbc zp_en_vbi_tmp           ; 3  A = spr_h - avail = src_off
    sta zp_en_vbi_tmp2          ; 3  src_off
    lda zp_en_vbi_tmp           ; 3  avail
    sta en_draw_len,x           ; 5  vis_len = avail
    lda en_clip_top,x           ; 4
    clc                         ; 2
    adc #PLAYFIELD_TOP_PMG_Y    ; 2
    sta en_draw_top,x           ; 5  vis_top_pmg
    jmp @have_clip              ; 3

@fully_clipped
    lda #0                      ; 2
    sta en_draw_len,x           ; 5
    sta en_draw_top,x           ; 5
    sta en_dirty,x              ; 5
    rts                         ; 6  Cost = 0

@have_clip
    ; --- 3. Resolve frame table index = espr_frame_base[spr] + en_anim_frame[x] ---
    ; zp_en_vbi_tmp2 holds src_off throughout; zp_en_vbi_tmp holds vis_len (1..192).
    ldy en_sprite,x             ; 4
    lda espr_frame_base,y       ; 4
    clc                         ; 2
    adc en_anim_frame,x         ; 4
    tay                         ; 2  Y = flat frame index (0..ENEMY_SPRITE_FRAME_COUNT-1)
    lda en_draw_len,x           ; 4
    sta zp_en_vbi_tmp           ; 3  zp_en_vbi_tmp = vis_len (1..192)

    ; Blit Plane 0 into P2 (slot == P2 or P2P3) or P3 (slot == P3)
    lda espr_frame_p0_lo,y      ; 4
    clc                         ; 2
    adc zp_en_vbi_tmp2          ; 3  + src_off
    sta zp_en_vbi_src           ; 3
    lda espr_frame_p0_hi,y      ; 4
    adc #0                      ; 2
    sta zp_en_vbi_src+1         ; 3

    lda en_slot,x               ; 4
    cmp #ENEMY_PLAYER_P3        ; 2
    beq @blit_p3_only           ; 2/3

    ; Save flat frame index Y on stack in case 4-color also needs Plane 1
    tya                         ; 2
    pha                         ; 3  Stack: [flat_frame_idx]

    ; Copy Plane 0 -> PMG_P2 ascending (Y = 0..vis_len-1, handles 1..192 lines)
    lda en_draw_top,x           ; 4
    tax                         ; 2  X = vis_top_pmg
    ldy #0                      ; 2
@copy_p2_loop
    lda (zp_en_vbi_src),y       ; 5
    sta PMG_P2,x                ; 5
    inx                         ; 2
    iny                         ; 2
    cpy zp_en_vbi_tmp           ; 3
    bne @copy_p2_loop           ; 2/3 (20 cyc/line)

    pla                         ; 4  A = flat_frame_idx
    tay                         ; 2  Y = flat_frame_idx
    ldx zp_en_vbi_idx           ; 3
    lda en_slot,x               ; 4
    cmp #ENEMY_PLAYER_P2P3      ; 2  4-color enemy also needs Plane 1 -> PMG_P3?
    bne @blit_done_2c           ; 2/3

    ; Copy Plane 1 -> PMG_P3 ascending
    lda espr_frame_p1_lo,y      ; 4
    clc                         ; 2
    adc zp_en_vbi_tmp2          ; 3  + src_off
    sta zp_en_vbi_src           ; 3
    lda espr_frame_p1_hi,y      ; 4
    adc #0                      ; 2
    sta zp_en_vbi_src+1         ; 3

    lda en_draw_top,x           ; 4
    tax                         ; 2
    ldy #0                      ; 2
@copy_p3_4c_loop
    lda (zp_en_vbi_src),y       ; 5
    sta PMG_P3,x                ; 5
    inx                         ; 2
    iny                         ; 2
    cpy zp_en_vbi_tmp           ; 3
    bne @copy_p3_4c_loop        ; 2/3

    ldx zp_en_vbi_idx           ; 3
    lda #0                      ; 2
    sta en_dirty,x              ; 5
    lda zp_en_vbi_tmp           ; 3  vis_len
    asl                         ; 2  Cost = 2 * vis_len (two planes)
    bcc @ret_cost               ; 2/3
    lda #$FF                    ; 2  Saturate cost on overflow
@ret_cost
    rts                         ; 6

@blit_p3_only
    lda en_draw_top,x           ; 4
    tax                         ; 2
    ldy #0                      ; 2
@copy_p3_2c_loop
    lda (zp_en_vbi_src),y       ; 5
    sta PMG_P3,x                ; 5
    inx                         ; 2
    iny                         ; 2
    cpy zp_en_vbi_tmp           ; 3
    bne @copy_p3_2c_loop        ; 2/3

    ldx zp_en_vbi_idx           ; 3
@blit_done_2c
    lda #0                      ; 2
    sta en_dirty,x              ; 5
    lda zp_en_vbi_tmp           ; 3  Cost = vis_len (1 plane)
    rts                         ; 6
    .else
    lda #0
    rts
    .endif
.endp

; ------------------------------------------------------------------------------
; enemies_vbi_blit — Budgeted VBI-only PMG blitter for dirty enemies.
;                    Called ONLY from game_vbi_deferred when zp_en_vbi_dirty != 0.
;                    Round-robins via zp_en_vbi_cursor; always blits at least 1
;                    dirty enemy per VBI so tall sprites never starve.
; ------------------------------------------------------------------------------
.proc enemies_vbi_blit
    .if ENEMY_COUNT > 0
    lda en_room_count           ; 4
    beq @clear_all              ; 2/3
    sta zp_en_vbi_rem           ; 3  Enemies left to inspect this VBI
    lda #ENEMY_VBI_LINE_BUDGET  ; 2
    sta zp_en_vbi_budget        ; 3
    lda zp_en_vbi_cursor        ; 3
    cmp en_room_count           ; 4
    bcc @idx_ok                 ; 2/3
    lda #0                      ; 2
@idx_ok
    sta zp_en_vbi_idx           ; 3

@loop
    ldx zp_en_vbi_idx           ; 3
    lda en_dirty,x              ; 4
    beq @next_enemy             ; 2/3

    ; Dead enemies only erase (fast; never defer so PMG clears on next VBI)
    lda en_alive,x              ; 4
    beq @do_blit                ; 2/3

    ; If budget was already consumed by an earlier enemy, check whether this one fits
    lda zp_en_vbi_budget        ; 3
    cmp #ENEMY_VBI_LINE_BUDGET  ; 2  First dirty enemy this VBI always runs
    beq @do_blit                ; 2/3
    ldy en_sprite,x             ; 4
    lda espr_height,y           ; 4
    ldy en_slot,x               ; 4
    cpy #ENEMY_PLAYER_P2P3      ; 2
    bne @chk_cost               ; 2/3
    asl                         ; 2  4c sprite costs 2*height
    bcs @defer                  ; 2/3
@chk_cost
    cmp zp_en_vbi_budget        ; 3  cost <= remaining budget?
    beq @do_blit                ; 2/3
    bcs @defer                  ; 2/3 cost > remaining budget -> defer to next VBI

@do_blit
    jsr _en_blit_one            ; 6+ Returns A = line cost
    sta zp_en_vbi_tmp           ; 3
    lda zp_en_vbi_budget        ; 3
    sec                         ; 2
    sbc zp_en_vbi_tmp           ; 3
    bcs @save_budget            ; 2/3
    lda #0                      ; 2  Saturate at 0
@save_budget
    sta zp_en_vbi_budget        ; 3

@next_enemy
    inc zp_en_vbi_idx           ; 5
    lda zp_en_vbi_idx           ; 3
    cmp en_room_count           ; 4
    bcc @no_wrap                ; 2/3
    lda #0                      ; 2
    sta zp_en_vbi_idx           ; 3
@no_wrap
    dec zp_en_vbi_rem           ; 5
    bne @loop                   ; 2/3

@clear_all
    lda #0                      ; 2
    sta zp_en_vbi_dirty         ; 3  All enemies clean
    sta zp_en_vbi_cursor        ; 3
    rts                         ; 6

@defer
    lda zp_en_vbi_idx           ; 3  Resume from this enemy next VBI
    sta zp_en_vbi_cursor        ; 3
    lda #1                      ; 2
    sta zp_en_vbi_dirty         ; 3  Keep dirty flag armed
    rts                         ; 6
    .else
    lda #0
    sta zp_en_vbi_dirty
    rts
    .endif
.endp

; ------------------------------------------------------------------------------
; enemies_init — Resets all enemy runtime state for room X, configures area
;                colors/HPOS, draws initial frame 0 into PMG_P2/P3, and enables
;                VBI blitting. Call while display DMA is blanked (after
;                room_setup_display so cur_row_style & cur_row_en_area are valid).
; Input:  X = room ID (1..ROOM_MAX_ID)
; ------------------------------------------------------------------------------
.proc enemies_init
    lda #0
    sta zp_en_vbi_active
    sta zp_en_vbi_dirty
    sta zp_en_vbi_cursor
    sta SIZEP2
    sta SIZEP3
    sta HPOSP2
    sta HPOSP3
    sta COLPM2
    sta COLPM3
    sta en_room_count
    sta en_area_count
    txa
    pha                         ; Save room_id across enemies_pmg_clear
    jsr enemies_pmg_clear
    pla
    tax                         ; X = room_id

    .if ENEMY_COUNT > 0
    ; Persistent death: killed enemies stay dead across room re-entry via enemy_dead_bits
    ; (cleared only on new playthrough in game_enter -> enemies_reset_dead).
    lda room_enemy_area_count,x
    sta en_area_count
    beq @no_areas
    ; Clear per-local-area DLI tables
    tay
    dey
    lda #0
@clr_area_tbl
    sta en_area_hpos2,y
    sta en_area_hpos3,y
    sta en_area_col2,y
    sta en_area_col3,y
    dey
    bpl @clr_area_tbl
@no_areas

    lda room_enemy_count,x
    sta en_room_count
    bne @has_enemies
    rts
@has_enemies
    lda room_enemy_area_start,x
    sta zp_en_tmp4              ; Room's base global area index
    lda room_enemy_start,x
    sta zp_en_gidx              ; Global enemy cursor
    lda #0
    sta zp_en_idx               ; Local enemy index 0..en_room_count-1

@init_loop
    ldx zp_en_gidx
    jsr enemy_is_dead           ; C = 1 if enemy was killed earlier in this playthrough
    bcc @init_alive

    ; Dead enemy: keep en_alive=0 and leave area HPOSP2/3 & PMG_P2/3 untouched (0)
    ldx zp_en_idx
    lda zp_en_gidx
    sta en_gidx,x
    lda #0
    sta en_alive,x
    sta en_dirty,x
    sta en_draw_top,x
    sta en_draw_len,x
    jmp @init_next

@init_alive
    ldx zp_en_idx
    ldy zp_en_gidx
    tya
    sta en_gidx,x
    lda enemy_sprite,y
    sta en_sprite,x
    sta zp_en_spr
    lda enemy_slot,y
    sta en_slot,x
    lda enemy_x,y
    sta en_x,x
    lda enemy_y,y
    sta en_y,x

    ; Local area index = enemy_area[gidx] - room_enemy_area_start[room]
    lda enemy_area,y
    pha                         ; Stack: [global_area]
    sec
    sbc zp_en_tmp4
    sta en_larea,x

    ; Populate area color table for owned player(s)
    tay                         ; Y = local area index
    lda en_slot,x
    beq @col_p2
    cmp #ENEMY_PLAYER_P3
    beq @col_p3
    ; 4-color: color0 -> P2, color1 -> P3
    ldx zp_en_gidx
    lda enemy_color0,x
    sta en_area_col2,y
    lda enemy_color1,x
    sta en_area_col3,y
    jmp @col_done
@col_p2
    ldx zp_en_gidx
    lda enemy_color0,x
    sta en_area_col2,y
    jmp @col_done
@col_p3
    ldx zp_en_gidx
    lda enemy_color0,x
    sta en_area_col3,y
@col_done

    ; Band geometry from global area index
    pla                         ; A = global_area
    tay
    ldx zp_en_idx
    lda earea_band_top,y
    sta en_band_top,x
    sta en_clip_top,x
    clc
    adc earea_band_h,y
    sta en_band_bot,x

    ; Check if touching predecessor area AND row style changes at first_row -> 1-scanline top guard
    lda earea_first_row,y
    beq @no_guard
    tay                         ; Y = first_row (1..23)
    lda cur_row_en_area-1,y
    bmi @no_guard               ; Previous row was gap ($FF) -> DLI uses PRE mode, no guard needed
    lda cur_row_style,y
    cmp cur_row_style-1,y
    beq @no_guard               ; Same style -> DLI uses ENEMY_ONLY (24 cyc), no guard needed
    inc en_clip_top,x           ; Touching + style change -> 1-scanline top guard eliminates scanline-0 tear
@no_guard

    ; en_max_y = max(0, band_h - espr_height[spr])
    lda en_band_bot,x
    sec
    sbc en_band_top,x           ; A = band_h
    ldy zp_en_spr
    sec
    sbc espr_height,y
    bcs @max_y_ok
    lda #0
@max_y_ok
    sta en_max_y,x

    ; Reset movement, pause, animation, alive flag, and draw tracking for surviving enemy
    lda #1
    sta en_alive,x
    lda #0
    sta en_sub,x
    sta en_phase,x
    sta en_pause_sec,x
    sta en_pause_tick,x
    sta en_anim_frame,x
    sta en_dirty,x
    sta en_draw_top,x
    sta en_draw_len,x

    ldy zp_en_spr
    lda espr_frame_dur,y
    sta en_anim_timer,x

    ldy zp_en_gidx
    lda enemy_strategy,y
    tay
    lda enemy_strat_dir0,y
    sta en_dir,x

    ; Sync live HPOS and draw initial frame 0 directly (display is blanked)
    jsr _en_sync_hpos
    lda zp_en_idx
    sta zp_en_vbi_idx
    jsr _en_blit_one

@init_next
    inc zp_en_gidx
    inc zp_en_idx
    lda zp_en_idx
    cmp en_room_count
    bcs @init_done
    jmp @init_loop

@init_done
    lda #1
    sta zp_en_vbi_active
    .endif
    rts
.endp

; ------------------------------------------------------------------------------
; _en_can_step — Tests whether a 1-px step in direction A is inside area bounds
;                AND does not overlap any blocked cell in room_block_map.
; Inputs:  A = direction (ENEMY_DIR_LEFT..DOWN = 1..4)
;          zp_en_idx = local enemy index, zp_en_spr = sprite ID
; Outputs: C = 1 if step allowed (zp_en_tmp = cand_x, zp_en_tmp2 = cand_y)
;          C = 0 if blocked by area border or room_block_map
; Clobbers: A, X, Y, zp_en_tmp, zp_en_tmp2, zp_en_tmp3, zp_en_tmp4, zp_room_*
; ------------------------------------------------------------------------------
.proc _en_can_step
    .if ENEMY_COUNT > 0
    ldx zp_en_idx
    cmp #ENEMY_DIR_LEFT
    beq @try_left
    cmp #ENEMY_DIR_RIGHT
    beq @try_right
    cmp #ENEMY_DIR_UP
    beq @try_up
    cmp #ENEMY_DIR_DOWN
    beq @try_down
@blocked
    clc
    rts

@try_left
    lda en_x,x
    beq @blocked                ; At left border x == 0
    sec
    sbc #1
    sta zp_en_tmp               ; cand_x
    lda en_y,x
    sta zp_en_tmp2              ; cand_y
    jmp @check_cells

@try_right
    lda en_x,x
    cmp #ENEMY_MAX_X_CC
    bcs @blocked                ; At right border x >= 152
    clc
    adc #1
    sta zp_en_tmp
    lda en_y,x
    sta zp_en_tmp2
    jmp @check_cells

@try_up
    lda en_y,x
    cmp en_max_y,x
    bcs @blocked                ; At top border y >= max(0, band_h - spr_h)
    clc
    adc #1
    sta zp_en_tmp2
    lda en_x,x
    sta zp_en_tmp
    jmp @check_cells

@try_down
    lda en_y,x
    beq @blocked                ; At bottom border y == 0
    sec
    sbc #1
    sta zp_en_tmp2
    lda en_x,x
    sta zp_en_tmp

@check_cells
    ; Compute vertical cell span [row_top..row_bot] for full sprite box clipped to band
    ; pf_bot_excl = en_band_bot[x] - cand_y
    ; pf_bot_incl = pf_bot_excl - 1 -> row_bot = pf_bot_incl >> 3
    lda en_band_bot,x
    sec
    sbc zp_en_tmp2              ; A = pf_bot_excl (1..192)
    pha                         ; Stack: [pf_bot_excl]
    sec
    sbc #1                      ; A = pf_bot_incl (0..191)
    lsr
    lsr
    lsr
    sta zp_en_tmp4              ; zp_en_tmp4 = row_bot (0..23)

    ; avail = pf_bot_excl - en_band_top[x]; if spr_h <= avail: pf_top = pf_bot_excl - spr_h else band_top
    pla                         ; A = pf_bot_excl
    pha                         ; Keep pf_bot_excl on stack
    sec
    sbc en_band_top,x           ; A = avail
    sta zp_en_tmp3
    ldy zp_en_spr
    lda espr_height,y           ; A = spr_h
    cmp zp_en_tmp3
    beq @top_unclipped
    bcs @top_clamped
@top_unclipped
    sta zp_en_tmp3              ; spr_h
    pla                         ; pf_bot_excl
    sec
    sbc zp_en_tmp3              ; A = pf_top_incl
    jmp @calc_row_top
@top_clamped
    pla                         ; Discard pf_bot_excl
    lda en_band_top,x           ; A = band_top
@calc_row_top
    lsr
    lsr
    lsr
    pha                         ; Stack: [row_top]

    ; Compute horizontal cell span [col_left..col_right]
    lda zp_en_tmp               ; cand_x
    clc
    adc #(ENEMY_SPRITE_WIDTH_CC - 1)
    lsr
    lsr
    pha                         ; Stack: [row_top, col_right]
    lda zp_en_tmp
    lsr
    lsr
    sta zp_en_tmp3              ; zp_en_tmp3 = cur_col (starts at col_left)

@col_loop
    pla                         ; A = col_right
    tax                         ; X = col_right
    pla                         ; A = row_top
    pha                         ; Restore row_top
    tay                         ; Y = row_top
    txa
    pha                         ; Restore col_right (Stack: [row_top, col_right])
    tya                         ; A = row_top
    ldx zp_en_tmp3              ; X = cur_col
    ldy zp_en_tmp4              ; Y = row_bot
    jsr col_range_blocked       ; C = 1 if any cell in [row_top..row_bot] at cur_col is blocked
    bcs @pop2_blocked

    pla                         ; A = col_right
    cmp zp_en_tmp3              ; cur_col == col_right?
    beq @pop1_ok
    bcc @pop1_ok
    pha                         ; Push col_right back
    inc zp_en_tmp3
    bne @col_loop               ; Unconditional (cur_col >= 1)

@pop1_ok
    pla                         ; Discard row_top
    sec                         ; C = 1 (step allowed!)
    rts

@pop2_blocked
    pla                         ; Discard col_right
    pla                         ; Discard row_top
    clc                         ; C = 0 (blocked)
    rts
    .else
    clc
    rts
    .endif
.endp

; ------------------------------------------------------------------------------
; _en_set_frame_zero — Forces enemy animation to frame 0 (marks dirty if changed)
; Input:  zp_en_idx, zp_en_spr | Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc _en_set_frame_zero
    .if ENEMY_COUNT > 0
    ldx zp_en_idx
    ldy zp_en_spr
    lda espr_frame_dur,y
    sta en_anim_timer,x
    lda en_anim_frame,x
    beq @already_zero
    lda #0
    sta en_anim_frame,x
    lda #1
    sta en_dirty,x
    sta zp_en_vbi_dirty
@already_zero
    .endif
    rts
.endp

; ------------------------------------------------------------------------------
; _en_tick_anim — Advances moving enemy animation by 1 PAL tick
; Input:  zp_en_idx, zp_en_spr | Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc _en_tick_anim
    .if ENEMY_COUNT > 0
    ldx zp_en_idx
    ldy zp_en_spr
    lda espr_frame_count,y
    cmp #2
    bcc @done                   ; Single-frame sprite never cycles
    dec en_anim_timer,x
    bne @done
    lda espr_frame_dur,y
    sta en_anim_timer,x
    lda en_anim_frame,x
    clc
    adc #1
    cmp espr_frame_count,y
    bcc @store_frame
    lda espr_loop,y
    beq @done                   ; Non-looping: clamp at last frame (no change)
    lda #0                      ; Looping: wrap to frame 0
@store_frame
    sta en_anim_frame,x
    lda #1
    sta en_dirty,x
    sta zp_en_vbi_dirty
@done
    .endif
    rts
.endp

; ------------------------------------------------------------------------------
; _en_pick_random_dir — Uniformly picks a direction among {L, R, U, D} allowing
;                       >= 1 step; if none, sets 1-second retry pause & frame 0.
; Input:  zp_en_idx, zp_en_spr
; Output: Updates en_dir[idx] (and en_pause_sec/tick if trapped)
; ------------------------------------------------------------------------------
.proc _en_pick_random_dir
    .if ENEMY_COUNT > 0
    lda #0
    sta zp_en_mask              ; Valid direction count (0..4)

    ; Probe directions 1..4 (LEFT, RIGHT, UP, DOWN)
    lda #ENEMY_DIR_LEFT
    jsr _en_can_step
    bcc @chk_r
    ldy zp_en_mask
    lda #ENEMY_DIR_LEFT
    sta en_valid_dirs,y
    inc zp_en_mask
@chk_r
    lda #ENEMY_DIR_RIGHT
    jsr _en_can_step
    bcc @chk_u
    ldy zp_en_mask
    lda #ENEMY_DIR_RIGHT
    sta en_valid_dirs,y
    inc zp_en_mask
@chk_u
    lda #ENEMY_DIR_UP
    jsr _en_can_step
    bcc @chk_d
    ldy zp_en_mask
    lda #ENEMY_DIR_UP
    sta en_valid_dirs,y
    inc zp_en_mask
@chk_d
    lda #ENEMY_DIR_DOWN
    jsr _en_can_step
    bcc @have_list
    ldy zp_en_mask
    lda #ENEMY_DIR_DOWN
    sta en_valid_dirs,y
    inc zp_en_mask

@have_list
    lda zp_en_mask
    bne @some_valid

    ; Trapped on all 4 sides -> stand still at frame 0, retry after 1 s (50 ticks)
    ldx zp_en_idx
    lda #ENEMY_DIR_NONE
    sta en_dir,x
    lda #1
    sta en_pause_sec,x
    lda #ANIM_PAL_HZ
    sta en_pause_tick,x
    jmp _en_set_frame_zero

@some_valid
    cmp #1
    bne @chk_2
    lda #0                      ; Only 1 valid direction -> index 0
    beq @pick_idx
@chk_2
    cmp #2
    bne @chk_4
    jsr en_rng_next
    and #$01                    ; Exact uniform 0..1
    jmp @pick_idx
@chk_4
    cmp #4
    bne @pick_3
    jsr en_rng_next
    and #$03                    ; Exact uniform 0..3
    jmp @pick_idx

@pick_3
    ; Exact uniform 0..2 via rejection sampling on 2 bits (bounded by ENEMY_RNG_RETRY_CAP)
    lda #ENEMY_RNG_RETRY_CAP
    sta zp_en_tmp4
@rej_loop
    jsr en_rng_next
    and #$03
    cmp #3
    bcc @pick_idx               ; 0, 1, or 2 accepted
    dec zp_en_tmp4
    bne @rej_loop
    lda #0                      ; Safety fallback if RNG is stuck returning 3

@pick_idx
    tay
    lda en_valid_dirs,y
    ldx zp_en_idx
    sta en_dir,x
    .endif
    rts
.endp

; ------------------------------------------------------------------------------
; _en_start_next_phase — Advances local enemy zp_en_idx to its next phase
; Input:  zp_en_idx, zp_en_gidx, zp_en_spr
; ------------------------------------------------------------------------------
.proc _en_start_next_phase
    .if ENEMY_COUNT > 0
    ldy zp_en_gidx
    lda enemy_strategy,y
    cmp #ENEMY_STRAT_RANDOM
    beq @next_random
    cmp #ENEMY_STRAT_NONE
    beq @stay_none

    ; Alternating strategies (LR, RL, UD, DU): toggle phase 0 <-> 1
    ldx zp_en_idx
    tay                         ; Y = strategy_id
    lda en_phase,x
    eor #$01
    sta en_phase,x
    bne @use_dir1
    lda enemy_strat_dir0,y
    sta en_dir,x
    rts
@use_dir1
    lda enemy_strat_dir1,y
    sta en_dir,x
    rts

@stay_none
    ldx zp_en_idx
    lda #ENEMY_DIR_NONE
    sta en_dir,x
    rts

@next_random
    jmp _en_pick_random_dir
    .else
    rts
    .endif
.endp

; ------------------------------------------------------------------------------
; enemies_update — Updates all active enemies in current room (once per frame).
;                  Horizontal moves update en_area_hpos2/3 directly (no PMG write).
;                  Vertical moves and animation frame changes set en_dirty and
;                  zp_en_vbi_dirty so game_vbi_deferred blits PMG_P2/P3 in VBI.
; ------------------------------------------------------------------------------
.proc enemies_update
    .if ENEMY_COUNT > 0
    lda en_room_count
    bne @has_enemies
    rts
@has_enemies
    lda #0
    sta zp_en_idx

@enemy_loop
    ldx zp_en_idx
    lda en_alive,x
    bne @enemy_alive
    jmp @next_enemy
@enemy_alive
    lda en_gidx,x
    sta zp_en_gidx
    lda en_sprite,x
    sta zp_en_spr

    ldy zp_en_gidx
    lda enemy_strategy,y
    cmp #ENEMY_STRAT_NONE
    bne @not_none
    ; Standing still: keep frame 0
    jsr _en_set_frame_zero
    jmp @next_enemy

@not_none
    ; 1. Handle active pause / retry countdown (50 ticks/s)
    lda en_pause_sec,x
    beq @not_paused
    jsr _en_set_frame_zero      ; Frame 0 while paused
    ldx zp_en_idx
    dec en_pause_tick,x
    beq @sec_tick
    jmp @next_enemy
@sec_tick
    dec en_pause_sec,x
    bne @reload_sec
    ; Pause completed -> select next phase direction (moves starting next frame)
    jsr _en_start_next_phase
    jmp @next_enemy
@reload_sec
    lda #ANIM_PAL_HZ
    sta en_pause_tick,x
    jmp @next_enemy

@not_paused
    ; 2. First frame of RANDOM strategy on room entry picks valid direction immediately
    lda en_dir,x
    bne @have_dir
    jsr _en_pick_random_dir
    ldx zp_en_idx
    lda en_dir,x
    bne @have_dir
    jmp @next_enemy             ; Trapped -> already entered 1 s retry wait

@have_dir
    ; 3. 8.8 fixed-point speed accumulator
    ldy zp_en_gidx
    lda enemy_speed,y
    tay
    clc
    lda en_sub,x
    adc enemy_speed_lo,y
    sta en_sub,x
    lda enemy_speed_hi,y
    adc #0
    sta zp_en_step_cnt          ; Integer steps to attempt this frame (0..2)

    lda #0
    sta zp_en_moved
    lda zp_en_step_cnt
    beq @after_steps            ; 0 px this frame (slow subpixel), still moving -> tick anim

@step_loop
    ldx zp_en_idx
    lda en_dir,x
    jsr _en_can_step
    bcc @phase_ended            ; Blocked by object or area border -> phase ends

    ; Commit 1-px step
    ldx zp_en_idx
    lda zp_en_tmp
    sta en_x,x
    lda zp_en_tmp2
    sta en_y,x
    lda #1
    sta zp_en_moved

    ; Horizontal move -> update DLI HPOS table only (zero PMG RAM writes)
    ; Vertical move   -> mark dirty for VBI PMG blit
    lda en_dir,x
    cmp #ENEMY_DIR_UP
    bcs @moved_vert
    jsr _en_sync_hpos
    jmp @step_next
@moved_vert
    lda #1
    sta en_dirty,x
    sta zp_en_vbi_dirty

@step_next
    dec zp_en_step_cnt
    bne @step_loop
    jmp @after_steps

@phase_ended
    ; Clear subpixel accumulator so next phase begins cleanly
    ldx zp_en_idx
    lda #0
    sta en_sub,x

    ; Check configured pause (0 = immediate next phase, >0 = wait pause seconds)
    ldy zp_en_gidx
    lda enemy_pause,y
    beq @no_pause
    sta en_pause_sec,x
    lda #ANIM_PAL_HZ
    sta en_pause_tick,x
    ldy zp_en_gidx
    lda enemy_strategy,y
    cmp #ENEMY_STRAT_RANDOM
    bne @pause_frame0
    lda #ENEMY_DIR_NONE
    sta en_dir,x
@pause_frame0
    jsr _en_set_frame_zero
    ; HOOK: enemy phase-end / pause sound effect (out of scope)
    jmp @next_enemy

@no_pause
    jsr _en_start_next_phase
    ; If random strategy got trapped inside _en_start_next_phase, pause_sec != 0 -> skip anim
    ldx zp_en_idx
    lda en_pause_sec,x
    bne @next_enemy

@after_steps
    ; 4. Tick animation while moving in active phase
    jsr _en_tick_anim

@next_enemy
    inc zp_en_idx
    lda zp_en_idx
    cmp en_room_count
    bcs @done
    jmp @enemy_loop
@done
    .endif
    rts
.endp

; ------------------------------------------------------------------------------
; enemy_kill — Marks local enemy X dead, persists killed bit in enemy_dead_bits
;              for the rest of this playthrough, hides its area HPOSP2/3 slot(s)
;              immediately, and schedules VBI erasure of its PMG_P2/P3 strip.
;              For 4-color enemies (ENEMY_PLAYER_P2P3), clears BOTH P2 and P3.
;              Dead state persists across room re-entry and resets only on a
;              new playthrough (game_enter -> enemies_reset_dead).
; Input:  X = local enemy index (0..en_room_count-1)
; Clobbers: A, Y | Preserves: X
; ------------------------------------------------------------------------------
.proc enemy_kill
    .if ENEMY_COUNT > 0
    lda #0                      ; 2  (2)
    sta en_alive,x              ; 5  (7)  Mark enemy dead in current room
    txa                         ; 2  (9)  Preserve local enemy index across bitmap update
    pha                         ; 3  (12)
    lda en_gidx,x               ; 4  (16) Global enemy index (0..ENEMY_COUNT-1)
    tax                         ; 2  (18)
    jsr enemy_mark_dead         ; 6+      Persist killed bit in enemy_dead_bits
    pla                         ; 4
    tax                         ; 2       Restore X = local enemy index
    ldy en_larea,x              ; 4       Y = local area index
    lda en_slot,x               ; 4  (15) 0=P2, 1=P3, 2=P2+P3 (4c)
    beq @clr_p2                 ; 2/3(17/18)
    cmp #ENEMY_PLAYER_P3        ; 2  (19)
    beq @clr_p3                 ; 2/3(21/22)
    ; 4-color enemy: clear both P2 and P3 HPOS in area table
    lda #0                      ; 2  (23)
    sta en_area_hpos2,y         ; 5  (28)
    sta en_area_hpos3,y         ; 5  (33)
    beq @mark_erase             ; 3  (36) Unconditional
@clr_p2
    lda #0                      ; 2
    sta en_area_hpos2,y         ; 5
    beq @mark_erase             ; 3  Unconditional
@clr_p3
    lda #0                      ; 2
    sta en_area_hpos3,y         ; 5
@mark_erase
    lda #1                      ; 2
    sta en_dirty,x              ; 5  Schedule VBI _en_blit_one erase-only pass
    sta zp_en_vbi_dirty         ; 3  Arm VBI enemy blitter
    ; HOOK: on-enemy-killed (future score / death SFX / particle FX; X = local enemy idx)
    .endif
    rts                         ; 6
.endp
