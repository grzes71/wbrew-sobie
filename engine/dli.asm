; ==============================================================================
; ENGINE/DLI.ASM — Display List Interrupt & VBLANK Handlers
; ==============================================================================

; ------------------------------------------------------------------------------
; title_dli_handler — Switches CHBASE & 5th-player HPOSM0..3 before each Mode 4 row
; Triggered before every Mode 4 row (0..23): once on 3rd DL_BLANK8, then rows 0..22
; ------------------------------------------------------------------------------
.proc title_dli_handler
    pha                         ; 3  (3)  Save A
    txa                         ; 2  (5)
    pha                         ; 3  (8)  Save X

    ldx zp_dli_idx              ; 3  (11) Current DLI row index (0..TITLE_DLI_COUNT-1)
    lda title_dli_chbase,x      ; 4  (15) Fetch high byte of charset for row X
    sta WSYNC                   ; 4  (19) Synchronize to horizontal blank before scanline 0
    sta CHBASE                  ; 4  (23) Commit charset base for row X before badline DMA

    lda p5_row_x,x              ; 4  (27) Fetch wave X position for row X (during blank scanline 0 of PMG)
    sta HPOSM0                  ; 4  (31) Missile 0 at X
    clc                         ; 2  (33)
    adc #2                      ; 2  (35)
    sta HPOSM1                  ; 4  (39) Missile 1 at X+2
    adc #2                      ; 2  (41)
    sta HPOSM2                  ; 4  (45) Missile 2 at X+4
    adc #2                      ; 2  (47)
    sta HPOSM3                  ; 4  (51) Missile 3 at X+6

    inx                         ; 2  (53) Advance DLI row index
    cpx #TITLE_DLI_COUNT        ; 2  (55) Reached end of frame's DLI list (24)?
    bcc @save_idx               ; 2/3(57/58)
    ldx #0                      ; 2  (59) Wrap index back to 0
@save_idx
    stx zp_dli_idx              ; 3  (62) Store updated DLI index

    pla                         ; 4  (66) Restore X
    tax                         ; 2  (68)
    pla                         ; 4  (72) Restore A
    rti                         ; 6  (78) Return from interrupt
.endp

; ------------------------------------------------------------------------------
; title_vbi_deferred — Resets DLI zone index and top-of-screen CHBASE every VBI
; ------------------------------------------------------------------------------
.proc title_vbi_deferred
    lda #0                      ; 2  (2)
    sta zp_dli_idx              ; 3  (5)  Reset DLI transition index to band 0
    lda #>title_charset_0       ; 2  (7)
    sta CHBAS                   ; 4  (11) Ensure OS shadow holds top charset
    sta CHBASE                  ; 4  (15) Ensure hardware CHBASE starts at charset 0
    jmp XITVBV                  ; 3  (18) Exit OS Deferred VBI
.endp

; --- Merged Room Style, Enemy Band & Bullet Strip DLI Mode Codes (room_dli_flags,x) ---
DLI_MODE_STYLE_ONLY     = $00   ; Playfield style switch only (fast path: pre=38, post=40)
DLI_MODE_ENEMY_ONLY     = $01   ; Enemy band switch only (24 cyc post-WSYNC, or 8 cyc off)
DLI_MODE_STYLE_EN_PRE   = $02   ; Style + enemy band START from gap/status (PMG pre-WSYNC)
DLI_MODE_STYLE_EN_POST  = $03   ; Style + enemy band END or touching handover (PMG post-style)
DLI_MODE_BULLET_ONLY    = $04   ; Red bullet 2-scanline 5th-player strip only (no style/enemy change)
DLI_FLAG_BULLET         = $80   ; Bit 7: target row starts with a 2-scanline red bullet strip
DLI_MODE_MASK           = $7F   ; Lower 7 bits = base DLI mode ($00..$04)

    .ifndef BULLET_COLOR
BULLET_COLOR            = $36   ; Fallback for standalone test harnesses
    .endif

; ------------------------------------------------------------------------------
; room_dli_handler — Switches CHBASE, 5 GTIA playfield/background colors, and
;                    per-area enemy PMG P2/P3 HPOS/COLPM registers.
; Triggered on scanline 7 of:
;   - DLI #0: ANTIC Mode 2 status line -> STA WSYNC releases into DL_BLANK1
;   - DLI #1..K: room Mode 4 rows preceding a row-style or enemy-band boundary
; ------------------------------------------------------------------------------
.proc room_dli_handler
    pha                         ; 3  (3)  Save A
    txa                         ; 2  (5)
    pha                         ; 3  (8)  Save X
    tya                         ; 2  (10)
    pha                         ; 3  (13) Save Y

    ldx zp_dli_idx              ; 3  (16) Current DLI transition index (0..room_dli_count-1)
    .ifdef ENEMY_RAM_START
    lda room_dli_flags,x        ; 4  (20) 0 = style-only fast path
    .ifdef BULLET_RAM_START
    bmi @has_bullet             ; 2/3(22/23) Bit 7 set -> red bullet 2-scanline strip (fast path!)
    .endif
    bne @has_enemy              ; 2/3(24/25)
    .endif

@do_style
    ldy room_dli_style,x        ; 4  (26) Target style ID for next row
    lda style_chbase,y          ; 4  (30) Preload CHBASE before WSYNC
    ldx style_colbk,y           ; 4  (34) Preload COLBK before WSYNC

    sta WSYNC                   ; 4  (38) Wait for horizontal blank at end of scanline 7
    sta CHBASE                  ; 4  (4)  Commit charset base (scanline 7 HBlank)
    stx COLBK                   ; 4  (8)  Commit background color (scanline 7 HBlank)
    lda style_colpf1,y          ; 4  (12)
    sta COLPF1                  ; 4  (16) Commit COLPF1 (before pixel 0)
    lda style_colpf2,y          ; 4  (20)
    sta COLPF2                  ; 4  (24) Commit COLPF2 (before pixel 0)
    lda style_colpf0,y          ; 4  (28)
    sta COLPF0                  ; 4  (32) Commit COLPF0
    lda style_colpf3,y          ; 4  (36)
    sta COLPF3                  ; 4  (40) Commit COLPF3

@advance_idx
    ldx zp_dli_idx              ; 3  (43) Advance DLI transition index
    inx                         ; 2  (45)
    cpx room_dli_count          ; 4  (49) Reached last DLI transition in frame?
    bcc @save_idx               ; 2/3(51/52)
    ldx #0                      ; 2  (53) Wrap index back to 0
@save_idx
    stx zp_dli_idx              ; 3  (56) Store updated DLI index

    pla                         ; 4  (60) Restore Y
    tay                         ; 2  (62)
    pla                         ; 4  (66) Restore X
    tax                         ; 2  (68)
    pla                         ; 4  (72) Restore A
    rti                         ; 6  (78) Return from interrupt

    .ifdef ENEMY_RAM_START
    .ifdef BULLET_RAM_START
; --- Red Bullet 2-Scanline 5th-Player Strip Fast Path (bit 7 set) ---
; Placed directly after @advance_idx so `bmi @has_bullet` is in branch range and
; DLI_MODE_BULLET_ONLY reaches WSYNC at cycle 39 (matching @do_style's 38 cyc).
@has_bullet
    cmp #(DLI_MODE_BULLET_ONLY | DLI_FLAG_BULLET) ; 2 (25)
    bne @bul_complex            ; 2/3(27/28)
    ldy room_dli_style,x        ; 4  (31) Target row style (for COLPF3 restore)
    lda #(GAME_PRIOR | $10)     ; 2  (33) 5th player ON
    ldx #BULLET_COLOR           ; 2  (35) Bright laser red
    sta WSYNC                   ; 4  (39) Sync to scanline 0 HBlank (well before end of scanline 7!)
    sta PRIOR                   ; 4  (4)  5th player ON before pixel 0
    stx COLPF3                  ; 4  (8)  Red bullet color before pixel 0
    sta WSYNC                   ; 4  (12) End of scanline 0 (bullet line 0 drawn)
    lda #GAME_PRIOR             ; 2  (2)  Scanline 1: preload normal PRIOR
    ldx style_colpf3,y          ; 4  (6)  Preload row's normal COLPF3
    sta WSYNC                   ; 4  (10) End of scanline 1 (bullet line 1 drawn)
    sta PRIOR                   ; 4  (4)  Scanline 2 HBlank: 5th player OFF
    stx COLPF3                  ; 4  (8)  Restore row's normal COLPF3
    jmp @advance_idx            ; 3

@bul_complex
    jmp @bul_complex_far        ; 3  Style/enemy + bullet combined paths
    .endif

@has_enemy
    cmp #DLI_MODE_STYLE_EN_PRE  ; 2  (27) Style + enemy band start from gap/status?
    bne @chk_en_only            ; 2/3(27/28)
    ; Previous scanline 7 is gap/status (PMG_P2/P3 == $00), so commit enemy regs pre-WSYNC
    ldy room_dli_en_area,x      ; 4  (31) Local area index (0..en_area_count-1)
    lda en_area_hpos2,y         ; 4  (35)
    sta HPOSP2                  ; 4  (39)
    lda en_area_hpos3,y         ; 4  (43)
    sta HPOSP3                  ; 4  (47)
    lda en_area_col2,y          ; 4  (51)
    sta COLPM2                  ; 4  (55)
    lda en_area_col3,y          ; 4  (59)
    sta COLPM3                  ; 4  (63)
    jmp @do_style               ; 3  (66) +16 cyc to WSYNC = 82 cyc < 100 on scanline 7

@chk_en_only
    cmp #DLI_MODE_ENEMY_ONLY    ; 2  (30) Enemy band switch only (no style change)?
    bne @style_en_post          ; 2/3(32/33)
    ldy room_dli_en_area,x      ; 4  (36)
    bmi @en_only_off            ; 2/3(38/39) $FF = band end -> disable P2/P3
    lda en_area_hpos2,y         ; 4  (42) Preload P2 HPOS
    ldx en_area_hpos3,y         ; 4  (46) Preload P3 HPOS
    sta WSYNC                   ; 4  (50) Sync to scanline 7 HBlank
    sta HPOSP2                  ; 4  (4)  Commit P2 X before pixel 0
    stx HPOSP3                  ; 4  (8)  Commit P3 X before pixel 0
    lda en_area_col2,y          ; 4  (12)
    sta COLPM2                  ; 4  (16) Commit P2 color before pixel 0
    lda en_area_col3,y          ; 4  (20)
    sta COLPM3                  ; 4  (24) Commit P3 color before pixel 0 (<= 26 badline HBlank)
    jmp @advance_idx            ; 3
@en_only_off
    lda #0                      ; 2  (41)
    sta WSYNC                   ; 4  (45)
    sta HPOSP2                  ; 4  (4)  Hide P2 off-screen
    sta HPOSP3                  ; 4  (8)  Hide P3 off-screen
    jmp @advance_idx            ; 3

@style_en_post
    ; Both style AND band end / touching handover: commit playfield style first, then P2/P3.
    ; Band end has PMG_P2/P3 == $00 on scanline 0; touching+style has 1-scanline top guard.
    ldy room_dli_style,x        ; 4  (37)
    lda style_chbase,y          ; 4  (41)
    ldx style_colbk,y           ; 4  (45)
    sta WSYNC                   ; 4  (49)
    sta CHBASE                  ; 4  (4)
    stx COLBK                   ; 4  (8)
    lda style_colpf1,y          ; 4  (12)
    sta COLPF1                  ; 4  (16)
    lda style_colpf2,y          ; 4  (20)
    sta COLPF2                  ; 4  (24)
    lda style_colpf0,y          ; 4  (28)
    sta COLPF0                  ; 4  (32)
    lda style_colpf3,y          ; 4  (36)
    sta COLPF3                  ; 4  (40)

    ldx zp_dli_idx              ; 3  (43)
    ldy room_dli_en_area,x      ; 4  (47)
    bmi @post_off               ; 2/3(49/50)
    lda en_area_hpos2,y         ; 4  (53)
    sta HPOSP2                  ; 4  (57)
    lda en_area_hpos3,y         ; 4  (61)
    sta HPOSP3                  ; 4  (65)
    lda en_area_col2,y          ; 4  (69)
    sta COLPM2                  ; 4  (73)
    lda en_area_col3,y          ; 4  (77)
    sta COLPM3                  ; 4  (81) Finishes well before scanline 1
    jmp @advance_idx            ; 3
@post_off
    lda #0                      ; 2  (52)
    sta HPOSP2                  ; 4  (56)
    sta HPOSP3                  ; 4  (60)
    jmp @advance_idx            ; 3

    .ifdef BULLET_RAM_START
; --- Combined Style/Enemy + Red Bullet 2-Scanline Strip Paths ---
@bul_complex_far
    and #DLI_MODE_MASK          ; 2  Strip bit 7 -> base mode (0..3)
@bul_chk_pre
    cmp #DLI_MODE_STYLE_EN_PRE  ; 2  Style + enemy band start + bullet?
    bne @bul_chk_style          ; 2/3
    ldy room_dli_en_area,x      ; 4  Commit enemy regs pre-WSYNC (prev line is gap/status)
    lda en_area_hpos2,y         ; 4
    sta HPOSP2                  ; 4
    lda en_area_hpos3,y         ; 4
    sta HPOSP3                  ; 4
    lda en_area_col2,y          ; 4
    sta COLPM2                  ; 4
    lda en_area_col3,y          ; 4
    sta COLPM3                  ; 4
    jmp @bul_do_style           ; 3

@bul_chk_style
    cmp #DLI_MODE_STYLE_ONLY    ; 2  Style-only + bullet?
    bne @bul_chk_en_only        ; 2/3

@bul_do_style
    lda #(GAME_PRIOR | $10)     ; 2  5th player ON pre-WSYNC
    sta PRIOR                   ; 4
    ldy room_dli_style,x        ; 4
    lda style_chbase,y          ; 4
    ldx style_colbk,y           ; 4
    sta WSYNC                   ; 4  Sync to scanline 0 HBlank
    sta CHBASE                  ; 4  (4)
    stx COLBK                   ; 4  (8)
    lda #BULLET_COLOR           ; 2  (10)
    sta COLPF3                  ; 4  (14) Red bullet color BEFORE pixel 0
    lda style_colpf1,y          ; 4  (18)
    sta COLPF1                  ; 4  (22)
    lda style_colpf2,y          ; 4  (26)
    sta COLPF2                  ; 4  (30)
    lda style_colpf0,y          ; 4  (34)
    sta COLPF0                  ; 4  (38) Badline (>28 cyc) -> now on scanline 1
    lda #GAME_PRIOR             ; 2
    ldx style_colpf3,y          ; 4
    sta WSYNC                   ; 4  End of scanline 1 (bullet line 1 drawn)
    sta PRIOR                   ; 4  (4)  Scanline 2 HBlank: 5th player OFF
    stx COLPF3                  ; 4  (8)  Restore row's normal COLPF3
    jmp @advance_idx            ; 3

@bul_chk_en_only
    cmp #DLI_MODE_ENEMY_ONLY    ; 2  Enemy-only + bullet?
    bne @bul_style_en_post      ; 2/3
    lda #(GAME_PRIOR | $10)     ; 2  5th player ON pre-WSYNC
    sta PRIOR                   ; 4
    ldy room_dli_en_area,x      ; 4
    bmi @bul_en_only_off        ; 2/3 $FF = band end
    lda en_area_hpos2,y         ; 4
    ldx en_area_hpos3,y         ; 4
    sta WSYNC                   ; 4  Sync to scanline 0 HBlank
    sta HPOSP2                  ; 4  (4)
    stx HPOSP3                  ; 4  (8)
    lda #BULLET_COLOR           ; 2  (10)
    sta COLPF3                  ; 4  (14) Red bullet color BEFORE pixel 0
    lda en_area_col2,y          ; 4  (18)
    sta COLPM2                  ; 4  (22)
    lda en_area_col3,y          ; 4  (26)
    sta COLPM3                  ; 4  (30) Badline (>28 cyc) -> now on scanline 1
    ldx zp_dli_idx              ; 3
    ldy room_dli_style,x        ; 4
    lda #GAME_PRIOR             ; 2
    ldx style_colpf3,y          ; 4
    sta WSYNC                   ; 4  End of scanline 1 (bullet line 1 drawn)
    sta PRIOR                   ; 4  (4)  Scanline 2 HBlank: 5th player OFF
    stx COLPF3                  ; 4  (8)  Restore row's normal COLPF3
    jmp @advance_idx            ; 3

@bul_en_only_off
    ldy room_dli_style,x        ; 4  Row style (for COLPF3 restore)
    lda #0                      ; 2
    ldx #BULLET_COLOR           ; 2
    sta WSYNC                   ; 4  Sync to scanline 0 HBlank
    sta HPOSP2                  ; 4  (4)
    sta HPOSP3                  ; 4  (8)
    stx COLPF3                  ; 4  (12) Still on scanline 0 (<28 cyc)
    sta WSYNC                   ; 4  (16) End of scanline 0 (bullet line 0 drawn)
    lda #GAME_PRIOR             ; 2
    ldx style_colpf3,y          ; 4
    sta WSYNC                   ; 4  End of scanline 1 (bullet line 1 drawn)
    sta PRIOR                   ; 4  (4)  Scanline 2 HBlank: 5th player OFF
    stx COLPF3                  ; 4  (8)  Restore row's normal COLPF3
    jmp @advance_idx            ; 3

@bul_style_en_post
    ; Style + enemy band end/handover + bullet
    lda #(GAME_PRIOR | $10)     ; 2  5th player ON pre-WSYNC
    sta PRIOR                   ; 4
    ldy room_dli_style,x        ; 4
    lda style_chbase,y          ; 4
    ldx style_colbk,y           ; 4
    sta WSYNC                   ; 4  Sync to scanline 0 HBlank
    sta CHBASE                  ; 4  (4)
    stx COLBK                   ; 4  (8)
    lda #BULLET_COLOR           ; 2  (10)
    sta COLPF3                  ; 4  (14) Red bullet color BEFORE pixel 0
    lda style_colpf1,y          ; 4  (18)
    sta COLPF1                  ; 4  (22)
    lda style_colpf2,y          ; 4  (26)
    sta COLPF2                  ; 4  (30)
    lda style_colpf0,y          ; 4  (34)
    sta COLPF0                  ; 4  (38) On scanline 1

    ldx zp_dli_idx              ; 3  (41)
    ldy room_dli_en_area,x      ; 4  (45)
    bmi @bul_post_off           ; 2/3(47/48)
    lda en_area_hpos2,y         ; 4  (51)
    sta HPOSP2                  ; 4  (55)
    lda en_area_hpos3,y         ; 4  (59)
    sta HPOSP3                  ; 4  (63)
    lda en_area_col2,y          ; 4  (67)
    sta COLPM2                  ; 4  (71)
    lda en_area_col3,y          ; 4  (75)
    sta COLPM3                  ; 4  (79) Still on scanline 1 (<88 cyc)
@bul_post_restore
    sta WSYNC                   ; 4  (83) End of scanline 1 (bullet line 1 drawn)
    lda #GAME_PRIOR             ; 2  (2)  Scanline 2 HBlank: 5th player OFF
    sta PRIOR                   ; 4  (6)
    ldy room_dli_style,x        ; 4  (10) X still holds zp_dli_idx
    lda style_colpf3,y          ; 4  (14)
    sta COLPF3                  ; 4  (18) Restore row's normal COLPF3 before pixel 0
    jmp @advance_idx            ; 3
@bul_post_off
    lda #0                      ; 2  (50)
    sta HPOSP2                  ; 4  (54)
    sta HPOSP3                  ; 4  (58)
    beq @bul_post_restore       ; 3  (61) Unconditional (A == 0)
    .endif
    .endif
.endp

; ------------------------------------------------------------------------------
; game_vbi_deferred — Deferred VBI handler for STATE_GAME (VVBLKD)
; Runs room charset animations (if active), budgeted enemy PMG P2/P3 blits
; (if dirty), hides P2/P3 above status bar, resets zp_dli_idx, exits via XITVBV.
; ------------------------------------------------------------------------------
.proc game_vbi_deferred
    lda zp_anim_active          ; 3  (3) Any active room animations?
    beq @chk_enemies            ; 2/3
    jsr anim_tick               ; 6+ Update counters + budgeted charset copies
@chk_enemies
    .ifdef ENEMY_RAM_START
    lda zp_en_vbi_active        ; 3  Any active enemies in current room?
    beq @chk_bullets            ; 2/3
    lda #0                      ; 2  Hide P2/P3 over status bar before DLI #0
    sta HPOSP2                  ; 4
    sta HPOSP3                  ; 4
    lda zp_en_vbi_dirty         ; 3  Any enemy awaiting PMG P2/P3 blit?
    beq @chk_bullets            ; 2/3
    jsr enemies_vbi_blit        ; 6+ Budgeted single-line PMG erase+copy
    .endif
@chk_bullets
    .ifdef BULLET_RAM_START
    lda zp_bul_vbi_dirty        ; 3  Any bullet awaiting PMG_MISSILES RMW blit?
    beq @static_exit            ; 2/3
    jsr bullets_vbi_blit        ; 6+ RMW erase+draw preserving other missiles
    .endif
@static_exit
    lda #0                      ; 2  Reset per-frame DLI index at top of VBLANK
    sta zp_dli_idx              ; 3
    jmp XITVBV                  ; 3  Exit OS Deferred VBI
.endp

; ------------------------------------------------------------------------------
; gameover_success_dli_handler — Switches CHBASE to title_charset_2 for the
;                                bottom ANTIC 2 caption line.
; Triggered on scanline 7 of row 23 (last artwork row, before DL_BLANK4).
; ------------------------------------------------------------------------------
.proc gameover_success_dli_handler
    pha                         ; 3  (3)  Save A
    lda #>title_charset_2       ; 2  (5)  Preload font charset page ($48)
    sta WSYNC                   ; 4  (9)  Wait for scanline 7 HBlank
    sta CHBASE                  ; 4  (4)  Commit title_charset_2 during DL_BLANK4
    pla                         ; 4  (8)  Restore A
    rti                         ; 6  (14) Return from interrupt (23 cyc total)
.endp
