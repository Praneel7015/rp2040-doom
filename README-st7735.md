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

3. Hold SELECT while switching on, choose Doom, press A. The loader only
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

## Other WADs

The WAD has to be in flash (Doom reads it directly from there), so each WAD
becomes its own `.uf2` for the card: the same Doom build packed with a
different WAD, e.g. `Doom.uf2` and `Freedoom.uf2`. The boot loader only
rewrites the sectors that differ, and every WAD has its own save folder.

What can work:

* Converting is done on a PC with `whd_gen`, as upstream describes. Upstream
  only tested id's own WADs; others "may work".
* It has to fit: the shareware Doom fills a 2 MB Pico. The full *Ultimate
  Doom*, *Doom II* or Freedoom need the `nost` build and a board with 8-16 MB
  of flash (there are RP2040 boards in the Pico's shape with 16 MB; the boot
  loader detects the flash size).
* `whd_gen` takes one WAD: a PWAD (a mod) has to be merged into its IWAD
  first, for example with SLADE.
* Only "vanilla" maps work: no Boom, MBF, ZDoom or GZDoom features, and
  within the original engine's limits. `myhouse.wad`, for example, needs
  GZDoom and cannot run here.

## Display tuning

The display code reads the same settings as the Game Boy build. Add them to
`DOOM_ST7735_DEFS` in `src/CMakeLists.txt`:

* `ST7735_MADCTL=0x68` if the picture is upside down; toggle 0x08 (`0xA0`,
  `0x60`) if red and blue are swapped.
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
