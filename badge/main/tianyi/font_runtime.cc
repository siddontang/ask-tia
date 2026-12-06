#include "font_runtime.h"
#include "font_meta.h"
#include "esp_heap_caps.h"
#include "miniz.h"
extern const uint8_t font_start[] asm("_binary_font_z_start");
extern const uint8_t font_end[] asm("_binary_font_z_end");
const raster_font_t* tianyi_font_init() {
    static raster_font_t font{};
    if(font.bitmap) return &font;
    auto* raw=static_cast<uint8_t*>(heap_caps_malloc(FONT_RAW_BYTES+FONT_GLYPH_COUNT,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT));
    if(!raw) return nullptr;
    auto* decoder=static_cast<tinfl_decompressor*>(heap_caps_calloc(1,sizeof(tinfl_decompressor),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT));
    if(!decoder){heap_caps_free(raw);return nullptr;}
    tinfl_init(decoder);
    size_t input=font_end-font_start,output=FONT_RAW_BYTES;
    const auto result=tinfl_decompress(decoder,font_start,&input,raw,raw,&output,
        TINFL_FLAG_PARSE_ZLIB_HEADER|TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
    heap_caps_free(decoder);
    if(result!=TINFL_STATUS_DONE || output!=FONT_RAW_BYTES){heap_caps_free(raw);return nullptr;}
    auto* zero=raw+FONT_RAW_BYTES;
    __builtin_memset(zero,0,FONT_GLYPH_COUNT);
    font={raw,reinterpret_cast<const raster_glyph_t*>(raw+FONT_GLYPH_OFFSET),
          reinterpret_cast<const uint16_t*>(raw+FONT_SPARSE_OFFSET),zero,zero,
          reinterpret_cast<const int8_t*>(zero),FONT_SPARSE_COUNT,FONT_GLYPH_COUNT,0,20,4};
    return &font;
}
