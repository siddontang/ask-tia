/* SPDX-License-Identifier: MIT */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_wifi.h"
typedef struct { uint32_t version; wifi_config_t station; } sugarat_wifi_saved_config_t;
typedef enum { WIFI_CREDENTIALS_NONE, WIFI_CREDENTIALS_LAUNCHER, WIFI_CREDENTIALS_APP } sugarat_wifi_credentials_source_t;
/* Read the current launcher choice first; use the app cache only if no valid choice exists.
 * Never modifies either namespace and never logs credential contents. */
sugarat_wifi_credentials_source_t sugarat_wifi_load_credentials(wifi_config_t *station);
