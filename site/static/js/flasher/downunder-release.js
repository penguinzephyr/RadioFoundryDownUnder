// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech

import { forDevBuild, verify } from "./manifest.js";

export async function loadDownUnderRelease(root, entry, fb, board) {
	if (entry.board !== board.id || !/^[a-z0-9_]+$/.test(board.id) ||
	    !/^v[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-dev\.?[0-9]+)?$/.test(entry.version) ||
	    !/^[a-f0-9]{64}$/.test(entry.sha256)) throw new Error();
	const reply = await fetch(`${root}downunder-firmware/${entry.version}/rfoundry_${board.id}.bin`,
		{ signal: AbortSignal.timeout(30000) });
	if (!reply.ok) throw new Error();
	const image = new Uint8Array(await reply.arrayBuffer());
	const manifest = await forDevBuild(board, image);
	manifest.image.sha256 = entry.sha256;
	manifest.version = entry.version;
	manifest.dev_build = entry.prerelease;
	await verify(manifest, image, fb, board.id);
	return { manifest, image, source: entry.version, origin: "release", board };
}

// Hide prereleases until the user opts in, including dev tags mislabeled as stable.
export function selectDownUnderRelease(list, includeDev, selected, boardId) {
	const dev = entry => !!entry.prerelease || /-dev\.?\d+$/.test(entry.version);
	const releases = (list?.releases || []).filter(entry => entry.board === boardId && (includeDev || !dev(entry)));
	const stable = releases.filter(entry => !dev(entry));
	const entry = releases.find(entry => entry.version === selected)
		|| stable.find(entry => entry.version === list?.latest) || stable[0] || null;
	return {releases, entry};
}
