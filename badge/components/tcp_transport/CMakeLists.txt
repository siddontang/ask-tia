# Reuse ESP-IDF 5.5.4 transport sources; only the WebSocket sender is overridden locally.
set(transport_upstream "$ENV{IDF_PATH}/components/tcp_transport")
set(srcs
    "${transport_upstream}/transport.c"
    "${transport_upstream}/transport_ssl.c"
    "${transport_upstream}/transport_internal.c")

if(CONFIG_LWIP_IPV4)
list(APPEND srcs
    "${transport_upstream}/transport_socks_proxy.c")
endif()

if(CONFIG_WS_TRANSPORT)
list(APPEND srcs
    "transport_ws.c")
endif()

set(req esp-tls)
if(NOT ${IDF_TARGET} STREQUAL "linux")
    list(APPEND req lwip esp_timer)
endif()

idf_component_register(SRCS "${srcs}"
                    INCLUDE_DIRS "${transport_upstream}/include"
                    PRIV_INCLUDE_DIRS "${transport_upstream}/private_include"
                    REQUIRES ${req})

if(${IDF_TARGET} STREQUAL "linux")
    # Check if LWIP in the build for linux target to add esp_timer to the dependencies
    # since socks_proxy transport needs it and lwip & linux build could use it
    idf_build_get_property(build_components BUILD_COMPONENTS)
    if("lwip" IN_LIST build_components)
        idf_component_get_property(esp_timer esp_timer COMPONENT_LIB)
        target_link_libraries(${COMPONENT_LIB} PUBLIC ${esp_timer})
    endif()
endif()
