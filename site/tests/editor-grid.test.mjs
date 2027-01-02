// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// The table shown when another codeplug takes the place of the one it was built for: its lists offer the new
// codeplug's records only. The whole page in Node (editorpage.mjs).

import assert from "node:assert/strict";
import { openEditor, SimRadio, codeplug, pageTest as test, sleep } from "./editorpage.mjs";
import { decode, newContact } from "../static/js/codeplug/model.js";
import { unzip, zip } from "../static/js/flasher/zip.js";

// A codeplug with contacts and an RX group list of its own; ids: the contacts' numbers on the air
const plug = (tag, contacts, ids = 100) => codeplug(tag, { make: (m) => {
	m.contacts = contacts.map((name, i) => newContact({ name, id: ids + i }));
	m.rxLists.push({ number: null, name: `${tag} list`, contacts: [...m.contacts] });
	m.channels[0].contact = m.contacts[0] ?? null;
} });
const A = () => plug("A", ["A one", "A two", "A three"]), B = () => plug("B", ["B one", "B two"], 200);
const offered = (p, key = "contact") => p.choices(p.model.channels[0], key).map((x) => x.match(/\w (one|two|three|list)/)?.[0]).filter(Boolean);
const pickable = (p, key = "contact") => p.column(key).options(p.model.channels[0]).map(([v]) => v).filter((v) => v && typeof v === "object");
const dirtyFlags = (p) => [p.S.metadataDirty, p.S.imageDirty, p.S.dirty];

async function savedBlob(p, n) {
	for (let i = 0; p.saved.length <= n && i < 500; i++) await sleep(4);
	assert.ok(p.saved[n], "the save produced a Blob");
	return p.saved[n];
}

function addGroup(p, name = "Field") {
	p.press("Add Group");
	const dialog = p.dialogs().at(-1);
	dialog.querySelector("input").value = name;
	p.answer("Save");
}

async function shown(p) {
	assert.deepEqual(offered(p), ["B one", "B two"]);
	assert.deepEqual(offered(p, "rxList"), ["B list"]);
	assert.ok(pickable(p).every((c) => p.model.contacts.includes(c)), "records of the codeplug itself");
	const [ch] = p.model.channels, two = pickable(p)[1];
	p.set(ch, "contact", two);
	p.press("Codeplug File (.bin)");
	const back = decode(await p.savedImage());
	assert.deepEqual([back.channels[0].contact.name, back.channels[0].contact.id, back.contacts.length], ["B two", 201, 2]);
	await p.open("again.bin", await p.savedImage());
	assert.equal(p.model.channels[0].contact.name, "B two");
	assert.ok(pickable(p).includes(p.model.channels[0].contact));
}

test("opening another file on the Channels tab", async () => {
	const p = await openEditor();
	await p.open("a.bin", A());
	p.tab("Channels");
	assert.deepEqual(offered(p), ["A one", "A two", "A three"]);
	await p.open("b.bin", B());
	await shown(p);
});

test("Read from Radio on the Channels tab", async () => {
	const p = await openEditor(new SimRadio({ image: B() }));
	await p.open("a.bin", A());
	p.tab("Channels");
	offered(p);
	await p.read();
	await shown(p);
});

test("an empty codeplug, one without contacts, and the same names with other IDs", async () => {
	const p = await openEditor();
	await p.open("a.bin", A());
	p.tab("Channels");
	await p.open("none.bin", plug("None", []));
	assert.deepEqual(pickable(p), []);
	await p.open("same.bin", plug("A", ["A one", "A two", "A three"], 500));
	assert.deepEqual(pickable(p).map((c) => c.id), [500, 501, 502]);
	p.set(p.model.channels[1], "contact", pickable(p)[2]);
	p.press("Codeplug File (.bin)");
	assert.equal(decode(await p.savedImage()).channels[1].contact.id, 502);
	await p.create();
	assert.equal(p.model.channels.length, 0);
	p.press("Add");
	if (p.dialogs().length) p.dialogs().at(-1).close();
	const [ch] = p.model.channels;
	assert.ok(ch);
	assert.deepEqual(p.column("contact").options(ch).map(([v]) => v).filter((v) => v && typeof v === "object"), []);
});

test("switching tabs, undo and redo keep the lists of the codeplug shown", async () => {
	const p = await openEditor();
	await p.open("a.bin", A());
	for (const tab of ["Channels", "Contacts", "Zones", "Channels"]) p.tab(tab);
	await p.open("b.bin", B());
	p.edit((m) => m.contacts.push(newContact({ name: "B three", id: 202 })));
	assert.deepEqual(offered(p), ["B one", "B two", "B three"]);
	p.undo();
	assert.deepEqual(offered(p), ["B one", "B two"]);
	p.redo();
	assert.deepEqual(offered(p), ["B one", "B two", "B three"]);
	for (const tab of ["Contacts", "Channels"]) p.tab(tab);
	assert.deepEqual(offered(p), ["B one", "B two", "B three"]);
});

test("Bulk Edit and the channel's form offer the codeplug shown", async () => {
	const p = await openEditor();
	await p.open("a.bin", A());
	p.tab("Channels");
	await p.open("b.bin", B());
	for (const box of p.root.querySelectorAll("tbody td.grid-check input").slice(0, 2)) { box.checked = true; box.fire("change", { target: box }); }
	p.press("Bulk Edit (2)");
	assert.doesNotMatch(p.dialogText(), /A (one|two|three|list)/);
	p.cancel();
	p.root.querySelector("td.grid-open button").click();
	assert.ok(p.dialogs().length);
	assert.doesNotMatch(p.dialogText(), /A (one|two|three|list)/);
});

test("sort, filter, selection and editing in the table still work after an edit and after another file", async () => {
	const p = await openEditor();
	for (const [name, img] of [["a.bin", A()], ["b.bin", B()]]) {
		await p.open(name, img);
		p.tab("Channels");
		const { g } = p.S.grid, first = p.model.channels[0];
		g.sortBy("name");
		g.sortBy("name");
		g.selected.add(first);
		p.set(first, "name", "Zed");
		assert.equal(p.S.grid.g, g, "an edit keeps the table");
		assert.equal(g.view[0], first, "and its order");
		assert.deepEqual(g.selection(), [first]);
		g.sort = null;
		g.setFilter("zed");
		assert.deepEqual(g.view, [first]);
		g.setFilter("");
		assert.equal(g.view.length, 4);
	}
});

test("a radio's modes are offered once it is connected, on the table already shown", async () => {
	const r = new SimRadio({ image: B() });
	r.features = r.features.replace(",P25,P25_TRUNK,NXDN", "");
	const p = await openEditor(r);
	await p.open("b.bin", B());
	p.tab("Channels");
	const modes = () => p.choices(p.model.channels[0], "mode").join();
	assert.match(modes(), /P25/);
	p.set(p.model.channels[0], "name", "Edited");
	await p.plan();
	p.cancel();
	p.set(p.model.channels[0], "name", "Again");
	assert.doesNotMatch(modes(), /P25/);
});

test("another codeplug gets a table of its own: no selection or sorting of the last one", async () => {
	const p = await openEditor();
	await p.open("a.bin", codeplug("A"));
	const first = p.S.grid;
	assert.ok(first);
	await p.open("b.bin", codeplug("B"));
	assert.notEqual(p.S.grid, first);
	assert.notEqual(p.S.grid.g, first.g);
});

test("the Contacts sidebar creates, assigns, filters, lists, deletes and undoes agency groups", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A", { make: (m) => {
		m.contacts = [
			newContact({ name: "Group A", id: 101, type: "group" }),
			newContact({ name: "Private B", id: 102, type: "private" }),
		];
	} }));
	p.tab("Contacts");
	const groupButton = (label) => p.root.querySelectorAll(".ed-agency-group").find((b) => b.textContent.startsWith(label));

	addGroup(p);
	let dialog;
	assert.equal(p.model.agencyGroups.length, 1);
	assert.equal(p.S.agencyGroup, p.model.agencyGroups[0].id);
	assert.equal(p.S.grid.g.rows.length, 0);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	p.press("Codeplug File (.bin)");
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	assert.match(p.message(), /Groups are not saved/);
	p.press("For USB Network (codeplug.bin)");
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	assert.match(p.message(), /Groups are not saved/);

	groupButton("All Contacts").click();
	const data = new Map();
	const row = p.root.querySelector("tbody tr");
	await row.fire("dragstart", { dataTransfer: { setData: (key, value) => data.set(key, value) } });
	await groupButton("Field").fire("drop", { dataTransfer: { getData: (key) => data.get(key) || "" } });
	assert.equal(p.model.contacts[0].agencyGroup, p.model.agencyGroups[0].id);
	assert.equal(p.model.contacts[1].agencyGroup, undefined);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);

	groupButton("Field").click();
	assert.equal(p.S.grid.g.rows.length, 1);
	p.press("Create RX Group List");
	assert.equal(p.model.rxLists.length, 1);
	assert.deepEqual(p.model.rxLists[0].contacts.map((c) => c.name), ["Group A"]);
	assert.deepEqual(dirtyFlags(p), [true, true, true]);

	p.press("Rename");
	dialog = p.dialogs().at(-1);
	dialog.querySelector("input").value = "Renamed";
	p.answer("Save");
	assert.equal(p.model.agencyGroups[0].name, "Renamed");

	p.press("Delete");
	p.answer("Delete");
	assert.equal(p.model.agencyGroups.length, 0);
	assert.ok(p.model.contacts.every((c) => c.agencyGroup == null));
	p.undo();
	assert.equal(p.model.agencyGroups.length, 1);
	assert.equal(p.model.contacts[0].agencyGroup, p.model.agencyGroups[0].id);
});

test("agency group disclosure shows members and keeps expansion state until another codeplug loads", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A", { make: (m) => {
		m.contacts = [
			newContact({ name: "Group A", id: 101, type: "group" }),
			newContact({ name: "Private B", id: 102, type: "private" }),
		];
	} }));
	p.tab("Contacts");
	addGroup(p, "Field");
	addGroup(p, "Empty");
	const groupButton = (label) => p.root.querySelectorAll(".ed-agency-group").find((b) => b.textContent.startsWith(label));
	const toggleFor = (name) => p.root.querySelectorAll(".ed-agency-toggle").find((b) => b.getAttribute("aria-label").includes(`"${name}"`));
	const membersFor = (toggle) => p.root.querySelector(`#${toggle.getAttribute("aria-controls")}`);
	groupButton("All Contacts").click();
	p.set(p.model.contacts[0], "agencyGroup", p.model.agencyGroups[0].id);

	assert.equal(p.root.querySelectorAll(".ed-agency-toggle").length, 2);
	for (const label of ["All Contacts", "Unassigned"]) {
		assert.equal(groupButton(label).getAttribute("aria-expanded"), null);
		assert.equal(groupButton(label).querySelector(".ed-agency-toggle"), null);
	}
	let field = toggleFor("Field");
	assert.equal(field.getAttribute("aria-expanded"), "false");
	assert.equal(field.parentNode, groupButton("Field").parentNode);
	assert.equal(groupButton("Field").querySelector(".ed-agency-toggle"), null);
	assert.equal(membersFor(field).hidden, true);

	await field.click();
	field = toggleFor("Field");
	assert.equal(field.getAttribute("aria-expanded"), "true");
	assert.equal(field.getAttribute("aria-label"), 'Hide contacts in "Field"');
	assert.equal(membersFor(field).hidden, false);
	assert.match(membersFor(field).textContent, /Group A/);
	assert.doesNotMatch(membersFor(field).textContent, /Private B/);
	await field.click();
	field = toggleFor("Field");
	assert.equal(field.getAttribute("aria-expanded"), "false");
	assert.equal(membersFor(field).hidden, true);
	assert.equal(membersFor(field).textContent, "");

	await field.click();
	p.tab("Channels");
	p.tab("Contacts");
	field = toggleFor("Field");
	assert.equal(field.getAttribute("aria-expanded"), "true");
	p.set(p.model.contacts[0], "name", "Group A renamed");
	assert.match(membersFor(toggleFor("Field")).textContent, /Group A renamed/);
	const empty = toggleFor("Empty");
	await empty.click();
	assert.equal(membersFor(toggleFor("Empty")).hidden, false);
	assert.equal(membersFor(toggleFor("Empty")).textContent, "No contacts assigned.");

	await p.open("other.bin", codeplug("B"));
	assert.equal(p.S.agencyGroupExpanded.size, 0);
	addGroup(p, "Fresh");
	assert.equal(toggleFor("Fresh").getAttribute("aria-expanded"), "false");
});

test("radio writes clear ordinary edits but leave agency metadata unsaved", async () => {
	const radio = new SimRadio({ image: codeplug("A") });
	const p = await openEditor(radio);
	await p.read();
	p.tab("Contacts");
	const groupButton = (label) => p.root.querySelectorAll(".ed-agency-group").find((b) => b.textContent.startsWith(label));
	addGroup(p);
	groupButton("All Contacts").click();
	p.set(p.model.contacts[0], "name", "Edited one");
	await p.write();
	assert.deepEqual(dirtyFlags(p), [true, false, true]);

	await p.open("clean.bin", codeplug("A"));
	p.tab("Contacts");
	p.set(p.model.contacts[0], "name", "Clean edit");
	await p.write();
	assert.deepEqual(dirtyFlags(p), [false, false, false]);
});

test("agency metadata and image edits keep independent flags through binary and TFTP saves", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A", { make: (m) => {
		m.contacts = [newContact({ name: "Group A", id: 101, type: "group" })];
	} }));
	p.tab("Contacts");
	addGroup(p);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	p.root.querySelectorAll(".ed-agency-group").find((b) => b.textContent.startsWith("All Contacts")).click();
	const group = p.model.agencyGroups[0];
	p.set(p.model.contacts[0], "agencyGroup", group.id);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	p.set(p.model.contacts[0], "name", "Edited");
	assert.deepEqual(dirtyFlags(p), [true, true, true]);
	p.press("Codeplug File (.bin)");
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	assert.match(p.message(), /Groups are not saved/);
	p.set(p.model.contacts[0], "name", "Edited again");
	p.press("For USB Network (codeplug.bin)");
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	assert.match(p.message(), /Groups are not saved/);
});

test("YAML represents metadata, RX-list creation is an image edit, and clean groups stay clean in a binary save", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A", { make: (m) => {
		m.contacts = [newContact({ name: "Group A", id: 101, type: "group" })];
	} }));
	p.tab("Contacts");
	addGroup(p);
	const groupButton = (label) => p.root.querySelectorAll(".ed-agency-group").find((b) => b.textContent.startsWith(label));
	groupButton("All Contacts").click();
	p.set(p.model.contacts[0], "agencyGroup", p.model.agencyGroups[0].id);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	p.press("qdmr YAML (.yaml)");
	const yaml = new TextDecoder().decode(await (await savedBlob(p, 0)).arrayBuffer());
	assert.match(yaml, /agencyGroups:/);
	while (p.dialogs().length) p.answer("Close");
	assert.deepEqual(dirtyFlags(p), [false, false, false]);
	groupButton("Field").click();
	p.press("Create RX Group List");
	assert.equal(p.model.rxLists.length, 1);
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
	p.press("Codeplug File (.bin)");
	assert.deepEqual(dirtyFlags(p), [false, false, false]);
});

test("full CSV ZIP represents agency metadata and clears metadataDirty", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A"));
	p.tab("Contacts");
	addGroup(p);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	const n = p.saved.length;
	p.press("All Tables as CSV (.zip)");
	const files = await unzip(new Uint8Array(await (await savedBlob(p, n)).arrayBuffer()));
	assert.ok(files.has("agency-groups.json"));
	assert.match(new TextDecoder().decode(files.get("agency-groups.json")), /Field/);
	assert.deepEqual(dirtyFlags(p), [false, false, false]);
});

test("a standalone agency groups sidecar imports groups and assignments as metadata only", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A"));
	await p.open("agency-groups.json", JSON.stringify({
		version: 1,
		nextId: 2,
		groups: [{ id: "agency-1", name: "Field", contacts: ["A TG"] }],
	}));
	assert.equal(p.model.agencyGroups.length, 1);
	assert.equal(p.model.agencyGroups[0].name, "Field");
	assert.equal(p.model.contacts[0].agencyGroup, "agency-1");
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
});

test("a CSV ZIP imports contact edits and agency assignments as image and metadata edits", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A"));
	const bytes = await zip([
		{ name: "contacts.csv", data: "Number,Name,ID,Call Type\n1,Renamed,1,Group\n" },
		{ name: "agency-groups.json", data: JSON.stringify({
			version: 1,
			nextId: 2,
			groups: [{ id: "agency-1", name: "Field", contacts: ["1"] }],
		}) },
	]);
	await p.open("contacts.zip", bytes);
	assert.equal(p.model.contacts[0].name, "Renamed");
	assert.equal(p.model.contacts[0].agencyGroup, "agency-1");
	assert.deepEqual(dirtyFlags(p), [true, true, true]);
});

test("contacts-only CSV leaves an empty agency group dirty and warns", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A"));
	p.tab("Contacts");
	addGroup(p);
	const n = p.saved.length;
	p.press("Contacts as CSV");
	const text = new TextDecoder().decode(await (await savedBlob(p, n)).arrayBuffer());
	assert.match(text, /A TG/);
	assert.equal(p.model.agencyGroups.length, 1);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	assert.match(p.message(), /Groups are not saved/);
});

test("unassigned contact additions, edits, and removal are image-only", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A", { make: (m) => {
		m.contacts = [newContact({ name: "A one", id: 101, type: "group" })];
	} }));
	p.tab("Contacts");
	const contact = p.model.contacts[0];
	p.set(contact, "name", "Renamed");
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
	p.undo();
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
	p.redo();
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
	p.set(contact, "id", 102);
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
	p.press("Add");
	assert.equal(p.model.contacts.length, 2);
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
	p.press("Delete");
	assert.equal(p.model.contacts.length, 1);
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
});

test("agency assignment is metadata-only and assigned contact removal is both", async () => {
	const p = await openEditor();
	await p.open("contacts.bin", codeplug("A", { make: (m) => {
		m.contacts = [newContact({ name: "A one", id: 101, type: "group" })];
	} }));
	p.tab("Contacts");
	p.model.agencyGroups.push({ id: "agency-1", name: "Field" });
	p.model.agencyGroupNext = 2;
	const contact = p.model.contacts[0];
	const clean = () => {
		p.S.imageDirty = false;
		p.S.metadataDirty = false;
		p.S.dirty = false;
	};
	p.set(contact, "agencyGroup", "agency-1");
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	p.undo();
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	assert.equal(contact.agencyGroup, undefined);
	p.redo();
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	assert.equal(contact.agencyGroup, "agency-1");
	clean();
	p.set(contact, "name", "Assigned rename");
	p.set(contact, "id", 103);
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
	clean();
	p.set(contact, "agencyGroup", null);
	assert.deepEqual(dirtyFlags(p), [true, false, true]);
	clean();
	p.set(contact, "agencyGroup", "agency-1");
	clean();
	p.S.grid.g.focus.row = 0;
	p.press("Delete");
	assert.equal(p.model.contacts.length, 0);
	assert.deepEqual(dirtyFlags(p), [true, true, true]);
	p.undo();
	assert.equal(p.model.contacts[0], contact);
	assert.equal(contact.agencyGroup, "agency-1");
	assert.deepEqual(dirtyFlags(p), [true, true, true]);
});

test("a radio write preserves legacy direct dirty edits", async () => {
	const radio = new SimRadio({ image: codeplug("A") });
	const p = await openEditor(radio);
	await p.read();
	p.tab("Channels");
	p.set(p.model.channels[0], "name", "Legacy edit");
	p.S.imageDirty = false;
	p.S.metadataDirty = false;
	p.S.dirty = false;
	await p.plan();
	const transport = p.S.conn.transport;
	const finish = transport.finish.bind(transport);
	transport.finish = async (...args) => {
		const result = await finish(...args);
		p.S.imageDirty = false;
		p.S.metadataDirty = false;
		p.S.dirty = true;
		return result;
	};
	await p.confirm();
	assert.deepEqual(dirtyFlags(p), [false, true, true]);
});

test("capcode edits survive opening another codeplug and prompt before a radio read", async () => {
	const p = await openEditor();
	p.tab("Capcodes");
	p.press("Add capcode");
	const fields = p.dialogs().at(-1).querySelectorAll("input");
	fields[0].value = "0000123";
	fields[2].value = "Synthetic alias";
	p.answer("Save");
	assert.match(p.root.textContent, /Unsaved capcode edits/);
	await p.open("other.bin", B());
	p.tab("Capcodes");
	assert.deepEqual(p.S.pagerRows, [[123, "", "Synthetic alias"]]);
	p.press("Read aliases from radio");
	assert.match(p.dialogText(), /Replace your unsaved capcode edits/);
	p.answer("Cancel");
	assert.deepEqual(p.S.pagerRows, [[123, "", "Synthetic alias"]]);
	const { loadDraft } = await import("../static/js/editor/files.js");
	const draft = await loadDraft();
	assert.deepEqual(draft.pagerRows, p.S.pagerRows);
	assert.equal(draft.pagerDirty, true);
});
