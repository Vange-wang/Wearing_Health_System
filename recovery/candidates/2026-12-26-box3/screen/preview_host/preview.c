#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include "lvgl.h"
#include "src/libs/lodepng/lodepng.h"
#include "../main/box_scene.h"
#include "../main/caption_ui.h"
void enter_mode(box_scene_mode_t mode);
void verify_mode(box_scene_mode_t mode);
void caption_ui_test_step(void);
enum { W=320,H=240 };
static uint32_t drawbuf[W*H/2];
static uint16_t framebuffer[W*H], previous[W*H];
static uint8_t rgb[W*H*3], overview[3*W*2*H*3];
static unsigned flushes;
static void present(lv_display_t *display,const lv_area_t *rect,uint8_t *map)
{
    if(rect->x1<0||rect->y1<0||rect->x2>=W||rect->y2>=H) abort();
    size_t stride=(rect->x2-rect->x1+1)*2;
    for(int y=rect->y1;y<=rect->y2;y++,map+=stride)
        memcpy(&framebuffer[y*W+rect->x1],map,stride);
    ++flushes;
    lv_display_flush_ready(display);
}

static void save_png(const char *name,const uint8_t *buf,int w,int h)
{
    unsigned char *encoded=NULL;
    size_t length=0;
    unsigned err=lodepng_encode24(&encoded,&length,buf,w,h);
    if(err || !encoded) { fprintf(stderr,"PNG encoder error %u\n",err); exit(1); }
    FILE *file=fopen(name,"wb");
    if(!file || fwrite(encoded,1,length,file)!=length || fclose(file)!=0) { perror(name); exit(1); }
    lv_free(encoded);
}

static void snapshot(const char *name,unsigned n)
{
    for(unsigned i=0;i<W*H;i++){
        unsigned pixel=framebuffer[i];
        unsigned r=(pixel>>11)&31,g=(pixel>>5)&63,b=pixel&31;
        rgb[3*i]=(r<<3)|(r>>2);
        rgb[3*i+1]=(g<<2)|(g>>4);
        rgb[3*i+2]=(b<<3)|(b>>2);
    }
    save_png(name,rgb,W,H);
    for(unsigned y=0;y<H;y++)
        memcpy(&overview[(3*W*(y+n/3*H)+W*(n%3))*3],&rgb[y*W*3],W*3);
}

int main(int argc,char **argv)
{
    unsigned steps=argc>1?(unsigned)atoi(argv[1]):19;
    static const char *names[]={"idle.png","listen.png","think.png","search.png","speak.png","offline.png"};
    static const box_scene_mode_t modes[]={BOX_IDLE,BOX_LISTEN,BOX_THINK,BOX_SEARCH,BOX_SPEAK,BOX_OFFLINE};
    lv_init();
    lv_display_t *display=lv_display_create(W,H);
    lv_display_set_color_format(display,LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(display,drawbuf,NULL,sizeof(drawbuf),LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(display,present);
    caption_ui_init();
    for(unsigned i=0;i<6;i++){
        const box_scene_mode_t mode=modes[i];
        unsigned changes=0, initial=flushes;
        enter_mode(mode);
        for(unsigned j=0;j<steps;j++){
            lv_tick_inc(50);
            caption_ui_test_step();
            lv_timer_handler();
            lv_refr_now(display);
            if(j && memcmp(previous,framebuffer,sizeof(framebuffer))) ++changes;
            memcpy(previous,framebuffer,sizeof(framebuffer));
        }
        printf("%-12s %u updates, %u flushes, %u pixel changes\n",names[i],steps,flushes-initial,changes);
        if(initial==flushes || (mode==BOX_SEARCH && steps>=4 && changes==0)) return 2;
        verify_mode(mode);
        snapshot(names[i],i);
    }
    save_png("overview.png",overview,3*W,2*H);
    extern void demo_step(unsigned f);
    FILE *movie=fopen("screen.rgb565","wb");
    if (!movie) return 3;
    for (unsigned f=0;f<370;f++) {
        lv_tick_inc(50);demo_step(f);caption_ui_test_step();
        lv_timer_handler();lv_refr_now(display);
        if(fwrite(framebuffer, sizeof(uint16_t), W*H, movie)!=W*H)return 4;
        if(f==95 || f==223 || f==312)
            snapshot(f==95?"name.png":f==223?"mid.png":"long.png",0);
    }
    fclose(movie);
    lv_deinit();
    return 0;
}
