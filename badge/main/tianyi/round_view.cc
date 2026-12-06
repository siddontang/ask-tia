#include "round_view.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
namespace tianyi {
namespace {
uint16_t blend(uint16_t a,uint16_t b,unsigned alpha) {
    const unsigned inverse=255-alpha;
    return ((((a>>11)*inverse+(b>>11)*alpha+127)/255)<<11)|
      (((((a>>5)&63)*inverse+((b>>5)&63)*alpha+127)/255)<<5)|
      (((a&31)*inverse+(b&31)*alpha+127)/255);
}
uint16_t read(const uint8_t* p){return (p[0]<<8)|p[1];}
const uint8_t* lip(const uint8_t* art,unsigned mouth,int x,int y) {
    if(!mouth)return art+((y+kLipPatch.y)*kArtSize+x+kLipPatch.x)*2;
    return art+80000+2*kEyePatch.w*kEyePatch.h*2+(mouth-1)*kLipPatch.w*kLipPatch.h*2+(y*kLipPatch.w+x)*2;
}
}
Expression Animator::Update(State state,uint32_t now,uint8_t level) {
    // Fast attack, gentle release. Mouth changes at most every 80 ms, independent of blink.
    level_=(level_*(level>level_?1:3)+level)/(level>level_?2:4);
    uint8_t wanted=state==State::Speaking ? (level_<22?0:level_<128?1:2) : state==State::Listening ? 3 : 0;
    if(wanted!=mouth_ && now-changed_>=80){from_=mouth_;mouth_=wanted;changed_=now;}
    const unsigned blink=now%6200;
    Expression e;
    e.eyes=blink>=5520&&blink<5760 ? (blink<5580||blink>=5700?1:2) : 0;
    e.mouth=mouth_;e.from_mouth=from_;e.mix=std::min<uint32_t>(255,(now-changed_)*255/80);
    e.energy=std::min(12u,level_*12/255);e.phase=(now/100)%32;
    if(state==State::Idle)e.energy=0;
    return e;
}
bool Layout::Update(const raster_font_t& font,const View& view,uint32_t now) {
    bool dirty=false;
    const char* text=view.subtitle?view.subtitle:"";
    if(std::strcmp(text_,text)) {
        const size_t old_size=std::strlen(text_);
        const bool appended=old_size && std::strlen(text)>=old_size && !std::strncmp(text_,text,old_size);
        const unsigned old_first=target_;
        lines.Wrap(font,text,232);
        target_=lines.Count()>2?lines.Count()-2:0;
        if(appended&&target_==old_first+1){first=old_first;scroll_start_=now;scrolling_=true;}
        else if(!scrolling_||!appended||target_>first+1){first=target_;scrolling_=false;scroll_px=0;}
        std::snprintf(text_,sizeof text_,"%s",text);dirty=true;
    }
    if(scrolling_){
        const unsigned t=std::min<uint32_t>(180,now-scroll_start_);
        // Smoothstep scroll, exactly one line. Streaming characters remain audio-paced.
        scroll_px=(22*t*t*(540-2*t)+2916000)/5832000;
        if(t==180){first=target_;scrolling_=false;scroll_px=0;}
        dirty=true;
    }
    if(std::strcmp(status_,view.status)){
        std::snprintf(status_,sizeof status_,"%s",view.status);
        status_x=(360-raster::TextWidth(font,status_,status_+std::strlen(status_)))/2;dirty=true;
    }
    if(std::strcmp(hint_,view.hint)){
        std::snprintf(hint_,sizeof hint_,"%s",view.hint);
        hint_x=(360-raster::TextWidth(font,hint_,hint_+std::strlen(hint_)))/2;dirty=true;
    }
    return dirty;
}
void Render(uint8_t* pixels,int y,int rows,const raster_font_t& font,const uint8_t* art,
            const View& view,const Layout& layout,const Expression& e) {
    raster::Canvas c(pixels,360,y,rows);c.Fill(0x101C30);
    if(y<40){
        // Language pill: a small globe (ring, equator, meridian) and the language name.
        const char* name=view.language?view.language:"";
        const int tw=raster::TextWidth(font,name,name+std::strlen(name)),w=tw+42,x=(360-w)/2;
        c.Box({x-1,9,w+2,28},0x3A5A80,14);
        c.Box({x,10,w,26},0x16263F,13);
        const int gx=x+12,gy=16;
        c.Box({gx,gy,14,14},0x9DD6FF,7);c.Box({gx+2,gy+2,10,10},0x16263F,5);
        c.Box({gx+1,gy+6,12,2},0x9DD6FF,1);c.Box({gx+6,gy+1,2,12},0x9DD6FF,1);
        c.Text(font,x+32,14,name,nullptr,0xE6F0FF);
    }
    for(int row=std::max(y,kArtY);row<std::min(y+rows,kArtY+kArtSize);++row) {
        const int sy=row-kArtY;
        std::memcpy(pixels+((row-y)*360+kArtX)*2,art+sy*kArtSize*2,kArtSize*2);
        for(int x=0;x<kArtSize;++x) {
            uint16_t value=read(art+(sy*kArtSize+x)*2);
            bool changed=false;
            if(e.eyes && x>=kEyePatch.x&&x<kEyePatch.x+kEyePatch.w&&sy>=kEyePatch.y&&sy<kEyePatch.y+kEyePatch.h){
                const int px=x-kEyePatch.x,py=sy-kEyePatch.y;
                const auto* p=art+80000+(e.eyes-1)*kEyePatch.w*kEyePatch.h*2+(py*kEyePatch.w+px)*2;
                unsigned edge=std::min({px,py,kEyePatch.w-1-px,kEyePatch.h-1-py,3});
                value=blend(value,read(p),edge*85);changed=true;
            }
            if(x>=kLipPatch.x&&x<kLipPatch.x+kLipPatch.w&&sy>=kLipPatch.y&&sy<kLipPatch.y+kLipPatch.h){
                const int px=x-kLipPatch.x,py=sy-kLipPatch.y;
                const uint16_t mouth=blend(read(lip(art,e.from_mouth,px,py)),read(lip(art,e.mouth,px,py)),e.mix);
                unsigned edge=std::min({px,py,kLipPatch.w-1-px,kLipPatch.h-1-py,3});
                value=blend(value,mouth,edge*85);changed=true;
            }
            if(changed){auto* dst=pixels+((row-y)*360+x+kArtX)*2;dst[0]=value>>8;dst[1]=value;}
        }
    }
    const bool pills=view.suggestion_count>0;
    if(!pills&&y<258&&y+rows>240){
        const uint32_t color=view.state==State::Waiting?0xDEBD87:view.state==State::Idle?0x5A6E8C:0x85E6C9;
        if(view.state==State::Waiting){
            for(int i=0;i<3;i++){int t=(e.phase+i*8)%32;int size=4+(t<16?t:32-t)/6;c.Box({164+i*14-size/2,249-size/2,size,size},color,size/2);}
        }else{
            static const int shape[7]={3,6,9,12,9,6,3};
            for(int i=0;i<7;i++){int h=3+e.energy*shape[i]/12;c.Box({157+i*7,249-h/2,4,h},color,2);}
        }
    }
    if(pills){
        for(int i=0;i<view.suggestion_count;++i){
            const int top=kPillTop+i*kPillStep;
            c.Box({kPillX-2,top-2,kPillW+4,kPillH+4},0x9DD6FF,(kPillH+4)/2);
            c.Box({kPillX,top,kPillW,kPillH},0x16263F,kPillH/2);
            const char* q=view.suggestions[i];
            const int w=raster::TextWidth(font,q,q+std::strlen(q));
            c.Text(font,kPillX+(kPillW-w)/2,top+7,q,nullptr,0xF6F8FF);
        }
    }else{
    c.Box({50,260,260,54},0x1C2E4C,12);
    c.Clip({64,263,232,48});
    if(view.subtitle&&*view.subtitle){
        for(unsigned i=layout.first;i<layout.lines.Count()&&i<=layout.first+2;++i)
            c.Text(font,64,265+(i-layout.first)*22-layout.scroll_px,view.subtitle+layout.lines.Start(i),view.subtitle+layout.lines.End(i),view.assistant?0xF6F8FF:0x9DD6FF);
    }else{
        c.Text(font,layout.hint_x,277,view.hint,nullptr,0xD6E0F2);
    }
    c.Clip({0,0,360,360});
    }
    c.Text(font,layout.status_x,320,view.status,nullptr,view.state==State::Waiting?0xDEBD87:0x85E6C9);
}
}
