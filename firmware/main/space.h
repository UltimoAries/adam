#pragma once
#include <stdint.h>
#include <stdbool.h>
typedef enum { SPACE_IDLE, SPACE_LISTENING, SPACE_PLAYING } space_state_t;
void space_init(void);
void space_render(int64_t now, space_state_t activity, bool controls);
// False when the last standby frame is still current and no transfer is needed.
bool space_render_standby(int64_t now, bool show_clock, bool first);

// Diagnostic sky time preview only; expires after 60 seconds. -1 restores live time.
void space_preview(int minute, int64_t now);
// Preview background weather only; -1 restores live weather. Expires in 60 seconds.
void space_weather_preview(int code, int64_t now);
// Diagnostic countdown timer preview; seconds < 0 clears preview timers.
void space_timer_preview(int seconds, const char *label, int64_t now);
bool space_timer_ringing(int64_t now);
bool space_timer_touch(int x, int y, int64_t now);
