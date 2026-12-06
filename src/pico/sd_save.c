/*
 * Doom saved games on the SD card: see sd_save.h.
 *
 * Copyright (c) 2026 Praneel7015. MIT License (text in st7735.c).
 * Written with the help of an AI assistant (Anthropic's Claude).
 *
 * The card is driven over SPI (SD SPI mode, single-block reads and writes)
 * and read and written with ChaN's FatFs (fatfs/, its own licence). Nothing
 * stays allocated: the file system objects live in a work buffer only while
 * a save is being copied.
 */
#include <stdio.h>
#include <string.h>

#include "pico.h"
#include "hardware/gpio.h"
#include "hardware/spi.h"
#include "pico/time.h"

#include "ff.h"
#include "diskio.h"

#include "doomtype.h"
#include "doom/p_saveg.h"
#include "picodoom.h"
#include "whddata.h"
#include "sd_save.h"

/* the display module's SD slot on the Pico-GB wiring */
#ifndef SD_SAVE_SPI
#define SD_SAVE_SPI spi1
#endif
#ifndef SD_SAVE_PIN_MISO
#define SD_SAVE_PIN_MISO 12
#endif
#ifndef SD_SAVE_PIN_CS
#define SD_SAVE_PIN_CS 13
#endif
#ifndef SD_SAVE_PIN_SCK
#define SD_SAVE_PIN_SCK 14
#endif
#ifndef SD_SAVE_PIN_MOSI
#define SD_SAVE_PIN_MOSI 15
#endif

/* set while restoring at boot: there is no display to pause yet */
extern boolean p_save_no_pause;

/* ------------------------------------------------------------ SD card ---- */

static bool sd_ok, sd_hc;

static inline uint8_t xfer(uint8_t b)
{
    uint8_t r;
    spi_write_read_blocking(SD_SAVE_SPI, &b, &r, 1);
    return r;
}

static void deselect(void)
{
    gpio_put(SD_SAVE_PIN_CS, 1);
    xfer(0xff); /* one more clock so the card lets go of MISO */
}

static bool wait_ready(uint32_t ms)
{
    absolute_time_t until = make_timeout_time_ms(ms);
    while (xfer(0xff) != 0xff)
        if (time_reached(until))
            return false;
    return true;
}

static uint8_t cmd(uint8_t c, uint32_t arg)
{
    uint8_t r;
    if (c != 0 && !wait_ready(500))
        return 0xff;
    xfer(0x40 | c);
    xfer(arg >> 24);
    xfer(arg >> 16);
    xfer(arg >> 8);
    xfer(arg);
    xfer(c == 0 ? 0x95 : c == 8 ? 0x87 : 0x01);
    for (int i = 0; i < 10; i++)
        if (!((r = xfer(0xff)) & 0x80))
            return r;
    return 0xff;
}

static bool sd_init(void)
{
    uint8_t r;
    bool v2 = false;

    sd_ok = false;
    spi_init(SD_SAVE_SPI, 400000);
    gpio_set_function(SD_SAVE_PIN_SCK, GPIO_FUNC_SPI);
    gpio_set_function(SD_SAVE_PIN_MOSI, GPIO_FUNC_SPI);
    gpio_set_function(SD_SAVE_PIN_MISO, GPIO_FUNC_SPI);
    gpio_pull_up(SD_SAVE_PIN_MISO);
    gpio_init(SD_SAVE_PIN_CS);
    gpio_set_dir(SD_SAVE_PIN_CS, GPIO_OUT);
    gpio_put(SD_SAVE_PIN_CS, 1);
    for (int i = 0; i < 10; i++)
        xfer(0xff); /* >= 74 clocks with CS high */

    gpio_put(SD_SAVE_PIN_CS, 0);
    for (int i = 0; (r = cmd(0, 0)) != 0x01; i++)
        if (i > 20)
            goto out;
    if (cmd(8, 0x1aa) == 0x01) {
        uint8_t ocr[4];
        for (int i = 0; i < 4; i++)
            ocr[i] = xfer(0xff);
        if (ocr[2] != 0x01 || ocr[3] != 0xaa)
            goto out;
        v2 = true;
    }
    absolute_time_t until = make_timeout_time_ms(1500);
    do {
        cmd(55, 0);
        r = cmd(41, v2 ? 0x40000000u : 0);
        if (time_reached(until))
            goto out;
    } while (r != 0);
    sd_hc = false;
    if (v2) {
        /* without the OCR we can't tell block from byte addressing */
        if (cmd(58, 0) != 0)
            goto out;
        uint8_t ocr0 = xfer(0xff);
        xfer(0xff);
        xfer(0xff);
        xfer(0xff);
        sd_hc = ocr0 & 0x40;
    }
    if (!sd_hc && cmd(16, 512) != 0)
        goto out;
    sd_ok = true;
out:
    deselect();
    if (sd_ok)
        spi_set_baudrate(SD_SAVE_SPI, 12500000);
    return sd_ok;
}

static bool sd_read(uint32_t lba, uint8_t *buf)
{
    bool ok = false;
    uint8_t t;
    gpio_put(SD_SAVE_PIN_CS, 0);
    if (cmd(17, sd_hc ? lba : lba * 512) == 0) {
        absolute_time_t until = make_timeout_time_ms(300);
        while ((t = xfer(0xff)) == 0xff && !time_reached(until))
            ;
        if (t == 0xfe) {
            spi_read_blocking(SD_SAVE_SPI, 0xff, buf, 512);
            xfer(0xff);
            xfer(0xff); /* CRC */
            ok = true;
        }
    }
    deselect();
    return ok;
}

static bool sd_write(uint32_t lba, const uint8_t *buf)
{
    bool ok = false;
    gpio_put(SD_SAVE_PIN_CS, 0);
    if (cmd(24, sd_hc ? lba : lba * 512) == 0) {
        xfer(0xff);
        xfer(0xfe); /* start block */
        spi_write_blocking(SD_SAVE_SPI, buf, 512);
        xfer(0xff);
        xfer(0xff); /* CRC (not checked in SPI mode) */
        ok = (xfer(0xff) & 0x1f) == 0x05 && wait_ready(500);
    }
    deselect();
    return ok;
}

/* ------------------------------------------------- FatFs disk glue ---- */

DSTATUS disk_status(BYTE pdrv)
{
    return pdrv == 0 && sd_ok ? 0 : STA_NOINIT;
}

DSTATUS disk_initialize(BYTE pdrv)
{
    return pdrv == 0 && sd_init() ? 0 : STA_NOINIT;
}

DRESULT disk_read(BYTE pdrv, BYTE *buff, LBA_t sector, UINT count)
{
    if (pdrv || !sd_ok)
        return RES_NOTRDY;
    for (; count; count--, sector++, buff += 512)
        if (!sd_read(sector, buff))
            return RES_ERROR;
    return RES_OK;
}

DRESULT disk_write(BYTE pdrv, const BYTE *buff, LBA_t sector, UINT count)
{
    if (pdrv || !sd_ok)
        return RES_NOTRDY;
    for (; count; count--, sector++, buff += 512)
        if (!sd_write(sector, buff))
            return RES_ERROR;
    return RES_OK;
}

DRESULT disk_ioctl(BYTE pdrv, BYTE cmd_, void *buff)
{
    (void)buff;
    if (pdrv || !sd_ok)
        return RES_NOTRDY;
    if (cmd_ == CTRL_SYNC) {
        gpio_put(SD_SAVE_PIN_CS, 0);
        bool ok = wait_ready(500);
        deselect();
        return ok ? RES_OK : RES_ERROR;
    }
    return RES_PARERR;
}

/* ------------------------------------------------------------ saves ---- */

typedef struct {
    FATFS fs;
    FIL fil;
    char dir[16];  /* "SAVES/DOOM1A2B" */
    char path[32]; /* "SAVES/DOOM1A2B/SLOT0.DSG" */
} sd_work_t;
static_assert(sizeof(sd_work_t) <= 4096, "");

/* Folder per WAD: up to 4 characters of the name whd_gen stored, then 4 hex
 * digits of the WAD's hash (8.3 names only), e.g. "doom1.wad" -> DOOM1A2B.
 * Different WADs with similar names (freedoom1/freedoom2) don't share it. */
static void make_dir(sd_work_t *w)
{
    int n = 0;
    strcpy(w->dir, "SAVES/");
    char *d = w->dir + 6;
    for (int i = 0; i < (int)sizeof(whdheader->name) && whdheader->name[i] && whdheader->name[i] != '.' && n < 4; i++) {
        char c = whdheader->name[i];
        if (c >= 'a' && c <= 'z')
            c -= 32;
        if ((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-')
            d[n++] = c;
    }
    snprintf(d + n, 5, "%04X", (unsigned)(whdheader->hash & 0xffff));
}

static const char *slot_path(sd_work_t *w, int slot, const char *ext)
{
    snprintf(w->path, sizeof w->path, "%s/SLOT%d.%s", w->dir, slot, ext);
    return w->path;
}

static bool mount(sd_work_t *w, bool make_dirs)
{
    memset(w, 0, sizeof *w);
    make_dir(w);
    if (f_mount(&w->fs, "", 1) != FR_OK)
        return false;
    if (make_dirs) {
        FRESULT r = f_mkdir("SAVES");
        if (r != FR_OK && r != FR_EXIST)
            return false;
        r = f_mkdir(w->dir);
        if (r != FR_OK && r != FR_EXIST)
            return false;
    }
    return true;
}

static void unmount(void)
{
    f_mount(NULL, "", 0);
    deselect();
}

/* Write via SLOTn.TMP, so a pulled card or a flat battery never leaves a
 * half-written save in place of a good one. */
static bool write_slot_file(sd_work_t *w, int slot, const uint8_t *data, uint32_t size)
{
    UINT bw = 0;
    char tmp[32];
    strcpy(tmp, slot_path(w, slot, "TMP"));
    if (f_open(&w->fil, tmp, FA_CREATE_ALWAYS | FA_WRITE) != FR_OK)
        return false;
    FRESULT r = f_write(&w->fil, data, size, &bw);
    if (f_close(&w->fil) != FR_OK || r != FR_OK || bw != size)
        return false;
    f_unlink(slot_path(w, slot, "DSG"));
    return f_rename(tmp, w->path) == FR_OK;
}

bool sd_save_store(int slot, const uint8_t *data, uint32_t size, uint8_t *work4k)
{
    sd_work_t *w = (sd_work_t *)work4k;
    bool ok = mount(w, true) && write_slot_file(w, slot, data, size);
    unmount();
    printf("SD save slot %d (%u bytes): %s\n", slot, (unsigned)size, ok ? "ok" : "FAILED");
    return ok;
}

void sd_save_remove(int slot, uint8_t *work4k)
{
    sd_work_t *w = (sd_work_t *)work4k;
    if (mount(w, false))
        f_unlink(slot_path(w, slot, "DSG"));
    unmount();
}

/* Flash slot 7 (the menu uses 0-5) records which WAD the flash slots belong
 * to, so that after switching WADs the old WAD's slots are neither loaded
 * nor copied into the new WAD's folder. */
#define OWNER_SLOT 7
static void owner_record(uint8_t rec[8])
{
    uint32_t h = whdheader->hash;
    memcpy(rec, "DSAV", 4);
    memcpy(rec + 4, &h, 4);
}

void sd_save_sync_at_boot(void)
{
    uint32_t size;
    uint8_t *wa = pd_get_work_area(&size);
    sd_work_t *w = (sd_work_t *)wa;
    uint8_t *flash4k = wa + 4096;
    uint8_t *buf = wa + 8192;
    uint32_t max = size - 8192;
    int restored = 0, uploaded = 0;
    flash_slot_info_t slots[OWNER_SLOT + 1];
    uint8_t rec[8];

    p_save_no_pause = true;
    owner_record(rec);
    P_SaveGameGetExistingFlashSlotAddresses(slots, OWNER_SLOT + 1);
    if (!slots[OWNER_SLOT].data || slots[OWNER_SLOT].size != 8 || memcmp(slots[OWNER_SLOT].data, rec, 8)) {
        /* another WAD's saves (on the card in its own folder, if a card
         * was in when they were made), or none: start this WAD's set */
        for (int slot = 0; slot < OWNER_SLOT; slot++)
            if (slots[slot].data)
                P_SaveGameWriteFlashSlot(slot, NULL, 0, flash4k);
        P_SaveGameWriteFlashSlot(OWNER_SLOT, rec, 8, flash4k);
        printf("SD saves: flash slots are now this WAD's\n");
    }

    if (!mount(w, false)) {
        unmount();
        p_save_no_pause = false;
        printf("SD saves: no card\n");
        return;
    }
    /* The flash copy is the newest when both exist (a save whose card write
     * failed, or made with no card in): it goes to the card. The card's
     * copy comes back into flash when the flash lost it (another game was
     * installed over Doom's saves). */
    for (int slot = 0; slot < SD_SAVE_SLOTS; slot++) {
        P_SaveGameGetExistingFlashSlotAddresses(slots, SD_SAVE_SLOTS);
        bool on_card = f_open(&w->fil, slot_path(w, slot, "DSG"), FA_READ) == FR_OK;
        uint32_t n = on_card ? f_size(&w->fil) : 0;
        UINT br = 0;
        bool read_ok = on_card && n > 0 && n <= max && n < 65536 &&
                       f_read(&w->fil, buf, n, &br) == FR_OK && br == n;
        if (on_card)
            f_close(&w->fil);
        if (slots[slot].data) {
            if (read_ok && slots[slot].size == (int)n && !memcmp(slots[slot].data, buf, n))
                continue; /* the same */
            if ((uint32_t)slots[slot].size > max)
                continue;
            memcpy(buf, slots[slot].data, slots[slot].size);
            FRESULT r = f_mkdir("SAVES");
            if (r == FR_OK || r == FR_EXIST) {
                r = f_mkdir(w->dir);
                if ((r == FR_OK || r == FR_EXIST) && write_slot_file(w, slot, buf, slots[slot].size))
                    uploaded++;
            }
        } else if (read_ok) {
            if (P_SaveGameWriteFlashSlot(slot, buf, n, flash4k))
                restored++;
            else
                printf("SD saves: no room in flash for slot %d\n", slot);
        } else if (on_card) {
            printf("SD saves: slot %d unreadable, skipped\n", slot);
        }
    }
    p_save_no_pause = false;
    unmount();
    printf("SD saves (%s): %d restored to flash, %d copied to the card\n", w->dir, restored, uploaded);
}
