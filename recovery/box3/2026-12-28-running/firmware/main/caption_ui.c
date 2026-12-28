#include "caption_ui.h"
#include "caption_text.h"
#include "box_scene.h"
#include "panel.h"
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "bsp/esp-bsp.h"
#include "lvgl.h"
#include "esp_heap_caps.h"

LV_FONT_DECLARE(alpine_text);
LV_FONT_DECLARE(alpine_ui);
#define BODY_CAPACITY 32768U
#define MARKS 192U
#define LINE_CAPACITY 160U
#define ROWS 5U
#define WIDTH 272U
#define PUMP_BYTES 1024U
#define HOLD_MS 1600U
#define ACK_MS 650U
typedef struct {uint32_t frame; uint16_t bytes;} mark_t;
typedef struct {
    char text[BODY_CAPACITY];
    mark_t mark[MARKS];
    /* UI-only work area, separate from the receiver and the task stack. */
    char history[ROWS*LINE_CAPACITY+PUMP_BYTES+1U];
    char lines[ROWS][LINE_CAPACITY],view[ROWS*LINE_CAPACITY+1U];
    char displayed[ROWS*LINE_CAPACITY+1U]; /* Stable LVGL pointer, never the scratch view. */
} caption_storage_t;
static caption_storage_t *store;
static portMUX_TYPE mux=portMUX_INITIALIZER_UNLOCKED;
static struct {
    uint32_t generation, revision, epoch, played, last_frame, release_at, dropped;
    size_t read, used, first, count;
    bool active, search, ended, ack, acted;
    unsigned action,node_op;
    uint32_t node_token;
    TickType_t end_at;
} state;
static lv_obj_t *label,*runner;
static uint32_t view_epoch, animation_start;
static unsigned drawn_frame,visible_rows;
static size_t retained,phrase_at;
static uint32_t phrase_frame;
static void backing_draw(lv_event_t *event)
{
    unsigned rows=visible_rows<2?2:visible_rows;
    lv_area_t box;lv_obj_get_coords(label,&box);
    lv_draw_rect_dsc_t rect;lv_draw_rect_dsc_init(&rect);
    rect.bg_color=lv_color_hex(0x101E38);
    rect.bg_opa=235;rect.radius=14;
    if(rows==5)box.y1+=21;
    else box.y1+=(5-rows)*23;
    lv_draw_rect(lv_event_get_layer(event),&rect,&box);
    lv_area_t marker={box.x1+8,box.y1+12,box.x1+10,box.y2-12};
    rect.bg_color=lv_color_hex(0xffc66d);rect.radius=2;
    lv_draw_rect(lv_event_get_layer(event),&rect,&marker);
}
static bool running;
#include "search_runner_art.h"

static void draw_runner(lv_event_t *event)
{
    lv_layer_t *layer=lv_event_get_layer(event);
    lv_area_t box;
    lv_obj_get_coords(runner,&box);
    const int phase=(int)drawn_frame;
    const int t=phase-3;
    const int lift=(t>0 && t<16)?t*(16-t)*23/64:0;
    const int floor=box.y2-4;
    lv_draw_image_dsc_t sprite;
    lv_draw_image_dsc_init(&sprite);
    sprite.recolor=lv_obj_get_style_text_color(label,0);
    sprite.recolor_opa=LV_OPA_COVER;
    sprite.src=(!lift && (phase/2)%2)?&leg_b:&leg_a;
    lv_area_t pos={box.x1+36,floor-37-lift,box.x1+77,floor-1-lift};
    lv_draw_image(layer,&sprite,&pos);
    int x=box.x1+136-phase*7-5;
    if(x>=box.x1){
        sprite.src=&cactus;
        pos=(lv_area_t){x,floor-15,x+13,floor-1};
        lv_draw_image(layer,&sprite,&pos);
    }
    lv_draw_rect_dsc_t ground;
    lv_draw_rect_dsc_init(&ground);
    ground.bg_color=sprite.recolor;ground.bg_opa=LV_OPA_COVER;
    pos=(lv_area_t){box.x1,floor,box.x2,floor};
    lv_draw_rect(layer,&ground,&pos);
}
static unsigned glyph_width(uint32_t cp,void *unused)
{
    (void)unused;lv_font_glyph_dsc_t d;
    if(!lv_font_get_glyph_dsc(&alpine_text,&d,cp,0))return 0;
    if(d.is_placeholder || (d.adv_w!=8 && d.adv_w!=9 && d.adv_w!=16 && d.adv_w!=18) || d.ofs_x<0 ||
       d.box_w+d.ofs_x>d.adv_w || d.box_h>20)return 0;
    return d.adv_w;
}


void caption_ui_init(void)
{
    box_scene_init();
    store=heap_caps_calloc(1,sizeof(*store),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    label=lv_label_create(lv_scr_act());
    if(!label)return;
    lv_obj_set_style_text_font(label,&alpine_text,0);
    lv_obj_set_style_text_color(label,lv_color_hex(0xFFF9E9),0);
    lv_obj_set_style_text_line_space(label,3,0);
    lv_obj_set_style_text_letter_space(label,0,0);
    lv_obj_set_style_text_align(label,LV_TEXT_ALIGN_LEFT,0);
    lv_obj_set_style_pad_all(label,0,0);
    lv_obj_set_style_border_width(label,0,0);
    lv_label_set_long_mode(label,LV_LABEL_LONG_CLIP);
    lv_obj_set_size(label,304,128);
    lv_obj_set_style_pad_left(label,18,0);
    lv_obj_set_style_pad_right(label,10,0);
    lv_obj_add_event_cb(label,backing_draw,LV_EVENT_DRAW_MAIN_BEGIN,NULL);
    lv_obj_set_pos(label,8,108);
    lv_label_set_text_static(label,"");
    lv_obj_add_flag(label,LV_OBJ_FLAG_HIDDEN);
    runner=lv_obj_create(lv_scr_act());
    if(runner) {
        lv_obj_remove_style_all(runner);
        lv_obj_set_size(runner,280,72);
        lv_obj_set_style_bg_color(runner,lv_color_hex(0x101E38),0);
        lv_obj_set_style_bg_opa(runner,235,0);
        lv_obj_set_style_radius(runner,14,0);lv_obj_set_pos(runner,20,163);
        lv_obj_clear_flag(runner,LV_OBJ_FLAG_CLICKABLE|LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_add_flag(runner,LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_event_cb(runner,draw_runner,LV_EVENT_DRAW_MAIN,NULL);
        lv_obj_t *message=lv_label_create(runner);
        if(message) {
            lv_obj_set_style_text_font(message,&alpine_ui,0);
            lv_obj_set_style_text_color(message,lv_color_hex(0xFFF9E9),0);
            lv_label_set_text_static(message,"正在搜索...");
            lv_obj_align(message,LV_ALIGN_TOP_MID,50,36);
        }
    }
}

/* Keep the last identity as a tombstone. Old RX, search, codec or completion
 * callbacks cannot revive a cancelled revision, even after the display clears. */
static bool same(uint32_t g,uint32_t r)
{return state.active && g==state.generation && r==state.revision;}
static void invalidate(void)
{
    state.active=state.search=state.ended=state.ack=false;
    state.action=0;state.acted=false;state.node_op=0;state.node_token=0;
    state.read=state.used=state.first=state.count=0;
    state.played=state.last_frame=state.release_at=0;
    ++state.epoch;
}
static void prepare(uint32_t g,uint32_t r,bool ack)
{
    if(!g)return;
    portENTER_CRITICAL(&mux);
    if(!state.generation || (int32_t)(g-state.generation)>0 ||
       (g==state.generation && (r>state.revision || (!r && !state.revision)))) {
        invalidate();
        state.generation=g;state.revision=r;state.ack=ack;state.active=true;
    }
    portEXIT_CRITICAL(&mux);
}
void caption_ui_prepare(uint32_t g,uint32_t r){if(r)prepare(g,r,false);}
void caption_ui_begin(uint32_t g){prepare(g,0,false);}
void caption_ui_cancel(uint32_t g)
{
    portENTER_CRITICAL(&mux);
    if(g && state.active && state.generation==g)invalidate();
    portEXIT_CRITICAL(&mux);
}
void caption_ui_input(void)
{
    portENTER_CRITICAL(&mux);
    if(state.active)invalidate();
    portEXIT_CRITICAL(&mux);
}
void caption_ui_search(uint32_t g,uint32_t r,bool active,uint32_t frame)
{
    portENTER_CRITICAL(&mux);
    if(same(g,r) && !state.ended){
        /* PC emits SEARCH_FINISHED immediately AFTER the first answer
         * WAV. Network and codec may cross this boundary in either order. */
        if(active){state.action=0;state.search=true;state.release_at=0;}
        else if(state.search && !state.release_at){
            if(frame>state.played)state.release_at=frame;
            else state.search=false;
        }
    }
    portEXIT_CRITICAL(&mux);
}
static void pop_locked(void)
{
    size_t n=store->mark[state.first].bytes;
    state.first=(state.first+1U)%MARKS;
    state.read=(state.read+n)%BODY_CAPACITY;
    state.used-=n;state.count--;
}
bool caption_ui_enqueue(uint32_t g,uint32_t r,uint32_t frame,const char *text,size_t length)
{
    if(!store || !frame || !length || length>512 || !caption_text_valid(text,length))return false;
    /* On overload retain the newest text. Bound each critical section to
     * one descriptor or one packet. A full display can never abort audio. */
    for(unsigned i=0;i<=MARKS;i++){
        portENTER_CRITICAL(&mux);
        if(!same(g,r) || state.ended || frame<state.last_frame){
            portEXIT_CRITICAL(&mux);return false;
        }
        /* Only reassurance can be sent between the two search markers.
         * Body text follows FINISHED, even if its audio is still queued. */
        if(state.search && !state.release_at){portEXIT_CRITICAL(&mux);return true;}
        if(state.count==MARKS || state.used+length>BODY_CAPACITY){
            pop_locked();state.dropped++;
            portEXIT_CRITICAL(&mux);continue;
        }
        size_t end=(state.read+state.used)%BODY_CAPACITY;
        size_t first=BODY_CAPACITY-end;if(first>length)first=length;
        memcpy(store->text+end,text,first);memcpy(store->text,text+first,length-first);
        store->mark[(state.first+state.count)%MARKS]=(mark_t){frame,(uint16_t)length};
        state.used+=length;state.count++;state.last_frame=frame;
        portEXIT_CRITICAL(&mux);return true;
    }
    return false;
}
void caption_ui_action(uint32_t g,uint32_t r,unsigned action)
{
    portENTER_CRITICAL(&mux);
    if(same(g,r) && !state.ended && !state.acted && !state.action && !state.played &&
       !state.search && action>=PANEL_DEVICES && action<=PANEL_HOME)state.action=action;
    portEXIT_CRITICAL(&mux);
}
void caption_ui_played(uint32_t g,uint32_t r,uint32_t frame)
{
    portENTER_CRITICAL(&mux);
    if(same(g,r) && !state.ended && frame>state.played){
        state.played=frame;
        if(state.release_at && frame>=state.release_at){
            state.search=false;state.release_at=0;
        }
    }
    portEXIT_CRITICAL(&mux);
}
void caption_ui_link(uint32_t g,uint32_t r,unsigned op,uint32_t token)
{
    portENTER_CRITICAL(&mux);
    if(same(g,r) && !state.ended && state.played && state.action==PANEL_DEVICES &&
       !state.search && !state.node_op && op>=1 && op<=4 && token){
        state.node_op=op;state.node_token=token;
    }
    portEXIT_CRITICAL(&mux);
}
void caption_ui_end(uint32_t g,uint32_t r,bool normal)
{
    TickType_t tick=xTaskGetTickCount();
    portENTER_CRITICAL(&mux);
    if(same(g,r)){
        if(!normal || !state.played)invalidate();
        else if(!state.ended){
            state.search=false;state.ended=true;state.end_at=tick;
        }
    }
    portEXIT_CRITICAL(&mux);
}
void caption_ui_finish(uint32_t g){caption_ui_end(g,0,true);}
void caption_ui_ack(uint32_t g,const char *text)
{
    if(!text)return;
    prepare(g,0,true);
    if(caption_ui_enqueue(g,0,1,text,strlen(text)))caption_ui_played(g,0,1);
}
bool caption_ui_submit(char *text,uint32_t g)
{
    if(!text)return false;
    bool ok=caption_ui_enqueue(g,0,1,text,strlen(text));
    if(ok)caption_ui_played(g,0,1);
    free(text);return ok;
}


/* No reading clock: the codec frame is the only release gate. Reflow just
 * the visible suffix plus the new bytes, so a late word can rejoin its line. */
static void reflow(size_t length)
{
    size_t at=0,starts[ROWS]={0};
    unsigned total=0,prior=0;
    while(at<length){
        caption_line_t line;
        unsigned slot=total%ROWS;
        starts[slot]=at;
        if(!caption_text_line(store->history+at,length-at,true,WIDTH,glyph_width,NULL,
                              store->lines[slot],LINE_CAPACITY,&line) ||
           !line.ready || !line.consumed || line.consumed>length-at){
            retained=visible_rows=0;store->view[0]=0;return;
        }
        at+=line.consumed;total++;
        if(at<=phrase_at)prior=total;
    }
    /* Keep a stable two-line window for a stream. An unusually long
     * single release may use the remaining space below the face. */
    unsigned count=total-prior;
    if(count<2)count=2;
    if(count>ROWS)count=ROWS;
    visible_rows=total<count?total:count;
    unsigned first=total-visible_rows;
    size_t n=0;
    for(unsigned i=0;i<visible_rows;i++){
        const char *text=store->lines[(first+i)%ROWS];
        size_t bytes=strlen(text);
        if(i)store->view[n++]='\n';
        memcpy(store->view+n,text,bytes);n+=bytes;
    }
    store->view[n]=0;
    size_t offset=starts[first%ROWS];
    phrase_at=phrase_at>offset?phrase_at-offset:0;
    retained=length-offset;
    if(offset)memmove(store->history,store->history+offset,retained);
}
static void pump(uint32_t epoch)
{
    size_t added=0;
    for(unsigned i=0;i<32;i++){
        portENTER_CRITICAL(&mux);
        if(state.epoch!=epoch || !state.count){portEXIT_CRITICAL(&mux);break;}
        mark_t m=store->mark[state.first];
        if(m.frame>state.played || added+m.bytes>PUMP_BYTES ||
           retained+added+m.bytes>=sizeof(store->history)){
            portEXIT_CRITICAL(&mux);break;
        }
        char *dest=store->history+retained+added;
        size_t first=BODY_CAPACITY-state.read;if(first>m.bytes)first=m.bytes;
        memcpy(dest,store->text+state.read,first);
        memcpy(dest+first,store->text,m.bytes-first);
        pop_locked();
        portEXIT_CRITICAL(&mux);
        if(m.frame!=phrase_frame){phrase_at=retained+added;phrase_frame=m.frame;}
        added+=m.bytes;
    }
    if(added)reflow(retained+added);
}
static void show_search(bool show,bool restart)
{
    if(!runner)return;
    if(show && (!running || restart)){
        animation_start=lv_tick_get();drawn_frame=0;
        lv_obj_clear_flag(runner,LV_OBJ_FLAG_HIDDEN);
        lv_obj_invalidate(runner);
    }else if(!show && running)lv_obj_add_flag(runner,LV_OBJ_FLAG_HIDDEN);
    running=show;
    if(show){
        unsigned f=lv_tick_elaps(animation_start)/80U%24U;
        if(f!=drawn_frame){drawn_frame=f;lv_obj_invalidate(runner);}
    }
}
static void show_label(const char *text)
{
    if(!label)return;
    bool changed=strcmp(lv_label_get_text(label),text)!=0;
    if(!changed)return;
    if(!*text)lv_obj_add_flag(label,LV_OBJ_FLAG_HIDDEN);
    else {
        /* Keep the face above the longest card. Do not drop a line
         * when a single audio mark releases a whole paragraph. */
        bool dense=visible_rows==5;
        lv_obj_set_style_text_line_space(label,dense?1:3,0);
        int pad=dense?23:visible_rows<=1?88:8+(5-(int)visible_rows)*23;
        lv_obj_set_style_pad_top(label,pad,0);
        lv_obj_clear_flag(label,LV_OBJ_FLAG_HIDDEN);
    }
    if(!store){
        lv_label_set_text_static(label,*text?"字幕不可用":"");
        return;
    }
    /* LVGL 9 marks layout dirty even on identical pointers. Compare against
     * the old, separately owned buffer before changing any displayed byte. */
    memcpy(store->displayed,text,strlen(text)+1U);
    lv_label_set_text_static(label,store->displayed);
}
static void caption_ui_step(void)
{
    if(!label || !bsp_display_lock(1))return;
    caption_signal_t sig=caption_voice_signal();
    TickType_t tick=xTaskGetTickCount();
    portENTER_CRITICAL(&mux);
    /* Producer may publish a newer end_at after our tick snapshot.
     * Both hold intervals are below half the 32-bit tick range. */
    if(state.ended && (int32_t)(tick-state.end_at)>=(int32_t)pdMS_TO_TICKS(state.ack?ACK_MS:HOLD_MS))
        invalidate();
    uint32_t epoch=state.epoch;
    bool search=state.search,speak=!search && state.played!=0;
    portEXIT_CRITICAL(&mux);
    bool reset=view_epoch!=epoch;
    if(reset){
        retained=visible_rows=phrase_frame=phrase_at=0;view_epoch=epoch;
        if(store)store->view[0]=0;
    }
    if(speak && store)pump(epoch);
    portENTER_CRITICAL(&mux);
    if(state.epoch!=epoch){search=false;speak=false;}
    else if(state.search){search=true;speak=false;}
    portEXIT_CRITICAL(&mux);
    box_scene_mode_t mode=speak?BOX_SPEAK:search?BOX_SEARCH:
        !sig.wifi || !sig.service?BOX_OFFLINE:sig.thinking?BOX_THINK:
        sig.listening?BOX_LISTEN:BOX_IDLE;
    box_scene_words(speak && (!store || store->view[0]!=0));
    box_scene_update(mode,sig.wifi,sig.service);
    show_search(search,reset);
    if(speak && !store)visible_rows=1;
    show_label(speak?(store?store->view:"字幕不可用"):"");
    portENTER_CRITICAL(&mux);
    bool obsolete=state.epoch!=epoch;
    portEXIT_CRITICAL(&mux);
    if(obsolete){show_label("");show_search(false,false);}
    unsigned action=0,node_op=0;uint32_t node_token=0;
    portENTER_CRITICAL(&mux);
    if(!obsolete && state.epoch==epoch && speak && state.action && !state.acted){
        state.acted=true;action=state.action;
    }
    if(state.node_op && state.ended && !obsolete && state.epoch==epoch && speak){
        node_op=state.node_op;node_token=state.node_token;state.node_op=0;
    }
    portEXIT_CRITICAL(&mux);
    panel_step(action,sig.wifi,sig.service,sig.thinking||(sig.listening&&!sig.passive)||search||speak);
    if(node_op)panel_voice_link(node_op,node_token);
    bsp_display_unlock();
}
void caption_ui_fallback(void)
{
    /* This screen belongs solely to the scene and captions. Without a worker,
     * never leave its initial network status looking like live telemetry. */
    lv_obj_t *root=lv_screen_active();
    uint32_t count=lv_obj_get_child_count(root);
    for(uint32_t i=0;i<count;i++){
        lv_obj_t *o=lv_obj_get_child(root,(int32_t)i);
        if(o && o!=label)lv_obj_add_flag(o,LV_OBJ_FLAG_HIDDEN);
    }
    if(label){
        lv_obj_set_style_pad_top(label,88,0);
        lv_label_set_text_static(label,"屏幕更新不可用");
        lv_obj_clear_flag(label,LV_OBJ_FLAG_HIDDEN);
    }
}
void caption_ui_task(void *unused)
{
    (void)unused;
    for(;;){caption_ui_step();vTaskDelay(pdMS_TO_TICKS(20));}
}
#ifdef CAPTION_UI_HOST_TEST
void caption_ui_test_step(void){caption_ui_step();}
#endif

