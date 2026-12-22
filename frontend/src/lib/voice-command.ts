// Only intercept a complete command, never a mention in a longer message.
export function replyVoiceCommand(input: string): string | undefined {
  const normalized = input.toLowerCase().replace(/[.,!?¡¿]/g, '').trim().replace(/\s+/g, ' ');
  const match = normalized.match(
    /^(?:(?:jarvis|daniela) )?(?:cambia a|cambia la voz a|activa|switch to|use) (?:la voz (?:de )?)?(jarvis|daniela|masculina|femenina|male voice|female voice)(?: por favor| please)?$/,
  );
  if (!match) return undefined;
  return ['jarvis', 'masculina', 'male voice'].includes(match[1]) ? 'jarvis' : 'daniela';
}
