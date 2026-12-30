import { useEffect, useState } from 'react';
import { apiFetch, getBase } from '../lib/api';

type Account = { id: string; label: string };
type Item = { title: string; date?: string; detail?: string; unread?: boolean };
const views = {
  mail: 'Bandeja de entrada · últimos 10',
  calendar: 'Agenda · próximos 7 días, hasta 10 citas',
  files: 'OneDrive · hasta 20 elementos de la carpeta principal',
};
type View = keyof typeof views;
const base = '/v1/connectors/microsoft';
const button = 'rounded-lg border px-3 py-2 text-sm cursor-pointer disabled:opacity-50';
const style = { borderColor: 'var(--color-border)' };

async function call(path: string, method = 'GET', signal?: AbortSignal) {
  const response = await apiFetch(base + path, { method, signal, cache: 'no-store' });
  if (!response.ok) {
    if (response.status === 403) throw new Error('Revisa el acceso y vuelve a conectar la cuenta.');
    if (response.status === 429) throw new Error('Espera un momento antes de volver a consultar.');
    throw new Error('No se pudo consultar Microsoft. Verifica la conexión.');
  }
  return response.json();
}

function localTime(value?: string) {
  if (!value || !Number.isFinite(Date.parse(value))) return '';
  return new Date(value).toLocaleString('es-MX', { dateStyle: 'medium', timeStyle: 'short' });
}

export function MicrosoftAccounts() {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [preview, setPreview] = useState<{ id: string; view: View; rows: Item[] } | null>(null);

  useEffect(() => {
    // The authorization binding is an HTTP-only cookie on the web app origin.
    if (new URL(getBase() || '/', window.location.href).origin !== window.location.origin) return;
    const controller = new AbortController();
    const result = new URLSearchParams(window.location.search).get('microsoft');
    call('/accounts', 'GET', controller.signal).then(rows => {
      if (!Array.isArray(rows) || controller.signal.aborted) return;
      setAccounts(rows);
      if (result === 'error') setNotice('No se completó la autorización. Puedes volver a intentarlo.');
      if (result === 'ok' && rows.length) setNotice('Revisa que la cuenta correcta aparezca en la lista.');
    }).catch(() => {
      // Older/disabled backends don't have this endpoint.
      if (result && !controller.signal.aborted) {
        setAccounts([]);
        setNotice('No se pudo verificar la conexión. Revisa tu sesión de JARVIS.');
      }
    });
    return () => controller.abort();
  }, []);

  if (!accounts) return null;

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setPreview(null);
    setNotice('');
    try { await action(); }
    catch (error) { setNotice(error instanceof Error ? error.message : 'Inténtalo de nuevo.'); }
    finally { setBusy(false); }
  };
  const connect = () => run(async () => {
    const { url } = await call('/oauth/start', 'POST');
    const login = new URL(url);
    if (login.origin !== 'https://login.microsoftonline.com' ||
        login.pathname !== '/common/oauth2/v2.0/authorize') {
      throw new Error('Dirección de Microsoft no válida.');
    }
    window.location.assign(login.href);
  });
  const read = (id: string, view: View) => run(async () => {
    const rows = await call('/accounts/' + encodeURIComponent(id) + '/' + view);
    setPreview({ id, view, rows });
  });
  const remove = (account: Account) => {
    if (!window.confirm('¿Desconectar ' + account.label + ' de JARVIS? Esto elimina la conexión local.')) return;
    void run(async () => {
      await call('/accounts/' + encodeURIComponent(account.id), 'DELETE');
      setAccounts(accounts.filter(a => a.id !== account.id));
      setNotice('Conexión local eliminada. Puedes revocar el permiso también en Microsoft.');
    });
  };

  return (
    <section className="mb-6 rounded-2xl border p-4" style={{ ...style, color: 'var(--color-text)' }}>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h2 className="font-semibold">Microsoft · Solo lectura</h2>
        <button type="button" className={button} style={{ ...style, color: 'var(--color-accent)' }}
          onClick={connect} disabled={busy}>Conectar cuenta</button>
      </div>
      <p className="my-2 text-sm" style={{ color: 'var(--color-text-secondary)' }}>
        Autoriza cada cuenta por separado. Las vistas previas se consultan al momento y quedan fuera del chat.
      </p>
      <p role="status" className="text-sm">{busy ? 'Consultando…' : notice}</p>
      {accounts.map(account => (
        <div key={account.id} className="border-t py-3" style={style}>
          <div className="flex justify-between items-center gap-2 flex-wrap mb-2">
            <strong className="break-all text-sm">{account.label}</strong>
            <button type="button" className="text-xs underline cursor-pointer" disabled={busy}
              onClick={() => remove(account)}>Desconectar</button>
          </div>
          <div className="flex gap-2 flex-wrap">
            {(Object.keys(views) as View[]).map(view => (
              <button type="button" className={button} style={style} key={view} disabled={busy}
                onClick={() => read(account.id, view)}>
                {{ mail: 'Correo', calendar: 'Agenda', files: 'OneDrive' }[view]}
              </button>
            ))}
          </div>
          {preview?.id === account.id && (
            <div className="pt-4 text-sm" aria-live="polite">
              <div className="flex justify-between gap-2">
                <strong>{views[preview.view]}</strong>
                <button type="button" className="underline cursor-pointer" onClick={() => setPreview(null)}>Ocultar</button>
              </div>
              {!preview.rows.length && <p className="mt-2">Sin resultados en esta vista.</p>}
              <ul className="max-h-80 overflow-auto">
                {preview.rows.map((row, i) => (
                  <li key={i} className="py-2 break-words">
                    <p>{row.unread && <strong>Sin leer · </strong>}{row.title}</p>
                    <p className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                      {[row.detail, localTime(row.date)].filter(Boolean).join(' · ')}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      ))}
    </section>
  );
}
