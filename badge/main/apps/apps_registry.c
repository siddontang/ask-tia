/*
 * 谷仓共创计划 · 谷仓 SDGOODS 开放平台基础工程
 * 应用层示例
 * https://github.com/SDGOODS/SDGOODS-ESP32S3
 *
 * Copyright (c) 2026 深圳希德创新网络有限公司 (SDGOODS)
 * SPDX-License-Identifier: Apache-2.0
 *
 * 本文件属于应用层，以 Apache-2.0 发布：可自由商用、可闭源分发，
 * 只需保留本声明并携带 NOTICE 文件。详见 LICENSING.md。
 */
/* Modified by Sugarat: see SUGARAT_TEMPLATE.md for source changes. */

/* Wires the Ask Tia screen into the platform: its per-tick poll, and the screen to show at boot, on Home and after
 * an app exits (there is only this one). */
#include "apps_registry.h"

#include "sdgoods_board.h"   /* sdgoods_apps_set_poll / sdgoods_ui_set_nav */
#include "ask_tia.h"

void apps_register(void)
{
    sdgoods_apps_set_poll(ask_tia_poll);
    static const sdgoods_nav_t nav = {
        .home_create_show = ask_tia_start,
        .home_show        = ask_tia_start,
        .apps_show        = ask_tia_start,
    };
    sdgoods_ui_set_nav(&nav);
}
