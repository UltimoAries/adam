#include "alignment.h"
#include "graphics.h"
#include <math.h>

// Both panel pixels and physical taps map back into the same logical picture.
// Double the pixel coordinates to rotate around (179.5,179.5) exactly.
enum { HALF = 65536, ONE = 2*HALF };
static int angle, cosine = HALF, sine;

bool alignment_set(int degrees)
{
    if (degrees < -ALIGNMENT_LIMIT || degrees > ALIGNMENT_LIMIT) return false;
    float radians = degrees * (3.14159265f / 180.0f);
    cosine = (int)lroundf(cosf(radians) * HALF);
    sine = (int)lroundf(sinf(radians) * HALF);
    angle = degrees;
    return true;
}

int alignment_degrees(void) { return angle; }

static inline void source_at(int x, int y, int *sx, int *sy)
{
    int dx = 2*x - (SCREEN_W-1), dy = 2*y - (SCREEN_H-1);
    // A half-pixel bias rounds to the nearest source pixel.
    *sx = SCREEN_W*HALF + dx*cosine + dy*sine;
    *sy = SCREEN_H*HALF + dy*cosine - dx*sine;
}

static inline bool in_bounds(int sx, int sy)
{
    return (unsigned)sx < SCREEN_W*ONE && (unsigned)sy < SCREEN_H*ONE;
}

bool alignment_touch(int *x, int *y)
{
    int sx, sy;
    source_at(*x, *y, &sx, &sy);
    if (!in_bounds(sx, sy)) return false;
    *x = sx / ONE;
    *y = sy / ONE;
    return true;
}

void alignment_rows(uint16_t *output, const uint16_t *frame, int y, int rows)
{
    // Step in fixed point to avoid trigonometry and a second framebuffer.
    for (int row = y; row < y+rows; ++row) {
        int sx, sy;
        source_at(0, row, &sx, &sy);
        for (int x = 0; x < SCREEN_W; ++x) {
            *output++ = in_bounds(sx, sy) ? frame[(sy >> 17)*SCREEN_W + (sx >> 17)] : 0;
            sx += 2*cosine;
            sy -= 2*sine;
        }
    }
}
