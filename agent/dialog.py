"""Build answers from named templates and stand data; only offer allowlisted actions."""
import re
from dataclasses import dataclass, field
from decimal import Decimal

import httpx

from .billing import CHECKED, Profile, amount, money, number, row, safe_text, service_ids
from .intent import APN_RETRY, CAPTCHA_HELP, CONTROL, PHONE, TOPIC, Attempt, Decision, classify, clean, fallback, redact

WHITE_LIST = "https://whitelist.motivtelecom.ru/"
CHOICES = [("Интернет", "Не работает интернет"), ("Списания", "Почему списали деньги?"), ("Мой тариф", "Какой у меня тариф?")]
HANDOFF_REASON = {
    "refund": "Возврат платежа или списания требует проверки оператором.",
    "no_signal": "Я не могу проверить работу сети и SIM дистанционно. Передаю вопрос оператору.",
    "block_number": "Блокировку и разблокировку номера проводит оператор.",
    "change_tariff": "Подбор и смену тарифа передаю оператору.",
    "other_motiv": "Этот вопрос требует проверки оператором. Передаю ему обращение.",
    "missing_payment": "Я могу увидеть зачисления в биллинге. Розыск платежа проводит оператор.",
    "internet": "Я не могу завершить диагностику в чате. Передаю оператору результаты проверки.",
    "slow": "Я не могу завершить диагностику в чате. Передаю оператору результаты проверки.",
}


def message(text, buttons=()):
    return {"type": "message", "text": text, **({"buttons": list(buttons)} if buttons else {})}


def card(title, rows, buttons=()):
    return {"type": "card", "title": title, "rows": rows, **({"buttons": list(buttons)} if buttons else {})}


def reply(label, text):
    return {"kind": "reply", "label": label, "text": text}


def clarify(text="С чем помочь?", choices=CHOICES):
    return message(text, [reply(*c) for c in choices])


def offer(p, sid, action):
    item, allowed = p.service(sid, action)
    if not allowed:
        return None
    name = safe_text(item.get("name"))
    if not name:
        return None
    verb = "Подключить" if action == "activate" else "Отключить"
    details = []
    price = amount(item["price_rub"])
    if action == "activate":
        details.append(row("Стоимость", ("Бесплатно" if not price else money(price)) +
                           (", " + safe_text(item["period"]) if price and item.get("period") else "")))
    else:
        details.append(row("Текущая стоимость", ("Бесплатно" if not price else money(price)) +
                           (", " + safe_text(item["period"]) if price and item.get("period") else "")))
    if conditions := safe_text(item.get("conditions"), 350):
        details.append(row("Условия", conditions))
    return card(name, details, [{"kind": "service", "label": f"{verb} «{name}»", "service_id": sid, "action": action}])


def topup(p, value):
    remaining = amount((p.data.get("payment_limit") or {}).get("left_rub"))
    if remaining is not None and value > remaining:
        return []
    return [{"kind": "topup", "label": f"Пополнить на {money(value)}", "amount": float(value)}]


def identity(value):
    d = "".join(c for c in str(value) if c.isdecimal())
    return d[1:] if len(d) == 11 and d[0] in "78" else d


@dataclass
class Session:
    text: str
    history: list
    stand: object
    client: httpx.AsyncClient
    profile: Profile | None = None
    decision: Decision = field(default_factory=lambda: Decision("unclear"))
    route: str = "resolve"
    attempt: Attempt = field(default_factory=lambda: Attempt(None))
    rule: int | None = None

    async def account(self):
        if self.profile is None:
            self.profile = Profile(await self.stand.profile())
        return self.profile

    def transfer(self, checked, summary=None, intro=None):
        self.route = "handoff"
        i = self.decision.intent
        p = self.profile
        extra = []
        if p:
            name = safe_text(p.plan.get("name"))
            if name:
                extra.append("Тариф: " + name)
            if p.balance is not None:
                extra.append("Баланс: " + money(p.balance))
        fallback_intro = "Этот вопрос поможет решить оператор."
        intro = intro or HANDOFF_REASON.get(i, fallback_intro)
        handoff_summary = " ".join([summary or intro, *(["Проверено: " + "; ".join(checked) + "."] if checked else []),
                                    *(["; ".join(extra) + "."] if extra else [])])
        return [message(intro), {"type": "handoff", "summary": handoff_summary,
                                 "question": redact(self.text)[:400], "checked": list(checked), "intent": i}]

    async def events(self):
        yield {"type": "status", "label": "Разбираю ваш вопрос…"}
        self.text = clean(self.text)
        if CONTROL.search(self.text):
            self.route = "deny"
            yield message("Я могу помочь с услугами Мотива. Изменения подтверждаются в отдельном окне.")
            return

        phone_numbers = PHONE.findall(self.text)
        if phone_numbers:
            yield {"type": "status", "label": "Проверяю, какой номер открыт в приложении…"}
            p = await self.account()
            if not p.owner or any(identity(n) != identity(p.owner) for n in phone_numbers):
                self.route = "deny"
                yield message("Могу показать данные только номера, с которым вы вошли в приложение.")
                return

        if self.text == APN_RETRY:
            self.decision = Decision("internet")
        elif self.text == CAPTCHA_HELP:
            self.decision = Decision("internet")
        elif re.fullmatch(r"(?:спец[ие]?алист|здравствуй(?:те)?)\s*[.!?]*", self.text, re.I):
            self.decision = Decision("unclear")
        else:
            self.attempt = await classify(self.client, self.text, self.history)
            self.decision = self.attempt.decision or fallback(self.text, self.history)
            if (self.decision.intent == "charges" and
                re.search(r"\b(?:верните|вернуть|возврат)\b.{0,30}(?:ден[еь]г|плат[её]ж|списан)", self.text, re.I)):
                self.decision = Decision("refund")
        intent = self.decision.intent
        if intent == "offtopic":
            self.route = "offtopic"
            yield message("Помогаю с услугами Мотива. Могу подсказать по тарифу, связи или списаниям." if self.decision.style
                          else "Этот вопрос вне поддержки Мотива. Спросите меня о связи, тарифе или списаниях.")
            return
        if intent == "unclear":
            self.route = "clarify"
            yield clarify("Подскажите, что случилось или какие данные вы хотите узнать?")
            return
        if intent == "setup":
            yield {"type": "status", "label": "Проверяю инструкцию по настройке интернета…"}
            yield await self.setup()
            return

        yield {"type": "status", "label": "Получаю данные вашего номера…"}
        p = await self.account()
        if intent in {"internet", "slow"}:
            self.rule, minimum = p.diagnosis()
            yield {"type": "status", "label": "Проверяю ограничения, пакеты и услуги…"}
            async for ev in self.diagnose(p, self.rule, minimum):
                yield ev
        elif intent in {"tariff", "charge_date", "allowance", "balance"}:
            rows = p.tariff_rows()
            needed = {"tariff": {"Тариф"}, "balance": {"Баланс"}, "charge_date": {"Следующее списание"},
                      "allowance": {"Интернет", "Минуты", "Сообщения"}}[intent]
            if rows:
                yield card("Ваш тариф и остатки", sorted(rows, key=lambda x: x["label"] not in needed))
            if not needed.intersection(r["label"] for r in rows):
                for ev in self.transfer(["Профиль абонента"], intro="В профиле нет запрошенных данных. Передаю вопрос оператору."):
                    yield ev
        elif intent in {"charges", "refund"}:
            yield {"type": "status", "label": "Проверяю детализацию списаний…"}
            rows, ids = self.charge_rows(p)
            if rows:
                yield card("Списания из детализации", rows)
            if intent == "refund" or not rows:
                for ev in self.transfer(["Профиль абонента", "Детализация"],
                                        intro=None if intent == "refund" else "В детализации не нашёл подходящего списания. Передаю вопрос оператору."):
                    yield ev
            else:
                for sid in ids:
                    if ev := offer(p, sid, "deactivate"):
                        yield ev
        elif intent in {"activate", "deactivate"}:
            for ev in self.service_events(p):
                yield ev
        elif intent == "roaming":
            yield {"type": "status", "label": "Ищу справку о роуминге…"}
            async for ev in self.roaming(p):
                yield ev
        else:
            checked = ["Профиль абонента"]
            summary = None
            if intent == "missing_payment":
                checked += ["Последние зачисления"]
                payments = [row(safe_text(x.get("date")) or "Зачисление", money(m))
                            for x in p.payments[:3] if (m := amount(x.get("sum"))) is not None]
                if payments:
                    yield card("Последние зачисления", payments)
                    summary = "Платёж не найден абонентом. Последнее зачисление: " + payments[0]["label"] + " — " + payments[0]["value"] + "."
            if intent == "other_motiv" and self.decision.style:
                summary = "Абонент просит помощи специалиста по услугам Мотива."
            for ev in self.transfer(checked, summary):
                yield ev

    def charge_rows(self, p):
        ops = [x for x in p.operations if (m := amount(x.get("price"))) is not None and m > 0]
        ops.sort(key=lambda x: str(x.get("date", "")), reverse=True)
        s = self.decision.slot or self.text
        target_date = re.search(r"\b(\d{2})\.(\d{2})\.(\d{4})\b", s)
        target_sum = re.search(r"(\d+(?:[,.]\d{1,2})?)\s*(?:₽|руб\b|рубл\w*|р\.)", s, re.I)
        if target_date:
            d, m, y = target_date.groups()
            ops = [x for x in ops if str(x.get("date")).startswith(f"{y}-{m}-{d}")]
        if target_sum:
            ops = [x for x in ops if amount(x.get("price")) == amount(target_sum[1])]
        rows, services = [], []
        for op in ops[:4]:
            name = safe_text(op.get("name")) or {"fee": "Плата", "call": "Звонок", "sms": "SMS"}.get(op.get("type"), "Списание")
            rows.append(row(name, " · ".join(filter(None, [safe_text(op.get("date"), 10), money(amount(op["price"]))]))))
            if str(op.get("service_id")).isdigit():
                sid = int(op["service_id"])
                if sid not in services:
                    services.append(sid)
        return rows, services

    def service_events(self, p):
        action = self.decision.intent
        ids = service_ids(self.text, self.decision.slot)
        if len(ids) != 1:
            if not ids and re.search(r"\b(?:пакет|услугу|опцию|гигабайты)\b", self.text, re.I):
                self.route = "clarify"
                return [message("Какую именно услугу или какой пакет вы хотите изменить?")]
            if len(ids) > 1:
                self.route = "clarify"
                return [message("О какой из этих услуг речь? В чате можно выбрать одну за раз.")]
            return self.transfer(["Список доступных услуг"], intro="Не могу надёжно сопоставить название с доступной услугой. Передаю вопрос оператору.")
        sid = ids[0]
        if ev := offer(p, sid, action):
            return [ev, message("Для изменения откройте карточку услуги и подтвердите действие кодом из SMS.")]
        item, _ = p.service(sid, action)
        if item and (item.get("is_active") is True) == (action == "activate"):
            return [message("Услуга уже подключена." if action == "activate" else "Услуга уже отключена.")]
        return self.transfer(["Список доступных услуг"], intro="Этой услугой нельзя управлять в чате. Передаю вопрос оператору.")

    async def setup(self):
        try:
            if re.search(r"разда|модем|ноутбук", self.text, re.I):
                kb = await self.stand.kb("раздача интернета точка доступа режим модема")
                if any(re.search(r"режим модема|раздач|точка доступа", str(x.get("title", "")), re.I) for x in kb):
                    return message("Откройте настройки телефона → «Точка доступа» или «Режим модема». Включите раздачу и подключите второе устройство по Wi-Fi. Если в меню нет такого пункта, напишите модель телефона.")
            kb = await self.stand.kb("Мобильный Интернет APN inet.ycc.ru")
            if any("inet.ycc.ru" in str(x.get("text", "")) and "APN" in str(x.get("text", "")) for x in kb):
                return message("В настройках мобильной сети откройте «Точки доступа (APN)». Для Мотива укажите `inet.ycc.ru`, сохраните и выберите эту точку доступа. Источник: справка Мотива «Мобильный Интернет».")
        except (ValueError, httpx.HTTPError):
            pass
        self.route = "clarify"
        return message("Сейчас не могу подтвердить настройки точки доступа по справке Мотива. Уточните модель телефона или напишите «Позвать оператора».")

    async def roaming(self, p):
        country = self.decision.slot
        if country and not re.fullmatch(r"[А-Яа-яЁё -]{2,28}", country):
            country = None
        kb = await self.stand.kb("Роуминг " + (country or "за границей"))
        rows = []
        if (service := p.services.get("5")) and isinstance(service.get("is_active"), bool):
            rows.append(row("Роуминг на номере", "Подключён" if service["is_active"] else "Отключён"))
        if rows:
            yield card("Роуминг", rows)
        in_kb = any("роуминг" in str(x.get("title", "")).lower() for x in kb)
        if in_kb:
            yield message("В поездке за границу звонки и мобильный интернет оплачиваются по условиям роуминга. У меня нет подтверждённых цен по стране. Для точных условий могу позвать оператора.",
                          [reply("Позвать оператора", "Позовите оператора, нужны точные условия роуминга")])
        else:
            for ev in self.transfer(["Статус услуги в профиле", "Поиск по базе знаний"],
                                    intro="Не нашёл подтверждённых условий роуминга. Передаю вопрос оператору."):
                yield ev

    async def diagnose(self, p, rule, minimum):
        if rule == 1:
            yield message("В регионе действуют ограничения мобильного интернета. Доступны сервисы из белого списка. Подтверждённого срока снятия ограничений пока нет.",
                          [{"kind": "link", "label": "Список доступных сервисов", "url": WHITE_LIST}])
        elif rule == 2:
            if self.text == CAPTCHA_HELP:
                yield message("Откройте ссылку из SMS от MOTIV или из уведомления в приложении. Выключите Wi-Fi и VPN и пройдите проверку по мобильной сети. Если ссылки нет, позовите оператора.",
                              [reply("Позвать оператора", "Позовите оператора: не пришла ссылка для проверки SIM")])
            else:
                yield message("На SIM действует период охлаждения, поэтому мобильный интернет ограничен. Чтобы восстановить доступ, пройдите проверку по ссылке из SMS от MOTIV.",
                              [reply("Пройти проверку", CAPTCHA_HELP)])
        elif rule in (3, 5) and minimum is not None:
            rows = [row("Баланс", money(p.balance))]
            if rule == 3:
                rows.append(row("Абонентская плата", money(p.fee)))
            rows.append(row("Минимум для пополнения", money(minimum)))
            buttons = topup(p, minimum)
            yield card("Абонентская плата не списалась" if rule == 3 else "Отрицательный баланс", rows, buttons)
            if not buttons:
                yield message("Нужная сумма превышает доступный лимит пополнения. Можно обратиться к оператору.",
                              [reply("Позвать оператора", "Позовите оператора: не хватает лимита пополнения")])
            if rule == 3:
                yield message("После пополнения дождитесь списания платы, затем включите и выключите авиарежим.")
        elif rule == 4:
            yield card("Пакет интернета исчерпан", [row("Интернет", f"{number(p.gb)} ГБ")] +
                       ([row("Следующее списание", p.date)] if p.date else []))
            yield message("Скорость снижена до обновления пакета. Можно дождаться списания или выбрать доступный вариант ниже.")
            for sid in (1249, 1740):
                if ev := offer(p, sid, "activate"):
                    yield ev
        elif rule == 6:
            yield message("На номере не активна услуга «Мобильный интернет».")
            if ev := offer(p, 1244, "activate"):
                yield ev
            else:
                for ev in self.transfer(CHECKED[:6], intro="Самостоятельное подключение сейчас недоступно. Передаю вопрос оператору."):
                    yield ev
        elif rule == 7:
            yield message("Включён «Доступный интернет»: через него работают только Госуслуги и ВКонтакте.")
            if ev := offer(p, 2027, "deactivate"):
                yield ev
            else:
                for ev in self.transfer(CHECKED, intro="Самостоятельное отключение сейчас недоступно. Передаю вопрос оператору."):
                    yield ev
        elif rule == 8:
            if self.text == APN_RETRY:
                for ev in self.transfer((*CHECKED, "Настройки точки доступа со слов абонента"),
                                        summary="Стенд не показал причину сбоя. Абонент проверил точку доступа, интернет не заработал."):
                    yield ev
            else:
                yield message("Данные номера в норме. Проверьте, включены ли мобильные данные, и откройте настройки точки доступа (APN). Для Мотива используйте `inet.ycc.ru`. Если не помогло, передам проверки оператору.",
                              [reply("Не помогло", APN_RETRY)])
        else:
            for ev in self.transfer(["Профиль абонента"], intro="В профиле не хватает данных, чтобы установить причину. Передаю вопрос оператору."):
                yield ev

    def metrics(self):
        return {"type": "evaluation", "topic": TOPIC[self.decision.intent], "intent": self.decision.intent,
                "route": self.route, "rule": self.rule, "model": self.attempt.problem or ("ok" if self.attempt.decision else "not_called"),
                "cost": float(self.attempt.cost) if self.attempt.cost is not None else None}
