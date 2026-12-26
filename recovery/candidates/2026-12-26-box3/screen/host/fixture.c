#include "mock.h"
#define API __declspec(dllexport)
static uint64_t arena[20000];
static int allocations,heap_frees;
void *malloc(size_t n){allocations++;return !nomem && n<=sizeof(arena)?arena:NULL;}
void free(void *p){heap_frees++;}
int memcmp(const void *p,const void*q,size_t n){const uint8_t*a=p,*b=q;while(n--){if(*a!=*b)return *a-*b;a++;b++;}return 0;}
void *memset(void *p,int x,size_t n){volatile unsigned char *a=p;while(n--)*a++=x;return p;}
void *memcpy(void *p,const void *b,size_t n){volatile unsigned char *a=p;const unsigned char *s=b;while(n--)*a++=*s++;return p;}
void *memmove(void *p,const void *b,size_t n){volatile unsigned char *a=p;const unsigned char *s=b;if(a>s){while(n){n--;a[n]=s[n];}}else memcpy(p,b,n);return p;}
size_t strlen(const char*s){size_t n=0;while(*s++)n++;return n;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return *a-*b;}
uint32_t wake_engine_generation(void){return gen;}
#include "caption_ui.c"
static unsigned dynamic_sets,static_sets,same_sets;
void lv_label_set_text_static(lv_obj_t*p,const char*t){
    if(!locked || strlen(t)>=sizeof(p->s)){bad++;return;}
    if(p==label){static_sets++;if(p->ref==t)same_sets++;}
    p->ref=t;memcpy(p->s,t,strlen(t)+1);
    if(race){race=0;caption_ui_cancel(gen);}
}
API int updates(int k){return k==0?dynamic_sets:k==1?static_sets:k==2?same_sets:k==3?label->pad:0;}
void lv_label_set_text(lv_obj_t*p,const char*t){
    if(p==label)dynamic_sets++;
    p->ref=NULL;
    if(!locked || strlen(t)>=sizeof(p->s)){bad++;return;}
    memcpy(p->s,t,strlen(t)+1);
    if(race){race=0;caption_ui_cancel(gen);}
}
static unsigned preempt_g,preempt_r;
static TickType_t xTaskGetTickCount(void){
    unsigned t=now;
#ifdef UPDATED
    if(preempt_g){
        unsigned g=preempt_g;preempt_g=0;
        now++;caption_ui_end(g,preempt_r,true);
    }
#endif
    return t;
}
API void next_tick(unsigned g,unsigned r){preempt_g=g;preempt_r=r;}
API void fallback(void){
#ifdef UPDATED
    locked=1;caption_ui_fallback();locked=0;
#endif
}
API void setup(int no){nomem=no;locked=1;caption_ui_init();locked=0;}
API void owner(unsigned n){gen=n;}
API void start(unsigned g){caption_ui_begin(g);}
API int submit(char*s,unsigned g){return caption_ui_submit(s,g);}
API void finish(unsigned g){caption_ui_finish(g);}
API void cancel(unsigned g){caption_ui_cancel(g);}
API void paint(unsigned t,int ok,int cross){
    now=t;lock_ok=ok;race=cross;
#ifndef UPDATED
    if(ok)caption_ui_apply_layout(NULL,320,240);
#endif
    caption_ui_test_step();
}
API const char *value(void){return label->s;}
API int metric(int k){return k==0?bad:k==1?allocations:k==2?label->y:k==3?label->w:k==4?runner->hide:k==5?ticks:k==6?label->hide:heap_frees;}
#ifdef UPDATED
#include "scene_mock.c"
#endif

