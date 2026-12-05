const AGENT_URL = '/chat';

/**
 * Обработать сообщение абонента. Асинхронный генератор событий (см. выше).
 * @param {{message: string, history: Array<{role: string, content: string}>, token: string}} ctx
 */
export async function* runAgent(ctx) {
  yield* remoteAgent(ctx);
}

/**
 * Бонус «агент сам замечает проблему»: вызывается при открытии главного экрана.
 * Верните null или { title, text, message } — на главной появится плашка,
 * кнопка которой откроет чат и отправит message от имени абонента.
 */
export async function proactiveHint({ profile, token }) {
  if (AGENT_URL) {
    try {
      const r = await fetch(AGENT_URL.replace(/\/$/, '') + '/proactive', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: '{}',
      });
      if (r.ok) return (await r.json()) || null;
    } catch (e) { /* необязательный метод */ }
  }
  return null;
}

// --- удалённый агент: SSE или JSON ---
async function* remoteAgent({ message, history, token }) {
  const r = await fetch(AGENT_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream, application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ message, history }),
  });
  if (!r.ok) throw new Error(`Агент ответил ${r.status}`);
  const ctype = r.headers.get('content-type') || '';
  if (!ctype.includes('text/event-stream') || !r.body) {
    const data = await r.json();
    for (const ev of data.events || []) yield ev;
    return;
  }
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const parts = buf.split('\n\n');
    buf = parts.pop();
    for (const chunk of parts) {
      const data = chunk.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trim()).join('\n');
      if (!data || data === '[DONE]') continue;
      try { yield JSON.parse(data); } catch (e) { /* пропускаем битую строку */ }
    }
  }
}
