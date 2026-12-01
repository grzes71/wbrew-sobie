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

Przejście pomiędzy warstwami odbywa się przez drzwi.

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

Drzwi mogą znajdować się w dowolnym pomieszczeniu i na dowolnym piętrze.

Drzwi mogą prowadzić do dowolnego pomieszczenia w dowolnej warstwie.
Pozycja pomieszczenia docelowego nie musi odpowiadać pozycji
pomieszczenia źródłowego na siatce.

Drzwi mogą być: - otwarte, - zamknięte, - zamknięte na klucz.

Szczegółowe zasady typów kluczy i ich zużywania wymagają jeszcze
ustalenia. Nie należy zakładać, że klucz jest jednorazowy albo że
istnieje kilka kolorów kluczy, dopóki nie zostanie to zdecydowane.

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
  Góra ("do przodu")         Na drabinie za Kovalem --- wchodzenie; w
                             przeciwnym razie (świeże wciśnięcie) --- skok
                             pionowy w miejscu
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
                             trakcie animacji strzału.
  START / SELECT (konsola)   Tymczasowe wyjścia debugowe z gry: `START` →
                             `STATE_GAME_OVER_SUCCESS`, `SELECT` →
                             `STATE_GAME_OVER_FAILURE` (wymagają świeżego
                             wciśnięcia w grze).
  Skok                       Skok w lewo / w prawo (`Góra+Lewo` / `Góra+Prawo`)
                             lub skok pionowy w miejscu (świeże `Góra` bez
                             drabiny za Kovalem)

Dokładne mapowanie przycisków (skok, strzał) wynika z implementacji
sterowania w silniku i powinno być aktualizowane razem z kodem.

### 3.2. Ruch po podłożu

-   Obiekty **blockable** stanowią podłoże i ściany --- Koval nie może
    przez nie przechodzić.
-   Gdy pod stopami Kovala nie ma podłoża (ani drabiny), Koval spada.
-   Kucanie jest możliwe tylko na podłożu.
-   Podczas chodzenia po podłożu na klatkach kontaktu stopy z ziemią
    odtwarzany jest cichy dźwięk kroków (POKEY CH2); w pozostałych
    stanach (stanie, kucanie, strzał, skok, spadanie, drabina,
    zablokowanie o ścianę lub krawędź) dźwięk kroków nie gra.

### 3.3. Skok

-   Skok jest możliwy w lewo, w prawo (`Góra+Lewo` / `Góra+Prawo`) oraz
    pionowo w miejscu (czyste, świeże wciśnięcie `Góra` na podłożu, gdy
    za Kovalem nie ma drabiny).
-   Skok pionowy w miejscu zachowuje bieżący zwrot i współrzędną `X`,
    używa tych samych klatek animacji (`HERO_JUMP_RIGHT` /
    `HERO_JUMP_LEFT`) i tej samej krzywej balistycznej (`27` linii
    skanowania, zatrzymanie na suficie / górnej krawędzi ekranu bez
    wyzwalania `ROOM_EDGE_UP`). Wymaga świeżego naciśnięcia `Góra`
    (poprzednia klatka z puszczoną górą), więc wejście po drabinie na
    najwyższy szczebel ani trzymanie `Góra` po lądowaniu nie powoduje
    samoczynnego podskoku.
-   Po skoku Koval wraca do normalnej fizyki i ląduje na podłożu
    blockable albo na drabinie (patrz 3.4).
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

> **Stan bieżący (animacja + dźwięk strzału + zużycie amunicji):** w tym etapie
> zaimplementowano bramkowanie strzału amunicją (`hero_ammo > 0`),
> zużycie 1 naboju przy każdym strzale (`status_ammo_dec`), jednorazową
> animację strzału (`HERO_STATE_SHOOTING`, zestawy `shoot-right` / `shoot-left`)
> oraz krótki efekt dźwiękowy wystrzału na kanale POKEY CH4 (tylko przy
> faktycznym rozpoczęciu strzału na podłożu; przy stanie amunicji 0 oraz w
> ignorowanych stanach wciśnięcia `FIRE` pozostają całkowicie ciche i bez
> efektu). Pocisk, jego lot oraz kolizje nie są jeszcze zaimplementowane.

### 4.1. Kierunek strzału

Koval może strzelać wyłącznie w kierunku, w którym jest aktualnie
zwrócony:

-   w lewo,
-   w prawo.

Nie przewiduje się strzelania w górę ani w dół.

### 4.2. Amunicja

-   Amunicja jest ograniczona.
-   Można ją znajdować w pomieszczeniach jako przedmioty do zebrania.
-   Maksymalny zapas wynosi **999 nabojów** (`HERO_AMMO_MAX = 999`, licznik 3-cyfrowy na pasku statusu).
-   Licznik amunicji ma zakres od 0 do 999 (zmienna 16-bitowa `hero_ammo_lo`/`hero_ammo_hi`); na początku gry wynosi 0.
-   Zebranie amunicji przy stanie 999 nie zwiększa zapasu.
-   Oddanie strzału zużywa jeden nabój.
-   Przy stanie 0 Koval nie może strzelać (wciśnięcie `FIRE` na podłożu nic nie robi).

Początkowa ilość amunicji (0) jest ustalona; wielkość znajdowanych zapasów
definiuje atrybut `amount` w `rooms.yaml`.

> *Uwaga:* wcześniejsza wersja dokumentu zakładała limit 99 (8-bitowy);
> bieżąca implementacja (`engine/status.asm`) używa limitu 999 (16-bitowy).

### 4.3. Pociski

-   W danym momencie może istnieć tylko **jeden aktywny pocisk Kovala**.
-   Kolejny strzał jest możliwy dopiero po zakończeniu ruchu poprzedniego pocisku, np. po trafieniu lub zniknięciu pocisku.
-   Pocisk porusza się poziomo w kierunku strzału.
-   Pocisk nie powinien przechodzić przez zamknięte drzwi ani ściany.
-   Pocisk nie opuszcza aktualnego pomieszczenia.

Szczegółowe parametry prędkości, zasięgu i grafiki pocisku zostaną
dobrane podczas implementacji.

### 4.4. Ograniczenie liczby pocisków

Ograniczenie do jednego aktywnego pocisku jest celowe. Upraszcza: -
obsługę obiektu pocisku, - wykrywanie kolizji, - aktualizację pozycji, -
zarządzanie stanem strzelania, - wykorzystanie pamięci i zasobów
graficznych.

Nie należy dodawać wielu jednocześnie aktywnych pocisków bez ponownej
analizy kosztów i korzyści.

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
-   klucze i przedmioty bez tagów (znikają po zebraniu bez zmiany liczników).

Przedmioty są umieszczane w konkretnych miejscach pomieszczeń (z
opcjonalną wartością `Amount` per instancja; przy `repeat-x`/`repeat-y`
każda kopia jest niezależnym przedmiotem). Po zebraniu dowolnego
przedmiotu (także gdy licznik energii lub amunicji jest już na maksimum)
odtwarzany jest krótki, dwutonowy sygnał zebrania (POKEY CH3), a sam
przedmiot znika na stałe na czas bieżącej rozgrywki (zarówno z ekranu z
zachowaniem warstw tła, jak i z `room_block_map` dla obiektów
`blockable`), nie pojawia się ponownie po powrocie do pomieszczenia i
jest resetowany wyłącznie przy rozpoczęciu nowej gry (`game_enter`).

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
    sprawdzić spójność mapy.
8.  Nie wymagać od gracza precyzyjnych, pikselowych manewrów jako
    podstawowego sposobu rozwiązywania zagadek.

Pomieszczenie powinno dać się opisać niewielkim zestawem danych: układ
kafelków, połączenia, piętra, obiekty, przeciwnicy i przedmioty.

## 10. Pętla rozgrywki

Podstawowa pętla rozgrywki wygląda następująco:

1.  Koval eksploruje pomieszczenia.
2.  Napotyka drzwi, przeszkody i przeciwników.
3.  Unika przeciwników lub eliminuje ich, jeśli uzna to za konieczne.
4.  Znajduje klucze i inne potrzebne przedmioty.
5.  Otwiera zablokowane przejścia.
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
-   rodzaje kluczy, ich liczba i zasady zużywania;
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
