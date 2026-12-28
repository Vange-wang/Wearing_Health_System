/* Included after WIFI_BIT definitions, before the event handler. */
#include "wifi_recovery_guard.h"
#define WIFI_BIT_PROGRESS BIT3
static portMUX_TYPE s_wifi_guard_mux = portMUX_INITIALIZER_UNLOCKED;
static wifi_guard_t s_wifi_guard = {.phase=WG_RETRY,.epoch=1};
static uint32_t s_wifi_controlled_disconnect;
static bool s_wifi_event_publishing;
static uint32_t recovery_now(void){return (uint32_t)(esp_timer_get_time()/1000);}
static bool recovery_snapshot(wifi_guard_t *value)
{
    portENTER_CRITICAL(&s_wifi_guard_mux);*value=s_wifi_guard;
    bool published=!s_wifi_event_publishing;
    portEXIT_CRITICAL(&s_wifi_guard_mux);return published;
}
static bool recovery_event_begin(enum wifi_guard_event event)
{
    uint32_t now=recovery_now();portENTER_CRITICAL(&s_wifi_guard_mux);
    s_wifi_event_publishing=true;
    bool controlled=event==WG_DISCONNECTED &&
        __atomic_exchange_n(&s_wifi_controlled_disconnect,0,__ATOMIC_ACQ_REL)!=0;
    if(event==WG_GOT_IP || event==WG_CONNECTED)
        __atomic_store_n(&s_wifi_controlled_disconnect,0,__ATOMIC_RELEASE);
    wifi_guard_event(&s_wifi_guard,event,now);portEXIT_CRITICAL(&s_wifi_guard_mux);
    xEventGroupSetBits(s_wifi_events,WIFI_BIT_PROGRESS);
    return controlled;
}
static void recovery_event_end(void)
{
    portENTER_CRITICAL(&s_wifi_guard_mux);s_wifi_event_publishing=false;
    portEXIT_CRITICAL(&s_wifi_guard_mux);
    xEventGroupSetBits(s_wifi_events,WIFI_BIT_PROGRESS);
}
static void recovery_event(enum wifi_guard_event event)
{
    recovery_event_begin(event);recovery_event_end();
}
static bool recovery_event_pending(void)
{
    portENTER_CRITICAL(&s_wifi_guard_mux);bool pending=s_wifi_event_publishing;
    portEXIT_CRITICAL(&s_wifi_guard_mux);return pending;
}
static uint32_t recovery_begin_scan(void)
{
    uint32_t now=recovery_now();portENTER_CRITICAL(&s_wifi_guard_mux);
    uint32_t token=s_wifi_event_publishing?0:wifi_guard_begin_scan(&s_wifi_guard,now);
    portEXIT_CRITICAL(&s_wifi_guard_mux);return token;
}
static uint32_t recovery_begin_connect(uint32_t ticket)
{
    uint32_t now=recovery_now();portENTER_CRITICAL(&s_wifi_guard_mux);
    uint32_t token=s_wifi_event_publishing?0:wifi_guard_begin_connect(&s_wifi_guard,ticket,now);
    portEXIT_CRITICAL(&s_wifi_guard_mux);return token;
}
static void recovery_scan_failed(uint32_t ticket)
{
    uint32_t now=recovery_now();portENTER_CRITICAL(&s_wifi_guard_mux);
    wifi_guard_scan_failed(&s_wifi_guard,ticket,now);portEXIT_CRITICAL(&s_wifi_guard_mux);
}
static void recovery_connect_failed(uint32_t ticket)
{
    uint32_t now=recovery_now();portENTER_CRITICAL(&s_wifi_guard_mux);
    wifi_guard_connect_failed(&s_wifi_guard,ticket,now);portEXIT_CRITICAL(&s_wifi_guard_mux);
}
static bool recovery_ticket(enum wifi_guard_phase phase,uint32_t ticket)
{
    portENTER_CRITICAL(&s_wifi_guard_mux);
    bool valid=!s_wifi_event_publishing && wifi_guard_ticket(&s_wifi_guard,phase,ticket);
    portEXIT_CRITICAL(&s_wifi_guard_mux);return valid;
}
static uint32_t recovery_begin_disconnect(void)
{
    uint32_t now=recovery_now();portENTER_CRITICAL(&s_wifi_guard_mux);
    uint32_t token=s_wifi_event_publishing?0:wifi_guard_begin_disconnect(&s_wifi_guard,now);
    portEXIT_CRITICAL(&s_wifi_guard_mux);return token;
}
static bool recovery_probe(uint32_t ticket,int evidence)
{
    uint32_t now=recovery_now();portENTER_CRITICAL(&s_wifi_guard_mux);
    bool retry=!s_wifi_event_publishing && wifi_guard_recovery_probe(&s_wifi_guard,ticket,evidence,now);
    portEXIT_CRITICAL(&s_wifi_guard_mux);return retry;
}
static EventBits_t recovery_wait(uint32_t ms)
{
    return xEventGroupWaitBits(s_wifi_events,
        WIFI_BIT_DISCONNECTED|WIFI_BIT_CONNECTED|WIFI_BIT_PROGRESS|WIFI_BIT_NATIVE_DIAG,
        pdTRUE,pdFALSE,pdMS_TO_TICKS(ms));
}
static void recovery_request_disconnect(uint32_t ticket)
{
    if(!recovery_ticket(WG_DISCONNECTING,ticket))return;
    __atomic_store_n(&s_wifi_controlled_disconnect,ticket,__ATOMIC_RELEASE);
    /* This check cancels observed events, not calls already accepted by driver. */
    if(!recovery_ticket(WG_DISCONNECTING,ticket)){
        __atomic_compare_exchange_n(&s_wifi_controlled_disconnect,&ticket,0,false,
                                    __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);return;
    }
    esp_err_t rc=esp_wifi_disconnect();
    if(rc==ESP_ERR_WIFI_NOT_CONNECT){
        (void)recovery_probe(ticket,0);
        /* Physical absence does not consume an already queued disconnect event.
         * Its marker is settled by that callback or the next connected phase. */
    }else if(rc!=ESP_OK){
        ESP_LOGW(TAG,"wifi_recovery:disconnect rc=%ld",(long)rc);
        __atomic_compare_exchange_n(&s_wifi_controlled_disconnect,&ticket,0,false,
                                    __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
    }
}
