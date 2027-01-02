// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// POCSAG alias banks (docs/spec/pocsag.md).
export const PAGER_ALIAS_HEADER = ["RIC", "Agency", "Alias"];

import { crc32 } from "../flasher/bytes.js";

export const PAGER_BANK_SIZE = 0x12000;
export const PAGER_BANK_COUNT = 2000;
const RECORD = 35, BLOCK = 4096;
function recordsFor(rows, limit) {
	if (rows.length > limit) throw new Error("Too many aliases");
	const seen = new Set(), records = [];
	for (const row of rows) {
		if (row.length !== 3) throw new Error("Invalid columns");
		const [id, agency, alias] = row.map((v) => String(v).trim());
		const ric = Number(id);
		if (!/^\d+$/.test(id) || ric > 0x1FFFFF || seen.has(ric)) throw new Error("Invalid or duplicate RIC");
		seen.add(ric);
		const text = agency + alias;
		if (!text.length || text.length > 30 || /[^ -~]/.test(text)) throw new Error("Invalid alias text");
		records.push([ric, [ric & 255, (ric >> 8) & 255, ric >> 16, agency.length, alias.length,
			...Array.from(text, (c) => c.charCodeAt(0))]]);
	}
	records.sort((a, b) => a[0] - b[0]);
	return records.map((r) => r[1]);
}

export function encodeAliasBank(rows, generation) {
	if (!Number.isInteger(generation) || generation < 1 || generation > 0xFFFFFFFF) throw new Error("Alias generation exhausted");
	const records = recordsFor(rows, PAGER_BANK_COUNT);
	const image = new Uint8Array(PAGER_BANK_SIZE).fill(255), view = new DataView(image.buffer);
	image.set([80, 71, 65, 50]);
	view.setUint32(4, generation, true);
	view.setUint16(8, records.length, true);
	view.setUint16(10, RECORD, true);
	const body = image.subarray(16, 16 + records.length * RECORD);
	body.fill(0);
	records.forEach((r, i) => body.set(r, i * RECORD));
	view.setUint32(12, crc32(body, crc32(image.subarray(0, 12))), true);
	return image;
}

const magic = (b) => String.fromCharCode(...b.subarray(0, 4));
export function decodeAliasBank(data) {
	if (data.length !== PAGER_BANK_SIZE || magic(data) !== "PGA2") return null;
	const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
	const generation = view.getUint32(4, true), count = view.getUint16(8, true);
	const body = data.subarray(16, 16 + count * RECORD);
	if (!generation || count > PAGER_BANK_COUNT || view.getUint16(10, true) !== RECORD || crc32(body, crc32(data.subarray(0, 12))) !== view.getUint32(12, true)) return null;
	const rows = [];
	let prev = -1;
	for (let i = 0; i < count; ++i) {
		const r = body.subarray(i * RECORD, (i + 1) * RECORD);
		const ric = r[0] | r[1] << 8 | r[2] << 16, a = r[3], b = r[4], n = a + b;
		if (ric <= prev || ric > 0x1FFFFF || !n || n > 30 || r.subarray(5 + n).some((x) => x !== 0)) return null;
		const text = String.fromCharCode(...r.subarray(5, 5 + n));
		if (/[^ -~]/.test(text)) return null;
		rows.push([ric, text.slice(0, a), text.slice(a)]);
		prev = ric;
	}
	return { generation, rows };
}
const equal = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
export async function readAliasBanks(fl, addr, signal) {
	const banks = [];
	for (let i = 0; i < 2; ++i) {
		const bank = new Uint8Array(PAGER_BANK_SIZE);
		for (let pos = 0; pos < PAGER_BANK_SIZE; pos += BLOCK) {
			if (signal?.aborted) throw new Error("Cancelled");
			bank.set(await fl.read(addr + i * PAGER_BANK_SIZE + pos), pos);
		}
		banks.push(bank);
	}
	return banks;
}
export function activeAliasBank(banks) {
	let active = { generation: 0, index: -1, rows: [] };
	banks.forEach((b, i) => {
		const value = decodeAliasBank(b);
		if (value && value.generation > active.generation) active = { ...value, index: i };
	});
	return active;
}
export class UnreadableAliasBanks extends Error {}

export async function readAliasList(fl, addr, signal) {
	const banks = await readAliasBanks(fl, addr, signal);
	const active = activeAliasBank(banks);
	if (active.index < 0 && banks.some((bank) => bank.some((byte) => byte !== 255)))
		throw new UnreadableAliasBanks("No valid pager alias bank");
	return active.rows;
}
export async function writeAliasBank(fl, addr, rows, signal) {
	const banks = await readAliasBanks(fl, addr, signal);
	for (const b of banks)
		if (!["PGA2", "PGW2"].includes(magic(b)) && !b.every((x) => x === 255)) throw new Error("Unrecognized alias flash; refusing overwrite");
	const active = activeAliasBank(banks), target = active.index === 0 ? 1 : 0;
	const base = addr + target * PAGER_BANK_SIZE, image = encodeAliasBank(rows, active.generation + 1);
	const pending = image.slice(0, BLOCK);
	pending[2] = 87; // PGW2: incomplete bank
	const check = () => { if (signal?.aborted) throw new Error("Cancelled"); };
	await fl.begin(false);
	try {
		for (let i = 0; i < 2; ++i)
			if (!equal(await fl.read(addr + i * PAGER_BANK_SIZE), banks[i].subarray(0, BLOCK))) throw new Error("Alias bank changed");
		await fl.write(base, pending);
		for (let pos = BLOCK; pos < PAGER_BANK_SIZE; pos += BLOCK) {
			check();
			const block = image.subarray(pos, pos + BLOCK);
			if (!equal(block, banks[target].subarray(pos, pos + BLOCK))) await fl.write(base + pos, block);
		}
		for (let pos = 0; pos < PAGER_BANK_SIZE; pos += BLOCK) {
			check();
			if (!equal(await fl.read(base + pos), pos === 0 ? pending : image.subarray(pos, pos + BLOCK))) throw new Error("Alias verification failed");
		}
		check();
		await fl.write(base, image.subarray(0, BLOCK));
		await fl.commit();
	} catch (e) {
		await fl.abort();
		throw e;
	}
	if (!equal(await fl.read(base), image.subarray(0, BLOCK))) throw new Error("Alias commit verification failed");
}
