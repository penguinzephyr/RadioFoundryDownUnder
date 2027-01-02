// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
import test from 'node:test';
import assert from 'node:assert/strict';
import {PcmStream} from './pcm-stream.mjs';
for(const rate of [44100,48000])test(`continuous 8 kHz resampling at ${rate} Hz preserves pitch and packet continuity`,()=>{
  const pcm=Float32Array.from({length:8000},(_,i)=>.1*Math.sin(2*Math.PI*1000*i/8000));
  const a=new PcmStream(rate),b=new PcmStream(rate);
  a.push(pcm);for(let i=0;i<pcm.length;i+=160)b.push(pcm.slice(i,i+160));
  const x=new Float32Array(Math.floor(rate*.5)),y=new Float32Array(x.length);
  a.render(x);b.render(y);assert.deepEqual(x,y);
  let crossings=0;for(let i=Math.ceil(rate*.01);i<x.length;i++)if(x[i-1]<=0&&x[i]>0)crossings++;
  assert.ok(Math.abs(crossings/.49-1000)<5);assert.ok(x.every(Number.isFinite));assert.equal(a.metrics.catchups,0);
});
test('empty input is silent, latency is bounded and short calls flush',()=>{
  const s=new PcmStream(48000),out=new Float32Array(128);s.render(out);assert.ok(out.every(v=>v===0));
  s.push(new Float32Array(160).fill(.1));for(let i=0;i<90;i++)s.render(out);
  assert.ok(s.position>0);s.push(new Float32Array(12000));assert.equal(s.metrics.catchups,1);assert.ok(s.metrics.queuedMs<=350);
});

test('an idle receiver buffers a new continuous call before playback',()=>{
  const s=new PcmStream(48000),out=new Float32Array(960);
  for(let i=0;i<100;i++)s.render(out);
  for(let i=0;i<17;i++){
    s.push(new Float32Array(160).fill(.1));s.render(out);
    assert.equal(s.position,0, 'normal packet gaps must not flush the startup buffer');
  }
  s.push(new Float32Array(160).fill(.1));s.render(out);
  assert.ok(s.position>0);assert.equal(s.metrics.rebuffers,0);
});
