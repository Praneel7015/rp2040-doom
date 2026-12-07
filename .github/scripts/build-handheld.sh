#!/usr/bin/env bash
# Builds the release files into $1 (default dist/). Needs PICO_SDK_PATH and
# arm-none-eabi-gcc on the PATH; used by .github/workflows/handheld.yml and
# works the same on a PC.
set -euo pipefail
out=$(realpath -m "${1:-dist}")
b=build-ci
mkdir -p "$out"
gen=(); command -v ninja >/dev/null && gen=(-G Ninja)

# Needs PICO_EXTRAS_PATH too.
# (the SDK path must be a CMake option: it is how this project knows it is a Pico build)
cmake -S . -B $b "${gen[@]}" -DPICO_BOARD=pico -DCMAKE_BUILD_TYPE=MinSizeRel \
      -DPICO_SDK_PATH="$PICO_SDK_PATH" -DPICO_EXTRAS_PATH="$PICO_EXTRAS_PATH"
cmake --build $b --target doom_tiny_st7735_loader doom_tiny_st7735 doom_tiny_nost_st7735_loader
pack=tools/handheld/make_game_uf2.py
# shareware Doom, for the SD boot loader and on its own
python3 $pack "$out/Doom.uf2" $b/src/doom_tiny_st7735_loader.uf2 doom1.whx@0x10044000
python3 $pack --standalone "$out/Doom-standalone.uf2" $b/src/doom_tiny_st7735.uf2 doom1.whx@0x10040000
# Doom without a WAD, for custom WADs (tools/handheld/doom_wad.py --doom)
cp $b/src/doom_tiny_nost_st7735_loader.uf2 "$out/doom_tiny_nost_st7735_loader.uf2"

# whd_gen for Linux x86-64 (the WAD converter doom_wad.py runs)
w=$b/whd; mkdir -p $w/o
for f in tiny_huff musx_decoder image_decoder adpcm-xq/adpcm-lib; do
  gcc -O2 -DIS_WHD_GEN=1 -Isrc -Isrc/doom -Isrc/whd_gen -Isrc/adpcm-xq -c src/$f.c -o $w/o/$(basename $f).o
done
g++ -O2 -std=c++17 -DIS_WHD_GEN=1 -Isrc -Isrc/doom -Isrc/whd_gen -Isrc/adpcm-xq -include cstdint -include cstring \
    src/whd_gen/{whd_gen,mus2seq,huff,lodepng,compress_mus,wad}.cpp $w/o/*.o -o "$out/whd_gen-linux-x86_64"
ls -l "$out"
