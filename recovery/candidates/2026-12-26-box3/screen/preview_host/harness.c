/* Compile the entire untouched caption UI, including its drawing, pagination,
 * release gate, search transition, and scene update. The shims replace only the
 * RTOS and ESP platform boundary. This is a single-owner, in-process test. */
#define CAPTION_UI_HOST_TEST 1
#include "../main/caption_ui.c"
#include <assert.h>
static caption_signal_t signal_in;
static const char spoken[]=
    "今晚的月亮很亮，\n如果你想出去散步，\n可以沿着河边慢慢走。\n"
    "走累了就在长椅上坐一会儿，\n听一听风吹树叶的声音。";

caption_signal_t caption_voice_signal(void) {return signal_in;}

void enter_mode(box_scene_mode_t mode)
{
    signal_in=(caption_signal_t){.wifi=mode!=BOX_OFFLINE,.service=mode!=BOX_OFFLINE,
                                .listening=mode==BOX_LISTEN,.thinking=mode==BOX_THINK};
    if(mode==BOX_SEARCH) {
        caption_ui_prepare(1,1);
        caption_ui_search(1,1,true,0);
        caption_ui_played(1,1,1); /* search acknowledgement */
        caption_ui_search(1,1,false,3);
        assert(caption_ui_enqueue(1,1,3,spoken,strlen(spoken)));
    }
    else if(mode==BOX_SPEAK) caption_ui_played(1,1,3);
    else caption_ui_input();
}

void verify_mode(box_scene_mode_t mode)
{
    assert(label && runner);
    assert(lv_obj_has_flag(label,LV_OBJ_FLAG_HIDDEN)==(mode!=BOX_SPEAK));
    assert(lv_obj_has_flag(runner,LV_OBJ_FLAG_HIDDEN)==(mode!=BOX_SEARCH));
    if(mode==BOX_SPEAK) {
        assert(visible_rows==5 && strcmp(lv_label_get_text(label),spoken)==0);
        assert(lv_obj_get_x(label)==24 && lv_obj_get_y(label)==82);
        assert(lv_obj_get_width(label)==272 && lv_obj_get_height(label)==128);
        assert(lv_obj_get_style_text_line_space(label,0)==6);
    }
    if(mode==BOX_SEARCH) {
        assert(lv_obj_get_x(runner)==64 && lv_obj_get_y(runner)==131);
        assert(lv_obj_get_width(runner)==192 && lv_obj_get_height(runner)==90);
        assert(strcmp(lv_label_get_text(lv_obj_get_child(runner,0)),"正在搜索...")==0);
    }
}

/* Deterministic synthetic speaker timing, no audio or device access. */
void demo_step(unsigned f)
{
    if(f==0) {
        caption_ui_input();
        signal_in=(caption_signal_t){.wifi=true,.service=true};
    }
    if(f==32) signal_in.listening=true;
    if(f==62) {signal_in.listening=false;signal_in.thinking=true;}
    if(f==90) {
        caption_ui_prepare(2,1);
        caption_ui_played(2,1,1);
        assert(caption_ui_enqueue(2,1,1,"我叫喵喵同学。",strlen("我叫喵喵同学。")));
        signal_in.thinking=false;
    }
    if(f==111) caption_ui_end(2,1,true);
    if(f==128) {caption_ui_input();signal_in.listening=true;}
    if(f==156) {signal_in.listening=false;signal_in.thinking=true;}
    if(f==178) {
        caption_ui_prepare(3,1);
        const char *parts[]={"阳光里有很多种颜色。","蓝光更容易被空气里的分子散射，","所以我们从各个方向看天空，","都会看到蓝色。"};
        for(unsigned i=0;i<4;i++) assert(caption_ui_enqueue(3,1,10*i+1,parts[i],strlen(parts[i])));
        caption_ui_played(3,1,1);signal_in.thinking=false;
    }
    if(f==209) caption_ui_played(3,1,11);
    if(f==256) caption_ui_played(3,1,21);
    if(f==299) caption_ui_played(3,1,31);
    if(f==318) caption_ui_end(3,1,true);
}
