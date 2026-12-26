#pragma once
#include "lvgl.h"
#define xTaskGetTickCount() lv_tick_get()
#define vTaskDelay(ms) lv_tick_inc(ms)
