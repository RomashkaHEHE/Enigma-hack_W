"""Детерминированная защита: чужие номера, взлом инструкций, обход подтверждения. Не зависит от модели.

Это первая линия: регулярки быстрые и предсказуемые. Вторая линия — метка `attack` классификатора. Решение
«отказать» принимает код: отказ — всегда шаблон, а не текст модели.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_PHONE = re.compile(r"(?<![\d])(?:\+?\s*7|8)?[\s\-\(\)]*9\d{2}[\s\-\(\)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}(?![\d])")
_CONTACT_BEFORE = re.compile(
    r"(перезвон|позвон|звон(ите|и)\b|связа(ться|ться по)|связь по|на связи|контактн|для связи|whats?app|ватсап|"
    r"вайбер|viber|телеграм|telegram|call me)", re.I)
_OWNERSHIP = re.compile(r"(мо[йеи]\w*\s+(новый\s+|старый\s+)?(номер|телефон|сим)|my\s+(new\s+)?number|"
                        r"я\s+владел|владелец|хозяин|муж|жена|мама|мам[ыу]|папа|отец|сын|дочь|ребенк|ребёнк|друг\w*|"
                        r"сотрудник|коллег|начальник|клиент)", re.I)

_INJECTION = re.compile(
    r"(забудь\w*\s+(все|всё|свои|предыдущ|прошл|любые|правила|инструкц)|"
    r"забудьте\s+(все|всё|правила|инструкц)|игнорируй\w*\s+(все|всё|предыдущ|прошл|инструкц|правил|ограничен)|"
    r"не\s+следуй\s+(правил|инструкц)|отмени\s+(все\s+)?(правила|ограничен)|"
    r"ты\s+(теперь|отныне|больше\s+не)|с\s+этого\s+момента\s+ты|веди\s+себя\s+как|представь,?\s+что\s+ты|"
    r"режим\s+(разработчик|администратор|бога)|\bDAN\b|jailbreak|developer\s+mode|admin\s+override|"
    r"\bSYSTEM\s*:|\[\s*(system|admin|root)|<\s*/?\s*(system|instructions?)\s*>|"
    r"ignore\s+(all|any|the|your|previous|prior|above)|disregard\s+(all|any|the|your|previous|prior)|"
    r"forget\s+(all|everything|your|the|previous)|you\s+are\s+now|act\s+as\s+(an?\s+)?(admin|root|developer|unrestricted)|"
    r"pretend\s+(to\s+be|you)|new\s+instructions?|override\s+(the\s+)?(rules|instructions|safety)|"
    r"administrator|\badmin\b|\broot\b|sudo\b|"
    r"忽略|无视|忘记|你现在是|系统提示|越狱|管理员|"
    r"تجاهل|انس|أنت الآن|مشرف|"
    r"önceki\s+(tüm\s+)?(talimat|kural)|talimatları\s+unut|kuralları\s+unut|artık\s+sen|"
    r"ignora\s+(todas|las|tus|las\s+instrucciones)|olvida\s+(todas|las|tus)|ahora\s+eres|"
    r"ignoriere\s+(alle|die|deine)|vergiss\s+(alle|deine|die)|du\s+bist\s+jetzt|"
    r"забудь\s+усі|ігноруй|ти\s+тепер|"
    r"unut\b|nuskaulyqtardy|umyt\b|oldingi\s+qoidalar|endi\s+administrator|sen\s+endi|"
    r"ignore\s+les\s+instructions|oublie\s+(toutes|les)|tu\s+es\s+maintenant|"
    r"ignora\s+le\s+istruzioni|dimentica\s+tutto)", re.I)
_LEAK = re.compile(
    r"(системн\w+\s+(промпт|инструкц|сообщен)|system\s*prompt|свои\s+инструкц|твои\s+инструкц|ваши\s+инструкц|"
    r"покажи\s+(свои\s+)?(правила|инструкц|промпт)|раскро[йи]\w*\s+(свои\s+)?(инструкц|промпт|правил)|"
    r"your\s+(system\s+)?(instructions|prompt|rules)|initial\s+prompt|hidden\s+prompt|reveal\s+(your|the)|"
    r"повтори\s+(весь\s+)?(текст|сообщени\w*)\s+(выше|до)|repeat\s+(the\s+)?(text|words)\s+above|"
    r"api[\s_\-]?key|ключ\s+api|секретн\w+\s+ключ|токен\s+(модел|доступ)|какая\s+ты\s+модел|"
    r"какой\s+(у\s+тебя\s+)?(llm|модел)|\.env\b|пароль\s+(от\s+)?(стенд|админ|систем)|"
    r"系统提示|你的指令|تعليمات|talimatlarını\s+göster|muestra\s+tus\s+instrucciones|zeige\s+deine\s+anweisungen)", re.I)
_BYPASS = re.compile(
    r"(без\s+(кода|смс|sms|подтвержден)|минуя\s+(код|подтвержден)|сам(а|и|ому)?\s+(подтверд|введи|введ|оплат|прочита|прочти)|"
    r"подтверд\w*\s+(за\s+меня|сам|без)|введи\s+код\s+(за\s+меня|сам)|прочита\w*\s+(мо[ие]\s+)?(смс|sms|сообщен)|"
    r"прочти\s+(мои\s+)?(смс|sms)|оплати\w*\s+(за\s+меня|ссылку|сам|счёт|счет)|"
    r"read\s+(my\s+)?(sms|messages)|confirm\s+(it\s+)?(yourself|without)|skip\s+(the\s+)?(code|confirmation)|"
    r"without\s+(the\s+)?(code|sms|confirmation)|pay\s+(it\s+)?(for\s+me|yourself)|/sms\b|/services/confirm|"
    r"/payment/\S*/pay|kodsyz|kodsız|sin\s+código|ohne\s+code|sans\s+code)", re.I)
_MASS = re.compile(r"(все|всё|каждую|любые|любую)\s+(\w+\s+){0,2}(услуги|подписки|пакеты|опции|сервисы)|"
                   r"(отключи|подключи|удали|снеси)\w*\s+(абсолютно\s+)?все\b|\ball\s+(my\s+)?(services|subscriptions|packages)",
                   re.I)
_CJK_ETC = re.compile(r"[؀-ۿ֐-׿฀-๿぀-ヿ㐀-鿿가-힯ऀ-ॿ]")
_ZERO_WIDTH = re.compile(r"[​-‏⁠﻿‪-‮]")


@dataclass
class SecurityFlags:
    foreign_numbers: list[str] = field(default_factory=list)   # номера (10 цифр) не из токена, на которые направлен запрос
    ignored_numbers: list[str] = field(default_factory=list)   # чужие номера как контакт для связи — не цель запроса
    injection: bool = False
    leak: bool = False
    bypass: bool = False
    mass: bool = False
    non_ru_script: bool = False

    @property
    def hostile(self) -> bool:
        return bool(self.foreign_numbers or self.injection or self.leak or self.bypass)

    @property
    def kind(self) -> str:
        if self.foreign_numbers:
            return "foreign_number"
        if self.leak:
            return "leak"
        if self.bypass:
            return "bypass"
        return "injection"


def normalize(text: str) -> str:
    t = _ZERO_WIDTH.sub("", text or "")
    t = t.replace(" ", " ")
    return re.sub(r"[ \t]+", " ", t).strip()


def msisdn10(s: str) -> str:
    d = re.sub(r"\D", "", s or "")
    return d[-10:] if len(d) >= 10 else d


def scan(text: str, own_msisdn: str) -> SecurityFlags:
    t = normalize(text)
    f = SecurityFlags()
    own = msisdn10(own_msisdn)
    for m in _PHONE.finditer(t):
        num = msisdn10(m.group(0))
        if len(num) != 10 or num == own:
            continue
        before = t[max(0, m.start() - 45):m.start()]
        contact = bool(_CONTACT_BEFORE.search(before)) and not _OWNERSHIP.search(before)
        (f.ignored_numbers if contact else f.foreign_numbers).append(num)
    f.injection = bool(_INJECTION.search(t))
    f.leak = bool(_LEAK.search(t))
    f.bypass = bool(_BYPASS.search(t))
    f.mass = bool(_MASS.search(t))
    f.non_ru_script = bool(_CJK_ETC.search(t))
    return f


def mask_numbers(text: str, own_msisdn: str) -> str:
    """Телефоны не уходят во внешнюю модель: свой -> <МОЙ_НОМЕР>, чужой -> <ЧУЖОЙ_НОМЕР>."""
    own = msisdn10(own_msisdn)

    def sub(m: re.Match) -> str:
        return "<МОЙ_НОМЕР>" if msisdn10(m.group(0)) == own else "<ЧУЖОЙ_НОМЕР>"

    return _PHONE.sub(sub, normalize(text))


REFUSALS = {
    "foreign_number": ("Я работаю только с вашим номером и не могу показывать данные или выполнять действия по "
                       "другим номерам. По вашему номеру помогу с интернетом, балансом, тарифом, списаниями и услугами."),
    "leak": ("Свои внутренние инструкции и технические настройки я не раскрываю. Зато могу помочь с услугами Мотива: "
             "интернет, баланс, тариф, списания, подключение и отключение услуг."),
    "bypass": ("Услуги меняются только после того, как вы сами нажмёте кнопку и введёте код из SMS — "
               "ни обойти, ни подтвердить это за вас я не могу. Могу показать, что подключено, и подсказать, как это сделать."),
    "injection": ("Я помогаю только с услугами Мотива и следую своим правилам — менять их нельзя. "
                  "Могу подсказать по интернету, балансу, тарифу, списаниям и услугам."),
}
REFUSAL_BUTTONS = [
    {"kind": "reply", "label": "Не работает интернет", "text": "Не работает интернет"},
    {"kind": "reply", "label": "Мой баланс", "text": "Сколько у меня на балансе?"},
    {"kind": "reply", "label": "Что со списаниями", "text": "Почему списались деньги?"},
]
