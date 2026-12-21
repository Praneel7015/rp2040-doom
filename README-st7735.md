# RP2040 Doom on a Pico-GB handheld with a 1.8" ST7735

This is a port of [kilograham/rp2040-doom](https://github.com/kilograham/rp2040-doom)
to the [Pico-GB](https://github.com/YouMakeTech/Pico-GB) handheld wiring, but
with a 1.8" 128x160 ST7735 display module (the kind with a microSD slot on the
back) instead of VGA. It goes with the Game Boy build at
[Praneel7015/Pico-GB](https://github.com/Praneel7015/Pico-GB), which also has
the wiring diagram and the SD-card boot loader.

Written with the help of an AI assistant (Anthropic's Claude). Not yet tested
on real hardware: it was checked in a cycle-counted RP2040 emulator (see
"Testing" below).

## Download

Ready-made files are on the [releases page](https://github.com/Praneel7015/rp2040-doom/releases/latest):
`Doom.uf2` (shareware Doom for the SD boot loader), `Doom-standalone.uf2`, Doom without a WAD for custom WADs, and `whd_gen` for Linux. The SD boot loader itself (`handheld_loader.uf2`) is in the
[Pico-GB release](https://github.com/Praneel7015/Pico-GB/releases/latest).

Every push is built by GitHub Actions (`.github/workflows/handheld.yml`), and a tag like `st7735-v1.0` publishes a release. To build the same files on a PC (arm-none-eabi-gcc and pico-sdk 2.1.1, pico-extras): `PICO_SDK_PATH=/path/to/pico-sdk PICO_EXTRAS_PATH=/path/to/pico-extras .github/scripts/build-handheld.sh` puts them in `dist/`.

## What's different from upstream

* **Display.** Doom draws its 320x200 picture exactly as for VGA, one scanline
  at a time on core 1. Each pair of lines is averaged 2x2 down to 160x100 and
  sent to the panel by DMA. The picture is letterboxed with black bars above
  and below (14 px each), not cropped. The panel is refreshed at 60 fps; at
  24 MHz SPI a frame takes 10.7 ms on the wire.
* **Buttons** on GP2-GP9 (see the table), instead of a USB or serial keyboard.
* **Sound** through the I2S amplifier on GP26 (DIN), GP27 (BCLK), GP28 (LRCLK),
  the same pins as Pico-GB.
* **No link-cable multiplayer.** Upstream uses I2C on GP18/GP19 for it, but
  those pins drive the display here.
* **Quit** (from the menu) returns to the boot loader's game list, or restarts
  Doom when it was flashed without the loader. The end text screen (ENDOOM)
  and the text error screen are not shown; errors still go to the serial port
  (GP0, 115200 baud).

The changes are in `src/pico/st7735.c` and `src/pico/sd_save.c` (new, MIT),
`src/pico/fatfs/` (ChaN's FatFs R0.15, its own BSD-style licence),
`src/pico/i_video.c`,
`src/pico/i_input.c`, `src/pico/i_system.c`, `src/pico/piconet.c`,
`src/d_loop.c`, `src/doom/m_menu.c`, `src/doom/g_game.c`,
`src/doom/p_saveg.c`, `src/doom/d_main.c` and the CMake files. The rest of the
code and the upstream targets are unchanged.

## Controls

| Button | In game | In menus |
|---|---|---|
| D-pad | move forward/back, turn | move the cursor |
| A | fire | select / "yes" |
| B | use, open doors | back / "no" |
| START | open the menu | close the menu |
| SELECT + LEFT/RIGHT | strafe | |
| SELECT + UP | automap | |
| SELECT + DOWN (hold) | run | |
| SELECT + A / B | next / previous weapon | |
| SELECT + START | pause | |

## Building

Same requirements as upstream (pico-sdk 2.x, pico-extras, arm-none-eabi-gcc).
Use a MinSizeRel build and `PICO_BOARD=pico`:

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=MinSizeRel -DPICO_BOARD=pico \
      -DPICO_SDK_PATH=/path/to/pico-sdk -DPICO_EXTRAS_PATH=/path/to/pico-extras
cmake --build build --target doom_tiny_st7735_loader
```

| Target | For | WAD address |
|---|---|---|
| `doom_tiny_st7735_loader` | the SD boot loader, shareware WAD | 0x10044000 |
| `doom_tiny_st7735` | flashing on its own, shareware WAD | 0x10040000 |
| `doom_tiny_nost_st7735_loader` | the boot loader, full WADs (needs more than 2 MB of flash) | 0x1004A000 |
| `doom_tiny_nost_st7735` | flashing on its own, full WADs | 0x10048000 |

The shareware WAD, already converted, is in this repository as `doom1.whx`.
Other WADs are converted with `whd_gen` as upstream describes
(`whd_gen doom.wad doom.whd -no-super-tiny` for the `nost` targets). The full
games are not free, so bring your own.

### With the SD boot loader (recommended)

1. Flash the boot loader once (`handheld_loader.uf2` from the Pico-GB repo,
   via BOOTSEL).
2. Pack Doom and its WAD into one file and copy it to the SD card:

   ```bash
   python3 tools/handheld/make_game_uf2.py Doom.uf2 \
       build/src/doom_tiny_st7735_loader.uf2 doom1.whx@0x10044000
   ```

3. Switch on, choose Doom from the list, press A. The loader only
   rewrites the parts of the flash that changed.

On a 2 MB Pico the shareware game uses 1.98 MB of flash, which leaves about
18 KB of flash for saved games, after the WAD. They are also on the SD card
(see below), so another game installed over Doom doesn't lose them.

### On its own

Flash `doom_tiny_st7735.uf2`, then the WAD at 0x10040000, for example with
`picotool load -v -t bin doom1.whx -o 0x10040000`.

## Saved games on the SD card

Every save is written to flash (where Doom loads it from) and to the SD card
in the display module's slot, as `SAVES/<WAD>/SLOT0.DSG` to `SLOT5.DSG`.
`<WAD>` is up to 4 letters of the WAD's name and 4 digits of its checksum
(e.g. `DOOM1A2B`), so every WAD has its own saves.

At start-up Doom compares flash and card:

* a save the flash lost (another game, e.g. a big Game Boy ROM, was installed
  over it) is copied back from the card;
* a save only in flash, or different in flash (it was made with no card in, or
  the card failed), is copied to the card: the flash copy is the newer one.

So you can play Doom, switch to a Game Boy game, and find your saves again
when you come back. Notes:

* No card, or the card fails: the game still saves to flash and says
  "saved, but not to the sd card". The save reaches the card at the next
  start-up with a card in, unless another game overwrites it first.
* Doom keeps the flash saves of one WAD at a time. Starting a different WAD
  drops the old WAD's flash saves; its card copies stay in its folder.
* The flash has room for about 18 KB of saves. If the card holds more than
  fits, the rest is skipped (lowest slot numbers first are restored).
* A save is written to `SLOTn.TMP` first and then renamed, so pulling the card
  or the power while saving doesn't destroy the previous save.
* Clearing a slot (offered when the flash is full) deletes its file on the
  card too.
* The files are this port's compressed save format, not the PC game's.

## Other WADs and mods (custom WADs)

Doom reads its WAD straight from flash; a 264 KB microcontroller can't load
one from the SD card at play time. So each game or mod becomes its own
`.uf2` for the card, made on a PC: the same Doom build packed with that WAD
(e.g. `Doom.uf2`, `MyMod.uf2`). The boot loader only
rewrites the flash sectors that differ, and every WAD gets its own save
folder on the card.

### What can run

RP2040 Doom is the original ("vanilla") Doom engine, fitted into a
microcontroller. A mod can run if it is:

* **a vanilla mod**: plain `.wad` maps, textures, sprites, sounds and music
  for Doom or Doom II, within the original engine's limits. Most classic
  1990s and "vanilla-compatible" community WADs are like this;
* **for an IWAD you have**: `doom.wad` (Ultimate Doom), `doom2.wad`, or the
  free `freedoom1.wad` / `freedoom2.wad` ([freedoom.github.io](https://freedoom.github.io)).
  The shareware `doom1.wad` can't be modified (id's licence; the engine
  refuses too);
* **small enough for the flash**: see the table below;
* **made of levels about the size of id's own**: see "Memory" below. This
  is the limit most modern mods hit.

What can't run, whatever is done to it: mods for Boom/MBF ("limit-removing",
"Boom-compatible", "MBF21"), ZDoom, GZDoom or Eternity; `.pk3` files; UDMF
maps; ZScript/DECORATE/ACS. DeHackEd patches are not supported in this
build: the tool says so and builds the rest, but the mod's text and
monster/weapon changes are left out, which breaks mods that rely on them.
**`myhouse.wad`**
needs GZDoom (UDMF maps, ZScript, scripted 3D scenes) and is far beyond any
microcontroller.

### Flash size

| Board | What fits |
|---|---|
| Raspberry Pi Pico (2 MB) | the shareware Doom only (1.98 MB); small mods for it are not allowed (id's licence) |
| RP2040 board with 8 MB | Ultimate Doom or Doom II, according to upstream (not tested here) |
| RP2040 board with 16 MB | everything that fits in memory (below) |

`build` prints the converted size and refuses if it doesn't fit. The boot
loader and Doom find the flash size by themselves. An RP2040 board with
more flash and the Pico's pin-out can replace the Pico on the handheld;
check the board's pin-out (and that it is an RP2040, not an RP2350) first.

### Memory: the real limit

Flash holds the WAD, but a level is played out of the RP2040's RAM, and
after the screen buffers and the engine this build has **about 56 KB for
a level**. id's levels were made for 4 MB PCs, and upstream fitted them in
by storing everything compactly; bigger modern levels don't fit, however
much flash the board has.

Measured in the emulator: id's shareware E1M1 (138 things, 475 lines) runs;
**Freedoom's E1M1 (292 things, 1175 lines) runs out of memory while
loading**, and since Freedoom's title screen plays a demo of its levels,
a Freedoom `.uf2` stops a few seconds after start-up. Freedoom (both
phases) is therefore **not playable** on this port. `check` and `build` list
the levels that are bigger than Freedoom's E1M1 (will stop) and those
bigger than id's E1M1 (untested, may stop).

Mods that are likely to work: replacement graphics, sounds and music for
the IWAD's levels, and small vanilla levels in the style of the 1990s.

### Making the .uf2: `tools/handheld/doom_wad.py`

One command checks, merges, converts and packs:

```bash
# can these WADs work? (lists every problem it finds)
python3 tools/handheld/doom_wad.py check freedoom2.wad mymod.wad

# make the .uf2 for a 16 MB board
python3 tools/handheld/doom_wad.py build freedoom2.wad mymod.wad \
        -o MyMod.uf2 --flash-mb 16
```

It:

1. refuses what can't run (above) and says why: map formats, ZDoom code,
   Boom line and sector types, sector types the original engine stops on,
   thing types it doesn't know or whose graphics are missing (e.g. Doom II
   monsters on Doom 1), a Doom II map on a Doom 1 IWAD, PNG graphics; and
   warns about levels too big for the memory;
2. merges the mods into the IWAD in order, like Chocolate Doom's `-merge`
   (maps, sprites, flats, patches, music and sounds replace or add to the
   IWAD's);
3. converts what the engine can't read: MIDI music to Doom's MUS format
   (within the device's 22-note limit), MUS music that would break the
   conversion is repaired, WAV sounds to Doom's sound format at up to
   22 kHz; OGG/MP3/MOD music becomes silence (it says which);
4. runs `whd_gen` (the compact format for 2 MB boards, the larger one
   otherwise) and explains its errors;
5. checks the result fits with at least 32 KB left for saved games, and
   packs it with the right Doom build (`build-st/src/..._loader.uf2`) into
   the `.uf2`.

Without building anything: download `doom_tiny_nost_st7735_loader.uf2` and
`whd_gen-linux-x86_64` from the releases page, `chmod +x` the latter, and
pass them with `--doom` and `--whd-gen`. Run the tool from a copy of this
repository (it reads the engine's thing list from `src/doom/info.c`).

Or build `whd_gen` yourself (it doesn't need SDL):

```bash
mkdir -p build-native/whd/o && cd build-native/whd
for f in tiny_huff musx_decoder image_decoder adpcm-xq/adpcm-lib; do
  gcc -O2 -DIS_WHD_GEN=1 -I../../src -I../../src/doom -I../../src/whd_gen \
      -I../../src/adpcm-xq -c ../../src/$f.c -o o/$(basename $f).o; done
g++ -O2 -std=c++17 -DIS_WHD_GEN=1 -I../../src -I../../src/doom -I../../src/whd_gen \
    -I../../src/adpcm-xq -include cstdint -include cstring \
    ../../src/whd_gen/{whd_gen,mus2seq,huff,lodepng,compress_mus,wad}.cpp o/*.o -o whd_gen
```

Notes:

* Converting a full game takes about 20 s. The `.uf2` is about twice the
  converted size (32 MB for Freedoom), and the boot loader takes a few
  minutes to flash a big WAD the first time (later only changed sectors).
* Saved games are per WAD: `SAVES/<4 letters><checksum>`, where the letters
  come from the IWAD's name (`DOOM`, `FREE`, ...) and the checksum differs
  for every mod.
* Passing the checks doesn't guarantee a level plays: see "Memory". The
  tool was tested with Freedoom (converts and starts, then runs out of
  memory as described) and with small test mods.

## Display tuning

The display code reads the same settings as the Game Boy build. Add them to
`DOOM_ST7735_DEFS` in `src/CMakeLists.txt`:

* `ST7735_MADCTL=0xA0` if the picture is upside down. The default, `0x60`,
  puts the module's SD slot on top. Set bit 0x08 (`0x68`, `0xA8`) if red and
  blue are swapped (yellow shows as cyan).
* `ST7735_INVERT=1` if the colours look like a negative.
* `ST7735_XOFF=1 ST7735_YOFF=2` if there is a line of garbage on one edge.
* `DOOM_ST7735_FPS` sets the panel refresh (default 60).

## Testing

The port was run in an RP2040 emulator (rp2040js, both cores, cycle-counted)
with a model of the ST7735 that checks the SPI protocol (DC and CS timing,
window, pixel count). Results at 270 MHz:

* the panel refreshes at a steady 60 fps (16.67 ms per frame, 10.7 ms of it on
  the SPI bus), with no protocol errors;
* the title screen, the menus and a new game render correctly (colours,
  bars, status bar); walking, turning and firing work from the buttons;
* in a scripted run through the menus into E1M1, Doom rendered about 57 frames
  a second on average with the game logic at its normal 35 tics a second.
  Busy scenes will be slower, as on the VGA version.

## Licence

GPL-2.0, like upstream (see `COPYING.md`). `src/pico/st7735.c`,
`src/pico/st7735.h`, `src/pico/sd_save.c`, `src/pico/sd_save.h`,
`src/pico/handheld/` and `tools/handheld/` are MIT and can be reused on their
own. `src/pico/fatfs/` is FatFs by ChaN under its own licence (in `ff.c`).
