import { useCallback, useEffect, useRef, useState } from 'react';
import { loadBriefing, localTime, views, type Briefing } from '../../lib/microsoft';

export function useMicrosoftBriefing(chat: string | null, model: string | null) {
  const [briefing, setBriefing] = useState<Briefing | null>(null);
  const pending = useRef<AbortController | null>(null);

  const clear = useCallback(() => {
    pending.current?.abort();
    pending.current = null;
    setBriefing(null);
  }, []);

  useEffect(() => {
    document.addEventListener('visibilitychange', clear);
    window.addEventListener('pagehide', clear);
    return () => {
      document.removeEventListener('visibilitychange', clear);
      window.removeEventListener('pagehide', clear);
      clear();
    };
  }, [chat, model, clear]);

  const show = useCallback(async (command: Parameters<typeof loadBriefing>[0], session?: AbortSignal) => {
    if (session?.aborted) return;
    clear();
    const controller = new AbortController();
    pending.current = controller;
    session?.addEventListener('abort', clear);
    setBriefing({ spoken: 'Consultando Microsoft…', previews: [] });
    try {
      const result = await loadBriefing(command, controller.signal).catch(() => ({
        spoken: 'No pude consultar Microsoft. Revisa la conexión en Data Sources.',
        previews: [],
      }));
      if (controller.signal.aborted) return;
      setBriefing(result);
      return result.spoken;
    } finally {
      session?.removeEventListener('abort', clear);
      if (pending.current === controller) pending.current = null;
    }
  }, [clear]);

  return { briefing, clear, show };
}

export function MicrosoftBriefing({ data, close }: { data: Briefing; close: () => void }) {
  return (
    <section className="mb-2 rounded-xl border p-3 text-sm ph-no-capture"
      style={{ borderColor: 'var(--color-border)', color: 'var(--color-text)' }}>
      <div className="flex items-center justify-between">
        <strong>Microsoft · Vista temporal</strong>
        <button type="button" className="cursor-pointer underline px-2 py-1" onClick={close}>Cerrar</button>
      </div>
      <div className="max-h-[28dvh] overflow-y-auto break-words">
        <p role="status" className="mb-1">{data.spoken}</p>
        {data.previews.map(({ account, sections }) => (
          <details key={account.id} open={data.previews.length === 1} className="py-1">
            <summary className="cursor-pointer py-1">
              <bdi>{account.label}</bdi>
              <span className="block text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                {sections.map(({ view, rows }) => {
                  const title = { mail: 'Correo', calendar: 'Agenda', files: 'OneDrive' }[view];
                  if (!rows) return title + ' no disponible';
                  return view === 'mail'
                    ? `${rows.filter(r => r.unread).length} sin leer de ${rows.length} recientes`
                    : `${title} · ${rows.length} en la vista`;
                }).join(' · ')}
              </span>
            </summary>
            {sections.map(({ view, rows }) => (
              <div key={view} className="py-1">
                <strong>{views[view]}</strong>
                {!rows ? <p>Consulta no disponible. Revisa Data Sources.</p>
                  : !rows.length ? <p>Sin resultados en esta vista.</p>
                  : <ul>{rows.map((row, i) => (
                    <li key={i} className="py-1">
                      {row.unread && <strong>Sin leer · </strong>}<bdi>{row.title}</bdi>
                      <div className="text-xs"><bdi>{row.detail}</bdi> {localTime(row.date)}</div>
                    </li>
                  ))}</ul>}
              </div>
            ))}
          </details>
        ))}
      </div>
    </section>
  );
}
