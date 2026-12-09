; ==============================================================================
; ENGINE/ROOM.ASM — Reusable ANTIC Mode 4 Room Renderer & Display Setup
; Target: MOS 6502 (official opcodes only), 40x24 rooms from gen/*.asm
; ==============================================================================

; --- Assembly-time Hardware Boundary Assertions ---
    .ifndef ROOM_DLIST_LEN
ROOM_DLIST_LEN          = 36        ; Fallback for standalone test harnesses
    .endif
    .if ((room_dlist) & $FC00) <> ((room_dlist + ROOM_DLIST_LEN - 1) & $FC00)
        .error 'room_dlist crosses 1KB ANTIC Display List boundary'
    .endif

    .if ((SCREEN_VRAM) & $F000) <> ((SCREEN_VRAM + ROOM_SCREEN_SIZE - 1) & $F000)
        .error 'SCREEN_VRAM crosses 4KB ANTIC scan boundary'
    .endif

    .ifndef room_block_map
room_block_map          = $3700     ; Fallback for standalone test harnesses
    .endif
    .ifndef room_ladder_map
room_ladder_map         = $3778     ; Fallback for standalone test harnesses
    .endif
    .ifndef INST_FLAG_AMOUNT
INST_FLAG_AMOUNT        = $40       ; Fallback for standalone test harnesses (bit 6 = has amount)
    .endif
    .ifndef room_cur_pick_idx
room_cur_pick_idx       = $33EE     ; Fallback for standalone test harnesses
    .endif
    .ifndef pickup_collected_bits
pickup_collected_bits   = $349A     ; Fallback for standalone test harnesses
    .endif
    .ifndef RECT_REPAIR_BUF_CAP
        .ifdef MAX_OBJ_CELLS
            .if MAX_OBJ_CELLS > 0
RECT_REPAIR_BUF_CAP     = MAX_OBJ_CELLS
            .else
RECT_REPAIR_BUF_CAP     = 1
            .endif
        .else
RECT_REPAIR_BUF_CAP     = 255       ; Fallback for standalone test harnesses
        .endif
    .endif
    .ifndef rect_x
rect_x                  = $3580     ; Fallback for standalone test harnesses
rect_y                  = $3581
rect_w                  = $3582
rect_h                  = $3583
rect_x2                 = $3584
rect_y2                 = $3585
rect_mode               = $3586
rect_col_lo             = $3587
rect_col_hi             = $3588
rect_buf_row            = $3589
rect_repair_buf         = $358A
    .endif
    .ifndef hero_keys
hero_keys               = $3466     ; Fallback for standalone test harnesses
    .endif
    .ifndef opened_doors
opened_doors            = $3467     ; Fallback for standalone test harnesses
    .endif
    .ifndef room_render_id
room_render_id          = $36F0     ; Fallback for standalone test harnesses
    .endif

ROOM_BLOCK_ROW_BYTES    = 5         ; 40 cells = 5 bytes/row (MSB = leftmost cell in group of 8)
ROOM_BLOCK_MAP_SIZE     = ROOM_HEIGHT * ROOM_BLOCK_ROW_BYTES ; 120 bytes
ROOM_OBJ_FLAG_LADDER    = $80       ; Internal bit 7 in zp_room_obj_nb during room_draw/maps
ROOM_OBJ_FLAG_PICKABLE  = $40       ; Internal bit 6 in zp_room_obj_nb during room_draw/maps

; --- Pickables Persistent Bitmap Bit Masks (LSB-first: bit 0 = global idx 0) ---
pickup_bit_mask
    dta $01, $02, $04, $08, $10, $20, $40, $80

; ------------------------------------------------------------------------------
; pickup_is_collected — Tests whether global pickable X is marked collected
; Input:  X = global pickable index (0..PICKUP_COUNT-1)
; Output: C = 1 if collected, C = 0 if still present
; Preserves: X | Clobbers: A, Y
; ------------------------------------------------------------------------------
.proc pickup_is_collected
    txa                         ; 2  (2)
    and #$07                    ; 2  (4)
    tay                         ; 2  (6)
    lda pickup_bit_mask,y       ; 4  (10)
    pha                         ; 3  (13)
    txa                         ; 2  (15)
    lsr                         ; 2  (17)
    lsr                         ; 2  (19)
    lsr                         ; 2  (21)
    tay                         ; 2  (23) Y = byte index (X >> 3)
    pla                         ; 4  (27) A = bit mask
    and pickup_collected_bits,y ; 4  (31)
    beq @not_collected          ; 2/3(34)
    sec                         ; 2  (35) C = 1 (collected)
    rts                         ; 6  (41)
@not_collected
    clc                         ; 2  (36) C = 0 (still present)
    rts                         ; 6  (42)
.endp

; ------------------------------------------------------------------------------
; pickup_mark_collected — Marks global pickable X permanently collected in RAM
; Input:  X = global pickable index (0..PICKUP_COUNT-1)
; Preserves: X | Clobbers: A, Y
; ------------------------------------------------------------------------------
.proc pickup_mark_collected
    txa                         ; 2  (2)
    and #$07                    ; 2  (4)
    tay                         ; 2  (6)
    lda pickup_bit_mask,y       ; 4  (10)
    pha                         ; 3  (13)
    txa                         ; 2  (15)
    lsr                         ; 2  (17)
    lsr                         ; 2  (19)
    lsr                         ; 2  (21)
    tay                         ; 2  (23) Y = byte index (X >> 3)
    pla                         ; 4  (27) A = bit mask
    ora pickup_collected_bits,y ; 4  (31)
    sta pickup_collected_bits,y ; 5  (36)
    rts                         ; 6  (42)
.endp

; --- Precomputed Screen Row Start Addresses (24 entries, SoA) ---
screen_row_lo
    :ROOM_HEIGHT dta <(SCREEN_VRAM + # * ROOM_WIDTH)
screen_row_hi
    :ROOM_HEIGHT dta >(SCREEN_VRAM + # * ROOM_WIDTH)

; --- Blocking Map Lookup Tables (SoA) ---
block_row_off
    :ROOM_HEIGHT dta (# * ROOM_BLOCK_ROW_BYTES)
col_byte_off
    :ROOM_WIDTH dta (# >> 3)
col_bit_mask
    :ROOM_WIDTH dta ($80 >> (# & 7))

; ------------------------------------------------------------------------------
; clear_screen_vram — Clears 960 bytes of SCREEN_VRAM ($3000..$33BF) to $00
; ------------------------------------------------------------------------------
.proc clear_screen_vram
    lda #0
    tax
@loop
    sta SCREEN_VRAM + $0000,x
    sta SCREEN_VRAM + $0100,x
    sta SCREEN_VRAM + $0200,x
    sta SCREEN_VRAM + $02C0,x
    inx
    bne @loop
    rts
.endp

; ------------------------------------------------------------------------------
; clear_room_block_map — Clears 120 bytes of room_block_map to $00
; ------------------------------------------------------------------------------
.proc clear_room_block_map
    lda #0
    ldx #(ROOM_BLOCK_MAP_SIZE - 1)
@loop
    sta room_block_map,x
    dex
    bpl @loop
    rts
.endp

; ------------------------------------------------------------------------------
; clear_room_ladder_map — Clears 120 bytes of room_ladder_map to $00
; ------------------------------------------------------------------------------
.proc clear_room_ladder_map
    lda #0
    ldx #(ROOM_BLOCK_MAP_SIZE - 1)
@loop
    sta room_ladder_map,x
    dex
    bpl @loop
    rts
.endp

; ------------------------------------------------------------------------------
; cell_blocked — Tests whether cell (col=X, row=Y) is blocked
; Inputs:
;   X = column (0..39), Y = row (0..23+)
; Outputs:
;   C = 1, A != 0 if blocked; C = 0, A = 0 if not blocked or outside room (Y>=24, X>=40)
; ------------------------------------------------------------------------------
.proc cell_blocked
    cpy #ROOM_HEIGHT            ; 2
    bcs @not_blocked            ; 2/3  Row >= 24 counts as NOT blocked
    cpx #ROOM_WIDTH             ; 2
    bcs @not_blocked            ; 2/3  Col >= 40 counts as NOT blocked
    lda block_row_off,y         ; 4    row * 5
    clc                         ; 2
    adc col_byte_off,x          ; 4    + (col >> 3)
    tay                         ; 2
    lda room_block_map,y        ; 4
    and col_bit_mask,x          ; 4    Test MSB-first bit
    beq @not_blocked            ; 2/3
    sec                         ; 2
    rts                         ; 6
@not_blocked
    lda #0                      ; 2
    clc                         ; 2
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; row_range_blocked — Tests if any cell in row Y within columns A..X is blocked
; Inputs:
;   Y = row (0..23+), A = col_a, X = col_b (clamped to ROOM_WIDTH-1)
; Outputs:
;   C = 1, A != 0 if any cell in [col_a..col_b] is blocked; C = 0, A = 0 otherwise
; Clobbers:
;   A, X, Y, zp_room_blk_row, zp_room_col_save, zp_room_obj_nb
; ------------------------------------------------------------------------------
.proc row_range_blocked
    cpy #ROOM_HEIGHT            ; 2
    bcs @not_blocked            ; 2/3  Rows >= 24 are unblocked
    cmp #ROOM_WIDTH             ; 2
    bcs @not_blocked            ; 2/3  col_a >= 40
    cpx #ROOM_WIDTH             ; 2
    bcc @col_b_ok               ; 2/3
    ldx #(ROOM_WIDTH - 1)       ; 2    Clamp col_b to 39
@col_b_ok
    sta zp_room_col_save        ; 3    Save col_a
    txa                         ; 2
    cmp zp_room_col_save        ; 3    col_b < col_a?
    bcc @not_blocked            ; 2/3
    stx zp_room_obj_nb          ; 3    Save clamped col_b
    lda block_row_off,y         ; 4    row * 5
    sta zp_room_blk_row         ; 3
    ldx zp_room_col_save        ; 3    X = col_a
@range_loop
    lda zp_room_blk_row         ; 3
    clc                         ; 2
    adc col_byte_off,x          ; 4
    tay                         ; 2
    lda room_block_map,y        ; 4
    and col_bit_mask,x          ; 4
    bne @blocked                ; 2/3
    cpx zp_room_obj_nb          ; 3    Reached col_b?
    bcs @not_blocked            ; 2/3
    inx                         ; 2
    bne @range_loop             ; 3    Unconditional (X <= 39)
@not_blocked
    lda #0                      ; 2
    clc                         ; 2
    rts                         ; 6
@blocked
    sec                         ; 2
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; col_range_blocked — Tests if any cell in column X within rows A..Y is blocked
; Inputs:
;   X = col (0..39+), A = row_a, Y = row_b (clamped to ROOM_HEIGHT-1)
; Outputs:
;   C = 1, A != 0 if any cell in [row_a..row_b] is blocked; C = 0, A = 0 otherwise
; Clobbers:
;   A, X, Y, zp_room_blk_row, zp_room_col_save, zp_room_obj_nb
; ------------------------------------------------------------------------------
.proc col_range_blocked
    cpx #ROOM_WIDTH             ; 2
    bcs @not_blocked            ; 2/3  Col >= 40 is unblocked
    cmp #ROOM_HEIGHT            ; 2
    bcs @not_blocked            ; 2/3  row_a >= 24 is unblocked
    cpy #ROOM_HEIGHT            ; 2
    bcc @row_b_ok               ; 2/3
    ldy #(ROOM_HEIGHT - 1)      ; 2    Clamp row_b to 23
@row_b_ok
    sta zp_room_col_save        ; 3    Current row = row_a
    tya                         ; 2
    cmp zp_room_col_save        ; 3    row_b < row_a?
    bcc @not_blocked            ; 2/3
    sty zp_room_obj_nb          ; 3    Save clamped row_b
    stx zp_room_blk_row         ; 3    Save column
@loop
    ldx zp_room_blk_row         ; 3    X = col
    ldy zp_room_col_save        ; 3    Y = current row
    jsr cell_blocked            ; 6+   Returns C=1, A!=0 iff blocked
    bcs @blocked                ; 2/3
    lda zp_room_col_save        ; 3
    cmp zp_room_obj_nb          ; 3    Reached row_b?
    bcs @not_blocked            ; 2/3
    inc zp_room_col_save        ; 5
    bne @loop                   ; 3    Unconditional (row <= 23)
@not_blocked
    lda #0                      ; 2
    clc                         ; 2
    rts                         ; 6
@blocked
    sec                         ; 2
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; cell_ladder — Tests whether cell (col=X, row=Y) has the ladder tag
; Inputs:
;   X = column (0..39), Y = row (0..23+)
; Outputs:
;   C = 1, A != 0 if ladder; C = 0, A = 0 if not ladder or outside room
; ------------------------------------------------------------------------------
.proc cell_ladder
    cpy #ROOM_HEIGHT            ; 2
    bcs @not_ladder             ; 2/3  Row >= 24 counts as NOT ladder
    cpx #ROOM_WIDTH             ; 2
    bcs @not_ladder             ; 2/3  Col >= 40 counts as NOT ladder
    lda block_row_off,y         ; 4    row * 5
    clc                         ; 2
    adc col_byte_off,x          ; 4    + (col >> 3)
    tay                         ; 2
    lda room_ladder_map,y       ; 4
    and col_bit_mask,x          ; 4    Test MSB-first bit
    beq @not_ladder             ; 2/3
    sec                         ; 2
    rts                         ; 6
@not_ladder
    lda #0                      ; 2
    clc                         ; 2
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; row_range_ladder — Tests if any cell in row Y within columns A..X is a ladder
; Inputs:
;   Y = row (0..23+), A = col_a, X = col_b (clamped to ROOM_WIDTH-1)
; Outputs:
;   C = 1, A != 0 if any cell in [col_a..col_b] is a ladder; C = 0, A = 0 else
; Clobbers:
;   A, X, Y, zp_room_blk_row, zp_room_col_save, zp_room_obj_nb
; ------------------------------------------------------------------------------
.proc row_range_ladder
    cpy #ROOM_HEIGHT            ; 2
    bcs @not_ladder             ; 2/3
    cmp #ROOM_WIDTH             ; 2
    bcs @not_ladder             ; 2/3
    cpx #ROOM_WIDTH             ; 2
    bcc @col_b_ok               ; 2/3
    ldx #(ROOM_WIDTH - 1)       ; 2
@col_b_ok
    sta zp_room_col_save        ; 3
    txa                         ; 2
    cmp zp_room_col_save        ; 3
    bcc @not_ladder             ; 2/3
    stx zp_room_obj_nb          ; 3
    lda block_row_off,y         ; 4
    sta zp_room_blk_row         ; 3
    ldx zp_room_col_save        ; 3
@range_loop
    lda zp_room_blk_row         ; 3
    clc                         ; 2
    adc col_byte_off,x          ; 4
    tay                         ; 2
    lda room_ladder_map,y       ; 4
    and col_bit_mask,x          ; 4
    bne @is_ladder              ; 2/3
    cpx zp_room_obj_nb          ; 3
    bcs @not_ladder             ; 2/3
    inx                         ; 2
    bne @range_loop             ; 3
@not_ladder
    lda #0                      ; 2
    clc                         ; 2
    rts                         ; 6
@is_ladder
    sec                         ; 2
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; row_range_support — Tests if any cell in row Y within columns A..X is blocked
;                     OR a ladder (both support standing/walking/landing)
; Inputs:
;   Y = row (0..23+), A = col_a, X = col_b (clamped to ROOM_WIDTH-1)
; Outputs:
;   C = 1, A != 0 if supported; C = 0, A = 0 otherwise
; Clobbers:
;   A, X, Y, zp_room_blk_row, zp_room_col_save, zp_room_obj_nb
; ------------------------------------------------------------------------------
.proc row_range_support
    cpy #ROOM_HEIGHT            ; 2
    bcs @unsupported            ; 2/3
    cmp #ROOM_WIDTH             ; 2
    bcs @unsupported            ; 2/3
    cpx #ROOM_WIDTH             ; 2
    bcc @col_b_ok               ; 2/3
    ldx #(ROOM_WIDTH - 1)       ; 2
@col_b_ok
    sta zp_room_col_save        ; 3
    txa                         ; 2
    cmp zp_room_col_save        ; 3
    bcc @unsupported            ; 2/3
    stx zp_room_obj_nb          ; 3
    lda block_row_off,y         ; 4
    sta zp_room_blk_row         ; 3
    ldx zp_room_col_save        ; 3
@range_loop
    lda zp_room_blk_row         ; 3
    clc                         ; 2
    adc col_byte_off,x          ; 4
    tay                         ; 2
    lda room_block_map,y        ; 4
    ora room_ladder_map,y       ; 4
    and col_bit_mask,x          ; 4
    bne @supported              ; 2/3
    cpx zp_room_obj_nb          ; 3
    bcs @unsupported            ; 2/3
    inx                         ; 2
    bne @range_loop             ; 3
@unsupported
    lda #0                      ; 2
    clc                         ; 2
    rts                         ; 6
@supported
    sec                         ; 2
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; col_range_ladder — Tests if any cell in column X within rows A..Y is a ladder
; Inputs:
;   X = col (0..39+), A = row_a, Y = row_b (clamped to ROOM_HEIGHT-1)
; Outputs:
;   C = 1, A != 0 if any cell in [row_a..row_b] is a ladder; C = 0, A = 0 else
; Clobbers:
;   A, X, Y, zp_room_blk_row, zp_room_col_save, zp_room_obj_nb
; ------------------------------------------------------------------------------
.proc col_range_ladder
    cpx #ROOM_WIDTH             ; 2
    bcs @not_ladder             ; 2/3
    cmp #ROOM_HEIGHT            ; 2
    bcs @not_ladder             ; 2/3
    cpy #ROOM_HEIGHT            ; 2
    bcc @row_b_ok               ; 2/3
    ldy #(ROOM_HEIGHT - 1)      ; 2
@row_b_ok
    sta zp_room_col_save        ; 3  Save row_a
    tya                         ; 2
    sec                         ; 2  Explicit SEC before SBC
    sbc zp_room_col_save        ; 3  A = row_b - row_a
    bcc @not_ladder             ; 2/3 row_b < row_a -> empty range
    sta zp_room_obj_nb          ; 3  Remaining rows after current (0..23)
    lda col_bit_mask,x          ; 4
    sta zp_room_blk_row         ; 3  Constant bit mask for column X
    ldy zp_room_col_save        ; 3  Y = row_a
    lda block_row_off,y         ; 4  row_a * 5
    clc                         ; 2  Explicit CLC before ADC
    adc col_byte_off,x          ; 4  offset = row_a * 5 + (col >> 3)
    tay                         ; 2  Y = bitmap byte index (0..119)
@loop
    lda room_ladder_map,y       ; 4  (4)
    and zp_room_blk_row         ; 3  (7)
    bne @is_ladder              ; 2/3(9)
    dec zp_room_obj_nb          ; 5  (14)
    bmi @not_ladder             ; 2/3(16)
    tya                         ; 2  (18)
    clc                         ; 2  (20) Explicit CLC before ADC
    adc #ROOM_BLOCK_ROW_BYTES   ; 2  (22) Advance +5 bytes to next row (5..119)
    tay                         ; 2  (24)
    bne @loop                   ; 3  (27) Unconditional (Y >= 5)
@not_ladder
    lda #0                      ; 2
    clc                         ; 2
    rts                         ; 6
@is_ladder
    sec                         ; 2
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; _room_init_inst_ptrs — Sets up 5 SoA instance plane pointers for room X
; Input:
;   X = room ID (1..ROOM_MAX_ID)
; Outputs:
;   Z = 1 (A = 0) if room is empty (N == 0); Z = 0 (A = N) otherwise
; ------------------------------------------------------------------------------
.proc _room_init_inst_ptrs
    lda room_inst_count,x       ; N = instance count for room X
    bne @has_instances
    rts                         ; Empty room (N == 0, Z = 1)

@has_instances
    sta zp_room_inst_cnt

    ; Compute 5 contiguous SoA plane pointers:
    ;   obj = base, x = obj + N, yf = x + N, rep_w = yf + N, rep_h = rep_w + R
    lda room_inst_lo,x
    sta zp_room_inst_obj
    lda room_inst_hi,x
    sta zp_room_inst_obj+1

    clc
    lda zp_room_inst_obj
    adc zp_room_inst_cnt
    sta zp_room_inst_x
    lda zp_room_inst_obj+1
    adc #0
    sta zp_room_inst_x+1

    clc
    lda zp_room_inst_x
    adc zp_room_inst_cnt
    sta zp_room_inst_yf
    lda zp_room_inst_x+1
    adc #0
    sta zp_room_inst_yf+1

    clc
    lda zp_room_inst_yf
    adc zp_room_inst_cnt
    sta zp_room_rep_w
    lda zp_room_inst_yf+1
    adc #0
    sta zp_room_rep_w+1

    clc
    lda zp_room_rep_w
    adc room_rep_count,x
    sta zp_room_rep_h
    lda zp_room_rep_w+1
    adc #0
    sta zp_room_rep_h+1

    lda #0
    sta zp_room_inst_idx
    sta zp_room_rep_idx
    lda room_pickup_start,x
    sta room_cur_pick_idx
    lda zp_room_inst_cnt        ; Return Z = 0 (non-empty)
    rts
.endp

; ------------------------------------------------------------------------------
; room_build_maps — Populates room_block_map and room_ladder_map for room X
;                   WITHOUT modifying SCREEN_VRAM, DLIST, DLI, VBI, or cur_room_id.
; Input:
;   X = room ID (1..ROOM_MAX_ID)
; Uses:
;   Zero page $B0..$CE
; ------------------------------------------------------------------------------
.proc room_build_maps
    txa
    pha                         ; Preserve room ID across clear routines
    jsr clear_room_block_map
    jsr clear_room_ladder_map
    pla
    tax                         ; X = room_id

    jsr _room_init_inst_ptrs
    bne @inst_loop
    rts

@inst_loop
    ldy zp_room_inst_idx
    lda (zp_room_inst_obj),y
    sta zp_room_obj_id
    tax                         ; X = obj_id (1..OBJ_MAX_ID)
    lda obj_w,x
    sta zp_room_obj_w
    lda obj_h,x
    sta zp_room_obj_h
    lda obj_flags,x
    and #OBJ_FLAG_NON_BLOCKABLE
    sta zp_room_obj_nb
    lda obj_flags,x
    and #OBJ_FLAG_PICKABLE
    beq @map_not_pick
    lda zp_room_obj_nb
    ora #ROOM_OBJ_FLAG_PICKABLE
    sta zp_room_obj_nb
@map_not_pick
    .ifdef TAG_LADDER
        .if TAG_LADDER_PLANE == 0
    lda obj_tags0,x
        .elseif TAG_LADDER_PLANE == 1
    lda obj_tags1,x
        .elseif TAG_LADDER_PLANE == 2
    lda obj_tags2,x
        .else
    lda obj_tags3,x
        .endif
    and #TAG_LADDER
    beq @not_ladder_obj
    lda zp_room_obj_nb
    ora #ROOM_OBJ_FLAG_LADDER
    sta zp_room_obj_nb
@not_ladder_obj
    .endif

    ; Fast skip for non-blockable non-ladder objects (no effect on maps)
    lda zp_room_obj_nb
    bmi @needs_map              ; Bit 7 set -> ladder
    and #OBJ_FLAG_NON_BLOCKABLE
    bne @skip_non_ladder        ; Non-blockable & non-ladder -> skip maps

@needs_map
    lda (zp_room_inst_x),y
    sta zp_room_base_x

    lda (zp_room_inst_yf),y
    bpl @single_rep             ; Bit 7 clear -> 1x1 repeat
    and #INST_Y_COORD_MASK
    sta zp_room_cur_y
    ldy zp_room_rep_idx
    lda (zp_room_rep_w),y
    sta zp_room_rep_w_tot
    lda (zp_room_rep_h),y
    sta zp_room_rep_h_cnt
    inc zp_room_rep_idx
    jmp @rep_y_loop

@skip_non_ladder
    lda (zp_room_inst_yf),y
    bpl @skip_single
    ; Repeated decorative NB: advance pickable cursor by rep_w * rep_h if pickable
    bit zp_room_obj_nb
    bvc @skip_rep_only
    ldy zp_room_rep_idx
    lda (zp_room_rep_w),y
    sta zp_room_rep_w_tot
    lda (zp_room_rep_h),y
    tax
    lda room_cur_pick_idx
@skip_pick_mul
    clc
    adc zp_room_rep_w_tot
    dex
    bne @skip_pick_mul
    sta room_cur_pick_idx
@skip_rep_only
    inc zp_room_rep_idx
    jmp @next_inst
@skip_single
    bit zp_room_obj_nb
    bvc @skip_advance
    inc room_cur_pick_idx
@skip_advance
    jmp @next_inst

@single_rep
    and #INST_Y_COORD_MASK
    sta zp_room_cur_y
    lda #1
    sta zp_room_rep_w_tot
    sta zp_room_rep_h_cnt

@rep_y_loop
    lda zp_room_base_x
    sta zp_room_cur_x
    lda zp_room_rep_w_tot
    sta zp_room_rep_w_cnt

@rep_x_loop
    bit zp_room_obj_nb
    bvc @do_stamp_map
    ldx room_cur_pick_idx
    inc room_cur_pick_idx
    jsr pickup_is_collected
    bcc @do_stamp_map
    jmp @stamp_done
@do_stamp_map
    ldx zp_room_obj_id
    lda obj_data_lo,x
    sta zp_room_obj_ptr
    lda obj_data_hi,x
    sta zp_room_obj_ptr+1

    lda zp_room_cur_y
    sta zp_room_draw_y
    lda zp_room_obj_h
    sta zp_room_row_cnt

@stamp_row_loop
    ldy zp_room_obj_w
    dey
    ldx zp_room_draw_y
    lda block_row_off,x
    sta zp_room_blk_row
    lda zp_room_obj_nb
    bmi @stamp_lad_col_loop     ; Bit 7 set -> mark room_ladder_map

@stamp_blk_col_loop
    lda (zp_room_obj_ptr),y
    beq @skip_blk_cell          ; Code 0 is transparent and never blocks
    sty zp_room_col_save
    tya
    clc
    adc zp_room_cur_x
    tax                         ; X = col (0..39)
    lda zp_room_blk_row
    clc
    adc col_byte_off,x
    tay
    lda room_block_map,y
    ora col_bit_mask,x
    sta room_block_map,y
    ldy zp_room_col_save
@skip_blk_cell
    dey
    bpl @stamp_blk_col_loop
    bmi @stamp_row_next         ; Unconditional (Y == $FF)

@stamp_lad_col_loop
    lda (zp_room_obj_ptr),y
    beq @skip_lad_cell          ; Code 0 is transparent
    sty zp_room_col_save
    tya
    clc
    adc zp_room_cur_x
    tax                         ; X = col (0..39)
    lda zp_room_blk_row
    clc
    adc col_byte_off,x
    tay
    lda room_ladder_map,y
    ora col_bit_mask,x
    sta room_ladder_map,y
    ldy zp_room_col_save
@skip_lad_cell
    dey
    bpl @stamp_lad_col_loop

@stamp_row_next
    dec zp_room_row_cnt
    beq @stamp_done

    clc
    lda zp_room_obj_ptr
    adc zp_room_obj_w
    sta zp_room_obj_ptr
    lda zp_room_obj_ptr+1
    adc #0
    sta zp_room_obj_ptr+1

    inc zp_room_draw_y
    jmp @stamp_row_loop

@stamp_done
    clc
    lda zp_room_cur_x
    adc zp_room_obj_w
    sta zp_room_cur_x
    dec zp_room_rep_w_cnt
    beq @rep_x_done
    jmp @rep_x_loop
@rep_x_done

    clc
    lda zp_room_cur_y
    adc zp_room_obj_h
    sta zp_room_cur_y
    dec zp_room_rep_h_cnt
    beq @rep_y_done
    jmp @rep_y_loop
@rep_y_done

@next_inst
    inc zp_room_inst_idx
    lda zp_room_inst_idx
    cmp zp_room_inst_cnt
    beq @done
    jmp @inst_loop

@done
    rts
.endp

; ------------------------------------------------------------------------------
; room_draw — Renders a compiled room into SCREEN_VRAM (40x24, 960 bytes) and
;             builds room_block_map (120 bytes) and room_ladder_map (120 bytes)
; Input:
;   X = room ID (1..ROOM_MAX_ID)
; Uses:
;   Zero page $B0..$CE (see zeropage.asm), rect_mode = $00
; Notes:
;   - Clears SCREEN_VRAM, room_block_map, and room_ladder_map to 0.
;   - Shares _room_render_core with room_redraw_rect (factoring avoids
;     duplicating instance decoding, z-order, repeats, and pickable skipping,
;     while rect_mode=$00 keeps the unclipped full-draw inner loop fast).
; ------------------------------------------------------------------------------
.proc room_draw
    txa
    pha                         ; Preserve room ID across clear routines
    jsr clear_screen_vram
    jsr clear_room_block_map
    jsr clear_room_ladder_map
    lda #0
    sta rect_mode               ; Full-screen unclipped mode ($00)
    pla
    tax                         ; X = room_id
    jmp _room_render_core       ; Shared instance iteration core
.endp

; ------------------------------------------------------------------------------
; room_redraw_rect — Repairs a single cell rectangle [rect_x..rect_x+rect_w-1] x
;                    [rect_y..rect_y+rect_h-1] in place WITHOUT display blanking
;                    or touching DLIST/DLI/VBI/DMACTL/NMIEN/zp_anim_active.
; Inputs:
;   X = room ID (1..ROOM_MAX_ID)
;   rect_x (0..39), rect_y (0..23), rect_w (1..40), rect_h (1..24)
;   (rect_w * rect_h <= RECT_REPAIR_BUF_CAP <= 255)
; Outputs:
;   - Composes exact final cell codes in rect_repair_buf (zero intermediate
;     VRAM states), updates room_block_map & room_ladder_map inside the rect
;     only, then copies rect_repair_buf into SCREEN_VRAM in one tight pass.
;   - Cells & map bits outside the rectangle are never written.
; Clobbers: A, X, Y, zp_room_* ($B0..$CE), rect_x2, rect_y2, rect_mode,
;           rect_col_lo, rect_col_hi, rect_buf_row, rect_repair_buf
; ------------------------------------------------------------------------------
.proc room_redraw_rect
    txa                         ; 2  (2)
    pha                         ; 3  (5)  Save room_id on stack

    ; 1. Compute exclusive clip bounds: rect_x2 = rect_x + rect_w, rect_y2 = rect_y + rect_h
    lda rect_x                  ; 4  (9)
    clc                         ; 2  (11)
    adc rect_w                  ; 4  (15)
    sta rect_x2                 ; 4  (19)
    lda rect_y                  ; 4  (23)
    clc                         ; 2  (25)
    adc rect_h                  ; 4  (29)
    sta rect_y2                 ; 4  (33)

    ; 2. Compute buf_len = rect_w * rect_h (<= 255) and zero rect_repair_buf[0..buf_len-1]
    lda #0                      ; 2  (35)
    ldy rect_h                  ; 4  (39)
@mul_len
    clc                         ; 2
    adc rect_w                  ; 4
    dey                         ; 2
    bne @mul_len                ; 2/3 (11 cyc/row)
    sta rect_buf_row            ; 4  Total cells in rect (1..255)
    lda #0                      ; 2
    tax                         ; 2
@clr_buf
    sta rect_repair_buf,x       ; 5
    inx                         ; 2
    cpx rect_buf_row            ; 4
    bne @clr_buf                ; 2/3 (14 cyc/cell)

    ; 3. Clear ONLY the rectangle's bits in room_block_map & room_ladder_map
    lda rect_y                  ; 4
    sta zp_room_draw_y          ; 3
@clr_map_row
    ldx zp_room_draw_y          ; 3
    lda block_row_off,x         ; 4
    sta zp_room_blk_row         ; 3
    ldx rect_x                  ; 4  X = col (rect_x .. rect_x2 - 1)
@clr_map_col
    lda zp_room_blk_row         ; 3
    clc                         ; 2
    adc col_byte_off,x          ; 4
    tay                         ; 2  Y = map byte index
    lda col_bit_mask,x          ; 4
    eor #$FF                    ; 2  Invert mask to clear single cell bit
    sta zp_room_col_save        ; 3
    and room_block_map,y        ; 4
    sta room_block_map,y        ; 5
    lda zp_room_col_save        ; 3
    and room_ladder_map,y       ; 4
    sta room_ladder_map,y       ; 5
    inx                         ; 2
    cpx rect_x2                 ; 4
    bcc @clr_map_col            ; 2/3 (~48 cyc/cell)
    inc zp_room_draw_y          ; 5
    lda zp_room_draw_y          ; 3
    cmp rect_y2                 ; 4
    bcc @clr_map_row            ; 2/3

    ; 4. Run shared instance core in clipped scratch-buffer mode ($80)
    lda #$80                    ; 2
    sta rect_mode               ; 4
    pla                         ; 4  Restore room_id
    tax                         ; 2
    jsr _room_render_core       ; 6+ Compose rect_repair_buf & rebuild rect map bits

    ; 5. Copy finished rect_repair_buf into SCREEN_VRAM in one tight pass (no flicker)
    lda rect_y                  ; 4
    sta zp_room_draw_y          ; 3
    ldx #0                      ; 2  X = linear buffer index (0..rect_w*rect_h-1)
@blit_row
    ldy zp_room_draw_y          ; 3
    clc                         ; 2
    lda screen_row_lo,y         ; 4
    adc rect_x                  ; 4
    sta zp_room_scr_ptr         ; 3
    lda screen_row_hi,y         ; 4
    adc #0                      ; 2
    sta zp_room_scr_ptr+1       ; 3
    ldy #0                      ; 2  Y = col offset within rect (0..rect_w-1)
@blit_col
    lda rect_repair_buf,x       ; 4
    sta (zp_room_scr_ptr),y     ; 6
    inx                         ; 2
    iny                         ; 2
    cpy rect_w                  ; 4
    bcc @blit_col               ; 2/3 (21 cyc/cell)
    inc zp_room_draw_y          ; 5
    lda zp_room_draw_y          ; 3
    cmp rect_y2                 ; 4
    bcc @blit_row               ; 2/3
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; _room_stamp_clipped — Clips current copy (zp_room_cur_x/y, zp_room_obj_w/h)
;                       against [rect_x,rect_x2) x [rect_y,rect_y2) and stamps
;                       non-zero cells into rect_repair_buf + block/ladder maps.
; Fast-rejects non-overlapping copies in 10..42 cycles.
; Preserves: zp_room_inst_*, zp_room_rep_*, zp_room_obj_id/w/h/nb,
;            zp_room_base_x, zp_room_cur_x, zp_room_cur_y, pickup_*
; ------------------------------------------------------------------------------
.proc _room_stamp_clipped
    ; Fast horizontal reject: cur_x >= rect_x2 OR cur_x + obj_w <= rect_x
    lda zp_room_cur_x           ; 3  (3)
    cmp rect_x2                 ; 4  (7)
    bcs @early_ret              ; 2/3(10) Right of clip window -> skip
    clc                         ; 2  (11)
    adc zp_room_obj_w           ; 3  (14) A = copy_x2
    cmp rect_x                  ; 4  (18)
    beq @early_ret              ; 2/3(21) Touching left edge only -> skip
    bcc @early_ret              ; 2/3(23) Left of clip window -> skip
    cmp rect_x2                 ; 4  (26)
    bcc @x2_min_ok              ; 2/3(29)
    lda rect_x2                 ; 4  (32) A = min(copy_x2, rect_x2)
@x2_min_ok
    sec                         ; 2  (34)
    sbc zp_room_cur_x           ; 3  (37)
    sec                         ; 2  (39)
    sbc #1                      ; 2  (41)
    sta rect_col_hi             ; 4  (45) Inclusive object-local end col (0..obj_w-1)

    ; Fast vertical reject: cur_y >= rect_y2 OR cur_y + obj_h <= rect_y
    lda zp_room_cur_y           ; 3
    cmp rect_y2                 ; 4
    bcs @early_ret              ; 2/3 Below clip window -> skip
    clc                         ; 2
    adc zp_room_obj_h           ; 3  A = copy_y2
    cmp rect_y                  ; 4
    beq @early_ret              ; 2/3 Above clip window -> skip
    bcc @early_ret              ; 2/3
    cmp rect_y2                 ; 4
    bcc @y2_min_ok              ; 2/3
    lda rect_y2                 ; 4  A = min(copy_y2, rect_y2)
    jmp @y2_min_ok              ; 3
@early_ret
    rts                         ; 6  Early reject return
@y2_min_ok
    pha                         ; 3  Stack: [min_y2]

    ; Compute dx_lo = max(0, rect_x - cur_x)
    lda rect_x                  ; 4
    sec                         ; 2
    sbc zp_room_cur_x           ; 3
    bcs @dx_lo_ok               ; 2/3
    lda #0                      ; 2
@dx_lo_ok
    sta rect_col_lo             ; 4  Inclusive object-local start col (0..rect_col_hi)

    ; Compute dy_lo = max(0, rect_y - cur_y), draw_y = cur_y + dy_lo, row_cnt = min_y2 - draw_y
    lda rect_y                  ; 4
    sec                         ; 2
    sbc zp_room_cur_y           ; 3
    bcs @dy_lo_ok               ; 2/3
    lda #0                      ; 2
@dy_lo_ok
    tay                         ; 2  Y = dy_lo (0..obj_h-1)
    clc                         ; 2
    adc zp_room_cur_y           ; 3
    sta zp_room_draw_y          ; 3  First clipped screen row (rect_y..rect_y2-1)
    pla                         ; 4  A = min_y2
    sec                         ; 2
    sbc zp_room_draw_y          ; 3
    sta zp_room_row_cnt         ; 3  Clipped row count (>= 1)

    ; Advance zp_room_obj_ptr to obj_data[obj_id] + dy_lo * obj_w
    ldx zp_room_obj_id          ; 3
    jsr _room_resolve_door_alt  ; 6+ Substitute OPEN alternative if open teleport endpoint (preserves Y)
    lda obj_data_lo,x           ; 4
    sta zp_room_obj_ptr         ; 3
    lda obj_data_hi,x           ; 4
    sta zp_room_obj_ptr+1       ; 3
    cpy #0                      ; 2
    beq @obj_ptr_ready          ; 2/3
@adv_obj_ptr
    clc                         ; 2
    lda zp_room_obj_ptr         ; 3
    adc zp_room_obj_w           ; 3
    sta zp_room_obj_ptr         ; 3
    lda zp_room_obj_ptr+1       ; 3
    adc #0                      ; 2
    sta zp_room_obj_ptr+1       ; 3
    dey                         ; 2
    bne @adv_obj_ptr            ; 2/3
@obj_ptr_ready

    ; Compute rect_buf_row = (zp_room_draw_y - rect_y) * rect_w
    lda zp_room_draw_y          ; 3
    sec                         ; 2
    sbc rect_y                  ; 4
    tay                         ; 2
    lda #0                      ; 2
    cpy #0                      ; 2
    beq @buf_row_ready          ; 2/3
@mul_buf_row
    clc                         ; 2
    adc rect_w                  ; 4
    dey                         ; 2
    bne @mul_buf_row            ; 2/3
@buf_row_ready
    sta rect_buf_row            ; 4

@clip_row_loop
    ldx zp_room_draw_y          ; 3
    lda block_row_off,x         ; 4
    sta zp_room_blk_row         ; 3
    ldy rect_col_hi             ; 4  Y = object-local col dx (rect_col_hi down to rect_col_lo)
@clip_col_loop
    lda (zp_room_obj_ptr),y     ; 5
    beq @clip_skip              ; 2/3 Code 0 is transparent
    pha                         ; 3  Stack: [cell_code]
    sty zp_room_col_save        ; 3  Save object-local col Y
    tya                         ; 2
    clc                         ; 2
    adc zp_room_cur_x           ; 3
    tay                         ; 2  Y = screen_col (rect_x..rect_x2-1)
    sec                         ; 2
    sbc rect_x                  ; 4  A = screen_col - rect_x (0..rect_w-1)
    clc                         ; 2
    adc rect_buf_row            ; 4  A = linear offset in rect_repair_buf
    tax                         ; 2
    pla                         ; 4  A = cell_code
    sta rect_repair_buf,x       ; 5  Store composed cell code into scratch buffer

    lda zp_room_obj_nb          ; 3
    bmi @clip_mark_lad          ; 2/3 Bit 7 set -> ladder
    and #OBJ_FLAG_NON_BLOCKABLE ; 2
    bne @clip_after_map         ; 2/3 Non-blockable non-ladder -> no map bit

    ; Mark room_block_map for (col=Y, row=zp_room_draw_y)
    tya                         ; 2
    tax                         ; 2  X = screen_col
    lda zp_room_blk_row         ; 3
    clc                         ; 2
    adc col_byte_off,x          ; 4
    tay                         ; 2
    lda room_block_map,y        ; 4
    ora col_bit_mask,x          ; 4
    sta room_block_map,y        ; 5
    jmp @clip_after_map         ; 3

@clip_mark_lad
    tya                         ; 2
    tax                         ; 2  X = screen_col
    lda zp_room_blk_row         ; 3
    clc                         ; 2
    adc col_byte_off,x          ; 4
    tay                         ; 2
    lda room_ladder_map,y       ; 4
    ora col_bit_mask,x          ; 4
    sta room_ladder_map,y       ; 5

@clip_after_map
    ldy zp_room_col_save        ; 3  Restore object-local col Y
@clip_skip
    cpy rect_col_lo             ; 4  Finished lowest clipped col?
    beq @clip_row_next          ; 2/3
    dey                         ; 2
    jmp @clip_col_loop          ; 3

@clip_row_next
    dec zp_room_row_cnt         ; 5
    beq @ret                    ; 2/3
    clc                         ; 2
    lda zp_room_obj_ptr         ; 3
    adc zp_room_obj_w           ; 3
    sta zp_room_obj_ptr         ; 3
    lda zp_room_obj_ptr+1       ; 3
    adc #0                      ; 2
    sta zp_room_obj_ptr+1       ; 3
    lda rect_buf_row            ; 4
    clc                         ; 2
    adc rect_w                  ; 4
    sta rect_buf_row            ; 4
    inc zp_room_draw_y          ; 5
    jmp @clip_row_loop          ; 3
@ret
    rts                         ; 6
.endp

; ------------------------------------------------------------------------------
; _room_resolve_door_alt — Substitutes OPEN door alternative when rendering an
;                          endpoint whose teleport is opened (opened_doors) OR
;                          whose matching key is in hero_keys.
; Inputs:
;   X = zp_room_obj_id, room_render_id, zp_room_cur_x, zp_room_cur_y
; Output:
;   X = effective object ID (tp_a_alt/tp_b_alt if open/key held, else zp_room_obj_id)
; Preserves: Y, all zp_room_*
; ------------------------------------------------------------------------------
.proc _room_resolve_door_alt
    .ifdef TELEPORT_COUNT
        .if TELEPORT_COUNT > 0
            .ifdef OBJ_FLAG_DOOR
    lda opened_doors                ; 4  (4)
    ora hero_keys                   ; 4  (8)
    beq @keep                       ; 2/3(11) Fast path: no doors open & no keys held
    lda obj_flags,x                 ; 4  (14)
    and #OBJ_FLAG_DOOR              ; 2  (16)
    beq @keep                       ; 2/3(19) Fast path: non-door object

    ldx #0                          ; 2
@tp_loop
    lda opened_doors                ; 4
    ora hero_keys                   ; 4
    and tp_id_mask,x                ; 4       Teleport X open OR matching key in inventory?
    beq @tp_next                    ; 2/3
    lda tp_a_room,x                 ; 4
    cmp room_render_id              ; 4
    bne @chk_b                      ; 2/3
    lda tp_a_obj,x                  ; 4
    cmp zp_room_obj_id              ; 3
    bne @chk_b                      ; 2/3
    lda tp_a_x,x                    ; 4
    cmp zp_room_cur_x               ; 3
    bne @chk_b                      ; 2/3
    lda tp_a_y,x                    ; 4
    cmp zp_room_cur_y               ; 3
    bne @chk_b                      ; 2/3
    lda tp_a_alt,x                  ; 4
    tax                             ; 2
    rts                             ; 6
@chk_b
    lda tp_b_room,x                 ; 4
    cmp room_render_id              ; 4
    bne @tp_next                    ; 2/3
    lda tp_b_obj,x                  ; 4
    cmp zp_room_obj_id              ; 3
    bne @tp_next                    ; 2/3
    lda tp_b_x,x                    ; 4
    cmp zp_room_cur_x               ; 3
    bne @tp_next                    ; 2/3
    lda tp_b_y,x                    ; 4
    cmp zp_room_cur_y               ; 3
    bne @tp_next                    ; 2/3
    lda tp_b_alt,x                  ; 4
    tax                             ; 2
    rts                             ; 6
@tp_next
    inx                             ; 2
    cpx #TELEPORT_COUNT             ; 2
    bcc @tp_loop                    ; 2/3
    ldx zp_room_obj_id              ; 3       Not an open endpoint -> restore original obj_id
@keep
            .endif
        .endif
    .endif
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; _room_render_core — Shared room instance iteration core for room_draw
;                     (rect_mode == $00) and room_redraw_rect (rect_mode == $80)
; Input:
;   X = room ID (1..ROOM_MAX_ID), rect_mode configured by caller
; ------------------------------------------------------------------------------
.proc _room_render_core
    stx room_render_id          ; Remember room ID for open-door alternative lookup
    jsr _room_init_inst_ptrs
    bne @inst_loop
    rts                         ; Empty room (N == 0)

@inst_loop
    ldy zp_room_inst_idx        ; 3
    lda (zp_room_inst_obj),y    ; 5
    sta zp_room_obj_id          ; 3
    tax                         ; 2  X = obj_id (1..OBJ_MAX_ID)

    ; Clipped-mode early instance reject BEFORE loading obj_w/h/flags/tags/rep.
    ; Preserves X = obj_id, Y = zp_room_inst_idx on fall-through to @load_obj_meta.
    ; Pickables always fall through so room_cur_pick_idx advances for every copy.
    bit rect_mode               ; 4  Bit 7 set -> clipped rect repair
    bpl @load_obj_meta          ; 2/3 Full room_draw -> skip reject
    lda obj_flags,x             ; 4
    and #OBJ_FLAG_PICKABLE      ; 2
    bne @load_obj_meta          ; 2/3 Pickable -> must visit every copy
    lda (zp_room_inst_x),y      ; 5  A = base_x
    cmp rect_x2                 ; 4  base_x >= rect_x2? (repeat-x only grows right)
    bcs @clip_skip_inst_raw     ; 2/3 Yes -> skip whole instance
    lda (zp_room_inst_yf),y     ; 5
    bmi @clip_chk_rep_y         ; 2/3 Repeated instance -> check base_y >= rect_y2
    and #INST_Y_COORD_MASK      ; 2  Single 1x1 instance: A = base_y
    cmp rect_y2                 ; 4  base_y >= rect_y2?
    bcs @clip_skip_done         ; 2/3 Below rect -> skip
    clc                         ; 2
    adc obj_h,x                 ; 4  A = base_y + obj_h
    cmp rect_y                  ; 4  base_y + obj_h <= rect_y?
    beq @clip_skip_done         ; 2/3 Above rect -> skip
    bcc @clip_skip_done         ; 2/3
    lda (zp_room_inst_x),y      ; 5  A = base_x (< rect_x2)
    clc                         ; 2
    adc obj_w,x                 ; 4  A = base_x + obj_w
    cmp rect_x                  ; 4  base_x + obj_w <= rect_x?
    beq @clip_skip_done         ; 2/3 Left of rect -> skip
    bcc @clip_skip_done         ; 2/3
    bcs @load_obj_meta          ; 3  Unconditional (C=1): overlaps rect
@clip_chk_rep_y
    and #INST_Y_COORD_MASK      ; 2  Repeated instance: A = base_y
    cmp rect_y2                 ; 4  base_y >= rect_y2? (repeat-y only grows down)
    bcc @load_obj_meta          ; 2/3 May overlap -> run full repeat loop
    inc zp_room_rep_idx         ; 5  Consume repeat table entry before skipping
    jmp @rep_y_done             ; 3
@clip_skip_inst_raw
    lda (zp_room_inst_yf),y     ; 5  Check if skipped instance had a repeat entry
    bpl @clip_skip_done         ; 2/3 Single 1x1 -> zp_room_rep_idx unchanged
    inc zp_room_rep_idx         ; 5  Repeated -> consume repeat table entry
@clip_skip_done
    jmp @rep_y_done             ; 3

@load_obj_meta
    lda obj_w,x
    sta zp_room_obj_w
    lda obj_h,x
    sta zp_room_obj_h
    lda obj_flags,x
    and #OBJ_FLAG_NON_BLOCKABLE
    sta zp_room_obj_nb
    lda obj_flags,x
    and #OBJ_FLAG_PICKABLE
    beq @draw_not_pick
    lda zp_room_obj_nb
    ora #ROOM_OBJ_FLAG_PICKABLE
    sta zp_room_obj_nb
@draw_not_pick
    .ifdef TAG_LADDER
        .if TAG_LADDER_PLANE == 0
    lda obj_tags0,x
        .elseif TAG_LADDER_PLANE == 1
    lda obj_tags1,x
        .elseif TAG_LADDER_PLANE == 2
    lda obj_tags2,x
        .else
    lda obj_tags3,x
        .endif
    and #TAG_LADDER
    beq @not_ladder_obj
    lda zp_room_obj_nb
    ora #ROOM_OBJ_FLAG_LADDER
    sta zp_room_obj_nb
@not_ladder_obj
    .endif

    lda (zp_room_inst_x),y
    sta zp_room_base_x

    lda (zp_room_inst_yf),y
    bpl @single_rep             ; Bit 7 clear -> 1x1 repeat
    and #INST_Y_COORD_MASK
    sta zp_room_cur_y
    ldy zp_room_rep_idx
    lda (zp_room_rep_w),y
    sta zp_room_rep_w_tot
    lda (zp_room_rep_h),y
    sta zp_room_rep_h_cnt
    inc zp_room_rep_idx
    jmp @rep_y_loop

@single_rep
    and #INST_Y_COORD_MASK
    sta zp_room_cur_y
    lda #1
    sta zp_room_rep_w_tot
    sta zp_room_rep_h_cnt

@rep_y_loop
    ; Clipped-mode fast vertical instance/row rejection (non-pickables only, so
    ; room_cur_pick_idx is never skipped for pickables)
    bit rect_mode               ; 4  Bit 7 set -> clipped rect repair
    bpl @rep_y_enter            ; 2/3
    bit zp_room_obj_nb          ; 3  V = ROOM_OBJ_FLAG_PICKABLE
    bvs @rep_y_enter            ; 2/3 Pickable must visit every copy to advance cursor
    lda zp_room_base_x          ; 3
    cmp rect_x2                 ; 4  Entire repeat-x span right of rect?
    bcs @skip_inst              ; 2/3 Yes -> skip whole instance
    lda zp_room_cur_y           ; 3
    cmp rect_y2                 ; 4  This row and all lower repeat-y rows below rect?
    bcs @skip_inst              ; 2/3 Yes -> exit repeat-y loop early
    clc                         ; 2
    adc zp_room_obj_h           ; 3
    cmp rect_y                  ; 4  Whole repeat-x row above rect?
    beq @skip_row               ; 2/3 Yes -> skip entire horizontal repeat row
    bcc @skip_row               ; 2/3
    bcs @rep_y_enter            ; 3  Unconditional (C=1)
@skip_inst
    jmp @rep_y_done             ; 3
@skip_row
    jmp @rep_x_done             ; 3

@rep_y_enter
    lda zp_room_base_x          ; 3
    sta zp_room_cur_x           ; 3
    lda zp_room_rep_w_tot       ; 3
    sta zp_room_rep_w_cnt       ; 3
    bit rect_mode               ; 4  Clipped repair mode?
    bpl @rep_x_loop             ; 2/3 No -> full room_draw
    bit zp_room_obj_nb          ; 3  V = ROOM_OBJ_FLAG_PICKABLE
    bvs @rep_x_loop             ; 2/3 Pickable -> visit every copy in order

    ; Clipped non-pickable fast X loop:
    ; - Break immediately once cur_x >= rect_x2 (all remaining copies are right of rect)
    ; - Skip copies with cur_x + obj_w <= rect_x without JSR _room_stamp_clipped
@clip_x_loop
    lda zp_room_cur_x           ; 3
    cmp rect_x2                 ; 4  cur_x >= rect_x2?
    bcs @skip_row               ; 2/3 Yes -> exit row early (jmp @rep_x_done)
    clc                         ; 2
    adc zp_room_obj_w           ; 3  A = cur_x + obj_w
    cmp rect_x                  ; 4  cur_x + obj_w <= rect_x?
    beq @clip_x_next            ; 2/3 Touching left edge -> skip copy
    bcc @clip_x_next            ; 2/3 Left of rect -> skip copy
    jsr _room_stamp_clipped     ; 6+ Overlaps rect -> stamp clipped cells
    lda zp_room_cur_x           ; 3
    clc                         ; 2
    adc zp_room_obj_w           ; 3  A = cur_x + obj_w
@clip_x_next
    sta zp_room_cur_x           ; 3
    dec zp_room_rep_w_cnt       ; 5
    bne @clip_x_loop            ; 2/3
    beq @skip_row               ; 3  Unconditional (Z=1 -> jmp @rep_x_done)

@rep_x_loop
    bit zp_room_obj_nb
    bvc @chk_clip_mode
    ldx room_cur_pick_idx
    inc room_cur_pick_idx
    jsr pickup_is_collected
    bcc @chk_clip_mode
    jmp @stamp_done
@chk_clip_mode
    bit rect_mode               ; Bit 7 set -> clipped repair into rect_repair_buf
    bpl @do_stamp_draw
    jsr _room_stamp_clipped
    jmp @stamp_done
@do_stamp_draw
    ldx zp_room_obj_id
    jsr _room_resolve_door_alt  ; Substitute OPEN alternative if open teleport endpoint
    lda obj_data_lo,x
    sta zp_room_obj_ptr
    lda obj_data_hi,x
    sta zp_room_obj_ptr+1

    lda zp_room_cur_y
    sta zp_room_draw_y
    lda zp_room_obj_h
    sta zp_room_row_cnt

@stamp_row_loop
    ldx zp_room_draw_y
    clc
    lda screen_row_lo,x
    adc zp_room_cur_x
    sta zp_room_scr_ptr
    lda screen_row_hi,x
    adc #0
    sta zp_room_scr_ptr+1

    ldy zp_room_obj_w
    dey
    lda zp_room_obj_nb
    bmi @stamp_lad_row          ; Bit 7 set -> non-blockable ladder marks room_ladder_map
    and #OBJ_FLAG_NON_BLOCKABLE
    bne @stamp_col_loop         ; Non-blockable non-ladder objects never mark bitmaps

    ldx zp_room_draw_y
    lda block_row_off,x
    sta zp_room_blk_row
@stamp_blk_col_loop
    lda (zp_room_obj_ptr),y
    beq @skip_blk_cell          ; Code 0 is transparent and never blocks
    sta (zp_room_scr_ptr),y
    sty zp_room_col_save
    tya
    clc
    adc zp_room_cur_x
    tax                         ; X = col (0..39)
    lda zp_room_blk_row
    clc
    adc col_byte_off,x
    tay
    lda room_block_map,y
    ora col_bit_mask,x
    sta room_block_map,y
    ldy zp_room_col_save
@skip_blk_cell
    dey
    bpl @stamp_blk_col_loop
    bmi @stamp_row_next         ; Unconditional (Y == $FF)

@stamp_lad_row
    ldx zp_room_draw_y
    lda block_row_off,x
    sta zp_room_blk_row
@stamp_lad_col_loop
    lda (zp_room_obj_ptr),y
    beq @skip_lad_cell          ; Code 0 is transparent
    sta (zp_room_scr_ptr),y
    sty zp_room_col_save
    tya
    clc
    adc zp_room_cur_x
    tax                         ; X = col (0..39)
    lda zp_room_blk_row
    clc
    adc col_byte_off,x
    tay
    lda room_ladder_map,y
    ora col_bit_mask,x
    sta room_ladder_map,y
    ldy zp_room_col_save
@skip_lad_cell
    dey
    bpl @stamp_lad_col_loop
    bmi @stamp_row_next         ; Unconditional (Y == $FF)

@stamp_col_loop
    lda (zp_room_obj_ptr),y
    beq @skip_cell              ; Code 0 is transparent
    sta (zp_room_scr_ptr),y
@skip_cell
    dey
    bpl @stamp_col_loop

@stamp_row_next
    dec zp_room_row_cnt
    beq @stamp_done

    clc
    lda zp_room_obj_ptr
    adc zp_room_obj_w
    sta zp_room_obj_ptr
    lda zp_room_obj_ptr+1
    adc #0
    sta zp_room_obj_ptr+1

    inc zp_room_draw_y
    jmp @stamp_row_loop

@stamp_done
    clc
    lda zp_room_cur_x
    adc zp_room_obj_w
    sta zp_room_cur_x
    dec zp_room_rep_w_cnt
    beq @rep_x_done
    jmp @rep_x_loop
@rep_x_done

    clc
    lda zp_room_cur_y
    adc zp_room_obj_h
    sta zp_room_cur_y
    dec zp_room_rep_h_cnt
    beq @rep_y_done
    jmp @rep_y_loop
@rep_y_done

    inc zp_room_inst_idx
    lda zp_room_inst_idx
    cmp zp_room_inst_cnt
    beq @done
    jmp @inst_loop

@done
    rts
.endp

; ------------------------------------------------------------------------------
; room_get_pickable_amount — Looks up per-instance amount for an anchor cell (x,y)
; Iterates compacted room_inst_block (6th plane inst_amount at base+3*N+2*R).
; Entries without INST_FLAG_AMOUNT ($40) are skipped cleanly while tracking rep_idx.
; Repeated pickable entries match every copy anchor (x + rx*w, y + ry*h).
; Inputs:
;   X = room ID (1..ROOM_MAX_ID)
;   A = target anchor X (0..39)
;   Y = target anchor Y (0..23)
; Outputs:
;   A = amount (1..255 if found with non-zero amount; 0 if not found / amount==0)
;   Z = 1 iff A == 0; C = 1 iff found with non-zero amount (C = 0 otherwise)
; Clobbers:
;   A, X, Y, zp_room_* ($B0..$CE)
; ------------------------------------------------------------------------------
.proc room_get_pickable_amount
    sta zp_room_base_x          ; 3  Save target anchor X
    sty zp_room_draw_y          ; 3  Save target anchor Y
    cpx #0                      ; 2
    beq @not_found              ; 2/3

    jsr _room_init_inst_ptrs    ; 6+ Setup SoA pointers, zp_room_rep_idx=0, preserves X
    beq @not_found              ; 2/3 Empty room (N == 0)

    ; inst_amount plane starts right after rep_h: rep_h + room_rep_count[room_id]
    clc                         ; 2
    lda zp_room_rep_h           ; 3
    adc room_rep_count,x        ; 4
    sta zp_room_obj_ptr         ; 3
    lda zp_room_rep_h+1         ; 3
    adc #0                      ; 2
    sta zp_room_obj_ptr+1       ; 3

    ldy #0                      ; 2  Y = instance index (0..N-1)
@entry_loop
    lda (zp_room_inst_yf),y     ; 5
    sta zp_room_col_save        ; 3  Preserve y_flag (bit7=repeat, bit6=amount, bits0..4=y)
    and #INST_FLAG_AMOUNT       ; 2
    bne @has_amount             ; 2/3

    lda zp_room_col_save        ; 3  No amount: advance rep_idx iff bit 7 set
    bpl @next_entry             ; 2/3
    inc zp_room_rep_idx         ; 5
    jmp @next_entry             ; 3

@has_amount
    lda zp_room_col_save        ; 3
    bmi @check_repeat           ; 2/3 Bit 7 set -> expand repeat-w x repeat-h grid

    lda (zp_room_inst_x),y      ; 5  Single copy: compare (inst_x[y], y_flag & $1F)
    cmp zp_room_base_x          ; 3
    bne @miss_amt               ; 2/3
    lda zp_room_col_save        ; 3
    and #INST_Y_COORD_MASK      ; 2
    cmp zp_room_draw_y          ; 3
    beq @found                  ; 2/3

@miss_amt
    inc zp_room_inst_idx        ; 5  Advance amount plane cursor
@next_entry
    iny                         ; 2
    cpy zp_room_inst_cnt        ; 3  Reached N?
    bcc @entry_loop             ; 2/3

@not_found
    lda #0                      ; 2  A=0, Z=1, C=0
    clc                         ; 2
    rts                         ; 6

@found
    ldy zp_room_inst_idx        ; 3
    lda (zp_room_obj_ptr),y     ; 5  A = inst_amount[amt_idx] (1..255 -> Z=0)
    sec                         ; 2  C = 1 (found)
    rts                         ; 6

@check_repeat
    sty zp_room_row_cnt         ; 3  Preserve entry index Y across repeat scan
    lda (zp_room_inst_obj),y    ; 5
    tax                         ; 2  X = obj_id
    lda obj_w,x                 ; 4
    sta zp_room_obj_w           ; 3
    lda obj_h,x                 ; 4
    sta zp_room_obj_h           ; 3
    lda (zp_room_inst_x),y      ; 5
    sta zp_room_cur_x           ; 3

    ldy zp_room_rep_idx         ; 3
    lda (zp_room_rep_w),y       ; 5
    sta zp_room_rep_w_cnt       ; 3
    lda (zp_room_rep_h),y       ; 5
    sta zp_room_rep_h_cnt       ; 3
    inc zp_room_rep_idx         ; 5

@rep_x_loop
    lda zp_room_cur_x           ; 3
    cmp zp_room_base_x          ; 3
    beq @x_matched              ; 2/3
    bcs @rep_miss               ; 2/3 cur_x > target_x
    clc                         ; 2
    adc zp_room_obj_w           ; 3
    sta zp_room_cur_x           ; 3
    dec zp_room_rep_w_cnt       ; 5
    bne @rep_x_loop             ; 2/3

@rep_miss
    ldy zp_room_row_cnt         ; 3  Restore entry index Y
    jmp @miss_amt               ; 3  Unconditional (safe even when Y == 0)

@x_matched
    lda zp_room_col_save        ; 3
    and #INST_Y_COORD_MASK      ; 2
    sta zp_room_cur_y           ; 3
@rep_y_loop
    lda zp_room_cur_y           ; 3
    cmp zp_room_draw_y          ; 3
    beq @found                  ; 2/3 Matches repeated copy anchor (target_x, target_y)
    bcs @rep_miss               ; 2/3 cur_y > target_y
    clc                         ; 2
    adc zp_room_obj_h           ; 3
    sta zp_room_cur_y           ; 3
    dec zp_room_rep_h_cnt       ; 5
    bne @rep_y_loop             ; 2/3
    jmp @rep_miss               ; 3
.endp

; ------------------------------------------------------------------------------
; room_setup_display — Resolves row styles, builds 36-byte room_dlist (ANTIC 2
;                      status bar + 1 blank line + 24 ANTIC 4 rows) & DLI table,
;                      and applies status-line style to OS shadow/HW registers.
; Input:
;   X = room ID (1..ROOM_MAX_ID)
; Outputs:
;   cur_room_id          = X
;   cur_row_style[0..23] = style ID for each Mode 4 row
;   room_dlist[0..35]    = complete Display List (status ANTIC 2 + BLANK1 + 24x ANTIC 4 + JVB)
;   room_dli_style[0..K] = style IDs: entry 0 = cur_row_style[0] (status -> row 0),
;                          entries 1..K = mid-room row-style transitions
;   room_dli_count       = K + 1 (1..24; always >= 1 due to status-line DLI)
;   zp_dli_idx           = 0
; ------------------------------------------------------------------------------
.proc room_setup_display
    stx cur_room_id

    ; 1. Resolve 24 per-row styles into cur_row_style[0..23]
    lda room_flags,x
    and #ROOM_FLAG_UNIFORM_STYLE
    beq @mixed_styles

    lda room_rowstyle_lo,x      ; Uniform single style ID
    ldy #ROOM_HEIGHT-1
@fill_uniform
    sta cur_row_style,y
    dey
    bpl @fill_uniform
    jmp @build_dlist

@mixed_styles
    lda room_rowstyle_lo,x
    sta zp_room_obj_ptr
    lda room_rowstyle_hi,x
    sta zp_room_obj_ptr+1
    ldy #ROOM_HEIGHT-1
@copy_mixed
    lda (zp_room_obj_ptr),y
    sta cur_row_style,y
    dey
    bpl @copy_mixed

@build_dlist
    ; 1b. Populate per-row enemy area map cur_row_en_area[0..23] ($FF = no area)
    .ifdef ENEMY_RAM_START
    lda #$FF
    ldy #(ROOM_HEIGHT - 1)
@clr_en_rows
    sta cur_row_en_area,y
    dey
    bpl @clr_en_rows

        .if ENEMY_AREA_COUNT > 0
        ldx cur_room_id
        lda room_enemy_area_count,x
        beq @en_rows_done
        sta zp_room_inst_cnt        ; Local area count
        lda room_enemy_area_start,x
        sta zp_room_inst_idx        ; Global area cursor
        lda #0
        sta zp_room_rep_idx         ; Local area index (0..count-1)
@fill_en_area_loop
        ldx zp_room_inst_idx
        ldy earea_first_row,x
        lda earea_last_row,x
        sta zp_room_draw_y          ; Inclusive last_row
        lda zp_room_rep_idx         ; Local area index
@fill_en_row_inner
        sta cur_row_en_area,y
        cpy zp_room_draw_y
        beq @fill_en_area_next
        iny
        bne @fill_en_row_inner
@fill_en_area_next
        inc zp_room_inst_idx
        inc zp_room_rep_idx
        lda zp_room_rep_idx
        cmp zp_room_inst_cnt
        bcc @fill_en_area_loop
@en_rows_done
        .endif
    .endif

    ; 2. Populate room_dlist (36 bytes: $3440..$3463) & merged style/enemy DLI tables
    ;    Top lines above row 0: 8 + 8 + 4 blank + 8 status + 1 blank = 29
    lda #DL_BLANK8
    sta room_dlist+0
    sta room_dlist+1
    lda #DL_BLANK4
    sta room_dlist+2

    ; Status line (offsets 3..5): ANTIC Mode 2 + LMS STATUS_LINE_VRAM + DLI
    lda #(DL_MODE_2 | DL_LMS | DL_DLI)
    sta room_dlist+3
    lda #<STATUS_LINE_VRAM
    sta room_dlist+4
    lda #>STATUS_LINE_VRAM
    sta room_dlist+5

    ; 1 blank scanline separating status bar from room row 0 (offset 6)
    lda #DL_BLANK1
    sta room_dlist+6

    ; Room row 0 LMS address (offsets 8..9): SCREEN_VRAM
    lda #<SCREEN_VRAM
    sta room_dlist+8
    lda #>SCREEN_VRAM
    sta room_dlist+9

    ; DLI #0 (status line -> row 0) always restores cur_row_style[0]
    lda cur_row_style+0
    sta room_dli_style+0
    .ifdef ENEMY_RAM_START
    lda cur_row_en_area+0
    sta room_dli_en_area+0
    bmi @dli0_no_en
    lda #DLI_MODE_STYLE_EN_PRE  ; Row 0 starts an enemy band: set P2/P3 pre-WSYNC on status line 7
    bne @dli0_store_flag        ; Unconditional (non-zero)
@dli0_no_en
    lda #DLI_MODE_STYLE_ONLY
@dli0_store_flag
    sta room_dli_flags+0
    .endif
    ldy #1                      ; Y = number of scheduled DLIs (starts at 1)

    ; Rows 0..22: schedule DLI on row X whenever style[X+1] != style[X] OR en_area[X+1] != en_area[X]
    ldx #0
@dl_row_loop
    lda #0
    sta zp_room_obj_nb          ; Bit 0 = style changed, Bit 1 = enemy area changed
    lda cur_row_style,x
    cmp cur_row_style+1,x
    beq @chk_en_change
    inc zp_room_obj_nb          ; Bit 0 = 1 (style changed)
@chk_en_change
    .ifdef ENEMY_RAM_START
    lda cur_row_en_area,x
    cmp cur_row_en_area+1,x
    beq @decide_row_dli
    lda zp_room_obj_nb
    ora #$02                    ; Bit 1 = 1 (enemy band changed)
    sta zp_room_obj_nb
    .endif
@decide_row_dli
    lda zp_room_obj_nb
    beq @row_no_dli

    ; Record merged DLI transition entry Y for next row (X+1)
    lda cur_row_style+1,x
    sta room_dli_style,y
    .ifdef ENEMY_RAM_START
    lda cur_row_en_area+1,x
    sta room_dli_en_area,y
    lda zp_room_obj_nb
    cmp #$01
    beq @flag_style_only
    cmp #$02
    beq @flag_en_only
    ; Both style AND enemy band changed: PRE if leaving gap ($FF -> area), else POST
    lda cur_row_en_area,x
    bpl @flag_style_en_post     ; Previous row had an enemy band -> must write P2/P3 post-WSYNC
    lda #DLI_MODE_STYLE_EN_PRE
    bne @store_dli_flag         ; Unconditional
@flag_style_only
    lda #DLI_MODE_STYLE_ONLY
    beq @store_dli_flag         ; Unconditional
@flag_en_only
    lda #DLI_MODE_ENEMY_ONLY
    bne @store_dli_flag         ; Unconditional
@flag_style_en_post
    lda #DLI_MODE_STYLE_EN_POST
@store_dli_flag
    sta room_dli_flags,y
    .endif
    iny
    cpx #0
    bne @row_dli_mid
    lda #(DL_MODE_4 | DL_LMS | DL_DLI)
    sta room_dlist+7
    bne @row_next               ; Unconditional
@row_dli_mid
    lda #(DL_MODE_4 | DL_DLI)
    sta room_dlist+9,x
    bne @row_next               ; Unconditional

@row_no_dli
    cpx #0
    bne @row_plain_mid
    lda #(DL_MODE_4 | DL_LMS)
    sta room_dlist+7
    bne @row_next               ; Unconditional
@row_plain_mid
    lda #DL_MODE_4
    sta room_dlist+9,x

@row_next
    inx
    cpx #(ROOM_HEIGHT - 1)      ; 23
    bcc @dl_row_loop

    ; Row 23 (offset 32): final row never schedules a DLI
    lda #DL_MODE_4
    sta room_dlist+32

    ; JVB instruction (offsets 33..35)
    lda #DL_JVB
    sta room_dlist+33
    lda #<room_dlist
    sta room_dlist+34
    lda #>room_dlist
    sta room_dlist+35

    sty room_dli_count

    ; 3. Apply status-line style to OS shadows & hardware registers (loaded by OS VBI
    ;    at top of frame). Uses title_charset_2 ($4800), which embeds fonts/font.fnt
    ;    at GAME_FONT_GLYPH_OFFSET. Keep COLOR0/COLOR3 at row 0 values (unused by
    ;    ANTIC 2) so DLI #0 only needs CHBASE/COLBK/COLPF1/COLPF2 before row 0 pixel 0.
    lda #>title_charset_2
    sta CHBAS
    sta CHBASE
    lda #$02                    ; Normal video + inverse video bit enabled (glyph 128)
    sta CHACT
    sta CHACTL
    lda #STATUS_COLBK
    sta COLOR4
    sta COLBK
    lda #STATUS_COLPF2
    sta COLOR2
    sta COLPF2
    lda #STATUS_COLPF1
    sta COLOR1
    sta COLPF1

    ldy cur_row_style+0
    lda style_colpf0,y
    sta COLOR0
    sta COLPF0
    lda style_colpf3,y
    sta COLOR3
    sta COLPF3

    lda #0
    sta zp_dli_idx
    rts
.endp
