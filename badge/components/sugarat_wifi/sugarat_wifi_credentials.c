/* SPDX-License-Identifier: MIT */
#include "sugarat_wifi_credentials.h"
#include <string.h>
#include "nvs.h"
static void wipe(void *p,size_t n){volatile unsigned char *s=p;while(n--)*s++=0;}
static bool valid_password(const char *password,size_t capacity){
    size_t n=strnlen(password,capacity);
    if(n==0 || (n>=8 && n<=63))return true;
    if(n!=64)return false;
    for(size_t i=0;i<n;i++)if(!((password[i]>='0'&&password[i]<='9')||(password[i]>='a'&&password[i]<='f')||(password[i]>='A'&&password[i]<='F')))return false;
    return true;
}
sugarat_wifi_credentials_source_t sugarat_wifi_load_credentials(wifi_config_t *station){
    memset(station,0,sizeof(*station));
    nvs_handle_t h;
    if(nvs_open_from_partition("agent_nvs","al_wifi",NVS_READONLY,&h)==ESP_OK){
        char ssid[33]={0},password[65]={0};size_t a=sizeof ssid,b=sizeof password;
        esp_err_t x=nvs_get_str(h,"ssid",ssid,&a),y=nvs_get_str(h,"pass",password,&b);nvs_close(h);
        const bool found=x==ESP_OK&&a>1&&a<=sizeof ssid&&ssid[a-1]==0&&ssid[0]&&
            (y==ESP_ERR_NVS_NOT_FOUND||(y==ESP_OK&&b>=1&&b<=sizeof password&&password[b-1]==0))&&
            valid_password(password,sizeof password);
        if(found){memcpy(station->sta.ssid,ssid,strnlen(ssid,32));memcpy(station->sta.password,password,strnlen(password,64));}
        wipe(ssid,sizeof ssid);wipe(password,sizeof password);
        if(found)return WIFI_CREDENTIALS_LAUNCHER;
    }
    sugarat_wifi_saved_config_t saved={0};bool found=false;
    if(nvs_open("sugarat_wifi",NVS_READONLY,&h)==ESP_OK){
        size_t bytes=sizeof saved;
        esp_err_t err=nvs_get_blob(h,"station",&saved,&bytes);nvs_close(h);
        found=err==ESP_OK&&bytes==sizeof saved&&saved.version==1&&saved.station.sta.ssid[0]&&
            valid_password((const char*)saved.station.sta.password,sizeof saved.station.sta.password);
        if(found)*station=saved.station;
    }
    wipe(&saved,sizeof saved);
    return found?WIFI_CREDENTIALS_APP:WIFI_CREDENTIALS_NONE;
}
