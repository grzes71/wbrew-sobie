# Funky Koval Wrew Sobie --- mechanika gry

> Dokument opisuje uzgodnione założenia rozgrywki oraz ograniczenia
> techniczne wersji na Atari 8-bit.\
> Priorytetem jest prosta, przewidywalna mechanika, możliwa do wykonania
> na standardowym Atari 800XL / 65XE z 64 KB RAM.

## 1. Założenia projektu

Gra jest przygodową grą akcji z eksploracją pomieszczeń, elementami
skradania, kluczami, zamkniętymi drzwiami i przeciwnikami.

Projektujemy ją z myślą o najprostszym standardowym Atari 800XL / 65XE:

-   procesor MOS 6502,
-   64 KB RAM,
-   standardowy układ ANTIC/GTIA/POKEY,
-   bez rozszerzeń pamięci,
-   bez VBXE,
-   bez kartridża i dodatkowego sprzętu.

Nie zakładamy możliwości wykorzystania zasobów dostępnych wyłącznie na
rozszerzonych konfiguracjach Atari.

**Główna zasada projektowa:** mechanika i poziomy mają być interesujące
dzięki rozmieszczeniu pomieszczeń, przeszkód, drzwi i przeciwników, a
nie dzięki skomplikowanej fizyce, rozbudowanej sztucznej inteligencji
czy dużej liczbie obiektów.

## 2. Struktura świata

### 2.1. Warstwy świata (Layers)

Świat gry składa się z kilku niezależnych warstw. Przykładowo mogą
istnieć trzy warstwy, ale ich ostateczna liczba nie jest jeszcze
ustalona.

Każda warstwa posiada własną mapę pomieszczeń. Warstwy są odrębnymi
obszarami świata, a nie kolejnymi piętrami tego samego budynku.

Przejście pomiędzy warstwami odbywa się przez drzwi (połączenia
teleportowe, patrz 2.5).

### 2.2. Pomieszczenia (Rooms)

-   Każde pomieszczenie ma identyczne, z góry ustalone wymiary.
-   Pomieszczenia są rozmieszczone na siatce, np. 4 kolumny × 5 wierszy.
-   Nie wszystkie pola siatki muszą zawierać pomieszczenie.
-   Każde pomieszczenie może mieć własny układ przejść, platform,
    drabin, przeciwników i przedmiotów.
-   Poziomy powinny być projektowane z użyciem niewielkiego zestawu
    powtarzalnych elementów.

Pomieszczenia nie muszą być połączone ze wszystkimi sąsiadującymi polami
siatki. Połączenia są określane jawnie.

### 2.3. Przejścia między pomieszczeniami

Kiedy Koval wychodzi poza krawędź pomieszczenia, gra ładuje kolejne
pomieszczenie i umieszcza postać przy przeciwległej krawędzi:

  Wyjście z bieżącego pomieszczenia   Wejście do następnego
  ----------------------------------- -----------------------
  Prawo (`walk`/`jump`/`fall`)        Lewa krawędź (`x = 0`)
  Lewo (`walk`/`jump`/`fall`)         Prawa krawędź (`x = 152`)
  Góra (tylko po drabinie)            Dolna krawędź (`y = 205`)
  Dół (tylko po drabinie)             Górna krawędź (`y = 37`)

-   **Przejścia poziome (lewo / prawo):** wysokość (`Y`), stan (chodzenie,
    skok lub spadanie), prędkość pozioma, zwrot i faza animacji (liczniki
    skoku/spadania) są zachowywane po przejściu. Po wejściu do nowego
    pomieszczenia stosowane jest normalne sprawdzanie podłoża (lądowanie
    lub przejście w spadanie).
-   **Przejścia pionowe (góra / dół):** możliwe są wyłącznie podczas
    wspinania po drabinie (`NA_DRABINIE`) i wymagają obecności drabiny
    przy odpowiedniej krawędzi w pokoju docelowym (stan drabiny zostaje
    zachowany). Zwykłe spadanie poza dolną krawędź ekranu **zawsze kończy
    grę** (`Game Over`), nawet gdy istnieje sąsiad poniżej.
-   **Brak sąsiada lub zablokowany cel:** gdy sąsiednie pomieszczenie nie
    istnieje (`0`) albo prostokąt ciała Kovala koliduje w docelowym miejscu
    z obiektem `blockable` (lub przy wejściu pionowym brakuje drabiny),
    przejście jest odrzucane --- Koval zatrzymuje się przy krawędzi jak przy
    ścianie, bez migotania ekranu.
-   Połączenia są określane jawnie na siatce `pos` i mogą być
    jednokierunkowe lub nieobecne.
-   Zwykłe przejścia przez krawędzie pomieszczeń nie wymagają kluczy i są
    całkowicie niezależne od przejść przez drzwi (teleportów, patrz 2.5).
    Sąsiedztwo na siatce nie wyznacza celu teleportu, a teleporty nie
    zmieniają połączeń na siatce.

### 2.4. Piętra w pomieszczeniu (Floors)

Jedno pomieszczenie może zawierać kilka poziomów, pomiędzy którymi Koval
przemieszcza się za pomocą prostych elementów:

-   drabin,
-   lin,
-   wind.

Piętra są częścią jednego pomieszczenia. Nie należy ich mylić z
warstwami świata.

Mechanika przemieszczania się między piętrami powinna być prosta i
oparta na wyraźnie oznaczonych punktach wejścia/wyjścia. Nie zakładamy
realistycznej fizyki wspinania, bezwładności ani skomplikowanych
kolizji.

### 2.5. Drzwi i przejścia między warstwami

> **Stan bieżący:** teleporty, klucze i drzwi opisane poniżej są
> założeniami projektowymi; według `docs/rooms-data-format.md` teleporty
> nie są jeszcze zaimplementowane w silniku, a `TELEPORT_COUNT` jest tam
> opisany jako `0..255` --- docelowo limit wynosi `4` (patrz 2.5.1).

W grze istnieją dwa niezależne mechanizmy przemieszczania się między
pomieszczeniami:

  Mechanizm                  Zwykłe przejście (2.3)         Przejście przez drzwi (teleport)
  -------------------------- ------------------------------ ----------------------------------
  Definicja                  Jawne połączenia na siatce     Jawne połączenia dwóch drzwi w
                             pomieszczeń (`pos`)            `rooms.yaml`
  Wyzwolenie                 Wyjście poza krawędź ekranu    Wciśnięcie `Góra` w obszarze
                                                            interakcji drzwi
  Kierunek                   Może być jednokierunkowe lub   Dwukierunkowe po otwarciu
                             nieobecne
  Klucz                      Nigdy niewymagany              Wymagany, dopóki połączenie jest
                                                            `CLOSED`
  Zasięg                     Sąsiednie pole siatki w tej    Dowolne pomieszczenie w dowolnej
                             samej warstwie                 warstwie (wyjątkowo to samo)

Mechanizmów nie należy łączyć: cel teleportu nigdy nie wynika ze
współrzędnych na siatce ani z sąsiedztwa pomieszczeń.

#### 2.5.1. Drzwi (endpointy) i teleporty

-   **Drzwi (endpoint):** fizyczne/logiczne wejście umieszczone w
    konkretnym pomieszczeniu. Drzwi mogą znajdować się w dowolnym
    pomieszczeniu i na dowolnym piętrze.
-   **Teleport:** logiczne połączenie łączące **dokładnie dwa** endpointy
    drzwi.
-   **ID drzwi:** identyfikuje połączenie teleportowe i wyznacza jego
    wspólny stan (zamknięte/otwarte). ID wynika z tagów obiektu drzwi w
    `rooms.yaml`: obiekt drzwi ma tag `door` oraz tag numeryczny `'1'` ..
    `'4'`, który jest ID teleportu.

Zasady:

-   Połączenia teleportowe definiuje `rooms.yaml` --- jest to jedyne
    autorytatywne źródło informacji o tym, które dwa endpointy są ze sobą
    połączone (format danych: `docs/rooms-data-format.md`).
-   Oba endpointy jednego teleportu wskazują obiekty drzwi o identycznych
    tagach (`door` == `door` oraz ten sam tag numeryczny, np. `'1'` ==
    `'1'`). Zgodność tagów paruje endpointy i wyznacza ID teleportu.
-   Zwykle oba endpointy leżą w dwóch różnych pomieszczeniach, także w
    różnych warstwach świata. Rzadkim, dozwolonym wyjątkiem są oba
    endpointy w tym samym pomieszczeniu.
-   Pozycja pomieszczenia docelowego nie musi odpowiadać pozycji
    pomieszczenia źródłowego na siatce.
-   Gra obsługuje maksymalnie **cztery globalne logiczne połączenia
    teleportowe** o ID `1`--`4` (`TELEPORT_COUNT <= 4`). Limit dotyczy
    połączeń, a nie fizycznych drzwi: przy wykorzystaniu wszystkich
    czterech połączeń istnieje do ośmiu endpointów.
-   ID są globalne dla całej gry (nie lokalne dla pomieszczenia ani
    warstwy). Oba endpointy tego samego teleportu mają jedno wspólne ID i
    jeden wspólny stan --- endpointy nie mają niezależnych stanów.
-   Po otwarciu połączenie jest dwukierunkowe: wejście w dowolny endpoint
    przenosi Kovala do drugiego endpointu tego samego teleportu.

#### 2.5.2. Stany drzwi

Połączenie teleportowe ma dokładnie dwa stany: `CLOSED` i `OPEN`.

-   Wszystkie połączenia na początku gry są w stanie `CLOSED`.
-   Połączenie `N` otwiera wyłącznie klucz `N` (patrz 7.1).
-   Otwarte połączenie pozostaje `OPEN` na stałe do końca bieżącej
    rozgrywki; drzwi nie mogą zostać ponownie zamknięte.
-   Stan połączeń (podobnie jak ekwipunek kluczy) jest globalny i
    zachowywany przy przechodzeniu między pomieszczeniami i warstwami
    (reprezentacja w pamięci: 8.2).
-   **Grafika drzwi odzwierciedla dostępność/stan połączenia:** obiekt drzwi
    zamkniętych i otwartych tworzą parę wariantów powiązanych
    właściwością `alternative` w `rooms.yaml`. Drzwi są przełączane z
    wariantu zamkniętego na wariant alternatywny (`alternative`) **od razu
    po zdobyciu pasującego klucza** (`hero_keys`) lub otwarciu teleportu
    (`opened_doors`), w tym natychmiast na ekranie, jeśli klucz został
    zebrany w tej samej komnacie co drzwi. Oba endpointy tego samego
    teleportu zawsze pokazują ten sam wariant wizualny.

#### 2.5.3. Obszar interakcji drzwi

Każdy endpoint ma przypisany logiczny obszar interakcji, z którego gracz
może zainicjować przejście. Obszar jest związany z konkretnym endpointem,
a więc z jego połączeniem teleportowym.

-   Drzwi nie są obiektem kolizyjnym --- nie zatrzymują Kovala; może on
    swobodnie przechodzić przez wizualny obszar drzwi, także zamkniętych.
-   Samo wejście w obszar interakcji lub stanie w nim **nie** wyzwala
    przejścia.
-   Dokładne wymiary, współrzędne i kształt obszarów interakcji są
    szczegółem implementacji i projektu poziomów i zostaną ustalone
    osobno.

#### 2.5.4. Przejście przez drzwi

Przejście wymaga świadomego wciśnięcia joysticka **`Góra`**; `FIRE` nie
jest do tego potrzebny. W obszarze interakcji drzwi próba przejścia ma
priorytet nad wchodzeniem po drabinie i skokiem (patrz 3.1).

1.  Koval normalnie podchodzi do drzwi.
2.  Gdy znajduje się w obszarze interakcji, próbę przejścia uruchamia
    wyłącznie **świeże, samodzielne** wciśnięcie `Góra` (poprzednia
    klatka bez `Góra`, bez `Lewo`/`Prawo`) na podłożu, tj. poza stanami
    skoku, spadania i `NA_DRABINIE`:
    -   `Góra+Lewo` / `Góra+Prawo` nigdy nie uruchamia próby przejścia ---
        działa jak dotychczas (skok ukośny, 3.3);
    -   `Góra` podczas skoku, spadania lub wspinaczki po drabinie zachowuje
        dotychczasowe działanie (np. chwycenie drabiny w locie, wspinanie)
        i nie uruchamia interakcji z drzwiami;
    -   przytrzymane (nieświeże) `Góra` na podłożu w obszarze interakcji
        nie uruchamia próby przejścia ani skoku pionowego czy wchodzenia na
        drabinę.
3.  Gra ustala połączenie teleportowe przypisane do tego endpointu i
    sprawdza jego stan:
    -   `OPEN` --- Koval jest natychmiast przenoszony do drugiego
        endpointu;
    -   `CLOSED` i Koval ma pasujący klucz --- połączenie zmienia stan na
        `OPEN` (klucz nie jest zużywany), a Koval jest natychmiast
        przenoszony do drugiego endpointu;
    -   `CLOSED` i brak pasującego klucza --- przejście jest odrzucane,
        Koval pozostaje w bieżącym pomieszczeniu.
4.  Odrzucona próba nie zatrzymuje Kovala, nie zmienia jego pozycji, nie
    zadaje obrażeń, niczego nie zużywa i nie powoduje żadnej kary.
5.  Przytrzymanie `Góra` po udanym przejściu nie wywołuje kolejnych
    przejść --- każde następne przejście wymaga nowego, świadomego
    wciśnięcia `Góra`.

**Pojawienie się w drzwiach docelowych.** Po udanym przejściu Koval
pojawia się w pozycji docelowego endpointu. Pozycja jest wyznaczana
wyłącznie przez endpoint docelowy, a nie przez pozycję Kovala przed
teleportacją. Koval przybywa w stanie neutralnym (stanie) --- bez
przenoszenia prędkości ruchu, skoku ani spadania z poprzedniego
pomieszczenia (w odróżnieniu od przejść poziomych z 2.3).

## 3. Koval --- poruszanie się

Koval porusza się po pomieszczeniach i pomiędzy ich piętrami.

Sterowanie i animacje powinny być ograniczone do niezbędnego zestawu
stanów, np.:

-   stanie,
-   ruch w lewo,
-   ruch w prawo,
-   kucanie w lewo,
-   kucanie w prawo,
-   skok w lewo,
-   skok w prawo,
-   wspinanie (wchodzenie i schodzenie po drabinie),
-   strzelanie.

Nie zakładamy rozbudowanego modelu fizyki. Ruch powinien być oparty na
prostych współrzędnych i sprawdzaniu kolizji z otoczeniem.

Kierunek, w którym zwrócony jest Koval, ma znaczenie dla strzelania.

### 3.1. Sterowanie (joystick)

  Wejście                    Działanie
  -------------------------- ------------------------------------------------
  Lewo / Prawo               Chodzenie w danym kierunku (zmiana zwrotu)
  Dół ("do tyłu")            Kucanie; na drabinie --- schodzenie
  Góra ("do przodu")         Na podłożu w obszarze interakcji drzwi ---
                             próba przejścia przez drzwi (tylko świeże,
                             samodzielne `Góra`, priorytet nad drabiną i
                             skokiem, patrz 2.5.4); poza nim: na drabinie za
                             Kovalem --- wchodzenie; w przeciwnym razie
                             (świeże wciśnięcie) --- skok pionowy w miejscu
  Fire                       Na twardym podłożu (stanie/chód, bez drabiny pod
                             stopami) i z amunicją (`hero_ammo > 0`) ---
                             jednorazowa animacja strzału (`shoot-right` /
                             `shoot-left`), zużycie 1 naboju oraz krótki
                             dźwięk wystrzału (POKEY CH4); przy braku amunicji
                             (0) wciśnięcie `FIRE` na podłożu nie daje żadnego
                             efektu (brak animacji, brak dźwięku, normalna
                             obsługa ruchu trwa dalej); na drabinie --- skok z
                             drabiny (niezależnie od amunicji, bez dźwięku
                             strzału); ignorowany (bez animacji i bez dźwięku)
                             podczas kucania, skoku, spadania, wspinaczki i w
                             trakcie animacji strzału. `FIRE` nie służy do
                             przechodzenia przez drzwi.
  START / SELECT (konsola)   Tymczasowe wyjścia debugowe z gry: `START` →
                             `STATE_GAME_OVER_SUCCESS`, `SELECT` →
                             `STATE_GAME_OVER_FAILURE` (wymagają świeżego
                             wciśnięcia w grze).
  Skok                       Skok w lewo / w prawo (`Góra+Lewo` / `Góra+Prawo`)
                             lub skok pionowy w miejscu (świeże `Góra` bez
                             drabiny za Kovalem, poza obszarem interakcji
                             drzwi)

Kontekstowe działanie `Góra` (w kolejności priorytetu):

  Sytuacja Kovala                                  Działanie `Góra`
  ------------------------------------------------ ------------------------------
  Na podłożu w obszarze interakcji drzwi           Próba przejścia przez teleport
  (świeże, samodzielne `Góra`)
  Poza obszarem drzwi, z drabiną za Kovalem        Wchodzenie po drabinie (3.4)
  Poza obszarem drzwi, bez drabiny za Kovalem      Skok wg istniejących zasad (3.3)

Na podłożu w obszarze interakcji drzwi próba przejścia ma pierwszeństwo
przed skokiem pionowym i wchodzeniem po drabinie. Interakcji z drzwiami
nie uruchamiają: `Góra+Lewo`/`Góra+Prawo` (zawsze skok ukośny) ani
`Góra` w stanach skoku, spadania i `NA_DRABINIE` (dotychczasowe
działanie). Pozostałe kierunki (`Lewo`, `Prawo`, `Dół`) oraz `FIRE`
działają bez zmian.

Dokładne mapowanie przycisków (skok, strzał) wynika z implementacji
sterowania w silniku i powinno być aktualizowane razem z kodem.

### 3.2. Ruch po podłożu

-   Obiekty **blockable** stanowią podłoże i ściany --- Koval nie może
    przez nie przechodzić.
-   Gdy pod stopami Kovala nie ma podłoża (ani drabiny), Koval spada.
    Wylądowanie po spadku wyższym niż **4 komórki** (`HERO_FALL_SAFE_SCANLINES = 32`
    linii skanowania) odbiera energię proporcjonalnie do nadmiarowej wysokości
    (`HERO_FALL_DMG_PER_CELL = 5` pkt za każde pełne 8 linii powyżej 32); zwykłe
    skoki (`HERO_JUMP_HEIGHT = 27 < 32`) oraz krótkie zeskokki nigdy nie zadają
    obrażeń (szczegóły w §6).
-   Kucanie jest możliwe tylko na podłożu.
-   Podczas chodzenia po podłożu na klatkach kontaktu stopy z ziemią
    odtwarzany jest cichy dźwięk kroków (POKEY CH2); w pozostałych
    stanach (stanie, kucanie, strzał, skok, spadanie, drabina,
    zablokowanie o ścianę lub krawędź) dźwięk kroków nie gra.

### 3.3. Skok

-   Skok jest możliwy w lewo, w prawo (`Góra+Lewo` / `Góra+Prawo`) oraz
    pionowo w miejscu (czyste, świeże wciśnięcie `Góra` na podłożu, gdy
    za Kovalem nie ma drabiny).
-   Skok pionowy przez samodzielne `Góra` jest możliwy wyłącznie **poza
    obszarem interakcji drzwi**; w obszarze interakcji samodzielne `Góra`
    na podłożu oznacza próbę przejścia przez drzwi (2.5.4) i nie
    uruchamia skoku. Skoki ukośne (`Góra+Lewo`/`Góra+Prawo`) działają
    także w obszarze drzwi, a `Góra` w trakcie skoku i spadania zachowuje
    dotychczasowe działanie. Fizyka skoku, cooldown i zasady kolizji
    pozostają bez zmian.
-   Skok pionowy w miejscu zachowuje bieżący zwrot i współrzędną `X`,
    używa tych samych klatek animacji (`HERO_JUMP_RIGHT` /
    `HERO_JUMP_LEFT`) i tej samej krzywej balistycznej (`27` linii
    skanowania, zatrzymanie na górnej krawędzi ekranu bez wyzwalania
    `ROOM_EDGE_UP`). Wymaga: (1) świeżego naciśnięcia `Góra` (poprzednia
    klatka z puszczoną górą, więc wejście po drabinie na najwyższy szczebel
    ani trzymanie `Góra` po lądowaniu nie powoduje samoczynnego podskoku)
    oraz (2) **wolnej przestrzeni nad głową na co najmniej `3` pełne wiersze**
    (`HERO_VJUMP_HEADROOM_ROWS = HERO_JUMP_HEIGHT / 8 = 3` wiersze = `24`
    linie skanowania powyżej głowy Kovala nad kolumnami jego obrysu — obiekty
    `non-blockable` i drabiny nie blokują; dopuszczalne jest lekkie uderzenie
    głową w sufit na ostatnie `< 8` linii łuku, obecnie `3` linie, z miękkim
    zatrzymaniem pod sufitem i przejściem do spadania w `hero_update_jump`).
    Jeżeli w tych `3` wierszach znajduje się obiekt `blockable`, wciśnięcie
    `Góra` nie robi nic (brak skoku, dźwięku, cooldownu i buforowania). Górna
    krawędź ekranu (wiersze powyżej wiersza `0`) nie jest przeszkodą — skok
    pionowy przy górze ekranu pozostaje dozwolony i zaciska się na
    `HERO_MIN_PMG_Y`. Skoki ukośne (`Góra+Lewo`/`Góra+Prawo`) oraz skok `FIRE`
    z drabiny nie wymagają `3`-wierszowego zapasu (mogą odbić się od sufitu
    niżej w locie), ale **żaden skok nie może wystartować**, gdy Koval stoi
    wyrównany do granicy wiersza (`(zp_hero_y - PLAYFIELD_TOP_PMG_Y) & 7 == 0`) a komórka `blockable`
    leży bezpośrednio nad jego głową (`head_row - 1` nad kolumnami obrysu):
    wtedy `Góra+Lewo`/`Góra+Prawo` zamienia się w zwykły chód, a `FIRE` na
    drabinie jest ignorowane (bez dźwięku, cooldownu i strzału). Gdy Koval
    wisi na drabinie pomiędzy granicami wierszy (niewyrównane `Y`), skok
    `FIRE` nadal startuje, ponieważ ma wolną przestrzeń na uniesienie przed
    wejściem w wyższy wiersz.
-   Po skoku Koval wraca do normalnej fizyki i ląduje na podłożu
    blockable albo na drabinie (patrz 3.4).
-   **Przerwa między skokami (cooldown):** po każdym skoku (ukośnym,
    pionowym w miejscu oraz skoku z drabiny przez `FIRE`) Koval musi
    spędzić co najmniej **1 sekundę (50 klatek PAL)** na podłożu lub na
    drabinie zanim będzie mógł wykonać kolejny skok. Licznik jest
    zamrożony w powietrzu (`SKOK`, `SPADANIE`) i odlicza wyłącznie w
    stanach naziemnych oraz na drabinie; zwykłe zejście z krawędzi i
    spadanie nie uruchamia ani nie blokuje pauzy, a przejścia między
    pokojami zachowują jej pozostały czas. W trakcie trwania przerwy:
    `Góra+Lewo`/`Góra+Prawo` działa jak zwykłe chodzenie w danym
    kierunku (po wygaśnięciu licznika przytrzymane klawisze uruchamiają
    kolejny skok), czyste `Góra` (bez drabiny, poza obszarem interakcji
    drzwi) jest ignorowane bez buforowania, a `FIRE` na drabinie jest
    ignorowane (nie wywołuje
    strzału, nie kończy stanu drabiny i nie przerywa wspinaczki).
-   Każde faktyczne rozpoczęcie skoku (ukośnego, pionowego w miejscu lub z
    drabiny przez `FIRE`) odtwarza krótki dźwięk skoku (POKEY CH1);
    pozostałe stany (lądowanie, zwykłe spadanie, złapanie drabiny w
    locie, zignorowana próba skoku) są bezgłośne. Pozostałe zasady
    skoku bez zmian.
-   *Znane ograniczenie:* przy jednoczesnym wychyleniu `Góra` i
    `Lewo`/`Prawo` z opóźnieniem o 1 klatkę pierwsza klatka z samym
    `Góra` może uruchomić skok pionowy zamiast ukośnego.

### 3.4. Drabiny

Drabina to obiekt **non-blockable** oznaczony tagiem `ladder`.

**Chodzenie.** Gdy drabina znajduje się pod stopami Kovala, zachowuje
się jak obiekt blockable: Koval może po niej normalnie chodzić
lewo/prawo, bez spadania.

**Schodzenie.**

-   Gdy Koval stoi na drabinie i wciśnięty jest joystick "do tyłu"
    (dół), zaczyna schodzić --- dopóki joystick jest wciśnięty.
    Puszczenie joysticka zatrzymuje go na bieżącym szczeblu.
-   W trakcie schodzenia Koval może poruszać się lewo/prawo, ale tylko w
    obrębie kolumn drabiny.
-   Gdy jego stopy znajdą się pod dolnym końcem drabiny (tam zwykle
    znajduje się obiekt blockable), Koval normalnie na nim staje i wraca
    do zwykłej fizyki.

**Wchodzenie.**

-   Gdy Koval stoi, a drabina znajduje się "za nim" (nakłada się na jego
    pozycję), wciśnięcie joysticka "do przodu" (góra) rozpoczyna
    wspinaczkę --- dopóki joystick jest wciśnięty.
-   Rozpoczęcie wspinaczki z podłoża przez `Góra` jest obsługiwane
    wyłącznie poza obszarem interakcji drzwi; w obszarze interakcji
    samodzielne `Góra` na podłożu oznacza próbę przejścia przez drzwi
    (2.5.4). W stanie `NA_DRABINIE` (oraz przy chwytaniu drabiny w locie)
    `Góra` zawsze działa jak dotychczas i nie uruchamia interakcji z
    drzwiami. Pozostałe zasady drabin bez zmian.
-   Po dotarciu na najwyższy szczebel Koval może tam normalnie stanąć i
    poruszać się lewo/prawo tak, jakby szczebel był obiektem blockable.

**Skok z drabiny i na drabinę.**

-   Wciśnięcie `FIRE` podczas stania lub wspinania/schodzenia na drabinie
    kończy stan drabiny i uruchamia zwykły skok (zgodnie z trzymanym
    kierunkiem lewo/prawo lub bieżącym zwrotem).
-   Skok na drabinę jest dozwolony: podczas opadania ze skoku (lub
    zwykłego spadania) Koval może wylądować na szczeblu drabiny (jak na
    obiekcie blockable), a po klatce startowej skoku w locie czyste
    wychylenie joysticka „do przodu" (góra) chwyta drabinę nakładającą
    się na ciało Kovala (`NA_DRABINIE`). Skoki ukośne (`góra+lewo` /
    `góra+prawo`) przelatują swobodnie przez drabiny podczas wznoszenia.

**Stany.** W trakcie wspinania grawitacja jest wyłączona. Model
stanów: `NORMAL ↔ NA_DRABINIE (stanie / wspinanie / schodzenie) ↔ SKOK`.

## 4. Broń i amunicja

> **Stan bieżący (pociski M0/M1, kolizje i usuwanie przeciwników):** w pełni zaimplementowano strzelanie poziome na pociskach sprzętowych GTIA `M0`/`M1` (`engine/bullets.asm`), bramkowanie strzału amunicją (`hero_ammo > 0`), stanem życia bohatera i limitem 2 równoczesnych pocisków w locie, zużycie 1 naboju (`status_ammo_dec`), animację (`HERO_STATE_SHOOTING`) i dźwięk wystrzału (POKEY CH4), 3-etapowe rozszerzanie i przyspieszanie pocisku, zatrzymywanie na obiektach `blockable` i krawędziach ekranu (`0..159`), oraz detekcję trafień w przeciwników przez `M0PL`/`M1PL` (z rozstrzyganiem programowym i trwałym w obrębie pokoju usunięciem przeciwnika przez flagę `en_alive`).

### 4.1. Kierunek strzału

Koval może strzelać wyłącznie poziomo w kierunku swojego aktualnego zwrotu (`zp_hero_facing`: `0 = PRAWO`, `1 = LEWO`, utrzymywanego przez animacje i ostatni ruch poziomy). Nie przewiduje się strzelania w górę ani w dół.

### 4.2. Amunicja

-   Amunicja jest ograniczona.
-   Można ją znajdować w pomieszczeniach jako przedmioty do zebrania.
-   Maksymalny zapas wynosi **999 nabojów** (`HERO_AMMO_MAX = 999`, licznik 3-cyfrowy na pasku statusu).
-   Licznik amunicji ma zakres od 0 do 999 (zmienna 16-bitowa `hero_ammo_lo`/`hero_ammo_hi`); na początku gry wynosi 0.
-   Zebranie amunicji przy stanie 999 nie zwiększa zapasu.
-   Oddanie strzału zużywa jeden nabój.
-   Przy stanie 0, śmierci bohatera lub gdy oba sloty pocisków (`M0` i `M1`) są zajęte, wciśnięcie `FIRE` na podłożu nie uruchamia strzału.

Początkowa ilość amunicji (0) jest ustalona; wielkość znajdowanych zapasów definiuje atrybut `amount` w `rooms.yaml`.

> *Uwaga:* wcześniejsza wersja dokumentu zakładała limit 99 (8-bitowy); bieżąca implementacja (`engine/status.asm`) używa limitu 999 (16-bitowy).

### 4.3. Pociski (`engine/bullets.asm`, GTIA `M0` / `M1`)

-   W danym momencie w locie mogą znajdować się maksymalnie **dwa niezależne pociski Kovala** (`BULLET_MAX = 2`): slot 0 = `M0` (`COLPM0`), slot 1 = `M1` (`COLPM1`). Trzeci strzał jest blokowany aż do zwolnienia slotu.
-   `GAME_PRIOR = $21` utrzymuje bit 4 wyzerowany (tryb 5. gracza wyłączony), dzięki czemu pociski zachowują kolory bohatera (`COLPM0`/`COLPM1`) i nie wywołują kolizji `COLPF3`. `GAME_DMACTL = $3E` (włączony Missile DMA) i `GAME_GRACTL = $03` (Players + Missiles).
-   Pocisk pojawia się przy przedniej krawędzi Kovala (`BULLET_SPAWN_X_RIGHT = 8`, `BULLET_SPAWN_X_LEFT = 0`, `BULLET_SPAWN_Y_OFFSET = 7`, wysokość `BULLET_HEIGHT = 2` linie skanowania) i rośnie w 3 etapach wg przebytego dystansu (`BULLET_STAGE2_DIST = 24`, `BULLET_STAGE3_DIST = 56`):
    -   Etap 1: szerokość 2 cc (`SIZEM %00`), prędkość `BULLET_SPEED_1 = 2` cc/klatkę;
    -   Etap 2: szerokość 4 cc (`SIZEM %01`), prędkość `BULLET_SPEED_2 = 4` cc/klatkę;
    -   Etap 3: szerokość 8 cc (`SIZEM %11`), prędkość `BULLET_SPEED_3 = 6` cc/klatkę.
-   Pozycja jest śledzona przez krawędź czołową (brak przeskoku przy rozszerzaniu; `HPOSM` dla prawego = `48 + leading - width`, dla lewego = `48 + leading`).
-   Zapisy do `PMG_MISSILES` (`$3B00..$3BFF`) odbywają się wyłącznie w VBI (`bullets_vbi_blit`) metodą RMW zachowującą bity drugiego pocisku i `M2`/`M3`; ruch poziomy aktualizuje wyłącznie `HPOSM0`/`HPOSM1` i `SIZEM`.
-   Pocisk znika po wejściu w komórkę `blockable` (`room_block_map`, sprawdzane wszystkie przemiatanie kolumny i wiersze), po wyjściu poza `0..159` cc, po trafieniu przeciwnika lub przy zmianie pokoju / starcie / końcu gry / ekranie tytułowym.
-   Trafienie przeciwnika wykrywa sprzętowo `M0PL`/`M1PL` (maska `BULLET_ENEMY_COL_MASK = $0C`, odczytywane w tym samym punkcie `hazard_update` co `P0PF`/`P1PF` i `P0PL`/`P1PL` przed pojedynczym `HITCLR`), a następnie rozstrzyga programowo wobec żywych przeciwników (`en_alive == 1`, najbliższy miejscu wystrzału przy wielu trafieniach). Trafiony przeciwnik zostaje oznaczony jako martwy (`en_alive = 0`), jego `HPOSP2`/`HPOSP3` i paski w `PMG_P2`/`PMG_P3` (oba dla przeciwnika 4-kolorowego) zostają wyczyszczone; martwy przeciwnik nie rusza się, nie rysuje i nie zadaje obrażeń. Stan `en_alive` resetuje się do 1 przy ponownym wejściu do pomieszczenia.

## 5. Przeciwnicy

W pomieszczeniach występują przeciwnicy, których Koval musi unikać.
Walka jest możliwa, ale ograniczona zapasem amunicji.

### 5.1. Wytrzymałość przeciwników

Każdy przeciwnik ma parametr `HP`, określający liczbę trafień
potrzebnych do jego zniszczenia.

-   Trafienie zmniejsza `HP` przeciwnika o 1.
-   Po osiągnięciu `HP = 0` przeciwnik zostaje usunięty z pomieszczenia.
-   Przeciwnicy mogą mieć różną wytrzymałość.
-   Niektórzy przeciwnicy giną po jednym strzale, inni wymagają kilku
    trafień.

Przykładowe wartości do wykorzystania przy projektowaniu:

  Klasa przeciwnika          Przykładowe HP
  ------------------------ ----------------
  Lekki przeciwnik                        1
  Standardowy przeciwnik                  2
  Ciężki przeciwnik                       4

To przykładowa skala, a nie zamknięta lista typów przeciwników.

### 5.2. Zachowanie po zniszczeniu

Zniszczony przeciwnik po prostu znika.

-   Nie pozostawia amunicji.
-   Nie pozostawia kluczy.
-   Nie pozostawia energii ani innych bonusów.

Przedmioty do zebrania są rozmieszczane niezależnie od przeciwników.

### 5.3. Sztuczna inteligencja

Zachowanie przeciwników powinno być możliwie proste i przewidywalne.
Preferowane są niewielkie automaty stanów, np.:

-   patrolowanie ustalonego odcinka,
-   ruch pomiędzy dwoma punktami,
-   pozostawanie w miejscu i pilnowanie obszaru,
-   prosta reakcja na obecność Kovala.

Nie zakłada się zaawansowanego pathfindingu, planowania trasy, nawigacji
po całej mapie ani skomplikowanej koordynacji wielu przeciwników.

Konkretne typy przeciwników, ich zachowania i reakcje na wykrycie Kovala
pozostają do ustalenia.

## 6. Kolizje i zagrożenia

Kolizje powinny być sprawdzane prostymi metodami, np. na podstawie
prostokątnych obszarów zajmowanych przez postać, pocisk i przeciwnika.

-   **Zagrożenia `COLPF3` (piksele `%11` znaków z bitem 7):** ciągły
    kontakt pikseli Kovala (`P0PF` / `P1PF` bit 3) z obiektem `colpf3: true`
    niebędącym zbieranym przedmiotem zmniejsza energię Kovala o
    `HAZARD_DAMAGE = 2` co `HAZARD_TICK_FRAMES = 1` klatkę PAL (100 pkt/s,
    czyli 1 s od 100 do 0). Gdy energia osiągnie `0`, gra przechodzi do
    ekranu porażki (`STATE_GAME_OVER_FAILURE`).
-   **Kontakt z przeciwnikiem (`P0PL` / `P1PL` bity 2..3 = `P2`/`P3`):**
    ciągły pikselowy kontakt pikseli Kovala (`P0`/`P1`) z graczami
    przeciwników (`P2`/`P3`, maska `HAZARD_ENEMY_COL_MASK = PL_COL_P2 |
    PL_COL_P3 = $0C`) zmniejsza energię Kovala o `HAZARD_ENEMY_DAMAGE = 5`
    co `HAZARD_ENEMY_TICK_FRAMES = 1` klatkę PAL przez tę samą procedurę
    `status_energy_dec` (nasycenie na `0`, czerwone migotanie, przejście
    do `STATE_GAME_OVER_FAILURE` przy `0`). Licznik ciągłych klatek
    (`hazard_enemy_timer`) jest niezależny od `hazard_timer`, zeruje się
    przy braku kontaktu, na starcie gry (`pickups_reset`) oraz przy
    wejściu do komnaty. Jeżeli w tej samej klatce zajdzie zarówno
    zagrożenie `COLPF3`, jak i kontakt z przeciwnikiem, oba obrażenia
    sumują się. Wszystkie rejestry kolizji GTIA (`P0PF`/`P1PF` i
    `P0PL`/`P1PL`) są odczytywane w jednym punkcie na początku VBLANK
    (po wyrysowaniu całej klatki łącznie z pasmami DLI), po czym
    następuje pojedynczy zapis `HITCLR`.
-   **Obrażenia od upadku (`HERO_STATE_FALLING`):** lądowanie na podłożu
    `blockable` lub szczeblu drabiny po swobodnym spadaniu z wysokości
    przekraczającej **4 komórki** (`HERO_FALL_SAFE_SCANLINES = 32` linii
    skanowania, zawsze `> HERO_JUMP_HEIGHT = 27`) odbiera energię według wzoru
    `((dystans - 32) >> 3) * HERO_FALL_DMG_PER_CELL` (`HERO_FALL_DMG_PER_CELL = 5`
    pkt za każde pełne 8 linii powyżej progu, z nasyceniem do 255) przez
    `status_energy_dec` (czerwone migotanie, przejście do `STATE_GAME_OVER_FAILURE`
    przy `0`, bez dodatkowego dźwięku). Zwykłe skoki (pionowy i ukośny) oraz
    krótkie spadki `<= 4` komórek nigdy nie zadają obrażeń; złapanie drabiny w
    locie przerywa upadek bez obrażeń; skok z półki na niższy poziom mierzy
    dystans od wierzchołka skoku; spadek przekraczający poziomą krawędź komnaty
    zachowuje zapisaną wysokość startową.
-   **Wizualna sygnalizacja obrażeń (czerwone migotanie, bez dźwięku):**
    każde rzeczywiste zmniejszenie energii Kovala (`status_energy_dec`)
    uruchamia/przedłuża migotanie duszka na czerwono (`HERO_HURT_COLOR0 = $34`,
    `HERO_HURT_COLOR1 = $38`, OR-miks `$3C`) z półokresem
    `HERO_HURT_BLINK_FRAMES = 4` klatki PAL oraz podtrzymaniem przez
    `HERO_HURT_TAIL_FRAMES = 12` klatek po ostatnim trafieniu, po czym
    przywracane są normalne kolory (`HERO_COLOR0` / `HERO_COLOR1`). Nie
    zmienia to wartości ani tempa obrażeń.
-   **Priorytet zbierania:** zebranie przedmiotu `pickable` (także z flagą
    `colpf3: true`) ma priorytet przed zagrożeniem — w klatce zebrania
    zatrzaski kolizji GTIA (`HITCLR`) są zerowane i obrażenia nie są zadawane.
-   **Karencja po przejściu komnatowym (i przy wejściu w grę):** pierwsza
    klatka po `game_enter` lub zaakceptowanym przejściu między komnatami
    nigdy nie zadaje obrażeń — `game_update` konsumuje `hazard_grace` i czyści
    zatrzaski kolizji GTIA (`HITCLR`), jako zabezpieczenie
    (defense-in-depth). Commit przełączenia jest zsynchronizowany z VBLANK
    (`wait_frame`; ekran pozostaje wygaszony podczas przebudowy pokoju), więc
    nie powstaje klatka częściowa z przesuniętą treścią ani fantomowe
    zatrzaski `COLPF3`.

Należy ograniczyć liczbę obiektów aktywnych jednocześnie w
pomieszczeniu. Dokładny limit powinien wynikać z pomiarów wydajności i
pamięci w działającym silniku.

Szczegółowe konsekwencje kontaktu z przeciwnikiem (np. utrata energii,
życia lub powrót do punktu startowego) nie zostały jeszcze ustalone.

## 7. Przedmioty do zebrania

W pomieszczeniach mogą występować przedmioty istotne dla eksploracji, w
szczególności:

-   energia (tag `energy`, uzupełnia energię o `Amount`, maks. `100`),
-   amunicja (tag `ammo`, zwiększa zapas o `Amount`, maks. `999` na pasku),
-   klucze (patrz 7.1),
-   przedmioty bez tagów (znikają po zebraniu bez zmiany liczników).

Przedmioty są umieszczane w konkretnych miejscach pomieszczeń (z
opcjonalną wartością `Amount` per instancja; przy `repeat-x`/`repeat-y`
każda kopia jest niezależnym przedmiotem). Po zebraniu dowolnego
przedmiotu (także gdy licznik energii lub amunicji jest już na maksimum)
odtwarzany jest krótki, dwutonowy sygnał zebrania (POKEY CH3), a sam
przedmiot znika na stałe na czas bieżącej rozgrywki (zarówno z ekranu z
zachowaniem warstw tła, jak i z `room_block_map` dla obiektów
`blockable`), nie pojawia się ponownie po powrocie do pomieszczenia i
jest resetowany wyłącznie przy rozpoczęciu nowej gry (`game_enter`).

### 7.1. Klucze

-   Istnieją dokładnie cztery globalne ID kluczy: `1`, `2`, `3`, `4`.
    ID są globalne dla całej gry (nie lokalne dla pomieszczenia ani
    warstwy).
-   Klucz `N` otwiera wyłącznie połączenie teleportowe `N` (2.5).
-   Obiekt klucza w `rooms.yaml` ma tag `key` oraz tag numeryczny (np.
    `'1'`), który określa, który teleport klucz otwiera.
-   W całej grze może istnieć co najwyżej jeden fizyczny egzemplarz
    każdego klucza.
-   Klucze nie są zużywane przy otwieraniu drzwi. Zebrany klucz pozostaje
    w ekwipunku do końca bieżącej rozgrywki; ekwipunek mieści maksymalnie
    cztery klucze.

Po zebraniu klucza:

-   klucz zostaje dodany do globalnego ekwipunku;
-   fizyczny obiekt klucza znika na stałe ze swojego pomieszczenia na czas
    bieżącej rozgrywki;
-   odtwarzany jest standardowy dwutonowy sygnał zebrania (POKEY CH3);
-   odpowiedni slot ekwipunku jest natychmiast aktualizowany;
-   oba endpointy drzwi powiązane z tym kluczem są odtąd rysowane za pomocą
    obiektu `alternative` (w tym natychmiast odświeżane, jeśli znajdują się
    w bieżącym pomieszczeniu).

### 7.2. Wyświetlanie ekwipunku kluczy

-   Ekwipunek kluczy jest stale widoczny w trakcie rozgrywki.
-   Składa się z dokładnie czterech stałych slotów, po jednym dla każdego
    ID klucza.
-   Zebrany klucz jest pokazywany jako wyraźna, jasna ikona klucza z jego
    numerem; niezebrany --- jako pusty lub przyciemniony slot.
-   Ekwipunek jest globalny i nie zmienia się przy przechodzeniu między
    pomieszczeniami i warstwami; aktualizuje się natychmiast po zebraniu
    klucza.

## 8. Założenia techniczne i ograniczenia Atari

### 8.1. Grafika

Założenia robocze dla widoku pomieszczenia:

-   ANTIC 5,
-   siatka 40 kolumn × 8 wierszy znaków,
-   4 dostępne kolory.

Projekt grafiki musi respektować tę ograniczoną paletę. Nie należy
zakładać dodatkowych kolorów wynikających z rozszerzeń sprzętowych ani
efektów, które nie zostały potwierdzone w docelowym trybie graficznym.

Elementy otoczenia powinny być budowane z powtarzalnych kafelków/znaków.
Zestaw znaków i grafiki powinien być współdzielony tam, gdzie to
możliwe.

### 8.2. Pamięć

Gra musi działać w standardowych 64 KB RAM. Pamięć dostępna dla gry jest
mniejsza niż nominalne 64 KB, ponieważ część przestrzeni zajmują lub
ograniczają system operacyjny Atari, pamięć ekranu, zestawy znaków, dane
sprzętowe i kod.

Z tego powodu:

-   nie należy przechowywać w RAM całego świata i wszystkich pomieszczeń
    jednocześnie;
-   należy ładować dane aktualnego pomieszczenia, a pozostałe
    przechowywać w pamięci programu lub w innym odpowiednim obszarze
    danych;
-   dane pomieszczeń powinny być zwarte i możliwie mocno współdzielić
    definicje kafelków;
-   stan obiektów należy przechowywać w postaci małych rekordów;
-   należy unikać dynamicznej alokacji pamięci;
-   należy unikać dużych, powielonych struktur danych;
-   pamięć trzeba budżetować i mierzyć na rzeczywistym obrazie programu.

Przykładowo mapa 40 × 8 komórek zapisana jako jeden bajt na komórkę
zajmuje 320 bajtów. To nie oznacza, że każda komórka musi zawierać pełną
grafikę --- może przechowywać jedynie identyfikator znaku/kafelka z
niewielkiego współdzielonego zestawu.

**Globalny stan kluczy i drzwi.** Ekwipunek kluczy i stan otwartych
połączeń teleportowych są globalnym stanem rozgrywki i muszą być
zachowywane przy przechodzeniu między pomieszczeniami i warstwami.
Najprostsza reprezentacja to dwie 8-bitowe maski bitowe (łącznie 2
bajty RAM):

```asm
hero_keys    .byte 0
opened_doors .byte 0
```

  Bit     ID klucza / teleportu
  ------- -----------------------
  bit 0   ID 1
  bit 1   ID 2
  bit 2   ID 3
  bit 3   ID 4

Przykłady: `hero_keys = %00000101` --- Koval ma klucze 1 i 3;
`opened_doors = %00000010` --- połączenie teleportowe 2 jest `OPEN`.
Oba endpointy teleportu zawsze korzystają z tego samego bitu w
`opened_doors`.

### 8.3. Procesor i logika gry

Kod powinien być dostosowany do 8-bitowego procesora 6502:

-   proste struktury danych,
-   małe liczniki i indeksy,
-   ograniczona liczba obiektów aktualizowanych w każdej klatce,
-   proste testy kolizji,
-   brak kosztownych obliczeń zmiennoprzecinkowych,
-   unikanie skomplikowanych algorytmów wyszukiwania tras.

Tam, gdzie to możliwe, należy stosować tablice, stałe i proste automaty
stanów zamiast rozbudowanych struktur obiektowych.

### 8.4. PMG i obiekty ruchome

Wykorzystanie Player/Missile Graphics musi być zaplanowane z
uwzględnieniem ograniczonej liczby sprzętowych obiektów i ich
szerokości.

Nie należy zakładać, że każdy przeciwnik, pocisk i element animacji
otrzyma osobny sprzętowy Player. Sposób renderowania trzeba dobrać do
liczby obiektów widocznych jednocześnie i możliwości łączenia lub
współdzielenia zasobów.

Mechanika jednego pocisku Kovala ogranicza złożoność, ale sama w sobie
nie przesądza, czy pocisk zostanie narysowany jako Missile, Player czy
element grafiki znakowej.

### 8.5. Płynność działania

Priorytetem jest stabilna animacja i responsywne sterowanie na
standardowym Atari.

Jeżeli liczba przeciwników lub obiektów zacznie obciążać procesor,
należy ograniczyć ich liczbę albo uprościć zachowanie, zamiast dodawać
skomplikowane optymalizacje i rozbudowane systemy.

## 9. Zasady projektowania pomieszczeń i poziomów

Projekt poziomów powinien być możliwy do wykonania bez dużego nakładu
pracy i bez rozbudowanych narzędzi.

Zalecenia:

1.  Używać stałych wymiarów pomieszczeń.
2.  Budować otoczenie z niewielkiego, współdzielonego zestawu kafelków.
3.  Ograniczać liczbę pięter i punktów wspinania w pojedynczym
    pomieszczeniu.
4.  Używać prostych, czytelnych tras patrolowych przeciwników.
5.  Ograniczać liczbę przeciwników i przedmiotów w jednym pomieszczeniu.
6.  Unikać mechanizmów wymagających skomplikowanej synchronizacji wielu
    obiektów.
7.  Projektować przejścia i drzwi jawnie, tak aby można było łatwo
    sprawdzić spójność mapy. Endpointy drzwi i łączące je połączenia
    teleportowe (każde: dokładnie dwa endpointy, jedno globalne ID
    `1`--`4`) są definiowane w `rooms.yaml` zgodnie z formatem opisanym w
    `docs/rooms-data-format.md`; nie wynikają z układu siatki. Oba
    endpointy mają identyczne tagi (`door` + numeryczne ID), warianty
    zamknięty/otwarty drzwi są powiązane przez `alternative`, a klucz `N`
    ma tagi `key` + `'N'`.
8.  Nie wymagać od gracza precyzyjnych, pikselowych manewrów jako
    podstawowego sposobu rozwiązywania zagadek.

Pomieszczenie powinno dać się opisać niewielkim zestawem danych: układ
kafelków, połączenia, piętra, obiekty, drzwi, przeciwnicy i przedmioty.

## 10. Pętla rozgrywki

Podstawowa pętla rozgrywki wygląda następująco:

1.  Koval eksploruje pomieszczenia.
2.  Napotyka drzwi, przeszkody i przeciwników.
3.  Unika przeciwników lub eliminuje ich, jeśli uzna to za konieczne.
4.  Znajduje klucze (`1`--`4`) i inne potrzebne przedmioty.
5.  Używa kluczy, aby otworzyć wcześniej niedostępne połączenia
    teleportowe (wciśnięcie `Góra` w obszarze interakcji drzwi); otwarte
    połączenia pozostają otwarte do końca rozgrywki.
6.  Przemieszcza się pomiędzy pomieszczeniami, piętrami i warstwami
    świata.
7.  Odkrywa kolejne obszary.

Ograniczona amunicja ma zachęcać do unikania walki, a nie do
eliminowania każdego przeciwnika napotkanego na drodze.

## 11. Decyzje jeszcze nieustalone

Poniższe kwestie nie są w tym dokumencie traktowane jako ustalone
reguły:

-   dokładna liczba warstw świata;
-   dokładny rozmiar siatki pomieszczeń;
-   początkowa ilość amunicji i wielkość znajdowanych zapasów;
-   dokładne wymiary, położenie i kształt obszarów interakcji drzwi;
-   położenie i wygląd ekwipunku kluczy na ekranie;
-   dokładna lista przeciwników i ich zachowania;
-   konsekwencje kontaktu Kovala z przeciwnikiem;
-   liczba punktów życia/energii Kovala;
-   dokładne parametry pocisku: prędkość, zasięg i czas życia;
-   maksymalna liczba przeciwników i przedmiotów w jednym pomieszczeniu;
-   sposób zapisu postępu i stanu odwiedzonych pomieszczeń.

## 12. Nadrzędne kryteria projektu

Każdą nową mechanikę należy oceniać według trzech kryteriów:

1.  **Czy wnosi istotną wartość do rozgrywki?**
2.  **Czy da się ją zaimplementować prosto na 6502 i standardowym Atari
    64 KB?**
3.  **Czy nie komplikuje nadmiernie projektowania i testowania
    pomieszczeń?**

Jeśli mechanika wymaga dużej ilości pamięci, skomplikowanej sztucznej
inteligencji, wielu aktywnych obiektów lub rozbudowanych danych poziomu,
należy ją uprościć albo odrzucić.

Celem jest gra, która jest ciekawa dzięki eksploracji, układowi świata,
ograniczonym zasobom i decyzjom gracza --- nie dzięki rozbudowaniu
systemów ponad możliwości docelowej platformy.
