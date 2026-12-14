# Plan wdrożenia: Ekran Game Over Success (ANTIC Mode 2 + DLI)

## Cel zadania

Dodanie pełnoekranowego graficznego ekranu zakończenia gry ze statusem sukcesu (`STATE_GAME_OVER_SUCCESS`) w trybie **ANTIC Mode 2** (40×24 znaków = 320×192 px, 1 bit/piksel), opartego na ilustracji [images/game-over-success.png](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/images/game-over-success.png) i działającego analogicznie do ekranu tytułowego (`STATE_TITLE_SCREEN`):
- konwersja PNG → zestawy znaków `.fnt` (1024 B każdy, max 128 unikalnych glifów, indeks 0 zarezerwowany pusty) + metadane JSON,
- kompilacja JSON → strumień RLE 960 bajtów kodów ekranu (istniejący `rle_decompress` z `lib/rle.asm`), Display List ANTIC Mode 2 (1 KB-aligned) z bitami `DL_DLI` na granicach pasm znaków, tablica wysokich bajtów `CHBASE` oraz włączenia binarnych plików `.fnt` wyrównanych do 1 KB,
- obsługa przerwań DLI przełączających `CHBASE` w locie pomiędzy zestawami znaków,
- czarno-biała paleta ANTIC Mode 2 (`$00 / $00 / $0E`, łatwa konfiguracja w `colors.asm`), cisza na POKEY, wyłączone PMG, powrót do `STATE_TITLE_SCREEN` po naciśnięciu `FIRE`.

## Decyzje architektoniczne i analiza pamięci

Analiza pliku [images/game-over-success.png](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/images/game-over-success.png) (`320×192`, indeksowany PNG, 2 kolory: `0 = RGB(0,0,0)`, `1 = RGB(255,255,255)`):
- Liczba unikalnych kafelków 8×8 w całym obrazie: **475** (matematyczne minimum bezstratnego podziału to **5 zestawów znaków**, także z optymalizacją DP i inwersją bitu 7).
- Zachłanny podział pełnowierszowy (algorytm identyczny z `png_to_charset.py`):
  - `[0]` wiersze `0..5` (linie `0..48`): `116/128` unikalnych glifów (`240` kafelków)
  - `[1]` wiersze `6..9` (linie `48..80`): `106/128` unikalnych glifów (`160` kafelków)
  - `[2]` wiersze `10..15` (linie `80..128`): `118/128` unikalnych glifów (`240` kafelków)
  - `[3]` wiersze `16..21` (linie `128..176`): `113/128` unikalnych glifów (`240` kafelków)
  - `[4]` wiersze `22..23` (linie `176..192`): `38/128` unikalnych glifów (`80` kafelków)
- Rozmiar danych: **5 × 1024 B = 5 120 B** (zestawy znaków) + **705 B** (mapa 960 znaków po kompresji RLE) + **32 B** (Display List) + **4 B** (tablica `CHBASE` dla 4 przejść DLI).

> [!IMPORTANT]
> **Rozmieszczenie w mapie pamięci (uzgodnione z użytkownikiem):**
> - Zestawy znaków (`gen/gameover_success_charsets.asm`) umieszczamy statycznie w dolnym RAM na wyrównanym do 1 KB obszarze **`$0C00..$1FFF`** (`5 120 B`), przed `org $2000` (ściśle rosnąca kolejność `org`, w pełni akceptowana przez `scripts/check_memory.py`, który wymaga `$0400..$BFFF`).
> - Mapa ekranu RLE, Display List i tablica DLI (`gen/gameover_success_data.asm`) trafiają do wolnej przestrzeni segmentu **`$2000..$2FFF`** (obecnie używane `$2000..$28DE`, wolne `1 825 B` przed `SCREEN_VRAM = $3000`).
> - Dzięki temu segment audio (`$5000..$5D3F`) pozostaje w 100% odizolowany, obszar `$4C00..$4FFF` (1 KB) zostaje wolny, a zapas pamięci pod OS ROM (`$C000`) pozostaje niemal bez zmian (**~1 880 B** zamiast spadku do ~300 B).
> - *Uwaga kompatybilnościowa:* segment `$0C00..$1FFF` działa bezpośrednio w AltirraSDL, Atari800, FujiNet, SIO2SD, AVGCart, MyPicoDOS i xBIOS, lecz nie nadaje się do ładowania z klasycznego Atari DOS 2.5 (`MEMLO ~ $1F00`). Gdyby w przyszłości obraz wymagał 6. zestawu znaków, bazę można jednowierszowo przesunąć na `$0800` (`$0800..$1FFF` = 6 KB).

```mermaid
flowchart LR
    A["images/game-over-success.png\n(320x192, 2 kolory)"] -->|"png_to_charset.py\n--mode antic2"| B["gen/gameover_success_charset_0..4.fnt\n+ gen/gameover_success_charsets.json"]
    B -->|"compile_gameover_success.py"| C["gen/gameover_success_charsets.asm\n(org $0C00..$1FFF, 5 KB)"]
    B -->|"compile_gameover_success.py"| D["gen/gameover_success_data.asm\n(RLE 705 B + DLIST 32 B + DLI CHBASE 4 B\nw segmencie $2000..$2FFF)"]
    C --> E["main.asm -> MADS -> funky_koval.xex"]
    D --> E
```

### Przepływ przerwań DLI dla `STATE_GAME_OVER_SUCCESS`

W odróżnieniu od ekranu tytułowego (który ma 24 DLI dla animowanej fali 5. gracza), ekran Game Over Success nie używa PMG, więc wyzwalane są **wyłącznie DLI na granicach zmiany zestawu znaków** (`GAMEOVER_SUCCESS_DLI_COUNT = N - 1`, tutaj `4` przejścia: na wierszach `5, 9, 15, 21`, przełączających przed wierszami `6, 10, 16, 22`):
- Jeśli obraz mieści się w 1 zestawie znaków (`N == 1`), `GAMEOVER_SUCCESS_DLI_COUNT = 0`, żaden wiersz nie ma bitu `DL_DLI`, a `gameover_success_enter` uruchamia `NMIEN = $40` (samo VBI).
- Jeśli `N > 1`, `gameover_success_enter` synchronizuje się z początkiem VBLANK (`jsr wait_frame`), atomowo ustawia `SDLSTL/DLISTL`, `VDSLST = gameover_success_dli_handler`, `SDMCTL/DMACTL = $22`, `NMIRES` i `NMIEN = $C0` (zapobiegając 1-klatkowemu rozjechaniu `zp_dli_idx` w połowie ramki).
- OS Stage 2 VBI automatycznie odtwarza `CHBASE = CHBAS (>gameover_success_charset_0)` na początku każdej klatki; dodatkowo `gameover_success_update` co klatkę utrzymuje `zp_dli_idx = 0` oraz `CHBAS = >gameover_success_charset_0`.

---

## Planowane zmiany

### 1. Konwerter grafiki i kompilator danych ekranu (Python)

#### [MODIFY] [png_to_charset.py](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/scripts/png_to_charset.py)
Rozszerzenie istniejącego narzędzia o obsługę trybu ANTIC Mode 2 przy zachowaniu 100% wstecznej kompatybilności domyślnego trybu `antic4`:
- Dodanie parametru CLI `--mode {antic4,antic2}` (domyślnie `antic4`) oraz argumentu `mode: str = "antic4"` w `validate_image`, `extract_and_build_charset`, `extract_all_charsets`, `process_image_to_charset`.
- Nowa mapa domyślna dla `antic2`: `DEFAULT_ANTIC2_COLOR_MAP = {0: 0, 1: 1}` oraz aliasy dla `--colors` w trybie `antic2` (`0`/`bk`/`pf2`/`colpf2` → bit `0`; `1`/`fg`/`pf1`/`colpf1` → bit `1`).
- Nowe funkcje pomocnicze:
  - `encode_row_to_byte_antic2(pixels: Sequence[int]) -> int`: pakuje 8 pikseli 1-bitowych w 1 bajt MSB-first (`pixel 0` → bit 7, ..., `pixel 7` → bit 0).
  - `encode_tile_to_bytes_antic2(tile_rows: Sequence[Sequence[int]]) -> bytes`: koduje kafelek 8×8 w 8 bajtów.
- Walidacja dla `mode == "antic2"`: `img.mode == "P"`, szerokość podzielna przez `8`, wysokość podzielna przez `8`, maksymalnie `2` użyte kolory (wszystkie w mapie kolorów).
- Podział na pasma: identyczny zachłanny algorytm pełnowierszowy (do 128 unikalnych glifów w zestawie, indeks `0` zarezerwowany jako `EMPTY_GLYPH = b"\x00" * 8`), `cols = width // 8`.
- Zapis pola `"mode": mode` w wyjściowym JSON (nie narusza istniejących testów ani parsera `compile_title_screen.py`).

#### [NEW] [compile_gameover_success.py](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/scripts/compile_gameover_success.py)
Kompilator konwertujący `gen/gameover_success_charsets.json` i pliki `.fnt` do dwóch plików MADS ASM (współdzielący `rle_compress`, `rle_decompress`, `parse_and_validate_json`, `format_dta_bytes` z `scripts/compile_title_screen.py`):
- CLI: `--json-input`, `--gen-dir`, `--charsets-output`, `--data-output`, opcjonalnie `--charset-org` (domyślnie `$0C00`), `--charset-limit` (domyślnie `$2000`).
- Walidacja czasu kompilacji:
  - `charset_org` wyrównane do `$0400` (1 KB), `>= $0400`,
  - `charset_org + len(segments) * 1024 <= charset_limit` (czytelny błąd przy przekroczeniu budżetu),
  - weryfikacja round-trip RLE (`rle_decompress(compressed) == all_glifs`),
  - sprawdzenie istnienia i rozmiaru (1024 B) każdego pliku `.fnt` w `--gen-dir`.
- Generowany `gen/gameover_success_charsets.asm`:
  ```asm
  GAMEOVER_SUCCESS_CHARSET_COUNT = 5
      org $0C00
  gameover_success_charset_0
      ins 'gen/gameover_success_charset_0.fnt'
  ...
  gameover_success_charset_4
      ins 'gen/gameover_success_charset_4.fnt'
      .if (gameover_success_charset_0 & $03FF) <> 0
          .error "gameover_success_charset_0 must be 1 KB aligned!"
      .endif
      .if * > $2000
          .error "Game Over Success charsets overflow into $2000 code segment!"
      .endif
  ```
- Generowany `gen/gameover_success_data.asm` (do włączenia wewnątrz segmentu `$2000..$2FFF` przed strażnikiem `SCREEN_VRAM`):
  - `GAMEOVER_SUCCESS_DLI_COUNT = len(segments) - 1` (dla obecnego PNG: `4`),
  - `gameover_success_dli_chbase`: tablica `len(segments) - 1` wysokich bajtów `>gameover_success_charset_1 .. >gameover_success_charset_{N-1}` (gdy `N == 1`, pomijana lub 0-elementowa; handler w `engine/dli.asm` warunkowo kompilowany przez `.if GAMEOVER_SUCCESS_DLI_COUNT > 0`),
  - `gameover_success_dlist`: `.align $20`, 3× `DL_BLANK8`, `DL_MODE_2 | DL_LMS [| DL_DLI], a(SCREEN_VRAM)`, 23× `DL_MODE_2 [| DL_DLI]` (z `DL_DLI` ustawionym wyłącznie na wierszach `seg.start_line // 8 - 1` dla `seg.index >= 1`), `DL_JVB, a(gameover_success_dlist)` + strażnik `.if` granicy 1 KB ANTIC,
  - `gameover_success_rle`: skompresowane RLE 960 bajtów kodów ekranu (705 B).

---

### 2. Silnik 6502 (paleta, DLI, scena, mapa pamięci)

#### [MODIFY] [colors.asm](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/colors.asm)
Dodanie stałych palety ekranu Game Over Success (ANTIC Mode 2, czarno-biała):
```asm
; --- Game Over Success Screen (STATE_GAME_OVER_SUCCESS, ANTIC Mode 2) Colors ---
GAMEOVER_SUCCESS_COLBK  = $00       ; Kolor tła / ramki (COLBK / COLOR4)
GAMEOVER_SUCCESS_COLPF2 = $00       ; Kolor tła znaków (COLPF2 / COLOR2)
GAMEOVER_SUCCESS_COLPF1 = $0E       ; Jasny kolor rysunku (COLPF1 / COLOR1)
```

#### [MODIFY] [engine/dli.asm](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/engine/dli.asm)
Dodanie procedury `gameover_success_dli_handler` w bloku `.ifdef GAMEOVER_SUCCESS_DLI_COUNT` / `.if GAMEOVER_SUCCESS_DLI_COUNT > 0` (tak, aby żadne samodzielne testy py65 włączające `engine/dli.asm` nie wymagały dodatkowych symboli):
```asm
    .ifdef GAMEOVER_SUCCESS_DLI_COUNT
    .if GAMEOVER_SUCCESS_DLI_COUNT > 0
; ------------------------------------------------------------------------------
; gameover_success_dli_handler — Switches CHBASE on ANTIC Mode 2 charset bands
; Triggered on scanline 7 of the row preceding each charset transition.
; ------------------------------------------------------------------------------
.proc gameover_success_dli_handler
    pha                                 ; 3  (3)  Save A
    txa                                 ; 2  (5)
    pha                                 ; 3  (8)  Save X

    ldx zp_dli_idx                      ; 3  (11) Current DLI band index (0..GAMEOVER_SUCCESS_DLI_COUNT-1)
    lda gameover_success_dli_chbase,x   ; 4  (15) Preload target CHBASE high byte
    sta WSYNC                           ; 4  (19) Sync to scanline 7 HBlank
    sta CHBASE                          ; 4  (4)  Commit new charset before badline fetch

    inx                                 ; 2  (6)  Advance DLI index
    cpx #GAMEOVER_SUCCESS_DLI_COUNT     ; 2  (8)  Reached end of frame's transitions?
    bcc @save_idx                       ; 2/3(10/11)
    ldx #0                              ; 2  (12) Wrap index back to 0
@save_idx
    stx zp_dli_idx                      ; 3  (15) Store updated DLI index

    pla                                 ; 4  (19) Restore X
    tax                                 ; 2  (21)
    pla                                 ; 4  (25) Restore A
    rti                                 ; 6  (31) Return from interrupt
.endp
    .endif
    .endif
```
Budżet cykli: **19 cykli przed `WSYNC`**, zapis `CHBASE` w **4. cyklu po `WSYNC`** (bezpiecznie przed oknem badline ANTIC Mode 2), **50 cykli łącznie**, pełne zachowanie rejestrów `A, X, Y`.

#### [MODIFY] [scenes/gameover.asm](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/scenes/gameover.asm)
- Wydzielenie wspólnej procedury pomocniczej `gameover_reset_hardware` (wyłączenie DLI/DMA, wyzerowanie flag VBI animacji/wrogów/pocisków, wyciszenie POKEY, wyłączenie PMG, `CHACT`/`CHACTL = 0`, `bullets_reset_full`) — używanej przez `gameover_failure_enter` oraz `gameover_success_enter`.
- Zachowanie `gameover_failure_enter` i `gameover_failure_update` bez zmian funkcjonalnych.
- Implementacja `gameover_success_enter`:
  1. `jsr gameover_reset_hardware`.
  2. Ustawienie kolorów `GAMEOVER_SUCCESS_COLBK`, `GAMEOVER_SUCCESS_COLPF2`, `GAMEOVER_SUCCESS_COLPF1` w cieniach OS (`COLOR4/2/1`) i rejestrach GTIA (`COLBK/COLPF2/COLPF1`).
  3. Dekompresja `gameover_success_rle` → `SCREEN_VRAM` (`$3000`, 960 B) przez `jsr rle_decompress`.
  4. Wyzerowanie `zp_en_vbi_active`, `zp_en_vbi_dirty` (współdzielących ZP `$89-$8A` z `zp_rle_src`), wyzerowanie `zp_dli_idx`, ustawienie `CHBAS` i `CHBASE` na `>gameover_success_charset_0`.
  5. Synchronizacja do początku VBLANK (`jsr wait_frame`), atomowa instalacja `gameover_success_dlist` → `SDLSTL/H` + `DLISTL/H`, instalacja `gameover_success_dli_handler` → `VDSLST` (gdy `GAMEOVER_SUCCESS_DLI_COUNT > 0`), włączenie normalnego DMA pola gry (`SDMCTL = DMACTL = $22`), `sta NMIRES`, włączenie `NMIEN = $C0` (lub `$40` gdy `GAMEOVER_SUCCESS_DLI_COUNT == 0`).
- Implementacja `gameover_success_update`:
  1. Synchronizacja co klatkę: `zp_dli_idx = 0`, `CHBAS = >gameover_success_charset_0`.
  2. Sprawdzenie `zp_fire_pressed`: po wciśnięciu `FIRE` przejście `STATE_TITLE_SCREEN` → `zp_next_state`.

#### [MODIFY] [main.asm](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/main.asm)
- Przed `org $2000`: włączenie `icl 'gen/gameover_success_charsets.asm'` (`$0C00..$1FFF`).
- W segmencie `$2000` (po `icl 'scenes/title.asm'`, **przed** strażnikiem `.if * >= SCREEN_VRAM`): włączenie `icl 'gen/gameover_success_data.asm'` (umieszcza `gameover_success_dli_chbase`, `gameover_success_dlist` i `gameover_success_rle` przed `SCREEN_VRAM` i obejmuje je kontrolą przepełnienia `$3000`).
- *Uwaga porządkowa:* `gen/gameover_success_data.asm` jest przed `icl 'gen/title_screen_data.asm'`, więc także `title_screen_rle` mieści się wygodnie przed `$3000` (dodamy też jawny strażnik `.if * >= SCREEN_VRAM` w `scripts/compile_title_screen.py` albo sprawdzimy sumaryczny rozmiar w `check_memory.py` — przy `$2000..$2BC0` zostaje >1 KB zapasu przed `$3000`).

---

### 3. Pipeline budowania i dokumentacja

#### [MODIFY] [Makefile](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/Makefile)
- Nowe zmienne: `GAMEOVER_SUCCESS_PNG`, `GAMEOVER_SUCCESS_JSON`, `GAMEOVER_SUCCESS_FNT_BASE`, `GAMEOVER_SUCCESS_CHARSETS_ASM`, `GAMEOVER_SUCCESS_DATA_ASM`.
- Dodanie `$(GAMEOVER_SUCCESS_JSON)` do celu `assets` (wywołanie `scripts/png_to_charset.py $(GAMEOVER_SUCCESS_PNG) --mode antic2 ...`).
- Dodanie `$(GAMEOVER_SUCCESS_CHARSETS_ASM) $(GAMEOVER_SUCCESS_DATA_ASM)` do celu `data` (reguła z `&:` zależna od `$(GAMEOVER_SUCCESS_JSON)`, `scripts/compile_gameover_success.py`, `scripts/compile_title_screen.py`) oraz do zależności `$(TARGET)`.

#### [MODIFY] [AGENTS.md](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/.agents/AGENTS.md) & [HISTORY.md](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/HISTORY.md)
- Aktualizacja mapy pamięci w `.agents/AGENTS.md` (nowy segment `$0C00..$1FFF` z zestawami znaków `gameover_success` oraz opis `compile_gameover_success.py`).
- Dopisanie wpisu na górze `HISTORY.md` po pełnym wdrożeniu i weryfikacji (zgodnie z `.agents/rules/04-history-rules.md`).

---

## Plan weryfikacji

### Testy automatyczne (pytest + py65 + `make all`)
1. **[MODIFY] [tests/test_png_to_charset.py](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/tests/test_png_to_charset.py)**:
   - Testy jednostkowe trybu `--mode antic2`: kodowanie 8×8 (1bpp MSB-first), rezerwacja pustego glifu `0`, dzielenie na wiele pasm > 128 glifów, niestandardowe `--colors`, walidacja błędów (szerokość niepodzielna przez 8, >2 kolory, niezmapowany indeks), wywołanie CLI.
2. **[NEW] [tests/test_gameover_success.py](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/tests/test_gameover_success.py)** (w 100% bez zahardkodowanych liczb zestawów/glifów — wszystko wyliczane dynamicznie z `gen/gameover_success_charsets.json` zgodnie z `.agents/rules/05-tests.md`):
   - Testy jednostkowe `scripts/compile_gameover_success.py`: przypadek 1-zestawowy (`DLI_COUNT = 0`, brak `DL_DLI`), przypadek wielozestawowy (dokładne wiersze `DL_DLI`, kolejność `CHBASE`, round-trip RLE), błędy wyrównania i przepełnienia limitu `$2000`.
   - Testy emulacyjne py65 na realnym `funky_koval.xex`:
     - `gameover_success_enter`: dokładna zgodność 960 bajtów `SCREEN_VRAM` z `gen/gameover_success_charsets.json`, zgodność binarnych `.fnt` z pamięcią pod `gameover_success_charset_0..N-1` (każdy wyrównany do 1 KB i `< $2000`), poprawne kolory (`$00/$00/$0E`), `CHBAS/CHBASE`, `SDLSTL/H`, `DLISTL/H`, `VDSLST`, `SDMCTL/DMACTL = $22`, `GRACTL = 0`, wyciszenie `AUDC1..4 = 0`, `NMIEN = $C0` (lub `$40` dla `N == 1`), dokładne opkody `gameover_success_dlist` i brak przekroczenia granicy 1 KB.
     - `gameover_success_dli_handler`: przejście przez wszystkie `GAMEOVER_SUCCESS_DLI_COUNT` przerwań, weryfikacja kolejnych wartości `CHBASE`, zachowania rejestrów `A/X/Y`, budżetu cykli (`<= 60` cykli) oraz zawinięcia `zp_dli_idx` do `0`.
     - `gameover_success_update`: reset `zp_dli_idx = 0` i `CHBAS`, pozostanie bez `FIRE`, przejście do `STATE_TITLE_SCREEN` po `FIRE`, nienaruszenie `title_charset_0..2` po pełnym cyklu `TITLE -> INTRO -> GAME -> GAME_OVER_SUCCESS -> TITLE`.
3. **[MODIFY] [tests/test_engine.py](file:///c:/Users/grzes/Documents/Projects/atari-funky-koval/tests/test_engine.py)**:
   - Ograniczenie `test_gameover_antic2_centered_screen` do `GAMEOVER_FAILURE_ENTER` (ponieważ `GAMEOVER_SUCCESS_ENTER` zyskuje własny zestaw testów ekranu graficznego w `tests/test_gameover_success.py`).
4. Pełny build i walidacja pamięci:
   ```powershell
   make all
   ```
   Oczekiwany wynik: kod wyjścia `0`, 100% testów zielonych, `scripts/check_memory.py` OK (zapas pod `$C000` ~1 880 B, brak nakładania segmentów, wszystkie segmenty w `$0400..$BFFF`).

### Weryfikacja wizualna i E2E w AltirraSDL
- Uruchomienie `funky_koval.xex` pod `AltirraSDL --bridge` (skrypt weryfikacyjny w `try/finally`):
  - przejście `TITLE -> INTRO -> GAME -> START -> STATE_GAME_OVER_SUCCESS`,
  - odczyt rejestrów i RAM (`ZP_CURRENT_STATE == 4`, `NMIEN == $C0`, `CHBAS == >gameover_success_charset_0`),
  - zrzut ekranu (`atari.screenshot()`) i bezpośrednia inspekcja obrazu pod kątem idealnego sklejenia wszystkich 5 pasm DLI bez artefaktów i przesunięć,
  - wciśnięcie `FIRE` i potwierdzenie poprawnego powrotu do `STATE_TITLE_SCREEN` (z działającą grafiką i muzyką tytułową).
