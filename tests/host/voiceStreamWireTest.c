// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
// Synthetic parameter bits, not a voice recording, for host/browser wire compatibility.
#include <stdio.h>
#include <stdint.h>
#include "dmr/ambe/ambeFec.h"
int main(void)
{
	uint32_t seed = 12345;
	for (unsigned n = 0; n < 50; n++) {
		uint8_t bits[49], frame[9], payload[7] = {0};
		for (unsigned i = 0; i < 49; i++) {
			seed = 1664525u * seed + 1013904223u;
			bits[i] = (uint8_t)(seed >> 31);
			payload[i / 8] |= bits[i] << (7 - i % 8);
		}
		ambeFecEncode(bits, frame);
		for (unsigned i = 0; i < 9; i++) printf("%02x", frame[i]);
		putchar(' ');
		for (unsigned i = 0; i < 7; i++) printf("%02x", payload[i]);
		putchar('\n');
	}
	return 0;
}
