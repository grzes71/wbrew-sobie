; ==============================================================================
; ENGINE/SFX.ASM — Table-Driven POKEY Channel 4 Sound Effects (STATE_GAME)
; Target: MOS 6502 (official opcodes only), POKEY CH4 (AUDF4 = $D206, AUDC4 = $D207)
; ==============================================================================

; --- Tunable Shot SFX Envelope Tables (SoA, 1 step per PAL 50 Hz frame) ---
; Character: 17-bit poly noise ($80) punchy burst with fast downward pitch sweep
;            and volume decay from 10 to 0 over 10 PAL frames (~200 ms).
SFX_SHOT_DISTORTION     = $80       ; Poly noise ($80)

sfx_shot_freq
    dta $12, $18, $1E, $24, $2A, $30, $34, $38, $3C, $00
SFX_SHOT_LEN            = * - sfx_shot_freq

sfx_shot_ctl
    dta $8A, $8A, $88, $87, $85, $84, $83, $82, $81, $00
SFX_SHOT_CTL_LEN        = * - sfx_shot_ctl
SFX_SHOT_LAST_CTL       = $00       ; Final step must end in volume 0 (AUDC4 = 0)

; --- Assembly-Time Envelope Guards ---
    .if (SFX_SHOT_LEN < 1) || (SFX_SHOT_LEN > 255)
        .error "SFX_SHOT_LEN must be in 1..255!"
    .endif
    .if SFX_SHOT_CTL_LEN <> SFX_SHOT_LEN
        .error "sfx_shot_ctl length must match sfx_shot_freq length!"
    .endif
    .if (SFX_SHOT_LAST_CTL & $0F) <> 0
        .error "Final sfx_shot_ctl step must have volume 0!"
    .endif

; ------------------------------------------------------------------------------
; sfx_init — Silences all 4 POKEY channels, resets AUDCTL=0, ensures SKCTL=$03,
;            and clears sfx_shot_idx (called in game_enter)
; ------------------------------------------------------------------------------
.proc sfx_init
    lda #0
    sta sfx_shot_idx
    sta AUDCTL
    sta AUDF1
    sta AUDC1
    sta AUDF2
    sta AUDC2
    sta AUDF3
    sta AUDC3
    sta AUDF4
    sta AUDC4
    lda #$03
    sta SKCTL
    rts
.endp

; ------------------------------------------------------------------------------
; sfx_stop — Immediately silences CH4 and clears sfx_shot_idx (called in game_leave)
; ------------------------------------------------------------------------------
.proc sfx_stop
    lda #0
    sta sfx_shot_idx
    sta AUDC4
    rts
.endp

; ------------------------------------------------------------------------------
; sfx_update — Advances active shot SFX on POKEY CH4 once per frame
;              Idle cost: 13 cyc (+ 6 JSR = 19 cyc), 0 POKEY writes.
;              Active cost: 48..50 cyc (incl. JSR/RTS), writes AUDF4 & AUDC4 only.
; ------------------------------------------------------------------------------
.proc sfx_update
    lda sfx_shot_idx                    ; 4
    beq @idle                           ; 2/3   0 = idle -> 0 POKEY writes
    tax                                 ; 2     X = 1..SFX_SHOT_LEN
    lda sfx_shot_freq - 1,x             ; 4
    sta AUDF4                           ; 4
    lda sfx_shot_ctl - 1,x              ; 4
    sta AUDC4                           ; 4
    inx                                 ; 2
    cpx #(SFX_SHOT_LEN + 1)             ; 2
    bcc @store                          ; 2/3
    ldx #0                              ; 2     Final step (AUDC4=0) written -> go idle
@store
    stx sfx_shot_idx                    ; 4
@idle
    rts                                 ; 6
.endp
