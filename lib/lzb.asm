; ==============================================================================
; LIB/LZB.ASM — LZB unpacker (bit-flag LZSS, packer: scripts/lzb.py)
; Format (see scripts/lzb.py for the full description):
;   - Flag bits are read MSB-first from flag bytes taken from the stream
;     on demand.
;   - Flag 0: literal byte follows.
;   - Flag 1: offset byte follows (1..255 back), then 3 flag bits holding
;     length-2 (2..9 bytes copied forward, overlap allowed).
;     Offset byte 0 ends the stream.
; Inputs:
;   - zp_lzb_src: pointer to packed stream
;   - zp_lzb_dst: pointer to destination buffer
; Clobbers A, X, Y, zp_lzb_src, zp_lzb_dst, zp_lzb_ref, zp_lzb_bits, zp_lzb_len.
; Used only at scene entry (title / game over success) with VBI game work off.
; ==============================================================================

.proc lzb_unpack
    lda #$80
    sta zp_lzb_bits         ; Sentinel only: first flag request loads a byte
@token
    jsr @get_bit
    bcs @match

    jsr @get_byte           ; Literal
    ldy #0
    sta (zp_lzb_dst),y
    inc zp_lzb_dst
    bne @token
    inc zp_lzb_dst+1
    bne @token              ; Always (destination never wraps to $0000)

@match
    jsr @get_byte           ; Offset 1..255, 0 = end of stream
    beq @done
    eor #$FF                ; ref = dst - offset = dst + (~offset) + 1
    sec
    adc zp_lzb_dst
    sta zp_lzb_ref
    lda zp_lzb_dst+1
    adc #$FF
    sta zp_lzb_ref+1

    lda #0
    sta zp_lzb_len
    ldx #3                  ; LEN_BITS
@len_bit
    jsr @get_bit
    rol zp_lzb_len
    dex
    bne @len_bit

    ldx zp_lzb_len
    inx
    inx                     ; X = length (2..9)
    ldy #0
@copy
    lda (zp_lzb_ref),y
    sta (zp_lzb_dst),y
    iny
    dex
    bne @copy

    tya                     ; dst += length
    clc
    adc zp_lzb_dst
    sta zp_lzb_dst
    bcc @token
    inc zp_lzb_dst+1
    bne @token              ; Always

@done
    rts

; Returns next flag bit in C. Preserves X.
@get_bit
    asl zp_lzb_bits
    bne @bit_ok
    jsr @get_byte           ; Flag byte exhausted: load next one
    sec                     ; Shift in sentinel, C = MSB of new flag byte
    rol
    sta zp_lzb_bits
@bit_ok
    rts

; Returns next stream byte in A (Z/N set from it). Preserves X.
@get_byte
    ldy #0
    lda (zp_lzb_src),y
    inc zp_lzb_src
    bne @byte_ok
    inc zp_lzb_src+1
@byte_ok
    ora #0
    rts
.endp
