// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors

#include "config.h"
#if CONFIG_SYSTEM_STATS
#include "app/system_stats.h"
#include "ui/ui_svc.h"
#include "FreeRTOS.h"
#include "task.h"

static volatile uint8_t cpu_busy = UI_SYSTEM_CPU_PENDING;
static unsigned ticks, busy_ticks;
static size_t heap_used;

void system_stats_tick(void)
{
	if (xTaskGetCurrentTaskHandle() != xTaskGetIdleTaskHandle())
		busy_ticks++;
	if (++ticks == configTICK_RATE_HZ) {
		cpu_busy = (uint8_t)((100u * busy_ticks + ticks / 2u) / ticks);
		ticks = busy_ticks = 0;
	}
}

void system_stats_alloc(size_t bytes) { heap_used += bytes; }
void system_stats_free(size_t bytes) { heap_used -= bytes; }

void ui_svc_system_stats(ui_system_stats_t *out)
{
	out->cpu_busy = cpu_busy;
	// Both heap implementations update their byte counts under the scheduler lock.
	vTaskSuspendAll();
	out->heap_used = (uint32_t)heap_used;
	out->heap_total = out->heap_used + (uint32_t)xPortGetFreeHeapSize();
	out->heap_min_free = (uint32_t)xPortGetMinimumEverFreeHeapSize();
	(void)xTaskResumeAll();

	out->channels_total = 0;
	out->channels_used = 0;
	if (codeplug_source() == CODEPLUG_OPENFW) {
		out->channels_total = CODEPLUG_CHANNELS_MAX;
		uint16_t last = codeplug_channel_count();
		for (uint16_t n = 1; n <= last; n++)
			out->channels_used += codeplug_channel_used(n);
	}
}
#endif
