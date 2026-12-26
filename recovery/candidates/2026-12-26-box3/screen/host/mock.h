#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
void *memset(void *,int,size_t);
void *memcpy(void *,const void *,size_t);
void *memmove(void *,const void *,size_t);
size_t strlen(const char *);
int strcmp(const char *,const char *);
void *malloc(size_t);
void free(void *);
#define MALLOC_CAP_SPIRAM 0
#define MALLOC_CAP_8BIT 0
#define heap_caps_malloc(n,flags) malloc(n)
#define heap_caps_calloc(n,m,flags) malloc((n)*(m))
typedef unsigned TickType_t,portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
#define pdMS_TO_TICKS(ms) (ms)
static unsigned now,gen=1,lock_ok=1,locked,bad,ticks,usedobj,race,nomem;
#define portENTER_CRITICAL(p) ((void)(p))
#define portEXIT_CRITICAL(p) ((void)(p))
#define ESP_LOGI(...) ((void)0)
#define ESP_LOGW(...) ((void)0)
#define vTaskDelay(n) ((void)(n))
static TickType_t xTaskGetTickCount(void);
static int bsp_display_lock(int n){locked=lock_ok;return locked;}
static void bsp_display_unlock(void){locked=0;}
typedef struct {char s[1200];int x,y,w,h,hide,pad;const char *ref;} lv_obj_t;
static lv_obj_t objs[5];
#define lv_screen_active() (&objs[0])
#define lv_obj_get_child_count(p) usedobj
#define lv_obj_get_child(p,i) (&objs[i])
typedef int lv_layer_t,lv_event_t,lv_font_t;
typedef struct {int x1,y1,x2,y2;} lv_area_t;
typedef struct {int adv_w,box_h,box_w,ofs_x,is_placeholder;} lv_font_glyph_dsc_t;
typedef struct {struct {int magic,cf,w,h,stride;}header;int data_size;const uint8_t *data;}lv_image_dsc_t;
typedef struct {int recolor,recolor_opa;const lv_image_dsc_t *src;} lv_draw_image_dsc_t;
typedef struct {int bg_color,bg_opa;} lv_draw_rect_dsc_t;
#define LV_FONT_DECLARE(x) static const lv_font_t x=0
#define LV_COLOR_FORMAT_A8 1
#define LV_IMAGE_HEADER_MAGIC 1
#define LV_OPA_COVER 1
#define LV_OBJ_FLAG_HIDDEN 1
#define lv_color_hex(x) (x)
#define lv_label_create(p) (&objs[usedobj++])
#define lv_obj_create(p) (&objs[usedobj++])
#define lv_obj_clear_flag(p,a) ((p)->hide=0)
#define lv_obj_add_flag(p,a) ((p)->hide=1)
#define lv_obj_set_size(p,a,b) ((p)->w=(a),(p)->h=(b))
#define lv_obj_set_pos(p,a,b) ((p)->x=(a),(p)->y=(b))
#define lv_obj_set_y(p,b) ((p)->y=(b))
#define lv_label_get_text(p) ((p)->ref?(p)->ref:(p)->s)
void lv_label_set_text(lv_obj_t *,const char *);
void lv_label_set_text_static(lv_obj_t *,const char *);
#define lv_tick_get() now
#define lv_tick_elaps(t) (now-(t))
#define lv_event_get_layer(...) NULL
#define lv_obj_get_coords(a,b) memset(b,0,sizeof(*(b)))
#define lv_draw_image_dsc_init(...) ((void)0)
#define lv_draw_rect_dsc_init(...) ((void)0)
#define lv_draw_image(...) ((void)0)
#define lv_draw_rect(...) ((void)0)
#define lv_obj_set_style_text_font(...) ((void)0)
#define lv_obj_set_style_text_color(...) ((void)0)
#define lv_obj_get_style_text_color(...) 1
#define lv_obj_set_style_text_line_space(...) ((void)0)
#define lv_obj_set_style_text_letter_space(...) ((void)0)
#define lv_obj_set_style_text_align(...) ((void)0)
#define lv_obj_set_style_pad_all(...) ((void)0)
#define lv_obj_set_style_border_width(...) ((void)0)
#define lv_label_set_long_mode(...) ((void)0)
#define lv_obj_remove_style_all(...) ((void)0)
#define lv_obj_add_event_cb(...) ((void)0)
#define lv_obj_align(...) ((void)0)
#define lv_obj_invalidate(...) ((void)0)
static bool lv_font_get_glyph_dsc(const lv_font_t*f,lv_font_glyph_dsc_t*d,uint32_t cp,int next){
    *d=(lv_font_glyph_dsc_t){.adv_w=cp>=128?16:8,.box_h=16};return cp<65536;
}


#define lv_obj_set_style_pad_top(p,n,a) ((p)->pad=(n))
