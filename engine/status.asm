; ==============================================================================
; ENGINE/STATUS.ASM — Gameplay Status Bar (ANTIC Mode 2) Logic & Renderer
; Target: MOS 6502 (official opcodes only), 40-col STATUS_LINE_VRAM ($33C0..$33E7)
; ==============================================================================

; --- Status Bar Layout & Value Constants ---
STATUS_LINE_COLS        = 40        ; 40 columns (normal ANTIC Mode 2 width)
STATUS_ENERGY_ICON_COL  = 0         ; Energy icon column (col 1 is space)
STATUS_ENERGY_DIGITS_COL = 2        ; 3-digit zero-padded energy readout (cols 2..4)
HERO_ENERGY_MAX         = 100       ; Maximum hero energy (0..100, 1 unit = 1 displayed point)
STATUS_KEYS_COL         = 16        ; 4 fixed 2-char key slots centered at cols 16..23 (11-col margin each side)
STATUS_KEY_COUNT        = 4         ; Fixed 4 key inventory slots (IDs 1..4)
STATUS_AMMO_ICON_COL    = 35        ; Ammo icon column (col 36 is space)
STATUS_AMMO_DIGITS_COL  = 37        ; 3-digit zero-padded ammo counter (cols 37..39)
HERO_AMMO_MAX           = 999       ; Maximum displayable ammo count (3 decimal digits)

; --- Internal ANTIC Screen Codes (title_charset_2, CHACT = $02) ---
; title_charset_2 embeds fonts/font.fnt glyphs 0..(GAME_FONT_GLYPH_COUNT-1)
; starting at GAME_FONT_GLYPH_OFFSET (46).
STATUS_CH_EMPTY         = GAME_FONT_GLYPH_OFFSET + 0    ; 46: Space (0 px)
STATUS_CH_DIGIT0        = GAME_FONT_GLYPH_OFFSET + 16   ; 62: '0' (digits '0'..'9' are 62..71)
STATUS_CH_ENERGY        = GAME_FONT_GLYPH_OFFSET + 63   ; 109: Energy icon glyph
STATUS_CH_AMMO          = GAME_FONT_GLYPH_OFFSET + 64   ; 110: Ammo icon glyph
STATUS_CH_KEY_BASE      = GAME_FONT_GLYPH_OFFSET + 74   ; 120: Key 1=(120,121), Key 2=(122,123), Key 3=(124,125), Key 4=(126,127)
STATUS_CH_KEY1_L        = STATUS_CH_KEY_BASE + 0
STATUS_CH_KEY1_R        = STATUS_CH_KEY_BASE + 1
STATUS_CH_KEY2_L        = STATUS_CH_KEY_BASE + 2
STATUS_CH_KEY2_R        = STATUS_CH_KEY_BASE + 3
STATUS_CH_KEY3_L        = STATUS_CH_KEY_BASE + 4
STATUS_CH_KEY3_R        = STATUS_CH_KEY_BASE + 5
STATUS_CH_KEY4_L        = STATUS_CH_KEY_BASE + 6
STATUS_CH_KEY4_R        = STATUS_CH_KEY_BASE + 7

    .ifndef hero_keys
hero_keys               = $3466     ; Fallback for standalone test harnesses
    .endif

; --- Assembly-Time Safety Invariants ---
    .if ((STATUS_LINE_VRAM) & $F000) <> ((STATUS_LINE_VRAM + STATUS_LINE_COLS - 1) & $F000)
        .error 'STATUS_LINE_VRAM crosses 4KB ANTIC scan boundary'
    .endif
    .if (HERO_ENERGY_MAX < 1) || (HERO_ENERGY_MAX > 255)
        .error 'HERO_ENERGY_MAX must fit in an unsigned 8-bit byte (1..255)'
    .endif
    .if HERO_ENERGY_MAX > 999
        .error 'HERO_ENERGY_MAX must fit in 3 decimal digits (<= 999)'
    .endif
    .if STATUS_KEYS_COL < (STATUS_ENERGY_DIGITS_COL + 3)
        .error 'Key slots overlap energy readout'
    .endif
    .if (STATUS_KEYS_COL + (STATUS_KEY_COUNT * 2)) > STATUS_AMMO_ICON_COL
        .error 'Key slots overlap STATUS_AMMO_ICON_COL'
    .endif
    .if (STATUS_AMMO_DIGITS_COL + 3) > STATUS_LINE_COLS
        .error 'Ammo digits exceed STATUS_LINE_COLS (40)'
    .endif
    .if (<HERO_AMMO_MAX) == $FF
        .error 'HERO_AMMO_MAX low byte $FF breaks (<HERO_AMMO_MAX + 1) clamp check'
    .endif
    .if STATUS_CH_KEY4_R > 127
        .error 'STATUS_CH_KEY4_R exceeds 127 (7-bit ANTIC Mode 2 normal glyph range)'
    .endif
    .if (STATUS_CH_DIGIT0 + 9) >= (GAME_FONT_GLYPH_OFFSET + GAME_FONT_GLYPH_COUNT)
        .error 'Status bar digits exceed title_charset_2 embedded font range'
    .endif
    .if (STATUS_CH_ENERGY >= (GAME_FONT_GLYPH_OFFSET + GAME_FONT_GLYPH_COUNT)) || (STATUS_CH_AMMO >= (GAME_FONT_GLYPH_OFFSET + GAME_FONT_GLYPH_COUNT))
        .error 'Status bar icons exceed title_charset_2 embedded font range'
    .endif
    .if STATUS_CH_KEY4_R >= (GAME_FONT_GLYPH_OFFSET + GAME_FONT_GLYPH_COUNT)
        .error 'Status bar key glyphs exceed title_charset_2 embedded font range'
    .endif

; ------------------------------------------------------------------------------
; status_init — Initializes hero energy (MAX) and ammo (0), and renders full line
; Called once on game_enter (NOT on room transitions).
; Clobbers: A, X, Y, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_init
    ; Clear entire 40-column status line to spaces
    lda #STATUS_CH_EMPTY            ; 2  (2)
    ldx #(STATUS_LINE_COLS - 1)     ; 2  (4)
@clr_loop
    sta STATUS_LINE_VRAM,x          ; 5  (9)
    dex                             ; 2  (11)
    bpl @clr_loop                   ; 2/3(14)

    ; Place static ammo icon at col 35 (col 36 stays space)
    lda #STATUS_CH_AMMO             ; 2
    sta STATUS_LINE_VRAM + STATUS_AMMO_ICON_COL ; 4

    ; Initialize hero_energy = HERO_ENERGY_MAX (100) and hero_ammo = 0
    lda #HERO_ENERGY_MAX            ; 2
    sta hero_energy                 ; 4
    lda #0                          ; 2
    sta hero_ammo_lo                ; 4
    sta hero_ammo_hi                ; 4

    ; Render energy readout (icon, space, 3 digits), "000" ammo counter, and 4 key slots
    jsr status_draw_energy          ; 6+
    jsr status_draw_ammo            ; 6+
    jmp status_draw_keys            ; 3  Tail call
.endp

; ------------------------------------------------------------------------------
; status_draw_energy — Renders energy icon, space, and 3 digits (cols 0..4)
; Clamps hero_energy defensively to HERO_ENERGY_MAX before decimal conversion.
; Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc status_draw_energy
    lda #STATUS_CH_ENERGY           ; 2  (2)
    sta STATUS_LINE_VRAM + STATUS_ENERGY_ICON_COL     ; 4  (6)  Col 0: energy icon
    lda #STATUS_CH_EMPTY            ; 2  (8)
    sta STATUS_LINE_VRAM + STATUS_ENERGY_ICON_COL + 1 ; 4  (12) Col 1: space
    ; Fall through into status_draw_energy_digits
.endp

; ------------------------------------------------------------------------------
; status_draw_energy_digits — Renders hero_energy (0..HERO_ENERGY_MAX) as 3
;                             zero-padded decimal digits at cols 2..4
; Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc status_draw_energy_digits
    lda hero_energy                 ; 4  (4)
    cmp #HERO_ENERGY_MAX            ; 2  (6)
    bcc @in_range                   ; 2/3(8/9)
    lda #HERO_ENERGY_MAX            ; 2  (10) Clamp defensively to HERO_ENERGY_MAX
@in_range
    ; Hundreds digit (0..2 for 8-bit 0..255) by repeated subtraction of 100
    ldx #0                          ; 2  (12)
@hundreds_loop
    cmp #100                        ; 2  (14)
    bcc @hundreds_done              ; 2/3(16/17)
    sec                             ; 2  (18) Explicit SEC before SBC
    sbc #100                        ; 2  (20)
    inx                             ; 2  (22)
    bne @hundreds_loop              ; 3  (25) Unconditional (X <= 2)
@hundreds_done
    tay                             ; 2  (19) Preserve remainder (0..99) in Y
    txa                             ; 2  (21)
    clc                             ; 2  (23) Explicit CLC before ADC
    adc #STATUS_CH_DIGIT0           ; 2  (25)
    sta STATUS_LINE_VRAM + STATUS_ENERGY_DIGITS_COL ; 4  (29) Col 2 (hundreds)

    ; Tens (X) and ones (A) digits from remainder 0..99 in Y
    ldx #0                          ; 2  (31)
    tya                             ; 2  (33)
@tens_loop
    cmp #10                         ; 2  (35)
    bcc @tens_done                  ; 2/3(37/38)
    sec                             ; 2  (39) Explicit SEC before SBC
    sbc #10                         ; 2  (41)
    inx                             ; 2  (43)
    bne @tens_loop                  ; 3  (46) Unconditional (X <= 9)
@tens_done
    clc                             ; 2  (40) Explicit CLC before ADC
    adc #STATUS_CH_DIGIT0           ; 2  (42)
    sta STATUS_LINE_VRAM + STATUS_ENERGY_DIGITS_COL + 2 ; 4  (46) Col 4 (ones)
    txa                             ; 2  (48)
    clc                             ; 2  (50) Explicit CLC before ADC
    adc #STATUS_CH_DIGIT0           ; 2  (52)
    sta STATUS_LINE_VRAM + STATUS_ENERGY_DIGITS_COL + 1 ; 4  (56) Col 3 (tens)
    rts                             ; 6  (62) + 11 cyc/hundred + 11 cyc/ten
.endp

; ------------------------------------------------------------------------------
; status_energy_dec — Subtracts A energy units with saturation at 0 & redraws digits
; One unit equals 1 point of displayed energy (0..HERO_ENERGY_MAX).
; Called by hazard_update (COLPF3 damage) and future enemy/projectile collisions.
; Input:
;   A = units to subtract (unsigned 0..255)
; Outputs:
;   hero_energy updated (clamped to 0) and STATUS_LINE_VRAM[2..4] redrawn
;   A = new hero_energy, Z = 1 iff hero_energy == 0
; Clobbers: A, X, Y, status_tmp
; ------------------------------------------------------------------------------
.proc status_energy_dec
    sta status_tmp                  ; 4  (4)  Save damage amount
    lda hero_energy                 ; 4  (8)  Load old hero_energy
    beq @redraw                     ; 2/3(10/11) Already 0 -> no decrease, no hurt blink
    ldx status_tmp                  ; 4  (14) Check damage == 0
    beq @redraw                     ; 2/3(16/17) Damage 0 -> no decrease, no hurt blink
    sec                             ; 2  (18) Explicit SEC before SBC
    sbc status_tmp                  ; 4  (22) A = hero_energy - damage
    bcs @store                      ; 2/3(25) C=1 -> no borrow (result >= 0)
    lda #0                          ; 2  (26) Saturate at 0
@store
    sta hero_energy                 ; 4  (30)
    lda #HERO_HURT_TAIL_FRAMES      ; 2  (32) Arm/re-arm hurt blink countdown (phase preserved)
    sta hero_hurt_timer             ; 4  (36)
@redraw
    jsr status_draw_energy_digits   ; 6+ Redraw only the 3 energy digits
    lda hero_energy                 ; 4  Set Z=1 iff hero_energy == 0
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; status_energy_add — Adds unsigned 8-bit A energy units (clamped at HERO_ENERGY_MAX)
;                     and redraws only the 3 energy digits (cols 2..4)
; Input:
;   A = units to add (unsigned 0..255)
; Outputs:
;   hero_energy updated (clamped to HERO_ENERGY_MAX) and STATUS_LINE_VRAM[2..4] redrawn
;   A = new hero_energy
; Clobbers: A, X, Y
; ------------------------------------------------------------------------------
.proc status_energy_add
    clc                             ; 2  (2)  Explicit CLC before ADC
    adc hero_energy                 ; 4  (6)  A = hero_energy + delta
    bcs @clamp                      ; 2/3(9)  8-bit overflow (> 255) -> clamp to MAX
    cmp #HERO_ENERGY_MAX            ; 2  (11)
    bcc @store                      ; 2/3(14) Result < HERO_ENERGY_MAX -> store
@clamp
    lda #HERO_ENERGY_MAX            ; 2  (15) Clamp to HERO_ENERGY_MAX
@store
    sta hero_energy                 ; 4  (19)
    jsr status_draw_energy_digits   ; 6+ Redraw only the 3 energy digits
    lda hero_energy                 ; 4  Return updated hero_energy in A
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; status_ammo_set — Sets 16-bit hero_ammo (clamped to 0..999) and redraws digits
; Inputs:
;   A = ammo low byte, X = ammo high byte (unsigned 16-bit)
; Clobbers: A, X, Y, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_ammo_set
    cpx #>HERO_AMMO_MAX             ; 2  (2)  Compare high byte with $03
    bcc @store                      ; 2/3(5)  hi < 3 -> value <= 767 <= 999
    bne @clamp                      ; 2/3(7)  hi > 3 -> value >= 1024 > 999
    cmp #(<HERO_AMMO_MAX + 1)       ; 2  (9)  hi == 3: compare lo with $E8 (232)
    bcc @store                      ; 2/3(12) lo <= $E7 -> value <= 999
@clamp
    lda #<HERO_AMMO_MAX             ; 2  (13)
    ldx #>HERO_AMMO_MAX             ; 2  (15)
@store
    sta hero_ammo_lo                ; 4  (19)
    stx hero_ammo_hi                ; 4  (23)
    jmp status_draw_ammo            ; 3  (26) Tail call
.endp

; ------------------------------------------------------------------------------
; status_ammo_add — Adds unsigned 8-bit delta A to hero_ammo (clamped at 999)
; Input:
;   A = amount to add (0..255)
; Clobbers: A, X, Y, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_ammo_add
    clc                             ; 2  (2)  Explicit CLC before ADC
    adc hero_ammo_lo                ; 4  (6)
    ldx hero_ammo_hi                ; 4  (10)
    bcc @no_carry                   ; 2/3(13)
    inx                             ; 2  (14) Propagate carry into high byte
    beq @clamp_max                  ; 2/3(16) Guard 16-bit overflow ($FFFF wrap)
@no_carry
    jmp status_ammo_set             ; 3  (19) Clamp to HERO_AMMO_MAX & redraw
@clamp_max
    lda #<HERO_AMMO_MAX             ; 2
    ldx #>HERO_AMMO_MAX             ; 2
    jmp status_ammo_set             ; 3
.endp

; ------------------------------------------------------------------------------
; status_ammo_dec — Decrements 16-bit hero_ammo by 1 (saturating at 0) and
;                   redraws the 3 ammo digits (cols 37..39)
; Outputs:
;   hero_ammo_lo/hi updated (clamped at 0) and STATUS_LINE_VRAM[37..39] redrawn
;   A = hero_ammo_lo | hero_ammo_hi, Z = 1 iff hero_ammo == 0
; Clobbers: A, X, Y, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_ammo_dec
    lda hero_ammo_lo                ; 4  (4)
    ora hero_ammo_hi                ; 4  (8)
    beq @redraw                     ; 2/3(10/11) Already 0 -> saturate at 0
    lda hero_ammo_lo                ; 4  (14)
    sec                             ; 2  (16)  Explicit SEC before SBC
    sbc #1                          ; 2  (18)
    sta hero_ammo_lo                ; 4  (22)
    bcs @redraw                     ; 2/3(24/25) C=1 -> no borrow from high byte
    dec hero_ammo_hi                ; 6  (30)  Borrow -> decrement high byte
@redraw
    jsr status_draw_ammo            ; 6+ Redraw 3 ammo digits (cols 37..39)
    lda hero_ammo_lo                ; 4  Set Z=1 iff hero_ammo == 0
    ora hero_ammo_hi                ; 4
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; status_draw_ammo — Renders hero_ammo (0..999) as 3 zero-padded digits at cols 37..39
; Clobbers: A, X, Y, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_draw_ammo
    lda hero_ammo_lo                ; 4  (4)
    sta status_tmp                  ; 4  (8)
    lda hero_ammo_hi                ; 4  (12)
    sta status_tmp2                 ; 4  (16)

    ; Compute hundreds digit (0..9) by repeated 16-bit subtraction of 100
    ldx #0                          ; 2  (18)
@hundreds_loop
    lda status_tmp                  ; 4  (4)
    sec                             ; 2  (6)  Explicit SEC before SBC
    sbc #100                        ; 2  (8)
    tay                             ; 2  (10) Save candidate low byte
    lda status_tmp2                 ; 4  (14)
    sbc #0                          ; 2  (16) Propagate borrow from low byte
    bcc @hundreds_done              ; 2/3(19) Borrow -> remainder < 100
    sta status_tmp2                 ; 4  (22)
    sty status_tmp                  ; 4  (26)
    inx                             ; 2  (28)
    bne @hundreds_loop              ; 3  (31) Unconditional (X <= 9)
@hundreds_done
    txa                             ; 2
    clc                             ; 2       Explicit CLC before ADC
    adc #STATUS_CH_DIGIT0           ; 2
    sta STATUS_LINE_VRAM + STATUS_AMMO_DIGITS_COL ; 4  Col 37 (hundreds)

    ; Remainder is 0..99 in status_tmp; compute tens (X) and ones (A)
    ldx #0                          ; 2
    lda status_tmp                  ; 4
@tens_loop
    cmp #10                         ; 2
    bcc @tens_done                  ; 2/3
    sec                             ; 2       Explicit SEC before SBC
    sbc #10                         ; 2
    inx                             ; 2
    bne @tens_loop                  ; 3       Unconditional (X <= 9)
@tens_done
    clc                             ; 2       Explicit CLC before ADC
    adc #STATUS_CH_DIGIT0           ; 2
    sta STATUS_LINE_VRAM + STATUS_AMMO_DIGITS_COL + 2 ; 4  Col 39 (ones)
    txa                             ; 2
    clc                             ; 2       Explicit CLC before ADC
    adc #STATUS_CH_DIGIT0           ; 2
    sta STATUS_LINE_VRAM + STATUS_AMMO_DIGITS_COL + 1 ; 4  Col 38 (tens)
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; status_draw_keys — Renders the 4 fixed key inventory slots at cols 16..23
; Bit 0..3 of hero_keys map to Key 1..4 -> screen codes (120,121)..(126,127).
; Uncollected slots display (STATUS_CH_EMPTY, STATUS_CH_EMPTY).
; Clobbers: A, X, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_draw_keys
    lda hero_keys                   ; 4  (4)
    sta status_tmp                  ; 4  (8)  Shifting copy (bit 0 = current key)
    lda #STATUS_CH_KEY_BASE         ; 2  (10) First char code for Key 1 (120)
    sta status_tmp2                 ; 4  (14)
    ldx #0                          ; 2  (16) Slot byte offset (0, 2, 4, 6)
@loop
    lsr status_tmp                  ; 6       Shift current key bit into Carry
    bcs @collected                  ; 2/3
    lda #STATUS_CH_EMPTY            ; 2       Uncollected -> empty 2-char slot
    sta STATUS_LINE_VRAM + STATUS_KEYS_COL,x     ; 5
    sta STATUS_LINE_VRAM + STATUS_KEYS_COL + 1,x ; 5
    jmp @next                       ; 3
@collected
    lda status_tmp2                 ; 4       Collected -> 2 consecutive key codes
    sta STATUS_LINE_VRAM + STATUS_KEYS_COL,x     ; 5
    clc                             ; 2       Explicit CLC before ADC
    adc #1                          ; 2
    sta STATUS_LINE_VRAM + STATUS_KEYS_COL + 1,x ; 5
@next
    lda status_tmp2                 ; 4
    clc                             ; 2       Explicit CLC before ADC
    adc #2                          ; 2       Next key's first char code (+2)
    sta status_tmp2                 ; 4
    inx                             ; 2
    inx                             ; 2
    cpx #(STATUS_KEY_COUNT * 2)     ; 2
    bcc @loop                       ; 2/3
    rts                             ; 6
.endp
