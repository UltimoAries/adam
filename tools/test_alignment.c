// Host test. Compile with firmware/main/alignment.c and -I firmware/main.
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include "alignment.h"
#include "graphics.h"

static uint16_t frame[SCREEN_W * SCREEN_H], stripe[12 * SCREEN_W];

int main(void)
{
    for (int i = 0; i < SCREEN_W * SCREEN_H; ++i) frame[i] = (uint16_t)(1 + i % 65535);
    assert(alignment_degrees() == 0);
    for (int angle = -15; angle <= 15; ++angle) {
        assert(alignment_set(angle));
        assert(!alignment_set(-16) && !alignment_set(16) && alignment_degrees() == angle);
        double rad = angle * (3.141592653589793 / 180);
        double c = cos(rad), s = sin(rad);
        for (int y = 0; y < SCREEN_H; y += 12) {
            alignment_rows(stripe, frame, y, 12);
            for (int n = 0; n < 12 * SCREEN_W; ++n) {
                int x = n % SCREEN_W, row = y + n / SCREEN_W;
                int sx = x, sy = row;
                double dx = x - 179.5, dy = row - 179.5;
                bool mapped = alignment_touch(&sx, &sy);
                if (dx*dx + dy*dy < 180*180) assert(mapped);
                if (!mapped) {
                    assert(stripe[n] == 0);
                    continue;
                }
                assert(sx >= 0 && sx < SCREEN_W && sy >= 0 && sy < SCREEN_H);
                assert(fabs(sx - (179.5 + dx*c + dy*s)) < 0.504);
                assert(fabs(sy - (179.5 - dx*s + dy*c)) < 0.504);
                assert(stripe[n] == frame[sy * SCREEN_W + sx]);
                if (!angle) assert(x == sx && row == sy);
            }
        }
    }
    puts("Display and touch agree across all 31 angles and 360 x 360 pixels.");
    return 0;
}
