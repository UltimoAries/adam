#pragma once
#include "sdkconfig.h"
#ifndef CONFIG_ADAM_BOARD_146
#define CONFIG_ADAM_BOARD_146 0
#endif

// Keep the established 360x360 UI coordinate system on both boards.
#if CONFIG_ADAM_BOARD_146
#define ADAM_BOARD_NAME "Waveshare 1.46 SPD2010"
#define ADAM_BOARD_ID "146"
#define ADAM_PANEL_SIZE 412
#else
#define ADAM_BOARD_NAME "Waveshare 1.85C V2"
#define ADAM_BOARD_ID "185"
#define ADAM_PANEL_SIZE 360
#endif

#define ADAM_RELEASE 37
#define ADAM_STRINGIFY_(v) #v
#define ADAM_STRINGIFY(v) ADAM_STRINGIFY_(v)
#define ADAM_FIRMWARE_ID "v" ADAM_STRINGIFY(ADAM_RELEASE) "-" ADAM_BOARD_ID
