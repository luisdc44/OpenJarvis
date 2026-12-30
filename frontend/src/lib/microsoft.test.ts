import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiFetch, getBase } from './api';
import { loadBriefing, microsoftCommand } from './microsoft';

vi.mock('./api', () => ({ apiFetch: vi.fn(), getBase: vi.fn() }));
const fetch = vi.mocked(apiFetch);
const origin = 'https://app.example.org';
const accounts = ['a', 'b', 'c', 'd'].map(id => ({ id, label: id + '@example.org' }));
const row = { title: 'Private title', detail: 'Private sender', unread: true };

beforeEach(() => {
  vi.stubGlobal('window', { location: new URL(origin) });
  vi.mocked(getBase).mockReturnValue(origin);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

describe('Microsoft commands', () => {
  it('accepts explicit typed and transcribed requests', () => {
    expect(microsoftCommand('/microsoft')).toBe('summary');
    expect(microsoftCommand('Jarvis, dame mi resumen de Microsoft.')).toBe('summary');
    expect(microsoftCommand('Yervis, revisa mis correos de Outlook')).toBe('mail');
    expect(microsoftCommand('Consulta mi agenda de Microsoft, por favor.')).toBe('calendar');
    expect(microsoftCommand('Daniela, lista mis archivos de One Drive')).toBe('files');
    expect(microsoftCommand('/microsoft correo')).toBe('mail');
    expect(microsoftCommand('/microsoft agenda')).toBe('calendar');
    expect(microsoftCommand('/microsoft archivos')).toBe('files');
  });

  it('ignores mentions, quotes and compound instructions', () => {
    expect(microsoftCommand('¿Qué es Microsoft?')).toBeUndefined();
    expect(microsoftCommand('Traduce: revisa mis correos de Outlook')).toBeUndefined();
    expect(microsoftCommand('Consulta mi agenda de Microsoft y envíala')).toBeUndefined();
    expect(microsoftCommand('Revisa mi agenda')).toBeUndefined();
  });

  it('keeps unsupported slash commands local without requesting data', async () => {
    expect(microsoftCommand('/microsoft enviar')).toBe('help');
    await loadBriefing('help', new AbortController().signal);
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe('private previews', () => {
  it('separates four accounts and speaks only counts from successful sections', async () => {
    fetch.mockResolvedValueOnce(Response.json(accounts))
      .mockResolvedValueOnce(Response.json({ mail: [row], calendar: [row] }))
      .mockResolvedValueOnce(Response.json({ mail: [{ ...row, unread: false }], calendar: null }))
      .mockResolvedValueOnce(new Response('private error', { status: 403 }))
      .mockResolvedValueOnce(Response.json({ mail: [], calendar: [] }));
    const { signal } = new AbortController();
    const { spoken, previews } = await loadBriefing('summary', signal);
    expect(fetch).toHaveBeenCalledTimes(5);
    accounts.forEach(({ id }, index) => {
      expect(fetch).toHaveBeenCalledWith('/v1/connectors/microsoft/accounts/' + id + '/summary',
        { method: 'GET', cache: 'no-store', redirect: 'error', signal });
      expect(previews[index].account.id).toBe(id);
    });
    expect(previews[0].sections[0].rows).toEqual([row]);
    expect(previews[1].sections[1].rows).toBeNull();
    expect(previews[2].sections[0].rows).toBeNull();
    expect(previews[3].sections[0].rows).toEqual([]);
    expect(spoken).toContain('Correos recientes revisados: 2. Sin leer: 1');
    expect(spoken).toContain('siete días: 1');
    expect(spoken).toContain('Faltan datos');
    expect(spoken).not.toMatch(/private|example.org/i);
  });

  it('only requests the specified service', async () => {
    fetch.mockResolvedValueOnce(Response.json(accounts.slice(0, 1)))
      .mockResolvedValueOnce(Response.json([row]));
    const { spoken } = await loadBriefing('files', new AbortController().signal);
    expect(fetch.mock.calls.map(c => c[0])).toEqual([
      '/v1/connectors/microsoft/accounts', '/v1/connectors/microsoft/accounts/a/files',
    ]);
    expect(spoken).toBe('Elementos en la vista de OneDrive: 1.');
  });

  it('distinguishes no connections from a service failure', async () => {
    fetch.mockResolvedValueOnce(Response.json([]))
      .mockResolvedValueOnce(Response.json(accounts.slice(0, 1)))
      .mockRejectedValueOnce(new Error('private error'));
    const { signal } = new AbortController();
    expect((await loadBriefing('mail', signal)).spoken).toContain('Conecta una cuenta');
    expect((await loadBriefing('mail', signal)).spoken).toContain('No pude consultar');
  });

  it('rejects remote origins and propagates a cancelled session', async () => {
    vi.mocked(getBase).mockReturnValueOnce('https://different.example.org');
    const controller = new AbortController();
    await expect(loadBriefing('mail', controller.signal)).rejects.toThrow('aplicación web');
    expect(fetch).not.toHaveBeenCalled();
    fetch.mockResolvedValueOnce(Response.json(accounts.slice(0, 1))).mockImplementationOnce(async () => {
      controller.abort();
      throw controller.signal.reason;
    });
    await expect(loadBriefing('mail', controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  });
});
