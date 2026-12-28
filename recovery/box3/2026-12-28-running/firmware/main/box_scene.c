/* Alpine day and night. Set up once under the display lock. Only the small, changing
 * parts are animated. No network, filesystem or audio work here. */
#include "box_scene.h"
#include "lvgl.h"
#include <stdint.h>
#include "box_art.h"
#include "panel.h"
#include <stdio.h>
#include "box_clock.inc"

LV_FONT_DECLARE(box_caption_font);
#include "alpine_font.inc"
#define INK 0x193253
#define GREEN 0x158273
#define PAPER 0xFCF5E5
static struct {
    lv_obj_t *sky,*sep,*digit[4],*date,*face,*floaty,*glow,*sprout,*wifi,*online,*name,*dot;
    lv_obj_t *mic,*status,*wave[5],*dots[3];
    box_scene_mode_t mode;
    uint32_t entered,last;
    bool night,init,first,ready,connected,blink;
} ui;

static void show(lv_obj_t *obj, bool visible)
{
    if (visible) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
}

static lv_obj_t *fixed(lv_obj_t *obj, int x, int y)
{
    if (obj) {
        lv_obj_remove_flag(obj, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_set_pos(obj,x,y);
    }
    return obj;
}

static lv_obj_t *block(lv_obj_t *parent, int x, int y, int w, int h, int r, uint32_t rgb)
{
    lv_obj_t *obj=lv_obj_create(parent);
    if (!obj) return NULL;
    lv_obj_remove_style_all(obj);
    fixed(obj,x,y);
    lv_obj_set_size(obj,w,h);
    lv_obj_set_style_radius(obj,r,0);
    lv_obj_set_style_bg_color(obj,lv_color_hex(rgb),0);
    lv_obj_set_style_bg_opa(obj,LV_OPA_COVER,0);
    return obj;
}

static lv_obj_t *icon(lv_obj_t *parent, int x, int y, const lv_image_dsc_t *src)
{
    lv_obj_t *img=fixed(lv_image_create(parent),x,y);
    if (img) lv_image_set_src(img,src);
    return img;
}

static lv_obj_t *copyline(lv_obj_t *parent, int x, int y, uint32_t color)
{
    lv_obj_t *s=fixed(lv_label_create(parent),x,y);
    if (s) {
        lv_obj_set_style_text_color(s,lv_color_hex(color),0);
        lv_obj_set_style_text_font(s,&alpine_ui,0);
        lv_label_set_text_static(s,"");
    }
    return s;
}

static void clock_step(void)
{
    static const lv_image_dsc_t *const digits[2][11]={
        {&art_d00,&art_d01,&art_d02,&art_d03,&art_d04,&art_d05,&art_d06,&art_d07,&art_d08,&art_d09,&art_d010},
        {&art_d10,&art_d11,&art_d12,&art_d13,&art_d14,&art_d15,&art_d16,&art_d17,&art_d18,&art_d19,&art_d110}};
    static uint32_t prev=UINT32_MAX;
    static char date[40];
    uint32_t now=local_minutes();
    if(now==prev)return;
    unsigned h=now/60%24,m=now%60;
    bool night=now && (h<6 || h>=18);
    if(prev==UINT32_MAX || ui.night!=night){
        ui.night=night;
        lv_image_set_src(ui.sky,night?&art_night:&art_day);
        lv_image_set_src(ui.sep,night?&art_sep1:&art_sep0);
        lv_obj_set_style_text_color(ui.date,lv_color_hex(night?0xfff1d8:INK),0);
        lv_image_set_src(ui.floaty,night?&art_glint:&art_balloon);
        lv_obj_set_pos(ui.floaty,night?59:33,night?68:48);
    }
    unsigned n[]={h/10,h%10,m/10,m%10};
    for(unsigned i=0;i<4;i++){
        const lv_image_dsc_t *img=digits[night][now?n[i]:10];
        if(lv_image_get_src(ui.digit[i])!=img)lv_image_set_src(ui.digit[i],img);
    }
    if(!now)lv_label_set_text_static(ui.date,"等待同步");
    else if(!prev || now/1440!=prev/1440){
        static const char *const dayname[]={"日","一","二","三","四","五","六"};
        unsigned month,day,week;
        local_date(now,&month,&day,&week);
        snprintf(date,sizeof(date),"%u月%u日 周%s",month,day,dayname[week]);
        lv_label_set_text_static(ui.date,date);
    }
    prev=now;
}

void box_scene_init(void)
{
    if (ui.init) return;
    lv_obj_t *root=lv_screen_active();
    lv_obj_remove_flag(root,LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_color(root,lv_color_hex(PAPER),0);
    ui.sky=icon(root,0,0,&art_day);
    if(!ui.sky || !block(root,8,6,77,33,16,0xfff7e8) ||
       !block(root,235,6,77,33,16,0xfff7e8))return;
    ui.sprout=icon(root,16,11,&art_bud);
    ui.name=copyline(root,43,12,INK);
    ui.wifi=icon(root,283,10,&art_down);
    ui.online=copyline(root,248,12,INK);
    ui.dot=block(root,240,20,5,5,3,GREEN);
    ui.face=icon(root,132,108,&art_face00);
    ui.floaty=icon(root,33,48,&art_balloon);
    ui.glow=icon(root,231,141,&art_glint);
    ui.status=copyline(root,0,207,0xFFF9E9);
    ui.mic=icon(root,93,206,&art_mic);
    ui.date=copyline(root,90,9,INK);
    if(!ui.date)return;
    lv_obj_set_width(ui.date,140);
    lv_obj_set_style_text_align(ui.date,LV_TEXT_ALIGN_CENTER,0);
    for(int i=0;i<4;i++){
        ui.digit[i]=icon(root,92+i*31+(i>=2?15:0),31,&art_d010);
        if(!ui.digit[i])return;
    }
    ui.sep=icon(root,154,31,&art_sep0);
    if(!ui.sep || !ui.sprout || !ui.name || !ui.wifi || !ui.online || !ui.dot ||
       !ui.face || !ui.floaty || !ui.glow || !ui.status || !ui.mic)return;
    for (int i=0;i<5;i++) {
        ui.wave[i]=block(root,0,0,4,6,3,0xFFDA86);
        if (!ui.wave[i]) return;
    }
    for (int i=0;i<3;i++) {
        ui.dots[i]=block(root,205+12*i,214,6,6,3,0xFFDA86);
        if (!ui.dots[i]) return;
    }
    ui.init=ui.first=true;
    box_scene_update(BOX_OFFLINE,false,false);
}

static const lv_image_dsc_t *eyes(box_scene_mode_t m,bool blink)
{
    if (m==BOX_LISTEN) return blink?&art_face11:&art_face10;
    if (m==BOX_THINK) return blink?&art_face21:&art_face20;
    if (m==BOX_OFFLINE) return blink?&art_face31:&art_face30;
    return blink?&art_face01:&art_face00;
}

static bool has_words,was_words;
void box_scene_words(bool visible){has_words=visible;}
void box_scene_update(box_scene_mode_t mode, bool wifi, bool service)
{
    if (!ui.init || panel_visible()) return;
    const bool speech=mode==BOX_SPEAK, search=mode==BOX_SEARCH;
    const bool listen=mode==BOX_LISTEN, think=mode==BOX_THINK;
    const bool idle=mode==BOX_IDLE;
    clock_step();
    uint32_t now=lv_tick_get();
    bool changed=(speech && has_words!=was_words) || ui.first || mode!=ui.mode || wifi!=ui.connected || service!=ui.ready;
    if (changed) {
        if (ui.first || mode!=ui.mode) ui.entered=now;
        was_words=has_words;
        ui.first=false; ui.mode=mode; ui.connected=wifi; ui.ready=service;
        lv_label_set_text_static(ui.name,"设备");
        lv_label_set_text_static(ui.online,wifi&&service?"在线":"离线");
        lv_obj_set_style_bg_color(ui.dot,lv_color_hex(wifi&&service?GREEN:0xE97144),0);
        lv_image_set_src(ui.wifi,wifi?&art_wifi:&art_down);
        show(ui.status,(!speech || !has_words) && !search);
        show(ui.mic,idle);
        show(ui.glow,!speech && !search);
        if (speech && !has_words) {
            lv_label_set_text_static(ui.status,"正在回答");
            lv_obj_set_x(ui.status,128);
        }else if (!speech && !search) {
            const char *text=idle?"喊「喵喵同学」":listen?"我在听":think?"正在思考":
                             wifi?"正在连接语音服务":"正在连接网络";
            lv_label_set_text_static(ui.status,text);
            lv_obj_set_x(ui.status,idle?117:listen?157:think?111:wifi?96:112);
        }
        for (int i=0;i<5;i++) show(ui.wave[i],listen);
        for (int i=0;i<3;i++) show(ui.dots[i],think);
    }
    uint32_t step=(now-ui.entered)/160U;
    if (!changed && step==ui.last) return;
    ui.last=step;
    {
        bool blink=step%26U==19U;
        /* A skipped display tick must never leave an old mouth pose. */
        if (changed || blink!=ui.blink || speech) {
            ui.blink=blink;
            lv_image_set_src(ui.face,eyes(speech && (step%5==1 || step%5==3)?BOX_LISTEN:mode,blink));
        }
        static const int8_t drift[]={0,1,2,3,4,4,3,2,1,0,-1,-2,-3,-4,-4,-3,-2,-1};
        if(ui.night){
            lv_obj_set_pos(ui.floaty,58+drift[(step/4)%18],72+drift[(step/3)%18]);
        }else{
            lv_obj_set_pos(ui.floaty,30+drift[(step/6)%18],50+drift[(step/3)%18]);
        }
        if(!speech && !search){
            lv_obj_set_pos(ui.glow,238+drift[(step/2)%18],141+drift[(step/4)%18]);
        }
    }
    if (listen) {
        /* State cue only. No sampling of PCM or the microphone. */
        static const uint8_t beat[]={4,7,11,17,14,10,6,10,15};
        for (int i=0;i<5;i++) {
            int h=beat[(step+i*2)%9];
            lv_obj_set_height(ui.wave[i],h);
            lv_obj_set_pos(ui.wave[i],112+i*7,217-h/2);
        }
    }
    if (think) for (int i=0;i<3;i++)
        lv_obj_set_y(ui.dots[i],(step+i*4)%6==0?207:213);
}



#include "panel.inc"
