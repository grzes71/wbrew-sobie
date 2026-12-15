; ==============================================================================
; COLORS.ASM — Global Color Palette Configuration
; Project: Funky Koval - Wbrew Sobie
; ==============================================================================

PAL_COLBK       = $00       ; Kolor tła / ramki (COLBK / COLOR4)
PAL_COLOR1      = $32       ; Kolor pola gry 0 (COLPF0 / COLOR0)
PAL_COLOR2      = $2c       ; Kolor pola gry 1 (COLPF1 / COLOR1)
PAL_COLOR0      = $44       ; Kolor pola gry 2 (COLPF2 / COLOR2)
PAL_COLOR3      = $00       ; Kolor pola gry 3 (COLPF3 / COLOR3)

; --- Title Screen PMG Subtitle ("WBREW SOBIE") Configuration ---
; Pozycje poziome i pionowe oraz kolory graczy (łatwa edycja)
TITLE_PMG_CHAR_MARGIN   = 8         ; Domyślny margines (dla wstecznej kompatybilności)
TITLE_P0_MARGIN         = 8         ; Margines (odstęp w liniach) pomiędzy znakami na Player 0
TITLE_P1_MARGIN         = 8         ; Margines (odstęp w liniach) pomiędzy znakami na Player 1
TITLE_P2_MARGIN         = 8         ; Margines (odstęp w liniach) pomiędzy znakami na Player 2
TITLE_P3_MARGIN         = 8         ; Margines (odstęp w liniach) pomiędzy znakami na Player 3
TITLE_SUBTITLE_Y        = 32        ; Pozycja pionowa Y dla Playerów (bufor single-line PMG)
TITLE_P0_Y              = TITLE_SUBTITLE_Y ; Pozycja pionowa Y dla Player 0 ("WBREW ")
TITLE_P1_Y              = TITLE_SUBTITLE_Y ; Pozycja pionowa Y dla Player 1 (" SOBIE")
TITLE_P2_Y              = TITLE_SUBTITLE_Y+2 ; Pozycja pionowa Y dla Player 2 (podkład spacji pod P0)
TITLE_P3_Y              = TITLE_SUBTITLE_Y+2 ; Pozycja pionowa Y dla Player 3 (podkład spacji pod P1)

TITLE_START_X           = 48                 ; Pozycja pozioma
TITLE_P0_X              = TITLE_START_X       ; Pozycja pozioma HPOSP0 (na wierzchu, "WBREW ")
TITLE_P1_X              = TITLE_START_X+16+4  ; Pozycja pozioma HPOSP1 (na wierzchu, " SOBIE")
TITLE_P2_X              = TITLE_START_X+1       ; Pozycja pozioma HPOSP2 (podkład pod Player 0)
TITLE_P3_X              = TITLE_START_X+16+4+1  ; Pozycja pozioma HPOSP3 (podkład pod Player 1)

; Szerokość graczy (0 = normalna 1x, 1 = podwójna 2x, 3 = poczwórna 4x):
TITLE_P0_SIZE           = 1         ; Player 0 szerokość x4
TITLE_P1_SIZE           = 1         ; Player 1 szerokość x4
TITLE_P2_SIZE           = 1         ; Player 2 szerokość x4 (podkład)
TITLE_P3_SIZE           = 1         ; Player 3 szerokość x4 (podkład)

; Kolory graczy:
; P0 (tekst WBREW) i P1 (tekst SOBIE) są w inwersji (litera to wycięcie/dziura)
; P2 (pod P0) i P3 (pod P1) przebijają przez wycięcia liter, podkolorowując napis!
TITLE_P0_COLOR          = $a6       ; Kolor gracza 0 / PCOLR0 (tło napisu WBREW)
TITLE_P1_COLOR          = $86       ; Kolor gracza 1 / PCOLR1 (tło napisu SOBIE)
TITLE_P2_COLOR          = $a4       ; Kolor gracza 2 / PCOLR2 (litery WBREW przebijające przez P0)
TITLE_P3_COLOR          = $84       ; Kolor gracza 3 / PCOLR3 (litery SOBIE przebijające przez P1)

; --- Fifth Player (4 Missiles combined into 5th Player) Configuration ---
; Rejestr PRIOR bit 4 ($10) włącza tryb 5. gracza.
; Kolor 5. gracza pochodzi z COLPF3 / COLOR3.
TITLE_P5_COLOR          = $0E       ; Kolor 5. gracza (biel/jasny dla napisu PRESS FIRE TO START)
TITLE_P5_X              = 180       ; Pozycja bazowa X (środek fali dla HPOSM0..HPOSM3)
TITLE_P5_Y              = 48        ; Pozycja pionowa Y w buforze PMG_MISSILES (wiersz 2: 32 + 2*8)
TITLE_P5_SIZEM          = $00       ; Szerokość x1 dla wszystkich 4 pocisków (%00000000)
TITLE_P5_WAVE_SPEED     = 1         ; Prędkość przesuwania fali na klatkę
TITLE_P5_WAVE_STEP      = 3         ; Przesunięcie fazy w tablicy sinusów pomiędzy kolejnymi wierszami

; --- Intro Screen (STATE_INTRO, ANTIC Mode 2) Colors ---
INTRO_COLBK             = $C0       ; Kolor tła / ramki (COLBK / COLOR4)
INTRO_COLPF2            = $C0       ; Kolor tła znaków w trybie ANTIC 2 (COLPF2 / COLOR2)
INTRO_COLPF1            = $CE       ; Jasny kolor tekstu w trybie ANTIC 2 (COLPF1 / COLOR1)

; --- Game Over Success Screen (STATE_GAME_OVER_SUCCESS, ANTIC Mode 2) Colors ---
; Ręczna edycja palety (domyślnie zielona, spójna z STATE_INTRO):
GAMEOVER_SUCCESS_COLBK  = INTRO_COLBK   ; Kolor tła / ramki (COLBK / COLOR4)
GAMEOVER_SUCCESS_COLPF2 = INTRO_COLPF2  ; Kolor tła znaków w trybie ANTIC 2 (COLPF2 / COLOR2)
GAMEOVER_SUCCESS_COLPF1 = INTRO_COLPF1  ; Jasny kolor ilustracji (COLPF1 / COLOR1)

; --- Gameplay Status Bar (STATE_GAME, ANTIC Mode 2) Colors ---
STATUS_COLBK            = $00       ; Kolor tła / ramki na linii statusowej (COLBK / COLOR4)
STATUS_COLPF2           = $00       ; Kolor tła znaków paska statusowego (COLPF2 / COLOR2)
STATUS_COLPF1           = $0E       ; Jasny kolor paska energii i amunicji (COLPF1 / COLOR1)

; --- Hero Hurt Red-Blink Colors (OR-mixed P0|P1 under GAME_PRIOR = $21) ---
; Normal hero pair is HERO_COLOR0=$F4 / HERO_COLOR1=$F8 (overlap $FC).
; Hurt pair uses PAL red hue $3 with matching luminances so P0, P1, and P0|P1 ($3C)
; all read as red.
HERO_HURT_COLOR0        = $34       ; Player 0 hurt color (dark red)
HERO_HURT_COLOR1        = $38       ; Player 1 hurt color (bright red)

; --- Hero Laser Bullet Color (Missiles M0/M1 via 2-scanline 5th-player DLI strip) ---
BULLET_COLOR            = $36       ; Bright laser red (PAL hue $3, matching HERO_HURT_COLOR0/1)


