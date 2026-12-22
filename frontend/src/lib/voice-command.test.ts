import { expect, test } from 'vitest';
import { replyVoiceCommand } from './voice-command';

test('accepts complete voice commands only', () => {
  expect(replyVoiceCommand('Jarvis, cambia a Daniela.')).toBe('daniela');
  expect(replyVoiceCommand('Daniela, activa la voz de Jarvis')).toBe('jarvis');
  expect(replyVoiceCommand('Switch to Daniela please')).toBe('daniela');
  expect(replyVoiceCommand('Activa la voz masculina')).toBe('jarvis');
  expect(replyVoiceCommand('Cambia a Daniela y manda un correo')).toBeUndefined();
});
