/*
 * Ask Tia relay link. See tia_link.h for the protocol.
 * SPDX-License-Identifier: Apache-2.0
 *
 * Tasks:
 *   tia_ctl   commands, connection lifetime, retries and timeouts. Sole owner of the WebSocket handle.
 *   tia_rx    parses relay messages, plays Tia's voice and feeds the captions.
 *   tia_up    sends microphone audio in 20 ms frames (silence while Tia's voice plays).
 *   websocket the client library's task; its handler only assembles messages and queues them.
 * Every connection has an epoch; messages and events from an older connection are dropped.
 */
#include "tia_link.h"

#include <stdio.h>
#include <string.h>

#include "cJSON.h"
#include "esp_app_desc.h"
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_websocket_client.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/stream_buffer.h"
#include "freertos/task.h"
#include "mbedtls/md.h"
#include "nvs.h"
#include "nvs_flash.h"

#include "sugarat_audio.h"
#include "tia_config.h"
#include "tianyi_captions.h"

static const char *TAG = "tia_link";

#define PSRAM_CAPS       (MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
#define READY_TIMEOUT_US (12 * 1000000LL)  /* connected -> signed in */
#define SLOW_RETRY_US    (15 * 1000000LL)
#define DENIED_RETRY_US  (60 * 1000000LL)
#define FAST_RETRIES     4                 /* 1, 2, 4, 8 s, then SLOW_RETRY_US */
#define MESSAGE_CAP      (96 * 1024)
#define RX_QUEUE_ITEMS   96
#define PLAYBACK_MS      10000
#define FRAME_SAMPLES    320               /* 20 ms at 16 kHz */
#define MIC_BUFFER_BYTES (16000 * 2)       /* 1 s */
#define UNMUTE_DELAY_US  400000            /* the room echo of her last word must not count as speech */
#define CAPTION_CAP      4096
/* The amplifier crackles near full scale; the board's own sounds peak near 8000. */
#define OUT_PEAK         9000.0f
#define OUT_RELEASE      0.99985f

typedef enum { CMD_OPEN, CMD_CLOSE, CMD_NET, CMD_TALK, CMD_ASK, CMD_PAUSE, CMD_WS_CONNECTED, CMD_WS_LOST, CMD_SIGNED_IN, CMD_DENIED, CMD_LANG } cmd_type_t;
typedef struct { uint8_t type; uint8_t arg; uint32_t epoch; } cmd_t;
typedef struct { uint32_t epoch; uint8_t binary; uint32_t len; char *data; } rx_item_t;

static QueueHandle_t s_cmds, s_rx;
static SemaphoreHandle_t s_ws_lock;
static StreamBufferHandle_t s_mic;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static tia_link_status_t s_status;
static char s_suggest[TIA_SUGGESTIONS][TIA_SUGGESTION_CAP]; /* guarded by s_mux */
static int s_suggest_count;
static uint32_t s_suggest_rev;
static char s_ask[TIA_SUGGESTION_CAP];                    /* guarded by s_mux */
static char s_lang[8] = "auto";                           /* guarded by s_mux */
/* This badge with the relay: registered once, kept in NVS (namespace "asktia"). Used by the WebSocket task only. */
static char s_device[48], s_secret[72], s_uuid[40], s_mac_text[18];

/* Control task state. */
static esp_websocket_client_handle_t s_ws;
static volatile bool s_signed_in;     /* the relay accepted this badge; guarded by s_ws_lock for sends */
static volatile uint32_t s_epoch;
static bool s_want_open, s_network, s_audio_on;
static volatile bool s_paused;
static volatile bool s_conversation;  /* a conversation is open on the relay */
static bool s_resume;                 /* start one on the next sign-in: the app just opened, or the link dropped mid-conversation */
static unsigned s_failures;
static int64_t s_retry_at_us, s_ready_deadline_us;

/* WebSocket handler state (library task). */
static char *s_msg;
static size_t s_msg_len;
static bool s_msg_binary, s_msg_overflow;

/* rx task state. */
static float s_peak_env;
static char *s_tia_text, *s_you_text;
static bool s_caption_open, s_user_last;
static unsigned s_reply_no;
static volatile int64_t s_unmute_at_us;

/* ---- status ------------------------------------------------------------------------------------ */

static void set_link(tia_link_phase_t link)
{
    portENTER_CRITICAL(&s_mux);
    if (s_status.link != link) { s_status.link = link; s_status.revision++; }
    portEXIT_CRITICAL(&s_mux);
}

static void set_state(tia_state_t st)
{
    portENTER_CRITICAL(&s_mux);
    if (s_status.state != st) { s_status.state = st; s_status.revision++; }
    if (st != TIA_IDLE && s_status.limit != TIA_LIMIT_NONE) { s_status.limit = TIA_LIMIT_NONE; s_status.revision++; }
    portEXIT_CRITICAL(&s_mux);
}

static void set_error(bool e)
{
    portENTER_CRITICAL(&s_mux);
    if (s_status.error != e) { s_status.error = e; s_status.revision++; }
    portEXIT_CRITICAL(&s_mux);
}

static tia_state_t get_state(void)
{
    portENTER_CRITICAL(&s_mux);
    const tia_state_t st = s_status.state;
    portEXIT_CRITICAL(&s_mux);
    return st;
}

static void post(cmd_type_t type, uint8_t arg, uint32_t epoch)
{
    const cmd_t c = { .type = (uint8_t)type, .arg = arg, .epoch = epoch };
    if (xQueueSend(s_cmds, &c, pdMS_TO_TICKS(100)) != pdTRUE) ESP_LOGW(TAG, "command queue full (%d)", (int)type);
}

/* ---- sending ----------------------------------------------------------------------------------- */

static bool ws_send(const char *data, size_t len, bool binary, bool need_sign_in)
{
    bool sent = false;
    if (xSemaphoreTake(s_ws_lock, pdMS_TO_TICKS(200)) != pdTRUE) return false;
    if (s_ws && (s_signed_in || !need_sign_in) && esp_websocket_client_is_connected(s_ws)) {
        const int n = binary ? esp_websocket_client_send_bin(s_ws, data, (int)len, pdMS_TO_TICKS(2000))
                             : esp_websocket_client_send_text(s_ws, data, (int)len, pdMS_TO_TICKS(2000));
        sent = n == (int)len;
    }
    xSemaphoreGive(s_ws_lock);
    return sent;
}

static bool send_json(const char *json, bool need_sign_in)
{
    return ws_send(json, strlen(json), false, need_sign_in);
}

/* ---- WebSocket events (library task) ------------------------------------------------------------ */

static void queue_message(uint32_t epoch)
{
    rx_item_t item = { .epoch = epoch, .binary = s_msg_binary, .len = (uint32_t)s_msg_len };
    item.data = heap_caps_malloc(s_msg_len + 1, PSRAM_CAPS);
    if (!item.data) { ESP_LOGW(TAG, "no memory for a %u-byte message", (unsigned)s_msg_len); return; }
    memcpy(item.data, s_msg, s_msg_len);
    item.data[s_msg_len] = 0;
    if (xQueueSend(s_rx, &item, pdMS_TO_TICKS(500)) != pdTRUE) {
        ESP_LOGW(TAG, "rx queue full; dropped a message");
        heap_caps_free(item.data);
    }
}

static void on_data(const esp_websocket_event_data_t *d, uint32_t epoch)
{
    switch (d->op_code) {
    case 0x1: case 0x2:
        if (d->payload_offset == 0) { s_msg_len = 0; s_msg_overflow = false; s_msg_binary = d->op_code == 0x2; }
        break;
    case 0x0: break;
    case 0x8: post(CMD_WS_LOST, 0, epoch); return;
    default: return;
    }
    if (d->data_len > 0) {
        if (s_msg_len + (size_t)d->data_len > MESSAGE_CAP) s_msg_overflow = true;
        else { memcpy(s_msg + s_msg_len, d->data_ptr, (size_t)d->data_len); s_msg_len += (size_t)d->data_len; }
    }
    if (d->payload_offset + d->data_len >= d->payload_len && d->fin) {
        if (s_msg_overflow) ESP_LOGW(TAG, "dropped a message larger than %d bytes", MESSAGE_CAP);
        else queue_message(epoch);
        s_msg_len = 0;
    }
}

static void ws_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)base;
    const uint32_t epoch = (uint32_t)(uintptr_t)arg;
    if (epoch != s_epoch) return;
    switch (id) {
    case WEBSOCKET_EVENT_CONNECTED: post(CMD_WS_CONNECTED, 0, epoch); break;
    case WEBSOCKET_EVENT_DATA: on_data((const esp_websocket_event_data_t *)data, epoch); break;
    case WEBSOCKET_EVENT_DISCONNECTED: case WEBSOCKET_EVENT_CLOSED: case WEBSOCKET_EVENT_ERROR: {
        const esp_websocket_event_data_t *d = (const esp_websocket_event_data_t *)data;
        ESP_LOGW(TAG, "websocket event %d: error type %d, tls 0x%x, sock errno %d", (int)id,
                 d ? (int)d->error_handle.error_type : -1, d ? (unsigned)d->error_handle.esp_tls_last_esp_err : 0,
                 d ? d->error_handle.esp_transport_sock_errno : 0);
        post(CMD_WS_LOST, 0, epoch);
        break;
    }
    default: break;
    }
}

/* ---- relay messages (rx task) ------------------------------------------------------------------- */

static void limit(int16_t *pcm, size_t count)
{
    float env = s_peak_env;
    for (size_t i = 0; i < count; i++) {
        const float a = (float)(pcm[i] < 0 ? -pcm[i] : pcm[i]);
        env = a > env ? a : env * OUT_RELEASE;
        if (env > OUT_PEAK) pcm[i] = (int16_t)((float)pcm[i] * (OUT_PEAK / env));
    }
    s_peak_env = env;
}

static void play(int16_t *pcm, size_t count, uint32_t epoch)
{
    if (s_paused || !s_audio_on) return;
    limit(pcm, count);
    while (count > 0 && epoch == s_epoch && !s_paused) {
        const size_t n = sugarat_audio_stream_write(pcm, count);
        tianyi_captions_audio(n);
        pcm += n; count -= n;
        if (count > 0) vTaskDelay(pdMS_TO_TICKS(10));
    }
}

static void append(char *buf, const char *text)
{
    size_t have = strlen(buf), add = strlen(text);
    if (have + add + 1 > CAPTION_CAP) {
        /* Keep the newest text; cut at a UTF-8 boundary. */
        size_t drop = have + add + 1 - CAPTION_CAP;
        if (drop > have) drop = have;
        while (drop < have && ((unsigned char)buf[drop] & 0xc0) == 0x80) drop++;
        memmove(buf, buf + drop, have - drop + 1);
        have -= drop;
        if (add + 1 > CAPTION_CAP) return;
    }
    memcpy(buf + have, text, add + 1);
}

static void end_caption(void)
{
    if (s_caption_open) { tianyi_captions_end(); s_caption_open = false; }
}

/* ---- identity ---------------------------------------------------------------------------------- */

#define NVS_NS "asktia"

static void nvs_text(const char *key, char *out, size_t cap)
{
    nvs_handle_t h; size_t len = cap; out[0] = 0;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) return;
    if (nvs_get_str(h, key, out, &len) != ESP_OK) out[0] = 0;
    nvs_close(h);
}

/* Writing flash needs a task whose stack is in internal RAM, and the link's tasks keep theirs in PSRAM: the
 * credentials (s_device/s_secret, empty to forget them) are saved by a short-lived task. */
static void save_task(void *arg)
{
    (void)arg;
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) == ESP_OK) {
        if (s_device[0]) { nvs_set_str(h, "device", s_device); nvs_set_str(h, "secret", s_secret); }
        else { nvs_erase_key(h, "device"); nvs_erase_key(h, "secret"); }
        nvs_commit(h); nvs_close(h);
    }
    vTaskDelete(NULL);
}

static void save_credentials(void)
{
    if (xTaskCreate(save_task, "tia_save", 3072, NULL, 3, NULL) != pdPASS) ESP_LOGW(TAG, "credentials not saved");
}

/* The badge's factory UUID (Sugarat keeps it in the agent_nvs partition); a random one, kept, if it has none. */
static void load_identity(void)
{
    uint8_t b[16]; size_t len = sizeof b; nvs_handle_t h; bool found = false;
    (void)nvs_flash_init_partition("agent_nvs");
    if (nvs_open_from_partition("agent_nvs", "agent_link", NVS_READONLY, &h) == ESP_OK) {
        found = nvs_get_blob(h, "dev_uuid", b, &len) == ESP_OK && len == sizeof b;
        nvs_close(h);
    }
    if (found) {
        snprintf(s_uuid, sizeof s_uuid, "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
                 b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
    } else {
        nvs_text("uuid", s_uuid, sizeof s_uuid);
        if (!s_uuid[0]) {
            esp_fill_random(b, sizeof b); b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
            snprintf(s_uuid, sizeof s_uuid, "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
                     b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
            if (nvs_open(NVS_NS, NVS_READWRITE, &h) == ESP_OK) { nvs_set_str(h, "uuid", s_uuid); nvs_commit(h); nvs_close(h); }
        }
    }
    uint8_t m[6] = { 0 };
    esp_read_mac(m, ESP_MAC_WIFI_STA);
    snprintf(s_mac_text, sizeof s_mac_text, "%02X:%02X:%02X:%02X:%02X:%02X", m[0], m[1], m[2], m[3], m[4], m[5]);
    nvs_text("device", s_device, sizeof s_device);
    nvs_text("secret", s_secret, sizeof s_secret);
}

/* Answer the relay's challenge: HMAC with this badge's secret, or register first if it has none. */
static void sign_in(const char *nonce)
{
    char json[200];
    if (!s_device[0] || !s_secret[0]) {
        snprintf(json, sizeof json, "{\"t\":\"register\",\"uuid\":\"%s\",\"mac\":\"%s\",\"fw\":\"%s\"}",
                 s_uuid, s_mac_text, esp_app_get_description()->version);
        if (!send_json(json, false)) ESP_LOGW(TAG, "registration not sent");
        else ESP_LOGI(TAG, "registering this badge");
        return;
    }
    unsigned char key[36], mac[32];
    const size_t key_len = strlen(s_secret) / 2 > sizeof key ? sizeof key : strlen(s_secret) / 2;
    for (size_t i = 0; i < key_len; i++) { unsigned v = 0; sscanf(s_secret + 2 * i, "%2x", &v); key[i] = (unsigned char)v; }
    mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), key, key_len, (const unsigned char *)nonce, strlen(nonce), mac);
    memset(key, 0, sizeof key);
    int n = snprintf(json, sizeof json, "{\"t\":\"auth\",\"device\":\"%s\",\"mac\":\"", s_device);
    for (int i = 0; i < 32; i++) n += snprintf(json + n, sizeof json - n, "%02x", mac[i]);
    snprintf(json + n, sizeof json - n, "\"}");
    if (!send_json(json, false)) ESP_LOGW(TAG, "auth not sent");
}

static void handle_text(const char *text, uint32_t epoch)
{
    cJSON *json = cJSON_Parse(text);
    const cJSON *t = json ? cJSON_GetObjectItemCaseSensitive(json, "t") : NULL;
    if (!cJSON_IsString(t)) { cJSON_Delete(json); return; }
    const char *type = t->valuestring;
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(json, "text");
    if (strcmp(type, "challenge") == 0) {
        const cJSON *n = cJSON_GetObjectItemCaseSensitive(json, "n");
        if (cJSON_IsString(n)) sign_in(n->valuestring);
    } else if (strcmp(type, "registered") == 0) {
        const cJSON *d = cJSON_GetObjectItemCaseSensitive(json, "device"), *k = cJSON_GetObjectItemCaseSensitive(json, "secret");
        if (cJSON_IsString(d) && cJSON_IsString(k) && strlen(d->valuestring) < sizeof s_device && strlen(k->valuestring) < sizeof s_secret) {
            snprintf(s_device, sizeof s_device, "%s", d->valuestring);
            snprintf(s_secret, sizeof s_secret, "%s", k->valuestring);
            save_credentials();
            ESP_LOGI(TAG, "registered as %s", s_device);
        }
    } else if (strcmp(type, "limit") == 0) {
        const cJSON *w = cJSON_GetObjectItemCaseSensitive(json, "why");
        const char *why = cJSON_IsString(w) ? w->valuestring : "";
        const tia_limit_t limit = strcmp(why, "device_day") == 0 ? TIA_LIMIT_BADGE_DAY : TIA_LIMIT_SERVICE_DAY;
        ESP_LOGW(TAG, "relay limit: %s", why);
        portENTER_CRITICAL(&s_mux); s_status.limit = limit; s_status.revision++; portEXIT_CRITICAL(&s_mux);
    } else if (strcmp(type, "ready") == 0) {
        post(CMD_SIGNED_IN, 0, epoch);
    } else if (strcmp(type, "denied") == 0) {
        /* Credentials the relay no longer accepts (revoked or reset): forget them and register again next time. */
        const bool had = s_device[0] != 0;
        if (had) { ESP_LOGW(TAG, "relay refused %s; registering again", s_device); s_device[0] = s_secret[0] = 0; save_credentials(); }
        post(CMD_DENIED, had, epoch);
    } else if (strcmp(type, "state") == 0) {
        const cJSON *s = cJSON_GetObjectItemCaseSensitive(json, "s");
        const char *st = cJSON_IsString(s) ? s->valuestring : "";
        const tia_state_t next = strcmp(st, "listening") == 0 ? TIA_LISTENING : strcmp(st, "thinking") == 0 ? TIA_THINKING
                               : strcmp(st, "speaking") == 0 ? TIA_SPEAKING : TIA_IDLE;
        const tia_state_t prev = get_state();
        if (prev == TIA_SPEAKING && next != TIA_SPEAKING) end_caption();
        if (next == TIA_IDLE) s_conversation = false;
        if (next != TIA_IDLE && !s_paused) s_conversation = true;
        if (s_paused && next != TIA_IDLE) { cJSON_Delete(json); return; }
        if (next != prev) ESP_LOGI(TAG, "Tia: %s", st);
        set_state(next);
    } else if (strcmp(type, "tia") == 0 && cJSON_IsString(v) && !s_paused) {
        if (!s_caption_open || s_user_last) {
            char id[16];
            snprintf(id, sizeof id, "r%u", ++s_reply_no);
            tianyi_captions_begin(id);
            s_tia_text[0] = 0; s_caption_open = true; s_user_last = false;
        }
        append(s_tia_text, v->valuestring);
        char id[16];
        snprintf(id, sizeof id, "r%u", s_reply_no);
        tianyi_captions_text(s_tia_text, id, true, false);
    } else if (strcmp(type, "you") == 0 && cJSON_IsString(v) && !s_paused) {
        if (!s_user_last) { s_you_text[0] = 0; s_user_last = true; end_caption(); }
        append(s_you_text, v->valuestring);
        tianyi_captions_text(s_you_text, NULL, false, false);
    } else if (strcmp(type, "suggest") == 0) {
        const cJSON *items = cJSON_GetObjectItemCaseSensitive(json, "items");
        char next[TIA_SUGGESTIONS][TIA_SUGGESTION_CAP] = { 0 };
        int n = 0;
        const cJSON *it;
        cJSON_ArrayForEach(it, items) {
            if (n < TIA_SUGGESTIONS && cJSON_IsString(it) && it->valuestring[0]) {
                snprintf(next[n], TIA_SUGGESTION_CAP, "%s", it->valuestring);
                /* Never leave half a UTF-8 character at the cut. */
                size_t len = strlen(next[n]);
                if (len == TIA_SUGGESTION_CAP - 1) { while (len && ((unsigned char)next[n][len - 1] & 0xc0) == 0x80) len--; if (len) len--; next[n][len] = 0; }
                n++;
            }
        }
        portENTER_CRITICAL(&s_mux);
        memcpy(s_suggest, next, sizeof next); s_suggest_count = n; s_suggest_rev++;
        portEXIT_CRITICAL(&s_mux);
    } else if (strcmp(type, "error") == 0) {
        ESP_LOGW(TAG, "relay error: %s", cJSON_IsString(v) ? v->valuestring : "?");
        set_error(true);
    }
    cJSON_Delete(json);
}

static void rx_task(void *arg)
{
    (void)arg;
    rx_item_t item;
    for (;;) {
        if (xQueueReceive(s_rx, &item, portMAX_DELAY) != pdTRUE) continue;
        if (item.epoch == s_epoch) {
            if (item.binary) play((int16_t *)item.data, item.len / 2, item.epoch);
            else handle_text(item.data, item.epoch);
        }
        heap_caps_free(item.data);
    }
}

/* ---- microphone (audio task callback + uplink task) --------------------------------------------- */

static void on_mic(const int16_t *samples, size_t count, void *user)
{
    (void)user;
    xStreamBufferSend(s_mic, samples, count * sizeof(int16_t), 0); /* never blocks; drops when full */
}

static void uplink_task(void *arg)
{
    (void)arg;
    static int16_t frame[FRAME_SAMPLES];
    static const int16_t silence[FRAME_SAMPLES];
    unsigned sent = 0, failed = 0;
    int64_t report_us = 0;
    for (;;) {
        const size_t got = xStreamBufferReceive(s_mic, frame, sizeof frame, pdMS_TO_TICKS(200));
        if (got < sizeof frame) continue;
        if (!s_signed_in || !s_conversation || s_paused) continue;
        const int64_t now = esp_timer_get_time();
        sugarat_audio_status_t audio = { 0 };
        sugarat_audio_get_status(&audio);
        const bool playing = get_state() == TIA_SPEAKING || sugarat_audio_stream_queued() > 0 || audio.out_active;
        if (playing) s_unmute_at_us = now + UNMUTE_DELAY_US;
        const bool muted = playing || now < s_unmute_at_us;
        if (ws_send((const char *)(muted ? silence : frame), sizeof frame, true, true)) sent++; else failed++;
        if (now - report_us > 30000000LL) {
            ESP_LOGI(TAG, "uplink: %u frames sent, %u failed", sent, failed);
            sent = failed = 0; report_us = now;
        }
    }
}

/* ---- connection (control task) ------------------------------------------------------------------ */

static void set_radio_awake(bool awake)
{
    /* Wi-Fi power save wakes the radio in bursts that buzz through the speaker amplifier. */
    (void)esp_wifi_set_ps(awake ? WIFI_PS_NONE : WIFI_PS_MIN_MODEM);
}

static void audio_on(bool on)
{
    if (on && !s_audio_on) {
        const sugarat_audio_stream_config_t cfg = { .on_mic = on_mic, .playback_buffer_ms = PLAYBACK_MS };
        const esp_err_t err = sugarat_audio_stream_start(&cfg);
        if (err != ESP_OK) { ESP_LOGE(TAG, "audio stream failed: %s", esp_err_to_name(err)); return; }
        s_audio_on = true;
    } else if (!on && s_audio_on) {
        s_audio_on = false;
        sugarat_audio_stop();
    }
}

static void link_down(void)
{
    /* A reconnect resumes only a conversation the link cut off: the relay drops idle links every few minutes,
       and opening a conversation each time would use up the badge's daily time with nobody talking. */
    if (s_signed_in) s_resume = s_conversation;
    tianyi_captions_cancel();
    s_caption_open = false;
    xSemaphoreTake(s_ws_lock, portMAX_DELAY);
    esp_websocket_client_handle_t ws = s_ws;
    s_ws = NULL;
    s_signed_in = false;
    s_epoch++;
    xSemaphoreGive(s_ws_lock);
    if (ws) {
        (void)esp_websocket_client_stop(ws);
        (void)esp_websocket_client_destroy(ws);
    }
    s_conversation = false;
    s_ready_deadline_us = 0;
    set_state(TIA_IDLE);
    if (s_audio_on) sugarat_audio_stream_flush();
}

static void schedule_retry(int64_t delay)
{
    if (!delay) {
        s_failures++;
        delay = s_failures <= FAST_RETRIES ? (1000000LL << (s_failures - 1)) : SLOW_RETRY_US;
        set_link(TIA_LINK_RETRYING);
    }
    s_retry_at_us = esp_timer_get_time() + delay;
    ESP_LOGW(TAG, "relay retry in %lld ms", (long long)(delay / 1000));
}

static void connect_once(void)
{
    s_retry_at_us = 0;
    const esp_websocket_client_config_t cfg = {
        .uri = TIA_RELAY_WS,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .buffer_size = 4096,
        .task_stack = 6144,
        .task_prio = 5,
        .disable_auto_reconnect = true,
        .network_timeout_ms = 10000,
        .ping_interval_sec = 15,
        .pingpong_timeout_sec = 45,
    };
    xSemaphoreTake(s_ws_lock, portMAX_DELAY);
    const uint32_t epoch = ++s_epoch;
    s_ws = esp_websocket_client_init(&cfg);
    esp_websocket_client_handle_t ws = s_ws;
    xSemaphoreGive(s_ws_lock);
    if (!ws || esp_websocket_register_events(ws, WEBSOCKET_EVENT_ANY, ws_event, (void *)(uintptr_t)epoch) != ESP_OK ||
        esp_websocket_client_start(ws) != ESP_OK) {
        link_down();
        schedule_retry(0);
        return;
    }
    s_ready_deadline_us = esp_timer_get_time() + READY_TIMEOUT_US;
    if (s_status.link != TIA_LINK_RETRYING && s_status.link != TIA_LINK_DENIED) set_link(TIA_LINK_CONNECTING);
    ESP_LOGI(TAG, "connecting to relay; internal free %u", (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
}

static void start_conversation(void)
{
    set_error(false);
    s_user_last = false;
    if (send_json("{\"t\":\"start\"}", true)) {
        s_conversation = true;
        set_state(TIA_LISTENING);
        ESP_LOGI(TAG, "conversation started");
    }
}

/* Tell the relay the language picked on the badge (it ignores a repeat). */
static void send_language(void)
{
    char json[40];
    portENTER_CRITICAL(&s_mux);
    snprintf(json, sizeof json, "{\"t\":\"lang\",\"v\":\"%s\"}", s_lang);
    portEXIT_CRITICAL(&s_mux);
    if (send_json(json, true)) ESP_LOGI(TAG, "language %s", json);
}

static void stop_conversation(void)
{
    if (s_conversation) (void)send_json("{\"t\":\"stop\"}", true);
    s_conversation = false;
    tianyi_captions_cancel();
    s_caption_open = false;
    if (s_audio_on) sugarat_audio_stream_flush();
    set_state(TIA_IDLE);
}

static void handle(const cmd_t *c)
{
    switch ((cmd_type_t)c->type) {
    case CMD_OPEN:
        s_want_open = true; s_failures = 0; s_resume = true;
        portENTER_CRITICAL(&s_mux); s_status.open = true; s_status.revision++; portEXIT_CRITICAL(&s_mux);
        set_radio_awake(true);
        audio_on(true);
        if (s_network && !s_ws) connect_once();
        break;
    case CMD_CLOSE:
        s_want_open = false;
        stop_conversation();
        link_down();
        audio_on(false);
        set_radio_awake(false);
        set_link(TIA_LINK_OFF);
        portENTER_CRITICAL(&s_mux); s_status.open = false; s_status.revision++; portEXIT_CRITICAL(&s_mux);
        break;
    case CMD_NET:
        s_network = c->arg;
        if (!s_network) { link_down(); if (s_want_open) set_link(TIA_LINK_OFF); }
        else if (s_want_open && !s_ws) { s_failures = 0; connect_once(); }
        break;
    case CMD_TALK:
        if (s_signed_in && !s_paused) start_conversation();
        break;
    case CMD_ASK: {
        if (!s_signed_in || s_paused) break;
        char text[TIA_SUGGESTION_CAP];
        portENTER_CRITICAL(&s_mux); memcpy(text, s_ask, sizeof text); portEXIT_CRITICAL(&s_mux);
        cJSON *j = cJSON_CreateObject();
        cJSON_AddStringToObject(j, "t", "ask");
        cJSON_AddStringToObject(j, "text", text);
        char *out = cJSON_PrintUnformatted(j);
        cJSON_Delete(j);
        if (out && send_json(out, true)) {
            set_error(false);
            s_conversation = true; /* the relay opens one if needed */
            if (s_audio_on) sugarat_audio_stream_flush();
            s_user_last = false;
            set_state(TIA_LISTENING);
            ESP_LOGI(TAG, "asked: %s", text);
        }
        cJSON_free(out);
        break;
    }
    case CMD_PAUSE:
        s_paused = c->arg;
        if (s_paused) stop_conversation();
        else if (s_signed_in) start_conversation();
        break;
    case CMD_WS_CONNECTED:
        if (c->epoch == s_epoch) ESP_LOGI(TAG, "relay connected; signing in");
        break;
    case CMD_SIGNED_IN:
        if (c->epoch != s_epoch || !s_ws) break;
        xSemaphoreTake(s_ws_lock, portMAX_DELAY); s_signed_in = true; xSemaphoreGive(s_ws_lock);
        s_ready_deadline_us = 0; s_failures = 0;
        set_link(TIA_LINK_READY);
        ESP_LOGI(TAG, "signed in as %s", s_device);
        send_language();
        if (!s_paused && s_resume) start_conversation();
        s_resume = false;
        break;
    case CMD_LANG:
        /* The relay ends the conversation on a new language; start a fresh one in it. */
        if (!s_signed_in) break;
        send_language();
        if (!s_paused) start_conversation();
        break;
    case CMD_DENIED:
        if (c->epoch != s_epoch) break;
        link_down();
        if (c->arg) { schedule_retry(0); break; }   /* old credentials: register right away */
        ESP_LOGE(TAG, "relay refused this badge; retrying later");
        set_link(TIA_LINK_DENIED);
        schedule_retry(DENIED_RETRY_US);
        break;
    case CMD_WS_LOST:
        if (c->epoch != s_epoch || !s_ws) break;
        ESP_LOGW(TAG, "relay connection lost");
        link_down();
        if (s_want_open && s_network) schedule_retry(0);
        break;
    }
}

static void control_task(void *arg)
{
    (void)arg;
    cmd_t c;
    for (;;) {
        if (xQueueReceive(s_cmds, &c, pdMS_TO_TICKS(100)) == pdTRUE) handle(&c);
        const int64_t now = esp_timer_get_time();
        if (s_ws && s_ready_deadline_us && now > s_ready_deadline_us) {
            ESP_LOGW(TAG, "relay did not sign us in");
            link_down();
            schedule_retry(0);
        }
        if (!s_ws && s_want_open && s_network && s_retry_at_us && now >= s_retry_at_us) connect_once();
    }
}

/* ---- public ------------------------------------------------------------------------------------ */

esp_err_t tia_link_init(void)
{
    tianyi_captions_init();
    s_cmds = xQueueCreate(16, sizeof(cmd_t));
    s_rx = xQueueCreateWithCaps(RX_QUEUE_ITEMS, sizeof(rx_item_t), PSRAM_CAPS);
    s_ws_lock = xSemaphoreCreateMutex();
    s_mic = xStreamBufferCreateWithCaps(MIC_BUFFER_BYTES, FRAME_SAMPLES * sizeof(int16_t), PSRAM_CAPS);
    s_msg = heap_caps_malloc(MESSAGE_CAP, PSRAM_CAPS);
    s_tia_text = heap_caps_calloc(1, CAPTION_CAP, PSRAM_CAPS);
    s_you_text = heap_caps_calloc(1, CAPTION_CAP, PSRAM_CAPS);
    if (!s_cmds || !s_rx || !s_ws_lock || !s_mic || !s_msg || !s_tia_text || !s_you_text) return ESP_ERR_NO_MEM;
    /* None of these tasks writes flash, so their stacks can live in PSRAM. */
    if (xTaskCreatePinnedToCoreWithCaps(control_task, "tia_ctl", 8192, NULL, 4, NULL, tskNO_AFFINITY, PSRAM_CAPS) != pdPASS ||
        xTaskCreatePinnedToCoreWithCaps(rx_task, "tia_rx", 16 * 1024, NULL, 5, NULL, 1, PSRAM_CAPS) != pdPASS ||
        xTaskCreatePinnedToCoreWithCaps(uplink_task, "tia_up", 6144, NULL, 5, NULL, tskNO_AFFINITY, PSRAM_CAPS) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    load_identity();
    ESP_LOGI(TAG, "relay %s, badge %s", TIA_RELAY_WS, s_device[0] ? s_device : "(not registered yet)");
    return ESP_OK;
}

void tia_link_set_network(bool up) { post(CMD_NET, up, 0); }
void tia_link_open(void) { post(CMD_OPEN, 0, 0); }
void tia_link_close(void) { post(CMD_CLOSE, 0, 0); }
void tia_link_talk(void) { post(CMD_TALK, 0, 0); }
void tia_link_pause(bool paused) { post(CMD_PAUSE, paused, 0); }

void tia_link_set_language(const char *code)
{
    portENTER_CRITICAL(&s_mux);
    snprintf(s_lang, sizeof s_lang, "%s", code && *code ? code : "auto");
    portEXIT_CRITICAL(&s_mux);
    post(CMD_LANG, 0, 0);
}

void tia_link_ask(const char *text)
{
    portENTER_CRITICAL(&s_mux);
    snprintf(s_ask, sizeof s_ask, "%s", text ? text : "");
    portEXIT_CRITICAL(&s_mux);
    post(CMD_ASK, 0, 0);
}

int tia_link_suggestions(char out[TIA_SUGGESTIONS][TIA_SUGGESTION_CAP], uint32_t *revision)
{
    portENTER_CRITICAL(&s_mux);
    memcpy(out, s_suggest, sizeof s_suggest);
    const int n = s_suggest_count;
    if (revision) *revision = s_suggest_rev;
    portEXIT_CRITICAL(&s_mux);
    return n;
}

void tia_link_status(tia_link_status_t *out)
{
    portENTER_CRITICAL(&s_mux);
    *out = s_status;
    portEXIT_CRITICAL(&s_mux);
}
