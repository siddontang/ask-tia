# Ask Tia relay link. The relay address can be overridden at configure time (TIA_RELAY_WS); each badge registers
# itself with the relay on first use and keeps its own credentials in NVS, so the image holds no secret.
if(DEFINED ENV{TIA_RELAY_WS} AND NOT "$ENV{TIA_RELAY_WS}" STREQUAL "")
    set(TIA_RELAY_WS "$ENV{TIA_RELAY_WS}")
else()
    set(TIA_RELAY_WS "wss://ask-tia-relay.vercel.app/badge")
endif()
idf_component_register(
    SRCS "src/tia_link.c" "src/tianyi_captions.cc"
    INCLUDE_DIRS "include"
    PRIV_INCLUDE_DIRS "src" "${CMAKE_CURRENT_BINARY_DIR}"
    PRIV_REQUIRES sugarat_audio json esp_wifi esp_timer mbedtls esp_netif nvs_flash esp_app_format espressif__esp_websocket_client
)
configure_file(${CMAKE_CURRENT_SOURCE_DIR}/src/tia_config.h.in ${CMAKE_CURRENT_BINARY_DIR}/tia_config.h @ONLY)
