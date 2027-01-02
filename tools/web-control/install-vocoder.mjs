// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
import {cp, mkdir} from 'node:fs/promises';
const root = new URL('./', import.meta.url);
await mkdir(new URL('vendor/', root), {recursive:true});
await cp(new URL('node_modules/@blip25/vocoder-decode/', root),
         new URL('vendor/vocoder/', root), {recursive:true});
console.log('Installed host decoder with its license, attribution and patent notice.');
