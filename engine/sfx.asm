; ==============================================================================
; ENGINE/SFX.ASM — Table-Driven POKEY CH1/CH2/CH3/CH4 Sound Effects (STATE_GAME)
; Target: MOS 6502 (official opcodes only)
;   - CH4 (AUDF4 = $D206, AUDC4 = $D207): Gunshot SFX
;   - CH3 (AUDF3 = $D204, AUDC3 = $D205): Pickup SFX
;   - CH2 (AUDF2 = $D202, AUDC2 = $D203): Footstep SFX
;   - CH1 (AUDF1 = $D200, AUDC1 = $D201): Jump SFX
; ==============================================================================

; --- Tunable Shot SFX Envelope Tables (SoA, 1 step per PAL 50 Hz frame) ---
; Character: Classic sci-fi laser ("pew!") using pure square tone ($A0) with
;            fast logarithmic downward pitch sweep (~2.9 kHz -> ~214 Hz) and
;            volume decay from 10 to 0 over 11 PAL frames (~220 ms).
SFX_SHOT_DISTORTION     = $A0       ; Pure square tone ($A0)
SFX_SHOT_PEAK_VOL       = 10        ; Peak volume nibble (0..15)

sfx_shot_freq
    dta $0A, $0E, $13, $1A, $23, $2F, $3F, $54, $70, $94, $00
SFX_SHOT_LEN            = * - sfx_shot_freq

sfx_shot_ctl
    dta $AA, $AA, $A9, $A8, $A7, $A6, $A5, $A3, $A2, $A1, $00
SFX_SHOT_CTL_LEN        = * - sfx_shot_ctl
SFX_SHOT_LAST_CTL       = $00       ; Final step must end in volume 0 (AUDC4 = 0)

; --- Tunable Pickup SFX Envelope Tables (SoA, 1 step per PAL 50 Hz frame) ---
; Character: Pure tone ($A0) two-note rising blip ($2F -> $1F, ~E5 -> ~B5)
;            with volume decay from 8 to 0 over 9 PAL frames (~180 ms).
;            Quieter than shot SFX (peak 8 < 10) so shots are never masked.
SFX_PICKUP_DISTORTION   = $A0       ; Pure square tone ($A0)
SFX_PICKUP_PEAK_VOL     = 8         ; Peak volume nibble (must stay < SFX_SHOT_PEAK_VOL)

sfx_pickup_freq
    dta $2F, $2F, $2F, $1F, $1F, $1F, $1F, $1F, $00
SFX_PICKUP_LEN          = * - sfx_pickup_freq

sfx_pickup_ctl
    dta $A7, $A7, $A5, $A8, $A7, $A5, $A3, $A1, $00
SFX_PICKUP_CTL_LEN      = * - sfx_pickup_ctl
SFX_PICKUP_LAST_CTL     = $00       ; Final step must end in volume 0 (AUDC3 = 0)

; --- Tunable Footstep SFX Envelope Tables (SoA, 1 step per PAL 50 Hz frame) ---
; Character: Low-pitched 17-bit poly noise ($80) soft dull tap ($A0 -> $C0)
;            with fast decay from volume 3 to 0 over 3 PAL frames (~60 ms).
;            Quietest SFX in the game (peak 3 < pickup 8 < shot 10).
SFX_STEP_DISTORTION     = $80       ; Poly noise ($80)
SFX_STEP_PEAK_VOL       = 3         ; Peak volume nibble (must stay < SFX_PICKUP_PEAK_VOL & SFX_SHOT_PEAK_VOL)

sfx_step_freq
    dta $A0, $C0, $00
SFX_STEP_LEN            = * - sfx_step_freq

sfx_step_ctl
    dta $83, $81, $00
SFX_STEP_CTL_LEN        = * - sfx_step_ctl
SFX_STEP_LAST_CTL       = $00       ; Final step must end in volume 0 (AUDC2 = 0)

; --- Tunable Jump SFX Envelope Tables (SoA, 1 step per PAL 50 Hz frame) ---
; Character: Pure tone ($A0) light upward hop glide ($60 -> $38, lower register
;            than pickup $2F -> $1F) with fast rise (4 -> 6) and decay to 0
;            over 9 PAL frames (~180 ms). Peak 6 (> step 3, < pickup 8 < shot 10).
SFX_JUMP_DISTORTION     = $A0       ; Pure square tone ($A0)
SFX_JUMP_PEAK_VOL       = 6         ; Peak volume nibble (SFX_STEP_PEAK_VOL < peak < SFX_PICKUP_PEAK_VOL)

sfx_jump_freq
    dta $60, $59, $52, $4C, $46, $41, $3C, $38, $00
SFX_JUMP_LEN            = * - sfx_jump_freq

sfx_jump_ctl
    dta $A4, $A6, $A6, $A5, $A4, $A3, $A2, $A1, $00
SFX_JUMP_CTL_LEN        = * - sfx_jump_ctl
SFX_JUMP_LAST_CTL       = $00       ; Final step must end in volume 0 (AUDC1 = 0)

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
    .if (SFX_PICKUP_LEN < 1) || (SFX_PICKUP_LEN > 255)
        .error "SFX_PICKUP_LEN must be in 1..255!"
    .endif
    .if SFX_PICKUP_CTL_LEN <> SFX_PICKUP_LEN
        .error "sfx_pickup_ctl length must match sfx_pickup_freq length!"
    .endif
    .if (SFX_PICKUP_LAST_CTL & $0F) <> 0
        .error "Final sfx_pickup_ctl step must have volume 0!"
    .endif
    .if SFX_PICKUP_PEAK_VOL > 15
        .error "SFX_PICKUP_PEAK_VOL must be <= 15!"
    .endif
    .if SFX_PICKUP_PEAK_VOL >= SFX_SHOT_PEAK_VOL
        .error "SFX_PICKUP_PEAK_VOL must be < SFX_SHOT_PEAK_VOL!"
    .endif
    .if (SFX_STEP_LEN < 1) || (SFX_STEP_LEN > 255)
        .error "SFX_STEP_LEN must be in 1..255!"
    .endif
    .if SFX_STEP_CTL_LEN <> SFX_STEP_LEN
        .error "sfx_step_ctl length must match sfx_step_freq length!"
    .endif
    .if (SFX_STEP_LAST_CTL & $0F) <> 0
        .error "Final sfx_step_ctl step must have volume 0!"
    .endif
    .if SFX_STEP_PEAK_VOL > 15
        .error "SFX_STEP_PEAK_VOL must be <= 15!"
    .endif
    .if SFX_STEP_PEAK_VOL >= SFX_PICKUP_PEAK_VOL
        .error "SFX_STEP_PEAK_VOL must be < SFX_PICKUP_PEAK_VOL!"
    .endif
    .if SFX_STEP_PEAK_VOL >= SFX_SHOT_PEAK_VOL
        .error "SFX_STEP_PEAK_VOL must be < SFX_SHOT_PEAK_VOL!"
    .endif
    .if (SFX_JUMP_LEN < 1) || (SFX_JUMP_LEN > 255)
        .error "SFX_JUMP_LEN must be in 1..255!"
    .endif
    .if SFX_JUMP_CTL_LEN <> SFX_JUMP_LEN
        .error "sfx_jump_ctl length must match sfx_jump_freq length!"
    .endif
    .if (SFX_JUMP_LAST_CTL & $0F) <> 0
        .error "Final sfx_jump_ctl step must have volume 0!"
    .endif
    .if SFX_JUMP_PEAK_VOL > 15
        .error "SFX_JUMP_PEAK_VOL must be <= 15!"
    .endif
    .if SFX_JUMP_PEAK_VOL <= SFX_STEP_PEAK_VOL
        .error "SFX_JUMP_PEAK_VOL must be > SFX_STEP_PEAK_VOL!"
    .endif
    .if SFX_JUMP_PEAK_VOL >= SFX_PICKUP_PEAK_VOL
        .error "SFX_JUMP_PEAK_VOL must be < SFX_PICKUP_PEAK_VOL!"
    .endif
    .if SFX_JUMP_PEAK_VOL >= SFX_SHOT_PEAK_VOL
        .error "SFX_JUMP_PEAK_VOL must be < SFX_SHOT_PEAK_VOL!"
    .endif

; ------------------------------------------------------------------------------
; sfx_init — Silences all 4 POKEY channels, resets AUDCTL=0, ensures SKCTL=$03,
;            and clears all SFX indices (game_enter)
; ------------------------------------------------------------------------------
.proc sfx_init
    lda #0
    sta sfx_shot_idx
    sta sfx_pickup_idx
    sta sfx_step_idx
    sta sfx_jump_idx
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
; sfx_stop — Immediately silences CH1..CH4 and clears all SFX indices (game_leave)
; ------------------------------------------------------------------------------
.proc sfx_stop
    lda #0
    sta sfx_shot_idx
    sta sfx_pickup_idx
    sta sfx_step_idx
    sta sfx_jump_idx
    sta AUDC1
    sta AUDC2
    sta AUDC3
    sta AUDC4
    rts
.endp

; ------------------------------------------------------------------------------
; sfx_update — Advances active shot (CH4), pickup (CH3), step (CH2) & jump (CH1) SFX
;              Idle cost: 34 cyc (+ 6 JSR = 40 cyc), 0 POKEY writes.
;              Active CH1 only: 62..63 cyc (+ 6 JSR = 68..69 cyc).
;              All 4 active: 146..150 cyc (+ 6 JSR = 152..156 cyc).
; ------------------------------------------------------------------------------
.proc sfx_update
    lda sfx_shot_idx                    ; 4
    beq @chk_pickup                     ; 2/3   0 = idle -> 0 CH4 writes
    tax                                 ; 2     X = 1..SFX_SHOT_LEN
    lda sfx_shot_freq - 1,x             ; 4
    sta AUDF4                           ; 4
    lda sfx_shot_ctl - 1,x              ; 4
    sta AUDC4                           ; 4
    inx                                 ; 2
    cpx #(SFX_SHOT_LEN + 1)             ; 2
    bcc @shot_store                     ; 2/3
    ldx #0                              ; 2     Final step (AUDC4=0) written -> go idle
@shot_store
    stx sfx_shot_idx                    ; 4

@chk_pickup
    lda sfx_pickup_idx                  ; 4
    beq @chk_step                       ; 2/3   0 = idle -> 0 CH3 writes
    tax                                 ; 2     X = 1..SFX_PICKUP_LEN
    lda sfx_pickup_freq - 1,x           ; 4
    sta AUDF3                           ; 4
    lda sfx_pickup_ctl - 1,x            ; 4
    sta AUDC3                           ; 4
    inx                                 ; 2
    cpx #(SFX_PICKUP_LEN + 1)           ; 2
    bcc @pickup_store                   ; 2/3
    ldx #0                              ; 2     Final step (AUDC3=0) written -> go idle
@pickup_store
    stx sfx_pickup_idx                  ; 4

@chk_step
    lda sfx_step_idx                    ; 4
    beq @chk_jump                       ; 2/3   0 = idle -> 0 CH2 writes
    tax                                 ; 2     X = 1..SFX_STEP_LEN
    lda sfx_step_freq - 1,x             ; 4
    sta AUDF2                           ; 4
    lda sfx_step_ctl - 1,x              ; 4
    sta AUDC2                           ; 4
    inx                                 ; 2
    cpx #(SFX_STEP_LEN + 1)             ; 2
    bcc @step_store                     ; 2/3
    ldx #0                              ; 2     Final step (AUDC2=0) written -> go idle
@step_store
    stx sfx_step_idx                    ; 4

@chk_jump
    lda sfx_jump_idx                    ; 4
    beq @idle                           ; 2/3   0 = idle -> 0 CH1 writes
    tax                                 ; 2     X = 1..SFX_JUMP_LEN
    lda sfx_jump_freq - 1,x             ; 4
    sta AUDF1                           ; 4
    lda sfx_jump_ctl - 1,x              ; 4
    sta AUDC1                           ; 4
    inx                                 ; 2
    cpx #(SFX_JUMP_LEN + 1)             ; 2
    bcc @jump_store                     ; 2/3
    ldx #0                              ; 2     Final step (AUDC1=0) written -> go idle
@jump_store
    stx sfx_jump_idx                    ; 4
@idle
    rts                                 ; 6
.endp
