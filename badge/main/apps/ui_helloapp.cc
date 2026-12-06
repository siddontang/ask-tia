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
// Suggested questions: the full text (sent when tapped) and the fitted label shown on screen.
char suggestions[TIA_SUGGESTIONS][TIA_SUGGESTION_CAP]{}, labels[TIA_SUGGESTIONS][TIA_SUGGESTION_CAP]{};
int suggestion_count=0, shown_count=0;
uint32_t suggestion_rev=0, hidden_rev=UINT32_MAX, hidden_ms=0, quiet_since=0;
char last_user_text[64]{};
// Screen saver: dim after 30 s without a touch or a conversation, screen off after 60 s.
// A touch, the side key, or Tia hearing/answering lights it again. LVGL keeps running while the
// screen is off (touch is read through it); this app just stops drawing frames.
enum class Screen {On,Dim,Off};
Screen screen_mode=Screen::On;
constexpr uint32_t kDimAfterMs=30000,kOffAfterMs=60000,kWakeTapGuardMs=800;
uint32_t active_ms=0,woke_ms=0;
uint32_t now_ms() {return esp_timer_get_time()/1000;}
void set_screen(Screen mode) {
    if(mode==screen_mode) return;
    const uint8_t user=sdgoods_cc_brightness_get();
    const uint8_t level=mode==Screen::On?user:mode==Screen::Dim?std::max<uint8_t>(1,user/4):0;
    if(screen_mode==Screen::Off){woke_ms=now_ms();first_frame=true;}
    screen_mode=mode;
    sdgoods_lcd_set_backlight(level);
    ESP_LOGI("tianyi","screen %s (backlight %u)",mode==Screen::On?"on":mode==Screen::Dim?"dim":"off",level);
}
// Returns true if the screen was dark: the touch or key press only wakes it.
bool wake() {
    const bool was_off=screen_mode==Screen::Off;
    active_ms=now_ms();
    set_screen(Screen::On);
    return was_off;
}
void fit_label(char* out,const char* text) {
    // Cut at a character boundary so the label fits one pill line, ending in "...".
    std::snprintf(out,TIA_SUGGESTION_CAP,"%s",text);
    size_t len=std::strlen(out);
    if(raster::TextWidth(*font,out,out+len)<=tianyi::kPillTextW) return;
    const int dots=raster::TextWidth(*font,"...",nullptr);
    while(len&&raster::TextWidth(*font,out,out+len)+dots>tianyi::kPillTextW){
        do --len; while(len&&(static_cast<unsigned char>(out[len])&0xc0)==0x80);
    }
    std::snprintf(out+len,TIA_SUGGESTION_CAP-len,"...");
}
void hide_suggestions(uint32_t now) {hidden_rev=suggestion_rev;hidden_ms=now;}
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
    if(screen_mode!=Screen::On){wake();return true;}
    active_ms=now_ms();
    if(sdgoods_cc_power_short()) return true;
    toggle_pause();
    return true; // Never fall through to the launcher's default Exit action.
}
void tapped(lv_event_t*) {
    // The tap that lights a dark screen is not a question.
    if(wake()||now_ms()-woke_ms<kWakeTapGuardMs) return;
    // Touching a connecting/listening avatar must not silently cancel the conversation.
    if(paused) {toggle_pause();return;}
    lv_point_t p{};lv_indev_get_point(lv_indev_get_act(),&p);
    const int pill=tianyi::PillAt(p.x,p.y,shown_count);
    if(pill>=0){
        tia_link_ask(suggestions[pill]);
        hide_suggestions(esp_timer_get_time()/1000);
        last_ms=0;
        return;
    }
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
    last_ms=0;active_ms=now_ms();ui_helloapp_poll();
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
    // Anything happening counts as activity: a touch, Tia thinking or speaking, sound queued.
    const bool busy=link.state==TIA_THINKING||link.state==TIA_SPEAKING||audio.out_active||
        sugarat_audio_stream_queued()>0;
    if(busy||lv_disp_get_inactive_time(nullptr)<300) wake();
    const uint32_t idle=now_ms()-active_ms; // not `now`: wake() may have just stamped a later time
    if(idle>=kOffAfterMs) set_screen(Screen::Off);
    else if(idle>=kDimAfterMs) set_screen(Screen::Dim);
    if(screen_mode==Screen::Off) return; // dark: skip rendering
    tianyi_captions_snapshot(sugarat_audio_stream_queued(),esp_timer_get_time(),subtitle,sizeof subtitle,&assistant);
    v.subtitle=subtitle;v.assistant=assistant;
    // Offer the suggested questions when nobody is talking: hidden while the visitor speaks or after a tap,
    // until a new set arrives (or 20 s pass, if follow-ups never come).
    uint32_t rev=0;
    const int count=tia_link_suggestions(suggestions,&rev);
    if(rev!=suggestion_rev){suggestion_rev=rev;suggestion_count=count;for(int i=0;i<count;++i)fit_label(labels[i],suggestions[i]);}
    if(!assistant&&*subtitle&&std::strncmp(last_user_text,subtitle,sizeof last_user_text-1)){
        std::strncpy(last_user_text,subtitle,sizeof last_user_text-1);hide_suggestions(now);
    }
    const bool quiet=net.phase==SW_CONNECTED&&!paused&&link.link==TIA_LINK_READY&&
        (link.state==TIA_IDLE||link.state==TIA_LISTENING)&&!audio.out_active&&sugarat_audio_stream_queued()==0;
    if(!quiet)quiet_since=0;else if(!quiet_since)quiet_since=now;
    const bool hidden=hidden_rev==suggestion_rev&&now-hidden_ms<20000;
    const int show=quiet&&now-quiet_since>=1200&&!hidden?suggestion_count:0;
    for(int i=0;i<show;++i)v.suggestions[i]=labels[i];
    v.suggestion_count=show;
    if(show&&link.state==TIA_IDLE){v.status="Tap a question";v.hint="";}
    else if(show){v.status="Ask me, or tap one";}
    static uint32_t drawn_rev=0;
    if(show!=shown_count||(show&&drawn_rev!=suggestion_rev)){shown_count=show;drawn_rev=suggestion_rev;first_frame=true;}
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
