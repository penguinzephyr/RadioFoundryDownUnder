// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
// A continuous, band-limited 8 kHz stream; resampler history survives packet boundaries.
export class PcmStream {
  constructor(outputRate, bufferMs=350) {
    this.rate=outputRate; this.step=8000/outputRate; this.target=Math.round(bufferMs*8);
    this.ring=new Float32Array(16000); this.written=0; this.position=0;
    this.playing=false; this.wait=0; this.last=0; this.fade=0; this.rebuffers=0; this.catchups=0;
    this.kernel=Array.from({length:64},(_,phase)=>{
      const k=Float64Array.from({length:16},(_,tap)=>{
        const x=tap-7-phase/64, a=Math.abs(x)<1e-9?.85:Math.sin(Math.PI*.85*x)/(Math.PI*x);
        return a*(.5-.5*Math.cos(2*Math.PI*tap/15));
      });
      const sum=k.reduce((a,b)=>a+b,0);return Float32Array.from(k,v=>v/sum);
    });
  }
  push(pcm) {
    // Flush a short call only after input has stopped, not during normal packet gaps.
    if(pcm.length)this.wait=0;
    for(const value of pcm)this.ring[this.written++%this.ring.length]=Number.isFinite(value)?value:0;
    if(this.written-this.position>9600){this.position=this.written-this.target;this.playing=false;this.catchups++;}
  }
  render(output) {
    this.wait+=output.length;
    if(!this.playing&&this.written-this.position>8&&
       (this.written-this.position>=this.target||this.wait>this.rate*.2)){
      this.playing=true;this.wait=0;this.fade=0;
    }
    for(let i=0;i<output.length;i++){
      const at=Math.floor(this.position);
      if(this.playing&&at+8>=this.written){this.playing=false;this.wait=0;this.rebuffers++;}
      if(!this.playing){this.last*=Math.exp(-1/(this.rate*.003));output[i]=this.last;continue;}
      const k=this.kernel[Math.min(63,Math.floor((this.position-at)*64))];let sample=0;
      for(let tap=0;tap<16;tap++){
        const index=at+tap-7;
        if(index>=0)sample+=this.ring[index%this.ring.length]*k[tap];
      }
      this.fade=Math.min(1,this.fade+1/(this.rate*.005));
      this.last=sample*this.fade;output[i]=this.last;this.position+=this.step;
    }
  }
  get metrics(){return {queuedMs:Math.max(0,(this.written-this.position)/8),rebuffers:this.rebuffers,catchups:this.catchups,outputRate:this.rate};}
}
