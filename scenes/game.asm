; ==============================================================================
; SCENES/GAME.ASM — Main Gameplay State (STATE_GAME) & Room Switching
; ==============================================================================

; ------------------------------------------------------------------------------
; game_begin_display_blank — Disables DLI, playfield DMA, and VBI animations
; ------------------------------------------------------------------------------
.proc game_begin_display_blank
    lda #$40                    ; Keep VBI enabled, disable DLI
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
    rts
.endp

; ------------------------------------------------------------------------------
; game_commit_display — Atomically installs room Display List/DLI/VBI & enables DMA
; ------------------------------------------------------------------------------
.proc game_commit_display
    lda #$00
    sta NMIEN

    lda #<room_dlist
    sta SDLSTL
    sta DLISTL
    lda #>room_dlist
    sta SDLSTH
    sta DLISTH

    lda #<room_dli_handler
    sta VDSLST
    lda #>room_dli_handler
    sta VDSLST+1

    lda #<game_vbi_deferred
    sta VVBLKD
    lda #>game_vbi_deferred
    sta VVBLKD+1

    lda #GAME_DMACTL
    sta SDMCTL
    sta DMACTL

    sta NMIRES
    lda #$C0                    ; VBI + DLI always enabled (DLI #0 = status bar -> row 0)
    sta NMIEN
    rts
.endp

; ------------------------------------------------------------------------------
; game_leave — Cleanly exits STATE_GAME and requests transition to target state
; Input:
;   A = target state ID (e.g. STATE_GAME_OVER_FAILURE / STATE_GAME_OVER_SUCCESS)
; ------------------------------------------------------------------------------
.proc game_leave
    sta zp_next_state
    jsr sfx_stop
    .ifdef ENEMY_RAM_START
    jsr enemies_disable
    .endif
    .ifdef BULLET_RAM_START
    jsr bullets_reset_full
    .endif
    jsr hero_pmg_disable
    lda #$00
    sta zp_anim_active
    sta zp_anim_pending
    sta zp_en_vbi_active
    sta zp_en_vbi_dirty
    sta NMIEN
    lda #<XITVBV
    sta VVBLKD
    lda #>XITVBV
    sta VVBLKD+1
    sta NMIRES
    lda #$40
    sta NMIEN
    rts
.endp

.proc game_enter
    ; 1. Disable DLI, display DMA, and VBI animations while building room display
    jsr game_begin_display_blank

    ; 2. Silence / disable PMG inherited from Title Screen & reset run state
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
    jsr pickups_reset           ; Clear persistent collected-pickables bitmap, hero_keys, opened_doors & hazard timers
    .ifdef TELEPORT_RAM_START
    jsr teleports_reset         ; Clear pending door teleport mailbox
    .endif
    .ifdef BULLET_RAM_START
    jsr bullets_reset_full      ; Clear bullet slots, HPOSM0/1, SIZEM & all M0/M1 PMG bits
    .endif
    .ifdef ENEMY_RAM_START
    jsr enemies_reset_rng       ; Install default POKEY RANDOM handler into en_rng_vec
    jsr enemies_reset_dead      ; Clear persistent killed-enemies bitmap (new game)
    .endif

    ; 3. Render START_ROOM into SCREEN_VRAM ($3000), build Display List,
    ;    init animations, init enemies, place Hero at (START_X, START_Y), and init status bar
    ldx #START_ROOM
    jsr room_draw
    ldx #START_ROOM
    jsr room_setup_display
    ldx #START_ROOM
    jsr room_anim_init
    .ifdef ENEMY_RAM_START
    ldx #START_ROOM
    jsr enemies_init
    .endif
    ldx #START_X
    ldy #START_Y
    jsr hero_init
    jsr status_init
    jsr sfx_init                ; Reset AUDCTL=0, SKCTL=$03, silence CH1..4, sfx_*_idx=0

    ; 4. Clear stale GTIA collision latches, stale FIRE edge, and arm console-key
    ;    edge detection + post-switch hazard grace
    lda #0
    sta HITCLR
    sta zp_fire_pressed
    sta game_consol_prev
    lda #1
    sta hazard_grace

    ; 5. Hold the blank until the next VBLANK so DMA restarts at the frame top
    ;    (no partial/misaligned frame), then atomically install the display
    jsr wait_frame
    jmp game_commit_display
.endp

; ------------------------------------------------------------------------------
; game_try_room_transition — Probes target room geometry cleanly without touching
;                            SCREEN_VRAM; commits room switch & hero placement if valid,
;                            or restores current room maps silently if refused.
; Input:
;   zp_room_change_req = ROOM_EDGE_LEFT/RIGHT/UP/DOWN (1..4)
; ------------------------------------------------------------------------------
.proc game_try_room_transition
    lda zp_room_change_req
    bne @check_cur_room
    rts
@check_cur_room
    ldx cur_room_id
    beq @refuse_no_restore

    ; Resolve target_room from room_left/right/up/down[cur_room_id]
    cmp #ROOM_EDGE_RIGHT
    bcc @dir_left
    beq @dir_right
    cmp #ROOM_EDGE_DOWN
    bcc @dir_up
    lda room_down,x
    jmp @have_target
@dir_left
    lda room_left,x
    jmp @have_target
@dir_right
    lda room_right,x
    jmp @have_target
@dir_up
    lda room_up,x

@have_target
    beq @refuse_no_restore
    sta zp_room_edge_hit        ; Preserve target_room ID in $FF (safe from room/hero scratch)

    ; Probe target room block & ladder maps non-destructively (0 VRAM/DMA writes)
    tax
    jsr room_build_maps

    ; Check target hero body box (cand_x, cand_y) against target room's block map
    lda zp_room_change_req
    cmp #ROOM_EDGE_RIGHT
    bcc @cand_left
    beq @cand_right
    cmp #ROOM_EDGE_DOWN
    bcc @cand_up

    ; DOWN transition: keep zp_hero_x, cand_y = HERO_MIN_PMG_Y
    ldx zp_hero_x
    lda #HERO_MIN_PMG_Y
    jsr hero_blocked_at
    bcs @refuse_restore
    jsr hero_footprint_cols     ; A = col_left, X = col_right (cand_x == zp_hero_x)
    ldy #0                      ; Top row in room_down must contain ladder
    jsr row_range_ladder
    bcc @refuse_restore
    jmp @accept

@cand_left
    ; LEFT transition: cand_x = HERO_MAX_X_CC, keep zp_hero_y
    ldx #HERO_MAX_X_CC
    lda zp_hero_y
    jsr hero_blocked_at
    bcs @refuse_restore
    jmp @accept

@cand_right
    ; RIGHT transition: cand_x = 0, keep zp_hero_y
    ldx #0
    lda zp_hero_y
    jsr hero_blocked_at
    bcs @refuse_restore
    jmp @accept

@cand_up
    ; UP transition: keep zp_hero_x, cand_y = HERO_BOTTOM_EDGE_PMG_Y
    ldx zp_hero_x
    lda #HERO_BOTTOM_EDGE_PMG_Y
    jsr hero_blocked_at
    bcs @refuse_restore
    jsr hero_footprint_cols
    ldy #(ROOM_HEIGHT - 1)      ; Bottom row in room_up must contain ladder
    jsr row_range_ladder
    bcs @accept

@refuse_restore
    ldx cur_room_id
    jsr room_build_maps
@refuse_no_restore
    lda zp_room_change_req
    pha                         ; Save direction to handle horizontal walk stop
    lda #ROOM_EDGE_NONE
    sta zp_room_change_req
    sta zp_room_edge_hit
    pla
    cmp #(ROOM_EDGE_RIGHT + 1)
    bcs @done
    lda zp_hero_state
    cmp #HERO_STATE_STANDING
    bne @done
    jsr hero_stop_at_edge
@done
    rts

@accept
    ; Blank display during VRAM/DLIST/anim rebuild, then update hero BEFORE unblanking
    jsr game_begin_display_blank
    ldx zp_room_edge_hit
    jsr room_draw
    ldx zp_room_edge_hit
    jsr room_setup_display
    ldx zp_room_edge_hit
    jsr room_anim_init
    .ifdef ENEMY_RAM_START
    ldx zp_room_edge_hit
    jsr enemies_init
    .endif
    .ifdef BULLET_RAM_START
    jsr bullets_reset           ; Clear in-flight bullets on room transition
    .endif

    lda zp_room_change_req
    cmp #ROOM_EDGE_RIGHT
    bcc @apply_left
    beq @apply_right
    cmp #ROOM_EDGE_DOWN
    bcc @apply_up
    lda #HERO_MIN_PMG_Y
    sta zp_hero_y
    jmp @post_move
@apply_left
    lda #HERO_MAX_X_CC
    sta zp_hero_x
    jmp @post_move
@apply_right
    lda #0
    sta zp_hero_x
    jmp @post_move
@apply_up
    lda #HERO_BOTTOM_EDGE_PMG_Y
    sta zp_hero_y

@post_move
    ; Apply support checks in new room for horizontal transitions
    lda zp_room_change_req
    cmp #(ROOM_EDGE_RIGHT + 1)
    bcs @commit_draw
    lda zp_hero_state
    cmp #HERO_STATE_STANDING
    beq @chk_stand_sup
    cmp #HERO_STATE_FALLING
    bne @commit_draw
    jsr hero_check_support
    bcc @commit_draw
    jsr hero_enter_standing
    jmp @commit_draw
@chk_stand_sup
    jsr hero_check_support
    bcs @commit_draw
    jsr hero_enter_falling

@commit_draw
    lda #1
    sta zp_hero_dirty
    jsr hero_pmg_draw
    lda #0
    sta hazard_timer            ; Clear hazard cadence & stale GTIA collision latches on room entry
    sta hazard_enemy_timer      ; Clear enemy-contact cadence on room entry
    sta HITCLR
    lda #1
    sta hazard_grace            ; Next game_update flushes partial-frame phantom latches once (game_update step 0)
    jsr wait_frame              ; Hold blank until VBLANK top: commit never yields a partial/misaligned frame
    jsr game_commit_display

    lda #ROOM_EDGE_NONE
    sta zp_room_change_req
    sta zp_room_edge_hit
    rts
.endp

; ------------------------------------------------------------------------------
; game_exec_teleport — Executes pending door teleport (tp_req_idx, tp_req_side)
; Loads destination room (drawing open door variants via opened_doors), places
; hero at destination endpoint in neutral STANDING state, preserves hero_keys,
; opened_doors, pickup_collected_bits, and hero_prev_up (so holding UP never
; triggers an immediate second teleport).
; ------------------------------------------------------------------------------
    .ifdef TELEPORT_RAM_START
.proc game_exec_teleport
    jsr teleport_compute_dest_pos ; Sets zp_hero_x/y for dest endpoint; returns A = dest_room
    beq @abort
    sta zp_room_edge_hit        ; Preserve dest_room across room_draw / setup / anim / enemies

    jsr game_begin_display_blank
    ldx zp_room_edge_hit
    jsr room_draw               ; Renders destination room with opened_doors applied
    ldx zp_room_edge_hit
    jsr room_setup_display
    ldx zp_room_edge_hit
    jsr room_anim_init
    .ifdef ENEMY_RAM_START
    ldx zp_room_edge_hit
    jsr enemies_init
    .endif
    .ifdef BULLET_RAM_START
    jsr bullets_reset           ; Clear in-flight bullets on teleport
    .endif

    ; Place hero in neutral standing state (no velocity/jump/fall/walk carryover)
    ; Note: hero_prev_up is deliberately preserved so holding UP cannot re-trigger.
    lda #0
    sta zp_hero_jump_idx
    sta zp_hero_fell_out
    jsr hero_check_support
    bcc @arrive_fall
    jsr hero_enter_standing
    jmp @arrive_draw
@arrive_fall
    jsr hero_enter_falling
@arrive_draw
    jsr status_draw_keys        ; Keep central key HUD synchronized across room/layer switches
    lda #1
    sta zp_hero_dirty
    jsr hero_pmg_draw

    lda #0
    sta hazard_timer
    sta hazard_enemy_timer
    sta HITCLR
    lda #1
    sta hazard_grace
    jsr wait_frame
    jsr game_commit_display

@abort
    lda #TELEPORT_REQ_NONE
    sta tp_req_idx
    lda #ROOM_EDGE_NONE
    sta zp_room_change_req
    sta zp_room_edge_hit
    rts
.endp
    .endif

; ------------------------------------------------------------------------------
; game_check_end_reached — Tests whether the hero overlaps the configured end
;                          cell (END_ROOM, END_X, END_Y).
; Outputs:
;   C = 1 if END_ROOM != 0, cur_room_id == END_ROOM, and hero's playfield box
;         [hx1, hx2) x [hy1, hy2) strictly overlaps [END_X*4, END_X*4+4) x
;         [END_Y*8, END_Y*8+8);
;   C = 0 otherwise.
; Clobbers: A, pickup_hx1..pickup_hy2
; ------------------------------------------------------------------------------
    .ifndef END_ROOM
END_ROOM                = 0
    .endif
    .ifndef END_X
END_X                   = 0
    .endif
    .ifndef END_Y
END_Y                   = 0
    .endif

.proc game_check_end_reached
    lda #END_ROOM               ; 2  (2)  0 = end position disabled
    beq @not_reached            ; 2/3(4/5)
    cmp cur_room_id             ; 4  (8)  In the end room?
    bne @not_reached            ; 2/3(10/11)
    jsr pickup_compute_hero_box ; 6+      Compute hero PF box [hx1,hx2) x [hy1,hy2)
    bcc @not_reached            ; 2/3     Hero outside playfield
    lda pickup_hx1              ; 4       hx1 >= END_X*4 + 4 -> miss
    cmp #(END_X * 4 + 4)        ; 2
    bcs @not_reached            ; 2/3
    lda #(END_X * 4)            ; 2       END_X*4 >= hx2 -> miss
    cmp pickup_hx2              ; 4
    bcs @not_reached            ; 2/3
    lda pickup_hy1              ; 4       hy1 >= END_Y*8 + 8 -> miss
    cmp #(END_Y * 8 + 8)        ; 2
    bcs @not_reached            ; 2/3
    lda #(END_Y * 8)            ; 2       END_Y*8 >= hy2 -> miss
    cmp pickup_hy2              ; 4
    bcs @not_reached            ; 2/3
    sec                         ; 2       C = 1 (end position reached!)
    rts                         ; 6
@not_reached
    clc                         ; 2       C = 0
    rts                         ; 6
.endp

.proc game_update
    ; Keep top-of-frame DLI index synchronized every VBLANK
    lda #0
    sta zp_dli_idx

    ; 0. Post-switch hazard grace: game_enter and accepted room transitions set
    ;    hazard_grace because their commit re-enables DMA mid-frame and ANTIC
    ;    then replays the Display List from its top for the rest of that frame.
    ;    During that partial frame the room renders several rows BELOW its true
    ;    position and sweeps through the already-redrawn hero sprite, latching
    ;    phantom P0PF/P1PF COLPF3 collisions that were never genuine on-screen
    ;    contact. Consume the grace exactly once: flush all latches so the
    ;    hazard check below decides from the first FULL, aligned frame.
    lda hazard_grace
    beq @no_grace
    lda #0
    sta hazard_grace
    sta HITCLR                 ; Discard partial-frame phantom collision latches
@no_grace

    ; 1. Movement: hero physics, animation, PMG draw, bottom-edge & room-edge check
    jsr hero_update
    lda zp_hero_fell_out
    bne @failure

    ; 2. Pickup test: collect touched pickables, update ammo/energy, repair rect in place
    jsr pickups_update
    lda pickup_took_flag
    beq @check_hazard
    lda #1
    sta sfx_pickup_idx          ; Start pickup SFX from step 0 (restarts if already playing)

@check_hazard
    ; 3. Unified GTIA collision check (top of VBLANK, after full frame incl. DLI bands):
    ;    reads M0PL/M1PL (bullets vs P2/P3), P0PF/P1PF (COLPF3), and P0PL/P1PL (hero vs P2/P3),
    ;    then issues HITCLR once.
    jsr hazard_update

    ; 3a. Hero bullets: resolve M0PL/M1PL hits against alive enemies (still at rendered pos),
    ;     check screen-edge & wall stops, advance leading edge / stage / SIZEM / HPOSM.
    .ifdef BULLET_RAM_START
    jsr bullets_update
    .endif

    ; 3b. Enemies: movement strategies, speed accumulator, pause, anim & DLI HPOS update
    ;     (alive enemies only; PMG RAM writes deferred to game_vbi_deferred -> enemies_vbi_blit)
    .ifdef ENEMY_RAM_START
    jsr enemies_update
    .endif

@run_sfx
    ; 3c. Sound effects: advance active shot (CH4), pickup (CH3), step (CH2) & jump (CH1) SFX
    jsr sfx_update

@check_energy
    ; 4. Hero hurt blink & energy check:
    ;    Run hero_hurt_update before energy==0 exit so it executes exactly once
    ;    per frame on both normal and pickup frames (starting on the damage frame).
    jsr hero_hurt_update
    lda hero_energy
    beq @failure

    ; 4a. Victory check: reaching configured end position (END_ROOM, END_X, END_Y)
    ;     ends the game with STATE_GAME_OVER_SUCCESS (only if hero is still alive).
    jsr game_check_end_reached
    bcs @victory

    ; 5. Teleport / Room transition:
    ;    Pending door teleport takes priority over ordinary room-edge transitions.
    .ifdef TELEPORT_RAM_START
    lda tp_req_idx
    bmi @chk_room_edge
    jsr game_exec_teleport
    jmp @no_room_change
@chk_room_edge
    .endif
    lda zp_room_change_req
    beq @no_room_change
    jsr game_try_room_transition
@no_room_change

    ; Console key exit (active-low CONSOL bits 0=START, 1=SELECT; edge-detected via
    ; game_consol_prev so keys held through title/intro hand-off cannot exit on entry):
    ;   - START  -> STATE_GAME_OVER_SUCCESS
    ;   - SELECT -> STATE_GAME_OVER_FAILURE
    lda CONSOL
    and #(CONSOL_START | CONSOL_SELECT)
    tax                         ; X = current bits (0=pressed, 1=released)
    eor #$FF
    and game_consol_prev        ; A = freshly pressed bits (was 1, now 0)
    stx game_consol_prev
    lsr                         ; Bit 0 (START) -> Carry
    bcs @victory
    lsr                         ; Bit 1 (SELECT) -> Carry
    bcs @failure
    bcc @stay                   ; Unconditional (no console exit requested)

@failure
    lda #STATE_GAME_OVER_FAILURE
    jmp game_leave
@victory
    lda #STATE_GAME_OVER_SUCCESS
    jmp game_leave
@stay
    rts
.endp

