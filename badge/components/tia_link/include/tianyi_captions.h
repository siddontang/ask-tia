#pragma once
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#ifdef __cplusplus
extern "C" {
#endif
void tianyi_captions_init(void);
void tianyi_captions_begin(const char *id);
void tianyi_captions_audio(size_t samples);
void tianyi_captions_end(void);
void tianyi_captions_cancel(void);
void tianyi_captions_text(const char *text, const char *id, bool assistant, bool final);
bool tianyi_captions_snapshot(size_t queued_samples, int64_t now, char *out, size_t cap, bool *assistant);
#ifdef __cplusplus
}
#endif
