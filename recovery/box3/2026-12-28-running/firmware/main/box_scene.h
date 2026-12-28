#pragma once
#include <stdbool.h>
typedef enum {
    BOX_IDLE, BOX_LISTEN, BOX_THINK, BOX_SEARCH, BOX_SPEAK, BOX_OFFLINE
} box_scene_mode_t;

/* Call both functions only with the display lock. No audio or network work. */
void box_scene_init(void);
void box_scene_update(box_scene_mode_t mode, bool wifi, bool service);

void box_scene_words(bool visible);
