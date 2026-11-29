; ==============================================================================
; ENGINE/STATUS.ASM — Gameplay Status Bar (ANTIC Mode 2) Logic & Renderer
; Target: MOS 6502 (official opcodes only), 40-col STATUS_LINE_VRAM ($33C0..$33E7)
; ==============================================================================

; --- Status Bar Layout & Value Constants ---
STATUS_LINE_COLS        = 40        ; 40 columns (normal ANTIC Mode 2 width)
STATUS_ENERGY_CELLS     = 20        ; Left energy bar width (cols 0..19)
ENERGY_UNITS_PER_CELL   = 8         ; 8 energy units per character cell (1..8 px)
HERO_ENERGY_MAX         = STATUS_ENERGY_CELLS * ENERGY_UNITS_PER_CELL ; 160 units
STATUS_AMMO_ICON_COL    = 35        ; Ammo icon column (col 36 is space)
STATUS_AMMO_DIGITS_COL  = 37        ; 3-digit zero-padded ammo counter (cols 37..39)
HERO_AMMO_MAX           = 999       ; Maximum displayable ammo count (3 decimal digits)

; --- Internal ANTIC Screen Codes (fonts/font.fnt, CHACT = $02) ---
STATUS_CH_EMPTY         = 0         ; Space (0 px)
STATUS_CH_DIGIT0        = 16        ; '0' (digits '0'..'9' are 16..25)
STATUS_CH_AMMO          = 64        ; Ammo icon glyph
STATUS_CH_FULL          = 128       ; Inverse space (solid 8-px block when CHACT=$02)

; --- Assembly-Time Safety Invariants ---
    .if ((STATUS_LINE_VRAM) & $F000) <> ((STATUS_LINE_VRAM + STATUS_LINE_COLS - 1) & $F000)
        .error 'STATUS_LINE_VRAM crosses 4KB ANTIC scan boundary'
    .endif
    .if ENERGY_UNITS_PER_CELL <> 8
        .error 'ENERGY_UNITS_PER_CELL must be 8 (status_draw_energy uses >> 3 and & 7)'
    .endif
    .if (HERO_ENERGY_MAX < 1) || (HERO_ENERGY_MAX > 255)
        .error 'HERO_ENERGY_MAX must fit in an unsigned 8-bit byte (1..255)'
    .endif
    .if STATUS_ENERGY_CELLS > STATUS_AMMO_ICON_COL
        .error 'Energy bar overlaps STATUS_AMMO_ICON_COL'
    .endif
    .if (STATUS_AMMO_DIGITS_COL + 3) > STATUS_LINE_COLS
        .error 'Ammo digits exceed STATUS_LINE_COLS (40)'
    .endif
    .if (<HERO_AMMO_MAX) == $FF
        .error 'HERO_AMMO_MAX low byte $FF breaks (<HERO_AMMO_MAX + 1) clamp check'
    .endif

; --- Energy Partial-Cell Lookup Table (SoA, indexed by remainder 0..8) ---
; Maps r = clamp(energy - 8*i, 0, 8) to internal ANTIC screen code in fonts/font.fnt.
energy_cell_char
    dta STATUS_CH_EMPTY             ; r = 0: empty (0 px)
    dta 74                          ; r = 1: 1 px left-aligned bar ($80)
    dta 75                          ; r = 2: 2 px left-aligned bar ($C0)
    dta 76                          ; r = 3: 3 px left-aligned bar ($E0)
    dta 77                          ; r = 4: 4 px left-aligned bar ($F0)
    dta 78                          ; r = 5: 5 px left-aligned bar ($F8)
    dta 79                          ; r = 6: 6 px left-aligned bar ($FC)
    dta 80                          ; r = 7: 7 px left-aligned bar ($FE)
    dta STATUS_CH_FULL              ; r = 8: full 8 px inverse block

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

    ; Initialize hero_energy = HERO_ENERGY_MAX (160) and hero_ammo = 0
    lda #HERO_ENERGY_MAX            ; 2
    sta hero_energy                 ; 4
    lda #0                          ; 2
    sta hero_ammo_lo                ; 4
    sta hero_ammo_hi                ; 4

    ; Render full energy bar and "000" ammo counter
    jsr status_draw_energy          ; 6+
    jmp status_draw_ammo            ; 3  Tail call
.endp

; ------------------------------------------------------------------------------
; status_draw_energy — Renders hero_energy (0..160) into STATUS_LINE_VRAM[0..19]
; Cell i (0..19) displays energy_cell_char[clamp(hero_energy - 8*i, 0, 8)].
; Depletion runs right-to-left: 128 -> 80 -> 79 -> 78 -> 77 -> 76 -> 75 -> 74 -> 0.
; Clobbers: A, X, Y, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_draw_energy
    lda hero_energy                 ; 4  (4)
    cmp #HERO_ENERGY_MAX            ; 2  (6)
    bcc @in_range                   ; 2/3(8/9)
    lda #HERO_ENERGY_MAX            ; 2  (10) Clamp defensively to HERO_ENERGY_MAX
@in_range
    tay                             ; 2  (12) Keep energy copy in Y
    lsr                             ; 2  (14)
    lsr                             ; 2  (16)
    lsr                             ; 2  (18) A = energy >> 3 = full_cells (0..20)
    sta status_tmp                  ; 4  (22) status_tmp = full_cells
    tya                             ; 2  (24)
    and #$07                        ; 2  (26) A = energy & 7 = remainder (0..7)
    sta status_tmp2                 ; 4  (30) status_tmp2 = partial cell units

    ldx #0                          ; 2  (32) X = cell index 0..19
@cell_loop
    cpx status_tmp                  ; 4  (4)  Compare cell i against full_cells
    bcc @cell_full                  ; 2/3(7)  i < full_cells -> full 8-px block
    beq @cell_partial               ; 2/3(9)  i == full_cells -> partial glyph
    lda #STATUS_CH_EMPTY            ; 2  (11) i > full_cells -> empty space
    beq @store_cell                 ; 3  (14) Unconditional (STATUS_CH_EMPTY == 0)
@cell_full
    lda #STATUS_CH_FULL             ; 2  (9)
    bne @store_cell                 ; 3  (12) Unconditional (STATUS_CH_FULL == 128)
@cell_partial
    ldy status_tmp2                 ; 4  (13)
    lda energy_cell_char,y          ; 4  (17)
@store_cell
    sta STATUS_LINE_VRAM,x          ; 5  (22)
    inx                             ; 2  (24)
    cpx #STATUS_ENERGY_CELLS        ; 2  (26)
    bcc @cell_loop                  ; 2/3(29)
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; status_energy_dec — Subtracts A energy units with saturation at 0 & redraws bar
; TODO: Wire callers when P/M enemy/projectile and COLPF3 hazard collisions land.
; Input:
;   A = units to subtract (unsigned 0..255)
; Outputs:
;   hero_energy updated (clamped to 0) and STATUS_LINE_VRAM[0..19] redrawn
;   A = new hero_energy, Z = 1 iff hero_energy == 0
; Clobbers: A, X, Y, status_tmp, status_tmp2
; ------------------------------------------------------------------------------
.proc status_energy_dec
    sta status_tmp                  ; 4  (4)  Save damage amount
    lda hero_energy                 ; 4  (8)
    sec                             ; 2  (10) Explicit SEC before SBC
    sbc status_tmp                  ; 4  (14) A = hero_energy - damage
    bcs @store                      ; 2/3(17) C=1 -> no borrow (result >= 0)
    lda #0                          ; 2  (18) Saturate at 0
@store
    sta hero_energy                 ; 4  (22)
    jsr status_draw_energy          ; 6+ Redraw energy bar
    lda hero_energy                 ; 4  Set Z=1 iff hero_energy == 0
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
