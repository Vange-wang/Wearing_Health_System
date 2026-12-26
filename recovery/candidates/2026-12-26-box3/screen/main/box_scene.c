/* BOX3 night desk. Only the LVGL owner calls this file. All assets live in
 * application flash. No timers, model access, audio waits or decoder I/O. */
#include "box_scene.h"
#include "lvgl.h"
#include <stdint.h>
#include "box_art.h"

LV_FONT_DECLARE(box_caption_font);
#define INK 0xF6F4ED
#define MINT 0x82E6D3
#define PEACH 0xFFBC7C
#define LILAC 0xB6ADFF
#define NAVY 0x101628
#define BLUE 0x1B2740

static struct {
    lv_obj_t *mark, *name, *wifi, *link, *sky, *shadow;
    lv_obj_t *cat, *face, *cap, *subtitle, *mic, *status, *wave[7];
    lv_obj_t *lights[2], *hints[3], *ridge, *moon, *arcs[2], *online;
    box_scene_mode_t mode;
    uint32_t entered, last_step;
    bool init, first, connected, ready, blinking;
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
        lv_obj_set_style_text_font(s,&box_caption_font,0);
        lv_label_set_text_static(s,"");
    }
    return s;
}

void box_scene_init(void)
{
    if (ui.init) return;
    lv_obj_t *root=lv_screen_active();
    lv_obj_remove_flag(root,LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_color(root,lv_color_hex(NAVY),0);
    /* Solid tones are intentional: smooth gradients band on RGB565. */
    /* Only repaint the sky on mode transitions. Animated elements use
     * small local rectangles; the full wallpaper is never an animation. */
    ui.sky=block(root,0,36,320,156,0,NAVY);
    if (!ui.sky) return;
    lv_obj_set_style_bg_opa(ui.sky,LV_OPA_TRANSP,0);
    ui.ridge=icon(root,0,156,&art_ridge);
    if (!ui.ridge) return;
    lv_obj_move_background(ui.ridge);
    ui.moon=icon(ui.sky,234,6,&art_moon);
    ui.arcs[0]=icon(ui.sky,42,43,&art_waves_l);
    ui.arcs[1]=icon(ui.sky,243,43,&art_waves);
    static const uint8_t stars[][3]={
        {24,69,3},{48,108,4},{92,14,3},{79,122,3},{238,18,4},
        {32,18,3},{247,128,3},{224,85,2},{194,9,2},{163,144,2}
    };
    for (unsigned i=0;i<sizeof(stars)/sizeof(stars[0]);++i) {
        int x=stars[i][0]+(i==7?65:0), d=stars[i][2];
        block(ui.sky,x,stars[i][1],d,d,3,(i%3==0)?0x8790B5:0x586481);
    }
    ui.lights[0]=icon(ui.sky,53,41,&art_glint);
    ui.lights[1]=icon(ui.sky,255,66,&art_spark);
    ui.shadow=block(ui.sky,86,131,157,14,LV_RADIUS_CIRCLE,0x0D1427);
    if (ui.shadow) lv_obj_set_style_bg_opa(ui.shadow,LV_OPA_60,0);
    ui.mark=icon(root,14,10,&art_paw);
    ui.name=copyline(root,45,10,INK);
    ui.wifi=icon(root,280,12,&art_down);
    ui.online=copyline(root,222,10,0xABC0D6);
    ui.link=block(root,219,18,8,8,LV_RADIUS_CIRCLE,MINT);
    ui.cat=icon(root,68,38,&art_body);
    ui.face=icon(root,111,84,&art_idle);
    ui.cap=block(root,10,65,300,163,20,BLUE);
    ui.subtitle=block(root,68,190,184,38,LV_RADIUS_CIRCLE,0x2B3851);
    if (!ui.mark || !ui.cat || !ui.face || !ui.cap || !ui.link ||
        !ui.name || !ui.wifi || !ui.subtitle || !ui.online ||
        !ui.moon || !ui.arcs[0] || !ui.arcs[1]) return;
    lv_obj_set_style_border_width(ui.cap,1,0);
    lv_obj_set_style_border_color(ui.cap,lv_color_hex(0x384762),0);
    lv_obj_set_style_border_width(ui.subtitle,1,0);
    lv_obj_set_style_border_color(ui.subtitle,lv_color_hex(0x435470),0);
    ui.mic=icon(root,83,197,&art_mic);
    ui.status=copyline(root,110,197,INK);
    if (!ui.mic || !ui.status) return;
    for (int i=0;i<7;i++) {
        ui.wave[i]=block(root,0,0,4,6,3,MINT);
        if (!ui.wave[i]) return;
    }
    for (int i=0;i<3;i++) {
        ui.hints[i]=block(root,227+12*i,60,7,7,5,LILAC);
        if (!ui.hints[i]) return;
    }
    ui.init=true;
    ui.first=true;
    box_scene_update(BOX_OFFLINE,false,false);
}

static const lv_image_dsc_t *expression(box_scene_mode_t mode, bool blink)
{
    if (mode==BOX_THINK) return blink?&art_think_eyes:&art_think;
    if (mode==BOX_LISTEN) return blink?&art_listen_eyes:&art_listen;
    if (mode==BOX_OFFLINE) return blink?&art_wait_eyes:&art_wait;
    return blink?&art_idle_eyes:&art_idle;
}

void box_scene_update(box_scene_mode_t mode, bool wifi, bool service)
{
    if (!ui.init) return;
    uint32_t now=lv_tick_get();
    const bool speech=mode==BOX_SPEAK;
    const bool search=mode==BOX_SEARCH;
    const bool listening=mode==BOX_LISTEN;
    const bool offline=mode==BOX_OFFLINE;
    const bool thinking=mode==BOX_THINK;
    const bool large=!speech && !search;
    const bool changed=ui.first || mode!=ui.mode || wifi!=ui.connected || service!=ui.ready;
    if (changed) {
        ui.mode=mode; ui.connected=wifi; ui.ready=service;
        ui.first=false; ui.entered=now; ui.blinking=false;
        show(ui.mark,!speech);
        show(ui.ridge,large);
        show(ui.moon,mode==BOX_IDLE);
        show(ui.arcs[0],listening);
        show(ui.arcs[1],listening);
        if (ui.lights[0]) show(ui.lights[0],!listening);
        if (ui.lights[1]) show(ui.lights[1],!listening);
        lv_label_set_text_static(ui.online,wifi&&service?"在线":"离线");
        lv_obj_set_pos(ui.online,233,speech?20:10);
        lv_label_set_text_static(ui.name,"喵喵同学");
        lv_obj_set_pos(ui.name,speech?76:45,speech?20:10);
        lv_image_set_src(ui.wifi,wifi?&art_wifi:&art_down);
        lv_obj_set_style_bg_color(ui.link,lv_color_hex(wifi&&service ? MINT : PEACH),0);
        lv_obj_set_y(ui.wifi,speech?21:12);
        lv_obj_set_y(ui.link,speech?28:18);
        show(ui.sky,!speech);
        if (ui.shadow) {
            lv_obj_set_pos(ui.shadow,search?115:86,search?84:131);
            lv_obj_set_width(ui.shadow,search?94:157);
        }
        lv_image_set_src(ui.cat,speech?&art_mini:search?&art_small:&art_body);
        lv_obj_set_pos(ui.cat,speech?14:search?105:68,speech?8:search?43:38);
        lv_image_set_src(ui.face,expression(mode,false));
        show(ui.face,large);
        show(ui.cap,speech);
        show(ui.mic,mode==BOX_IDLE);
        show(ui.subtitle,large);
        show(ui.status,large);
        const char *text=offline?(wifi?"正在连接语音服务":"正在连接网络"):
            thinking?"正在思考":listening?"我在听":"喊我「喵喵同学」";
        uint32_t accent=offline?PEACH:thinking?LILAC:listening?MINT:INK;
        lv_label_set_text_static(ui.status,text);
        int x=offline?(wifi?96:112):thinking?128:listening?158:110;
        lv_obj_set_pos(ui.status,x,197);
        lv_obj_set_style_text_color(ui.status,lv_color_hex(accent),0);
        lv_obj_set_style_bg_color(ui.subtitle,lv_color_hex(
            offline?0x432F38:thinking?0x302F51:listening?0x193D45:0x293851),0);
        lv_obj_set_style_border_color(ui.subtitle,lv_color_hex(
            offline?0x674448:thinking?0x534D78:listening?0x276063:0x41536B),0);
        for (unsigned i=0;i<7;i++) show(ui.wave[i],listening||speech);
        for (unsigned i=0;i<3;i++) show(ui.hints[i],thinking);
    }

    const uint32_t elapsed=now-ui.entered;
    const uint32_t step=elapsed/110U;
    if (!changed && step==ui.last_step) return;
    ui.last_step=step;
    if (large) {
        bool blink=step%37U==27U;
        if (blink!=ui.blinking) {
            lv_image_set_src(ui.face,expression(mode,blink));
            ui.blinking=blink;
        }
    }
    if (!speech) {
        for (unsigned i=0;i<2;i++) {
            if (!ui.lights[i]) continue;
            uint32_t t=(step+i*13U)%28U;
            if (changed || t==0 || t==14)
                lv_obj_set_style_opa(ui.lights[i],t<14?LV_OPA_COVER:LV_OPA_60,0);
        }
    }
    if (speech || listening) {
        /* Decorative speaking/listening cadence; no fake microphone data. */
        const uint8_t wave[]={5,9,14,20,15,10,6,10,16,12,8};
        for (int i=0;i<7;i++) {
            int h=wave[(step+i*2)%11];
            if (i==0 || i==6) h=h/2+2;
            lv_obj_set_height(ui.wave[i],h);
            lv_obj_set_pos(ui.wave[i],(speech?157:104)+i*7,(speech?32:209)-h/2);
        }
    }
    if (thinking) {
        for (int i=0;i<3;i++) {
            uint32_t t=(step+9U-(unsigned)i*2U)%9U;
            lv_obj_set_y(ui.hints[i],t<4?56-(int)(t==1||t==2)*3:60);
        }
    }
}
