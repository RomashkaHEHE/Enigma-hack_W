import React, { useState, useEffect, useRef, useCallback } from 'react';
import { runAgent, isDebug } from '../agent';
import { getToken, handoff, withToken } from '../stand';
import { IconBack, IconBot, IconSend, IconCopy, IconCheck } from '../icons';
import Hourglass from '../components/Hourglass';
import ServiceSheet from '../components/ServiceSheet';
import TopUpSheet from '../components/TopUpSheet';

const SUGGESTED = ['Не работает интернет', 'Почему списались деньги?', 'Сколько у меня осталось ГБ?'];
const now = () => new Date().toLocaleTimeString('ru', { hour: '2-digit', minute: '2-digit' });
let seq = 0;
const nid = () => `${Date.now()}-${seq++}`;

// **жирный** и [текст](https://…) без HTML-инъекций
function renderInline(text, keyBase) {
  const nodes = [];
  const re = /\*\*(.+?)\*\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;
  let last = 0; let m; let i = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) nodes.push(text.slice(last, m.index));
    if (m[1] !== undefined) nodes.push(<strong key={`${keyBase}-${i}`}>{m[1]}</strong>);
    else if (m[2] !== undefined) nodes.push(<code key={`${keyBase}-${i}`}>{m[2]}</code>);
    else nodes.push(<a key={`${keyBase}-${i}`} href={withToken(m[4])} target="_blank" rel="noopener noreferrer">{m[3]}</a>);
    last = re.lastIndex; i++;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}
// Разбор хода агента (режим отладки): событие meta → компактная сводка + раскрывающиеся детали
const ms = (v) => (v === null || v === undefined ? '—' : `${Math.round(v)} мс`);
const rub = (v) => `${Number(v || 0).toFixed(4)} ₽`;
function DebugTrace({ meta }) {
  const calls = meta.llm_calls || [];
  const stand = meta.stand_calls || [];
  const head = [
    meta.label && `${meta.label}${meta.dialog ? ` · ${meta.dialog}` : ''}${meta.act ? ` · ${meta.act}` : ''}`,
    meta.stage && `${meta.stage}${meta.confidence !== null && meta.confidence !== undefined ? ` ${Number(meta.confidence).toFixed(2)}` : ''}`,
    meta.route, meta.handler, `${calls.length} LLM`, ms(meta.total_ms), rub(meta.cost_rub),
  ].filter(Boolean).join(' · ');
  return (
    <details className="debug-trace">
      <summary>🔧 {head}</summary>
      <div className="debug-grid">
        <span>Метка / тема</span><b>{meta.label} / {meta.topic}</b>
        <span>Кто решил</span><b>{meta.stage}{meta.model ? ` (${meta.model})` : ''}</b>
        <span>Правила видят</span><b>{(meta.rule_candidates || []).join(', ') || '—'}</b>
        <span>Сценарий</span><b>{meta.handler || '—'} → {meta.route}</b>
        {meta.act && <><span>Вид реплики</span><b>{meta.act} ({meta.act_source})</b></>}
        {meta.injection && <><span>Атака</span><b>да, флаг от {meta.injection_source}</b></>}
        {meta.llm_flags && meta.llm_flags.injection && !meta.injection && <><span>Флаг модели</span><b>атака — отклонён кодом</b></>}
        {meta.offtopic_part && <><span>Посторонняя часть</span><b>да</b></>}
        {meta.diag_reason && <><span>Диагностика</span><b>причина {meta.diag_reason}{meta.diag_amount ? `, ${meta.diag_amount} ₽` : ''}</b></>}
        {(meta.checked || []).length > 0 && <><span>Проверено</span><b>{meta.checked.join('; ')}</b></>}
        {(meta.notes || []).length > 0 && <><span>Заметки</span><b>{meta.notes.join('; ')}</b></>}
        {(meta.guard_rejections || []).length > 0 && <><span>Guard отклонил</span><b>{meta.guard_rejections.join(', ')}</b></>}
        <span>История</span><b>{meta.history_turns} реплик</b>
        <span>Первое событие</span><b>{ms(meta.first_event_ms)}</b>
        <span>Токены / цена</span><b>{meta.tokens} / {rub(meta.cost_rub)}</b>
        {meta.error && <><span>Ошибка</span><b>{meta.error}</b></>}
      </div>
      {calls.length > 0 && (
        <div className="debug-sec">
          <div className="debug-sub">Вызовы модели</div>
          {calls.map((c, i) => (
            <div key={i} className="debug-call">
              <div>{c.purpose} · {c.model} · {ms(c.ms)} · {c.prompt_tokens}+{c.completion_tokens} ток. · {rub(c.cost_rub)}
                {!c.ok && ' · ошибка'}{c.rejected && ` · guard: ${c.rejected}`}</div>
              {c.output && <code>{c.output}</code>}
            </div>
          ))}
        </div>
      )}
      {stand.length > 0 && (
        <div className="debug-sec">
          <div className="debug-sub">Вызовы стенда</div>
          {stand.map((c, i) => <div key={i} className="debug-call">{c.path} · {c.status} · {ms(c.ms)}{c.attempts > 1 ? ` · попыток ${c.attempts}` : ''}</div>)}
        </div>
      )}
      {(meta.timeline || []).length > 0 && (
        <div className="debug-sec">
          <div className="debug-sub">Лента событий</div>
          {meta.timeline.map((e, i) => <div key={i} className="debug-call">{ms(e.ms)} · {e.type} · {e.what}</div>)}
        </div>
      )}
    </details>
  );
}

const formatText = (t) => String(t || '').split('\n').map((line, i) => <p key={i}>{renderInline(line, i)}</p>);

// Текст сообщения для истории, которую получает агент.
const asHistoryText = (m) => m.text
  || (m.card ? [m.card.title, ...(m.card.rows || []).map((r) => `${r.label}: ${r.value}`)].filter(Boolean).join('\n') : '');

export default function ChatScreen({ seed, onConsumeSeed, onBack, onProfileChanged }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState(false);    // ждём первое событие от агента
  const [persona, setPersona] = useState('assistant');
  const [topUp, setTopUp] = useState(null);         // кнопка пополнения { kind: 'topup', amount }
  const [sheet, setSheet] = useState(null);         // кнопка услуги, для которой открыт диалог подтверждения
  const [copiedId, setCopiedId] = useState(null);
  const messagesRef = useRef(messages);
  messagesRef.current = messages;
  const endRef = useRef(null);
  const seeded = useRef(false);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }); }, [messages, waiting]);

  const push = (m) => setMessages((prev) => [...prev, { id: nid(), time: now(), ...m }]);
  const patch = (id, fn) => setMessages((prev) => prev.map((m) => (m.id === id ? fn(m) : m)));

  const doHandoff = async (ev) => {
    const question = ev.question || messagesRef.current.find((m) => m.role === 'user')?.text || '';
    try {
      const r = await handoff({ summary: ev.summary || '', question, checked: ev.checked || null, intent: ev.intent || null });
      setPersona('operator');
      push({ role: 'assistant', system: true, text: `${r.message} Номер обращения: **${r.ticket_id}**.` });
    } catch (e) {
      push({ role: 'assistant', error: true, text: `Не удалось передать оператору: ${e.message}` });
    }
  };

  const send = useCallback(async (raw) => {
    const text = (raw !== undefined ? raw : input).trim();
    if (!text || busy) return;
    setInput('');
    const history = messagesRef.current
      .filter((m) => !m.steps && !m.system && !m.debug && (m.role === 'user' || m.role === 'assistant'))
      .map((m) => ({ role: m.role, content: asHistoryText(m) }))
      .filter((m) => m.content);
    push({ role: 'user', text });

    if (persona === 'operator') {
      push({ role: 'assistant', system: true, text: 'Чат в тестовом режиме: здесь вам ответил бы оператор.' });
      return;
    }

    setBusy(true);
    setWaiting(true);
    let stepsId = null;
    const closeSteps = () => { if (stepsId) patch(stepsId, (m) => ({ ...m, done: true })); };
    try {
      for await (const ev of runAgent({ message: text, history, token: getToken() })) {
        setWaiting(false);
        if (!ev || !ev.type) continue;
        if (ev.type === 'status') {
          if (!stepsId) {
            stepsId = nid();
            setMessages((prev) => [...prev, { id: stepsId, role: 'assistant', steps: [ev.label], time: now() }]);
          } else {
            patch(stepsId, (m) => ({ ...m, steps: [...m.steps, ev.label] }));
          }
        } else if (ev.type === 'message') {
          closeSteps();
          push({ role: 'assistant', text: ev.text, buttons: ev.buttons });
        } else if (ev.type === 'card') {
          closeSteps();
          push({ role: 'assistant', card: { title: ev.title, rows: ev.rows || [] }, buttons: ev.buttons });
        } else if (ev.type === 'handoff') {
          closeSteps();
          await doHandoff(ev);
        } else if (ev.type === 'error') {
          closeSteps();
          push({ role: 'assistant', error: true, text: ev.text });
        } else if (ev.type === 'meta' && isDebug()) {
          push({ role: 'assistant', debug: ev });
        }
      }
    } catch (e) {
      push({ role: 'assistant', error: true, text: `Агент недоступен: ${e.message}` });
    } finally {
      closeSteps();
      setWaiting(false);
      setBusy(false);
    }
  }, [input, busy, persona]);

  useEffect(() => {
    if (seed && !seeded.current) {
      seeded.current = true;
      send(seed);
      onConsumeSeed?.();
    }
  }, [seed, send, onConsumeSeed]);

  const onButton = (b) => {
    if (b.kind === 'reply') send(b.text || b.label);
    else if (b.kind === 'link' && b.url) window.open(withToken(b.url), '_blank', 'noopener');
    else if (b.kind === 'topup') setTopUp(b);
    else if (b.kind === 'service') setSheet(b);
    else if (b.kind === 'handoff') doHandoff(b);
  };

  const onServiceDone = (r) => {
    setSheet(null);
    push({ role: 'assistant', system: true, text: `✅ ${r.message}` });
    onProfileChanged?.();
  };

  const copy = (m) => {
    navigator.clipboard?.writeText(asHistoryText(m)).catch(() => {});
    setCopiedId(m.id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  const clear = () => { setMessages([]); setPersona('assistant'); setInput(''); };

  return (
    <>
      <div className="conv">
        <button className="conv-back" onClick={onBack} aria-label="Назад"><IconBack /></button>
        <div className="conv-av">
          <img src={`${process.env.PUBLIC_URL}/${persona === 'operator' ? 'operator.jpg' : 'assistent.jpg'}`} alt="" />
        </div>
        <div className="conv-meta">
          <div className="conv-name">{persona === 'operator' ? 'Оператор поддержки' : 'Виртуальный ассистент'}</div>
          <div className="conv-status online">● {persona === 'operator' ? 'Оператор в курсе вашего вопроса' : 'Онлайн'}</div>
        </div>
        {messages.length > 0 && <button className="conv-clear" onClick={clear}>Очистить</button>}
      </div>

      <div className="screen-body chat-body">
        {messages.length === 0 && !waiting && (
          <div className="chat-empty">
            <div className="chat-empty-ic"><IconBot /></div>
            <div>
              <div className="chat-empty-tt">Чем помочь?</div>
              <div className="chat-empty-sub">Опишите проблему со связью, интернетом или списанием — разберёмся вместе</div>
            </div>
            <div className="chips">
              {SUGGESTED.map((s) => <button key={s} className="chip" onClick={() => send(s)}>{s}</button>)}
            </div>
          </div>
        )}

        {messages.map((m) => {
          if (m.debug) return <DebugTrace key={m.id} meta={m.debug} />;
          if (m.steps) {
            return (
              <div key={m.id} className="diag-steps">
                {m.steps.map((label, i) => {
                  const active = !m.done && i === m.steps.length - 1;
                  return (
                    <div key={i} className={'diag-step' + (active ? '' : ' done')}>
                      {active ? <Hourglass /> : <span className="tick">✓</span>}<span>{label}</span>
                    </div>
                  );
                })}
              </div>
            );
          }
          const isUser = m.role === 'user';
          return (
            <React.Fragment key={m.id}>
              <div className={'msg ' + (isUser ? 'out' : 'in') + (m.error ? ' err' : '') + (m.system ? ' sys' : '')}>
                {m.card ? (
                  <div className="kv-card">
                    {m.card.title && <div className="kv-title">{m.card.title}</div>}
                    {m.card.rows.map((r, i) => (
                      <div key={i} className="kv-row"><span>{r.label}</span><b>{r.value}</b></div>
                    ))}
                  </div>
                ) : formatText(m.text)}
                {m.buttons && m.buttons.length > 0 && (
                  <div className="msg-actions-row">
                    {m.buttons.map((b, i) => (
                      <button key={i} className={'msg-action-btn' + (i > 0 ? ' secondary' : '')}
                        disabled={busy && b.kind !== 'link'} onClick={() => onButton(b)}>
                        {b.label}
                      </button>
                    ))}
                  </div>
                )}
                <span className="t">{m.time}</span>
              </div>
              {!isUser && !m.system && (
                <div className="msg-actions">
                  <button className={'msg-action' + (copiedId === m.id ? ' done' : '')} onClick={() => copy(m)}>
                    {copiedId === m.id ? <IconCheck /> : <IconCopy />}
                    {copiedId === m.id ? 'Скопировано' : 'Копировать'}
                  </button>
                </div>
              )}
            </React.Fragment>
          );
        })}

        {waiting && <div className="typing"><span /><span /><span /></div>}
        <div ref={endRef} />
      </div>

      <div className="inputbar">
        <input type="text" value={input} onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && send()} placeholder="Задайте свой вопрос" />
        <button className="send-btn" disabled={!input.trim() || busy} onClick={() => send()} aria-label="Отправить">
          <IconSend />
        </button>
      </div>

      {topUp && <TopUpSheet amount={topUp.amount} onClose={() => setTopUp(null)}
        onDone={() => { setTopUp(null); push({ role: 'assistant', system: true, text: 'Если вы оплатили на странице оплаты, баланс уже обновился.' }); onProfileChanged?.(); }} />}
      {sheet && <ServiceSheet button={sheet} onDone={onServiceDone} onClose={() => setSheet(null)} />}
    </>
  );
}
