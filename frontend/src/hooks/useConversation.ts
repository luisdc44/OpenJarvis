import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { transcribeAudio } from '../lib/api';
import { useAppStore } from '../lib/store';
import { useTtsStore } from '../lib/tts';
import { VoiceTurn, voiceIntent } from '../lib/voice-turn';
import { stripThinkTags } from '../lib/message-text';

type Send = (spoken: string, signal: AbortSignal) =>
  Promise<{ id: string; content: string } | undefined>;

export function useConversation(send: Send) {
  const [phase, setPhase] = useState('');
  const [interruptible, setInterruptible] = useState(false);
  const end = useRef<(() => void) | null>(null);
  const sendRef = useRef(send);
  useEffect(() => { sendRef.current = send; }, [send]);
  useEffect(() => () => end.current?.(), []);

  async function start() {
    if (end.current) return;
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) {
      toast.error('Este navegador no permite usar el micrófono aquí.');
      return;
    }
    const app = useAppStore.getState();
    const session = new AbortController();
    const { signal } = session;
    let context: AudioContext | undefined;
    let stream: MediaStream | undefined;
    let processor: ScriptProcessorNode | undefined;
    let busy = true;
    let mutedUntil = 0;
    let idleTimer: ReturnType<typeof setTimeout>;
    let unsubscribe = () => {};
    let watchPlayback = () => {};
    const turn = new VoiceTurn();
    function stop() {
      if (signal.aborted) return;
      session.abort();
      clearTimeout(idleTimer);
      unsubscribe();
      watchPlayback();
      document.removeEventListener('visibilitychange', hide);
      window.removeEventListener('pagehide', stop);
      if (processor) {
        processor.onaudioprocess = null;
        processor.disconnect();
      }
      stream?.getTracks().forEach(track => track.stop());
      void context?.close().catch(() => {});
      turn.reset();
      useTtsStore.getState().stop();
      end.current = null;
      setPhase('');
    }
    function hide() { if (document.hidden) stop(); }
    function fail(message: string) {
      if (signal.aborted) return;
      stop();
      toast.error(message);
    }
    function listen() {
      turn.reset();
      busy = false;
      mutedUntil = performance.now() + 300;
      setPhase('Escuchando');
      clearTimeout(idleTimer);
      idleTimer = setTimeout(stop, 90000);
    }
    async function submit(blob: Blob) {
      busy = true;
      clearTimeout(idleTimer);
      setPhase('Transcribiendo');
      try {
        const result = await transcribeAudio(blob, 'turn.wav', { signal });
        if (signal.aborted) return;
        const text = result.text.trim();
        if (!text) return listen();
        const intent = voiceIntent(text);
        if (intent === 'stop') return stop();
        if (intent === 'manual') return fail('Escriba la autorización manualmente.');
        setPhase('Pensando');
        const reply = await sendRef.current(text, signal);
        if (signal.aborted) return;
        if (!reply) return listen();
        const spoken = stripThinkTags(reply.content).trim();
        if (!spoken) return listen();
        if (/\d{6}/u.test(spoken)) return fail('Revisa el código en el chat.');
        setPhase('Preparando voz');
        busy = false;
        await useTtsStore.getState().speak(reply.id, spoken, context);
        if (!signal.aborted && useTtsStore.getState().state === 'idle' && !busy) listen();
      } catch {
        fail('Se detuvo la conversación. Comprueba la transcripción y el chat.');
      }
    }
    end.current = stop;
    document.addEventListener('visibilitychange', hide);
    window.addEventListener('pagehide', stop);
    setPhase('Conectando');
    useTtsStore.getState().stop();
    try {
      context = new AudioContext();
      await context.resume();
      if (signal.aborted) return;
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
      });
      if (signal.aborted) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      stream.getTracks().forEach(track => track.addEventListener('ended', stop));
      await useTtsStore.getState().ensureHealth();
      if (signal.aborted) return;
      if (!useTtsStore.getState().available) return fail('Voz de respuesta no disponible.');
      if (useAppStore.getState().activeId !== app.activeId ||
          useAppStore.getState().selectedModel !== app.selectedModel) return stop();
      const chat = app.activeId ?? app.createConversation(app.selectedModel);
      unsubscribe = useAppStore.subscribe(s => {
        if (s.activeId !== chat || s.selectedModel !== app.selectedModel ||
            !s.settings.speechEnabled || !s.settings.voiceOutputEnabled) stop();
      });
      watchPlayback = useTtsStore.subscribe((s, prev) => {
        if (s.state === 'speaking') setPhase('Hablando');
        if (s.state !== 'idle' || prev.state === 'idle') return;
        if (s.error) return fail('No se pudo reproducir la respuesta. Prueba el altavoz manual.');
        if (!busy) listen();
      });
      // Keep samples local. The output buffer remains silent to avoid monitoring.
      const source = context.createMediaStreamSource(stream);
      processor = context.createScriptProcessor(2048, 1, 1);
      processor.onaudioprocess = event => {
        if (busy || signal.aborted || performance.now() < mutedUntil) return;
        const tts = useTtsStore.getState();
        const playing = tts.state !== 'idle';
        if (playing && !interruptible) return;
        const buffer = event.inputBuffer;
        const result = turn.push(buffer.getChannelData(0), buffer.sampleRate, playing);
        if (result === 'start') {
          if (playing) {
            // Keep the beginning of the interruption through the synchronous stop.
            busy = true;
            tts.stop();
            busy = false;
          }
          setPhase('Te escucho…');
        } else if (result === 'timeout') {
          fail('Límite de 30 segundos. Turno descartado.');
        } else if (result === 'noise') {
          listen();
        } else if (result instanceof Blob) {
          void submit(result);
        }
      };
      source.connect(processor);
      processor.connect(context.destination);
      listen();
    } catch {
      fail('No se pudo iniciar la conversación. Revisa el permiso del micrófono.');
    }
  }
  return { phase, start, stop: () => end.current?.(), interruptible, setInterruptible };
}
