; ==============================================================================
; ENGINE/TELEPORTS.ASM — Door Interaction Area, Unlocking & Teleport Resolution
; Target: MOS 6502 (official opcodes only), 0..4 bidirectional door teleports
; ==============================================================================

TELEPORT_REQ_NONE       = $FF       ; Sentinel in tp_req_idx: no teleport requested

; ------------------------------------------------------------------------------
; teleports_reset — Clears pending teleport request mailbox
; Called on game_enter (and defensively in hero_init).
; Clobbers: A
; ------------------------------------------------------------------------------
.proc teleports_reset
    lda #TELEPORT_REQ_NONE          ; 2  (2)
    sta tp_req_idx                  ; 4  (6)
    lda #0                          ; 2  (8)
    sta tp_req_side                 ; 4  (12)
    rts                             ; 6  (18)
.endp

; ------------------------------------------------------------------------------
; _tp_box_overlaps_hero — Tests hero box (pickup_hx1..hy2) against door endpoint
; Strict half-open rectangle overlap against door visual box [dx1,dx2) x [dy1,dy2).
; Inputs:
;   A = endpoint cell X (0..39)
;   Y = endpoint cell Y (0..23)
;   X = endpoint object ID (1..OBJ_MAX_ID)
;   pickup_hx1..pickup_hy2 populated by pickup_compute_hero_box
; Outputs:
;   C = 1 if overlapping, C = 0 otherwise
; Clobbers: A, Y, tp_tmp2
; ------------------------------------------------------------------------------
.proc _tp_box_overlaps_hero
    sta tp_tmp2                     ; 4  (4)  Save ep_x
    asl                             ; 2  (6)
    asl                             ; 2  (8)  A = dx1 = ep_x * 4
    cmp pickup_hx2                  ; 4  (12) dx1 >= hx2 -> miss
    bcs @miss                       ; 2/3(14)
    lda tp_tmp2                     ; 4  (18) A = ep_x
    clc                             ; 2  (20) Explicit CLC before ADC
    adc obj_w,x                     ; 4  (24) A = ep_x + w (<= 40)
    asl                             ; 2  (26)
    asl                             ; 2  (28) A = dx2 = (ep_x + w) * 4 (<= 160)
    sta tp_tmp2                     ; 4  (32)
    lda pickup_hx1                  ; 4  (36)
    cmp tp_tmp2                     ; 4  (40) hx1 >= dx2 -> miss
    bcs @miss                       ; 2/3(42)

    tya                             ; 2  (44) A = ep_y
    sta tp_tmp2                     ; 4  (48) Save ep_y
    asl                             ; 2  (50)
    asl                             ; 2  (52)
    asl                             ; 2  (54) A = dy1 = ep_y * 8
    cmp pickup_hy2                  ; 4  (58) dy1 >= hy2 -> miss
    bcs @miss                       ; 2/3(60)
    lda tp_tmp2                     ; 4  (64) A = ep_y
    clc                             ; 2  (66) Explicit CLC before ADC
    adc obj_h,x                     ; 4  (70) A = ep_y + h (<= 24)
    asl                             ; 2  (72)
    asl                             ; 2  (74)
    asl                             ; 2  (76) A = dy2 = (ep_y + h) * 8 (<= 192)
    sta tp_tmp2                     ; 4  (80)
    lda pickup_hy1                  ; 4  (84)
    cmp tp_tmp2                     ; 4  (88) hy1 >= dy2 -> miss
    bcs @miss                       ; 2/3(90)
    sec                             ; 2  (92) C = 1 (inside door interaction area)
    rts                             ; 6  (98)
@miss
    clc                             ; 2
    rts                             ; 6
.endp

; ------------------------------------------------------------------------------
; teleport_try_activate — Checks if grounded hero pressing pure UP is inside a
;                         door interaction area in cur_room_id; handles unlock &
;                         request mailbox per MECHANIKA.md §2.5.4 & §3.1.
; Preconditions:
;   Hero is in HERO_STATE_STANDING (supported) with HERO_CMD_CLIMB_UP (pure UP).
; Outputs:
;   C = 0: Hero is NOT inside any door interaction area -> caller runs ladder/vjump.
;   C = 1: Hero IS inside a door interaction area -> caller stays idle (@cmd_idle);
;          if fresh UP press (hero_prev_up != 0) and (OPEN or matching key in hero_keys):
;            sets opened_doors |= tp_id_mask[idx] (key is NOT consumed),
;            sets tp_req_idx = idx, tp_req_side = 0 (A->B) or 1 (B->A).
;          if held UP (hero_prev_up == 0) or CLOSED without key:
;            leaves tp_req_idx = TELEPORT_REQ_NONE and opened_doors unchanged.
; Clobbers: A, X, Y, pickup_hx1..pickup_hy2, tp_tmp, tp_tmp2
; ------------------------------------------------------------------------------
.proc teleport_try_activate
    .if TELEPORT_COUNT == 0
    clc                             ; 2
    rts                             ; 6  No teleports compiled -> fast exit
    .else
    lda cur_room_id                 ; 4  (4)  A = cur_room_id (kept across @room_scan)
    beq @not_in_door                ; 2/3(6)  No room loaded
    ldx #(TELEPORT_COUNT - 1)       ; 2  (8)  Fast pre-check: any door in cur_room_id?
@room_scan
    cmp tp_a_room,x                 ; 4  (12)
    beq @has_door_in_room           ; 2/3(14)
    cmp tp_b_room,x                 ; 4  (18)
    beq @has_door_in_room           ; 2/3(20)
    dex                             ; 2  (22)
    bpl @room_scan                  ; 2/3(24)
    clc                             ; 2  (26) No door in this room -> fast exit (32 cyc for 1 tp)
    rts                             ; 6  (32)

@has_door_in_room
    jsr pickup_compute_hero_box     ; 6+      Compute hero [hx1,hx2) x [hy1,hy2)
    bcc @not_in_door                ; 2/3

    lda #0                          ; 2
    sta tp_tmp                      ; 4       tp_tmp = tp_idx (0..TELEPORT_COUNT-1)
@loop
    ldx tp_tmp                      ; 4
    lda tp_a_room,x                 ; 4
    cmp cur_room_id                 ; 4
    bne @chk_b                      ; 2/3
    lda tp_a_x,x                    ; 4
    ldy tp_a_y,x                    ; 4
    pha                             ; 3       Save ep_x while loading ep_obj into X
    lda tp_a_obj,x                  ; 4
    tax                             ; 2       X = tp_a_obj
    pla                             ; 4       A = tp_a_x
    jsr _tp_box_overlaps_hero       ; 6+
    bcc @chk_b                      ; 2/3
    ldy #0                          ; 2       Side 0 = Endpoint A (warp to B)
    jmp @in_door                    ; 3

@chk_b
    ldx tp_tmp                      ; 4
    lda tp_b_room,x                 ; 4
    cmp cur_room_id                 ; 4
    bne @next                       ; 2/3
    lda tp_b_x,x                    ; 4
    ldy tp_b_y,x                    ; 4
    pha                             ; 3
    lda tp_b_obj,x                  ; 4
    tax                             ; 2       X = tp_b_obj
    pla                             ; 4       A = tp_b_x
    jsr _tp_box_overlaps_hero       ; 6+
    bcc @next                       ; 2/3
    ldy #1                          ; 2       Side 1 = Endpoint B (warp to A)
    jmp @in_door                    ; 3

@next
    inc tp_tmp                      ; 6
    lda tp_tmp                      ; 4
    cmp #TELEPORT_COUNT             ; 2
    bcc @loop                       ; 2/3
@not_in_door
    clc                             ; 2       C = 0: not in any door interaction area
    rts                             ; 6

@in_door
    ; Inside door interaction area (tp_tmp = tp_idx, Y = side 0/1).
    ; Always return C = 1 so held/rejected UP never triggers ladder climb or vertical jump.
    lda hero_prev_up                ; 4       Non-zero iff UP was released previous frame
    beq @consume_only               ; 2/3     Held UP -> do nothing
    ldx tp_tmp                      ; 4       X = tp_idx
    lda opened_doors                ; 4
    and tp_id_mask,x                ; 4       Already OPEN?
    bne @accept                     ; 2/3     Yes -> traverse immediately
    lda hero_keys                   ; 4       CLOSED -> check matching key in hero_keys
    and tp_id_mask,x                ; 4
    beq @consume_only               ; 2/3     No matching key -> reject silently (no penalty)
    ora opened_doors                ; 4       Matching key found -> mark teleport OPEN permanently
    sta opened_doors                ; 4       (hero_keys is NEVER modified / consumed)
@accept
    stx tp_req_idx                  ; 4       Request teleport traversal in game_update step 5
    sty tp_req_side                 ; 4
@consume_only
    sec                             ; 2       C = 1: inside door area (priority over ladder/vjump)
    rts                             ; 6
    .endif
.endp

; ------------------------------------------------------------------------------
; teleport_compute_dest_pos — Computes destination (zp_hero_x, zp_hero_y) for
;                             the active teleport request (tp_req_idx, tp_req_side)
; Horizontal: centered inside destination door (clamped 0..HERO_MAX_X_CC).
; Vertical:   feet flush with destination door bottom row (clamped MIN..BOTTOM).
; Outputs:
;   zp_hero_x, zp_hero_y updated
;   A = destination room ID
; Clobbers: A, X, Y, tp_tmp, tp_tmp2
; ------------------------------------------------------------------------------
.proc teleport_compute_dest_pos
    .if TELEPORT_COUNT == 0
    lda #0
    rts
    .else
    ldx tp_req_idx                  ; 4
    lda tp_req_side                 ; 4
    bne @dest_is_a                  ; 2/3     Entered via B (1) -> destination is A

    ; Entered via A (0) -> destination is Endpoint B
    lda tp_b_room,x                 ; 4
    sta tp_tmp                      ; 4       Save dest_room
    lda tp_b_x,x                    ; 4
    sta tp_tmp2                     ; 4       Save dest_x (cells)
    lda tp_b_y,x                    ; 4
    tay                             ; 2       Y = dest_y (cells)
    lda tp_b_obj,x                  ; 4
    tax                             ; 2       X = dest_obj
    jmp @calc                       ; 3

@dest_is_a
    lda tp_a_room,x                 ; 4
    sta tp_tmp                      ; 4       Save dest_room
    lda tp_a_x,x                    ; 4
    sta tp_tmp2                     ; 4       Save dest_x (cells)
    lda tp_a_y,x                    ; 4
    tay                             ; 2       Y = dest_y (cells)
    lda tp_a_obj,x                  ; 4
    tax                             ; 2       X = dest_obj

@calc
    ; X_cc = dest_x * 4 + max(0, obj_w * 2 - 4), clamped to HERO_MAX_X_CC (152)
    lda tp_tmp2                     ; 4       A = dest_x
    asl                             ; 2
    asl                             ; 2       A = dest_x * 4
    sta tp_tmp2                     ; 4
    lda obj_w,x                     ; 4       A = obj_w (1..40)
    cmp #2                          ; 2
    bcc @x_ready                    ; 2/3     Width 1 cell -> align with left edge
    asl                             ; 2       A = obj_w * 2
    sec                             ; 2       Explicit SEC before SBC
    sbc #4                          ; 2       A = (obj_w * 4 - 8) / 2
    clc                             ; 2       Explicit CLC before ADC
    adc tp_tmp2                     ; 4       A = centered X in cc
    bcs @x_clamp                    ; 2/3     Guard 8-bit overflow
    cmp #(HERO_MAX_X_CC + 1)        ; 2
    bcc @x_store                    ; 2/3
@x_clamp
    lda #HERO_MAX_X_CC              ; 2
    jmp @x_store                    ; 3
@x_ready
    lda tp_tmp2                     ; 4
    cmp #(HERO_MAX_X_CC + 1)        ; 2
    bcc @x_store                    ; 2/3
    lda #HERO_MAX_X_CC              ; 2
@x_store
    sta zp_hero_x                   ; 3

    ; Y_pmg = (dest_y + obj_h) * 8 + HERO_TOP_TO_PF_BOTTOM, clamped [MIN..BOTTOM]
    tya                             ; 2       A = dest_y
    clc                             ; 2       Explicit CLC before ADC
    adc obj_h,x                     ; 4       A = dest_y + obj_h (1..24)
    asl                             ; 2
    asl                             ; 2
    asl                             ; 2       A = bottom_pf (8..192)
    clc                             ; 2       Explicit CLC before ADC
    adc #HERO_TOP_TO_PF_BOTTOM      ; 2       A = top_pmg (21..205)
    cmp #HERO_MIN_PMG_Y             ; 2
    bcs @y_min_ok                   ; 2/3
    lda #HERO_MIN_PMG_Y             ; 2
@y_min_ok
    cmp #(HERO_BOTTOM_EDGE_PMG_Y + 1) ; 2
    bcc @y_store                    ; 2/3
    lda #HERO_BOTTOM_EDGE_PMG_Y     ; 2
@y_store
    sta zp_hero_y                   ; 3

    lda tp_tmp                      ; 4       Return destination room ID in A
    rts                             ; 6
    .endif
.endp

; ------------------------------------------------------------------------------
; teleport_refresh_room_doors — Immediately redraws any door endpoint(s) in
;                               cur_room_id whose teleport ID matches A (mask)
;                               via flicker-free room_redraw_rect so collecting
;                               a key in the same room as its door updates the
;                               door's alternative graphic on the same frame.
; Inputs:
;   A = key bitmask ($01/$02/$04/$08), cur_room_id = active room
; Preserves: pickup_hx1..pickup_tmp
; Clobbers: A, X, Y, tp_tmp, tp_tmp2, zp_room_* ($B0..$CE), rect_*
; ------------------------------------------------------------------------------
.proc teleport_refresh_room_doors
    .if TELEPORT_COUNT == 0
    rts
    .else
    sta tp_tmp2                     ; 4       Save key bitmask
    lda cur_room_id                 ; 4
    beq @done                       ; 2/3     No room loaded
    lda #0                          ; 2
    sta tp_tmp                      ; 4       tp_tmp = tp_idx (0..TELEPORT_COUNT-1)
@loop
    ldx tp_tmp                      ; 4
    lda tp_id_mask,x                ; 4
    and tp_tmp2                     ; 4       Matches collected key?
    beq @next                       ; 2/3

    lda tp_a_room,x                 ; 4
    cmp cur_room_id                 ; 4
    bne @chk_b                      ; 2/3
    lda tp_a_x,x                    ; 4
    sta rect_x                      ; 4
    lda tp_a_y,x                    ; 4
    sta rect_y                      ; 4
    lda tp_a_obj,x                  ; 4
    tay                             ; 2
    lda obj_w,y                     ; 4
    sta rect_w                      ; 4
    lda obj_h,y                     ; 4
    sta rect_h                      ; 4
    ldx cur_room_id                 ; 4
    jsr room_redraw_rect            ; 6+      Flicker-free redraw with alternative graphic

@chk_b
    ldx tp_tmp                      ; 4
    lda tp_b_room,x                 ; 4
    cmp cur_room_id                 ; 4
    bne @next                       ; 2/3
    lda tp_b_x,x                    ; 4
    sta rect_x                      ; 4
    lda tp_b_y,x                    ; 4
    sta rect_y                      ; 4
    lda tp_b_obj,x                  ; 4
    tay                             ; 2
    lda obj_w,y                     ; 4
    sta rect_w                      ; 4
    lda obj_h,y                     ; 4
    sta rect_h                      ; 4
    ldx cur_room_id                 ; 4
    jsr room_redraw_rect            ; 6+      Flicker-free redraw with alternative graphic

@next
    inc tp_tmp                      ; 6
    lda tp_tmp                      ; 4
    cmp #TELEPORT_COUNT             ; 2
    bcc @loop                       ; 2/3
@done
    rts                             ; 6
    .endif
.endp
