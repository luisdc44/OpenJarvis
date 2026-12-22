import { test, expect } from 'vitest';
import { VoiceTurn, voiceIntent } from './voice-turn';

function feed(turn: VoiceTurn, blocks: number, level: number, playing = false) {
  const events = [];
  for (let i = 0; i < blocks; i++) {
    const event = turn.push(new Float32Array(800).fill(level), 16000, playing);
    if (event) events.push(event);
  }
  return events;
}

test('ignores idle, isolated clicks and low playback leakage', () => {
  const turn = new VoiceTurn();
  expect(feed(turn, 500, 0)).toEqual([]);
  expect(feed(turn, 1, 0.2)).toEqual([]);
  expect(feed(turn, 30, 0)).toEqual([]);
  expect(feed(turn, 30, 0.035, true)).toEqual([]);
  expect(feed(turn, 6, 0.1, true)).toEqual(['start']);
});

test('short pauses stay in one turn and silence produces one WAV', async () => {
  const turn = new VoiceTurn();
  expect(feed(turn, 8, 0.05)).toEqual(['start']);
  expect(feed(turn, 8, 0)).toEqual([]);
  expect(feed(turn, 8, 0.05)).toEqual([]);
  const events = feed(turn, 60, 0);
  expect(events.length).toBe(1);
  const wav = new DataView(await (events[0] as Blob).arrayBuffer());
  expect(wav.getUint32(24, true)).toBe(16000);
  expect(wav.getUint32(40, true)).toBe(wav.byteLength - 44);
});

test('discard continuous noise and incomplete turns', () => {
  const turn = new VoiceTurn();
  expect(feed(turn, 602, 0.1)).toEqual(['start', 'timeout']);
  turn.reset();
  expect(feed(turn, 50, 0)).toEqual([]);
});

test('stop commands and spoken approvals stay out of chat', () => {
  expect(voiceIntent('Jarvis, deja de escuchar.')).toBe('stop');
  expect(voiceIntent('End conversation!')).toBe('stop');
  expect(voiceIntent('Yo autorizo 123456')).toBe('manual');
  expect(voiceIntent('I approve 123 456')).toBe('manual');
  expect(voiceIntent('¿Qué recuerdas de mí?')).toBe('chat');
});
