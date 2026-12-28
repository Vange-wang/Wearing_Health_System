#ifndef WIFI_RECOVERY_GUARD_H
#define WIFI_RECOVERY_GUARD_H
#include <stdbool.h>
#include <stdint.h>

/* Pure policy. The existing WiFi owner serializes operations; its event adapter
 * holds one short critical section around each call. No driver calls inside.
 * Epochs cancel observed stale work; they do NOT atomically guard driver APIs. */
enum wifi_guard_phase { WG_RETRY, WG_SCANNING, WG_CONNECTING, WG_DHCP,
    WG_READY, WG_DISCONNECTING };
enum wifi_guard_event { WG_CONNECTED, WG_GOT_IP, WG_DISCONNECTED, WG_LOST_IP };
enum wifi_guard_action { WG_WAIT, WG_SCAN, WG_DISCOVER, WG_DISCONNECT, WG_VERIFY };
enum { WG_CONNECT_MS=30000U, WG_DHCP_MS=30000U, WG_DISCONNECT_MS=5000U };
typedef struct {
    enum wifi_guard_phase phase;
    uint32_t epoch, since_ms;
    bool associated;
} wifi_guard_t;

static uint32_t wifi_guard_enter(wifi_guard_t *s, enum wifi_guard_phase p, uint32_t now)
{
    s->phase=p;s->since_ms=now;
    if (++s->epoch==0) ++s->epoch; /* zero is an invalid operation ticket */
    return s->epoch;
}
static void wifi_guard_init(wifi_guard_t *s,uint32_t now)
{
    s->epoch=0;s->associated=false;wifi_guard_enter(s,WG_RETRY,now);
}
static void wifi_guard_event(wifi_guard_t *s,enum wifi_guard_event event,uint32_t now)
{
    switch(event){
    case WG_CONNECTED:
        s->associated=true;
        /* Duplicate connection events cannot extend DHCP or demote ready. */
        if(s->phase!=WG_READY && s->phase!=WG_DHCP && s->phase!=WG_DISCONNECTING)
            wifi_guard_enter(s,WG_DHCP,now);
        break;
    case WG_GOT_IP:
        s->associated=true;
        if(s->phase!=WG_READY)wifi_guard_enter(s,WG_READY,now);
        break;
    case WG_DISCONNECTED:
        s->associated=false;wifi_guard_enter(s,WG_RETRY,now);break;
    case WG_LOST_IP:
        if(s->associated && s->phase==WG_READY)wifi_guard_enter(s,WG_DHCP,now);
        break;
    }
}
static enum wifi_guard_action wifi_guard_action(const wifi_guard_t *s,uint32_t now)
{
    uint32_t elapsed=now-s->since_ms;
    if(s->phase==WG_RETRY)return WG_SCAN;
    if(s->phase==WG_READY)return WG_DISCOVER;
    if(s->phase==WG_CONNECTING && elapsed>=WG_CONNECT_MS)return WG_DISCONNECT;
    if(s->phase==WG_DHCP && elapsed>=WG_DHCP_MS)return WG_DISCONNECT;
    if(s->phase==WG_DISCONNECTING && elapsed>=WG_DISCONNECT_MS)return WG_VERIFY;
    return WG_WAIT;
}
static uint32_t wifi_guard_wait_ms(const wifi_guard_t *s,uint32_t now)
{
    uint32_t limit=s->phase==WG_CONNECTING?WG_CONNECT_MS:
        s->phase==WG_DHCP?WG_DHCP_MS:s->phase==WG_DISCONNECTING?WG_DISCONNECT_MS:1000U;
    uint32_t elapsed=now-s->since_ms;
    return elapsed>=limit?0:limit-elapsed;
}
static bool wifi_guard_ticket(const wifi_guard_t *s,enum wifi_guard_phase phase,uint32_t ticket)
{
    return ticket!=0 && s->phase==phase && s->epoch==ticket;
}
static uint32_t wifi_guard_begin_scan(wifi_guard_t *s,uint32_t now)
{
    return s->phase==WG_RETRY?wifi_guard_enter(s,WG_SCANNING,now):0;
}
static void wifi_guard_scan_failed(wifi_guard_t *s,uint32_t ticket,uint32_t now)
{
    if(wifi_guard_ticket(s,WG_SCANNING,ticket))wifi_guard_enter(s,WG_RETRY,now);
}
static uint32_t wifi_guard_begin_connect(wifi_guard_t *s,uint32_t ticket,uint32_t now)
{
    return wifi_guard_ticket(s,WG_SCANNING,ticket)?wifi_guard_enter(s,WG_CONNECTING,now):0;
}
static void wifi_guard_connect_failed(wifi_guard_t *s,uint32_t ticket,uint32_t now)
{
    /* A CONNECTED/GOT_IP/DISCONNECTED callback beats a late API result. */
    if(wifi_guard_ticket(s,WG_CONNECTING,ticket))wifi_guard_enter(s,WG_RETRY,now);
}
static uint32_t wifi_guard_begin_disconnect(wifi_guard_t *s,uint32_t now)
{
    return wifi_guard_action(s,now)==WG_DISCONNECT?wifi_guard_enter(s,WG_DISCONNECTING,now):0;
}
static bool wifi_guard_recovery_probe(wifi_guard_t *s,uint32_t ticket,int evidence,uint32_t now)
{
    /* Evidence: 0 explicitly disconnected, 1 still associated, -1 unknown.
     * Caller must not infer READY from netif-up alone. GOT_IP owns readiness. */
    if(!wifi_guard_ticket(s,WG_DISCONNECTING,ticket))return false;
    if(evidence==0){wifi_guard_event(s,WG_DISCONNECTED,now);return false;}
    s->since_ms=now; /* another bounded recovery attempt, never a fresh DHCP wait */
    return true;
}
#endif
