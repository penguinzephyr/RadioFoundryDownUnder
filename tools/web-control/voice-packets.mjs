// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
export const RECORD_BYTES = 19;
export function parseVoicePacket(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.length < 5) throw Error('Incomplete voice packet');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const count = bytes[4];
  if (bytes.length !== 5 + count * RECORD_BYTES) throw Error('Invalid voice packet length');
  const frames = [];
  for (let i = 0; i < count; i++) {
    const offset = 5 + i * RECORD_BYTES, format = bytes[offset + 6];
    if (format !== 1 && format !== 2) throw Error('Unsupported voice format');
    const errors = bytes[offset + 7];
    frames.push({sequence: view.getUint32(offset, true), call: view.getUint16(offset + 4, true),
      format, errors: format === 1 ? errors & 15 : errors,
      lost: format === 1 && (errors === 255 || (((errors >> 4) & 3) >= 2 && (errors & 15) >= 11)),
      payload: bytes.slice(offset + 8, offset + 8 + (format === 1 ? 11 : 9))});
  }
  return {dropped: view.getUint32(0, true), frames};
}

export class VoiceSequence {
  constructor() { this.reset(); }
  reset() { this.call = null; this.format = null; this.next = null; }
  accept(frame) {
    const reset = frame.call !== this.call || frame.format !== this.format || this.next === null;
    let missing = reset ? 0 : (frame.sequence - this.next) >>> 0;
    if (!reset && missing >= 0x80000000) return {duplicate: true, reset: false, missing: 0};
    const discontinuity = missing > 50;
    this.call = frame.call; this.format = frame.format; this.next = (frame.sequence + 1) >>> 0;
    return {duplicate: false, reset: reset || discontinuity, missing: discontinuity ? 0 : missing};
  }
}
