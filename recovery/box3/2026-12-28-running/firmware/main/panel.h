#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
enum { PANEL_DEVICES=1, PANEL_NETWORK, PANEL_FIND, PANEL_HELP, PANEL_HOME };
enum { NET_IDLE, NET_SEARCHING, NET_LIST, NET_CONNECTING, NET_OK, NET_FAILED, NET_BUSY, NET_RESTORED, NET_ERROR };
enum { NET_OPEN, NET_PSK, NET_OTHER };
#define NET_MAX 15
typedef struct {char name[33]; int8_t rssi; uint8_t auth;bool saved;} panel_ap_t;
typedef struct {panel_ap_t items[NET_MAX];unsigned count,status,serial;char current[33];uint8_t current_auth;} panel_net_t;
typedef struct {unsigned phase,battery,seconds,hr,spo2;uint32_t token;uint16_t suffix;bool valid,selected,stale,poor,paused,pending;} panel_node_t;
void panel_voice_link(unsigned op,uint32_t token);
void panel_step(unsigned action,bool wifi,bool service,bool busy);
bool panel_request(unsigned slot,uint32_t token,bool connect);
void panel_nodes(panel_node_t dst[2],bool find);
void panel_snapshot(panel_net_t *dst);
bool panel_submit(const panel_ap_t *ap,const char *pass);
static inline void panel_clear(void *p,size_t n){volatile unsigned char *v=p;while(n--)*v++=0;}

bool panel_visible(void);
