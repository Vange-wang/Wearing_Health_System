/* One touch surface above the scene. Draw strings are stable and never contain credentials. */
#include "caption_text.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#ifndef RIVER_PREVIEW
#include "esp_heap_caps.h"
#endif
enum {HOME,DEVICES,NETWORK,KEYS,CONFIRM,INFO,DISCONNECT};
typedef struct {
 lv_obj_t *obj;
 unsigned page,offset,poll,touched,keyset,n;
 uint32_t note,find,check_token,watch_at,notice_at;
 uint8_t check_slot,change[2],notice;
 uint32_t linked[2];
 char banner[48];
 bool wifi,service,busy;
 panel_net_t net;
 panel_ap_t ap;
 panel_node_t node[2];
 char key[64],keys[30][2],line[12][90];
} touch_t;
static touch_t *p;
bool panel_visible(void){return p && p->page!=HOME;}
#define CARD 0xFFFFFF
#define MUTE 0x526581
#define STRIP 0x1A3355
#define OKAY 0x0A776D
#define WARM 0xFFE1C7
#define MAINBTN 0x146962
#define SOFT 0xD6E3F2
static const char *const boards[]={
 "qwertyuiopasdfghjkl;zxcvbnm,./",
 "QWERTYUIOPASDFGHJKL:ZXCVBNM?!_",
 "1234567890!@#$%^&*()-_=+./?,:;",
 "[]{}<>|\\~\x60'\"!?@#%&*+=_-/:,.()$"
};
static void surface(lv_layer_t *l,int x,int y,int w,int h,uint32_t c,int radius)
{
 lv_area_t a={x,y,x+w-1,y+h-1};
 lv_draw_rect_dsc_t d;lv_draw_rect_dsc_init(&d);
 d.bg_color=lv_color_hex(c);d.bg_opa=LV_OPA_COVER;d.radius=radius;
 lv_draw_rect(l,&d,&a);
}
static void puttext(lv_layer_t *l,int x,int y,int w,const char *t,uint32_t fg,lv_text_align_t align)
{
 if(!t || !*t || y+20<l->_clip_area.y1 || y>l->_clip_area.y2)return;
 lv_area_t a={x,y,x+w-1,y+19};
 lv_draw_label_dsc_t s;lv_draw_label_dsc_init(&s);
 s.font=&alpine_ui;s.color=lv_color_hex(fg);
 s.text=t;s.align=align;s.opa=LV_OPA_COVER;
 lv_draw_label(l,&s,&a);
}
static void drawbtn(lv_layer_t *l,int x,int y,int w,int h,const char *t,uint32_t bg)
{
 if(y+h<l->_clip_area.y1 || y>l->_clip_area.y2)return;
 if(bg)surface(l,x,y,w,h,bg,w<36?6:h<=35?15:11);
 uint32_t fg=bg==MAINBTN || bg==STRIP?CARD:bg==WARM?0x863D20:INK;
 puttext(l,x,y+(h-20)/2,w,t,fg,LV_TEXT_ALIGN_CENTER);
}
#define lineout(y,s) drawbtn(l,4,y,312,20,s,0)
static void netname(char *out,const char *name,unsigned max)
{
 unsigned i=0,w=0;size_t len=strnlen(name,33);
 if(len>32 || !caption_text_valid(name,len)){strcpy(out,"未知网络");return;}
 while(i<len){
  unsigned char b=name[i];
  unsigned n=b<128?1:b<224?2:b<240?3:4;
  w+=b<128?1:2;
  if(w>max){memcpy(out+i,"..",3);return;}
  if(b<32 || b==127)out[i]='?';else memcpy(out+i,name+i,n);
  i+=n;
 }
 out[i]=0;
}
static bool panel_current(const panel_ap_t *ap)
{
 return p->wifi && p->net.current[0] && ap->auth==p->net.current_auth &&
        !strcmp(ap->name,p->net.current);
}
static void format_panel(void)
{
 if(p->page==DEVICES){
  static const char *const states[]={"未连接","正在连接","正在识别","已连接","正在断开","蓝牙未就绪"};
  for(int i=0;i<2;i++){
   panel_node_t v=p->node[i];
   char *data=p->line[2*i+1],*age=p->line[i+4];
    const char *state=v.pending?"处理中":v.phase==0&&v.paused?"已断开":states[v.phase<6?v.phase:5];
    if(v.token)snprintf(p->line[2*i],90,"设备 %d  %04X  %s",i+1,(unsigned)v.suffix,state);
    else snprintf(p->line[2*i],90,"设备 %d   %s",i+1,state);
    if(v.phase!=3)strcpy(data,v.paused?"已暂停自动重连":v.phase==0?"请打开检测设备":"等待设备就绪");
   else if(!v.valid)strcpy(data,"等待第一组数据");
   else if(v.stale)strcpy(data,"数据已过期，等待更新");
   else if(v.poor)strcpy(data,"信号不稳，请检查佩戴");
   else {
    char a[16]="--",b[16]="--";
    if(v.hr)snprintf(a,sizeof(a),"%u",v.hr);
    if(v.spo2)snprintf(b,sizeof(b),"%u%%",v.spo2);
    snprintf(data,90,"心率 %s    血氧 %s",a,b);
   }
   if(v.phase==3 && v.valid&&!v.stale){
    if(v.battery<=100)snprintf(age,90,"%u秒前  电量%u%%",v.seconds,v.battery);
    else snprintf(age,90,"%u秒前",v.seconds);
   }else age[0]=0;
   if(v.phase==3 && v.selected && !v.stale && !v.poor && v.valid)strcat(age,"  使用中");
  }
 }else if(p->page==DISCONNECT){
  snprintf(p->line[0],90,"断开设备 %u  %04X 吗？",p->check_slot+1,(unsigned)p->node[p->check_slot].suffix);
 }else if(p->page==NETWORK){
  char name[40]={0};
  netname(name,p->net.current,20);snprintf(p->line[0],90,"已连接  %s",name);
  for(unsigned i=0;i<3 && p->offset+i<p->net.count;i++){
   panel_ap_t *a=&p->net.items[p->offset+i];
   netname(p->line[i+1],a->name,19);
   snprintf(p->line[i+5],90,"%s %s",panel_current(a)?"已连接":a->saved?"已存":a->auth==NET_OPEN?"开放":a->auth==NET_PSK?"密码":"不支持",a->rssi>=-58?"强":a->rssi>=-73?"中":"弱");
  }
  snprintf(p->line[9],90,"%u/%u",p->offset/3+1,p->net.count?(p->net.count+2)/3:1);
 }else if(p->page==KEYS || p->page==CONFIRM){
  netname(p->line[0],p->ap.name,p->page==KEYS?16:32);
  char mask[19]={0};memset(mask,'*',p->n>18?18:p->n);
  snprintf(p->line[1],90,"%s  %u/63",mask,p->n);
  for(unsigned i=0;i<30;i++)p->keys[i][0]=boards[p->keyset][i];
 }
}
static void refresh_panel(void)
{
 format_panel();
 lv_obj_invalidate(p->obj);
}
static const char *netnote(void)
{
 if(p->note)return "请等对话结束后重试";
 switch(p->net.status){
 case NET_SEARCHING:return "正在查找附近网络";
 case NET_CONNECTING:return "正在连接，请稍等";
 case NET_FAILED:return "未连上，已恢复自动连接";
 case NET_RESTORED:return "未连上，已返回原网络";
 case NET_BUSY:return "设备忙，请稍后再试";
 case NET_ERROR:return "扫描失败，请重新扫描";
 case NET_LIST:if(!p->net.count)return "未发现网络，请重新扫描";break;
 default:break;
 }
 return p->wifi && p->net.current[0]?p->line[0]:"未连接网络";
}
static void draw_panel(lv_event_t *event)
{
 lv_layer_t *l=lv_event_get_layer(event);
 if(!panel_visible()){
  if(p->notice)drawbtn(l,89,4,142,26,p->banner,p->notice==1?MAINBTN:WARM);
  return;
 }
 const char *title=p->page==DISCONNECT?"断开确认":p->page==DEVICES?"检测设备":p->page==NETWORK?"无线网络":
  p->page==KEYS?p->line[0]:p->page==CONFIRM?"连接确认":"使用帮助";
 surface(l,0,0,320,40,STRIP,0);
 drawbtn(l,6,4,63,32,"返回",SOFT);
 if(p->notice && (p->page==DEVICES || p->page==INFO || p->page==NETWORK))
  drawbtn(l,72,3,176,35,p->banner,p->notice==1?MAINBTN:WARM);
 else puttext(l,72,10,176,title,CARD,LV_TEXT_ALIGN_CENTER);
 drawbtn(l,251,4,63,32,"主页",SOFT);
 if(p->page==DEVICES){
  for(int i=0;i<2;i++){
   int y=43+i*75;
   panel_node_t *v=&p->node[i];
   drawbtn(l,6,y,308,71,NULL,CARD);
   surface(l,12,y+10,4,51,v->phase==3?OKAY:v->pending?0xED9546:0xAABBCF,2);
   puttext(l,22,y+4,197,p->line[2*i],INK,LV_TEXT_ALIGN_LEFT);
   puttext(l,22,y+(p->line[i+4][0]?25:37),197,p->line[2*i+1],
           v->valid && !v->poor && !v->stale?OKAY:MUTE,LV_TEXT_ALIGN_LEFT);
   puttext(l,22,y+46,197,p->line[i+4],MUTE,LV_TEXT_ALIGN_LEFT);
   bool ready=v->phase==3 && !v->pending;
   bool available=v->phase==0 && !v->pending;
   drawbtn(l,224,y+12,82,47,ready?"断开":available?(v->token?"连接":"查找"):"请稍候",
           ready?WARM:available?MAINBTN:SOFT);
  }
  drawbtn(l,5,194,100,42,p->find?"已请求":"查找设备",MAINBTN);
  drawbtn(l,110,194,100,42,"无线网络",CARD);drawbtn(l,215,194,100,42,"帮助",CARD);
 }else if(p->page==DISCONNECT){
  surface(l,9,49,302,125,CARD,14);
  surface(l,140,54,40,4,0xF18C56,2);
  lineout(68,p->line[0]);
  puttext(l,8,107,304,"本次开机不再自动连接",MUTE,LV_TEXT_ALIGN_CENTER);
  lineout(134,"点连接可恢复");
  drawbtn(l,7,184,145,49,"取消",SOFT);
  drawbtn(l,161,184,152,49,"确认断开",WARM);
 }else if(p->page==NETWORK){
  puttext(l,6,43,308,netnote(),OKAY,LV_TEXT_ALIGN_CENTER);
  if(!p->net.count){
   surface(l,9,72,302,107,CARD,14);
   puttext(l,10,98,300,"扫描附近的网络",INK,LV_TEXT_ALIGN_CENTER);
   puttext(l,10,130,300,"请使用 2.4 GHz 无线网络",MUTE,LV_TEXT_ALIGN_CENTER);
  }
  for(unsigned i=0;i<3 && p->offset+i<p->net.count;i++){
   int y=66+41*i;
   const panel_ap_t *ap=&p->net.items[p->offset+i];
   bool linked=panel_current(ap);
   surface(l,6,y,308,38,linked?0xC9EEE5:CARD,10);
   for(int j=0;j<3;j++){
    bool full=j==0 || (j==1?ap->rssi>=-73:ap->rssi>=-58);
    surface(l,15+6*j,y+21-j*5,4,6+j*5,full?OKAY:0xBDCBDA,2);
   }
   puttext(l,40,y+9,170,p->line[i+1],INK,LV_TEXT_ALIGN_LEFT);
   puttext(l,213,y+9,91,p->line[i+5],linked?OKAY:MUTE,LV_TEXT_ALIGN_RIGHT);
  }
  drawbtn(l,5,193,101,43,"扫描",MAINBTN);drawbtn(l,111,193,74,43,"上页",CARD);
  drawbtn(l,187,204,49,20,p->line[9],0);drawbtn(l,238,193,77,43,"下页",CARD);
 }else if(p->page==KEYS){
  surface(l,6,43,225,24,CARD,7);
  drawbtn(l,2,45,235,20,p->note?"请输 8 到 63 位密码":p->n?p->line[1]:"请输入密码",0);
  drawbtn(l,238,42,77,26,"删除",WARM);
  for(unsigned i=0;i<30;i++)drawbtn(l,1+32*(i%10),71+41*(i/10),30,39,p->keys[i],CARD);
  drawbtn(l,2,195,64,42,p->keyset==0?"ABC":"abc",SOFT);drawbtn(l,69,195,64,42,p->keyset==2?"更多":"123",SOFT);
  drawbtn(l,136,195,75,42,"空格",CARD);drawbtn(l,214,195,104,42,"下一步",MAINBTN);
 }else if(p->page==CONFIRM){
  surface(l,8,46,304,135,CARD,13);
  lineout(54,p->ap.auth==NET_OPEN?"连接开放网络":p->ap.saved?"使用已存密码":"连接加密网络");puttext(l,12,83,296,p->line[0],OKAY,LV_TEXT_ALIGN_CENTER);
  surface(l,35,110,250,1,SOFT,0);
  lineout(121,"切换时语音会暂时断开");lineout(151,p->note?"请等对话结束后重试":p->ap.saved?"可重新输入密码":"仅本次开机使用");
  drawbtn(l,7,189,145,45,p->ap.saved?"输入密码":"取消",CARD);drawbtn(l,161,189,152,45,"确认连接",MAINBTN);
 }else{
  surface(l,8,46,304,108,CARD,13);
  static const char *const hint[]={"说「喵喵同学」唤醒我","提示音后，说出你的问题","说「退下」结束聆听"};
  static const char *const number[]={"1","2","3"};
  for(int i=0;i<3;i++){
   drawbtn(l,22,52+i*34,24,24,number[i],SOFT);
   puttext(l,59,54+i*34,244,hint[i],INK,LV_TEXT_ALIGN_LEFT);
  }
  puttext(l,5,161,310,p->service?"语音服务已连接":"语音服务未连接",p->service?OKAY:MUTE,LV_TEXT_ALIGN_CENTER);
  drawbtn(l,9,189,147,45,"检测设备",MAINBTN);drawbtn(l,164,189,147,45,"无线网络",CARD);
 }
}
/* Each row holds its latest undelivered transition. Only repaint a changed
 * banner. Do not add a timer, LVGL object, radio task or audio callback. */
static void banner(unsigned kind,const char *text){
 p->notice=kind;p->notice_at=lv_tick_get();
 snprintf(p->banner,sizeof(p->banner),"%s",text);
}
static bool watch_nodes(uint32_t now){
 bool changed=false;
 if(now-p->watch_at>=500){
  panel_node_t sample[2];
  panel_nodes(sample,false);
  p->watch_at=now;
  for(int i=0;i<2;i++){
   uint32_t link=sample[i].phase==3?sample[i].token:0;
   if(sample[i].phase==4)continue; /* wait for actual disconnect */
   if(link!=p->linked[i]){
    p->change[i]=!link?2:p->linked[i]?3:1;
    p->linked[i]=link;
   }else if(!link && sample[i].phase==0 &&
       (p->node[i].phase==1 || p->node[i].phase==2 ||
        (p->node[i].pending && p->node[i].phase==0)))p->change[i]=4;
  }
  if(p->page==DEVICES)changed=memcmp(sample,p->node,sizeof(sample))!=0;
  if(p->page!=DISCONNECT)memcpy(p->node,sample,sizeof(sample));
 }
 if(p->notice && now-p->notice_at>=2400){p->notice=0;changed=true;}
 if(!p->notice && p->page!=DISCONNECT && p->page!=KEYS && p->page!=CONFIRM){
  for(int i=0;i<2;i++)if(p->change[i]){
   unsigned k=p->change[i];p->change[i]=0;
   p->notice=k==3?1:k;p->notice_at=now;
   snprintf(p->banner,sizeof(p->banner),"设备 %d %s",i+1,
     k==1?"已连接":k==2?"已断开":k==3?"已重连":"未连上");
   changed=true;break;
  }
 }
 return changed;
}
static void poll_panel(void)
{
 if(p->page==DEVICES)panel_nodes(p->node,false);
 if(p->page==NETWORK || p->page==KEYS || p->page==CONFIRM){
  unsigned serial=p->net.serial;panel_snapshot(&p->net);
  if(p->net.serial!=serial)p->offset=0;
 }
 p->poll=lv_tick_get();
}
static void navigate(unsigned dest)
{
 if(dest!=KEYS && dest!=CONFIRM){panel_clear(p->key,sizeof(p->key));p->n=p->keyset=0;}
 p->page=dest;p->note=p->find=0;p->touched=lv_tick_get();
 lv_obj_set_height(p->obj,dest?240:44);
 lv_obj_set_style_bg_opa(p->obj,dest?LV_OPA_COVER:LV_OPA_TRANSP,0);
 if(!dest)ui.first=true;
 poll_panel();refresh_panel();
}
/* Only a confirmed, still-visible device page may operate on a named peer. */
void panel_voice_link(unsigned op,uint32_t token)
{
 if(!p || p->page!=DEVICES || op<1 || op>4 || !token)return;
 unsigned slot=(op-1)/2;
 bool connect=(op&1U)!=0;
 bool ok=p->node[slot].token==token && panel_request(slot,token,connect);
 banner(ok && connect?1:2,ok?(connect?"正在连接":"正在断开"):"状态已变化");
 poll_panel();refresh_panel();
}
static void touch_press(int x,int y)
{
 if(!p || x<0 || x>=320 || y<0 || y>=240)return;
 p->touched=lv_tick_get();p->note=0;
 if(!p->page){
  if(p->notice && x>=89 && x<=230 && y<34){navigate(DEVICES);return;}
  if(y<44 && x<=105)navigate(DEVICES);
  else if(y<44 && x>=202)navigate(NETWORK);
  return;
 }
 if(y<39){
  if(x<73)navigate(p->page==KEYS?NETWORK:p->page==CONFIRM?
   (p->ap.auth==NET_OPEN || p->ap.saved?NETWORK:KEYS):(p->page==INFO || p->page==DISCONNECT)?DEVICES:HOME);
  else if(x>=247)navigate(HOME);
  return;
 }
 if(p->page==DISCONNECT && y>=184){
  if(x>=161){
   bool ok=panel_request(p->check_slot,p->check_token,false);
   banner(2,ok?"正在断开":"状态已变化");
  }
  navigate(DEVICES);return;
 }
 if(p->page==DEVICES && x>=218 && y>=46 && y<187){
  unsigned i=y<117?0:1;
  if(y<48+(int)i*75 || y>107+(int)i*75)return;
  panel_node_t v=p->node[i];
  if(v.pending)return;
  if(v.phase==3 && v.token){
   p->check_slot=i;p->check_token=v.token;
   navigate(DISCONNECT);return;
  }
  if(v.phase==0){
   if(v.token){
    bool ok=panel_request(i,v.token,true);
    banner(ok?1:2,ok?"正在连接":"状态已变化");
   }else panel_nodes(p->node,true);
   poll_panel();refresh_panel();
  }
  return;
 }
 if(p->page==DEVICES && y>=193){
  if(x<107){if(!p->find && p->node[0].phase!=5){panel_nodes(p->node,true);p->find=p->touched;}}
  else navigate(x<213?NETWORK:INFO);
 }else if(p->page==INFO && y>=188)navigate(x<160?DEVICES:NETWORK);
 else if(p->page==NETWORK){
  if(p->net.status==NET_SEARCHING || p->net.status==NET_CONNECTING)return;
  if(y>=192){
   if(x<108){
    if(p->busy || !panel_submit(NULL,NULL))p->note=p->touched;
    poll_panel();
   }else if(x<186 && p->offset)p->offset-=3;
   else if(x>=236 && p->offset+3<p->net.count)p->offset+=3;
  }else if(y>=66 && y<189){
   unsigned i=p->offset+(unsigned)(y-66)/41;
   if(i>=p->net.count || p->net.items[i].auth==NET_OTHER)return;
   p->ap=p->net.items[i];poll_panel();
   if(!panel_current(&p->ap))navigate(p->ap.auth==NET_OPEN || p->ap.saved?CONFIRM:KEYS);
  }
 }else if(p->page==KEYS){
  unsigned old_set=p->keyset;
  if(y<71){if(x>=236 && p->n)p->key[--p->n]=0;}
  else if(y<194){
   unsigned i=(unsigned)(y-71)/41*10+(unsigned)x/32;
   if(p->n<63)p->key[p->n++]=boards[p->keyset][i];
  }else if(x<68)p->keyset=p->keyset==0?1:0;
  else if(x<135)p->keyset=p->keyset==2?3:2;
  else if(x<213){if(p->n<63)p->key[p->n++]=' ';}
  else if(p->n>=8)navigate(CONFIRM);
  else p->note=p->touched;
  if(p->page==KEYS && old_set==p->keyset){
   /* Do not repaint the keyboard for each character. */
   format_panel();
   lv_area_t mask={0,39,235,69};lv_obj_invalidate_area(p->obj,&mask);
   return;
  }
 }else if(p->page==CONFIRM && y>=187){
  poll_panel();
  if(panel_current(&p->ap))navigate(NETWORK);
  else if(x<157 && p->ap.saved){p->ap.saved=false;navigate(KEYS);}
  else if(x<157)navigate(NETWORK);
  else if(!p->busy && panel_submit(&p->ap,p->ap.saved?NULL:p->key))navigate(NETWORK);
  else p->note=p->touched;
 }
 refresh_panel();
}
static void touch_event(lv_event_t *event)
{
 (void)event;
 lv_indev_t *indev=lv_indev_active();
 if(!indev)return;
 lv_point_t pt;lv_indev_get_point(indev,&pt);touch_press(pt.x,pt.y);
}
void panel_step(unsigned action,bool wifi,bool service,bool busy)
{
 static bool attempted;
 if(!attempted){
  attempted=true;
#ifdef RIVER_PREVIEW
  p=calloc(1,sizeof(*p));
#else
  p=heap_caps_calloc(1,sizeof(*p),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
#endif
  if(!p)return;
  p->obj=lv_obj_create(lv_screen_active());
  if(!p->obj){free(p);p=NULL;return;}
  lv_obj_remove_style_all(p->obj);
  lv_obj_set_size(p->obj,320,44);lv_obj_set_pos(p->obj,0,0);
  lv_obj_set_style_bg_color(p->obj,lv_color_hex(0xEDF3FA),0);
  lv_obj_set_style_bg_opa(p->obj,LV_OPA_TRANSP,0);
  lv_obj_add_flag(p->obj,LV_OBJ_FLAG_CLICKABLE);
  lv_obj_remove_flag(p->obj,LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_add_event_cb(p->obj,draw_panel,LV_EVENT_DRAW_MAIN,NULL);
  lv_obj_add_event_cb(p->obj,touch_event,LV_EVENT_SHORT_CLICKED,NULL);
 }
 if(!p)return;
 bool diff=p->wifi!=wifi || p->service!=service;
 p->wifi=wifi;p->service=service;p->busy=busy;
 if(action && action<=PANEL_HOME && p->page!=KEYS && p->page!=CONFIRM && p->page!=DISCONNECT){
  navigate(action==PANEL_HOME?HOME:action==PANEL_NETWORK?NETWORK:action==PANEL_HELP?INFO:DEVICES);
  if(action==PANEL_FIND)touch_press(30,214);
 }
 uint32_t now=lv_tick_get();
 bool notice_changed=watch_nodes(now);
 if(!p->page){if(notice_changed)lv_obj_invalidate(p->obj);return;}
 diff=diff || notice_changed;
 if(now-p->touched>=90000){navigate(HOME);return;}
 if(p->note && now-p->note>=2400){p->note=0;diff=true;}
 if(p->find && now-p->find>=2400){p->find=0;diff=true;}
 if((p->page==NETWORK || p->page==KEYS || p->page==CONFIRM) && now-p->poll>=400){
  unsigned status=p->net.status,serial=p->net.serial;poll_panel();
  if(p->page!=NETWORK && panel_current(&p->ap)){navigate(NETWORK);return;}
  if(status!=p->net.status || serial!=p->net.serial)diff=true;
 }
 if(diff)refresh_panel();
}
#ifdef RIVER_PREVIEW
#include "../touch_fixture.inc"
#endif

