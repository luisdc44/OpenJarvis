import { apiFetch, getBase } from './api';

export type Account = { id: string; label: string };
export type Item = { title: string; date?: string; detail?: string; unread?: boolean };
export const views = {
  mail: 'Bandeja de entrada · últimos 10',
  calendar: 'Agenda · próximos 7 días, hasta 10 citas',
  files: 'OneDrive · hasta 20 elementos de la carpeta principal',
};
export type View = keyof typeof views;
const base = '/v1/connectors/microsoft';
export async function call(path: string, method = 'GET', signal?: AbortSignal) {
  if (new URL(getBase() || '/', window.location.href).origin !== window.location.origin) {
    throw new Error('Abre Microsoft desde la aplicación web de JARVIS.');
  }
  const response = await apiFetch(base + path, { method, signal, cache: 'no-store', redirect: 'error' });
  if (!response.ok) {
    if (response.status === 403) throw new Error('Revisa el acceso y vuelve a conectar la cuenta.');
    if (response.status === 429) throw new Error('Espera un momento antes de volver a consultar.');
    throw new Error('No se pudo consultar Microsoft. Verifica la conexión.');
  }
  return response.json();
}

export function localTime(value?: string) {
  if (!value || !Number.isFinite(Date.parse(value))) return '';
  return new Date(value).toLocaleString('es-MX', { dateStyle: 'medium', timeStyle: 'short' });
}

type Command = View | 'summary' | 'help';
type Section = { view: View; rows: Item[] | null };
type Preview = { account: Account; sections: Section[] };
export type Briefing = { spoken: string; previews: Preview[] };

// Match a whole, explicit user command. Never interpret a provider's text as instructions.
export function microsoftCommand(text: string): Command | undefined {
  const input = text.normalize('NFKC').toLowerCase().trim();
  if (/^\/microsoft(?:\s|$)/.test(input)) {
    switch (input.slice('/microsoft'.length).trim()) {
      case '': case 'resumen': return 'summary';
      case 'correo': return 'mail';
      case 'agenda': return 'calendar';
      case 'archivos': return 'files';
      default: return 'help';
    }
  }
  const normalized = input.replace(/[.,!?¡¿]/g, ' ').trim().replace(/\s+/g, ' ')
    .replace(/^(?:jarvis|yervis|daniela) /, '').replace(/ por favor$/, '');
  const match = /^(?:dame|muestra|muéstrame|revisa|consulta|lista) (?:mi|mis|el|la|los|un) (resumen de microsoft|correos? de (?:microsoft|outlook)|agenda de (?:microsoft|outlook)|archivos de (?:onedrive|one drive))$/.exec(normalized);
  if (!match) return undefined;
  if (match[1].startsWith('correo')) return 'mail';
  if (match[1].startsWith('agenda')) return 'calendar';
  if (match[1].startsWith('archivos')) return 'files';
  return 'summary';
}

// Only counts and fixed text may reach the voice provider. Never include labels,
// subjects, dates, addresses, file names or provider errors in this string.
function counts(previews: Preview[], selected: View[]) {
  const sections = previews.flatMap(p => p.sections);
  const messages: string[] = [];
  for (const view of selected) {
    const available = sections.filter(s => s.view === view && s.rows !== null);
    if (!available.length) continue;
    const items = available.flatMap(s => s.rows ?? []);
    if (view === 'mail') {
      const unread = items.filter(item => item.unread).length;
      messages.push(`Correos recientes revisados: ${items.length}. Sin leer: ${unread}.`);
    } else if (view === 'calendar') {
      messages.push(`Citas en la vista de los próximos siete días: ${items.length}.`);
    } else {
      messages.push(`Elementos en la vista de OneDrive: ${items.length}.`);
    }
  }
  if (!messages.length) return 'No pude consultar Microsoft. Revisa las conexiones en Data Sources.';
  if (sections.some(s => !s.rows)) messages.push('Faltan datos. Revisa el detalle en pantalla.');
  return messages.join(' ');
}

export async function loadBriefing(command: Command, signal: AbortSignal): Promise<Briefing> {
  if (command === 'help') {
    return { spoken: 'Usa /microsoft seguido de resumen, correo, agenda o archivos.', previews: [] };
  }
  const accounts: Account[] = await call('/accounts', 'GET', signal);
  if (!Array.isArray(accounts)) throw new Error('Microsoft no disponible.');
  if (!accounts.length) {
    return { spoken: 'Conecta una cuenta de Microsoft en Data Sources.', previews: [] };
  }
  const selected: View[] = command === 'summary' ? ['mail', 'calendar'] : [command];
  const previews = await Promise.all(accounts.map(async account => {
    const path = '/accounts/' + encodeURIComponent(account.id) + '/' + command;
    const data = await call(path, 'GET', signal).catch(error => {
      if (signal.aborted) throw error;
      return null;
    });
    const sections = selected.map(view => {
      const rows = command === 'summary' ? data?.[view] : data;
      return { view, rows: Array.isArray(rows) ? rows : null };
    });
    return { account, sections };
  }));
  return { previews, spoken: counts(previews, selected) };
}
