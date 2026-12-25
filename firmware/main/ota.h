#pragma once
#include <stdbool.h>
#include <stdint.h>

void ota_init(void);
void ota_tick(int64_t now, bool peripherals_ready);
void ota_status(void);
bool ota_open(void);
void ota_cancel(void);
bool ota_visible(void);
bool ota_waiting(void);
const char *ota_message(void);
const char *ota_device(void);
unsigned ota_progress(void);
unsigned ota_seconds(void);
