# Sugarat changes to the SDGOODS firmware foundation

This firmware is built on the SDGOODS ESP32-S3 round-badge foundation (https://github.com/SDGOODS/SDGOODS-ESP32S3,
Apache-2.0; see LICENSING.md, NOTICE and TRADEMARK.md) for the 32 MB flash, 8 MB octal PSRAM, ST77916 360x360 display
and CST816 touch badge. Files carrying a "Modified by Sugarat" notice were changed; everything under main/ except the
platform registration glue, and components/tia_link, is Ask Tia's own code.

What changed from the foundation:
- The application is Ask Tia (main/apps/ask_tia.cc): one screen, opened at boot and returned to after Exit; it runs as a
  Sugarat launcher app (main/tianyi/launcher_descriptor.c, app id tidb.tia).
- ESP-IDF is pinned to 5.5.4. LVGL 8.3.11 core sources are vendored in components/lvgl (no registry download), trimmed to
  what this build uses: only the Montserrat 8 and 14 fonts, no sample TTFs, demos, examples, tests or docs. Its GIF
  decoder keeps the PSRAM patch, although GIF is off in this build.
- components/espressif__esp_websocket_client (1.8.0) and components/tcp_transport (IDF 5.5.4 sources with a local
  WebSocket sender) carry voice-latency changes: TCP_NODELAY and one TLS write per frame.
- sdkconfig.defaults: Wi-Fi, lwIP and mbedTLS buffers allocated from PSRAM (internal DMA memory stays free for the
  display), and a single WebSocket client lock (a separate TX lock crashed when a send raced the close).
- Platform fixes: failed FAT mounts and NVS initialization do not erase user data; the panel color-done callback requests
  the context switch that esp_lcd drops; internal-RAM panel writes skip the heap statistics walk;
  sdgoods_lvgl_fast_loop() keeps the 2 ms loop for continuously animating apps.
- Removed from the foundation: the app template, the persistence example and its components that this app does not use
  (game, pixel-art and Wi-Fi setup UI libraries).

No credentials, personal paths, build outputs or device dumps are distributed. The image holds no secret: each badge
registers itself with the relay on first use and keeps its own secret in NVS. tools/build.sh takes an optional relay
address (TIA_RELAY_WS) from the environment or ~/.tia/.env.

A successful build establishes compilation only. Back up a device before writing it (see the repository README) and
verify boot, display, touch, audio and the relay link on the badge.
