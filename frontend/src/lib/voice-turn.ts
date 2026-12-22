// Samples stay local until speech lasts long enough and a pause ends the turn.
export class VoiceTurn {
  private frames: Float32Array[] = [];
  private duration = 0;
  private voiced = 0;
  private silence = 0;
  private active = false;

  reset() {
    this.frames = [];
    this.duration = this.voiced = this.silence = 0;
    this.active = false;
  }

  push(frame: Float32Array, rate: number, interrupting: boolean) {
    const seconds = frame.length / rate;
    let energy = 0;
    for (const sample of frame) energy += sample * sample;
    const loud = Math.sqrt(energy / frame.length) > (interrupting ? 0.055 : 0.018);
    this.frames.push(frame.slice());
    this.duration += seconds;
    if (!this.active && this.duration > 0.45) {
      this.duration -= this.frames.shift()!.length / rate;
    }
    if (loud) {
      this.voiced += seconds;
      this.silence = 0;
    } else {
      this.silence += seconds;
      if (!this.active && this.silence > 0.09) this.voiced = 0;
    }
    if (!this.active && this.voiced >= (interrupting ? 0.19 : 0.12)) {
      this.active = true;
      return 'start';
    }
    if (!this.active) return;
    if (this.duration >= 30) {
      this.reset();
      return 'timeout';
    }
    if (this.silence >= 0.95) {
      const frames = this.frames;
      const enough = this.voiced >= 0.22;
      this.reset();
      return enough ? wav(frames, rate) : 'noise';
    }
  }
}

function wav(frames: Float32Array[], rate: number) {
  const size = frames.reduce((n, f) => n + f.length * 2, 0);
  const data = new DataView(new ArrayBuffer(44 + size));
  function tag(offset: number, s: string) {
    for (let i = 0; i < s.length; i++) data.setUint8(offset + i, s.charCodeAt(i));
  }
  tag(0, 'RIFF');
  data.setUint32(4, size + 36, true);
  tag(8, 'WAVEfmt ');
  data.setUint32(16, 16, true);
  data.setUint16(20, 1, true);
  data.setUint16(22, 1, true);
  data.setUint32(24, rate, true);
  data.setUint32(28, rate * 2, true);
  data.setUint16(32, 2, true);
  data.setUint16(34, 16, true);
  tag(36, 'data');
  data.setUint32(40, size, true);
  let offset = 44;
  for (const frame of frames) {
    for (const sample of frame) {
      data.setInt16(offset, Math.max(-1, Math.min(1, sample)) * 32767, true);
      offset += 2;
    }
  }
  return new Blob([data.buffer], { type: 'audio/wav' });
}

export function voiceIntent(text: string) {
  const normalized = text.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
  if (/^(?:(?:jarvis|daniela) )?(?:termina la conversación|terminar conversación|deja de escuchar|stop listening|end conversation)$/.test(normalized)) return 'stop';
  // A microphone cannot establish who spoke an approval code.
  if (/\p{N}{6}/u.test(normalized) ||
      /^(?:(?:yo|i) )?(?:autorizo|autorizad[oa]|apruebo|confirmo|authori[sz]e|approve|confirm)\b/.test(normalized)) return 'manual';
  return 'chat';
}
