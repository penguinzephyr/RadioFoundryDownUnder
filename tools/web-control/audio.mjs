// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
import init, {WasmDecoder} from './vendor/vocoder/blip25_vocoder_decode.js';
import {parseVoicePacket, VoiceSequence} from './voice-packets.mjs';

let initialized;
export class RadioAudio {
  constructor(api, report, onState) {
    this.api = api; this.report = report; this.onState = onState;
    this.running = false; this.generation = 0; this.decoder = null;
    this.order = new VoiceSequence(); this.sources = new Set();
  }
  async start() {
    if (this.running) return;
    this.context = new AudioContext();
    await this.context.resume();
    this.gain = this.context.createGain();
    this.gain.gain.value = 6;
    this.limiter = this.context.createDynamicsCompressor();
    this.limiter.threshold.value = -6;
    this.limiter.knee.value = 6;
    this.limiter.ratio.value = 12;
    this.limiter.attack.value = 0.003;
    this.limiter.release.value = 0.15;
    // Gentle speech shaping; retain intelligibility without boosting sub-bass.
    this.lowCut = this.context.createBiquadFilter();
    this.lowCut.type = 'highpass'; this.lowCut.frequency.value = 100;
    this.body = this.context.createBiquadFilter();
    this.body.type = 'peaking'; this.body.frequency.value = 450;
    this.body.Q.value = 0.7; this.body.gain.value = 3;
    this.softTop = this.context.createBiquadFilter();
    this.softTop.type = 'highshelf'; this.softTop.frequency.value = 2400;
    this.softTop.gain.value = -2;
    this.gain.connect(this.lowCut);
    this.lowCut.connect(this.body);
    this.body.connect(this.softTop);
    this.softTop.connect(this.limiter);
    this.limiter.connect(this.context.destination);
    try {
      initialized ||= init();
      await initialized;
      if(this.context.audioWorklet){
        await this.context.audioWorklet.addModule('./pcm-worklet.mjs');
        this.pcmNode=new AudioWorkletNode(this.context,'radio-pcm',{numberOfInputs:0,numberOfOutputs:1,outputChannelCount:[1]});
        this.pcmNode.connect(this.gain);this.pcmNode.port.onmessage=e=>this.playback=e.data;
      }
      await this.api('listen', {on: true});
      this.running = true; this.generation++; this.order.reset(); this.nextTime = 0;
      this.frames = 0; this.concealed = 0;this.dropBase=null;this.maxPollMs=0;this.playback=null;
      this.onState(true); this.report('Listening for clear digital voice…');
      this.poll(this.generation);
    } catch (error) {
      if(this.pcmNode){this.pcmNode.disconnect();this.pcmNode=null;}
      await this.context.close();
      throw error;
    }
  }
  schedule(pcm) {
    this.peak = Math.max(...pcm.map(Math.abs));
    if(this.pcmNode){const copy=pcm.slice();this.pcmNode.port.postMessage(copy,[copy.buffer]);return;}
    const now = this.context.currentTime;
    // Keep queued frames contiguous; rebuffer only when the deadline is missed.
    if (this.nextTime < now + 0.005) this.nextTime = now + 0.35;
    if (this.nextTime > now + 1.2) {
      for (const source of this.sources) source.stop();
      this.sources.clear(); this.nextTime = now + 0.35;
    }
    const buffer = this.context.createBuffer(1, pcm.length, 8000);
    buffer.copyToChannel(pcm, 0);
    const source = this.context.createBufferSource();
    source.buffer = buffer; source.connect(this.gain);
    source.onended = () => this.sources.delete(source);
    this.sources.add(source); source.start(this.nextTime); this.nextTime += pcm.length / 8000;
  }
  frame(frame) {
    const order = this.order.accept(frame);
    if (order.duplicate) return;
    if (order.reset) {
      if (this.decoder) this.decoder.free();
      this.decoder = new WasmDecoder(frame.format === 1 ? 1 : 2);
    }
    for (let i = 0; i < order.missing; i++) {
      this.schedule(this.decoder.decodeFrameF32(this.decoder.erasureFrame));
      this.concealed++;
    }
    this.schedule(this.decoder.decodeFrameWithStatusF32(frame.payload, frame.errors, frame.lost));
    this.frames++;
    if (frame.lost) this.concealed++;
  }
  async poll(generation) {
    while (this.running && generation === this.generation) {
      try {
        const started=performance.now();
        const response = await (await this.api('voice')).json();
        this.maxPollMs=Math.max(this.maxPollMs,performance.now()-started);
        if (!this.running || generation !== this.generation) break;
        const bytes = Uint8Array.from(atob(response.packet), c => c.charCodeAt(0));
        const packet = parseVoicePacket(bytes);
        if(this.dropBase===null)this.dropBase=packet.dropped;
        for (const frame of packet.frames) this.frame(frame);
        this.report(this.frames ? `Live audio · ${this.frames} frames · ${(packet.dropped-this.dropBase)>>>0} session drops · ${this.concealed} concealed  ·  8→${(this.context.sampleRate/1000).toFixed(1)} kHz · queue ${Math.round(this.playback?.queuedMs||0)} ms · ${this.playback?.rebuffers||0} buffer restarts · max poll ${Math.round(this.maxPollMs)} ms` : 'Listening for clear digital voice…');
        await new Promise(resolve => setTimeout(resolve, 80));
      } catch (error) {
        this.report(error.message, true);
        await this.stop();
        break;
      }
    }
  }
  async stop() {
    if (!this.running) return;
    this.running = false; this.generation++;
    for (const source of this.sources) source.stop();
    this.sources.clear();
    try { await this.api('listen', {on: false}); } catch {}
    if (this.decoder) { this.decoder.free(); this.decoder = null; }
    if(this.pcmNode){this.pcmNode.disconnect();this.pcmNode=null;}
    if (this.context) await this.context.close();
    this.onState(false);
  }
}
