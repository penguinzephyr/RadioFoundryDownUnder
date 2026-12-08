// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
import { test } from "node:test";
import assert from "node:assert/strict";
import { encodeAliasBank, decodeAliasBank, activeAliasBank, writeAliasBank, PAGER_BANK_SIZE } from "../static/js/codeplug/pageraliases.js";

test("invalid aliases and overflow rejected", () => {
	assert.throws(() => encodeAliasBank([[1, "A", "B"], [1, "", "C"]], 1));
	assert.throws(() => encodeAliasBank([[2097152, "A", "B"]], 1));
	assert.throws(() => encodeAliasBank([[1, "A".repeat(31), ""]], 1));
	assert.throws(() => encodeAliasBank(Array.from({length: 2001}, (_, i) => [i, "A", ""]), 1));
	assert.equal(decodeAliasBank(Uint8Array.of(1, 1, 0)), null);
});

test("2000 fixed records, CRC and interrupted upload recovery", async () => {
	const rows = Array.from({length: 2000}, (_, i) => [i, "A".repeat(15), "B".repeat(15)]);
	const image = encodeAliasBank(rows, 1);
	assert.deepEqual(decodeAliasBank(image), {generation: 1, rows});
	const corrupt = image.slice(); corrupt[20] ^= 1;
	assert.equal(decodeAliasBank(corrupt), null);
	const pending = encodeAliasBank([], 2); pending[2] = 87;
	assert.equal(activeAliasBank([image, pending]).generation, 1);
	const data = new Uint8Array(PAGER_BANK_SIZE * 2).fill(255);
	const fl = { read: async (a) => data.slice(a, a + 4096), write: async (a, b) => data.set(b, a),
		begin: async () => {}, commit: async () => {}, abort: async () => {} };
	await writeAliasBank(fl, 0, rows);
	assert.equal(activeAliasBank([data.slice(0, PAGER_BANK_SIZE), data.slice(PAGER_BANK_SIZE)]).rows.length, 2000);
	await writeAliasBank(fl, 0, []);
	assert.equal(activeAliasBank([data.slice(0, PAGER_BANK_SIZE), data.slice(PAGER_BANK_SIZE)]).rows.length, 0);
});
