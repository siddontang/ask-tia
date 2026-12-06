/* Ask Tia: Tia's round portrait, state and captions over the relay link (components/tia_link).
 * The BSP shell remains the owner of power, Exit and volume. */
#include "ui_helloapp.h"
extern "C" {
#include "sdgoods_board.h"
#include "sdgoods_cc.h"
}
#include "sugarat_wifi.h"
#include "tia_link.h"
#include "sugarat_audio.h"
#include "tianyi_captions.h"
#include "round_view.h"
#include "font_runtime.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include <cstring>
#include <algorithm>
#include <cstdio>
namespace {
lv_obj_t *screen,*portrait;
lv_img_dsc_t image{};
uint8_t *frame;
const raster_font_t *font;
const uint8_t *art;
tianyi::Animator animator;
tianyi::Layout layout;
tianyi::Expression previous_expression;
tianyi::State previous_state=tianyi::State::Idle;
bool heard_reply=false;
sugarat_wifi_t *wifi;
bool paused=false,assistant=true;
char subtitle[512]{};
uint32_t last_ms;
bool first_frame=true;
bool previous_assistant;
void network(sugarat_wifi_t*,const sugarat_wifi_event_t* e,void*) {
    if(e->id==SUGARAT_WIFI_EVENT_CONNECTED) tia_link_set_network(true);
    else if(e->id==SUGARAT_WIFI_EVENT_DISCONNECTED||e->id==SUGARAT_WIFI_EVENT_FAILED)
        tia_link_set_network(false);
}
void exit_app() {tia_link_close();screen=nullptr;}
void toggle_pause() {
    paused=!paused;
    tia_link_pause(paused);
    if(paused) subtitle[0]=0;
    last_ms=0;
}
bool side_key() {
    if(sdgoods_cc_power_short()) return true;
    toggle_pause();
    return true; // Never fall through to the launcher's default Exit action.
}
void tapped(lv_event_t*) {
    // Touching a connecting/listening avatar must not silently cancel the conversation.
    if(paused) {toggle_pause();return;}
    tia_link_status_t link{};tia_link_status(&link);
    if(link.link==TIA_LINK_READY&&link.state==TIA_IDLE) tia_link_talk();
}

}
extern "C" void ui_helloapp_start() {
    if(screen){lv_scr_load(screen);return;}
    font=tianyi_font_init();art=tianyi::InitPortrait();
    frame=static_cast<uint8_t*>(heap_caps_calloc(360*360,2,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT));
    ESP_ERROR_CHECK(font&&frame&&art?ESP_OK:ESP_ERR_NO_MEM);
    screen=lv_obj_create(nullptr);lv_obj_clear_flag(screen,LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_color(screen,lv_color_hex(0x0B2028),0);
    image.header.cf=LV_IMG_CF_TRUE_COLOR;image.header.w=360;image.header.h=360;
    image.data_size=360*360*2;image.data=frame;
    portrait=lv_img_create(screen);lv_img_set_src(portrait,&image);lv_obj_set_pos(portrait,0,0);
    lv_obj_add_flag(portrait,LV_OBJ_FLAG_CLICKABLE);lv_obj_add_event_cb(portrait,tapped,LV_EVENT_SHORT_CLICKED,nullptr);
    auto cfg=sugarat_wifi_default_config();cfg.on_event=network;
    ESP_ERROR_CHECK(sugarat_wifi_create(&cfg,&wifi));
    lv_scr_load(screen);sdgoods_app_shell_bind(screen);sdgoods_app_shell_set_exit_cb(exit_app);
    sdgoods_set_power_short_handler(side_key);
    last_ms=0;ui_helloapp_poll();
    ESP_LOGI("tianyi","Ask Tia ready; side key pauses/resumes; tap to talk; swipe down for volume and Exit");
}
extern "C" void ui_helloapp_poll() {
    if(!screen) return;
    const uint32_t now=esp_timer_get_time()/1000;
    if(last_ms&&now-last_ms<40) return;
    last_ms=now;
    tia_link_status_t link{};tia_link_status(&link);
    sugarat_audio_status_t audio{};sugarat_audio_get_status(&audio);
    sugarat_wifi_snapshot_t net{};sugarat_wifi_snapshot(wifi,&net);
    if(!paused&&!link.open) tia_link_open();
    tianyi::View v;v.volume=sdgoods_audio_get_volume();
    v.hint="Side button to pause";
    if(net.phase!=SW_CONNECTED){
        if(net.phase==SW_FAILED){
            v.status=net.disconnect_reason==201?"Wi-Fi not found":"Wi-Fi unavailable";
            v.hint="Retrying saved Wi-Fi";
        }else if(!net.ssid[0]){v.status="Set up Wi-Fi";v.hint="Exit to Wi-Fi settings";}
        else {v.status="Joining Wi-Fi";v.hint="Using saved network";}
    }else if(paused){v.state=tianyi::State::Idle;v.status="Paused";v.hint="Tap to resume";}
    else if(link.link==TIA_LINK_DENIED){v.status="Badge not registered";v.hint="Check Ask Tia relay";}
    else if(link.link!=TIA_LINK_READY){
        v.status=link.link==TIA_LINK_RETRYING?"Reconnecting":"Connecting to Tia";v.hint="Wi-Fi connected";
    }else if(link.state==TIA_IDLE){v.state=tianyi::State::Idle;v.status="Tap to talk";v.hint="Ask Tia about TiDB";}
    else if(link.error&&link.state==TIA_LISTENING){v.state=tianyi::State::Listening;v.status="Voice hiccup";v.hint="Try asking again";}
    else if(link.state==TIA_SPEAKING){
        heard_reply=heard_reply||audio.out_active;
        if(audio.out_active){v.state=tianyi::State::Speaking;v.status="Speaking";v.hint="Side button to pause";}
        else {v.status="Thinking";v.hint="One moment...";}
    }else if(link.state==TIA_THINKING){v.status="Looking it up";v.hint="Checking TiDB docs";}
    else if(sugarat_audio_stream_queued()>0||audio.out_active){v.state=tianyi::State::Speaking;v.status="Speaking";}
    else {v.state=tianyi::State::Listening;v.status="Listening";v.hint="Ask me about TiDB";}
    if(link.state!=TIA_SPEAKING)heard_reply=false;
    tianyi_captions_snapshot(sugarat_audio_stream_queued(),esp_timer_get_time(),subtitle,sizeof subtitle,&assistant);
    v.subtitle=subtitle;v.assistant=assistant;
    const unsigned level=v.state==tianyi::State::Speaking ? audio.out_level_percent*255/100 :
        v.state==tianyi::State::Listening ? (audio.level_percent>25?std::min(255,(audio.level_percent-25)*255/45):0) : 0;
    const auto expression=animator.Update(v.state,now,level);
    const bool face_changed=first_frame||expression.eyes!=previous_expression.eyes||
        expression.mouth!=previous_expression.mouth||expression.from_mouth!=previous_expression.from_mouth||
        expression.mix!=previous_expression.mix;
    const bool signal_changed=first_frame||v.state!=previous_state||expression.energy!=previous_expression.energy||
        (v.state==tianyi::State::Waiting&&expression.phase!=previous_expression.phase);
    const bool layout_changed=layout.Update(*font,v,now);
    const bool text_changed=first_frame||layout_changed||previous_assistant!=assistant||previous_state!=v.state;
    if(!face_changed&&!text_changed&&!signal_changed)return;
    const int64_t started=esp_timer_get_time();
    auto draw=[&](int top,int rows){
        tianyi::Render(frame+top*720,top,rows,*font,art,v,layout,expression);
        lv_area_t area={0,static_cast<lv_coord_t>(top),359,static_cast<lv_coord_t>(top+rows-1)};
        lv_obj_invalidate_area(portrait,&area);
    };
    if(first_frame)draw(0,360);
    else {
        if(face_changed)draw(120,56);
        if(signal_changed)draw(240,20);
        if(text_changed)draw(260,84);
    }
    static uint64_t render_sum=0;static uint32_t render_max=0,render_frames=0,report_ms=0;
    const uint32_t elapsed=esp_timer_get_time()-started;
    render_sum+=elapsed;render_max=std::max(render_max,elapsed);render_frames++;
    if(now-report_ms>=10000){
        ESP_LOGI("tianyi","UI: %u updates / %ums; draw avg=%uus max=%uus; PSRAM free=%u",
            (unsigned)render_frames,(unsigned)(now-report_ms),(unsigned)(render_sum/render_frames),
            (unsigned)render_max,(unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
        render_sum=0;render_max=0;render_frames=0;report_ms=now;
    }
    first_frame=false;previous_expression=expression;previous_state=v.state;previous_assistant=assistant;
}
