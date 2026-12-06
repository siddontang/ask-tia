# Ask Tia relay link. The relay address and this badge's identity come from the environment at
# configure time (tools/build.sh loads ~/.tia/.env); the secret never enters the source tree.
foreach(var TIA_DEVICE_ID TIA_DEVICE_SECRET)
    if(NOT DEFINED ENV{${var}} OR "$ENV{${var}}" STREQUAL "")
        message(FATAL_ERROR "${var} is not set: build with tools/build.sh (it loads ~/.tia/.env)")
    endif()
endforeach()
if(DEFINED ENV{TIA_RELAY_WS} AND NOT "$ENV{TIA_RELAY_WS}" STREQUAL "")
    set(TIA_RELAY_WS "$ENV{TIA_RELAY_WS}")
else()
    set(TIA_RELAY_WS "wss://ask-tia-relay.vercel.app/badge")
endif()
set(TIA_DEVICE_ID "$ENV{TIA_DEVICE_ID}")
set(TIA_DEVICE_SECRET "$ENV{TIA_DEVICE_SECRET}")
idf_component_register(
    SRCS "src/tia_link.c" "src/tianyi_captions.cc"
    INCLUDE_DIRS "include"
    PRIV_INCLUDE_DIRS "src" "${CMAKE_CURRENT_BINARY_DIR}"
    PRIV_REQUIRES sugarat_audio json esp_wifi esp_timer mbedtls esp_netif espressif__esp_websocket_client
)
configure_file(${CMAKE_CURRENT_SOURCE_DIR}/src/tia_config.h.in ${CMAKE_CURRENT_BINARY_DIR}/tia_config.h @ONLY)
