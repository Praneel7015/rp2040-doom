/*
 * Doom saved games on the SD card of the Pico-GB handheld (ST7735 module's
 * slot on SPI1). Copyright (c) 2026 Praneel7015. MIT License (text in
 * st7735.c). Written with the help of an AI assistant (Anthropic's Claude).
 *
 * The game still loads and saves through its flash slots (after the WAD);
 * every save is also written to the card as SAVES/<WAD>/SLOTn.DSG. At
 * start-up, saves the flash lost (another game was installed over them) come
 * back from the card, and saves only in flash go to the card.
 */
#ifndef SD_SAVE_H
#define SD_SAVE_H

#include <stdbool.h>
#include <stdint.h>

#define SD_SAVE_SLOTS 6

/* At start-up, before the display core runs. */
void sd_save_sync_at_boot(void);

/* Called by P_SaveGameWriteFlashSlot (inside the save pause) after a save
 * went to flash. work4k: 4 KiB of free RAM. False if the card is missing or
 * failed (the save is then only in flash, and goes to the card at the next
 * start-up with a card in). */
bool sd_save_store(int slot, const uint8_t *data, uint32_t size, uint8_t *work4k);

/* After a slot was cleared in flash. */
void sd_save_remove(int slot, uint8_t *work4k);

#endif
