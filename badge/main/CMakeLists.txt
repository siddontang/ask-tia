# main/ —— 应用层（二次开发主要在这里）
#
# 平台层（屏 / 触摸 / 音频 / LVGL 移植 / 应用框架 / 字体）是独立组件：
#   components/sdgoods_board/
# 应用层通过 REQUIRES sdgoods_board 使用它，一行 #include "sdgoods_board.h" 即可。

idf_component_register(
    SRCS
        "main.c"

        # --- 应用注册表（新增应用要在这里接线） ---
        "apps/apps_registry.c"

        # --- helloapp 应用（本工程唯一应用：开机直入） ---
        "apps/ui_helloapp.cc"
        "tianyi/launcher_descriptor.c" "tianyi/round_view.cc" "tianyi/stripe_canvas.cc"
        "tianyi/anime_runtime.cc" "tianyi/font_runtime.cc"

    EMBED_FILES "tianyi/font.z" "tianyi/anime.z"
    INCLUDE_DIRS
        "tianyi"
        "apps"                  # 让 #include "ui_xxx.h" 直接可用
        "."                     # 让 #include "app_data_store.h" 直接可用

    REQUIRES
        sugarat_audio tia_link sugarat_wifi esp_rom
        sdgoods_board
        sdgoods_launcher
        driver
        esp_event
        esp_timer
        freertos
        hal
        heap
        log
        lvgl
        nvs_flash
)

# ---- 自动编译版本号 (MMDDHHMM)，每次编译刷新 ----
# 生成 build_version.h 到组件构建目录，并让组件库在编译前依赖它，
# 同时把构建目录加入头文件搜索路径，使 main/apps/*.c 能 #include "build_version.h"。
set(_bv_dir ${CMAKE_CURRENT_BINARY_DIR})
add_custom_target(gen_build_version ALL
    COMMAND ${CMAKE_COMMAND}
        -D BIN_DIR=${_bv_dir}
        -P ${CMAKE_CURRENT_SOURCE_DIR}/gen_build_version.cmake
    BYPRODUCTS ${_bv_dir}/build_version.h
    COMMENT "Generating build version stamp (MMDDHHMM)"
)
add_dependencies(${COMPONENT_LIB} gen_build_version)
target_include_directories(${COMPONENT_LIB} PRIVATE ${_bv_dir})

target_link_libraries(${COMPONENT_LIB} INTERFACE "-u tianyi_launcher_descriptor")
