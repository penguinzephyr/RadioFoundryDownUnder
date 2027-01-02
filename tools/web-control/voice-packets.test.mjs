// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
import assert from 'node:assert/strict';
import fs from 'node:fs';
import init, {initSync, WasmDecoder, sampleRateHz} from './vendor/vocoder/blip25_vocoder_decode.js';
import {parseVoicePacket, VoiceSequence} from './voice-packets.mjs';
initSync({module:fs.readFileSync(new URL('./vendor/vocoder/blip25_vocoder_decode_bg.wasm',import.meta.url))});
assert.equal(sampleRateHz(),8000);
for(const rate of [1,2,3]){const decoder=new WasmDecoder(rate);const pcm=decoder.decodeFrameF32(decoder.erasureFrame);assert.equal(pcm.length,160);assert.ok(pcm.every(Number.isFinite));decoder.free();}
assert.throws(()=>parseVoicePacket(new Uint8Array(4)));
assert.throws(()=>parseVoicePacket(new Uint8Array([0,0,0,0,1])));
const packet=new Uint8Array(24), view=new DataView(packet.buffer);packet[4]=1;view.setUint32(5,123,true);view.setUint16(9,42,true);packet[11]=1;packet[12]=255;
let parsed=parseVoicePacket(packet);assert.equal(parsed.frames[0].sequence,123);assert.equal(parsed.frames[0].call,42);assert.equal(parsed.frames[0].payload.length,11);assert.equal(parsed.frames[0].lost,true);
packet[11]=2;packet[12]=3;parsed=parseVoicePacket(packet);assert.equal(parsed.frames[0].payload.length,9);assert.equal(parsed.frames[0].errors,3);
packet[11]=99;assert.throws(()=>parseVoicePacket(packet));
const seq=new VoiceSequence(),f=(sequence,call=1,format=1)=>({sequence,call,format});
assert.equal(seq.accept(f(10)).reset,true);assert.equal(seq.accept(f(11)).missing,0);assert.equal(seq.accept(f(14)).missing,2);assert.equal(seq.accept(f(14)).duplicate,true);assert.equal(seq.accept(f(15,2)).reset,true);assert.equal(seq.accept(f(16,2,2)).reset,true);assert.equal(seq.accept(f(1000,2,2)).reset,true);
seq.reset();seq.accept(f(0xffffffff));assert.equal(seq.accept(f(0)).missing,0);
console.log('Voice packet validation, sequence gaps, duplicates, call/codec changes, wraparound and three WASM decoder modes passed.');
const wirePath=process.env.VOICE_STREAM_WIRE_VECTORS || '';
if(fs.existsSync(wirePath)){
  const fec=new WasmDecoder(2), payload=new WasmDecoder(3);
  let count=0,nonzero=0;
  for(const line of fs.readFileSync(wirePath,'utf8').trim().split(/\r?\n/)){
    const [a,b]=line.split(' ');
    const actual=fec.decodeFrame(Buffer.from(a,'hex'));
    assert.deepEqual(actual,payload.decodeFrame(Buffer.from(b,'hex')));
    if(actual.some(value=>value!==0))nonzero++;
    count++;
  }
  assert.equal(count,50);assert.ok(nonzero>0,'Compatibility comparison must include non-silent PCM');fec.free();payload.free();
  console.log('50 synthetic RadioFoundry AMBE FEC frames decode identically to their natural-order payloads in WASM.');
}
