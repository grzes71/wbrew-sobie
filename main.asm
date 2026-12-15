; ==============================================================================
; MAIN.ASM — Funky Koval - Wbrew Sobie (Atari 800XL / 65XE)
; Entry point, Frame Scheduler, and Game State Machine
; ==============================================================================

    icl 'hardware.asm'
    icl 'colors.asm'
    icl 'zeropage.asm'
    icl 'gen/rooms_defs.asm'
    icl 'gen/hero_defs.asm'

; --- Game State Machine Constants ---
STATE_TITLE_SCREEN      = 0
STATE_INTRO             = 1
STATE_GAME              = 2
STATE_GAME_OVER_FAILURE = 3
STATE_GAME_OVER_SUCCESS = 4
STATE_GAME_OVER         = STATE_GAME_OVER_FAILURE
STATE_COUNT             = 5
STATE_NONE              = $FF

; --- Memory Map Constants ---
SCREEN_VRAM             = $1000     ; 40x24 screen buffer (960 bytes: $1000..$13BF)

; --- Gameplay Status Bar VRAM & Runtime Variables ($13C0..$13FF, 64 B free below $1400) ---
STATUS_LINE_VRAM        = $13C0     ; 40-byte ANTIC Mode 2 status line ($13C0..$13E7)
hero_energy             = $13E8     ; 1 B: Hero energy (0..100)
hero_ammo               = $13E9     ; 2 B: Hero ammo (binary 0..999, little-endian)
hero_ammo_lo            = hero_ammo ; 1 B: Hero ammo low byte
hero_ammo_hi            = hero_ammo + 1 ; 1 B: Hero ammo high byte
status_tmp              = $13EB     ; 1 B: Status bar scratch (avoids full ZP $80..$FF)
status_tmp2             = $13EC     ; 1 B: Status bar scratch
hazard_timer            = $13ED     ; 1 B: Continuous COLPF3 collision frame counter
room_cur_pick_idx       = $13EE     ; 1 B: Global pickable cursor during room_draw/room_build_maps
pickup_hx1              = $13EF     ; 1 B: Hero box left cc scratch
pickup_hx2              = $13F0     ; 1 B: Hero box right cc (exclusive) scratch
pickup_hy1              = $13F1     ; 1 B: Hero box top PF scanline scratch
pickup_hy2              = $13F2     ; 1 B: Hero box bottom PF scanline (exclusive) scratch
pickup_end_idx          = $13F3     ; 1 B: Room pickables loop exclusive end index
pickup_took_flag        = $13F4     ; 1 B: Non-zero when >= 1 pickable collected this frame
pickup_tmp              = $13F5     ; 1 B: Pickups scratch byte
hazard_grace            = $13F6     ; 1 B: Post-switch hazard grace (1 = next game_update flushes HITCLR once)
hero_prev_up            = $13F7     ; 1 B: Previous frame UP bit (JOY_MASK_UP=1 released, 0 pressed)
game_consol_prev        = $13F8     ; 1 B: Previous frame CONSOL START/SELECT bits (1=released, 0=pressed)
sfx_shot_idx            = $13F9     ; 1 B: Shot SFX envelope step (0=idle, 1..SFX_SHOT_LEN=active)
sfx_pickup_idx          = $13FA     ; 1 B: Pickup SFX envelope step (0=idle, 1..SFX_PICKUP_LEN=active)
sfx_step_idx            = $13FB     ; 1 B: Footstep SFX envelope step (0=idle, 1..SFX_STEP_LEN=active)
sfx_jump_idx            = $13FC     ; 1 B: Jump SFX envelope step (0=idle, 1..SFX_JUMP_LEN=active)
hero_hurt_timer         = $13FD     ; 1 B: Hurt red-blink tail countdown (0=idle, 1..HERO_HURT_TAIL_FRAMES)
hero_hurt_phase         = $13FE     ; 1 B: Hurt red-blink phase (0=idle/wrap, 1..BLINK=red, BLINK+1..2*BLINK=normal)
hazard_enemy_timer      = $13FF     ; 1 B: Continuous hero-enemy (P0/P1 vs P2/P3) collision frame counter
STATUS_RAM_END          = $1400
    .if STATUS_RAM_END > $1400
        .error "Status/pickup RAM overflows into title_dlist ($1400)!"
    .endif

; --- Dynamic Room Display Buffers & Persistent Pickables Bitmap ($1440..$14DF) ---
ROOM_DLIST_LEN          = 36        ; 3 blanks + ANTIC 2 LMS/DLI + BLANK1 + 24x ANTIC 4 (LMS) + JVB
room_dlist              = $1440     ; Dynamic room Display List (36 bytes: $1440..$1463)
hero_jump_cooldown      = $1464     ; 1 B: Grounded/ladder jump cooldown (0=ready, 1..HERO_JUMP_COOLDOWN_FRAMES)
hero_fall_start_y       = $1465     ; 1 B: PMG Y recorded on first frame of fall (preserved across room edges)
hero_keys               = $1466     ; 1 B: Global collected keys bitmask (bit 0..3 = key IDs 1..4)
opened_doors            = $1467     ; 1 B: Global opened teleport bitmask (bit 0..3 = teleport IDs 1..4)
cur_row_style           = $1468     ; Active room per-row style cache (24 bytes: $1468..$147F)
room_dli_style          = $1480     ; Target style ID per DLI transition (24 bytes: $1480..$1497)
room_dli_count          = $1498     ; Active DLI count for current room (1..24; #0 = status->row 0)
cur_room_id             = $1499     ; Currently active room ID (1..ROOM_MAX_ID)
    .if PICKUP_BITMAP_BYTES > 0
PICKUP_BITMAP_CAP       = PICKUP_BITMAP_BYTES
    .else
PICKUP_BITMAP_CAP       = 1
    .endif
pickup_collected_bits   = $149A     ; Persistent collected pickables bitmap (cleared in game_enter only)
    .if (room_dlist + ROOM_DLIST_LEN) > hero_jump_cooldown
        .error "room_dlist overflows into hero_jump_cooldown!"
    .endif
    .if (hero_jump_cooldown + 1) > hero_fall_start_y
        .error "hero_jump_cooldown overflows into hero_fall_start_y!"
    .endif
    .if (hero_fall_start_y + 1) > hero_keys
        .error "hero_fall_start_y overflows into hero_keys!"
    .endif
    .if (hero_keys + 1) > opened_doors
        .error "hero_keys overflows into opened_doors!"
    .endif
    .if (opened_doors + 1) > cur_row_style
        .error "opened_doors overflows into cur_row_style!"
    .endif
    .if (cur_row_style + ROOM_HEIGHT) > room_dli_style
        .error "cur_row_style overflows into room_dli_style!"
    .endif
    .if (room_dli_style + ROOM_HEIGHT) > room_dli_count
        .error "room_dli_style overflows into room_dli_count!"
    .endif
    .if (pickup_collected_bits + PICKUP_BITMAP_CAP) > $14E0
        .error "pickup_collected_bits overflows into anim_room_count ($14E0)!"
    .endif

; --- Room Animation Runtime State ($14E0+, below PMG_BASE=$1800) ---
    .if MAX_ROOM_ANIMS > 0
ANIM_STATE_CAP          = MAX_ROOM_ANIMS
    .else
ANIM_STATE_CAP          = 1
    .endif
    .if MAX_ROOM_FORM1_SLOTS > 0
ANIM_SLOT_CAP           = MAX_ROOM_FORM1_SLOTS
    .else
ANIM_SLOT_CAP           = 1
    .endif

anim_room_count         = $14E0                             ; 1 B: active animated objs
anim_st_id              = anim_room_count + 1               ; ANIM_STATE_CAP B
anim_st_cnt             = anim_st_id + ANIM_STATE_CAP       ; ANIM_STATE_CAP B
anim_st_frame           = anim_st_cnt + ANIM_STATE_CAP      ; ANIM_STATE_CAP B
anim_st_vis             = anim_st_frame + ANIM_STATE_CAP    ; ANIM_STATE_CAP B (Form 2 applied frame)
anim_st_pend            = anim_st_vis + ANIM_STATE_CAP      ; ANIM_STATE_CAP B
anim_st_pos             = anim_st_pend + ANIM_STATE_CAP     ; ANIM_STATE_CAP B (slot / delta pair cursor)
anim_st_sbase           = anim_st_pos + ANIM_STATE_CAP      ; ANIM_STATE_CAP B (Form 1 offset in slot_cur)
anim_st_rep             = anim_st_sbase + ANIM_STATE_CAP    ; ANIM_STATE_CAP B (group pass counter)
    .if ANIM_F2_GRP_COUNT > 0
anim_st_vrep            = anim_st_rep + ANIM_STATE_CAP      ; ANIM_STATE_CAP B (Form 2 visible pass counter)
anim_slot_cur           = anim_st_vrep + ANIM_STATE_CAP     ; ANIM_SLOT_CAP B (Form 1 last pat_idx)
    .else
anim_slot_cur           = anim_st_rep + ANIM_STATE_CAP      ; ANIM_SLOT_CAP B (Form 1 last pat_idx)
    .endif
    .ifdef ANIM_COUNT_COPIES
anim_copy_count         = anim_slot_cur + ANIM_SLOT_CAP     ; 1 B: per-tick copy telemetry
ANIM_RAM_END            = anim_copy_count + 1
    .else
ANIM_RAM_END            = anim_slot_cur + ANIM_SLOT_CAP
    .endif

; --- Local Rectangle Repair Scratch & Buffer (ANIM_RAM_END+, below room_block_map=$1700) ---
    .if MAX_OBJ_CELLS > 0
RECT_REPAIR_BUF_CAP     = MAX_OBJ_CELLS
    .else
RECT_REPAIR_BUF_CAP     = 1
    .endif
    .if RECT_REPAIR_BUF_CAP > 255
        .error "RECT_REPAIR_BUF_CAP exceeds 255 bytes!"
    .endif
rect_x                  = ANIM_RAM_END + 0  ; 1 B: clip window left col (0..39)
rect_y                  = ANIM_RAM_END + 1  ; 1 B: clip window top row (0..23)
rect_w                  = ANIM_RAM_END + 2  ; 1 B: clip window width in cells (1..40)
rect_h                  = ANIM_RAM_END + 3  ; 1 B: clip window height in cells (1..24)
rect_x2                 = ANIM_RAM_END + 4  ; 1 B: clip window exclusive right col (1..40)
rect_y2                 = ANIM_RAM_END + 5  ; 1 B: clip window exclusive bottom row (1..24)
rect_mode               = ANIM_RAM_END + 6  ; 1 B: $00=full room_draw, $80=clipped rect_repair_buf
rect_col_lo             = ANIM_RAM_END + 7  ; 1 B: clipped object-local start col (0..obj_w-1)
rect_col_hi             = ANIM_RAM_END + 8  ; 1 B: clipped object-local end col (0..obj_w-1)
rect_buf_row            = ANIM_RAM_END + 9  ; 1 B: current row offset inside rect_repair_buf
rect_repair_buf         = ANIM_RAM_END + 10 ; RECT_REPAIR_BUF_CAP B: composed cell values
RECT_REPAIR_RAM_END     = rect_repair_buf + RECT_REPAIR_BUF_CAP

; --- Enemy DLI Tables & Per-Room Runtime State SoA (RECT_REPAIR_RAM_END+, below room_block_map=$1700) ---
    .if MAX_ROOM_ENEMY_AREAS > 0
ENEMY_AREA_CAP          = MAX_ROOM_ENEMY_AREAS
    .else
ENEMY_AREA_CAP          = 1
    .endif
    .if MAX_ROOM_ENEMIES > 0
ENEMY_STATE_CAP         = MAX_ROOM_ENEMIES
    .else
ENEMY_STATE_CAP         = 1
    .endif
    .if ENEMY_DEAD_BITMAP_BYTES > 0
ENEMY_DEAD_BITMAP_CAP   = ENEMY_DEAD_BITMAP_BYTES
    .else
ENEMY_DEAD_BITMAP_CAP   = 1
    .endif

ENEMY_RAM_START         = RECT_REPAIR_RAM_END
room_dli_flags          = ENEMY_RAM_START                         ; 24 B: DLI_MODE_* per DLI transition
room_dli_en_area        = room_dli_flags + ROOM_HEIGHT            ; 24 B: local enemy area index (0..N-1) or $FF
cur_row_en_area         = room_dli_en_area + ROOM_HEIGHT          ; 24 B: per-row local enemy area index or $FF
en_area_hpos2           = cur_row_en_area + ROOM_HEIGHT           ; ENEMY_AREA_CAP B: live HPOSP2 per area
en_area_hpos3           = en_area_hpos2 + ENEMY_AREA_CAP          ; ENEMY_AREA_CAP B: live HPOSP3 per area
en_area_col2            = en_area_hpos3 + ENEMY_AREA_CAP          ; ENEMY_AREA_CAP B: COLPM2 per area
en_area_col3            = en_area_col2 + ENEMY_AREA_CAP           ; ENEMY_AREA_CAP B: COLPM3 per area
en_room_count           = en_area_col3 + ENEMY_AREA_CAP           ; 1 B: active enemies in current room
en_area_count           = en_room_count + 1                       ; 1 B: active enemy areas in current room
en_rng_vec              = en_area_count + 1                       ; 2 B: injectable RNG routine address (default en_rng_pokey)
en_valid_dirs           = en_rng_vec + 2                          ; 4 B: scratch list of valid directions for random strategy
en_gidx                 = en_valid_dirs + 4                       ; ENEMY_STATE_CAP B: global enemy index
en_sprite               = en_gidx + ENEMY_STATE_CAP               ; ENEMY_STATE_CAP B: sprite ID
en_larea                = en_sprite + ENEMY_STATE_CAP             ; ENEMY_STATE_CAP B: local area index
en_slot                 = en_larea + ENEMY_STATE_CAP              ; ENEMY_STATE_CAP B: 0=P2, 1=P3, 2=P2+P3 (4c)
en_x                    = en_slot + ENEMY_STATE_CAP               ; ENEMY_STATE_CAP B: current X (0..152 cc)
en_y                    = en_x + ENEMY_STATE_CAP                  ; ENEMY_STATE_CAP B: current Y above band bottom (scanlines)
en_sub                  = en_y + ENEMY_STATE_CAP                  ; ENEMY_STATE_CAP B: 8.8 fixed-point fractional accumulator
en_band_top             = en_sub + ENEMY_STATE_CAP                ; ENEMY_STATE_CAP B: band top in PF scanlines
en_clip_top             = en_band_top + ENEMY_STATE_CAP           ; ENEMY_STATE_CAP B: visible top in PF scanlines (band_top or +1 guard)
en_band_bot             = en_clip_top + ENEMY_STATE_CAP           ; ENEMY_STATE_CAP B: band bottom exclusive in PF scanlines
en_max_y                = en_band_bot + ENEMY_STATE_CAP           ; ENEMY_STATE_CAP B: max(0, band_h - sprite_h)
en_dir                  = en_max_y + ENEMY_STATE_CAP              ; ENEMY_STATE_CAP B: current direction (ENEMY_DIR_*)
en_phase                = en_dir + ENEMY_STATE_CAP                ; ENEMY_STATE_CAP B: alternating phase toggle (0/1)
en_pause_sec            = en_phase + ENEMY_STATE_CAP              ; ENEMY_STATE_CAP B: remaining pause seconds (0=active)
en_pause_tick           = en_pause_sec + ENEMY_STATE_CAP          ; ENEMY_STATE_CAP B: remaining ticks in current pause second (1..50)
en_anim_frame           = en_pause_tick + ENEMY_STATE_CAP         ; ENEMY_STATE_CAP B: current animation frame index
en_anim_timer           = en_anim_frame + ENEMY_STATE_CAP         ; ENEMY_STATE_CAP B: ticks until next animation frame
en_dirty                = en_anim_timer + ENEMY_STATE_CAP         ; ENEMY_STATE_CAP B: non-zero when VBI PMG redraw needed
en_draw_top             = en_dirty + ENEMY_STATE_CAP              ; ENEMY_STATE_CAP B: last drawn clipped PMG Y top
en_draw_len             = en_draw_top + ENEMY_STATE_CAP           ; ENEMY_STATE_CAP B: last drawn clipped PMG line count
en_alive                = en_draw_len + ENEMY_STATE_CAP           ; ENEMY_STATE_CAP B: 1=alive, 0=dead (initialized from enemy_dead_bits)
enemy_dead_bits         = en_alive + ENEMY_STATE_CAP              ; ENEMY_DEAD_BITMAP_CAP B: persistent killed-enemies bitmap (cleared in game_enter only)
ENEMY_RAM_END           = enemy_dead_bits + ENEMY_DEAD_BITMAP_CAP

; --- Hero Bullets Runtime State SoA (ENEMY_RAM_END+, below room_block_map=$1700) ---
BULLET_RAM_START        = ENEMY_RAM_END
BULLET_SLOT_CAP         = 2                                       ; Fixed 2 hardware missile slots: 0=M0, 1=M1
bul_active              = BULLET_RAM_START                        ; 2 B: 0=free, 1=in flight
bul_dir                 = bul_active + BULLET_SLOT_CAP            ; 2 B: 0=RIGHT, 1=LEFT
bul_lead                = bul_dir + BULLET_SLOT_CAP               ; 2 B: leading edge in playfield cc (0..160)
bul_dist                = bul_lead + BULLET_SLOT_CAP              ; 2 B: distance travelled in cc (0..255)
bul_stage               = bul_dist + BULLET_SLOT_CAP              ; 2 B: growth stage (0=2cc, 1=4cc, 2=8cc)
bul_y                   = bul_stage + BULLET_SLOT_CAP             ; 2 B: desired PMG Y top scanline
bul_draw_y              = bul_y + BULLET_SLOT_CAP                 ; 2 B: last drawn PMG Y top scanline
bul_drawn               = bul_draw_y + BULLET_SLOT_CAP            ; 2 B: 0=not drawn, 1=drawn in PMG_MISSILES
bul_vbi_req             = bul_drawn + BULLET_SLOT_CAP             ; 2 B: 0=clean, 1=VBI RMW update pending
bul_sizem_shadow        = bul_vbi_req + BULLET_SLOT_CAP           ; 1 B: RAM shadow of GTIA SIZEM
bul_m0pl_latch          = bul_sizem_shadow + 1                    ; 1 B: Latched M0PL & BULLET_ENEMY_COL_MASK
bul_m1pl_latch          = bul_m0pl_latch + 1                      ; 1 B: Latched M1PL & BULLET_ENEMY_COL_MASK
bul_slot_idx            = bul_m1pl_latch + 1                      ; 1 B: Main-loop current slot index (0..1)
bul_old_lead            = bul_slot_idx + 1                        ; 1 B: Swept-box scratch (old leading edge)
bul_new_lead            = bul_old_lead + 1                        ; 1 B: Swept-box scratch (new leading edge)
bul_sw_x1               = bul_new_lead + 1                        ; 1 B: Swept box left cc (inclusive)
bul_sw_x2               = bul_sw_x1 + 1                           ; 1 B: Swept box right cc (exclusive)
bul_sw_y1               = bul_sw_x2 + 1                           ; 1 B: Bullet top PF scanline (inclusive)
bul_sw_y2               = bul_sw_y1 + 1                           ; 1 B: Bullet bottom PF scanline (exclusive)
bul_best_en             = bul_sw_y2 + 1                           ; 1 B: Best matching enemy local idx ($FF=none)
bul_best_x              = bul_best_en + 1                         ; 1 B: Best matching enemy X (nearest-to-origin)
bul_tmp                 = bul_best_x + 1                          ; 1 B: Main-loop scratch
bul_tmp2                = bul_tmp + 1                             ; 1 B: Main-loop scratch
bul_tmp3                = bul_tmp2 + 1                            ; 1 B: Main-loop scratch
bul_dli_r0              = bul_tmp3 + 1                            ; 1 B: VBI DLI scratch (slot 0 row or $FF)
bul_dli_r1              = bul_dli_r0 + 1                          ; 1 B: VBI DLI scratch (slot 1 row or $FF)
bul_dli_tmp             = bul_dli_r1 + 1                          ; 1 B: VBI DLI scratch (row change mask)
BULLET_RAM_END          = bul_dli_tmp + 1

; --- Door / Teleport Runtime Mailbox & Scratch (BULLET_RAM_END+, below room_block_map=$1700) ---
TELEPORT_RAM_START      = BULLET_RAM_END
tp_req_idx              = TELEPORT_RAM_START + 0                  ; 1 B: $FF=none, 0..TELEPORT_COUNT-1=pending teleport
tp_req_side             = TELEPORT_RAM_START + 1                  ; 1 B: 0=entered A (->B), 1=entered B (->A)
room_render_id          = TELEPORT_RAM_START + 2                  ; 1 B: Active room ID during room_draw/room_redraw_rect
tp_tmp                  = TELEPORT_RAM_START + 3                  ; 1 B: Teleport box / arrival scratch
tp_tmp2                 = TELEPORT_RAM_START + 4                  ; 1 B: Teleport box / arrival scratch
TELEPORT_RAM_END        = tp_tmp2 + 1

room_block_map          = $1700                             ; 120 B ($1700..$1777): 40x24 cell blocking bitmap
room_ladder_map         = $1778                             ; 120 B ($1778..$17EF): 40x24 cell ladder bitmap
    .if TELEPORT_RAM_END > room_block_map
        .error "Animation + rect repair + enemy + bullet + teleport RAM overflows into room_block_map ($1700)!"
    .endif

PMG_BASE                = $1800     ; 2 KB aligned PMBASE ($1800..$1AFF unused/free 768 B; active PMG $1B00..$1FFF)
    .if (room_ladder_map + 120) > PMG_BASE
        .error "room_ladder_map overflows into PMG_BASE ($1800)!"
    .endif
    .if (PMG_BASE & $07FF) <> 0
        .error "PMG_BASE must be 2 KB aligned for single-line resolution!"
    .endif
PMG_MISSILES            = PMG_BASE + $300 ; Missiles buffer ($1B00..$1BFF)
PMG_P0                  = PMG_BASE + $400 ; Player 0 buffer ($1C00..$1CFF)
PMG_P1                  = PMG_BASE + $500 ; Player 1 buffer ($1D00..$1DFF)
PMG_P2                  = PMG_BASE + $600 ; Player 2 buffer ($1E00..$1EFF)
PMG_P3                  = PMG_BASE + $700 ; Player 3 buffer ($1F00..$1FFF)

; ==============================================================================
; Code & Engine Segment ($2000)
; ==============================================================================
    org $2000

; --- 1 KB aligned charsets first, so $2000 alignment means no padding:
;     room charsets (ROOMS_ALIGN_CHARSETS), then title_screen_data.asm, which
;     starts with the resident title charset (game font + status bar), followed
;     by the title RLE map and Display Lists. Entry point is `run main`. ---
ROOMS_ALIGN_CHARSETS = 1
    icl 'gen/charsets.asm'
    icl 'gen/title_screen_data.asm'

.proc main
    cld
    ; The runtime-only RAM block at $1000..$1FFF overwrites whatever DOS or
    ; XEX loader was resident there, so a warm start (RESET) must not jump
    ; back into it. COLDST<>0 turns RESET into a clean cold boot.
    lda #1
    sta COLDST
    jsr state_machine_init

@frame_loop
    jsr wait_frame
    jsr state_machine_step
    jmp @frame_loop
.endp

; ------------------------------------------------------------------------------
; wait_frame — Synchronizes execution to the start of the next VBLANK interval
; ------------------------------------------------------------------------------
.proc wait_frame
    lda RTCLOK+2
@wait_tick
    cmp RTCLOK+2
    beq @wait_tick
    lda RTCLOK+2
    sta zp_last_rtclok
    rts
.endp

; ------------------------------------------------------------------------------
; state_machine_init — Initializes input and schedules initial state
; ------------------------------------------------------------------------------
.proc state_machine_init
    jsr input_init
    lda #0
    sta zp_anim_active
    sta zp_anim_pending
    sta zp_en_vbi_active
    sta zp_en_vbi_dirty
    sta zp_bul_vbi_dirty
    lda #STATE_NONE
    sta zp_current_state
    lda #STATE_TITLE_SCREEN
    sta zp_next_state
    jsr process_state_transition
    rts
.endp

; ------------------------------------------------------------------------------
; state_machine_step — Executes one deterministic frame update
; Order: 1. Input Poll -> 2. State Update -> 3. State Transition Commit
; ------------------------------------------------------------------------------
.proc state_machine_step
    jsr input_poll
    jsr process_state_transition
    jsr dispatch_state_update
    jsr process_state_transition
    rts
.endp

; ------------------------------------------------------------------------------
; process_state_transition — Handles pending zp_next_state transition if any
; ------------------------------------------------------------------------------
.proc process_state_transition
    lda zp_next_state
    bmi @no_change          ; $FF (STATE_NONE) means no pending transition
    cmp #STATE_COUNT
    bcs @clear_invalid

    sta zp_current_state
    lda #STATE_NONE
    sta zp_next_state
    jsr dispatch_state_enter
    rts

@clear_invalid
    lda #STATE_NONE
    sta zp_next_state
@no_change
    rts
.endp

; ------------------------------------------------------------------------------
; dispatch_state_enter — Calls the enter routine for zp_current_state
; ------------------------------------------------------------------------------
.proc dispatch_state_enter
    ldx zp_current_state
    lda state_enter_lo,x
    sta @jmp_vec+1
    lda state_enter_hi,x
    sta @jmp_vec+2
@jmp_vec
    jmp $FFFF
.endp

; ------------------------------------------------------------------------------
; dispatch_state_update — Calls the per-frame update routine for zp_current_state
; ------------------------------------------------------------------------------
.proc dispatch_state_update
    ldx zp_current_state
    lda state_update_lo,x
    sta @jmp_vec+1
    lda state_update_hi,x
    sta @jmp_vec+2
@jmp_vec
    jmp $FFFF
.endp

; --- State Machine Jump Tables (SoA) ---
state_enter_lo
    dta <title_enter, <intro_enter, <game_enter, <gameover_failure_enter, <gameover_success_enter
state_enter_hi
    dta >title_enter, >intro_enter, >game_enter, >gameover_failure_enter, >gameover_success_enter

state_update_lo
    dta <title_update, <intro_update, <game_update, <gameover_failure_update, <gameover_success_update
state_update_hi
    dta >title_update, >intro_update, >game_update, >gameover_failure_update, >gameover_success_update

; --- Core Libraries, Title Engine & Title Scene ($2000) ---
    icl 'lib/rle.asm'
    icl 'lib/lzb.asm'
    icl 'lib/pmg.asm'
    icl 'engine/input.asm'
    icl 'engine/dli.asm'
    icl 'scenes/title.asm'
    icl 'gen/gameover_success_data.asm'


; --- Audio Player and Title Music Data ---
    icl 'lib/player.asm'
    icl 'gen/title_music.asm'

; --- LZB-packed scene assets (title charsets 0..N-2, Game Over Success charset
;     and music), unpacked at scene entry into the low scene buffer $0800..$0FFF ---
    icl 'gen/scene_packs.asm'

; --- Compiled Room Data & Gameplay Engine (room charsets are at $2000) ---
; Note: Gameplay status bar uses title_charset_2 (resident), which must remain
; intact in RAM throughout gameplay (shared with intro, gameover, and title PMG).
    .if (title_charset_2 & $03FF) <> 0
        .error "title_charset_2 must be 1 KB aligned for status bar CHBASE!"
    .endif
    icl 'gen/styles.asm'
    icl 'gen/objects.asm'
    icl 'gen/rooms.asm'
    icl 'gen/teleports.asm'
    icl 'gen/animations.asm'
    icl 'gen/intro_text.asm'
    icl 'gen/hero_sprites.asm'
    icl 'gen/enemies.asm'
    icl 'engine/room.asm'
    icl 'engine/anim.asm'
    icl 'engine/hero.asm'
    icl 'engine/enemies.asm'
    icl 'engine/bullets.asm'
    icl 'engine/sfx.asm'
    icl 'engine/status.asm'
    icl 'engine/pickups.asm'
    icl 'engine/teleports.asm'
    icl 'scenes/intro.asm'
    icl 'scenes/game.asm'
    icl 'scenes/gameover.asm'

    .if * >= $C000
        .error "$6000 segment overflows into OS ROM ($C000)!"
    .endif

; --- DOS Binary Run Address ---
    run main

