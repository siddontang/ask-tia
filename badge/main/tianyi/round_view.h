#pragma once
#include <cstdint>
#include "raster_font.h"
#include "stripe_canvas.h"
namespace tianyi {
enum class State : uint8_t { Idle, Listening, Speaking, Waiting };
constexpr int kArtSize=200, kArtX=80, kArtY=40;
constexpr raster::Rect kEyePatch{48,80,100,34}, kLipPatch{86,113,32,20};   /* tools/pack_tia.py */
constexpr size_t kArtBytes=200*200*2+2*kEyePatch.w*kEyePatch.h*2+3*kLipPatch.w*kLipPatch.h*2;
struct View {
    State state=State::Waiting;
    const char* subtitle="";
    const char* status="Connecting";
    const char* hint="One moment...";
    int volume=100;
    bool assistant=true;
    // Tappable suggested questions, drawn over Tia's lower half instead of the caption box.
    const char* suggestions[3]={nullptr,nullptr,nullptr};
    int suggestion_count=0;
    // The language picked for Tia ("Auto", "English", "中文", "日本語"), shown as a pill at the top; tap to change.
    const char* language="Auto";
};
// The language pill (drawn at y 9..37): a generous target, it is small on a round screen.
inline bool LanguageAt(int x,int y) {return y<50&&x>=90&&x<270;}
constexpr int kPillX=56, kPillW=248, kPillH=36, kPillTop=186, kPillStep=42, kPillTextW=222;
inline int PillAt(int x,int y,int count) {
    for(int i=0;i<count;++i) if(x>=kPillX&&x<kPillX+kPillW&&y>=kPillTop+i*kPillStep-3&&y<kPillTop+i*kPillStep+kPillH+3) return i;
    return -1;
}
struct Expression {
    uint8_t eyes=0, mouth=0, from_mouth=0, mix=255, energy=0, phase=0;
};
class Animator {
public:
    Expression Update(State state, uint32_t now, uint8_t level);
private:
    unsigned level_=0;
    uint8_t mouth_=0, from_=0;
    uint32_t changed_=0;
};
class Layout {
public:
    bool Update(const raster_font_t& font,const View& view,uint32_t now);
    raster::TextLayout lines;
    unsigned first=0;
    int scroll_px=0;
    int status_x=0,hint_x=0;
private:
    char text_[512]{},status_[80]{},hint_[80]{};
    unsigned target_=0;
    uint32_t scroll_start_=0;
    bool scrolling_=false;
};
const uint8_t* InitPortrait();
void Render(uint8_t* pixels,int y,int rows,const raster_font_t& font,const uint8_t* art,
            const View& view,const Layout& layout,const Expression& expression);
}
