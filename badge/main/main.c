/* Modified by Sugarat: see SUGARAT_TEMPLATE.md for source changes. */
/*
 * 谷仓共创计划 · 谷仓 SDGOODS 开放平台基础工程
 * 应用层示例
 * https://github.com/SDGOODS/SDGOODS-ESP32S3
 *
 * Copyright (c) 2026 深圳希德创新网络有限公司 (SDGOODS)
 * 「谷仓共创计划」与「谷仓 SDGOODS 开放平台」项目、谷仓次元屏（谷仓电子徽章）设备，
 *   以及本基础代码的著作权与相关权利，均归深圳希德创新网络有限公司所有。
 * SPDX-License-Identifier: Apache-2.0
 *
 * 本文件属于应用层，以 Apache-2.0 发布：可自由商用、可闭源分发，
 * 只需保留本声明并携带 NOTICE 文件。详见 LICENSING.md。
 */

/*
 * Ask Tia firmware entry: bring up the badge (power latch, panel, keys, LVGL, touch), the audio path and the relay
 * link, then show the Ask Tia screen and hand control to the platform loop. Board drivers and the app shell come from
 * components/sdgoods_board (SDGOODS platform layer); the screen is main/apps/ask_tia.cc.
 */

#include "driver/gpio.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "lvgl.h"
#include "nvs_flash.h"

#include "apps_registry.h"
#include "build_version.h"    /* generated: firmware version and SDGOODS brand strings */
#include "sdgoods_board.h"
#include "sugarat_audio.h"
#include "tia_link.h"

static const char *TAG = "SDGOODS";

void app_main(void)
{
    /* Platform identity banner (strings from build_version.h). */
    ESP_LOGI(TAG, "========================================================");
    ESP_LOGI(TAG, " %s：%s", SDGOODS_PROGRAM, SDGOODS_PLATFORM);
    ESP_LOGI(TAG, " %s（%s）", SDGOODS_PRODUCT, SDGOODS_BRAND);
    ESP_LOGI(TAG, " %s", SDGOODS_VENDOR);
    ESP_LOGI(TAG, " 固件版本 %s", BUILD_VERSION_STR);
    ESP_LOGI(TAG, " %s", SDGOODS_LICENSE_TAG);
    ESP_LOGI(TAG, " %s", SDGOODS_HOMEPAGE);
    ESP_LOGI(TAG, " 联系 %s", SDGOODS_CONTACT_EMAIL);
    ESP_LOGI(TAG, "========================================================");
    esp_log_level_set("gpio", ESP_LOG_WARN);
    esp_log_level_set("i2c", ESP_LOG_ERROR);

    /* Hold the battery power latch; sdgoods_power_off() releases it. */
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << BOARD_BAT_CONTROL_GPIO,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    gpio_config(&io);
    gpio_set_level(BOARD_BAT_CONTROL_GPIO, BOARD_BAT_CONTROL_LATCH_LEVEL);

    /* Panel on, backlight still off: it is lit only after the first frame is drawn (a reset panel shows white). */
    sdgoods_lcd_init_panel();
    sdgoods_lcd_apply_vendor_madctl();
    sdgoods_key_init();
    sdg_i18n_init();   /* before any UI is created */
    sdgoods_lvgl_init();
    ESP_ERROR_CHECK(sdgoods_touch_init());
    ESP_ERROR_CHECK(sdgoods_hw_info_init());

    /* Audio and the relay link come after LVGL on purpose: the display needs a contiguous internal-DMA block for its
     * SPI bounce buffer (see sdgoods_lcd.h), and the I2S buffers would otherwise take it first. */
    ESP_ERROR_CHECK(nvs_flash_init());
    sugarat_audio_config_t audio_config = sugarat_audio_default_config();
    ESP_ERROR_CHECK(sugarat_audio_init(&audio_config));
    ESP_ERROR_CHECK(tia_link_init());

    apps_register();               /* before sdgoods_ui_home_create_show(), which calls back into the screen */
    sdgoods_ui_home_create_show();
    lv_refr_now(NULL);             /* draw the first frame, then light the panel */
    (void)esp_ota_mark_app_valid_cancel_rollback();
    const esp_partition_t *boot = esp_ota_get_boot_partition();
    ESP_LOGI("tianyi", "next boot: %s", boot ? boot->label : "unknown");
    sdgoods_lcd_set_backlight(60); /* factory default; the shell restores the saved brightness */

    /* Never call sdgoods_launcher_boot_check() here: slot bookkeeping belongs to the launcher host, and from an app
     * it would rewrite the launcher's manifest. */
    sdgoods_audio_set_volume(50);  /* first-use speech level; the shell restores any saved preference */
    sdgoods_app_shell_init();      /* after audio init */

    sdgoods_lvgl_loop();           /* never returns: power key, LVGL timers, ask_tia_poll */
}
