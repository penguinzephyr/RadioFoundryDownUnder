// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
#ifndef VOICE_STREAM_H
#define VOICE_STREAM_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "config.h"

#define VOICE_STREAM_RECORD 19u
#define VOICE_STREAM_DEPTH 64u
#define VOICE_STREAM_IMBE 1u
#define VOICE_STREAM_AMBE_FEC 2u

#if CONFIG_VOICE_STREAM
// One provider task produces clear, selected-call frames; the debug task consumes.
void voice_stream_begin(void);
void voice_stream_frame(uint8_t format, const uint8_t *frame, uint8_t errors);
void voice_stream_enable(bool enabled);
size_t voice_stream_read(uint8_t *out, size_t cap);
#else
static inline void voice_stream_begin(void) {}
static inline void voice_stream_frame(uint8_t f, const uint8_t *v, uint8_t e) { (void)f; (void)v; (void)e; }
#endif
#endif
