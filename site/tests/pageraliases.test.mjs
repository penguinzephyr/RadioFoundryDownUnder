// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors

import assert from "node:assert/strict";
import { test } from "node:test";
import { activeAliasBank, encodeAliasBank, decodeAliasBank, PAGER_BANK_SIZE, readAliasBanks, readAliasList, UnreadableAliasBanks, writeAliasBank } from "../static/js/codeplug/pageraliases.js";

test("pager aliases can be read, edited, and written back without replacing the previous bank", async () => {
	const flash = new Uint8Array(2 * PAGER_BANK_SIZE).fill(255);
	flash.set(encodeAliasBank([[123, "Demo", "Before"]], 8));
	const transport = {
		read: async (addr) => flash.slice(addr, addr + 4096),
		begin: async () => {},
		write: async (addr, data) => flash.set(data, addr),
		commit: async () => {},
		abort: async () => assert.fail("write aborted"),
	};
	const load = async () => activeAliasBank(await readAliasBanks(transport, 0));
	const initial = await load();
	assert.deepEqual(initial.rows, [[123, "Demo", "Before"]]);
	const edited = [[initial.rows[0][0], "Demo", "After"], ["0000456", "", "Added"]];
	await writeAliasBank(transport, 0, edited);
	assert.deepEqual(await load(), { index: 1, generation: 9, rows: [[123, "Demo", "After"], [456, "", "Added"]] });
	assert.deepEqual(flash.slice(0, PAGER_BANK_SIZE), encodeAliasBank(initial.rows, 8));
});

test("pager alias validation rejects duplicate decimal RICs with different padding", () => {
	assert.throws(() => encodeAliasBank([[123, "", "First"], ["0000123", "", "Second"]], 1), /duplicate RIC/);
});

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

test("reading distinguishes blank banks, a valid empty list, and unreadable banks", async () => {
	const flash = new Uint8Array(PAGER_BANK_SIZE * 2).fill(255);
	const radio = { read: async (address) => flash.slice(address, address + 4096) };
	assert.deepEqual(await readAliasList(radio, 0), []);
	flash.set(encodeAliasBank([[123, "Test", "Alias"]], 1));
	flash[20] ^= 1;
	await assert.rejects(readAliasList(radio, 0), UnreadableAliasBanks);
	flash.set(encodeAliasBank([], 2), PAGER_BANK_SIZE);
	assert.deepEqual(await readAliasList(radio, 0), []);
});
