#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
void caption_ui_init(void);
/* LVGL owner only, no new widgets if the caption task could not start. */
void caption_ui_fallback(void);
void caption_ui_task(void *unused);
typedef struct {bool wifi,service,listening,thinking,passive;} caption_signal_t;
caption_signal_t caption_voice_signal(void);

/* One ordered RX producer. No UI or scheduling on the codec path. */
void caption_ui_prepare(uint32_t generation,uint32_t revision);
void caption_ui_search(uint32_t generation,uint32_t revision,bool active,uint32_t frame);
bool caption_ui_enqueue(uint32_t generation,uint32_t revision,uint32_t frame,
                        const char *text,size_t length);
void caption_ui_played(uint32_t generation,uint32_t revision,uint32_t frame);
void caption_ui_end(uint32_t generation,uint32_t revision,bool normal);
void caption_ui_input(void);
void caption_ui_ack(uint32_t generation,const char *text);
void caption_ui_cancel(uint32_t generation);
/* Legacy single-stream API. submit consumes the caller's allocation. */
void caption_ui_begin(uint32_t generation);
void caption_ui_finish(uint32_t generation);
bool caption_ui_submit(char *text,uint32_t generation);

void caption_ui_link(uint32_t g,uint32_t r,unsigned op,uint32_t token);
void caption_ui_action(uint32_t g,uint32_t r,unsigned action);
