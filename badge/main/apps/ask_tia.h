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

#pragma once

/* The Ask Tia screen, the only app in this firmware: it opens at boot and is where Exit returns. */
#ifdef __cplusplus
extern "C" {
#endif
void ask_tia_start(void);   /* create (once) and show the screen */
void ask_tia_poll(void);    /* called every loop tick by the platform */
#ifdef __cplusplus
}
#endif
