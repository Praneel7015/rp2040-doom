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

The changes are in `src/pico/st7735.c` (new, MIT), `src/pico/i_video.c`,
`src/pico/i_input.c`, `src/pico/i_system.c`, `src/pico/piconet.c`,
`src/d_loop.c`, `src/doom/m_menu.c` and the CMake files. The rest of the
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
| `doom_tiny_st7735_loader` | the SD boot loader, shareware WAD | 0x10042000 |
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
       build/src/doom_tiny_st7735_loader.uf2 doom1.whx@0x10042000
   ```

3. Hold SELECT while switching on, choose Doom, press A. The loader only
   rewrites the parts of the flash that changed.

On a 2 MB Pico the shareware game uses 1.97 MB of flash, which leaves about
26 KB for saved games (they are kept in flash, after the WAD). Installing
another game over Doom (for example a large Game Boy ROM) can overwrite them.

### On its own

Flash `doom_tiny_st7735.uf2`, then the WAD at 0x10040000, for example with
`picotool load -v -t bin doom1.whx -o 0x10040000`.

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
`src/pico/st7735.h`, `src/pico/handheld/` and `tools/handheld/` are MIT and
can be reused on their own.
