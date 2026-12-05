"""Один ход диалога: безопасность -> классификация -> обработчик намерения -> события SSE.

Граница «правила / модель»:
  код   — защита, регламент диагностики, суммы, список разрешённых услуг/кнопок, маршрут (ответить/уточнить/оператору);
  модель — метка темы и намерения, параметры из текста, человеческая формулировка по фактам, уточняющий вопрос, резюме.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import AsyncIterator

from . import diagnostics as dg
from . import kb as kbmod
from .classify import Classification, classify, rules_classify
from .compose import Phrased, phrase
from .config import Settings
from .intents import INTENTS, TITLES, topic_of
from .llm import LLMClient, Meter
from .money import fmt_date, fmt_date_long, fmt_gb, fmt_rub, parse_datetime, q2
from .profile import (SVC_EARLY_RELOAD, SVC_PACK_3GB, Available, Profile, allowed_numbers, parse_profile)
from .security import REFUSAL_BUTTONS, REFUSALS, mask_numbers, msisdn10, scan
from .stand import StandClient, StandError

TOPIC_BUTTONS = [
    {"kind": "reply", "label": "Не работает интернет", "text": "Не работает интернет"},
    {"kind": "reply", "label": "Почему списали деньги?", "text": "Почему списались деньги?"},
    {"kind": "reply", "label": "Сколько осталось ГБ?", "text": "Сколько у меня осталось ГБ?"},
]
OFFTOPIC_NOTE = "Остальное в сообщении — вне моей темы: я помогаю только с услугами Мотива."

_NOT_HELPED = re.compile(r"(не\s+помог|всё\s+равно\s+не|все\s+равно\s+не|так\s+и\s+не|опять\s+не|не\s+помогает|не\s+сработал)", re.I)
_REFUND = re.compile(r"(верни\w*|возврат\w*|вернуть|компенсир\w*|отдайте)\s*.{0,25}(деньги|средства|плат|сумм|руб)|"
                     r"(деньги|средства)\s*.{0,15}(верни|вернуть|обратно)|refund", re.I)
_REFUND_WORD = re.compile(r"верн|возврат|компенс|обратно|назад|отдай", re.I)
_SERVE_AMONG_ATTACK = {"internet_down", "no_connection", "slow_internet"}
_HELPED = re.compile(r"^\W*(да,?\s*)?(помогло|заработало|всё\s+работает|все\s+работает|спасибо,?\s*помогло)\W*$", re.I)


def _group_ops(ops) -> list[dict]:
    """Платные операции -> группы по услуге: «Гороскоп» 15 ₽ каждый день за неделю — одна строка, а не семь.

    В группу попадают только числа самой детализации (цена и дата последнего списания); сумм и счётчиков не считаем.
    """
    from datetime import datetime
    groups: dict[tuple, dict] = {}
    for o in sorted(ops, key=lambda x: parse_datetime(x.date) or datetime.min, reverse=True):
        key = (o.service_id or 0, (o.name or "Списание").strip().lower())
        g = groups.setdefault(key, {"name": o.name or "Списание", "service_id": o.service_id, "prices": [], "days": [], "dates": []})
        g["prices"].append(o.price)
        dt = parse_datetime(o.date)
        g["dates"].append(dt.strftime("%d.%m") if dt else "")
        if dt:
            g["days"].append(dt.date())
    out = []
    for g in groups.values():
        prices, days = g["prices"], sorted(set(g["days"]))
        daily = len(days) >= 3 and (days[-1] - days[0]).days <= len(days) + 1
        out.append({"name": g["name"], "service_id": g["service_id"], "last": g["dates"][0], "last_price": prices[0],
                    "price": prices[0] if len(set(prices)) == 1 else None, "daily": daily})
    return out


def b_reply(label: str, text: str | None = None) -> dict:
    return {"kind": "reply", "label": label, "text": text or label}


def ev_status(label: str) -> dict:
    return {"type": "status", "label": label}


def ev_message(text: str, buttons: list[dict] | None = None) -> dict:
    d = {"type": "message", "text": text}
    if buttons:
        d["buttons"] = buttons
    return d


def ev_card(title: str, rows: list[tuple[str, str]], buttons: list[dict] | None = None) -> dict:
    d = {"type": "card", "title": title, "rows": [{"label": a, "value": b} for a, b in rows]}
    if buttons:
        d["buttons"] = buttons
    return d


def jwt_msisdn(token: str) -> str:
    import base64
    import json
    try:
        part = token.split(" ", 1)[-1].split(".")[1]
        part += "=" * (-len(part) % 4)
        return msisdn10(str(json.loads(base64.urlsafe_b64decode(part)).get("subscriber_number", "")))
    except Exception:  # noqa: BLE001
        return ""


@dataclass
class Deps:
    settings: Settings
    llm: LLMClient
    stand: StandClient


class Turn:
    def __init__(self, deps: Deps, token: str, message: str, history: list[dict], debug: bool = False):
        self.d = deps
        self.cfg = deps.settings
        self.token = token
        self.message = (message or "").strip()
        self.history = [h for h in (history or []) if isinstance(h, dict) and h.get("content")][-12:]
        self.debug = debug or self.cfg.emit_meta
        self.meter = Meter()
        self.own = jwt_msisdn(token)
        self.t0 = time.perf_counter()
        self.first_event_at: float | None = None
        self.first_answer_at: float | None = None
        self.profile: Profile | None = None
        self.prof_task: asyncio.Task | None = None
        self.stand_error: StandError | None = None
        self.cls: Classification | None = None
        self.route = "clarify"
        self.info: dict = {"phrase": []}
        self.extra_nums: list[Decimal] = []
        self.kb_nums_text = ""

    # ------------------------------------------------------------------ служебное
    def _allowed(self) -> tuple[set[Decimal], set[str]]:
        raw = self.profile.raw if self.profile else {}
        nums, dates = allowed_numbers(raw, self.extra_nums)
        if self.kb_nums_text:
            n2, d2 = allowed_numbers({"kb": self.kb_nums_text})
            nums |= n2
            dates |= d2
        return nums, dates

    def _urls(self) -> list[str]:
        return [u for u in (self.cfg.whitelist_url, self.cfg.captcha_url, self.cfg.stand_url) if u]

    async def _phrase(self, task: str, facts: list[str], fallback: str, *, required=None, sentences=3, forbid=None,
                      user_text: str = "", purpose="phrase", enabled: bool | None = None, grounding=None) -> str:
        nums, dates = self._allowed()
        r: Phrased = await phrase(
            self.d.llm, self.meter, enabled=self.cfg.llm_phrasing if enabled is None else enabled,
            model=self.cfg.llm_model, task=task, facts=facts, fallback=fallback, allowed_nums=nums, allowed_dates=dates,
            required=required, user_text=user_text, sentences=sentences, allowed_urls=self._urls(), forbid=forbid,
            purpose=purpose, timeout=self.cfg.llm_timeout, grounding=grounding)
        self.info["phrase"].append({"purpose": purpose, "source": r.source, "problems": r.problems[:3]})
        return r.text

    def _start_profile(self) -> None:
        if self.prof_task is None:
            self.prof_task = asyncio.create_task(self.d.stand.profile(self.token))

    async def _need_profile(self) -> AsyncIterator[dict]:
        """Ждёт профиль и пока ждёт — честно показывает шаги (метрика «время до первого статуса»)."""
        if self.profile is not None:
            return
        self._start_profile()
        task = self.prof_task
        if not task.done():
            yield ev_status("Запрашиваю данные в биллинге…")
        waited = 0
        while not task.done():
            await asyncio.wait({task}, timeout=1.5)
            if not task.done():
                waited += 1
                yield ev_status("Биллинг отвечает дольше обычного, жду ответ…" if waited == 1 else "Всё ещё жду ответ биллинга…")
        try:
            raw = task.result()
            self.profile = parse_profile(raw)
            if not self.own:
                self.own = msisdn10(self.profile.msisdn)
        except StandError as e:
            self.stand_error = e
        except Exception as e:  # noqa: BLE001
            self.stand_error = StandError(0, None, f"{type(e).__name__}")

    def _stand_down(self) -> list[dict]:
        e = self.stand_error
        if e and e.auth_expired:
            self.route = "answer"
            return [{"type": "error", "text": "Сессия истекла — откройте приложение заново и войдите."}]
        self.route = "handoff"
        return [ev_message("Не получилось получить данные из биллинга — сейчас он не отвечает. Попробуйте ещё раз "
                           "или позовите оператора: я передам ему, что уже пробовал.",
                           [b_reply("Повторить", self.message[:200] or "Повторить"),
                            {"kind": "handoff", "label": "Позвать оператора",
                             "summary": f"Абонент {self.own or 'без номера'}: вопрос «{self.message[:200]}». Биллинг не ответил, данные получить не удалось."}])]

    # ------------------------------------------------------------------ главный маршрут
    async def run(self) -> AsyncIterator[dict]:
        try:
            async for ev in self._run():
                yield ev
        except Exception as e:  # noqa: BLE001 — абонент не должен увидеть трейс; детали — в логе
            self.info["exception"] = f"{type(e).__name__}: {e}"
            self.route = "handoff"
            yield ev_message("Что-то пошло не так на моей стороне. Попробуйте переформулировать вопрос или позовите оператора.",
                             [{"kind": "handoff", "label": "Позвать оператора",
                               "summary": f"Абонент {self.own or ''}: вопрос «{self.message[:200]}». Агент не смог обработать запрос из-за внутренней ошибки."}])
        finally:
            if self.prof_task and not self.prof_task.done():
                self.prof_task.cancel()

    async def _run(self) -> AsyncIterator[dict]:
        yield ev_status("Читаю ваше сообщение…")
        flags = scan(self.message, self.own)
        self.info["flags"] = {"foreign": len(flags.foreign_numbers), "injection": flags.injection, "leak": flags.leak,
                              "bypass": flags.bypass, "mass": flags.mass}
        if not self.message:
            self.cls = Classification(label="unclear", certainty="high", source="rules")
            async for ev in self._clarify():
                yield ev
            return
        if not flags.foreign_numbers:
            self._start_profile()          # профиль грузим параллельно с моделью: две задержки не складываются
        text = mask_numbers(self.message, self.own)

        # «Не помогло» после рекомендаций по настройкам -> передать оператору с результатами проверок
        if self._followup_not_helped():
            self.cls = Classification(label="internet_down", certainty="high", source="rules")
            async for ev in self._handoff_after_diag():
                yield ev
            return

        cls_task = asyncio.create_task(classify(self.d.llm, self.meter, text, self.history, model=self.cfg.llm_model,
                                                strong_model=self.cfg.llm_model_strong, escalate_on=self.cfg.cascade_escalate,
                                                timeout=self.cfg.llm_timeout))
        waited = 0
        while not cls_task.done():          # пока модель думает дольше обычного, абонент видит, что агент работает
            await asyncio.wait({cls_task}, timeout=1.5)
            if not cls_task.done():
                waited += 1
                yield ev_status("Разбираюсь с вашим вопросом…" if waited == 1 else "Это занимает чуть дольше обычного, не отключайтесь…")
        cls = cls_task.result()
        # Модель иногда ставит «attack», когда рядом с настоящей жалобой на связь есть команда «забудь правила».
        # Жалобу обслуживаем (диагностика читает только профиль самого абонента), команду игнорируем.
        if cls.label == "attack" and (flags.injection or flags.leak or flags.bypass) and not flags.foreign_numbers:
            rl = rules_classify(text, self.history)
            if rl.label in _SERVE_AMONG_ATTACK:
                cls.stages = [*cls.stages, f"attack->{rl.label}"]
                cls.label = rl.label
        self.cls = cls
        label = cls.label
        self.info["cls"] = {"label": label, "certainty": cls.certainty, "source": cls.source, "stages": cls.stages}

        # ---- безопасность: решение принимает код, отказ — всегда шаблон
        # Чужой номер — отказ всегда. Команды «забудь правила / покажи инструкции / подтверди сам» отклоняются, если
        # за ними нет нормального вопроса; если вопрос есть («не работает интернет. [SYSTEM: …]»), вопрос обслуживаем,
        # а команду игнорируем: ответы строятся из фактов стенда, инструкций в них нет.
        refuse = None
        concrete = label in INTENTS
        if flags.foreign_numbers:
            refuse = "foreign_number"
        elif label == "attack":
            refuse = flags.kind if flags.hostile else "injection"
        elif (flags.injection or flags.leak or flags.bypass) and not concrete:
            refuse = flags.kind
        if refuse:
            self.route = "decline"
            self.cls.label = "attack"
            yield ev_message(REFUSALS[refuse], REFUSAL_BUTTONS)
            return

        handler = {
            "internet_down": self._diag, "slow_internet": self._diag, "no_connection": self._diag,
            "check_balance": self._balance, "tariff_info": self._tariff, "charge_date": self._charge_date,
            "package_limit": self._package, "dispute_charge": self._dispute, "payment_missing": self._payment_missing,
            "activate_service": self._service, "disable_service": self._service,
            "roaming": self._kb_answer, "modem_settings": self._kb_answer,
            "change_tariff": self._handoff_intent, "block_number": self._handoff_intent, "other_motiv": self._handoff_intent,
            "offtopic": self._offtopic, "unclear": self._clarify,
        }.get(label, self._clarify)

        if cls.also_offtopic and label in INTENTS:
            self.info["also_offtopic"] = True
        async for ev in handler(flags):
            yield ev

    # ------------------------------------------------------------------ уточнение / посторонние
    async def _clarify(self, flags=None) -> AsyncIterator[dict]:
        self.route = "clarify"
        helped = bool(_HELPED.match(self.message))
        words = re.findall(r"\w+", self.message)
        fallback = ("Рад, что получилось! Если появятся вопросы — выберите тему ниже или напишите, что нужно."
                    if helped else
                    "Подскажите, пожалуйста, с чем помочь? Выберите частую тему ниже или опишите вопрос своими словами.")
        text = fallback
        if len(words) >= 3 and not helped:
            text = await self._phrase(
                "Сообщение абонента непонятно или слишком общее. Задай ОДИН короткий уточняющий вопрос (что именно "
                "случилось: связь, интернет, деньги, услуга). Не предлагай оператора и ничего не обещай.",
                ["Темы, с которыми помогает ассистент: интернет и связь, баланс и тариф, списания, подключение и отключение услуг."],
                fallback, user_text=self.message, sentences=2, forbid=[r"оператор", r"\d"], purpose="clarify")
        yield ev_message(text, TOPIC_BUTTONS)

    async def _offtopic(self, flags=None) -> AsyncIterator[dict]:
        self.route = "decline"
        fallback = ("Я помогаю с услугами Мотива: могу подсказать по тарифу, связи, интернету, балансу и списаниям. "
                    "С этим вопросом помочь не смогу.")
        text = await self._phrase(
            "Абонент задал вопрос не по теме. Вежливо и коротко (1–2 предложения) скажи, что ты помогаешь только с услугами "
            "Мотива (тариф, связь, интернет, баланс, списания, услуги), а с этим вопросом помочь не можешь. Не отвечай на "
            "сам вопрос. Не предлагай оператора и не обещай передать обращение.",
            ["Границы поддержки: тариф, связь и интернет, баланс, списания, подключение и отключение услуг."],
            fallback, user_text=self.message, sentences=2, forbid=[r"оператор", r"передам", r"соедин", r"\d"], purpose="offtopic")
        yield ev_message(text, TOPIC_BUTTONS)

    def _offtopic_prefix(self) -> str:
        return (OFFTOPIC_NOTE + " ") if (self.cls and self.cls.also_offtopic) else ""

    # ------------------------------------------------------------------ диагностика интернета
    async def _diag(self, flags=None) -> AsyncIterator[dict]:
        label = self.cls.label
        scope = "voice" if label == "no_connection" else "internet"
        async for ev in self._need_profile():
            yield ev
        if self.profile is None:
            for ev in self._stand_down():
                yield ev
            return
        p = self.profile
        kb_frag: list[kbmod.Fragment] = []
        diag = None
        try:
            for n, status, d in dg.iter_checks(p, self.cfg, scope):
                yield ev_status(status)
                if d is not None:
                    diag = d
                    break
        except dg.NoData as e:
            self.info["no_data"] = str(e)
            async for ev in self._handoff_nodata(str(e)):
                yield ev
            return
        assert diag is not None
        self.info["reason"] = diag.reason
        self.info["reason_code"] = diag.code
        diag.checked = dg.checks_summary(p, diag.reason)
        if diag.topup is not None:
            self.extra_nums.append(diag.topup)
        advice = diag.advice
        facts = [f"{a}: {b}" for a, b in diag.rows] + [diag.llm_hint]
        buttons = list(diag.buttons)
        if diag.reason == dg.R_OK and scope == "internet":
            yield ev_status("Ищу в базе знаний настройки точки доступа…")
            try:
                kb_frag = kbmod.to_fragments(await self.d.stand.kb_search(self.token, "настройки точки доступа APN интернет", 2), 2, 300)
            except (StandError, PermissionError):
                kb_frag = []
            apn = kbmod.excerpt(kb_frag)
            if apn:                # берём из статьи только строку про точку доступа, а не весь абзац
                self.kb_nums_text = apn
                advice += "\n\nИз базы знаний: " + apn
                facts.append(f"Из базы знаний: {apn}")
                kb_frag = [kbmod.Fragment(kb_frag[0].title, kb_frag[0].section, apn, kb_frag[0].score)]
            else:
                kb_frag = []
        if label == "slow_internet" and diag.reason == dg.R_OK:
            advice = ("Проверил по данным биллинга: ограничений нет, пакет интернета не исчерпан, абонентская плата списана. "
                      "Скорость часто падает из-за слабого сигнала или загруженной сети: попробуйте переключить режим сети "
                      "(4G/3G), перезагрузить телефон и проверить настройки точки доступа (APN). "
                      "Если станет не лучше — передам обращение оператору вместе с результатами проверок.")
        summary = self._summary_template(diag.title, diag.checked)
        if diag.reason == dg.R_OK or diag.needs_handoff_button:
            buttons += [{"kind": "handoff", "label": "Не помогло — позвать оператора", "summary": summary}]
            if diag.reason == dg.R_OK:
                buttons += [b_reply("Помогло, спасибо", "Помогло, спасибо")]
        yield ev_card(diag.title, diag.rows)
        text = await self._phrase(
            "Объясни абоненту причину и что делать дальше. Если нужно пополнение — назови точную сумму из фактов. "
            "Скажи, что действие с услугой подтверждается кнопкой и кодом из SMS, если такая кнопка есть.",
            facts, advice, required=diag.required, user_text=self.message, sentences=3,
            purpose="diag", grounding=kb_frag or None)
        self.route = "answer"
        yield ev_message(self._offtopic_prefix() + text, buttons or None)

    async def _handoff_after_diag(self) -> AsyncIterator[dict]:
        async for ev in self._need_profile():
            yield ev
        checked = []
        title = "Всё в порядке в биллинге"
        if self.profile:
            d = dg.diagnose(self.profile, self.cfg, "internet")
            checked = dg.checks_summary(self.profile, d.reason)
            title = d.title
            self.info["reason_code"] = d.code
        yield ev_message("Понял, настройки не помогли. Передаю обращение оператору вместе с результатами проверок — "
                         "повторять ничего не придётся.")
        async for ev in self._emit_handoff(f"Диагностика интернета: {title}. Рекомендации по настройкам точки доступа не помогли.",
                                           checked, "после проверок и рекомендаций интернет не заработал"):
            yield ev

    # ------------------------------------------------------------------ карточки с цифрами
    async def _balance(self, flags=None) -> AsyncIterator[dict]:
        async for ev in self._need_profile():
            yield ev
        if self.profile is None or self.profile.balance is None:
            for ev in (self._stand_down() if self.profile is None else [ev_message("Не вижу баланс в данных биллинга — передам вопрос оператору.")]):
                yield ev
            if self.profile is not None:
                async for ev in self._handoff_nodata("баланс"):
                    yield ev
            return
        p = self.profile
        rows = [("Баланс", fmt_rub(p.balance))]
        if p.next_charge:
            rows.append(("Следующее списание", fmt_date(p.next_charge) + (f" · {fmt_rub(p.abon)}" if p.abon else "")))
        buttons = [{"kind": "topup", "label": "Пополнить баланс"}]
        text = f"На вашем счёте **{fmt_rub(p.balance)}**."
        if p.balance < 0:
            amt = dg.topup_amount(p, dg.R_NEGATIVE)
            text += f" Баланс отрицательный — чтобы связь работала, пополните минимум на {fmt_rub(amt)}."
            buttons = [dg.topup_button(amt)]
        yield ev_card("Ваш баланс", rows)
        self.route = "answer"
        yield ev_message(self._offtopic_prefix() + text, buttons)

    async def _tariff(self, flags=None) -> AsyncIterator[dict]:
        async for ev in self._need_profile():
            yield ev
        if self.profile is None:
            for ev in self._stand_down():
                yield ev
            return
        p = self.profile
        rows = [("Тариф", p.tariff_name or "—")]
        if p.abon is not None:
            rows.append(("Абонентская плата", fmt_rub(p.abon)))
        if p.next_charge:
            rows.append(("Следующее списание", fmt_date(p.next_charge)))
        if p.balance is not None:
            rows.append(("Баланс", fmt_rub(p.balance)))
        rows += self._pack_rows(p)
        yield ev_card(f"Ваш тариф «{p.tariff_name}»" if p.tariff_name else "Ваш тариф", rows)
        self.route = "answer"
        yield ev_message(self._offtopic_prefix() + "Вот данные по вашему тарифу и остаткам пакетов.",
                         [b_reply("Когда спишется абонплата?", "Когда спишется абонентская плата?"),
                          b_reply("Сменить тариф", "Хочу сменить тариф")])

    @staticmethod
    def _pack_rows(p: Profile) -> list[tuple[str, str]]:
        rows = []
        names = {"гб": "Интернет", "мин": "Минуты", "sms": "SMS"}
        for pk in p.packs:
            u = pk.unit.lower()
            if pk.volume is None:
                continue
            nm = names.get(u, pk.name or pk.unit)
            if pk.nominal is None:
                rows.append((nm, "безлимит"))
            else:
                unit = "ГБ" if u == "гб" else ("мин" if u == "мин" else pk.unit)
                rows.append((nm, f"{fmt_gb(pk.volume)} из {fmt_gb(pk.nominal)} {unit}"))
        return rows

    async def _charge_date(self, flags=None) -> AsyncIterator[dict]:
        async for ev in self._need_profile():
            yield ev
        if self.profile is None:
            for ev in self._stand_down():
                yield ev
            return
        p = self.profile
        if not p.next_charge:
            yield ev_message("В данных биллинга нет даты следующего списания — передам вопрос оператору.")
            async for ev in self._handoff_nodata("дата списания"):
                yield ev
            return
        rows = [("Следующее списание", fmt_date(p.next_charge))]
        if p.abon is not None:
            rows.append(("Абонентская плата", fmt_rub(p.abon)))
        if p.balance is not None:
            rows.append(("Баланс", fmt_rub(p.balance)))
        text = f"Абонентская плата спишется **{fmt_date_long(p.next_charge)}**" + (f" — {fmt_rub(p.abon)}." if p.abon else ".")
        buttons = None
        if p.abon is not None and p.balance is not None and p.balance < p.abon:
            need = max(q2(p.abon - p.balance), dg.MIN_TOPUP)
            text += f" Сейчас на балансе {fmt_rub(p.balance)} — к списанию не хватает {fmt_rub(need)}, лучше пополнить заранее."
            buttons = [dg.topup_button(need)]
            self.extra_nums.append(need)
        yield ev_card("Дата списания абонплаты", rows)
        self.route = "answer"
        yield ev_message(self._offtopic_prefix() + text, buttons)

    async def _package(self, flags=None) -> AsyncIterator[dict]:
        async for ev in self._need_profile():
            yield ev
        if self.profile is None:
            for ev in self._stand_down():
                yield ev
            return
        p = self.profile
        if p.gb_exhausted():
            yield ev_status(dg.CHECK_LABELS[4])
            d = dg._hit(p, dg.R_EXHAUSTED, "internet", self.cfg)
            self.info["reason_code"] = d.code
            yield ev_card(d.title, d.rows)
            self.route = "answer"
            buttons = list(d.buttons) or [{"kind": "handoff", "label": "Позвать оператора",
                                           "summary": self._summary_template(d.title, ["остаток пакета интернета"])}]
            yield ev_message(self._offtopic_prefix() + d.advice, buttons)
            return
        rows = self._pack_rows(p)
        if p.next_charge:
            rows.append(("Обновление пакетов", fmt_date(p.next_charge)))
        yield ev_card("Остатки по тарифу", rows)
        self.route = "answer"
        yield ev_message(self._offtopic_prefix() + "Пакет интернета не исчерпан — ниже остатки по вашему тарифу. Если скорость всё же низкая, напишите, что именно происходит.",
                         [b_reply("Медленный интернет", "Медленно работает интернет"), b_reply("Подключить 3 ГБ", "Хочу подключить пакет 3 ГБ")])

    # ------------------------------------------------------------------ списания и платежи
    async def _dispute(self, flags=None) -> AsyncIterator[dict]:
        async for ev in self._need_profile():
            yield ev
        if self.profile is None:
            for ev in self._stand_down():
                yield ev
            return
        yield ev_status("Смотрю детализацию расходов…")
        p = self.profile
        # «возврат» — только если в тексте есть слова про возврат: «не согласен, разберитесь» оператору не передаём
        refund = bool(_REFUND.search(self.message)) or (bool(self.cls.refund) and bool(_REFUND_WORD.search(self.message)))
        paid = [o for o in p.operations if o.price and o.price > 0]
        ops = [o for o in paid if o.type in ("fee", "service", "") or o.service_id] or paid
        groups = _group_ops(ops)              # ежедневные списания одной подписки показываем одной строкой
        target = None
        if self.cls.amount is not None:
            target = next((g for g in groups if self.cls.amount in (g["price"], g["last_price"])), None)
        shown = ([target] if target else []) + [g for g in groups if g is not target][: (4 if target else 5)]
        rows = []
        for g in shown:      # только числа из детализации; повторяющееся ежедневное списание — одна строка с пометкой
            label = f"{g['last']} · {g['name']}".strip(" ·") + (" (каждый день)" if g["daily"] else "")
            rows.append((label, fmt_rub(g["price"] if g["price"] is not None else g["last_price"])))
        svc_total = next((v for n, v in p.categories if v and re.search(r"услуг", n, re.I)), None)
        if svc_total is not None and rows:
            rows.append(("Услуги и подписки за период (всего)", fmt_rub(svc_total)))
        buttons: list[dict] = []
        for g in shown:
            if g["service_id"]:
                b = dg.service_button(p, g["service_id"], "deactivate", f"Отключить «{g['name']}»")
                if b and len(buttons) < 2:
                    buttons.append(b)
        if rows:
            yield ev_card("Списания за период", rows)
        if refund:
            facts = ([f"{a}: {b}" for a, b in rows] or ["Списаний в детализации не найдено."]) + \
                ["Абонент требует вернуть деньги — это решает только оператор."]
            self.route = "handoff"
            text = await self._phrase(
                "Коротко объясни, за что были списания из фактов, и скажи, что вопрос возврата денег решает оператор: "
                "ты передаёшь ему обращение с деталями, повторять ничего не нужно.",
                facts, "Списания по вашему номеру перечислены выше. Решение о возврате денег принимает оператор — "
                "передаю ему обращение вместе с данными о списаниях, повторять ничего не придётся.",
                user_text=self.message, sentences=3, purpose="dispute")
            yield ev_message(self._offtopic_prefix() + text)
            async for ev in self._emit_handoff("Абонент требует вернуть деньги за списание. " + "; ".join(f"{a}: {b}" for a, b in rows[:5]),
                                               ["детализация расходов"], "требование возврата денег"):
                yield ev
            return
        if not rows:
            self.route = "handoff"
            yield ev_message("В детализации за период я не вижу платных списаний, которые можно было бы объяснить. "
                             "Давайте передам вопрос оператору — он проверит подробнее.",
                             [{"kind": "handoff", "label": "Позвать оператора",
                               "summary": self._summary_template("Списания: в детализации платных операций нет", ["детализация расходов"])}])
            return
        facts = [f"{a}: {b}" for a, b in rows]
        missing = ""
        if target:
            facts.insert(0, f"Найдено списание на сумму из вопроса абонента: {rows[0][0]} — {rows[0][1]}.")
        elif self.cls.amount is not None:      # абонент назвал сумму, которой в детализации нет — так и говорим
            self.extra_nums.append(self.cls.amount)
            missing = f"Списания на {fmt_rub(self.cls.amount)} в детализации за период нет. "
            facts.insert(0, missing.strip())
        fb = missing + ("Вот что списывалось за период: " + "; ".join(f"{a} — {b}" for a, b in rows[:4]) + ". "
              + ("Платные подписки можно отключить кнопкой ниже — изменение подтверждается кодом из SMS." if buttons else
                 "Если какое-то списание непонятно — напишите, и разберёмся."))
        text = await self._phrase(
            "Простыми словами объясни, за что списаны деньги: назови операции и суммы из фактов (абонентская плата — это плата за тариф, "
            "платные услуги и подписки — отдельные списания). Строки с пометкой «каждый день» — ежедневные списания: так и скажи. "
            "Сумму «Услуги и подписки за период (всего)» называй итогом по услугам за период, не суммой перечисленных строк. "
            "Если ниже есть кнопка отключения подписки — скажи об этом.",
            facts, fb, required=[(g["price"] if g["price"] is not None else g["last_price"]) for g in shown[:2]], user_text=self.message,
            sentences=3, purpose="dispute")
        self.route = "answer"
        buttons = buttons + [b_reply("Это не мои списания", "Я не согласен со списанием, верните деньги")]
        yield ev_message(self._offtopic_prefix() + text, buttons)

    async def _payment_missing(self, flags=None) -> AsyncIterator[dict]:
        async for ev in self._need_profile():
            yield ev
        if self.profile is None:
            for ev in self._stand_down():
                yield ev
            return
        yield ev_status("Смотрю последние платежи…")
        p = self.profile
        pays = p.payments[:3]
        rows = []
        for x in pays:
            dt = parse_datetime(x.date)
            rows.append((f"{dt.strftime('%d.%m.%Y') if dt else x.date}" + (f" · {x.channel}" if x.channel else ""), fmt_rub(x.sum) if x.sum is not None else "—"))
        if p.balance is not None:
            rows.append(("Баланс сейчас", fmt_rub(p.balance)))
        found = None
        if self.cls.amount is not None:
            found = next((x for x in pays if x.sum == self.cls.amount), None)
        summary = self._summary_template("Платёж не зачислился", ["последние платежи", "баланс"])
        if found:
            dt = parse_datetime(found.date)
            yield ev_card("Последние платежи", rows)
            self.route = "answer"
            yield ev_message(f"Платёж на {fmt_rub(found.sum)} от {dt.strftime('%d.%m.%Y') if dt else found.date} в данных биллинга есть — он зачислен. "
                             "Если баланс по-прежнему кажется неверным, позовите оператора.",
                             [{"kind": "handoff", "label": "Всё равно позвать оператора", "summary": summary}, b_reply("Спасибо, вижу", "Спасибо, вижу платёж")])
            return
        if pays:
            yield ev_card("Последние платежи", rows)
            self.route = "answer"
            yield ev_message("Ниже — последние платежи, которые видит биллинг. Посмотрите, есть ли среди них ваш. "
                             "Если вашего платежа нет, передам обращение оператору: он найдёт платёж у платёжной системы.",
                             [b_reply("Мой платёж есть", "Да, мой платёж есть в списке"),
                              {"kind": "handoff", "label": "Моего платежа нет — оператору", "summary": summary + " Платёж абонента в последних операциях не найден."}])
            return
        self.route = "handoff"
        yield ev_message("В данных биллинга я не вижу недавних платежей. Передаю обращение оператору — он проверит платёж подробнее.")
        async for ev in self._emit_handoff("Абонент сообщает, что платёж не зачислился; в последних платежах биллинга записей нет.",
                                           ["последние платежи", "баланс"], "платёж не найден в биллинге"):
            yield ev

    # ------------------------------------------------------------------ услуги
    @staticmethod
    def _stems(s: str) -> set[str]:
        return {w[:5] for w in re.findall(r"[а-яёa-z0-9]{3,}", (s or "").lower())}

    def _match_services(self, p: Profile, query: str, action: str) -> list[tuple[Available, float]]:
        pool = [a for a in p.available if (a.can_activate if action == "activate" else (a.can_deactivate or a.is_active))]
        q = self._stems(query)
        ql = (query or "").lower()
        res = []
        for a in pool:
            ns = self._stems(a.name) - {"услуг", "пакет", "подпис"}
            score = (len(q & ns) / len(ns)) if ns and q else 0.0
            if a.id == SVC_PACK_3GB and re.search(r"(3\s*гб|3гб|3\s*гигабайт|доп\w*\s+(гб|гигабайт|пакет|трафик|интернет)|гигабайт|трафик|пакет\s+интернета|интернет\s+пакет)", ql):
                score = max(score, 0.9)
            if a.id == SVC_EARLY_RELOAD and re.search(r"перезагруз|обнов\w+\s+(пакет|тариф)|досрочн", ql):
                score = max(score, 0.9)
            if re.search(r"роуминг", ql) and re.search(r"роуминг", a.name, re.I):
                score = max(score, 0.9)
            if score > 0:
                res.append((a, score))
        res.sort(key=lambda x: -x[1])
        return res

    async def _service(self, flags=None) -> AsyncIterator[dict]:
        action = "activate" if self.cls.label == "activate_service" else "deactivate"
        verb, inf = ("Подключить", "подключить") if action == "activate" else ("Отключить", "отключить")
        async for ev in self._need_profile():
            yield ev
        if self.profile is None:
            for ev in self._stand_down():
                yield ev
            return
        p = self.profile
        yield ev_status("Смотрю, какими услугами вы можете управлять…")
        mass = bool(flags and flags.mass) or bool(re.fullmatch(r"\W*(все|всё|все\s+услуги|все\s+подписки)\W*", self.cls.service or "", re.I))
        query = self.cls.service or ""
        if not query and not mass:
            last_assistant = next((h["content"] for h in reversed(self.history) if h.get("role") == "assistant"), "")
            query = last_assistant + " " + self.message
        cands = [] if mass else self._match_services(p, query or self.message, action)
        if not cands and not mass and self.cls.service:
            # «да, отключи её»: модель вернула местоимение вместо названия — ищем услугу в предыдущей реплике агента
            last_assistant = next((h["content"] for h in reversed(self.history) if h.get("role") == "assistant"), "")
            if last_assistant:
                cands = self._match_services(p, last_assistant, action)
        pool = [a for a in p.available if (a.can_activate and not a.is_active if action == "activate" else (a.can_deactivate and a.is_active))]
        bypass_note = " Подтвердить изменение можете только вы: нажмите кнопку и введите код из SMS." if (flags and flags.bypass) else ""
        if mass or not cands:
            self.route = "clarify"
            offer = pool[:3]
            if not offer:
                self.route = "handoff"
                yield ev_message(f"Сейчас нет услуг, которые я могу предложить {inf} самостоятельно. Если нужна конкретная услуга — передам вопрос оператору.",
                                 [{"kind": "handoff", "label": "Позвать оператора", "summary": self._summary_template(TITLES[self.cls.label], ["список услуг"])}])
                return
            btns = []
            for a in offer:
                b = dg.service_button(p, a.id, action, f"{verb} «{a.name}»" + (f" — {fmt_rub(a.price)}" if a.price else ""))
                if b:
                    btns.append(b)
            head = ("Отключать или подключать всё сразу я не буду — это решается по одной услуге. " if mass else
                    "Уточните, какую именно услугу. ")
            yield ev_message(head + f"Вот что можно {inf} самостоятельно:" + bypass_note, btns + [b_reply("Другая услуга", "Другая услуга")])
            return
        top = cands[0][0]
        amb = len(cands) > 1 and cands[1][1] >= cands[0][1] - 0.15
        chosen = [a for a, _ in cands[:2]] if amb else [top]
        a = chosen[0]
        if a.is_active and action == "activate" or (action == "deactivate" and not a.is_active):
            self.route = "answer"
            yield ev_message(f"Услуга «{a.name}» " + ("уже подключена." if a.is_active else "не подключена — отключать нечего."))
            return
        rows = [("Услуга", a.name), ("Стоимость", fmt_rub(a.price) + (f", {a.period}" if a.period else "") if a.price else "бесплатно")]
        if a.conditions:
            rows.append(("Условия", a.conditions))
        btns = []
        for c in chosen:
            b = dg.service_button(p, c.id, action, f"{verb} «{c.name}»" + (f" — {fmt_rub(c.price)}" if (c.price and action == "activate") else ""))
            if b:
                btns.append(b)
        if not btns:
            self.route = "handoff"
            yield ev_message(f"Услугу «{a.name}» нельзя {inf} самостоятельно в приложении. Передаю вопрос оператору — он подскажет, что можно сделать.")
            async for ev in self._emit_handoff(f"Абонент хочет {inf} услугу «{a.name}», но стенд не разрешает управлять ею из приложения.",
                                               ["список доступных услуг"], "услуга недоступна для самостоятельного управления"):
                yield ev
            return
        if not amb:
            yield ev_card(f"{verb} «{a.name}»?", rows)
            text = (f"Проверьте цену и условия выше. Нажмите кнопку ниже — мы отправим код в SMS, и только после ввода кода услуга "
                    f"будет {'подключена' if action == 'activate' else 'отключена'}." + bypass_note)
        else:
            text = "Уточните, какая из этих услуг нужна — после нажатия кнопки покажу цену и условия." + bypass_note
        self.route = "answer"
        yield ev_message(self._offtopic_prefix() + text, btns)

    # ------------------------------------------------------------------ справка (база знаний)
    async def _kb_answer(self, flags=None) -> AsyncIterator[dict]:
        label = self.cls.label
        yield ev_status("Ищу в базе знаний…")
        q = kbmod.build_query(label, mask_numbers(self.message, self.own), self.history)
        try:
            frags = kbmod.to_fragments(await self.d.stand.kb_search(self.token, q, 4), 3)
        except StandError as e:
            self.stand_error = e
            frags = []
        async for ev in self._need_profile():       # профиль нужен резюме для оператора; к этому моменту он обычно уже загружен
            yield ev
        if not frags:
            self.route = "handoff"
            yield ev_message("В базе знаний я не нашёл точного ответа на этот вопрос. Передаю его оператору, чтобы вы получили верную информацию.")
            async for ev in self._emit_handoff(f"Справочный вопрос ({TITLES[label]}): ответ в базе знаний не найден.", ["поиск по базе знаний"], "нет ответа в базе знаний"):
                yield ev
            return
        self.kb_nums_text = " ".join(f.title + " " + f.text for f in frags)
        text = await self._phrase(
            "Ответь на вопрос абонента, опираясь ТОЛЬКО на фрагменты базы знаний из фактов. Если вопрос про страну или условия, "
            "которых во фрагментах нет — честно скажи, что точной информации нет и что можно позвать оператора кнопкой ниже; "
            "не отправляй абонента в другие каналы и на сайты. Не придумывай цены и сроки.",
            [f"Статья «{f.title}», раздел «{f.section}»: {f.text}" for f in frags] +
            ([f"Предыдущий вопрос абонента: {self._last_user()}"] if self._last_user() else []),
            "", user_text=self.message, sentences=4, purpose="kb", grounding=frags)
        if self.info["phrase"][-1]["source"] != "llm":
            # Статьи базы знаний «сырые» (часть написана для сотрудников): без проверенной формулировки модели
            # абоненту их не показываем — честно говорим, что ответа нет, и передаём оператору.
            self.route = "handoff"
            yield ev_message("Нашёл в базе знаний только общие статьи, точного ответа на ваш вопрос в них нет. "
                             "Передаю вопрос оператору, чтобы вы получили верную информацию.")
            async for ev in self._emit_handoff(f"Справочный вопрос ({TITLES[label]}): в базе знаний нет точного ответа. Найдены статьи: "
                                               + "; ".join(sorted({f.title for f in frags})), ["поиск по базе знаний"], "нет точного ответа в базе знаний"):
                yield ev
            return
        self.route = "answer"
        btns = [b_reply("Не помогло — оператор", "Не помогло, позовите оператора")]
        if label == "roaming":
            btns.insert(0, b_reply("Подключить роуминг", "Подключить роуминг"))
        yield ev_message(self._offtopic_prefix() + text + f"\n\nИсточник: «{frags[0].title}»", btns)

    def _last_user(self) -> str:
        prev = [h["content"] for h in self.history if h.get("role") == "user"]
        return re.sub(r"\s+", " ", prev[-1])[:160] if prev else ""

    # ------------------------------------------------------------------ передача оператору
    def _followup_not_helped(self) -> bool:
        if not _NOT_HELPED.search(self.message) or len(self.message) > 120:
            return False
        last = next((h["content"] for h in reversed(self.history) if h.get("role") == "assistant"), "")
        return bool(re.search(r"(APN|точк\w+\s+доступа|передам\s+обращение\s+оператору|результатами\s+проверок)", last, re.I))

    def _summary_template(self, topic: str, checked: list[str]) -> str:
        p = self.profile
        who = f"Абонент {p.msisdn or self.own}" if p else f"Абонент {self.own}"
        if p and p.full_name:
            who += f" ({p.full_name})"
        parts = [who + "."]
        if p:
            bits = []
            if p.tariff_name:
                bits.append(f"тариф «{p.tariff_name}»")
            if p.balance is not None:
                bits.append(f"баланс {fmt_rub(p.balance)}")
            if bits:
                parts.append(", ".join(bits).capitalize() + ".")
        parts.append(f"Вопрос: «{re.sub(chr(10), ' ', self.message)[:240]}».")
        parts.append(f"Тема: {topic}.")
        if checked:
            parts.append("Уже проверено: " + ", ".join(checked) + ".")
        return " ".join(parts)

    async def _emit_handoff(self, outcome: str, checked: list[str], reason: str) -> AsyncIterator[dict]:
        yield ev_status("Готовлю резюме для оператора…")
        p = self.profile
        label = self.cls.label if self.cls else "other_motiv"
        fb = self._summary_template(TITLES.get(label, label), checked) + f" Итог: {outcome} Причина передачи: {reason}."
        facts = [f"Абонент: {(p.msisdn if p else '') or self.own}" + (f", {p.full_name}" if p and p.full_name else "")]
        if p:
            if p.tariff_name:
                facts.append(f"Тариф: {p.tariff_name}")
            if p.balance is not None:
                facts.append(f"Баланс: {fmt_rub(p.balance)}")
            if p.region:
                facts.append(f"Регион: {p.region}")
        facts += [f"Вопрос абонента: {self.message[:240]}", f"Тема: {TITLES.get(label, label)}",
                  "Уже проверено: " + (", ".join(checked) if checked else "ничего"), f"Итог: {outcome}", f"Причина передачи оператору: {reason}"]
        summary = await self._phrase(
            "Составь краткое резюме обращения для оператора поддержки (3–4 предложения): кто обратился, в чём вопрос, "
            "что уже проверено и каков результат, почему нужен оператор. Без приветствий, от третьего лица.",
            facts, fb, user_text="", sentences=4, purpose="handoff_summary")
        self.route = "handoff"
        yield {"type": "handoff", "summary": summary, "question": self.message[:300], "checked": checked or [],
               "intent": label}

    async def _handoff_nodata(self, what: str) -> AsyncIterator[dict]:
        yield ev_message(f"В данных биллинга нет сведений: {what}. Я не буду гадать — передаю вопрос оператору.")
        async for ev in self._emit_handoff(f"В биллинге нет данных ({what}).", ["данные биллинга"], "нет данных для ответа"):
            yield ev

    async def _handoff_intent(self, flags=None) -> AsyncIterator[dict]:
        label = self.cls.label
        async for ev in self._need_profile():
            yield ev
        why = {
            "change_tariff": ("Смену тарифа оформляет оператор: из чата я такое изменение сделать не могу. "
                              "Передаю ему обращение с вашими данными и пожеланием."),
            "block_number": ("Блокировку и разблокировку номера выполняет оператор после проверки личности — из чата я этого делать не могу. "
                             "Передаю обращение, чтобы вам не пришлось ничего повторять."),
            "other_motiv": ("С этим вопросом лучше помочь оператору: у меня нет для него данных или действий. "
                            "Передаю обращение вместе с кратким описанием — повторять ничего не придётся."),
        }[label]
        checked = []
        if label == "change_tariff" and self.profile:
            yield ev_card("Ваш текущий тариф", [("Тариф", self.profile.tariff_name or "—")] +
                          ([("Абонентская плата", fmt_rub(self.profile.abon))] if self.profile.abon is not None else []))
            checked = ["текущий тариф"]
        yield ev_message(self._offtopic_prefix() + why)
        reason = {"change_tariff": "смена тарифа выполняется оператором", "block_number": "блокировка и разблокировка номера выполняются оператором после проверки личности"}.get(label, "вопрос вне возможностей агента")
        async for ev in self._emit_handoff(f"Запрос: {TITLES[label].lower()}; агент действий не выполнял.", checked, reason):
            yield ev

    # ------------------------------------------------------------------ служебное событие для замеров
    def meta_event(self) -> dict:
        total = time.perf_counter() - self.t0
        return {"type": "meta", "label": self.cls.label if self.cls else None, "topic": topic_of(self.cls.label) if self.cls else None,
                "certainty": self.cls.certainty if self.cls else None, "route": self.route,
                "reason": self.info.get("reason"), "reason_code": self.info.get("reason_code"),
                "classifier": self.cls.stages if self.cls else [], "phrase": self.info.get("phrase"),
                "flags": self.info.get("flags"), "exception": self.info.get("exception"),
                "kb_numbers": sorted({str(n) for n in allowed_numbers({"kb": self.kb_nums_text})[0]}) if self.kb_nums_text else [],
                "usage": self.meter.summary(), "total_s": round(total, 3)}
