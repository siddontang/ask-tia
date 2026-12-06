/*
 * Ask Tia relay link: one WebSocket to the Ask Tia relay (relay/server.py), which runs Tia's voice
 * (GPT-Live) and the TiDB knowledge-base lookups.
 *
 * Protocol (see relay/server.py): the relay sends a challenge; a new badge registers (its factory UUID and MAC) and
 * keeps the secret the relay returns, a registered one answers with HMAC-SHA256(secret, nonce); then {"t":"start"}
 * opens a conversation. Audio both ways is
 * binary PCM16 LE mono 16 kHz. The relay reports Tia's state and caption fragments as JSON.
 *
 * Without echo cancellation the microphone is muted (sent as silence) while Tia's voice plays, so
 * the conversation is turn by turn: she listens, looks things up, answers, and listens again.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    TIA_LINK_OFF = 0,     /* app not open, or no network */
    TIA_LINK_CONNECTING,  /* WebSocket and device check in progress */
    TIA_LINK_READY,       /* signed in to the relay */
    TIA_LINK_RETRYING,    /* lost or failed; retrying */
    TIA_LINK_DENIED,      /* the relay refused this badge (blocked, or too many new badges); retrying slowly */
} tia_link_phase_t;

typedef enum {
    TIA_IDLE = 0,   /* no conversation (closed after a quiet minute); tap to talk */
    TIA_LISTENING,
    TIA_THINKING,   /* looking it up */
    TIA_SPEAKING,
} tia_state_t;

typedef enum {
    TIA_LIMIT_NONE = 0,
    TIA_LIMIT_BADGE_DAY,     /* this badge used today's minutes */
    TIA_LIMIT_SERVICE_DAY,   /* the service used today's minutes */
} tia_limit_t;

typedef struct {
    bool open;
    tia_link_phase_t link;
    tia_state_t state;
    bool error;        /* the relay reported a voice-service error since the last start */
    tia_limit_t limit; /* why the relay declined the last conversation; cleared when one starts */
    uint32_t revision; /* increments on every change */
} tia_link_status_t;

/** Create tasks and buffers. Call once after sugarat_audio_init(). */
esp_err_t tia_link_init(void);

/** Wi-Fi up or down. The link connects only while the network is up. */
void tia_link_set_network(bool up);

/** Open the app: connect, sign in and start a conversation. Safe from any task. */
void tia_link_open(void);

/** Close the app: end the conversation and the connection. */
void tia_link_close(void);

/** Start a new conversation (after the relay closed a quiet one). */
void tia_link_talk(void);

/** Pause (stop the conversation, mute) or resume (start a new one). */
void tia_link_pause(bool paused);

void tia_link_status(tia_link_status_t *out);

#define TIA_SUGGESTIONS    3
#define TIA_SUGGESTION_CAP 96

/**
 * The language Tia answers in: "auto" (follow the visitor, English by default), "en", "zh" or "ja".
 * Sent at every sign-in; a change ends the current conversation and starts a new one in that language.
 */
void tia_link_set_language(const char *code);

/** Ask a question as if spoken (a tapped suggestion). Starts a conversation if none is open. */
void tia_link_ask(const char *text);

/**
 * Copy the questions the relay currently suggests. Returns how many (0..TIA_SUGGESTIONS);
 * *revision changes whenever a new set arrives.
 */
int tia_link_suggestions(char out[TIA_SUGGESTIONS][TIA_SUGGESTION_CAP], uint32_t *revision);

#ifdef __cplusplus
}
#endif
