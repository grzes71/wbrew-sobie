# Audyt wykorzystania pamięci — Funky Koval: Wbrew Sobie

Data: 2026-12-15 · Platforma docelowa: Atari 800XL / 65XE, 64 KB RAM, OS ROM włączony.
Pomiary: `scripts/check_memory.py`, `scripts/report_free_ram.py`, listing `gen/main.lst`
(MADS 2.1.6 dla Linuksa, `make all` → 483 testy zielone).

## 1. Podsumowanie

| | Przed audytem | Krok 1 (bufor runtime) | Krok 2 (pakowanie LZB) |
| --- | ---: | ---: | ---: |
| Wolne bajty w obszarze ładowania XEX (`$2000..$BFFF`) | **3348 B** (9 dziur) | 6358 B (5 dziur) | **8008 B** (4 dziury) |
| Największy ciągły wolny blok | 1015 B (`$BC09..$BFFF`) | 5111 B | **7957 B** (`$A0EB..$BFFF`) |
| Najwyższy zajęty adres XEX | `$BC08` | `$AC08` | `$A0EA` |
| Rozmiar obrazu XEX | 34 597 B | 34 602 B | 32 976 B |
| Wolne w bloku runtime (`$1000..$1FFF`) | — | 1081 B | 1081 B |
| `$0700..$0FFF` | nieużywane | nieużywane | `$0800..$0FFF` = bufor scen |

Łącznie **+4660 B** miejsca na kod i dane gry, a największy wolny blok rośnie
prawie ośmiokrotnie (z 1 KB do 7,8 KB), więc mieszczą się w nim np. nowe zestawy
znaków i komnaty bez żonglowania segmentami.

## 2. Mapa pamięci przed zmianą

```
$0000..$00FF  strona zerowa (gra: $80..$FF, ~120 zmiennych)
$0100..$06FF  stos, zmienne OS, bufory OS
$0700..$1FFF  NIEUŻYWANE (6 KB) — tu był tylko DOS/loader w trakcie wczytywania
$2000..$2C88  kod rdzenia, tytuł, dane ekranu końcowego          (XEX)
$2C89..$2FFF  887 B wolne
$3000..$3FFF  bufory runtime: ekran, status, komnata, mapy, PMG  (runtime, nie w XEX)
$3400..$343F  display listy tytułu/gry                           (XEX, w środku bloku runtime)
$4000..$4FFF  zestawy znaków tytułu i ekranu końcowego           (XEX)
$5000..$5E9D  player POKEY + muzyka tytułowa                     (XEX)
$5E9E..$5FFF  354 B wolne
$6000..$BC08  zestawy znaków komnat, dane świata, silnik gry      (XEX)
$BC09..$BFFF  1015 B wolne
$C000..$FFFF  OS ROM / I/O
```

Główne obserwacje:

1. **Blok runtime `$3000..$3FFF` (4 KB) leżał w środku obszaru ładowania XEX**,
   choć niczego nie trzeba do niego wczytywać. Rozcinał XEX na kilka segmentów
   i wymuszał sztywne `org $5000` / `org $6000`, przez co wolne miejsce było
   rozdrobnione (887 B + 354 B + 1015 B + drobne).
2. **`$0700..$1FFF` (6 KB) w ogóle nie był używany.** Gra po starcie nie wraca do
   DOS-u i nie korzysta z dysku, więc po uruchomieniu ta pamięć jest wolna.
3. 768 B w obszarze PMG (`PMBASE..+$2FF`) jest sprzętowo nieużywane (pojedyncza
   rozdzielczość PMG) — już oznaczone jako wolne w poprzednim commicie.

## 3. Rozkład zajętości (po kroku 1, przed pakowaniem LZB)

### 3.1. Dane i kod według przeznaczenia

| Grupa | Bajty | Uwagi |
| --- | ---: | --- |
| **Tylko ekran tytułowy** | ~5 900 | `title.asm` 706, mapa RLE + DL 416, charsety 0/1 2048, muzyka 1619, (charset 2 jest współdzielony) |
| **Tylko ekran zwycięstwa** | ~2 730 | charset 1024, ekran RLE + DL 871, muzyka 836 |
| Intro | ~930 | `intro.asm` 507, tekst 420 |
| Player POKEY (współdzielony) | 2 123 | |
| Charset 2 tytułu (font + status bar) | 1 024 | musi zostać na stałe |
| Zestawy znaków komnat | 3 072 | castle 123/127 glifów, lab, hangar |
| Dane świata (`rooms_compile.py`) | ~5 080 | obiekty 1939, komnaty 1542, animacje 1248, wrogowie 280, style/teleporty 71 |
| Sprite'y bohatera | 1 642 | 62 płaszczyzny × 24 linie + metadane 154 B |
| Silnik gry | ~12 600 | `hero` 2802, `room` 2639, `enemies` 1744, `bullets` 1223, `anim` 838, `game` 796, `dli` 723, … |
| **Razem XEX** | **34 602** | |

### 3.2. Bufory runtime (`$1000..$1FFF`, 3015 B)

| Zakres | Zawartość |
| --- | --- |
| `$1000..$13BF` | `SCREEN_VRAM` (960 B, ANTIC 4) |
| `$13C0..$13FF` | linia statusu (40 B) + 24 B zmiennych |
| `$1400..$143F` | **64 B wolne** (dawniej display listy tytułu) |
| `$1440..$149B` | `room_dlist`, style wierszy, bitmapa znajdziek |
| `$14E0..$165A` | animacje, bufor naprawy prostokątów, wrogowie, pociski |
| `$165B..$16FF` | **165 B wolne** |
| `$1700..$17EF` | mapy blokowania i drabin (2 × 120 B) |
| `$17F0..$1AFF` | **784 B wolne** (w tym 768 B nieużywanego obszaru PMG) |
| `$1B00..$1FFF` | PMG: pociski, P0/P1 bohater, P2/P3 wrogowie |

### 3.3. Strona zerowa

Gra używa ~120 adresów z `$80..$FF`; część (`$8E..$97`) jest współdzielona
między scenami. Rezerwy praktycznie nie ma, ale też nie jest wąskim gardłem —
kolejne zmienne można trzymać w wolnych bajtach `$1400..$143F` / `$165B..$16FF`.

## 4. Wdrożona optymalizacja: blok runtime przeniesiony do `$1000..$1FFF`

Co się zmieniło:

- `main.asm`: wszystkie stałe adresy bloku runtime przesunięte o `-$2000`
  (`SCREEN_VRAM = $1000`, `PMG_BASE = $1800`, itd.). Wszystkie istniejące
  strażniki `.error` zostały zachowane.
- Player POKEY i muzyka tytułowa nie mają już osobnego `org $5000` — płyną dalej
  w segmencie `$2000` (kończy się teraz na `$3B66`).
- `scripts/compile_title_screen.py`: display listy tytułu i gry nie są już pod
  sztywnym `org $3400`. Płyną w segmencie `$2000`, z `.align $0400` tylko wtedy,
  gdy nie zmieściłyby się w bieżącej stronie 1 KB, i z `.error`, gdyby przekroczyły
  granicę 1 KB (wymóg ANTIC-a). Dodatkowy strażnik pilnuje, by segment nie
  wszedł na charsety tytułu (`$4000`).
- Dane i silnik gry zaczynają się od `org $5000` zamiast `$6000`.
- `main` ustawia `COLDST = 1`: bufor runtime nadpisuje DOS/loader, który był
  w tym miejscu, więc RESET robi zimny start zamiast skoku do zniszczonego DOS-u.
- `scripts/report_free_ram.py` liczy teraz pamięć od `$1000`.
- Nowe testy `tests/test_memory_layout.py`: blok runtime leży w `$1000..$1FFF`,
  żaden segment XEX nie ładuje się poniżej `$2000`, PMBASE jest wyrównany do 2 KB,
  ekran nie przekracza granicy 4 KB, display listy mieszczą się w jednej stronie
  1 KB, `main` zaczyna się od ustawienia `COLDST`.

Dlaczego to bezpieczne:

- Żaden segment XEX nie ładuje się poniżej `$2000`, więc DOS lub loader mogą
  w trakcie wczytywania zajmować `$0700..$1FFF` jak dotychczas. Bufor jest
  zapisywany dopiero po skoku do `RUNAD`.
- Gra nie używa DOS-u ani CIO po starcie (tylko przerwania OS: `SETVBV`,
  `XITVBV`), więc nadpisanie DOS-u niczego nie psuje.

Do sprawdzenia u Ciebie (nie mam AltirraSDL):

- `make run` i przejście: tytuł → intro → gra (zmiana komnat, strzały, wrogowie)
  → game over / zwycięstwo → powrót do tytułu.
- Wczytanie z DOS-u (np. DOS 2.5 / MyDOS z ATR) oraz bezpośrednio jako XEX.
- RESET w trakcie gry powinien zrestartować komputer (zimny start).

## 4b. Wdrożona optymalizacja: pakowanie LZB zasobów scen

Zasoby używane tylko przez jedną scenę są w XEX spakowane i rozpakowywane przy
wejściu do sceny do bufora `$0800..$0FFF` (tylko runtime, jak blok `$1000..$1FFF`):

| Zasób | Surowo | Spakowane | Bufor | Kiedy rozpakowywany |
| --- | ---: | ---: | --- | --- |
| Charsety tytułu 0 i 1 | 2048 B | 1242 B | `$0800..$0FFF` | `title_enter` (za każdym razem) |
| Charset ekranu zwycięstwa | 1024 B | 453 B | `$0800..$0BFF` | `gameover_success_enter` |
| Muzyka zwycięstwa | 836 B | 398 B | `$0C00..$0F43` | `gameover_success_enter` |
| **Razem** | 3908 B | 2093 B | | dekompresor 106 B |

- Format LZB (`scripts/lzb.py`, dekompresor `lib/lzb.asm`): LZSS z bitami flag,
  literał 9 bitów, dopasowanie 12 bitów (offset 1..255, długość 2..9),
  optymalny parser. Prostszy od ZX0 / LZ4, ale na tych danych traci do zlib
  tylko ok. 10–15%.
- Czas rozpakowania (py65, PAL ~1,77 MHz, przy wyłączonym DMA): charsety tytułu
  ~86 ms, ekran zwycięstwa ~73 ms. Ekran i tak jest wtedy wygaszony.
- Muzyka zwycięstwa ma bezwzględne wskaźniki, więc jest asemblowana osobno pod
  adres bufora (`gen/gameover_success_music_reloc.asm`, `opt h-`) i dopiero
  wtedy pakowana.
- Charset 2 tytułu zostaje na stałe w pamięci (font intro, game over i paska
  statusu).
- Obraz XEX zaczyna się teraz od wyrównanych do 1 KB charsetów (komnaty, potem
  charset 2 tytułu) pod `$2000`, więc wyrównanie nie kosztuje już ani bajtu.
  Wcześniejsze stałe `org $4000` / `org $5000` zniknęły; całość to jeden
  płynący segment z kilkoma `.align`.
- Testy: `tests/test_lzb.py` (round-trip w Pythonie i porównanie dekompresora
  6502 z Pythonem), `tests/test_gameover_success.py` (zawartość bufora po
  wejściu do sceny i odtworzenie charsetów tytułu po powrocie).

Muzyka tytułowa (1619 B → ~720 B) **nie** jest spakowana: ekran tytułowy zajmuje
już cały bufor `$0800..$0FFF` charsetami, a drugi wolny blok tej wielkości
wymagałby nadpisywania zmiennych gry w `$1400..$17FF` (patrz pozycja C poniżej).

## 5. Dalsze możliwości (niewdrożone) — od najlepszego stosunku zysku do kosztu

| # | Pomysł | Szac. zysk | Koszt / ryzyko |
| --- | --- | ---: | --- |
| A | ~~Charsety 0/1 tytułu~~ | — | **Zrobione** (sekcja 4b, −806 B) |
| B | ~~Charset ekranu zwycięstwa~~; mapa ekranu zwycięstwa LZB zamiast RLE (798 B → ~760 B, rozpakowanie wprost do `SCREEN_VRAM`) | ~40 B | Niski, ale zysk znikomy |
| C | ~~Muzyka zwycięstwa~~; **muzyka tytułowa** (1619 B → ~720 B) do `$1400..$17FF` podczas ekranu tytułowego | ~900 B | Średni: trzeba najpierw potwierdzić, że `game_enter` inicjalizuje wszystkie zmienne w `$1400..$17FF`, a utwór musiałby się zmieścić w ~1 KB lub zostać podzielony |
| D | **Lustrzane odbicie sprite'ów bohatera** w locie (zestawy „left” = odbicie „right”: 13 klatek × 2 płaszczyzny × 24 B = 624 B), tablica odwracania bitów 256 B generowana przy starcie w `$0700..` | ~550 B | Niski–średni; tylko jeśli grafika lewa/prawa jest rzeczywiście symetryczna |
| E | **RAM pod OS ROM** (`$C000..$CFFF` + `$D800..$FFFF` = 14 KB) przez `PORTB` | do 14 KB | Wysoki: własne handlery NMI/IRQ zamiast `SETVBV`/`XITVBV`, brak dostępu do OS; duża zmiana architektury, którą warto zrobić dopiero gdy zabraknie miejsca mimo A–D |
| F | Przegląd kodu `dli.asm` (723 B), `hero.asm` (2.8 KB), `room.asm` (2.6 KB) pod kątem powielonych fragmentów | 100–500 B | Wysoki nakład pracy, niewielki i niepewny zysk |
| G | Usunięcie `.align $40` przed danymi ekranu zwycięstwa (obecnie 27 B dziury) | ~27 B | Niski, ale trzeba sprawdzić, czy DL nie przetnie granicy 1 KB |

Uwagi:

- Bufor `$0800..$0FFF` jest wolny tylko poza rozgrywką, więc nadaje się
  wyłącznie na zasoby scen tytułu / intro / zakończenia. W czasie gry można go
  wykorzystać na bufory runtime (np. tablicę odbić z pozycji D).
- Pakowanie danych **rozgrywki** (charsety komnat, obiekty) nie daje zysku bez
  dodatkowego bufora: rozpakowana kopia musi być w pamięci przez całą grę, więc
  oszczędność zjada miejsce na bufor.
- Pamięć pod OS ROM to jedyna droga do naprawdę dużej rezerwy (14 KB). Obecna
  zasada z `.agents/AGENTS.md` („OS ROM stays enabled”) to wyklucza — to decyzja
  architektoniczna, nie optymalizacja.

## 6. Jak odtworzyć pomiary

```bash
make all            # buduje, testuje, uruchamia check_memory i free_ram
python scripts/report_free_ram.py funky_koval.xex --min-gap 64
```
