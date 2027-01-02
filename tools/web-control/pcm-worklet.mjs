// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
import {PcmStream} from './pcm-stream.mjs';
class RadioPcm extends AudioWorkletProcessor {
  constructor(){super();this.stream=new PcmStream(sampleRate);this.ticks=0;this.port.onmessage=e=>this.stream.push(e.data);}
  process(inputs,outputs){
    this.stream.render(outputs[0][0]);this.ticks+=outputs[0][0].length;
    if(this.ticks>=sampleRate){this.ticks=0;this.port.postMessage(this.stream.metrics);}
    return true;
  }
}
registerProcessor('radio-pcm',RadioPcm);
