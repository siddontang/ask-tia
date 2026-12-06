#include "tianyi_captions.h"
#include "realtime_captions.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include <cstring>
namespace {
SemaphoreHandle_t lock;
agentlink::realtime::Captions captions;
uint32_t submitted;
char visible[512]{};
bool is_assistant=true;
struct Guard { Guard(){xSemaphoreTake(lock,portMAX_DELAY);} ~Guard(){xSemaphoreGive(lock);} };
void copy_tail(char* out,size_t cap,const char* text) {
    if(!cap) return;
    const size_t len=std::strlen(text);
    const char* start=text+(len>=cap?len-cap+1:0);
    while((*start&0xc0)==0x80) ++start;
    std::memcpy(out,start,std::strlen(start)+1);
}
}
extern "C" {
void tianyi_captions_init(){lock=xSemaphoreCreateMutex();configASSERT(lock);}
void tianyi_captions_begin(const char* id){Guard g;captions.Begin(id);submitted=0;visible[0]=0;is_assistant=true;}
void tianyi_captions_audio(size_t n){Guard g;submitted+=n;}
void tianyi_captions_end(){Guard g;captions.End(submitted);}
void tianyi_captions_cancel(){Guard g;captions.Cancel();submitted=0;visible[0]=0;}
void tianyi_captions_text(const char* text,const char* id,bool assistant,bool final){
    Guard g;
    if(assistant){captions.Text(text,id,submitted,final);is_assistant=true;}
    else {captions.User();copy_tail(visible,sizeof visible,text);is_assistant=false;}
}
bool tianyi_captions_snapshot(size_t queued,int64_t now,char* out,size_t cap,bool* assistant){
    Guard g;
    if(is_assistant) captions.Render(captions.Played(submitted,queued*2,now),visible,sizeof visible);
    bool changed=*assistant!=is_assistant || std::strcmp(out,visible)!=0;
    copy_tail(out,cap,visible);*assistant=is_assistant;return changed;
}
}
