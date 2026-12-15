# ==============================================================================
# Makefile — Funky Koval - Wbrew Sobie (Atari 800XL / 65XE)
# Target: 64 KB RAM MOS 6502 (MADS Assembler + Python Tooling)
# ==============================================================================

VENV_PYTHON     := .venv/Scripts/python.exe
PYTHON          ?= $(if $(wildcard $(VENV_PYTHON)),$(VENV_PYTHON),python)
MADS            ?= c:/Apps/Mad-Assembler-2.1.6/bin/windows_x86_64/mads.exe
ALTIRRA_SDL     ?= C:/Users/grzes/Documents/Projects/AltirraSDL/build/windows-sdl-release/src/AltirraSDL/Release/AltirraSDL.exe

MKDIR           := $(PYTHON) -c "import os, sys; os.makedirs(sys.argv[1], exist_ok=True)"
RM              := $(PYTHON) -c "import os, sys, shutil; [shutil.rmtree(a, ignore_errors=True) if os.path.isdir(a) else os.remove(a) for a in sys.argv[1:] if os.path.exists(a)]"

TARGET          := funky_koval.xex
GEN_DIR         := gen

TITLE_PNG       := images/title.png
FONTS_DIR       := fonts
GAME_FONT       := $(FONTS_DIR)/font.fnt
TITLE_JSON      := $(GEN_DIR)/title_charsets.json
TITLE_FNT_BASE  := $(GEN_DIR)/title_charset.fnt
TITLE_DATA_ASM  := $(GEN_DIR)/title_screen_data.asm

TITLE_DSL           := music/title.dsl
TITLE_ARRANGEMENT   := music/title.arrangement.json
TITLE_MUSIC_JSON    := $(GEN_DIR)/title_music.json
TITLE_MUSIC_ASM     := $(GEN_DIR)/title_music.asm

GAMEOVER_SUCCESS_DSL         := music/game-over-victory.dsl
GAMEOVER_SUCCESS_ARRANGEMENT := music/game-over-victory.arrangement.json
GAMEOVER_SUCCESS_MUSIC_JSON  := $(GEN_DIR)/gameover_success_music.json
GAMEOVER_SUCCESS_MUSIC_ASM   := $(GEN_DIR)/gameover_success_music.asm

ROOMS_YAML          := rooms.yaml
ROOMS_COMPILER      := scripts/rooms_compile.py scripts/compile_enemies.py
ROOMS_PNGS          := $(if $(wildcard $(ROOMS_YAML)),$(shell $(PYTHON) scripts/rooms_compile.py --list-deps $(ROOMS_YAML)),)
ROOMS_ASM_FILES     := $(GEN_DIR)/rooms_defs.asm \
                       $(GEN_DIR)/charsets.asm \
                       $(GEN_DIR)/styles.asm \
                       $(GEN_DIR)/objects.asm \
                       $(GEN_DIR)/rooms.asm \
                       $(GEN_DIR)/teleports.asm \
                       $(GEN_DIR)/animations.asm \
                       $(GEN_DIR)/enemies.asm

INTRO_TXT           := texts/intro.txt
INTRO_COMPILER      := scripts/compile_intro.py
INTRO_DATA_ASM      := $(GEN_DIR)/intro_text.asm

HERO_SPRITE_JSON    := sprites/project.sprite.json
HERO_COMPILER       := scripts/compile_hero_sprites.py
HERO_ASM_FILES      := $(GEN_DIR)/hero_defs.asm \
                       $(GEN_DIR)/hero_sprites.asm

GAMEOVER_SUCCESS_PNG         := images/game-over-success.png
GAMEOVER_SUCCESS_TXT         := texts/game-over-success.txt
GAMEOVER_SUCCESS_COMPILER    := scripts/compile_gameover_success.py
GAMEOVER_SUCCESS_CHARSET_ASM := $(GEN_DIR)/gameover_success_charset.asm
GAMEOVER_SUCCESS_DATA_ASM    := $(GEN_DIR)/gameover_success_data.asm
GAMEOVER_SUCCESS_ASM_FILES   := $(GAMEOVER_SUCCESS_CHARSET_ASM) \
                                $(GAMEOVER_SUCCESS_DATA_ASM)
GAMEOVER_SUCCESS_CHARSET_BIN := $(GEN_DIR)/gameover_success_charset.bin

SCENE_PACKER                 := scripts/pack_scene_assets.py
GAMEOVER_MUSIC_RELOC_ASM     := $(GEN_DIR)/gameover_success_music_reloc.asm
GAMEOVER_MUSIC_BIN           := $(GEN_DIR)/gameover_success_music.bin
SCENE_PACKS_ASM              := $(GEN_DIR)/scene_packs.asm

ASM_SRCS        := main.asm hardware.asm colors.asm zeropage.asm \
                   lib/rle.asm lib/lzb.asm lib/pmg.asm lib/player.asm engine/input.asm engine/dli.asm engine/room.asm engine/anim.asm engine/hero.asm engine/enemies.asm engine/bullets.asm engine/sfx.asm engine/status.asm engine/pickups.asm engine/teleports.asm \
                   scenes/title.asm scenes/intro.asm scenes/game.asm scenes/gameover.asm

.PHONY: all assets data audio pack xex tests test check_memory free_ram run clean

all: assets data audio pack xex tests check_memory free_ram

# ------------------------------------------------------------------------------
# 1. Assets conversion (PNG -> Antic 4 .fnt charsets + JSON metadata)
# ------------------------------------------------------------------------------
assets: $(TITLE_JSON)

$(TITLE_JSON): $(TITLE_PNG) $(GAME_FONT) scripts/png_to_charset.py
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) scripts/png_to_charset.py $(TITLE_PNG) --font-output $(TITLE_FNT_BASE) --json-output $(TITLE_JSON) --fill-font $(GAME_FONT)

# ------------------------------------------------------------------------------
# 2. Data compilation (JSON -> RLE ASM; YAML + PNGs -> Room & Charset ASM)
# ------------------------------------------------------------------------------
data: $(TITLE_DATA_ASM) $(ROOMS_ASM_FILES) $(INTRO_DATA_ASM) $(HERO_ASM_FILES) $(GAMEOVER_SUCCESS_ASM_FILES)

$(TITLE_DATA_ASM): $(TITLE_JSON) scripts/compile_title_screen.py
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) scripts/compile_title_screen.py --json-input $(TITLE_JSON) --gen-dir $(GEN_DIR) --asm-output $(TITLE_DATA_ASM)

$(ROOMS_ASM_FILES) &: $(ROOMS_YAML) $(ROOMS_PNGS) $(ROOMS_COMPILER)
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) scripts/rooms_compile.py $(ROOMS_YAML) --out $(GEN_DIR)

$(INTRO_DATA_ASM): $(INTRO_TXT) $(INTRO_COMPILER)
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) $(INTRO_COMPILER) --input $(INTRO_TXT) --output $(INTRO_DATA_ASM)

$(HERO_ASM_FILES) &: $(HERO_SPRITE_JSON) $(HERO_COMPILER)
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) $(HERO_COMPILER) --input $(HERO_SPRITE_JSON) --out-dir $(GEN_DIR)

$(GAMEOVER_SUCCESS_ASM_FILES) &: $(GAMEOVER_SUCCESS_PNG) $(GAMEOVER_SUCCESS_TXT) $(GAMEOVER_SUCCESS_COMPILER) scripts/compile_title_screen.py scripts/compile_intro.py
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) $(GAMEOVER_SUCCESS_COMPILER) --image $(GAMEOVER_SUCCESS_PNG) --text $(GAMEOVER_SUCCESS_TXT) --gen-dir $(GEN_DIR) --charset-asm $(GAMEOVER_SUCCESS_CHARSET_ASM) --data-asm $(GAMEOVER_SUCCESS_DATA_ASM) --glyph-grid 2x2 --restarts 5

# ------------------------------------------------------------------------------
# 3. Audio compilation (Music DSL + arrangement JSON -> JSON IR -> MADS v2 SoA ASM)
# ------------------------------------------------------------------------------
audio: $(TITLE_MUSIC_ASM) $(GAMEOVER_SUCCESS_MUSIC_ASM)

$(TITLE_MUSIC_JSON) $(TITLE_MUSIC_ASM): $(TITLE_DSL) $(TITLE_ARRANGEMENT) scripts/compile_music.py
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) scripts/compile_music.py --dsl $(TITLE_DSL) --arrangement $(TITLE_ARRANGEMENT) --json-output $(TITLE_MUSIC_JSON) --asm-output $(TITLE_MUSIC_ASM)

$(GAMEOVER_SUCCESS_MUSIC_JSON) $(GAMEOVER_SUCCESS_MUSIC_ASM): $(GAMEOVER_SUCCESS_DSL) $(GAMEOVER_SUCCESS_ARRANGEMENT) scripts/compile_music.py
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) scripts/compile_music.py --dsl $(GAMEOVER_SUCCESS_DSL) --arrangement $(GAMEOVER_SUCCESS_ARRANGEMENT) --json-output $(GAMEOVER_SUCCESS_MUSIC_JSON) --asm-output $(GAMEOVER_SUCCESS_MUSIC_ASM) --label-prefix gameover_success_song_data

# ------------------------------------------------------------------------------
# 3b. Scene asset packing (LZB): title charsets 0..N-2, Game Over Success charset
#     and music (relocated to its runtime buffer), unpacked into $0800..$0FFF
# ------------------------------------------------------------------------------
pack: $(SCENE_PACKS_ASM)

$(GAMEOVER_MUSIC_RELOC_ASM): $(SCENE_PACKER)
	@$(MKDIR) $(GEN_DIR)
	$(PYTHON) $(SCENE_PACKER) music-reloc --music-asm $(GAMEOVER_SUCCESS_MUSIC_ASM) --output $@

$(GAMEOVER_MUSIC_BIN): $(GAMEOVER_MUSIC_RELOC_ASM) $(GAMEOVER_SUCCESS_MUSIC_ASM)
	$(MADS) $(GAMEOVER_MUSIC_RELOC_ASM) -o:$@

$(SCENE_PACKS_ASM): $(TITLE_JSON) $(GAMEOVER_SUCCESS_ASM_FILES) $(GAMEOVER_MUSIC_BIN) $(SCENE_PACKER) scripts/lzb.py
	$(PYTHON) $(SCENE_PACKER) pack --gen-dir $(GEN_DIR) --title-json $(TITLE_JSON) --gameover-charset $(GAMEOVER_SUCCESS_CHARSET_BIN) --gameover-music $(GAMEOVER_MUSIC_BIN) --asm-output $@

# ------------------------------------------------------------------------------
# 4. Binary assembly (MADS)
# ------------------------------------------------------------------------------
xex: $(TARGET)

$(TARGET): $(ASM_SRCS) $(TITLE_DATA_ASM) $(TITLE_MUSIC_ASM) $(GAMEOVER_SUCCESS_MUSIC_ASM) $(ROOMS_ASM_FILES) $(INTRO_DATA_ASM) $(HERO_ASM_FILES) $(GAMEOVER_SUCCESS_ASM_FILES) $(SCENE_PACKS_ASM)
	@$(MKDIR) $(GEN_DIR)
	$(MADS) main.asm -o:$(TARGET) -l:$(GEN_DIR)/main.lst -t:$(GEN_DIR)/main.lab

# ------------------------------------------------------------------------------
# 5. Automated testing (pytest + py65 CPU emulation)
# ------------------------------------------------------------------------------
tests: $(TARGET)
	$(PYTHON) -m pytest -v

test: tests

# ------------------------------------------------------------------------------
# 6. Automated memory map validation & free RAM report
# ------------------------------------------------------------------------------
check_memory: $(TARGET) scripts/check_memory.py
	$(PYTHON) scripts/check_memory.py $(TARGET)

free_ram: $(TARGET) scripts/report_free_ram.py
	$(PYTHON) scripts/report_free_ram.py $(TARGET)

# ------------------------------------------------------------------------------
# 7. Run in AltirraSDL
# ------------------------------------------------------------------------------
run: $(TARGET)
	"$(ALTIRRA_SDL)" "$(TARGET)"

clean:
	@$(RM) $(GEN_DIR) $(TARGET)
	@echo "Clean completed."

