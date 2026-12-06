#include "round_view.h"
#include "esp_heap_caps.h"
#include "miniz.h"
extern const uint8_t anime_start[] asm("_binary_anime_z_start");
extern const uint8_t anime_end[] asm("_binary_anime_z_end");
const uint8_t* tianyi::InitPortrait() {
    static uint8_t* portrait=nullptr;
    if(portrait)return portrait;
    auto* raw=static_cast<uint8_t*>(heap_caps_malloc(kArtBytes,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT));
    auto* decoder=static_cast<tinfl_decompressor*>(heap_caps_calloc(1,sizeof(tinfl_decompressor),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT));
    if(!raw||!decoder){heap_caps_free(raw);heap_caps_free(decoder);return nullptr;}
    tinfl_init(decoder);size_t input=anime_end-anime_start,output=kArtBytes;
    auto result=tinfl_decompress(decoder,anime_start,&input,raw,raw,&output,TINFL_FLAG_PARSE_ZLIB_HEADER|TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
    heap_caps_free(decoder);
    if(result!=TINFL_STATUS_DONE||output!=kArtBytes){heap_caps_free(raw);return nullptr;}
    return portrait=raw;
}
