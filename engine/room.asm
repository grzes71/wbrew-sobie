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
    sta zp_room_col_save        ; 3
    tya                         ; 2
    cmp zp_room_col_save        ; 3
    bcc @not_ladder             ; 2/3
    sty zp_room_obj_nb          ; 3
    stx zp_room_blk_row         ; 3
@loop
    ldx zp_room_blk_row         ; 3
    ldy zp_room_col_save        ; 3
    jsr cell_ladder             ; 6+
    bcs @is_ladder              ; 2/3
    lda zp_room_col_save        ; 3
    cmp zp_room_obj_nb          ; 3
    bcs @not_ladder             ; 2/3
    inc zp_room_col_save        ; 5
    bne @loop                   ; 3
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
;   Zero page $B0..$CE (see zeropage.asm)
; Notes:
;   - Clears SCREEN_VRAM, room_block_map, and room_ladder_map to 0.
;   - Draws instances in stored order (non-blockable first, then blockable).
;   - Expands repeat-x / repeat-y / repeat-xy in steps of (obj_w, obj_h).
;   - Cell code 0 is transparent and never overwrites VRAM or sets blocking bits.
; ------------------------------------------------------------------------------
.proc room_draw
    txa
    pha                         ; Preserve room ID across clear routines
    jsr clear_screen_vram
    jsr clear_room_block_map
    jsr clear_room_ladder_map
    pla
    tax                         ; X = room_id

    jsr _room_init_inst_ptrs
    bne @inst_loop
    rts                         ; Empty room (N == 0)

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
    lda zp_room_base_x
    sta zp_room_cur_x
    lda zp_room_rep_w_tot
    sta zp_room_rep_w_cnt

@rep_x_loop
    bit zp_room_obj_nb
    bvc @do_stamp_draw
    ldx room_cur_pick_idx
    inc room_cur_pick_idx
    jsr pickup_is_collected
    bcc @do_stamp_draw
    jmp @stamp_done
@do_stamp_draw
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
    ; 2. Populate room_dlist (36 bytes: $3440..$3463) & room_dli_style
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
    ldy #1                      ; Y = number of scheduled DLIs (starts at 1)

    ; Row 0 instruction (offset 7): DL_MODE_4 | DL_LMS [| DL_DLI]
    lda cur_row_style+0
    cmp cur_row_style+1
    beq @row0_no_dli
    lda cur_row_style+1
    sta room_dli_style,y
    iny
    lda #(DL_MODE_4 | DL_LMS | DL_DLI)
    bne @row0_store             ; Unconditional (non-zero)
@row0_no_dli
    lda #(DL_MODE_4 | DL_LMS)
@row0_store
    sta room_dlist+7

    ; Rows 1..22 (offsets 10..31 = room_dlist + 9 + X)
    ldx #1
@dl_row_loop
    lda cur_row_style,x
    cmp cur_row_style+1,x
    beq @row_no_dli
    lda cur_row_style+1,x
    sta room_dli_style,y
    iny
    lda #(DL_MODE_4 | DL_DLI)
    bne @row_store              ; Unconditional (non-zero)
@row_no_dli
    lda #DL_MODE_4
@row_store
    sta room_dlist+9,x
    inx
    cpx #ROOM_HEIGHT-1          ; 23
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
    ;    at top of frame). Keep COLOR0/COLOR3 at row 0 values (unused by ANTIC 2) so
    ;    DLI #0 only needs CHBASE/COLBK/COLPF1/COLPF2 before row 0 pixel 0.
    lda #>status_font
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
