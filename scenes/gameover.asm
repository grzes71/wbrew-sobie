; ==============================================================================
; SCENES/GAMEOVER.ASM — Game Over States (FAILURE & SUCCESS)
; Mode: ANTIC Mode 2 (single 40-column row centered vertically & horizontally)
; Charset & Colors: Same as STATE_INTRO (title_charset_2, INTRO_COL*)
; ==============================================================================

GAMEOVER_COLS       = INTRO_COLS
GAMEOVER_TEXT_LEN   = 9
GAMEOVER_TEXT_COL   = (GAMEOVER_COLS - GAMEOVER_TEXT_LEN) / 2

; --- ANTIC Mode 2 Game Over Display List (21 bytes, 1 KB aligned) ---
; Standard Graphics 0 playfield is 192 scanlines after 3x DL_BLANK8 (24 lines).
; 14x DL_BLANK8 + DL_BLANK4 = 116 blank lines (24 + 92), centering the 8-line
; text row vertically (92 blank lines above, 92 below).
    .align $20
gameover_dlist
    :14 dta DL_BLANK8
    dta DL_BLANK4
    dta DL_MODE_2 | DL_LMS, a(SCREEN_VRAM)
    dta DL_JVB, a(gameover_dlist)
GAMEOVER_DLIST_LEN  = * - gameover_dlist

    .if ((gameover_dlist) & $FC00) <> ((gameover_dlist + GAMEOVER_DLIST_LEN - 1) & $FC00)
        .error 'gameover_dlist crosses 1KB ANTIC Display List boundary'
    .endif

; --- Centered "GAME OVER" text encoded for title_charset_2 ---
gameover_text
    .byte INTRO_SPACE_CODE + ('G' - 32)
    .byte INTRO_SPACE_CODE + ('A' - 32)
    .byte INTRO_SPACE_CODE + ('M' - 32)
    .byte INTRO_SPACE_CODE + ('E' - 32)
    .byte INTRO_SPACE_CODE
    .byte INTRO_SPACE_CODE + ('O' - 32)
    .byte INTRO_SPACE_CODE + ('V' - 32)
    .byte INTRO_SPACE_CODE + ('E' - 32)
    .byte INTRO_SPACE_CODE + ('R' - 32)

.proc gameover_failure_enter
    ; 1. Disable DLI and display DMA during screen setup
    lda #$40
    sta NMIEN
    lda #0
    sta SDMCTL
    sta DMACTL
    sta zp_anim_active
    sta zp_anim_pending
    sta zp_en_vbi_active
    sta zp_en_vbi_dirty
    .ifdef BULLET_RAM_START
    sta zp_bul_vbi_dirty
    .endif

    ; 2. Silence POKEY & disable PMG
    sta AUDCTL
    sta AUDF1
    sta AUDC1
    sta AUDF2
    sta AUDC2
    sta AUDF3
    sta AUDC3
    sta AUDF4
    sta AUDC4
    sta GRACTL
    sta GPRIOR
    sta PRIOR
    sta HPOSP0
    sta HPOSP1
    sta HPOSP2
    sta HPOSP3
    sta HPOSM0
    sta HPOSM1
    sta HPOSM2
    sta HPOSM3
    sta GRAFP0
    sta GRAFP1
    sta GRAFP2
    sta GRAFP3
    sta GRAFM
    sta CHACT
    sta CHACTL
    .ifdef BULLET_RAM_START
    jsr bullets_reset_full
    .endif

    ; 3. Set ANTIC 2 colors matching STATE_INTRO
    lda #INTRO_COLBK
    sta COLOR4
    sta COLBK
    lda #INTRO_COLPF2
    sta COLOR2
    sta COLPF2
    lda #INTRO_COLPF1
    sta COLOR1
    sta COLPF1

    ; 4. Clear 40-column row in SCREEN_VRAM to SPACE, then write "GAME OVER"
    lda #INTRO_SPACE_CODE
    ldx #(GAMEOVER_COLS - 1)
@clr_loop
    sta SCREEN_VRAM,x
    dex
    bpl @clr_loop

    ldx #(GAMEOVER_TEXT_LEN - 1)
@txt_loop
    lda gameover_text,x
    sta SCREEN_VRAM + GAMEOVER_TEXT_COL,x
    dex
    bpl @txt_loop

    ; 5. Point charset to title_charset_2 (same as STATE_INTRO)
    lda #>title_charset_2
    sta CHBAS
    sta CHBASE

    ; 6. Install Game Over Display List
    lda #<gameover_dlist
    sta SDLSTL
    sta DLISTL
    lda #>gameover_dlist
    sta SDLSTH
    sta DLISTH

    ; 7. Re-enable normal playfield DMA ($22) and VBI only ($40)
    lda #$22
    sta SDMCTL
    sta DMACTL
    lda #$40
    sta NMIEN
    rts
.endp

.proc gameover_failure_update
    lda zp_fire_pressed
    beq @stay
    lda #STATE_TITLE_SCREEN
    sta zp_next_state
@stay
    rts
.endp

.proc gameover_success_enter
    jsr gameover_failure_enter
    rts
.endp

.proc gameover_success_update
    lda zp_fire_pressed
    beq @stay
    lda #STATE_TITLE_SCREEN
    sta zp_next_state
@stay
    rts
.endp

