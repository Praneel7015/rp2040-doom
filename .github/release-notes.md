Doom (kilograham's RP2040 Doom) for the Pico-GB handheld with a 1.8" ST7735 display: 160x100 picture, I2S sound, saved games on the SD card.

**New in this release:** the picture is the right way up with the display module's SD slot on top, colours are in RGB order (on BGR panels yellow shows as cyan: build with `ST7735_MADCTL=0x68`), and the boot loader shows its game list at every power-on (no more holding SELECT).

| File | What it is |
|---|---|
| `Doom.uf2` | shareware Doom (episode 1) for the SD-card boot loader: copy it to the SD card |
| `Doom-standalone.uf2` | shareware Doom on its own, without the boot loader: flash it with BOOTSEL |
| `doom_tiny_nost_st7735_loader.uf2` | Doom without a WAD, for packing other WADs with `tools/handheld/doom_wad.py --doom` (boards with more than 2 MB of flash) |
| `whd_gen-linux-x86_64` | the WAD converter `doom_wad.py` uses (`--whd-gen`), for 64-bit Linux |

**Getting started (SD card):**
1. Flash `handheld_loader.uf2` from the [Pico-GB release](https://github.com/Praneel7015/Pico-GB/releases/latest) once: hold BOOTSEL, plug in USB, drop the file on the RPI-RP2 drive.
2. Copy `Doom.uf2` and your games to the root folder of a FAT32 SD card.
3. Switch on, choose a game from the list, press A.

Other WADs and mods: see "Other WADs and mods" in [README-st7735.md](https://github.com/Praneel7015/rp2040-doom/blob/st7735/README-st7735.md). Only vanilla mods with levels about the size of id's own fit in the RP2040's memory (Freedoom's levels don't; myhouse.wad needs GZDoom).

The shareware WAD inside `Doom.uf2` is id Software's, under its shareware licence (as in upstream); the code is GPL-2.0.

Built by GitHub Actions from this tag. Tested on real hardware (a Raspberry Pi Pico on a breadboard with the red 1.8" ST7735 module (microSD slot on the back) and a 2 GB card) through the boot loader. Please report problems in the issues. Written with the help of an AI assistant (Anthropic's Claude).
