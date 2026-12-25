#pragma once
#include <stdbool.h>
#include <stdint.h>

// 1.85C only. Positive angles move the top of the picture to the right.
enum { ALIGNMENT_LIMIT = 15 };
bool alignment_set(int degrees);
int alignment_degrees(void);
bool alignment_touch(int *x, int *y);
void alignment_rows(uint16_t *output, const uint16_t *frame, int y, int rows);
