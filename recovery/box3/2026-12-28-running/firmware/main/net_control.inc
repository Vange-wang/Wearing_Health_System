/* One LVGL producer, one wifi_task consumer. No driver calls from touch
 * callbacks. Passwords never enter the public snapshot, NVS or logs. */
#include "panel.h"
#include "ble_peer_state.h"
static bool panel_ble_ready;
static bool panel_worker_ready;
static bool panel_voice_busy(void);
static portMUX_TYPE panel_mux=portMUX_INITIALIZER_UNLOCKED;
typedef struct {
    panel_net_t snapshot;
    struct {panel_ap_t ap;char key[64];unsigned op;uint32_t submitted;} pending;
    uint32_t status_since;
    wifi_config_t target,good;
} panel_cache_t;
static panel_cache_t *net_cache;
#define panel_net (net_cache->snapshot)
#define pending_net (net_cache->pending)
#define manual_target (net_cache->target)
#define manual_good (net_cache->good)
static void panel_worker_init(void)
{
    net_cache=heap_caps_calloc(1,sizeof(*net_cache),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    __atomic_store_n(&panel_worker_ready,net_cache!=NULL,__ATOMIC_RELEASE);
}
static bool manual_valid;
static enum {NC_IDLE,NC_DETACH,NC_JOIN,NC_RESTORE,NC_STOP} nc_phase;
static uint32_t nc_since;
static uint32_t nc_seen;
static void panel_status(unsigned status)
{
    portENTER_CRITICAL(&panel_mux);
    panel_net.status=status;net_cache->status_since=recovery_now();
    portEXIT_CRITICAL(&panel_mux);
}
void panel_snapshot(panel_net_t *dst)
{
    if(!__atomic_load_n(&panel_worker_ready,__ATOMIC_ACQUIRE)){
        memset(dst,0,sizeof(*dst));dst->status=NET_ERROR;return;
    }
    portENTER_CRITICAL(&panel_mux);
    unsigned st=panel_net.status;
    if((st==NET_BUSY || st==NET_FAILED || st==NET_RESTORED || st==NET_ERROR ||
        (st==NET_LIST && !panel_net.count)) && recovery_now()-net_cache->status_since>=2400U)
        panel_net.status=NET_IDLE;
    *dst=panel_net;
    portEXIT_CRITICAL(&panel_mux);
}
bool panel_submit(const panel_ap_t *ap,const char *pass)
{
    if(!__atomic_load_n(&panel_worker_ready,__ATOMIC_ACQUIRE))return false;
    size_t n=pass?strnlen(pass,64):0;
    if(ap && (!ap->name[0] || ap->name[32]!=0 || ap->auth>NET_PSK ||
              (ap->auth==NET_PSK?(!(ap->saved && !pass) && (n<8 || n>63)):n!=0)))return false;
    bool queued=false;
    portENTER_CRITICAL(&panel_mux);
    if(!pending_net.op && panel_net.status!=NET_SEARCHING && panel_net.status!=NET_CONNECTING){
        if(ap){pending_net.ap=*ap;if(n)memcpy(pending_net.key,pass,n);}
        pending_net.submitted=recovery_now();
        pending_net.op=ap?NET_CONNECTING:NET_SEARCHING;
        panel_net.status=pending_net.op;
        queued=true;
    }
    portEXIT_CRITICAL(&panel_mux);
    if(queued)xEventGroupSetBits(s_wifi_events,WIFI_BIT_PROGRESS);
    return queued;
}
bool panel_request(unsigned slot,uint32_t token,bool connect)
{
    return __atomic_load_n(&panel_ble_ready,__ATOMIC_ACQUIRE) && ble_central_request(slot,token,connect);
}
void panel_nodes(panel_node_t dst[2],bool find)
{
    memset(dst,0,sizeof(panel_node_t)*2);
    if(!__atomic_load_n(&panel_ble_ready,__ATOMIC_ACQUIRE)){
        dst[0].phase=dst[1].phase=5;return;
    }
    if(find)ble_central_start_scan();
    for(unsigned i=0;i<2;i++){
        ble_node_snapshot_t n={0};
        if(!ble_central_get_node_data(i,&n))continue;
        panel_node_t *v=&dst[i];v->phase=n.phase;
        v->token=n.token;v->paused=n.paused;v->pending=n.pending;
        v->suffix=((uint16_t)n.address[1]<<8)|n.address[0];
        const ble_health_t *h=&n.latest;
        if(n.phase!=BP_READY || !h->valid || !n.token || n.token!=h->node_token)continue;
        uint64_t now=esp_timer_get_time();
        if(!h->source_received_us || h->source_received_us>now)continue;
        uint64_t age=now-h->source_received_us;
        v->valid=true;v->selected=n.selected;v->stale=age>BP_FRESH_US;
        v->seconds=(unsigned)(age/1000000);
        v->battery=h->battery<=100?h->battery:255;
        if(v->stale)continue;
        v->poor=(h->flags&4) || h->conf<50 || h->conf>100 || !(h->flags&3) ||
                ((h->flags&1) && (h->hr<20 || h->hr>250)) ||
                ((h->flags&2) && (h->spo2<50 || h->spo2>100));
        if(!v->poor){if(h->flags&1)v->hr=h->hr;if(h->flags&2)v->spo2=h->spo2;}
    }
}
/* Only wifi_task sees the matching key. Keep the UI snapshot key-free.
 * Credentials stay transient even on error. Never use PSK on an open twin. */
static wifi_credential_t *nc_presets(size_t *count)
{
    *count=0;
    wifi_credential_t *list=heap_caps_calloc(MAX_WIFI_CREDS,sizeof(*list),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    if(list && credential_store_load_wifi(list,MAX_WIFI_CREDS,count)!=ESP_OK)*count=0;
    return list;
}
static void nc_forget(wifi_credential_t *list)
{
    if(list){panel_clear(list,sizeof(*list)*MAX_WIFI_CREDS);free(list);}
}
static bool nc_key(const char *name,const wifi_credential_t *list,size_t n,uint8_t *dst)
{
    const char *value=NULL;
    if(manual_valid && manual_good.sta.threshold.authmode==WIFI_AUTH_WPA2_PSK &&
       !memcmp(manual_good.sta.ssid,name,32))
        value=(const char*)manual_good.sta.password;
    if(!value && list){
        unsigned best=256;
        for(size_t i=0;i<n;i++){
            if(list[i].priority<best && !strcmp(list[i].ssid,name)){
                best=list[i].priority;value=list[i].password;
            }
        }
    }
    size_t length=value?strnlen(value,64):0;
    if(length<8 || length>63)return false;
    if(dst)memcpy(dst,value,length);
    return true;
}
static void nc_scan(void)
{
    wifi_scan_config_t cfg={.scan_type=WIFI_SCAN_TYPE_ACTIVE,.scan_time={.active={.min=45,.max=105}}};
    if(esp_wifi_scan_start(&cfg,true)!=ESP_OK){panel_status(NET_ERROR);return;}
    panel_ap_t *items=heap_caps_calloc(NET_MAX,sizeof(panel_ap_t),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    if(!items){esp_wifi_clear_ap_list();panel_status(NET_ERROR);return;}
    size_t count;wifi_credential_t *list=nc_presets(&count);
    uint16_t n=0;unsigned used=0;
    bool ok=esp_wifi_scan_get_ap_num(&n)==ESP_OK;
    for(unsigned i=0;ok && i<n && used<NET_MAX;i++){
        wifi_ap_record_t r={0};
        if(esp_wifi_scan_get_ap_record(&r)!=ESP_OK){ok=false;break;}
        size_t len=strnlen((const char*)r.ssid,33);
        if(!len || len>32 || !caption_text_valid((const char*)r.ssid,len))continue;
        bool skip=false;
        for(size_t j=0;j<len;j++)if(r.ssid[j]<32 || r.ssid[j]==127)skip=true;
        uint8_t auth=r.authmode==WIFI_AUTH_OPEN?NET_OPEN:
            r.authmode==WIFI_AUTH_WPA2_PSK || r.authmode==WIFI_AUTH_WPA_WPA2_PSK ||
            r.authmode==WIFI_AUTH_WPA2_WPA3_PSK?NET_PSK:NET_OTHER;
        for(unsigned j=0;j<used;j++)if(!strcmp(items[j].name,(char*)r.ssid) && items[j].auth==auth)skip=true;
        if(skip)continue;
        panel_ap_t *a=&items[used++];a->rssi=r.rssi;a->auth=auth;
        memcpy(a->name,r.ssid,len);
        a->saved=auth==NET_PSK && nc_key(a->name,list,count,NULL);
    }
    esp_wifi_clear_ap_list();nc_forget(list);
    portENTER_CRITICAL(&panel_mux);
    memcpy(panel_net.items,items,sizeof(panel_net.items));panel_net.count=ok?used:0;
    net_cache->status_since=recovery_now();panel_net.status=ok?NET_LIST:NET_ERROR;panel_net.serial++;
    portEXIT_CRITICAL(&panel_mux);
    free(items);
}
static bool nc_connect(const wifi_config_t *target)
{
    uint32_t scan=recovery_begin_scan();if(!scan)return false;
    uint32_t token=recovery_begin_connect(scan);if(!token){recovery_scan_failed(scan);return false;}
    if(esp_wifi_set_storage(WIFI_STORAGE_RAM)!=ESP_OK ||
       esp_wifi_set_config(WIFI_IF_STA,(wifi_config_t*)target)!=ESP_OK ||
       !recovery_ticket(WG_CONNECTING,token) || esp_wifi_connect()!=ESP_OK){
        recovery_connect_failed(token);return false;
    }
    return true;
}
static void nc_stop(unsigned status)
{
    panel_clear(&manual_target,sizeof(manual_target));
    nc_phase=NC_IDLE;panel_status(status);
}
static bool nc_detach(uint32_t epoch)
{
    uint32_t now=recovery_now();
    portENTER_CRITICAL(&s_wifi_guard_mux);
    uint32_t token=0;
    if(!s_wifi_event_publishing && s_wifi_guard.epoch==epoch && s_wifi_guard.phase!=WG_DISCONNECTING)
        token=wifi_guard_enter(&s_wifi_guard,WG_DISCONNECTING,now);
    portEXIT_CRITICAL(&s_wifi_guard_mux);
    if(token)recovery_request_disconnect(token);
    return token!=0;
}
static void nc_read_current(const wifi_guard_t *guard)
{
    if(guard->epoch==nc_seen)return;
    char current[33]={0};uint8_t auth=NET_OTHER;
    if(guard->phase==WG_READY){
        wifi_ap_record_t ap={0};
        if(esp_wifi_sta_get_ap_info(&ap)!=ESP_OK)return;
        memcpy(current,ap.ssid,32);
        auth=ap.authmode==WIFI_AUTH_OPEN?NET_OPEN:NET_PSK;
    }
    nc_seen=guard->epoch;
    portENTER_CRITICAL(&panel_mux);
    if(panel_net.current_auth!=auth || memcmp(panel_net.current,current,33)!=0){
        panel_net.serial++;
        if(current[0] && panel_net.status!=NET_SEARCHING && panel_net.status!=NET_CONNECTING)
            panel_net.status=NET_OK;
    }
    panel_net.current_auth=auth;
    memcpy(panel_net.current,current,33);
    portEXIT_CRITICAL(&panel_mux);
}
/* Bound the existing guard sleep only while an operator is waiting. */
static uint32_t nc_wait_bound(uint32_t wait)
{
    if(!net_cache || !wait)return wait;
    portENTER_CRITICAL(&panel_mux);
    if(pending_net.op){
        uint32_t age=recovery_now()-pending_net.submitted;
        uint32_t left=age<3000U?3000U-age:1U;
        if(wait>left)wait=left;
    }
    portEXIT_CRITICAL(&panel_mux);
    return wait;
}
static bool nc_worker(wifi_guard_t state)
{
    if(!net_cache)return false;
    nc_read_current(&state);
    if(nc_phase==NC_IDLE){
        unsigned op=0;bool expired=false;
        portENTER_CRITICAL(&panel_mux);
        op=pending_net.op;
        expired=op && recovery_now()-pending_net.submitted>=3000U;
        /* Keep a request through transient discovery/association only.
         * Progress, backoff and timeout handling remain owned by wifi_task. */
        if(op && (s_native_search || (state.phase!=WG_READY && state.phase!=WG_RETRY))
           && !expired){
            portEXIT_CRITICAL(&panel_mux);
            return false;
        }
        if(op==NET_CONNECTING){
            memset(&manual_target,0,sizeof(manual_target));
            memcpy(manual_target.sta.ssid,pending_net.ap.name,32);
            memcpy(manual_target.sta.password,pending_net.key,sizeof(pending_net.key));
            manual_target.sta.threshold.authmode=pending_net.ap.auth==NET_OPEN?WIFI_AUTH_OPEN:WIFI_AUTH_WPA2_PSK;
            manual_target.sta.scan_method=WIFI_ALL_CHANNEL_SCAN;manual_target.sta.pmf_cfg.capable=true;
        }
        if(op)panel_clear(&pending_net,sizeof(pending_net));
        portEXIT_CRITICAL(&panel_mux);
        if(!op){
            /* A dropped manual network gets one reconnect before returning
             * to the original scan priority. Never retry forever. */
            if(!manual_valid || state.phase!=WG_RETRY || s_native_search)return false;
            if(!mdns_reset_before_reconnect())return true;
            nc_phase=NC_RESTORE;nc_since=recovery_now();
            panel_status(NET_CONNECTING);
            if(nc_connect(&manual_good))return true;
            manual_valid=false;
            panel_clear(&manual_good,sizeof(manual_good));nc_stop(NET_FAILED);
            return false;
        }
        if(op==NET_CONNECTING && state.phase==WG_READY && nc_seen==state.epoch &&
           panel_net.current_auth==(manual_target.sta.threshold.authmode==WIFI_AUTH_OPEN?NET_OPEN:NET_PSK) &&
           !memcmp(manual_target.sta.ssid,panel_net.current,32)){
            nc_stop(NET_OK);return false;
        }
        if(expired){nc_stop(NET_BUSY);return false;}
        if(op==NET_CONNECTING && manual_target.sta.threshold.authmode==WIFI_AUTH_WPA2_PSK &&
           !manual_target.sta.password[0]){
            size_t count;wifi_credential_t *list=nc_presets(&count);
            char name[33]={0};memcpy(name,manual_target.sta.ssid,32);
            bool found=nc_key(name,list,count,manual_target.sta.password);
            nc_forget(list);
            if(!found){nc_stop(NET_FAILED);return false;}
        }
        if(panel_voice_busy() || s_native_search || (state.phase!=WG_READY && state.phase!=WG_RETRY) ||
           !recovery_ticket(state.phase,state.epoch)){
            nc_stop(NET_BUSY);return false;
        }
        if(op==NET_SEARCHING){nc_scan();return true;}
        if(state.phase==WG_READY){
            if(!nc_detach(state.epoch)){nc_stop(NET_BUSY);return true;}
        }
        nc_phase=NC_DETACH;nc_since=recovery_now();
        return true;
    }
    uint32_t elapsed=recovery_now()-nc_since;
    if(state.phase==WG_DISCONNECTING){
        if(elapsed>=12000){manual_valid=false;panel_clear(&manual_good,sizeof(manual_good));nc_stop(NET_FAILED);}
        return false; /* normal bounded WG_VERIFY owns stalled disconnects */
    }
    if(state.phase==WG_READY){
        const wifi_config_t *want=nc_phase==NC_RESTORE?&manual_good:&manual_target;
        bool matched=nc_seen==state.epoch && !memcmp(want->sta.ssid,panel_net.current,32);
        if(nc_phase==NC_JOIN && matched && manual_target.sta.ssid[0]){
            manual_good=manual_target;manual_valid=true;
            portENTER_CRITICAL(&panel_mux);
            for(unsigned i=0;i<panel_net.count;i++){
                panel_ap_t *ap=&panel_net.items[i];
                if(ap->auth==NET_PSK && panel_net.current_auth==NET_PSK &&
                   !strcmp(ap->name,panel_net.current))ap->saved=true;
            }
            panel_net.serial++;
            portEXIT_CRITICAL(&panel_mux);
            nc_stop(NET_OK);
        }else {
            if(nc_phase==NC_RESTORE && !matched){
                manual_valid=false;panel_clear(&manual_good,sizeof(manual_good));
            }
            nc_stop(nc_phase==NC_RESTORE && matched?NET_RESTORED:NET_FAILED);
        }
        return false;
    }
    if(state.phase==WG_RETRY){
        if(s_native_search){(void)recovery_wait(50);return true;}
        if(!mdns_reset_before_reconnect())return true;
        if(nc_phase==NC_DETACH){
            nc_phase=NC_JOIN;nc_since=recovery_now();
            if(nc_connect(&manual_target))return true;
        }
        if((nc_phase==NC_JOIN || nc_phase==NC_STOP) && manual_valid){
            nc_phase=NC_RESTORE;nc_since=recovery_now();
            if(nc_connect(&manual_good))return true;
        }
        if(nc_phase==NC_RESTORE){
            manual_valid=false;
            panel_clear(&manual_good,sizeof(manual_good));
        }
        nc_stop(NET_FAILED);return false;
    }
    if(elapsed>18000 && (state.phase==WG_CONNECTING || state.phase==WG_DHCP)){
        if(nc_detach(state.epoch)){
            if(nc_phase==NC_JOIN)nc_phase=NC_STOP;
            nc_since=recovery_now();
        }
        return true;
    }
    (void)recovery_wait(100);return true;
}


#undef panel_net
#undef pending_net
#undef manual_target
#undef manual_good
