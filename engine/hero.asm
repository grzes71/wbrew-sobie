; ==============================================================================
; ENGINE/HERO.ASM — Hero 4-Color Sprite Physics, Animation & PMG Renderer
; Target: MOS 6502 (official opcodes only), Single-Line PMG ($3800, $3C00=P0, $3D00=P1)
; ==============================================================================

; --- Screen / PMG Coordinate Constants ---
PLAYFIELD_LEFT_CC       = 48        ; Left edge of 40-cell ANTIC 4 playfield in color clocks
PLAYFIELD_WIDTH_CC      = ROOM_WIDTH * 4 ; 160 playfield color clocks (cols 0..39)
PLAYFIELD_TOP_PMG_Y     = 37        ; PMG scanline matching playfield row 0 top (8+8+4 blank + 8 status + 1 blank = 29 -> +8 = 37)
PLAYFIELD_HEIGHT        = ROOM_HEIGHT * 8 ; 192 scanlines (rows 0..23)
PLAYFIELD_BOTTOM_PMG_Y  = PLAYFIELD_TOP_PMG_Y + PLAYFIELD_HEIGHT ; 229 (first line below playfield)
HERO_TOP_TO_PF_BOTTOM   = PLAYFIELD_TOP_PMG_Y - HERO_SPRITE_HEIGHT ; 13 (top_pmg = bottom_pf + 13)
HERO_MIN_PMG_Y          = PLAYFIELD_TOP_PMG_Y ; Top clamp preventing PMG_P0/PMG_P1 underflow
HERO_BOTTOM_EDGE_PMG_Y  = PLAYFIELD_BOTTOM_PMG_Y - HERO_SPRITE_HEIGHT ; 205 (feet flush at row 23 bottom)

; --- Room Edge Transition Request Codes (zp_room_change_req / zp_room_edge_hit) ---
ROOM_EDGE_NONE          = 0
ROOM_EDGE_LEFT          = 1
ROOM_EDGE_RIGHT         = 2
ROOM_EDGE_UP            = 3
ROOM_EDGE_DOWN          = 4

; --- Hero Rendering, Movement & Collision Constants ---
HERO_SIZE               = 0         ; Normal width (SIZEP0 = SIZEP1 = 0, 1 cc per pixel = 8 cc total)
HERO_COLLISION_WIDTH_CC = HERO_SPRITE_WIDTH_CC ; Horizontal collision footprint width (8 cc, tunable)
HERO_MAX_X_CC           = PLAYFIELD_WIDTH_CC - HERO_COLLISION_WIDTH_CC ; 152 (rightmost valid x)
HERO_WALK_STEP_CC       = 1         ; Horizontal step per move tick (cc, 1..4)
HERO_WALK_SPEED_SUBSTEPS = 3        ; Grounded frames per walk step (3 = 1/3 cc/frame, closest uniform to +25% of 0.25)
HERO_WALK_ANIM_TICKS    = 5         ; PAL frames per walk anim frame (~+50% vs prior 8-frame pace)
HERO_WALK_SPEED_CC      = HERO_WALK_STEP_CC ; Tunable step size alias
HERO_JUMP_SPEED_CC      = 1         ; Tunable ballistic jump horizontal speed (cc/frame, 1..4)
HERO_JUMP_COOLDOWN_FRAMES = 50      ; Tunable grounded/ladder pause between jumps (50 PAL frames = 1.0 s)
HERO_CLIMB_SPEED        = 1         ; Tunable vertical ladder climb/descend speed (scanlines/frame, 1..4)
HERO_FACING_RIGHT       = 0
HERO_FACING_LEFT        = 1
HERO_START_FACING       = HERO_FACING_RIGHT
HERO_JUMP_DIR_NONE      = $FF       ; Sentinel for vertical-only jump/fall (no jump X velocity)

; --- Hero State Machine Constants ---
HERO_STATE_STANDING     = 0
HERO_STATE_FALLING      = 1
HERO_STATE_JUMPING      = 2
HERO_STATE_SQUATTING    = 3
HERO_STATE_ON_LADDER    = 4
HERO_STATE_SHOOTING     = 5
HERO_STAND_SET          = HERO_WALK_RIGHT
HERO_STAND_FRAME        = 0
HERO_FALL_SET           = HERO_FALL
HERO_LADDER_SET         = HERO_UP_DOWN

; --- Joystick 0 Input Masks & Decoded Commands (zp_joy_curr, 0 = pressed) ---
JOY_MASK_UP             = $01
JOY_MASK_DOWN           = $02
JOY_MASK_LEFT           = $04
JOY_MASK_RIGHT          = $08
JOY_MASK_ALL            = $0F

HERO_CMD_NONE           = 0
HERO_CMD_WALK_RIGHT     = 1
HERO_CMD_WALK_LEFT      = 2
HERO_CMD_JUMP_RIGHT     = 3
HERO_CMD_JUMP_LEFT      = 4
HERO_CMD_SQUAT_RIGHT    = 5
HERO_CMD_SQUAT_LEFT     = 6
HERO_CMD_SQUAT          = 7         ; DOWN only: squat keeping current zp_hero_facing
HERO_CMD_CLIMB_UP       = 8         ; UP only: grab ladder if behind hero, else vertical jump on fresh press

; --- Room Gameplay PMG Hardware Modes ---
GAME_DMACTL             = $3E       ; Normal PF ($02) + Missiles DMA ($04) + Players DMA ($08) + 1-line PMG ($10) + DL DMA ($20)
GAME_GRACTL             = $03       ; Players + Missiles display enabled
GAME_PRIOR              = $21       ; P0..P3 in front of PF ($01) + P0|P1 OR-color mix ($20), bit 4 clear (5th player OFF)

; --- Hero Hurt Red-Blink Constants (visual only, PAL 50 Hz frames) ---
HERO_HURT_BLINK_FRAMES  = 4         ; Half-period in PAL frames (~6.25 Hz full cycle)
HERO_HURT_TAIL_FRAMES   = 12        ; Tail duration in PAL frames after last damage

; --- Fall Damage Constants (tunable; short drops & ordinary jumps never hurt) ---
HERO_FALL_SAFE_SCANLINES = 32       ; Safe fall distance in scanlines (4 cells; must be > HERO_JUMP_HEIGHT)
HERO_FALL_DMG_PER_CELL  = 5         ; Energy lost per full 8 scanlines above HERO_FALL_SAFE_SCANLINES (1..255)

; --- Falling Vertical Step Table (PAL 1/50 s scanlines/frame, max <= 8 to prevent tunnelling) ---
hero_fall_steps
    dta 1, 1, 2, 2, 3, 3, 4
HERO_FALL_STEP_COUNT    = * - hero_fall_steps
HERO_FALL_MAX_STEP      = 4

; --- Jumping Vertical Step Table (decelerating rise, 27 scanlines = 3.375 cells, max <= 8) ---
hero_jump_steps
    dta 4, 4, 3, 3, 3, 2, 2, 2, 1, 1, 1, 1
HERO_JUMP_STEP_COUNT    = * - hero_jump_steps
HERO_JUMP_MAX_STEP      = 4
HERO_JUMP_HEIGHT        = 27
HERO_VJUMP_HEADROOM_ROWS = HERO_JUMP_HEIGHT / 8       ; 3 rows above head (24 px; allows <8-scanline ceiling bump on 27-px arc)

; --- Joystick 0 Command Lookup Table (16 entries indexed by zp_joy_curr & $0F, active-low %RLDU) ---
hero_joy_cmd_tbl
    dta HERO_CMD_NONE           ; $0 (%0000): all held -> neutral
    dta HERO_CMD_NONE           ; $1 (%0001): D+L+R -> neutral
    dta HERO_CMD_NONE           ; $2 (%0010): U+L+R -> neutral
    dta HERO_CMD_NONE           ; $3 (%0011): L+R -> neutral
    dta HERO_CMD_NONE           ; $4 (%0100): U+D+R -> neutral
    dta HERO_CMD_SQUAT_RIGHT    ; $5 (%0101): DOWN+RIGHT
    dta HERO_CMD_JUMP_RIGHT     ; $6 (%0110): UP+RIGHT
    dta HERO_CMD_WALK_RIGHT     ; $7 (%0111): RIGHT
    dta HERO_CMD_NONE           ; $8 (%1000): U+D+L -> neutral
    dta HERO_CMD_SQUAT_LEFT     ; $9 (%1001): DOWN+LEFT
    dta HERO_CMD_JUMP_LEFT      ; $A (%1010): UP+LEFT
    dta HERO_CMD_WALK_LEFT      ; $B (%1011): LEFT
    dta HERO_CMD_NONE           ; $C (%1100): UP+DOWN -> neutral
    dta HERO_CMD_SQUAT          ; $D (%1101): DOWN only -> squat facing preserved (or descend ladder)
    dta HERO_CMD_CLIMB_UP       ; $E (%1110): UP only -> grab ladder if behind hero, else vertical jump on fresh press
    dta HERO_CMD_NONE           ; $F (%1111): centre -> stand still

; --- Facing-Indexed Sprite Set Lookup Tables (SoA: 0=RIGHT, 1=LEFT) ---
hero_stand_set_tbl
    dta HERO_WALK_RIGHT, HERO_WALK_LEFT
hero_jump_set_tbl
    dta HERO_JUMP_RIGHT, HERO_JUMP_LEFT
hero_squat_set_tbl
    dta HERO_SQUAT_RIGHT, HERO_SQUAT_LEFT
hero_shoot_set_tbl
    dta HERO_SHOOT_RIGHT, HERO_SHOOT_LEFT

; --- Footstep Sound Frame Table (indexed by walk anim frame 0..4, 1=play, 0=silent) ---
; Shared by HERO_WALK_RIGHT and HERO_WALK_LEFT (exact horizontal mirrors).
; Frame 0: standing contact (both feet flat); Frame 3: front foot lands forward.
hero_step_snd_tbl
    dta 1, 0, 0, 1, 0
HERO_STEP_SND_TBL_LEN   = * - hero_step_snd_tbl

; --- Assembly-Time Safety Invariants ---
    .if HERO_SPRITE_HEIGHT > PLAYFIELD_TOP_PMG_Y
        .error 'HERO_SPRITE_HEIGHT exceeds PLAYFIELD_TOP_PMG_Y (top cell Y=0 underflows PMG_P0)'
    .endif
    .if HERO_MIN_PMG_Y < HERO_SPRITE_HEIGHT
        .error 'HERO_MIN_PMG_Y is below HERO_SPRITE_HEIGHT'
    .endif
    .if HERO_BOTTOM_EDGE_PMG_Y <= HERO_MIN_PMG_Y
        .error 'HERO_BOTTOM_EDGE_PMG_Y must exceed HERO_MIN_PMG_Y'
    .endif
    .if (HERO_COLLISION_WIDTH_CC < 1) || (HERO_COLLISION_WIDTH_CC > PLAYFIELD_WIDTH_CC)
        .error 'HERO_COLLISION_WIDTH_CC must be in 1..PLAYFIELD_WIDTH_CC'
    .endif
    .if (HERO_WALK_STEP_CC < 1) || (HERO_WALK_STEP_CC > 4)
        .error 'HERO_WALK_STEP_CC must be in 1..4 cc (single cell step)'
    .endif
    .if (HERO_WALK_SPEED_SUBSTEPS < 1) || (HERO_WALK_SPEED_SUBSTEPS > 16)
        .error 'HERO_WALK_SPEED_SUBSTEPS must be in 1..16 frames'
    .endif
    .if (HERO_WALK_ANIM_TICKS < 1) || (HERO_WALK_ANIM_TICKS > 255)
        .error 'HERO_WALK_ANIM_TICKS must be in 1..255 PAL ticks'
    .endif
    .if (HERO_JUMP_SPEED_CC < 1) || (HERO_JUMP_SPEED_CC > 4)
        .error 'HERO_JUMP_SPEED_CC must be in 1..4 cc (single cell step)'
    .endif
    .if (HERO_CLIMB_SPEED < 1) || (HERO_CLIMB_SPEED > 4)
        .error 'HERO_CLIMB_SPEED must be in 1..4 scanlines/frame'
    .endif
    .if (HERO_FALL_MAX_STEP < 1) || (HERO_FALL_MAX_STEP > 8)
        .error 'HERO_FALL_MAX_STEP must be in 1..8 scanlines to guarantee single-boundary crossing'
    .endif
    .if (HERO_JUMP_MAX_STEP < 1) || (HERO_JUMP_MAX_STEP > 8)
        .error 'HERO_JUMP_MAX_STEP must be in 1..8 scanlines to guarantee single-boundary crossing'
    .endif
    .if HERO_JUMP_STEP_COUNT < 1
        .error 'HERO_JUMP_STEP_COUNT must be >= 1'
    .endif
    .if (PLAYFIELD_BOTTOM_PMG_Y + 8) > 256
        .error 'Hero fall-check Y exceeds 8-bit PMG range'
    .endif
    .if (PLAYFIELD_BOTTOM_PMG_Y - 1 + HERO_SPRITE_HEIGHT) > 256
        .error 'Hero max drawn bottom scanline exceeds 8-bit PMG page bounds'
    .endif
    .if (HERO_HURT_BLINK_FRAMES < 1) || (HERO_HURT_BLINK_FRAMES > 255)
        .error 'HERO_HURT_BLINK_FRAMES must be in 1..255'
    .endif
    .if (HERO_HURT_BLINK_FRAMES * 2) > 255
        .error 'HERO_HURT_BLINK_FRAMES * 2 must fit in an unsigned 8-bit byte (<= 255)'
    .endif
    .if (HERO_HURT_TAIL_FRAMES < 1) || (HERO_HURT_TAIL_FRAMES > 255)
        .error 'HERO_HURT_TAIL_FRAMES must be in 1..255'
    .endif
    .if (HERO_JUMP_COOLDOWN_FRAMES < 1) || (HERO_JUMP_COOLDOWN_FRAMES > 255)
        .error 'HERO_JUMP_COOLDOWN_FRAMES must be in 1..255 PAL frames'
    .endif
    .if (HERO_FALL_SAFE_SCANLINES <= HERO_JUMP_HEIGHT) || (HERO_FALL_SAFE_SCANLINES > 255)
        .error 'HERO_FALL_SAFE_SCANLINES must be in (HERO_JUMP_HEIGHT+1)..255 so ordinary jumps never hurt'
    .endif
    .if (HERO_FALL_DMG_PER_CELL < 1) || (HERO_FALL_DMG_PER_CELL > 255)
        .error 'HERO_FALL_DMG_PER_CELL must be in 1..255'
    .endif
    .if (HERO_VJUMP_HEADROOM_ROWS < 1) || (HERO_VJUMP_HEADROOM_ROWS > ROOM_HEIGHT)
        .error 'HERO_VJUMP_HEADROOM_ROWS must be in 1..ROOM_HEIGHT'
    .endif
    .if (HERO_VJUMP_HEADROOM_ROWS * 8 + 7) < HERO_JUMP_HEIGHT
        .error 'HERO_VJUMP_HEADROOM_ROWS * 8 must be within 7 scanlines of HERO_JUMP_HEIGHT'
    .endif

; ------------------------------------------------------------------------------
; hero_pmg_clear — Clears all 256 bytes of PMG_P0 ($3C00..$3CFF) and PMG_P1 ($3D00..$3DFF)
; ------------------------------------------------------------------------------
.proc hero_pmg_clear
    lda #0
    tax
@loop
    sta PMG_P0,x
    sta PMG_P1,x
    inx
    bne @loop
    rts
.endp
hero_pmg_clear_p0 = hero_pmg_clear

; ------------------------------------------------------------------------------
; hero_pmg_erase_drawn — Clears the HERO_SPRITE_HEIGHT lines previously drawn at
;                        zp_hero_draw_y in both PMG_P0 and PMG_P1 (hard-clipped < 256)
; ------------------------------------------------------------------------------
.proc hero_pmg_erase_drawn
    lda zp_hero_drawn                   ; 3
    beq @done                           ; 2/3
    ldx zp_hero_draw_y                  ; 3
    ldy #HERO_SPRITE_HEIGHT             ; 2
    lda #0                              ; 2
@loop
    sta PMG_P0,x                        ; 5
    sta PMG_P1,x                        ; 5
    dey                                 ; 2
    beq @done_clear                     ; 2/3
    inx                                 ; 2
    bne @loop                           ; 2/3   Hard-clip at byte 255 (never wrap to 0)
@done_clear
    lda #0                              ; 2
    sta zp_hero_drawn                   ; 3
    sta zp_hero_dirty                   ; 3
@done
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; _hero_write_normal_colors — Writes HERO_COLOR0/1 to both shadow & hardware regs
; Clobbers: A
; ------------------------------------------------------------------------------
.proc _hero_write_normal_colors
    lda #HERO_COLOR0                    ; 2  (2)
    sta PCOLR0                          ; 4  (6)
    sta COLPM0                          ; 4  (10)
    lda #HERO_COLOR1                    ; 2  (12)
    sta PCOLR1                          ; 4  (16)
    sta COLPM1                          ; 4  (20)
    rts                                 ; 6  (26)
.endp

; ------------------------------------------------------------------------------
; hero_hurt_update — Advances hero damage red-blink state once per frame
; Idle fast path: load hero_hurt_timer + branch (no register writes).
; Writes PCOLR0/1 & COLPM0/1 only when the displayed colour changes.
; Clobbers: A, X
; ------------------------------------------------------------------------------
.proc hero_hurt_update
    lda hero_hurt_timer                 ; 4  (4)  Idle check
    beq @idle                           ; 2/3(6/7) 0 = idle -> fast exit
    dec hero_hurt_timer                 ; 6  (12) Tick tail countdown
    beq @end_hurt                       ; 2/3(14/15) Reached 0 -> force-restore normal if red

    inc hero_hurt_phase                 ; 6  (20) Advance phase independently of re-arming
    lda hero_hurt_phase                 ; 4  (24)
    cmp #1                              ; 2  (26) Entering red half (from idle or wrap)?
    beq @set_red                        ; 2/3(28/29)
    cmp #(HERO_HURT_BLINK_FRAMES * 2)   ; 2  (30) End of full period?
    bne @chk_normal                     ; 2/3(32/33)
    ldx #0                              ; 2  (34)
    stx hero_hurt_phase                 ; 4  (38) Wrap phase to 0 for next tick's 1 (red)
@chk_normal
    cmp #(HERO_HURT_BLINK_FRAMES + 1)   ; 2  (40) Entering normal half?
    beq @set_normal                     ; 2/3(42/43)
@idle
    rts                                 ; 6  (13 idle / 46 no-write / 54 wrap)

@set_red
    lda #HERO_HURT_COLOR0               ; 2  (31)
    sta PCOLR0                          ; 4  (35)
    sta COLPM0                          ; 4  (39)
    lda #HERO_HURT_COLOR1               ; 2  (41)
    sta PCOLR1                          ; 4  (45)
    sta COLPM1                          ; 4  (49)
    rts                                 ; 6  (55)

@set_normal
    jmp _hero_write_normal_colors       ; 3+ (46 + 26 = 72) Tail call

@end_hurt
    ldx hero_hurt_phase                 ; 4  (19)
    beq @idle                           ; 2/3(21/22) Already normal -> no register writes
    lda #0                              ; 2  (23)
    sta hero_hurt_phase                 ; 4  (27)
    cpx #(HERO_HURT_BLINK_FRAMES + 1)   ; 2  (29)
    bcs @idle                           ; 2/3(31/32) In normal half -> no register writes
    jmp _hero_write_normal_colors       ; 3+ (34 + 26 = 60) Was red -> restore normal
.endp

; ------------------------------------------------------------------------------
; hero_pmg_disable — Cleanly disables PMG when leaving STATE_GAME
; ------------------------------------------------------------------------------
.proc hero_pmg_disable
    lda #0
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
    sta zp_hero_drawn
    sta zp_hero_dirty
    sta hero_hurt_timer
    sta hero_hurt_phase
    sta hero_jump_cooldown
    jsr _hero_write_normal_colors
    lda #JOY_MASK_UP
    sta hero_prev_up
    jsr hero_pmg_clear
    lda #$22                    ; Normal playfield + DL DMA only (PMG DMA off)
    sta SDMCTL
    sta DMACTL
    rts
.endp

; ------------------------------------------------------------------------------
; hero_footprint_cols — Computes cell columns overlapped by hero collision width
; Outputs:
;   A = col_left = zp_hero_x / 4
;   X = col_right = (zp_hero_x + HERO_COLLISION_WIDTH_CC - 1) / 4
; ------------------------------------------------------------------------------
.proc hero_footprint_cols
    lda zp_hero_x                       ; 3
    clc                                 ; 2
    adc #(HERO_COLLISION_WIDTH_CC - 1)  ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    tax                                 ; 2     X = col_right
    lda zp_hero_x                       ; 3
    lsr                                 ; 2
    lsr                                 ; 2     A = col_left
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_check_support — Checks whether hero bottom sits on a blocked OR ladder row
; Outputs:
;   C = 1 if bottom % 8 == 0 and row (bottom / 8) is blocked or ladder within footprint
; ------------------------------------------------------------------------------
.proc hero_check_support
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #HERO_TOP_TO_PF_BOTTOM          ; 2     A = bottom_pf (exclusive)
    tay                                 ; 2
    and #$07                            ; 2
    bne @unsupported                    ; 2/3   Not aligned to 8-scanline cell boundary
    tya                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     A = row at bottom boundary
    pha                                 ; 3
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp                     ; 3
    pla                                 ; 4
    tay                                 ; 2     Y = support row
    lda zp_hero_tmp                     ; 3     A = col_left
    jmp row_range_support               ; 3+    Returns C=1 supported / C=0 unsupported
@unsupported
    lda #0                              ; 2
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_check_vjump_headroom — Checks that all HERO_VJUMP_HEADROOM_ROWS rows
;                             strictly above the hero's head are unblocked over
;                             hero_footprint_cols. Rows above row 0 do not block.
; Outputs:
;   C = 1 if headroom is clear (vertical jump allowed), C = 0 if blocked
; Clobbers:
;   A, X, Y, zp_hero_tmp, zp_hero_tmp2, zp_hero_tmp3, zp_room_*
; ------------------------------------------------------------------------------
.proc hero_check_vjump_headroom
    lda zp_hero_y                       ; 3  (3)
    sec                                 ; 2  (5)
    sbc #PLAYFIELD_TOP_PMG_Y            ; 2  (7)  head_pf = zp_hero_y - 37
    bcc @ok                             ; 2/3(9/10) Above row 0 -> allowed (clamps at top)
    lsr                                 ; 2  (11)
    lsr                                 ; 2  (13)
    lsr                                 ; 2  (15) A = head_row (0..23)
    beq @ok                             ; 2/3(17/18) head_row == 0 -> no rows above -> allowed
    sec                                 ; 2  (19)
    sbc #1                              ; 2  (21) A = cur_row = head_row - 1
    sta zp_hero_tmp2                    ; 3  (24) cur_row (walks upward toward min_row)
    sec                                 ; 2  (26)
    sbc #(HERO_VJUMP_HEADROOM_ROWS - 1) ; 2  (28) min_row = head_row - HERO_VJUMP_HEADROOM_ROWS
    bcs @min_ok                         ; 2/3(30/31)
    lda #0                              ; 2  (32) Clamp min_row at row 0 (rows < 0 never block)
@min_ok
    sta zp_hero_tmp3                    ; 3  (34) min_row (inclusive)

    jsr hero_footprint_cols             ; 6+ (40+24=64) A = col_left, X = col_right
    sta zp_hero_tmp                     ; 3  (67) Save col_left
    txa                                 ; 2  (69)
    pha                                 ; 3  (72) Stack: [col_right]

@row_loop
    pla                                 ; 4  (+4) A = col_right
    pha                                 ; 3  (+7) Keep col_right on stack
    tax                                 ; 2  (+9) X = col_right
    lda zp_hero_tmp                     ; 3  (+12) A = col_left
    ldy zp_hero_tmp2                    ; 3  (+15) Y = cur_row
    jsr row_range_blocked               ; 6+ (+21+) C=1 if any footprint col blocked in cur_row
    bcs @blocked                        ; 2/3(+23/24)
    lda zp_hero_tmp2                    ; 3  (+26)
    cmp zp_hero_tmp3                    ; 3  (+29) Reached min_row?
    beq @clear_pop                      ; 2/3(+31/32)
    dec zp_hero_tmp2                    ; 5  (+36) Next row upward
    bpl @row_loop                       ; 3  (+39) Unconditional (cur_row >= 0)

@clear_pop
    pla                                 ; 4  Discard col_right
@ok
    sec                                 ; 2  C = 1 (clear -> allowed)
    rts                                 ; 6

@blocked
    pla                                 ; 4  Discard col_right
    clc                                 ; 2  C = 0 (blocked -> denied)
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_check_jump_clearance_1 — Zero-rise launch gate for diagonal & ladder FIRE jumps.
;                               Denies launch iff head is on a row boundary
;                               ((zp_hero_y - PLAYFIELD_TOP_PMG_Y) & 7 == 0) AND
;                               row (head_row - 1) is blocked over hero_footprint_cols.
;                               Unaligned Y (e.g. mid-ladder) and head_row == 0 are allowed.
; Outputs:
;   C = 1 if jump launch is allowed, C = 0 if blocked (zero-rise ceiling)
; Clobbers:
;   A, X, Y, zp_hero_tmp2, zp_room_*
; ------------------------------------------------------------------------------
.proc hero_check_jump_clearance_1
    lda zp_hero_y                       ; 3  (3)
    sec                                 ; 2  (5)
    sbc #PLAYFIELD_TOP_PMG_Y            ; 2  (7)  head_pf = zp_hero_y - 37
    bcc @ok                             ; 2/3(9/10) Above row 0 -> allowed
    tay                                 ; 2  (11)
    and #$07                            ; 2  (13) Aligned to 8-scanline row boundary?
    bne @ok                             ; 2/3(15/16) Unaligned (e.g. mid-ladder) -> partial rise allowed
    tya                                 ; 2  (17)
    lsr                                 ; 2  (19)
    lsr                                 ; 2  (21)
    lsr                                 ; 2  (23) A = head_row (0..23)
    beq @ok                             ; 2/3(25/26) head_row == 0 -> rows above 0 never block -> allowed
    sec                                 ; 2  (27)
    sbc #1                              ; 2  (29) A = head_row - 1
    sta zp_hero_tmp2                    ; 3  (32) Save row above head
    jsr hero_footprint_cols             ; 6+ (38+24=62) A = col_left, X = col_right
    ldy zp_hero_tmp2                    ; 3  (65) Y = head_row - 1
    jsr row_range_blocked               ; 6+ (71+) C=1 if blocked, C=0 if clear
    bcs @blocked                        ; 2/3
@ok
    sec                                 ; 2  C = 1 (clear -> allowed)
    rts                                 ; 6
@blocked
    clc                                 ; 2  C = 0 (blocked -> denied)
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_ladder_under_feet — Checks whether hero bottom rests on a ladder cell row
; Outputs:
;   C = 1 if bottom % 8 == 0 and row (bottom / 8) has a ladder in footprint; C = 0 else
; ------------------------------------------------------------------------------
.proc hero_ladder_under_feet
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #HERO_TOP_TO_PF_BOTTOM          ; 2
    tay                                 ; 2
    and #$07                            ; 2
    bne @no                             ; 2/3
    tya                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     A = support row
    pha                                 ; 3
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp                     ; 3
    pla                                 ; 4
    tay                                 ; 2     Y = support row
    lda zp_hero_tmp                     ; 3     A = col_left
    jmp row_range_ladder                ; 3+
@no
    lda #0                              ; 2
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_can_descend_ladder — True iff support row has ladder AND no blockable cell
; Outputs:
;   C = 1 if hero can descend into ladder shaft below feet; C = 0 otherwise
; ------------------------------------------------------------------------------
.proc hero_can_descend_ladder
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #HERO_TOP_TO_PF_BOTTOM          ; 2
    tay                                 ; 2
    and #$07                            ; 2
    bne @no                             ; 2/3
    tya                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     A = support row
    sta zp_hero_tmp2                    ; 3
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp                     ; 3
    stx zp_hero_tmp3                    ; 3
    ldy zp_hero_tmp2                    ; 3
    jsr row_range_ladder                ; 6+
    bcc @no                             ; 2/3
    lda zp_hero_tmp                     ; 3     A = col_left
    ldx zp_hero_tmp3                    ; 3     X = col_right
    ldy zp_hero_tmp2                    ; 3     Y = support row
    jsr row_range_blocked               ; 6+
    bcs @no                             ; 2/3   Partially on blockable floor -> cannot descend
    sec                                 ; 2
    rts                                 ; 6
@no
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_ladder_behind — Tests whether hero body box at (zp_hero_x, zp_hero_y)
;                      overlaps any cell with the ladder tag
; Outputs:
;   C = 1 if ladder overlaps body; C = 0 otherwise
; Clobbers:
;   A, X, Y, zp_hero_tmp, zp_hero_tmp2, zp_hero_tmp3, zp_room_*
; ------------------------------------------------------------------------------
.proc hero_ladder_behind
    lda zp_hero_y                       ; 3
    jsr hero_body_rows                  ; 6+    A = top_row, Y = bot_row
    bcc @no                             ; 2/3
    sta zp_hero_tmp                     ; 3     top_row
    sty zp_hero_tmp2                    ; 3     bot_row
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp3                    ; 3     cur_col = col_left
    txa                                 ; 2
    pha                                 ; 3     Stack: [col_right]
@col_loop
    ldx zp_hero_tmp3                    ; 3     X = cur_col
    lda zp_hero_tmp                     ; 3     A = top_row
    ldy zp_hero_tmp2                    ; 3     Y = bot_row
    jsr col_range_ladder                ; 6+
    bcs @yes                            ; 2/3
    pla                                 ; 4     A = col_right
    cmp zp_hero_tmp3                    ; 3
    beq @no                             ; 2/3
    bcc @no                             ; 2/3
    pha                                 ; 3
    inc zp_hero_tmp3                    ; 5
    bne @col_loop                       ; 3
@yes
    pla                                 ; 4     Discard col_right
    sec                                 ; 2
    rts                                 ; 6
@no
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_body_rows — Computes playfield cell row span overlapped by 24-line sprite body
; Inputs:
;   A = hero top PMG scanline (pmg_y)
; Outputs:
;   C = 1, A = top_row (0..23), Y = bot_row (0..23) if body overlaps playfield
;   C = 0 if body lies completely outside playfield rows 0..23
; Note: Excludes the support row below the feet (last body line = pmg_y + 23 = pf y - 9).
; ------------------------------------------------------------------------------
.proc hero_body_rows
    pha                                 ; 3     Save pmg_y
    sec                                 ; 2
    sbc #(HERO_TOP_TO_PF_BOTTOM + 1)    ; 2     A = pmg_y - 14 = last body scanline in PF
    bcc @none_pop                       ; 2/3   Entirely above playfield row 0
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     A = bot_row
    cmp #ROOM_HEIGHT                    ; 2
    bcc @bot_ok                         ; 2/3
    lda #(ROOM_HEIGHT - 1)              ; 2     Clamp bot_row to 23
@bot_ok
    tay                                 ; 2     Y = bot_row
    pla                                 ; 4     Restore pmg_y
    sec                                 ; 2
    sbc #PLAYFIELD_TOP_PMG_Y            ; 2     A = pmg_y - 37 = top scanline in PF
    bcc @top_zero                       ; 2/3   Head above playfield top -> top_row = 0
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     A = top_row
    cmp #ROOM_HEIGHT                    ; 2
    bcs @none                           ; 2/3   Entirely below row 23
    sec                                 ; 2
    rts                                 ; 6
@top_zero
    lda #0                              ; 2
    sec                                 ; 2
    rts                                 ; 6
@none_pop
    pla                                 ; 4
@none
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_blocked_at — Tests whether hero collision box at (X, A) overlaps any blocked cell
; Inputs:
;   X = candidate X in playfield color clocks (0..HERO_MAX_X_CC)
;   A = candidate PMG top scanline
; Outputs:
;   C = 1 if blocked, C = 0 if unblocked
; Clobbers:
;   A, X, Y, zp_hero_tmp, zp_hero_tmp2, zp_hero_tmp3, zp_room_*
; ------------------------------------------------------------------------------
.proc hero_blocked_at
    stx zp_hero_tmp3                    ; 3     Save cand_x
    jsr hero_body_rows                  ; 6+    A = top_row, Y = bot_row
    bcc @free                           ; 2/3
    sta zp_hero_tmp                     ; 3     top_row
    sty zp_hero_tmp2                    ; 3     bot_row

    lda zp_hero_tmp3                    ; 3
    clc                                 ; 2
    adc #(HERO_COLLISION_WIDTH_CC - 1)  ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    pha                                 ; 3     Stack: [col_right]
    lda zp_hero_tmp3                    ; 3
    lsr                                 ; 2
    lsr                                 ; 2
    sta zp_hero_tmp3                    ; 3     cur_col = col_left

@col_loop
    ldx zp_hero_tmp3                    ; 3     X = cur_col
    lda zp_hero_tmp                     ; 3     A = top_row
    ldy zp_hero_tmp2                    ; 3     Y = bot_row
    jsr col_range_blocked               ; 6+
    bcs @hit                            ; 2/3
    pla                                 ; 4     A = col_right
    cmp zp_hero_tmp3                    ; 3     cur_col == col_right?
    beq @free                           ; 2/3
    bcc @free                           ; 2/3
    pha                                 ; 3     Push col_right back
    inc zp_hero_tmp3                    ; 5
    bne @col_loop                       ; 3     Unconditional (cur_col >= 1)

@hit
    pla                                 ; 4     Discard col_right
    sec                                 ; 2
    rts                                 ; 6
@free
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_try_step_x — Attempts horizontal move in dir A by step Y (1..4 cc)
;                   Clamps to screen edges [0..HERO_MAX_X_CC] and flushes to cell edge.
; Inputs:
;   A = direction (HERO_FACING_RIGHT=0 / HERO_FACING_LEFT=1)
;   Y = step in color clocks (1..4)
; Outputs:
;   C = 1 if zp_hero_x changed (and sets zp_hero_dirty = 1), C = 0 if stopped
; ------------------------------------------------------------------------------
.proc hero_try_step_x
    pha                                 ; 3     Stack: [dir]
    sty zp_hero_tmp                     ; 3     Save step (1..4)
    cmp #HERO_FACING_RIGHT              ; 2
    bne @calc_left                      ; 2/3

    lda zp_hero_x                       ; 3
    clc                                 ; 2
    adc zp_hero_tmp                     ; 3
    bcs @r_clamp                        ; 2/3
    cmp #(HERO_MAX_X_CC + 1)            ; 2
    bcc @cand_ready                     ; 2/3
@r_clamp
    lda #HERO_MAX_X_CC                  ; 2
    jmp @cand_ready                     ; 3

@calc_left
    lda zp_hero_x                       ; 3
    sec                                 ; 2
    sbc zp_hero_tmp                     ; 3
    bcs @cand_ready                     ; 2/3
    lda #0                              ; 2

@cand_ready
    cmp zp_hero_x                       ; 3
    bne @has_cand                       ; 2/3
    pla                                 ; 4     A = dir (Stack empty)
    cmp #HERO_FACING_RIGHT              ; 2
    bne @edge_left                      ; 2/3
    lda #ROOM_EDGE_RIGHT                ; 2
    bne @set_edge                       ; 3     Unconditional (non-zero)
@edge_left
    lda #ROOM_EDGE_LEFT                 ; 2
@set_edge
    sta zp_room_edge_hit                ; 3     Signal horizontal room edge push
    clc                                 ; 2
    rts                                 ; 6
@has_cand
    tax                                 ; 2     X = cand_x
    pha                                 ; 3     Stack: [dir, cand_x]
    lda zp_hero_tmp                     ; 3
    pha                                 ; 3     Stack: [dir, cand_x, step]
    lda zp_hero_y                       ; 3
    jsr hero_blocked_at                 ; 6+    Tests [top_row..bot_row] at (X=cand_x, A=y)
    bcc @commit_cand                    ; 2/3

    pla                                 ; 4     A = step (Stack: [dir, cand_x])
    cmp #2                              ; 2
    bcc @pop2_no_move                   ; 2/3   step == 1 is already flush
    pla                                 ; 4     A = cand_x (Stack: [dir])
    tay                                 ; 2     Y = cand_x
    pla                                 ; 4     A = dir (Stack empty)
    cmp #HERO_FACING_RIGHT              ; 2
    bne @l_flush                        ; 2/3

    ; Blocked moving right with step > 1: snap flush to ((cand_x + W - 1) & $FC) - W
    tya                                 ; 2
    clc                                 ; 2
    adc #(HERO_COLLISION_WIDTH_CC - 1)  ; 2
    and #$FC                            ; 2
    sec                                 ; 2
    sbc #HERO_COLLISION_WIDTH_CC        ; 2
    cmp zp_hero_x                       ; 3
    beq @no_move                        ; 2/3
    bcc @no_move                        ; 2/3
    bcs @check_flush                    ; 3     Unconditional (flush_x > zp_hero_x)

@l_flush
    ; Blocked moving left with step > 1: snap flush to (cand_x & $FC) + 4
    tya                                 ; 2
    and #$FC                            ; 2
    clc                                 ; 2
    adc #4                              ; 2
    cmp zp_hero_x                       ; 3
    bcs @no_move                        ; 2/3   Must move strictly left (< zp_hero_x)

@check_flush
    pha                                 ; 3     Stack: [flush_x]
    tax                                 ; 2     X = flush_x
    lda zp_hero_y                       ; 3
    jsr hero_blocked_at                 ; 6+
    bcs @pop1_no_move                   ; 2/3
    pla                                 ; 4     A = flush_x
    jmp @commit_a                       ; 3

@commit_cand
    pla                                 ; 4     Discard step
    pla                                 ; 4     A = cand_x
    tax                                 ; 2
    pla                                 ; 4     Discard dir
    txa                                 ; 2     A = cand_x
@commit_a
    sta zp_hero_x                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    sec                                 ; 2
    rts                                 ; 6

@pop2_no_move
    pla                                 ; 4     Discard cand_x
@pop1_no_move
    pla                                 ; 4     Discard dir / flush_x
@no_move
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_try_ladder_step_x — Sideways move on ladder in dir A by step Y (1..4 cc)
;                          Enforces screen edges, blockable walls, AND ladder columns.
; Inputs:
;   A = direction (HERO_FACING_RIGHT=0 / HERO_FACING_LEFT=1)
;   Y = step in color clocks (1..4)
; Outputs:
;   C = 1 if zp_hero_x changed (and sets zp_hero_dirty = 1), C = 0 if stopped
; ------------------------------------------------------------------------------
.proc hero_try_ladder_step_x
    pha                                 ; 3     Stack: [dir]
    sty zp_hero_tmp                     ; 3     Save step
    cmp #HERO_FACING_RIGHT              ; 2
    bne @calc_left                      ; 2/3

    lda zp_hero_x                       ; 3
    clc                                 ; 2
    adc zp_hero_tmp                     ; 3
    bcs @r_clamp                        ; 2/3
    cmp #(HERO_MAX_X_CC + 1)            ; 2
    bcc @cand_ready                     ; 2/3
@r_clamp
    lda #HERO_MAX_X_CC                  ; 2
    jmp @cand_ready                     ; 3

@calc_left
    lda zp_hero_x                       ; 3
    sec                                 ; 2
    sbc zp_hero_tmp                     ; 3
    bcs @cand_ready                     ; 2/3
    lda #0                              ; 2

@cand_ready
    cmp zp_hero_x                       ; 3
    beq @pop1_no                        ; 2/3   Clamped against screen edge
    pha                                 ; 3     Stack: [dir, cand_x]
    tax                                 ; 2     X = cand_x
    lda zp_hero_y                       ; 3
    jsr hero_blocked_at                 ; 6+    Reject entry into blockable walls
    bcs @pop2_no                        ; 2/3

    ; Leading edge column of cand_x must overlap ladder within body rows
    lda zp_hero_y                       ; 3
    jsr hero_body_rows                  ; 6+    A = top_row, Y = bot_row
    bcc @pop2_no                        ; 2/3
    sta zp_hero_tmp                     ; 3     top_row
    sty zp_hero_tmp2                    ; 3     bot_row

    pla                                 ; 4     A = cand_x (Stack: [dir])
    tay                                 ; 2     Y = cand_x
    pla                                 ; 4     A = dir (Stack empty)
    cmp #HERO_FACING_RIGHT              ; 2
    bne @lead_left                      ; 2/3
    tya                                 ; 2     A = cand_x
    pha                                 ; 3     Stack: [cand_x]
    clc                                 ; 2
    adc #(HERO_COLLISION_WIDTH_CC - 1)  ; 2
    lsr                                 ; 2
    lsr                                 ; 2     leading col_right
    tax                                 ; 2
    jmp @check_lead                     ; 3
@lead_left
    tya                                 ; 2     A = cand_x
    pha                                 ; 3     Stack: [cand_x]
    lsr                                 ; 2
    lsr                                 ; 2     leading col_left
    tax                                 ; 2
@check_lead
    lda zp_hero_tmp                     ; 3     A = top_row
    ldy zp_hero_tmp2                    ; 3     Y = bot_row
    jsr col_range_ladder                ; 6+
    bcc @pop1_no                        ; 2/3   Outside ladder columns

    pla                                 ; 4     A = cand_x
    sta zp_hero_x                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    sec                                 ; 2
    rts                                 ; 6

@pop2_no
    pla                                 ; 4     Discard cand_x
@pop1_no
    pla                                 ; 4     Discard dir / cand_x
    clc                                 ; 2
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_read_input — Decodes active-low Joystick 0 bits (zp_joy_curr) into HERO_CMD_*
; Outputs:
;   A = HERO_CMD_* (0..8)
; ------------------------------------------------------------------------------
.proc hero_read_input
    lda zp_joy_curr                     ; 3
    and #JOY_MASK_ALL                   ; 2
    tax                                 ; 2
    lda hero_joy_cmd_tbl,x              ; 4
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_tick_anim — Advances current looping animation set timer & frame
; ------------------------------------------------------------------------------
.proc hero_tick_anim
    dec zp_hero_anim_timer              ; 5
    bne @done                           ; 2/3
    ldx zp_hero_anim_set                ; 3
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    inc zp_hero_anim_frame              ; 5
    lda zp_hero_anim_frame              ; 3
    cmp hero_set_count,x                ; 4
    bcc @dirty                          ; 2/3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
@dirty
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
@done
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_tick_walk_anim — Advances walk animation at HERO_WALK_ANIM_TICKS PAL cadence
;                       and triggers footstep SFX on entry into a foot-contact frame.
; ------------------------------------------------------------------------------
.proc hero_tick_walk_anim
    dec zp_hero_anim_timer              ; 5
    bne @done                           ; 2/3
    lda #HERO_WALK_ANIM_TICKS           ; 2
    sta zp_hero_anim_timer              ; 3
    ldx zp_hero_anim_set                ; 3
    inc zp_hero_anim_frame              ; 5
    lda zp_hero_anim_frame              ; 3
    cmp hero_set_count,x                ; 4
    bcc @dirty                          ; 2/3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
@dirty
    tay                                 ; 2     Y = new zp_hero_anim_frame (0..4)
    lda hero_step_snd_tbl,y             ; 4     1 = footstep frame, 0 = silent
    beq @no_step_sfx                    ; 2/3
    sta sfx_step_idx                    ; 4     Start/restart step SFX (step 1)
@no_step_sfx
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
@done
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_enter_standing — Enters STANDING state matching current zp_hero_facing
; ------------------------------------------------------------------------------
.proc hero_enter_standing
    lda #HERO_STATE_STANDING            ; 2
    sta zp_hero_state                   ; 3
    lda #0                              ; 2
    sta zp_hero_fall_idx                ; 3
    sta zp_hero_walk_sub                ; 3
    lda #HERO_JUMP_DIR_NONE             ; 2
    sta zp_hero_jump_dir                ; 3
    ldx zp_hero_facing                  ; 3
    lda hero_stand_set_tbl,x            ; 4
    sta zp_hero_anim_set                ; 3
    lda #HERO_WALK_ANIM_TICKS           ; 2
    sta zp_hero_anim_timer              ; 3
    lda #HERO_STAND_FRAME               ; 2
    sta zp_hero_anim_frame              ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_enter_falling — Enters vertical-only FALLING state (walk-off / unsupported)
; ------------------------------------------------------------------------------
.proc hero_enter_falling
    lda #HERO_STATE_FALLING             ; 2
    sta zp_hero_state                   ; 3
    lda #HERO_FALL_SET                  ; 2
    sta zp_hero_anim_set                ; 3
    ldx #HERO_FALL_SET                  ; 2
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
    sta zp_hero_fall_idx                ; 3
    sta zp_hero_walk_sub                ; 3
    lda #HERO_JUMP_DIR_NONE             ; 2
    sta zp_hero_jump_dir                ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_enter_ladder — Enters ON_LADDER state (gravity disabled, HERO_UP_DOWN set)
; ------------------------------------------------------------------------------
.proc hero_enter_ladder
    lda #HERO_STATE_ON_LADDER           ; 2
    sta zp_hero_state                   ; 3
    lda #HERO_LADDER_SET                ; 2
    sta zp_hero_anim_set                ; 3
    ldx #HERO_LADDER_SET                ; 2
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
    sta zp_hero_fall_idx                ; 3
    sta zp_hero_walk_sub                ; 3
    lda #HERO_JUMP_DIR_NONE             ; 2
    sta zp_hero_jump_dir                ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_enter_shoot — Consumes 1 round via status_ammo_dec, redraws ammo digits,
;                    and enters one-shot SHOOTING state preserving zp_hero_facing
; ------------------------------------------------------------------------------
.proc hero_enter_shoot
    jsr status_ammo_dec                 ; 6+    Decrement 16-bit ammo & redraw cols 37..39
    .ifdef BULLET_RAM_START
    jsr bullets_spawn                   ; 6+    Spawn bullet in free M0/M1 slot
    .endif
    ldx zp_hero_facing                  ; 3
    lda hero_shoot_set_tbl,x            ; 4
    sta zp_hero_anim_set                ; 3
    tax                                 ; 2
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
    sta zp_hero_walk_sub                ; 3
    lda #HERO_JUMP_DIR_NONE             ; 2
    sta zp_hero_jump_dir                ; 3
    lda #HERO_STATE_SHOOTING            ; 2
    sta zp_hero_state                   ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    sta sfx_shot_idx                    ; 4     Start shot SFX from step 0 (safe retrigger)
    jmp hero_pmg_draw                   ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_launch_jump — Shared jump-launch helper (uses current zp_hero_facing &
;                    zp_hero_jump_dir; initializes anim/state and runs first tick)
; ------------------------------------------------------------------------------
.proc hero_launch_jump
    lda #HERO_JUMP_COOLDOWN_FRAMES      ; 2
    sta hero_jump_cooldown              ; 4     Arm jump cooldown (ticks only when not airborne)
    ldx zp_hero_facing                  ; 3
    lda hero_jump_set_tbl,x             ; 4
    sta zp_hero_anim_set                ; 3
    tax                                 ; 2
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
    sta zp_hero_jump_idx                ; 3
    sta zp_hero_walk_sub                ; 3
    lda #HERO_STATE_JUMPING             ; 2
    sta zp_hero_state                   ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    sta sfx_jump_idx                    ; 4     Start/restart jump SFX (step 0)
    jmp hero_update_jump                ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_jump_from_ladder — Consumes zp_fire_pressed and starts normal jump from ladder
; ------------------------------------------------------------------------------
.proc hero_jump_from_ladder
    lda #0                              ; 2
    sta zp_fire_pressed                 ; 3     Consume FIRE so scene does not exit
    lda zp_joy_curr                     ; 3
    and #(JOY_MASK_LEFT | JOY_MASK_RIGHT) ; 2
    cmp #JOY_MASK_RIGHT                 ; 2     LEFT pressed, RIGHT released?
    bne @chk_right                      ; 2/3
    lda #HERO_FACING_LEFT               ; 2
    jmp @launch                         ; 3
@chk_right
    cmp #JOY_MASK_LEFT                  ; 2     RIGHT pressed, LEFT released?
    bne @use_facing                     ; 2/3
    lda #HERO_FACING_RIGHT              ; 2
    jmp @launch                         ; 3
@use_facing
    lda zp_hero_facing                  ; 3
@launch
    sta zp_hero_facing                  ; 3
    sta zp_hero_jump_dir                ; 3
    jmp hero_launch_jump                ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_pmg_draw — Draws current dual-plane (P0+P1) 24-byte hero frame iff zp_hero_dirty != 0,
;                 clearing only vacated scanlines to prevent sprite trails and hard-clipping < 256.
; Trail-elimination rule:
;   - If !zp_hero_drawn: PMG_P0/PMG_P1 are already zero -> clear 0 lines.
;   - Moving down (new_y > old_y, delta = new_y - old_y):
;     * delta < 24 -> clear [old_y .. old_y + delta - 1]
;     * delta >= 24 -> clear all 24 lines at old_y
;   - Moving up (new_y < old_y, delta = old_y - new_y):
;     * delta < 24 -> clear [new_y + 24 .. new_y + 24 + delta - 1] (clipped < 256)
;     * delta >= 24 -> clear all 24 lines at old_y
;   - Same vertical position (new_y == old_y): clear 0 lines.
; ------------------------------------------------------------------------------
.proc hero_pmg_draw
    lda zp_hero_dirty                   ; 3
    bne @redraw                         ; 2/3
    rts                                 ; 6     Fast exit (12 cyc incl. JSR/RTS = 18) when unchanged

@redraw
    ; Compute flat frame index in zp_hero_tmp = hero_set_base[set] + frame
    ldx zp_hero_anim_set                ; 3
    lda hero_set_base,x                 ; 4
    clc                                 ; 2
    adc zp_hero_anim_frame              ; 3
    sta zp_hero_tmp                     ; 3

    ; Clear ONLY vacated bytes when already drawn
    lda zp_hero_drawn                   ; 3
    beq @write_frame                    ; 2/3
    lda zp_hero_y                       ; 3     A = new_y
    cmp zp_hero_draw_y                  ; 3     Compare with old_y
    beq @write_frame                    ; 2/3   Same Y -> 0 bytes to clear
    bcc @moved_up                       ; 2/3

    ; Moved down: delta = new_y - old_y
    sec                                 ; 2
    sbc zp_hero_draw_y                  ; 3
    cmp #HERO_SPRITE_HEIGHT             ; 2
    bcc @down_cnt_ok                    ; 2/3
    lda #HERO_SPRITE_HEIGHT             ; 2
@down_cnt_ok
    tay                                 ; 2     Y = vacated line count (1..24)
    ldx zp_hero_draw_y                  ; 3     X = start clearing at old_y
    jmp @clear_vacated                  ; 3

@moved_up
    lda zp_hero_draw_y                  ; 3     delta = old_y - new_y
    sec                                 ; 2
    sbc zp_hero_y                       ; 3
    cmp #HERO_SPRITE_HEIGHT             ; 2
    bcs @full_old_clear                 ; 2/3
    tay                                 ; 2     Y = vacated count (1..23)
    lda zp_hero_y                       ; 3
    clc                                 ; 2
    adc #HERO_SPRITE_HEIGHT             ; 2
    bcs @write_frame                    ; 2/3   Vacated band lies completely >= 256
    tax                                 ; 2     X = new_y + 24
    jmp @clear_vacated                  ; 3

@full_old_clear
    ldy #HERO_SPRITE_HEIGHT             ; 2
    ldx zp_hero_draw_y                  ; 3

@clear_vacated
    lda #0                              ; 2
@clear_loop
    sta PMG_P0,x                        ; 5
    sta PMG_P1,x                        ; 5
    dey                                 ; 2
    beq @write_frame                    ; 2/3
    inx                                 ; 2
    bne @clear_loop                     ; 2/3   Hard-clip at byte 255 (never wrap to 0)

@write_frame
    ; Copy Plane 0 into PMG_P0 (hard-clipped < 256)
    ldy zp_hero_tmp                     ; 3
    lda hero_frame_p0_lo,y              ; 4
    sta zp_hero_ptr                     ; 3
    lda hero_frame_p0_hi,y              ; 4
    sta zp_hero_ptr+1                   ; 3

    ldy #0                              ; 2
    ldx zp_hero_y                       ; 3
@copy_p0
    lda (zp_hero_ptr),y                 ; 5
    sta PMG_P0,x                        ; 5
    iny                                 ; 2
    cpy #HERO_SPRITE_HEIGHT             ; 2
    beq @done_p0                        ; 2/3
    inx                                 ; 2
    bne @copy_p0                        ; 2/3   Hard-clip at byte 255
@done_p0

    ; Copy Plane 1 into PMG_P1 (hard-clipped < 256)
    ldy zp_hero_tmp                     ; 3
    lda hero_frame_p1_lo,y              ; 4
    sta zp_hero_ptr                     ; 3
    lda hero_frame_p1_hi,y              ; 4
    sta zp_hero_ptr+1                   ; 3

    ldy #0                              ; 2
    ldx zp_hero_y                       ; 3
@copy_p1
    lda (zp_hero_ptr),y                 ; 5
    sta PMG_P1,x                        ; 5
    iny                                 ; 2
    cpy #HERO_SPRITE_HEIGHT             ; 2
    beq @done_p1                        ; 2/3
    inx                                 ; 2
    bne @copy_p1                        ; 2/3   Hard-clip at byte 255
@done_p1

    lda zp_hero_x                       ; 3
    clc                                 ; 2
    adc #PLAYFIELD_LEFT_CC              ; 2
    sta HPOSP0                          ; 4
    sta HPOSP1                          ; 4

    lda zp_hero_y                       ; 3
    sta zp_hero_draw_y                  ; 3
    lda #1                              ; 2
    sta zp_hero_drawn                   ; 3
    lda #0                              ; 2
    sta zp_hero_dirty                   ; 3
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_init — Initializes PMG Players 0 & 1 hardware & places hero at cell (X, Y)
; Inputs:
;   X = start cell column (0..39), Y = start cell row (0..23)
; ------------------------------------------------------------------------------
.proc hero_init
    stx zp_hero_tmp
    sty zp_hero_tmp2

    jsr hero_pmg_clear

    lda #>PMG_BASE
    sta PMBASE
    lda #HERO_SIZE
    sta SIZEP0
    sta SIZEP1
    lda #0
    sta SIZEP2
    sta SIZEP3
    sta SIZEM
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

    lda #0
    sta hero_hurt_timer
    sta hero_hurt_phase
    jsr _hero_write_normal_colors

    lda #GAME_PRIOR
    sta GPRIOR
    sta PRIOR

    lda #GAME_GRACTL
    sta GRACTL

    ; Convert cell (X, Y) -> playfield color clocks & PMG single-line top Y
    ; x_cc = X * 4, bottom_pf = (Y + 1) * 8, top_pmg = bottom_pf + (37 - 24)
    lda zp_hero_tmp
    asl
    asl
    sta zp_hero_x

    lda zp_hero_tmp2
    clc
    adc #1
    asl
    asl
    asl
    clc
    adc #HERO_TOP_TO_PF_BOTTOM
    sta zp_hero_y

    lda #HERO_START_FACING
    sta zp_hero_facing
    lda #0
    sta zp_hero_fall_idx
    sta zp_hero_jump_idx
    sta zp_hero_walk_sub
    sta zp_hero_fell_out
    sta zp_hero_drawn
    sta hero_jump_cooldown
    lda #ROOM_EDGE_NONE
    sta zp_room_change_req
    sta zp_room_edge_hit
    .ifdef TELEPORT_RAM_START
    jsr teleports_reset
    .endif
    lda #HERO_JUMP_DIR_NONE
    sta zp_hero_jump_dir
    lda #JOY_MASK_UP
    sta hero_prev_up

    jsr hero_check_support
    bcc @start_falling
    jsr hero_enter_standing
    jmp @initial_draw

@start_falling
    jsr hero_enter_falling

@initial_draw
    lda #1
    sta zp_hero_dirty
    jsr hero_pmg_draw
    rts
.endp

; ------------------------------------------------------------------------------
; hero_stop_at_edge — Resets grounded walk phase/frame when a horizontal room
;                     transition is blocked by a solid wall at the entry edge
; ------------------------------------------------------------------------------
.proc hero_stop_at_edge
    lda #0                              ; 2
    sta zp_hero_walk_sub                ; 3
    lda zp_hero_anim_frame              ; 3
    cmp #HERO_STAND_FRAME               ; 2
    beq @done                           ; 2/3   Already standing frame -> 0 redraw
    lda #HERO_WALK_ANIM_TICKS           ; 2
    sta zp_hero_anim_timer              ; 3
    lda #HERO_STAND_FRAME               ; 2
    sta zp_hero_anim_frame              ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    jmp hero_pmg_draw                   ; 3+
@done
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_check_room_edge — Evaluates zp_room_edge_hit against current room neighbours
;                        and writes ROOM_EDGE_* to zp_room_change_req iff valid.
; Edge conditions (based on zp_hero_x in 0..152 & zp_hero_y in 37..205):
;   - ROOM_EDGE_LEFT  (1): x == 0 (cols 0..1), stepping left, room_left[cur] != 0
;   - ROOM_EDGE_RIGHT (2): x == HERO_MAX_X_CC (152, cols 38..39), stepping right, room_right[cur] != 0
;   - ROOM_EDGE_UP    (3): ON_LADDER at y == HERO_MIN_PMG_Y (37), holding UP on row 0 ladder, room_up[cur] != 0
;   - ROOM_EDGE_DOWN  (4): ON_LADDER at bottom edge y == 205, holding DOWN on row 23 ladder, room_down[cur] != 0
;   - Always ROOM_EDGE_NONE (0) if zp_hero_fell_out != 0 or cur_room_id == 0.
; ------------------------------------------------------------------------------
.proc hero_check_room_edge
    lda zp_hero_fell_out                ; 3
    bne @none                           ; 2/3   Game over takes precedence
    lda zp_room_edge_hit                ; 3
    beq @none                           ; 2/3   No edge touched this frame
    ldx cur_room_id                     ; 4
    beq @none                           ; 2/3   Standalone harness (no room loaded)
    cmp #ROOM_EDGE_RIGHT                ; 2
    bcc @chk_left                       ; 2/3   1 = LEFT
    beq @chk_right                      ; 2/3   2 = RIGHT
    cmp #ROOM_EDGE_DOWN                 ; 2
    bcc @chk_up                         ; 2/3   3 = UP
    lda room_down,x                     ; 4     4 = DOWN
    bne @req_ok                         ; 2/3
@none
    lda #ROOM_EDGE_NONE                 ; 2
    sta zp_room_change_req              ; 3
    rts                                 ; 6
@chk_left
    lda room_left,x                     ; 4
    beq @none                           ; 2/3
@req_ok
    lda zp_room_edge_hit                ; 3
    sta zp_room_change_req              ; 3
    rts                                 ; 6
@chk_right
    lda room_right,x                    ; 4
    beq @none                           ; 2/3
    bne @req_ok                         ; 3     Unconditional (zp_room_edge_hit != 0)
@chk_up
    lda room_up,x                       ; 4
    beq @none                           ; 2/3
    bne @req_ok                         ; 3     Unconditional (zp_room_edge_hit != 0)
.endp

; ------------------------------------------------------------------------------
; hero_update — Clears per-frame edge mailbox, updates hero state, consumes FIRE,
;               latches UP, then checks room edge
; ------------------------------------------------------------------------------
.proc hero_update
    lda #ROOM_EDGE_NONE                 ; 2
    sta zp_room_edge_hit                ; 3
    sta zp_room_change_req              ; 3
    .ifdef TELEPORT_RAM_START
    lda #TELEPORT_REQ_NONE              ; 2
    sta tp_req_idx                      ; 4
    .endif
    jsr hero_update_state               ; 6+
    lda hero_jump_cooldown              ; 4  (4)  Jump cooldown tick (grounded/ladder only)
    beq @cd_done                        ; 2/3(6/7) 0 = ready -> fast exit (7 cyc)
    lda zp_hero_state                   ; 3  (9)
    cmp #HERO_STATE_FALLING             ; 2  (11)
    beq @cd_done                        ; 2/3(13/14) Airborne (FALLING) -> frozen
    cmp #HERO_STATE_JUMPING             ; 2  (15)
    beq @cd_done                        ; 2/3(17/18) Airborne (JUMPING) -> frozen
    dec hero_jump_cooldown              ; 6  (23) Grounded/ladder -> tick down
@cd_done
    lda #0                              ; 2
    sta zp_fire_pressed                 ; 3     Consume FIRE whether handled or ignored
    lda zp_joy_curr                     ; 3
    and #JOY_MASK_UP                    ; 2
    sta hero_prev_up                    ; 4
    jmp hero_check_room_edge            ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_update_state — Dispatches hero state machine once per frame, then updates PMG P0
; ------------------------------------------------------------------------------
.proc hero_update_state
    lda zp_hero_state                   ; 3
    beq @standing                       ; 2/3
    cmp #HERO_STATE_FALLING             ; 2
    bne @not_fall                       ; 2/3
    jmp hero_update_fall                ; 3
@not_fall
    cmp #HERO_STATE_JUMPING             ; 2
    bne @not_jump                       ; 2/3
    jmp hero_update_jump                ; 3
@not_jump
    cmp #HERO_STATE_SQUATTING           ; 2
    bne @not_squat                      ; 2/3
    jmp hero_update_squat               ; 3
@not_squat
    cmp #HERO_STATE_ON_LADDER           ; 2
    bne @shooting                       ; 2/3
    jmp hero_update_ladder              ; 3
@shooting
    jmp hero_update_shoot               ; 3

@standing
    jsr hero_check_support              ; 6+
    bcs @supported                      ; 2/3
    jsr hero_enter_falling              ; 6+
    jmp hero_pmg_draw                   ; 3+

@supported
    ; Pressing FIRE on a ladder starts a normal jump; on solid ground with ammo > 0
    ; starts one-shot shoot (FIRE with 0 ammo is ignored so normal input continues).
    lda zp_fire_pressed                 ; 3
    beq @no_ladder_fire                 ; 2/3
    jsr hero_ladder_under_feet          ; 6+
    bcc @check_ammo_shoot               ; 2/3
    lda hero_jump_cooldown              ; 4  (4)  Cooldown active -> ignore FIRE (no shot, normal input)
    bne @no_ladder_fire                 ; 2/3(6/7)
    jsr hero_check_jump_clearance_1     ; 6+      Zero-rise ceiling -> ignore FIRE (no shot, normal input)
    bcc @no_ladder_fire                 ; 2/3
    jmp hero_jump_from_ladder           ; 3+
@check_ammo_shoot
    lda hero_ammo_lo                    ; 4
    ora hero_ammo_hi                    ; 4
    beq @no_ladder_fire                 ; 2/3   0 ammo -> ignore FIRE, run normal input
    lda zp_hero_fell_out                ; 3
    bne @no_ladder_fire                 ; 2/3   Hero fell out -> cannot shoot
    .ifdef BULLET_RAM_START
    lda hero_energy                     ; 4
    beq @no_ladder_fire                 ; 2/3   Hero dead (energy == 0) -> cannot shoot
    jsr bullets_has_free_slot           ; 6+    C=1 if M0 or M1 slot free
    bcc @no_ladder_fire                 ; 2/3   Both slots in flight -> block 3rd shot
    .endif
    jmp hero_enter_shoot                ; 3+
@no_ladder_fire
    jsr hero_read_input                 ; 6+    A = HERO_CMD_*
    sta zp_hero_cmd                     ; 3
    beq @cmd_idle                       ; 2/3
    cmp #HERO_CMD_JUMP_RIGHT            ; 2
    bcc @cmd_walk                       ; 2/3   1..2 = WALK_RIGHT / WALK_LEFT
    cmp #HERO_CMD_SQUAT_RIGHT           ; 2
    bcc @cmd_jump                       ; 2/3   3..4 = JUMP_RIGHT / JUMP_LEFT
    cmp #HERO_CMD_CLIMB_UP              ; 2
    bne @cmd_down                       ; 2/3   5..7 = DOWN / DOWN+L / DOWN+R

    ; HERO_CMD_CLIMB_UP (8):
    ; Priority 1 (MECHANIKA.md §2.5.4 / §3.1): inside door interaction area on ground ->
    ;   fresh UP triggers/unlocks teleport; held or locked UP does nothing (@cmd_idle).
    ; Priority 2: grab ladder if behind hero.
    ; Priority 3: vertical jump on fresh UP press.
    .ifdef TELEPORT_RAM_START
    jsr teleport_try_activate           ; 6+      C=1 iff inside a door interaction area
    bcs @cmd_idle_door                  ; 2/3     Door area takes priority over ladder & vjump
    .endif
    jsr hero_ladder_behind              ; 6+
    bcc @maybe_vjump                    ; 2/3
    jsr hero_enter_ladder               ; 6+
    jmp hero_update_ladder              ; 3+

    .ifdef TELEPORT_RAM_START
@cmd_idle_door
    jmp @cmd_idle                       ; 3       Out-of-range-safe jump to @cmd_idle
    .endif

@maybe_vjump
    lda hero_prev_up                    ; 4  (4)  Non-zero iff UP was released last frame
    beq @cmd_idle                       ; 2/3(6/7) UP held from previous frame -> idle (no bunny-hop)
    lda hero_jump_cooldown              ; 4  (10)
    bne @cmd_idle                       ; 2/3(12/13) Cooldown active -> ignore (idle, no buffer)
    jsr hero_check_vjump_headroom       ; 6+      C=1 iff full vertical jump arc is clear
    bcc @cmd_idle                       ; 2/3     Low ceiling -> ignore (idle, no cooldown/sfx/draw)
    lda #HERO_JUMP_DIR_NONE             ; 2       Preserve zp_hero_facing; vertical-only arc
    sta zp_hero_jump_dir                ; 3
    jmp hero_launch_jump                ; 3+

@cmd_down
    ; DOWN / DOWN+LEFT / DOWN+RIGHT: descend ladder if shaft below feet is clear, else squat
    jsr hero_can_descend_ladder         ; 6+
    bcc @do_squat                       ; 2/3
    jsr hero_enter_ladder               ; 6+
    jmp hero_update_ladder              ; 3+

@do_squat
    ; HERO_CMD_SQUAT_RIGHT (5) / HERO_CMD_SQUAT_LEFT (6) / HERO_CMD_SQUAT (7)
    ; Collision box stays 8x24 (squat frames already occupy bottom lines of 24B window).
    lda zp_hero_cmd                     ; 3
    cmp #HERO_CMD_SQUAT                 ; 2
    beq @squat_keep_facing              ; 2/3   DOWN only preserves zp_hero_facing
    sec                                 ; 2
    sbc #HERO_CMD_SQUAT_RIGHT           ; 2     0=RIGHT, 1=LEFT
    sta zp_hero_facing                  ; 3
@squat_keep_facing
    ldx zp_hero_facing                  ; 3
    lda hero_squat_set_tbl,x            ; 4
    sta zp_hero_anim_set                ; 3
    tax                                 ; 2
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
    sta zp_hero_walk_sub                ; 3
    lda #HERO_STATE_SQUATTING           ; 2
    sta zp_hero_state                   ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    jmp hero_pmg_draw                   ; 3+

@cmd_idle
    lda #0                              ; 2
    sta zp_hero_walk_sub                ; 3     Reset fractional walk phase when idle
    ldx zp_hero_facing                  ; 3
    lda hero_stand_set_tbl,x            ; 4
    cmp zp_hero_anim_set                ; 3
    bne @reset_stand                    ; 2/3
    lda zp_hero_anim_frame              ; 3
    cmp #HERO_STAND_FRAME               ; 2
    beq @stand_draw                     ; 2/3   Fast path: zp_hero_dirty stays 0
@reset_stand
    jsr hero_enter_standing             ; 6+
@stand_draw
    jmp hero_pmg_draw                   ; 3+

@cmd_walk
    jmp hero_update_walk                ; 3+

@cmd_jump
    ; HERO_CMD_JUMP_RIGHT (3) / HERO_CMD_JUMP_LEFT (4)
    ; During jump cooldown or when the row directly above the head is blocked,
    ; act as plain walk in the held direction; once clear/expired, holding UP+L/R jumps.
    ldx hero_jump_cooldown              ; 4  (4)
    bne @cmd_jump_walk                  ; 2/3(6/7) Cooldown active -> plain walk
    jsr hero_check_jump_clearance_1     ; 6+      Zero-rise ceiling -> plain walk
    bcc @cmd_jump_walk_reload           ; 2/3
    lda zp_hero_cmd                     ; 3
    sec                                 ; 2
    sbc #HERO_CMD_JUMP_RIGHT            ; 2       0=RIGHT, 1=LEFT
    sta zp_hero_facing                  ; 3
    sta zp_hero_jump_dir                ; 3
    jmp hero_launch_jump                ; 3+
@cmd_jump_walk_reload
    lda zp_hero_cmd                     ; 3
@cmd_jump_walk
    sec                                 ; 2
    sbc #(HERO_CMD_JUMP_RIGHT - HERO_CMD_WALK_RIGHT) ; 2  3->1 (WALK_RIGHT), 4->2 (WALK_LEFT)
    sta zp_hero_cmd                     ; 3
    jmp hero_update_walk                ; 3       Act as plain walk
.endp

; ------------------------------------------------------------------------------
; hero_update_walk — Handles grounded left/right movement, wall stops & ledge falls
; Precondition: zp_hero_cmd is HERO_CMD_WALK_RIGHT (1) or HERO_CMD_WALK_LEFT (2)
; ------------------------------------------------------------------------------
.proc hero_update_walk
    lda zp_hero_cmd                     ; 3
    sec                                 ; 2
    sbc #HERO_CMD_WALK_RIGHT            ; 2     0=RIGHT, 1=LEFT
    sta zp_hero_facing                  ; 3
    tax                                 ; 2
    lda hero_stand_set_tbl,x            ; 4
    cmp zp_hero_anim_set                ; 3
    beq @set_ok                         ; 2/3
    sta zp_hero_anim_set                ; 3
    lda #HERO_WALK_ANIM_TICKS           ; 2
    sta zp_hero_anim_timer              ; 3
    lda #HERO_STAND_FRAME               ; 2
    sta zp_hero_anim_frame              ; 3
    lda #0                              ; 2
    sta zp_hero_walk_sub                ; 3     Reset fractional walk phase on turn
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
@set_ok
    ; Fractional walk gate: steps HERO_WALK_STEP_CC immediately when zp_hero_walk_sub == 0,
    ; then waits HERO_WALK_SPEED_SUBSTEPS-1 frames. Walk animation ticks every active frame at HERO_WALK_ANIM_TICKS.
    lda zp_hero_walk_sub                ; 3
    beq @do_step                        ; 2/3
    dec zp_hero_walk_sub                ; 5
    jsr hero_tick_walk_anim             ; 6+
    jmp hero_pmg_draw                   ; 3+

@do_step
    lda #(HERO_WALK_SPEED_SUBSTEPS - 1) ; 2
    sta zp_hero_walk_sub                ; 3
    lda zp_hero_facing                  ; 3
    ldy #HERO_WALK_STEP_CC              ; 2
    jsr hero_try_step_x                 ; 6+
    bcc @blocked                        ; 2/3

    jsr hero_check_support              ; 6+    Walked off a ledge?
    bcs @supported_walk                 ; 2/3
    jsr hero_enter_falling              ; 6+
    jmp hero_pmg_draw                   ; 3+

@supported_walk
    jsr hero_tick_walk_anim             ; 6+
    jmp hero_pmg_draw                   ; 3+

@blocked
    jsr hero_check_room_edge            ; 6+
    lda zp_room_change_req              ; 3
    bne @draw                           ; 2/3   Preserve walk phase across pending room transition
    lda #0                              ; 2
    sta zp_hero_walk_sub                ; 3     Reset walk phase against wall or screen edge
    lda zp_hero_anim_frame              ; 3
    cmp #HERO_STAND_FRAME               ; 2
    beq @draw                           ; 2/3   Already standing pose -> no redraw
    lda #HERO_WALK_ANIM_TICKS           ; 2
    sta zp_hero_anim_timer              ; 3
    lda #HERO_STAND_FRAME               ; 2
    sta zp_hero_anim_frame              ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
@draw
    jmp hero_pmg_draw                   ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_update_jump — Advances committed ballistic jump arc, ceiling/top clamp & X
; ------------------------------------------------------------------------------
.proc hero_update_jump
    ; Mid-jump ladder grab: after launch frame (jump_idx > 0), holding pure UP grabs ladder behind hero
    lda zp_hero_jump_idx                ; 3
    beq @no_mid_grab                    ; 2/3
    jsr hero_read_input                 ; 6+
    cmp #HERO_CMD_CLIMB_UP              ; 2
    bne @no_mid_grab                    ; 2/3
    jsr hero_ladder_behind              ; 6+
    bcc @no_mid_grab                    ; 2/3
    jsr hero_enter_ladder               ; 6+
    jmp hero_pmg_draw                   ; 3+
@no_mid_grab
    ldx zp_hero_jump_idx                ; 3
    cpx #HERO_JUMP_STEP_COUNT           ; 2
    bcs @at_min_y                       ; 2/3
    lda zp_hero_y                       ; 3
    cmp #(HERO_MIN_PMG_Y + 1)           ; 2     zp_hero_y <= HERO_MIN_PMG_Y?
    bcc @zero_rise_chk                  ; 2/3   Defense-in-depth: never fall through floor at top row

    lda hero_jump_steps,x               ; 4     step (1..8 scanlines)
    sta zp_hero_tmp2                    ; 3
    inc zp_hero_jump_idx                ; 5

    lda #0                              ; 2
    sta zp_hero_tmp                     ; 3     hit_top = 0
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc zp_hero_tmp2                    ; 3
    bcc @clamp_top                      ; 2/3
    cmp #HERO_MIN_PMG_Y                 ; 2
    bcs @cand_y_ok                      ; 2/3
@clamp_top
    lda #HERO_MIN_PMG_Y                 ; 2
    inc zp_hero_tmp                     ; 5     hit_top = 1
@cand_y_ok
    sta zp_hero_tmp2                    ; 3     cand_y

    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #PLAYFIELD_TOP_PMG_Y            ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    sta zp_hero_tmp3                    ; 3     old_head_row

    lda zp_hero_tmp2                    ; 3
    sec                                 ; 2
    sbc #PLAYFIELD_TOP_PMG_Y            ; 2
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     new_head_row
    cmp zp_hero_tmp3                    ; 3
    beq @commit_rise                    ; 2/3

    pha                                 ; 3     Stack: [new_head_row]
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp3                    ; 3
    pla                                 ; 4
    pha                                 ; 3     Stack: [new_head_row]
    tay                                 ; 2     Y = new_head_row
    lda zp_hero_tmp3                    ; 3     A = col_left
    jsr row_range_blocked               ; 6+
    bcc @no_ceiling                     ; 2/3

    ; Ceiling hit: snap head flush below blocked row and begin falling immediately
    pla                                 ; 4     A = new_head_row
    clc                                 ; 2
    adc #1                              ; 2
    asl                                 ; 2
    asl                                 ; 2
    asl                                 ; 2
    clc                                 ; 2
    adc #PLAYFIELD_TOP_PMG_Y            ; 2     snapped_y
    cmp zp_hero_y                       ; 3
    beq @zero_rise_chk                  ; 2/3   Zero rise on ceiling hit -> safety net
    sta zp_hero_y                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
@at_min_y
    lda #HERO_STATE_FALLING             ; 2
    sta zp_hero_state                   ; 3
    lda #0                              ; 2
    sta zp_hero_fall_idx                ; 3
    jmp @horiz_step                     ; 3
@zero_rise_chk
    jsr hero_check_support              ; 6+    Defense-in-depth: never enter FALLING while supported
    bcc @at_min_y                       ; 2/3
    jsr hero_enter_standing             ; 6+
    jmp hero_pmg_draw                   ; 3+

@no_ceiling
    pla                                 ; 4     Discard new_head_row
@commit_rise
    lda zp_hero_tmp2                    ; 3
    sta zp_hero_y                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    lda zp_hero_tmp                     ; 3
    bne @at_min_y                       ; 2/3
    lda zp_hero_jump_idx                ; 3
    cmp #HERO_JUMP_STEP_COUNT           ; 2
    bcs @at_min_y                       ; 2/3

@horiz_step
    lda zp_hero_jump_dir                ; 3
    bmi @anim_step                      ; 2/3
    ldy #HERO_JUMP_SPEED_CC             ; 2
    jsr hero_try_step_x                 ; 6+    Side walls stop X only
@anim_step
    jsr hero_tick_anim                  ; 6+
    jmp hero_pmg_draw                   ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_update_fall — Advances falling physics (and jump X velocity if airborne jump)
; ------------------------------------------------------------------------------
.proc hero_update_fall
    ; Mid-air ladder grab during descent/fall: holding pure UP grabs ladder behind hero
    jsr hero_read_input                 ; 6+
    cmp #HERO_CMD_CLIMB_UP              ; 2
    bne @no_fall_grab                   ; 2/3
    jsr hero_ladder_behind              ; 6+
    bcc @no_fall_grab                   ; 2/3
    jsr hero_enter_ladder               ; 6+
    jmp hero_pmg_draw                   ; 3+
@no_fall_grab
    lda zp_hero_jump_dir                ; 3
    bmi @no_air_x                       ; 2/3   Vertical-only fall -> skip X step
    ldy #HERO_JUMP_SPEED_CC             ; 2
    jsr hero_try_step_x                 ; 6+    Continue committed jump horizontal velocity
@no_air_x
    ldx zp_hero_fall_idx                ; 3  (3)
    bne @fall_start_ok                  ; 2/3(5/6) Record start Y on frame 1 (idx == 0) only
    lda zp_hero_y                       ; 3  (8)
    sta hero_fall_start_y               ; 4  (12)
@fall_start_ok
    lda hero_fall_steps,x               ; 4     A = step (1..8 scanlines)
    sta zp_hero_tmp2                    ; 3
    cpx #(HERO_FALL_STEP_COUNT - 1)     ; 2
    bcs @step_ready                     ; 2/3
    inc zp_hero_fall_idx                ; 5
@step_ready
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #HERO_TOP_TO_PF_BOTTOM          ; 2     old_bottom_pf
    pha                                 ; 3
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     old_row = old_bottom_pf >> 3
    sta zp_hero_tmp                     ; 3
    pla                                 ; 4     old_bottom_pf
    clc                                 ; 2
    adc zp_hero_tmp2                    ; 3     new_bottom_pf = old_bottom_pf + step
    pha                                 ; 3     Stack: [new_bottom_pf]
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     new_row = new_bottom_pf >> 3
    cmp zp_hero_tmp                     ; 3     Crossed row boundary?
    beq @no_landing                     ; 2/3

    pha                                 ; 3     Stack: [new_bottom_pf, new_row]
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp                     ; 3
    pla                                 ; 4     A = new_row (Stack: [new_bottom_pf])
    tay                                 ; 2     Y = new_row
    sty zp_hero_tmp2                    ; 3     Save new_row for snap
    lda zp_hero_tmp                     ; 3     A = col_left
    jsr row_range_support               ; 6+    Land on blockable OR ladder rung
    bcc @no_landing                     ; 2/3

    ; Landed cleanly on boundary (new_row * 8) -> snap, apply fall damage if excess > 0, and switch to STANDING
    pla                                 ; 4     Discard new_bottom_pf
    lda zp_hero_tmp2                    ; 3     new_row
    asl                                 ; 2
    asl                                 ; 2
    asl                                 ; 2     new_row * 8
    clc                                 ; 2
    adc #HERO_TOP_TO_PF_BOTTOM          ; 2
    sta zp_hero_y                       ; 3
    sec                                 ; 2  (2)  distance = landed zp_hero_y - hero_fall_start_y
    sbc hero_fall_start_y               ; 4  (6)
    bcc @no_fall_dmg                    ; 2/3(8/9) Guard: landed < start -> 0 damage
    sec                                 ; 2  (10) excess = distance - HERO_FALL_SAFE_SCANLINES
    sbc #HERO_FALL_SAFE_SCANLINES       ; 2  (12)
    bcc @no_fall_dmg                    ; 2/3(14/15) distance < SAFE -> 0 damage
    lsr                                 ; 2  (16)
    lsr                                 ; 2  (18)
    lsr                                 ; 2  (20) excess_cells = excess >> 3
    beq @no_fall_dmg                    ; 2/3(22/23) 0 full cells above safe -> 0 damage
    tax                                 ; 2  (24) X = excess_cells (1..27)
    lda #0                              ; 2  (26) A = damage accumulator
@fall_dmg_loop
    clc                                 ; 2  (+2)
    adc #HERO_FALL_DMG_PER_CELL         ; 2  (+4)
    bcs @fall_dmg_sat                   ; 2/3(+6) Overflow (> 255) -> saturate
    dex                                 ; 2  (+8)
    bne @fall_dmg_loop                  ; 2/3(+11/iter, +10 last)
    beq @apply_fall_dmg                 ; 3  Unconditional (Z=1 after DEX==0)
@fall_dmg_sat
    lda #255                            ; 2
@apply_fall_dmg
    jsr status_energy_dec               ; 6+    Update hero_energy, digits & hurt blink
@no_fall_dmg
    jsr hero_enter_standing             ; 6+
    jmp hero_pmg_draw                   ; 3+

@no_landing
    pla                                 ; 4     A = new_bottom_pf
    clc                                 ; 2
    adc #HERO_TOP_TO_PF_BOTTOM          ; 2     A = new zp_hero_y
    cmp #PLAYFIELD_BOTTOM_PMG_Y         ; 2     Top >= bottom of playfield (229)?
    bcs @fell_out                       ; 2/3

    sta zp_hero_y                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    jsr hero_tick_anim                  ; 6+
    jmp hero_pmg_draw                   ; 3+

@fell_out
    sta zp_hero_y                       ; 3
    lda #HERO_JUMP_DIR_NONE             ; 2
    sta zp_hero_jump_dir                ; 3
    jsr hero_pmg_erase_drawn            ; 6+    Ensure P0 buffer is clean on Game Over
    lda #1                              ; 2
    sta zp_hero_fell_out                ; 3
    rts                                 ; 6
.endp

; ------------------------------------------------------------------------------
; hero_update_squat — Handles crouched hold (one-shot squat frames) & release
; ------------------------------------------------------------------------------
.proc hero_update_squat
    jsr hero_check_support              ; 6+
    bcs @supported                      ; 2/3
    jsr hero_enter_falling              ; 6+
    jmp hero_pmg_draw                   ; 3+

@supported
    jsr hero_read_input                 ; 6+
    cmp #HERO_CMD_SQUAT_RIGHT           ; 2
    bcc @exit_squat                     ; 2/3   Not squat command (< 5)
    cmp #(HERO_CMD_SQUAT + 1)           ; 2
    bcs @exit_squat                     ; 2/3   Not squat command (> 7, e.g. CLIMB_UP)
    cmp #HERO_CMD_SQUAT                 ; 2
    beq @same_dir                       ; 2/3   DOWN only preserves current facing seamlessly
    sec                                 ; 2
    sbc #HERO_CMD_SQUAT_RIGHT           ; 2     0=RIGHT, 1=LEFT
    cmp zp_hero_facing                  ; 3
    beq @same_dir                       ; 2/3

    sta zp_hero_facing                  ; 3
    tax                                 ; 2
    lda hero_squat_set_tbl,x            ; 4
    sta zp_hero_anim_set                ; 3
    tax                                 ; 2
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    lda #0                              ; 2
    sta zp_hero_anim_frame              ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    jmp hero_pmg_draw                   ; 3+

@same_dir
    ; One-shot crouch animation: play frames 0..count-1 and hold crouched pose
    ldx zp_hero_anim_set                ; 3
    lda zp_hero_anim_frame              ; 3
    clc                                 ; 2
    adc #1                              ; 2
    cmp hero_set_count,x                ; 4
    bcs @draw_squat                     ; 2/3   At final frame -> dirty stays 0
    dec zp_hero_anim_timer              ; 5
    bne @draw_squat                     ; 2/3
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    inc zp_hero_anim_frame              ; 5
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
@draw_squat
    jmp hero_pmg_draw                   ; 3+

@exit_squat
    jsr hero_enter_standing             ; 6+
    jmp hero_pmg_draw                   ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_update_ladder — Handles ON_LADDER climbing, descending, sideways clamping,
;                      top-rung exit, bottom landing, hanging fall-off, and FIRE jump
; ------------------------------------------------------------------------------
.proc hero_update_ladder
    ; Pressing FIRE on a ladder starts a normal jump and ends climbing
    lda zp_fire_pressed                 ; 3
    beq @no_fire                        ; 2/3
    lda hero_jump_cooldown              ; 4  (4)  Cooldown active -> ignore FIRE, keep climbing
    bne @no_fire                        ; 2/3(6/7)
    jsr hero_check_jump_clearance_1     ; 6+      Aligned under ceiling -> ignore FIRE, stay on ladder
    bcc @no_fire                        ; 2/3
    jmp hero_jump_from_ladder           ; 3+
@no_fire
    lda #0                              ; 2
    sta zp_hero_cmd                     ; 3     moved flag = 0

    ; --- 1. Horizontal movement within ladder columns (LEFT / RIGHT) ---
    lda zp_joy_curr                     ; 3
    and #(JOY_MASK_LEFT | JOY_MASK_RIGHT) ; 2
    cmp #JOY_MASK_RIGHT                 ; 2     LEFT pressed, RIGHT released?
    bne @chk_right                      ; 2/3
    lda #HERO_FACING_LEFT               ; 2
    jmp @do_horiz                       ; 3
@chk_right
    cmp #JOY_MASK_LEFT                  ; 2     RIGHT pressed, LEFT released?
    bne @no_horiz                       ; 2/3
    lda #HERO_FACING_RIGHT              ; 2
@do_horiz
    sta zp_hero_facing                  ; 3
    lda zp_hero_walk_sub                ; 3
    beq @step_horiz                     ; 2/3
    dec zp_hero_walk_sub                ; 5
    jmp @vert                           ; 3
@step_horiz
    lda #(HERO_WALK_SPEED_SUBSTEPS - 1) ; 2
    sta zp_hero_walk_sub                ; 3
    lda zp_hero_facing                  ; 3
    ldy #HERO_WALK_STEP_CC              ; 2
    jsr hero_try_ladder_step_x          ; 6+
    bcc @horiz_blocked                  ; 2/3
    inc zp_hero_cmd                     ; 5     moved = 1
    jmp @vert                           ; 3
@horiz_blocked
    lda #0                              ; 2
    sta zp_hero_walk_sub                ; 3
    jmp @vert                           ; 3
@no_horiz
    lda #0                              ; 2
    sta zp_hero_walk_sub                ; 3

    ; --- 2. Vertical movement (UP = climb, DOWN = descend) ---
@vert
    lda zp_joy_curr                     ; 3
    and #(JOY_MASK_UP | JOY_MASK_DOWN)  ; 2
    cmp #JOY_MASK_DOWN                  ; 2     UP pressed, DOWN released?
    beq @climb_up                       ; 2/3
    cmp #JOY_MASK_UP                    ; 2     DOWN pressed, UP released?
    beq @climb_down                     ; 2/3
    jmp @done_move                      ; 3

@climb_up
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #HERO_CLIMB_SPEED               ; 2
    bcc @clamp_top                      ; 2/3
    cmp #HERO_MIN_PMG_Y                 ; 2
    bcs @up_y_ok                        ; 2/3
@clamp_top
    lda #HERO_MIN_PMG_Y                 ; 2
@up_y_ok
    cmp zp_hero_y                       ; 3
    bne @up_try_move                    ; 2/3
    ; At HERO_MIN_PMG_Y pushing UP: request ROOM_EDGE_UP if footprint overlaps row 0 ladder
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    ldy #0                              ; 2
    jsr row_range_ladder                ; 6+
    bcc @up_jmp_done                    ; 2/3
    lda #ROOM_EDGE_UP                   ; 2
    sta zp_room_edge_hit                ; 3
@up_jmp_done
    jmp @done_move                      ; 3
@up_try_move
    pha                                 ; 3     Stack: [cand_y]
    ldx zp_hero_x                       ; 3
    jsr hero_blocked_at                 ; 6+    Reject ceiling collision
    bcs @up_blocked                     ; 2/3
    pla                                 ; 4     A = cand_y
    sta zp_hero_y                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    inc zp_hero_cmd                     ; 5     moved = 1

    ; Check if hero reached the top rung (bottom aligned to ladder row, no ladder behind body)
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #HERO_TOP_TO_PF_BOTTOM          ; 2
    and #$07                            ; 2
    bne @up_check_attached              ; 2/3
    jsr hero_ladder_under_feet          ; 6+
    bcc @up_check_attached              ; 2/3
    jsr hero_ladder_behind              ; 6+
    bcs @up_done                        ; 2/3   Stacked ladder above -> keep climbing
    jsr hero_enter_standing             ; 6+    Top rung reached -> stand normally
    jmp hero_pmg_draw                   ; 3+

@up_check_attached
    jsr hero_ladder_behind              ; 6+
    bcs @up_done                        ; 2/3
    jsr hero_ladder_under_feet          ; 6+
    bcs @up_to_stand                    ; 2/3
    jsr hero_enter_falling              ; 6+
    jmp hero_pmg_draw                   ; 3+
@up_to_stand
    jsr hero_enter_standing             ; 6+
    jmp hero_pmg_draw                   ; 3+
@up_blocked
    pla                                 ; 4     Discard cand_y
@up_done
    jmp @done_move                      ; 3

@climb_down
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #HERO_TOP_TO_PF_BOTTOM          ; 2     old_bottom_pf
    pha                                 ; 3
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     old_row
    sta zp_hero_tmp                     ; 3
    pla                                 ; 4     old_bottom_pf
    clc                                 ; 2
    adc #HERO_CLIMB_SPEED               ; 2     new_bottom_pf
    pha                                 ; 3     Stack: [new_bottom_pf]
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     new_row
    cmp zp_hero_tmp                     ; 3     Crossed row boundary?
    beq @down_no_floor                  ; 2/3

    pha                                 ; 3     Stack: [new_bottom_pf, new_row]
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp                     ; 3
    pla                                 ; 4     A = new_row
    tay                                 ; 2     Y = new_row
    sty zp_hero_tmp2                    ; 3
    lda zp_hero_tmp                     ; 3     A = col_left
    jsr row_range_blocked               ; 6+    Blockable floor below ladder?
    bcc @down_no_floor                  ; 2/3

    ; Landed on blockable floor below ladder -> snap and return to normal STANDING
    pla                                 ; 4     Discard new_bottom_pf
    lda zp_hero_tmp2                    ; 3     new_row
    asl                                 ; 2
    asl                                 ; 2
    asl                                 ; 2
    clc                                 ; 2
    adc #HERO_TOP_TO_PF_BOTTOM          ; 2
    sta zp_hero_y                       ; 3
    jsr hero_enter_standing             ; 6+
    jmp hero_pmg_draw                   ; 3+

@down_no_floor
    pla                                 ; 4     A = new_bottom_pf
    clc                                 ; 2
    adc #HERO_TOP_TO_PF_BOTTOM          ; 2     cand_y
    cmp #(HERO_BOTTOM_EDGE_PMG_Y + 1)   ; 2     Past row 23 bottom boundary (> 205)?
    bcc @down_in_bounds                 ; 2/3

    ; Clamp bottom of playfield to HERO_BOTTOM_EDGE_PMG_Y and check row 23 ladder
    lda #HERO_BOTTOM_EDGE_PMG_Y         ; 2
    cmp zp_hero_y                       ; 3
    beq @down_chk_edge                  ; 2/3
    sta zp_hero_y                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    inc zp_hero_cmd                     ; 5     moved = 1
@down_chk_edge
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    ldy #(ROOM_HEIGHT - 1)              ; 2
    jsr row_range_ladder                ; 6+
    bcc @down_jmp_done                  ; 2/3
    lda #ROOM_EDGE_DOWN                 ; 2
    sta zp_room_edge_hit                ; 3
@down_jmp_done
    jmp @done_move                      ; 3

@down_in_bounds
    sta zp_hero_y                       ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
    inc zp_hero_cmd                     ; 5     moved = 1

    ; Check if feet moved below a hanging ladder (bot_row no longer has ladder)
    lda zp_hero_y                       ; 3
    sec                                 ; 2
    sbc #(HERO_TOP_TO_PF_BOTTOM + 1)    ; 2     last body scanline in PF
    lsr                                 ; 2
    lsr                                 ; 2
    lsr                                 ; 2     bot_row
    pha                                 ; 3
    jsr hero_footprint_cols             ; 6+    A = col_left, X = col_right
    sta zp_hero_tmp                     ; 3
    pla                                 ; 4
    tay                                 ; 2     Y = bot_row
    lda zp_hero_tmp                     ; 3     A = col_left
    jsr row_range_ladder                ; 6+
    bcs @done_move                      ; 2/3   Still on ladder
    jsr hero_enter_falling              ; 6+    Hanging ladder ended -> fall
    jmp hero_pmg_draw                   ; 3+

@done_move
    lda zp_hero_cmd                     ; 3
    beq @draw                           ; 2/3   Stationary on rung -> hold pose, dirty=0
    jsr hero_tick_anim                  ; 6+    Advance HERO_UP_DOWN climb animation
@draw
    jmp hero_pmg_draw                   ; 3+
.endp

; ------------------------------------------------------------------------------
; hero_update_shoot — Advances one-shot shooting animation, checks support,
;                     and returns to STANDING when final frame duration expires
; ------------------------------------------------------------------------------
.proc hero_update_shoot
    jsr hero_check_support              ; 6+
    bcs @supported                      ; 2/3
    jsr hero_enter_falling              ; 6+
    jmp hero_pmg_draw                   ; 3+

@supported
    dec zp_hero_anim_timer              ; 5
    bne @draw                           ; 2/3
    ldx zp_hero_anim_set                ; 3
    inc zp_hero_anim_frame              ; 5
    lda zp_hero_anim_frame              ; 3
    cmp hero_set_count,x                ; 4
    bcs @finish                         ; 2/3
    lda hero_set_dur,x                  ; 4
    sta zp_hero_anim_timer              ; 3
    lda #1                              ; 2
    sta zp_hero_dirty                   ; 3
@draw
    jmp hero_pmg_draw                   ; 3+

@finish
    jsr hero_enter_standing             ; 6+
    jmp hero_pmg_draw                   ; 3+
.endp
