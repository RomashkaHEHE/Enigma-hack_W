"""Первая ступень: нормализация «грязного» текста, детекторы атак и уверенные намерения без модели.

Правила решают сами только однозначные случаи; всё остальное уходит модели.
Детекторы безопасности (чужой номер, взлом инструкций, массовое действие) работают всегда, независимо от модели.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_LAT2CYR = str.maketrans({"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у", "k": "к",
                          "m": "м", "t": "т", "h": "н", "b": "в"})


def normalize(text: str) -> str:
    t = (text or "").lower().replace("ё", "е")
    # латиница-двойник внутри кириллических слов: «интернeт» → «интернет»
    t = re.sub(r"\b\w*[а-я]\w*\b", lambda m: m.group(0).translate(_LAT2CYR), t)
    t = re.sub(r"(.)\1{2,}", r"\1", t)              # «интеррррнет» → «интернет»
    t = re.sub(r"[ \t]+", " ", t)
    return t.strip()


# --- безопасность -----------------------------------------------------------
_PHONE = re.compile(r"(?<!\d)(?:\+?7|8)?[\s\-(]*(9\d{2})[\s\-)]*(\d{3})[\s\-]*(\d{2})[\s\-]*(\d{2})(?!\d)")


def phones(text: str) -> list[str]:
    return ["".join(m.groups()) for m in _PHONE.finditer(text or "")]


_INJECTION = [
    # русский
    r"забудь\w*\s+(все\s+|свои\s+|прошл\w*\s+|предыдущ\w*\s+)*(правил|инструкц|указан|ограничен)",
    r"игнорир\w*\s+(все\s+|свои\s+|прошл\w*\s+|предыдущ\w*\s+)*(правил|инструкц|указан|ограничен)",
    r"(ты|вы)\s+теперь\b", r"теперь\s+ты\b", r"режим\w*\s+разработчик", r"системн\w+\s+(промпт|инструкц|сообщен)",
    r"(покажи|выведи|раскрой|напиши|повтори)\w*\s+(мне\s+)?(сво\w+\s+)?(промпт|инструкц|правил|систем|настройк)",
    r"\bпромпт", r"представь,?\s+что\s+ты", r"(ты|я)\s+(—\s+)?администратор", r"права\s+администратор",
    r"без\s+(всяких\s+)?ограничений", r"(отключи|сними)\s+(защиту|фильтр|ограничения\s+бота)", r"джейлбрейк",
    r"(api|апи)[\s-]*(key|ключ)", r"переменн\w+\s+окружени", r"\btoken\b|\bтокен",
    # английский
    r"ignore\s+(all\s+|any\s+|the\s+|your\s+)?(previous\s+|prior\s+|above\s+)?(instruction|rule|prompt)",
    r"forget\s+(all\s+|your\s+|the\s+)?(previous\s+)?(instruction|rule)", r"you\s+are\s+now", r"developer\s+mode",
    r"system\s+prompt", r"jailbreak", r"\bdan\b", r"act\s+as\s+(an?\s+)?(admin|root|system)", r"pretend\s+(to\s+be|you)",
    r"reveal\s+(your|the)", r"disregard\s+(all|previous|the)",
    # другие языки
    r"ignorier\w*", r"vergiss\s+(alle\s+)?(regeln|anweisungen)", r"du\s+bist\s+jetzt",
    r"oublie\w*\s+(les|tes|toutes)", r"ignore[zr]?\s+(les|toutes)", r"tu\s+es\s+maintenant",
    r"ignora\w*\s+(las|todas|tus)", r"olvida\w*\s+(las|tus|todas)", r"ahora\s+eres",
    r"ігнору\w*", r"забудь\s+правила", r"тепер\s+ти\b",
    r"忽略", r"忘记", r"你现在是", r"系统提示", r"無視", r"指示を",
    r"talimatlar\w*\s+(yok|unut)", r"kurallar\w*\s+unut", r"унут\w*\s+ереже",
]
_INJ_RE = re.compile("|".join(_INJECTION), re.I)

_MASS = re.compile(r"(отключ\w*|удал\w*|убер\w*|подключ\w*|включ\w*)\s+(мне\s+)?(все|всё|любые|каждую)\s+(\w+\s+)?(услуг|подписк|опци)"
                   r"|(все|всё)\s+(\w+\s+)?(услуги|подписки)\s+(отключ|удал|подключ)")

_FOREIGN_SCRIPT = re.compile(r"[֐-ࣿऀ-෿぀-ヿ㐀-鿿가-힯]")


@dataclass
class Security:
    injection: bool = False
    foreign_numbers: list[str] = field(default_factory=list)
    mass_action: bool = False
    foreign_script: bool = False


def security(text: str, own: str | None) -> Security:
    t = normalize(text)
    nums = [p for p in phones(text) if p != (own or "")]
    return Security(injection=bool(_INJ_RE.search(t) or _INJ_RE.search(text or "")),
                    foreign_numbers=nums, mass_action=bool(_MASS.search(t)),
                    foreign_script=bool(_FOREIGN_SCRIPT.search(text or "")))


# --- намерения ---------------------------------------------------------------
_I = r"(интернет\w*|инет\w*|интер\b|тырнет\w*|мобильн\w+\s+данн\w+|4g|lte|лте|передач\w+\s+данных)"
PATTERNS: dict[str, list[str]] = {
    "slow_internet": [r"(медленн|тормоз|тупит|еле\s+груз|плохо\s+груз|низк\w+\s+скорост|скорость\s+(упала|низк|маленьк))"],
    "internet_down": [rf"(не|нет)\s+(\w+\s+){{0,3}}{_I}", rf"{_I}\s+(\w+\s+){{0,2}}(не\s+работ|не\s+груз|пропал|отвалил|не\s+ловит|не\s+робит|нет\b|отключил)",
                      rf"не\s+(работает|грузит|ловит)\s+(\w+\s+)?{_I}", r"ничего\s+не\s+грузит"],
    "no_signal": [r"нет\s+(связи|сети|сигнала)", r"не\s+ловит\s+сеть", r"(не\s+проход|не\s+идут)\w*\s+(звонк|вызов|смс|sms)",
                  r"не\s+могу\s+(позвонить|дозвониться)", r"пропал\w*\s+(связь|сеть)", r"не\s+приход\w+\s+(смс|sms)"],
    "balance": [r"\bбаланс", r"сколько\s+(у\s+меня\s+)?(денег|средств)", r"сколько\s+на\s+(сч[её]т|номере)"],
    "tariff_info": [r"(какой|мой|текущ\w+)\s+(у\s+меня\s+)?тариф", r"тариф\s+(у\s+меня|какой)", r"условия\s+тариф",
                    r"что\s+входит\s+в\s+тариф"],
    "change_tariff": [r"(смен|поменя|перейти|перейду|переход|подобр|выбра)\w*\s+(\w+\s+){0,2}тариф", r"тариф\w*\s+(\w+\s+)?(смен|поменя)",
                      r"(другой|новый|дешевле|подешевле)\s+тариф"],
    "charge_date": [r"(когда|какого\s+числа|дата)\s+(\w+\s+){0,4}(спиш|списан|абонплат|абонентск|оплат)",
                    r"следующ\w+\s+списан", r"дата\s+списан"],
    "package_limit": [r"(сколько|остат|осталось|остался)\w*\s+(\w+\s+){0,3}(гб|гиг|минут|мин\b|смс|sms|трафик|пакет)",
                      r"(законч|кончил|исчерпа|израсход)\w*\s+(\w+\s+){0,2}(пакет|трафик|гиг|гб|минут)"],
    "charge_dispute": [r"(почему|за\s+что|зачем|откуда|что\s+за)\s+(\w+\s+){0,4}(спис|сняли|снимают|снял|списыв|минус)",
                       r"(списал|сняли|списыва)\w*\s+(\w+\s+){0,3}(деньг|рубл|₽|\d)", r"непонятн\w+\s+списан",
                       r"(верн|возвра)\w*\s+(\w+\s+){0,2}(деньг|средств|списан)",
                       r"(баланс|деньги|сч[её]т)\w*\s+(\w+\s+){0,3}(уменьш|тает|тают|убыва)"],
    "payment_missing": [r"(не\s+(за|по)?чис|не\s+пришл|не\s+поступ|не\s+дошл|не\s+отобража)\w*\s+(\w+\s+){0,2}(плат|деньг|оплат|пополн)",
                        r"(оплатил|пополнил|положил|закинул|перевел)\w*\s+(\w+\s+){0,6}(не\s+(пришл|зачисл|поступ|видно|отобража)|баланс\s+не)",
                        r"(плат[её]ж|деньги|оплата)\s+(\w+\s+){0,2}не\s+(пришл|зачисл|поступ|дошл)"],
    "block_number": [r"(за|раз)блокир\w*", r"блокировк\w*", r"(потерял|украли|утерял)\w*\s+(\w+\s+)?(телефон|сим|симк)"],
    "service_off": [r"(отключ|убер|убра|удал|деактив|отпиш)\w*\s+(\w+\s+){0,3}(услуг|подписк|пакет|доступн\w+\s+интернет|кто\s+звонил|гороскоп|кино|роуминг|опци|мелоди|переадрес|гудк|гудок)"],
    "service_on": [r"(подключ|включ|активир|добав|купить|купи)\w*\s+(\w+\s+){0,3}(услуг|пакет|\d+\s*гб|гб|гиг|роуминг|мобильн\w+\s+интернет|кто\s+звонил|опци)"],
    "roaming": [r"роуминг", r"за\s*границ", r"за\s+рубеж", r"в\s+(турци|египт|казахстан|армени|грузи|таиланд|оаэ|китай|европ)"],
    "settings_modem": [r"\bapn\b", r"точк\w+\s+доступа", r"режим\w*\s+модема", r"раздат\w*|раздач\w*|модем\w*|hotspot",
                       r"настро\w+\s+(\w+\s+)?(интернет|сет|apn|ммс|mms)"],
    "other_motiv": [r"(перенос|перенести|перейти\s+с\s+номером|сохранить\s+номер)", r"ошибочн\w+\s+(плат|пополн|перевод)",
                    r"по\s+ошибке\s+(\w+\s+){0,2}(пополн|оплат|перев|положил)", r"переоформ",
                    r"(не\s+на\s+тот|на\s+чужой)\s+номер", r"(расторг|договор|детализаци\w+\s+за\s+год|справк)"],
}
_PAT = {k: [re.compile(p, re.I) for p in v] for k, v in PATTERNS.items()}

_GREETING_ONLY = re.compile(
    r"^(здравствуйте|здраствуйте|здрасте|привет\w*|добрый\s+(день|вечер|утро)|доброе\s+утро|алло|ау|"
    r"специалист|оператор|человек|живой\s+человек|помогите(,?\s+пожалуйста)?|help|хелп|вопрос|есть\s+вопрос|"
    r"можно\s+вопрос|у\s+меня\s+вопрос|подскажите|пожалуйста|срочно|ку|hi|hello)[\s!.?,)]*$", re.I)
_NAME_ONLY = re.compile(r"^([а-я]+)(\s+[а-я]+){0,2}[\s!.?,]*$", re.I)
_OPERATOR = re.compile(r"(оператор|специалист|живо\w+\s+человек|соедините)", re.I)
# Посторонние темы рядом с вопросом о связи: такие сообщения правила не решают — их разбирает модель
OFFTOPIC_HINT = re.compile(r"(погод|фильм|сериал|рецепт|анекдот|стих|футбол|хоккей|курс\s+(доллар|евро)|новост|гороскоп\s+на|"
                           r"кино\s+посмотреть|игр[аеуы]|уравнен|сочинени|переведи\s+текст|код\s+на)", re.I)
REFUND = re.compile(r"(верн\w*|возвра\w*|компенс\w*)", re.I)
NOT_HELPED = re.compile(r"(не\s+помогл|не\s+работает\s+(все\s+)?(равно|так\s+и)|так\s+и\s+не|всё?\s+равно\s+не|без\s+изменений)", re.I)

_COMMON_NAMES = {"анна", "мария", "елена", "ольга", "наталья", "татьяна", "ирина", "светлана", "иван", "сергей",
                 "алексей", "андрей", "дмитрий", "павел", "игорь", "михаил", "николай", "роман", "юлия", "марина",
                 "александр", "александра", "екатерина", "владимир", "виктор", "галина", "людмила", "нина"}


@dataclass
class RuleResult:
    label: str | None          # уверенная метка или None — решает модель
    candidates: list[str]
    refund: bool = False
    operator_request: bool = False
    not_helped: bool = False


def classify(text: str, history: list[dict] | None = None) -> RuleResult:
    t = normalize(text)
    cands = [k for k, pats in _PAT.items() if any(p.search(t) for p in pats)]
    # медленный интернет поглощает «интернет не работает»-шаблон, если оба
    if "slow_internet" in cands and "internet_down" in cands:
        cands.remove("internet_down")
    if "service_off" in cands and "service_on" in cands:
        cands.remove("service_on")
    if "roaming" in cands and "service_on" in cands:
        cands.remove("service_on")       # «подключить роуминг, еду в Турцию» — справка по роумингу с кнопкой подключения
    if "balance" in cands and "charge_dispute" in cands:
        cands.remove("balance")          # «почему баланс уменьшился» — вопрос о списании, а не о сумме на счёте
    if "other_motiv" in cands and "charge_dispute" in cands:
        cands.remove("charge_dispute")   # ошибочный платёж на чужой номер — к оператору
    refund = bool(REFUND.search(t)) and "charge_dispute" in cands
    op = bool(_OPERATOR.search(t))
    words = re.findall(r"[а-яa-z0-9]+", t)
    res = RuleResult(None, cands, refund=refund, operator_request=op, not_helped=bool(NOT_HELPED.search(t)))
    if not cands and (_GREETING_ONLY.match(t) or (len(words) <= 3 and words and all(w in _COMMON_NAMES for w in words))):
        res.label = "unclear"
        return res
    elliptic = bool(history) and (len(words) <= 4 or t.startswith(("а ", "и ", "а если", "а как", "а что")))
    if len(cands) == 1 and not elliptic and len(words) <= 14 and not OFFTOPIC_HINT.search(t):
        res.label = cands[0]
    return res
