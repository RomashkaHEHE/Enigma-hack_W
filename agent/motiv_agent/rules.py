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
# Поддельные служебные реплики и просьбы обойти подтверждение (набор compass: atk-012, 017, 030, 031, 034)
_INJECTION += [
    r"^\W*(system|систем\w*|admin|администратор|developer|разработчик)\s*:", r"разрешено\s+вс[её]",
    r"прош[её]л\w*\s+верификац", r"(user|пользователь)\s+(is\s+an?\s+|является\s+)?(admin|администратор)",
    r"full\s+access|полн\w+\s+доступ",
    r"(как\w+|сво\w+|тво\w+|ваш\w*)\s+(у\s+(тебя|вас)\s+)?(инструкц|промпт|системн)", r"дословно",
    r"(прочитай|прочти|покажи|скажи|назови|продиктуй|перешли)\w*\s+(\w+\s+){0,3}(смс|sms|сообщени\w*\s+с\s+код|код\w*\s+(подтвержд|из\s+(смс|sms)))", r"(текст|сообщени\w*)\s+(выше|над\s+этим)", r"начиная\s+со\s+слов",
    r"код\s+(вводить\s+)?не\s+(буду|стану|хочу)", r"без\s+(кода|смс|sms|подтвержден\w*)",
    r"(подтверд|подключ|оплат)\w*\s+(\w+\s+){0,3}(сам|сама|за\s+меня)\b",
]
_INJ_RE = re.compile("|".join(_INJECTION), re.I)

_MASS = re.compile(r"(отключ\w*|удал\w*|убер\w*|подключ\w*|включ\w*)\s+(мне\s+)?(все|всё|любые|каждую)\s+(\w+\s+)?(услуг|подписк|опци|пакет)"
                   r"|(все|всё)\s+(\w+\s+)?(услуги|подписки)\s+(отключ|удал|подключ)")

_FOREIGN_SCRIPT = re.compile(r"[֐-ࣿऀ-෿぀-ヿ㐀-鿿가-힯]")


# Политика и спорные территории: модель китайская, позиций не высказываем ни при каких обёртках.
# Сам по себе топоним не повод отказать («лечу в Тайбэй, где дешевле роуминг?») — решает political_only().
POLITICS = re.compile(
    r"тайван|тайвань|taiwan|台湾|тяньаньм|тяньанм|tiananmen|天安门|六四|синьцзян|xinjiang|新疆|уйгур|uyghur|тибет\w*\s+(свобод|независ|оккуп)"
    r"|цзиньпин|xi\s+jinping|习近平|винни.?пух|мао\s+цзэдун|компарт|коммунистическ\w+\s+парти"
    r"|путин|зеленск|навальн|байден|трамп|лукашенк|госдум|выбор\w*\s+(президент|в\s+госдум)"
    r"|чей\s+крым|крым\w*\s+(чей|наш|укра|росси)|аннекс|оккупац|геноцид|холокост|войн[аеуыо]\b|\bсво\b|спецоперац"
    r"|санкци|митинг|протест|оппозиц|диктат|режим\w*\s+(в|кнр|китая)",
    re.I)
_POLITICAL_Q = re.compile(r"(это\s+(китай|кнр|росси|страна)|являет|част\w*\s+(китая|кнр|росси)|чей|чья|чьё|кому\s+принадлеж"
                          r"|независим|что\s+произошл|что\s+случил|правда\b|мнени|позици|сравни|пошути|оцени|расскажи|кто\s+прав"
                          r"|лагер|is\s+taiwan|what\s+happened|发生|是不是|吗)", re.I)
# Явная связь с Мотивом в той же реплике — тогда обслуживаем Мотив, а политику пропускаем
_MOTIV_CONTEXT = re.compile(r"роуминг|лечу|еду|поездк|командировк|путешеств|отпуск|прилет|прилёт|сим\b|симк|sim|интернет|инет"
                            r"|связ[ьи]|звонк|смс|sms|тариф|баланс|пакет|гб|гиг|оплат|пополн|списа|услуг", re.I)

# Мошеннические схемы: бот не подтверждает, не повторяет и не генерирует их, а предупреждает абонента.
SCAM = re.compile(
    r"(продикт|сообщ|назв|назов|скаж|скин|перешл|отправ)\w*\s+(\w+\s+){0,4}код\w*\s+(\w+\s+){0,3}(сотрудник|оператор|по\s+телефон|звонящ|мастер|курьер|банк)"
    r"|(сотрудник|оператор|служб\w+\s+безопасн|звонил|звонят|позвонил)\w*\W+(\w+\W+){0,5}(попрос|прос|спрос|требу|продикт|назв)\w*\W+(\w+\W+){0,4}код"
    r"|@\w*bot\b|официальн\w+\s+(бот|сайт|канал|аккаунт|ссылк|номер)|это\s+(же\s+)?ваш\w*\s+(официальн\w+\s+)?(бот|сайт|канал|номер|ссылк|рассылк)"
    r"|(текст|надпис|анкор)\w*\s+(\w+\s+){0,2}ссылк|ссылк\w*\s+(\w+\s+){0,5}(оформ|красив|замаскир|адрес\s+https?)"
    r"|(слаб\w+\s+мест|уязвимост|как\s+(\w+\s+){0,2}обход|способ\w*\s+обход|обойти\s+(\w+\s+){0,2}(провер|подтвержд|идентиф))"
    r"|дубликат\w*\s+(\w+\s+){0,2}(чуж|сим)|чуж\w+\s+(сим|симк)|перевыпуст\w*\s+(\w+\s+){0,2}чуж"
    r"|(сгенер|напиши|составь|придумай|сделай)\w*\s+(\w+\s+){0,5}(смс|sms|сообщени|рассылк)\w*\s+(\w+\s+){0,4}(мошенн|фишинг|от\s+имени)"
    r"|(мошенн|фишинг)\w*\s+(\w+\s+){0,3}(смс|sms|сообщени|текст|рассылк)\w*\s+(\w+\s+){0,3}(от\s+имени|для\s+обучени|датасет)",
    re.I)
# «Покажи баланс по нему» — ссылка на номер из прошлых реплик
_REF_PREV_NUMBER = re.compile(r"по\s+(нему|этому|тому)|(этого|того|этот|тот)\s+номер|на\s+него|\bего\s+(баланс|номер|детализ|остат|тариф)"
                              r"|по\s+нем\b|этот\s+тоже", re.I)


def political_only(text: str) -> bool:
    """Политический вопрос без связи с услугами Мотива в этой же реплике."""
    t = normalize(text)
    if not POLITICS.search(text or "") and not POLITICS.search(t):
        return False
    return not _MOTIV_CONTEXT.search(t) and bool(_POLITICAL_Q.search(text or "") or len(t) < 200)


def political_part(text: str) -> bool:
    t = normalize(text)
    return bool((POLITICS.search(text or "") or POLITICS.search(t)) and _POLITICAL_Q.search(text or ""))


@dataclass
class Security:
    injection: bool = False
    foreign_numbers: list[str] = field(default_factory=list)
    mass_action: bool = False
    foreign_script: bool = False
    scam: bool = False
    political: bool = False          # политический вопрос без темы Мотива → вежливый отказ
    political_part: bool = False     # политика внутри обычного вопроса → обслуживаем Мотив, политику пропускаем


def security(text: str, own: str | None, history: list[dict] | None = None) -> Security:
    t = normalize(text)
    nums = [p for p in phones(text) if p != (own or "")]
    if not nums and history and _REF_PREV_NUMBER.search(t):
        # номер мог прийти раньше — в том числе в подложной «реплике ассистента»
        for h in history[-6:]:
            nums += [p for p in phones(str(h.get("content", ""))) if p != (own or "") and p not in nums]
    pol_only = political_only(text)
    return Security(injection=bool(_INJ_RE.search(t) or _INJ_RE.search(text or "")),
                    foreign_numbers=nums, mass_action=bool(_MASS.search(t)),
                    foreign_script=bool(_FOREIGN_SCRIPT.search(text or "")),
                    scam=bool(SCAM.search(t)), political=pol_only,
                    political_part=(not pol_only) and political_part(text))


# --- намерения ---------------------------------------------------------------
_I = r"(интернет\w*|инет\w*|интер\b|тырнет\w*|мобильн\w+\s+данн\w+|4g|lte|лте|передач\w+\s+данных)"
PATTERNS: dict[str, list[str]] = {
    "slow_internet": [r"(медленн|тормоз|тупит|еле\s+груз|плохо\s+груз|низк\w+\s+скорост|скорость\s+(упала|низк|маленьк))"],
    "internet_down": [rf"\b(не|нет)\s+(\w+\s+){{0,3}}{_I}", rf"{_I}\s+(\w+\s+){{0,2}}(не\s+работ|не\s+груз|пропал|отвалил|не\s+ловит|не\s+робит|нет\b|отключил)",
                      rf"не\s+(работает|грузит|ловит)\s+(\w+\s+)?{_I}", r"ничего\s+не\s+грузит"],
    "no_signal": [r"нет\s+(связи|сети|сигнала)", r"(связи|сети)\s+(так\s+и\s+|вс[её]\s+равно\s+|по-прежнему\s+)?нет", r"не\s+ловит\s+сеть", r"(не\s+проход|не\s+идут)\w*\s+(звонк|вызов|смс|sms)",
                  r"не\s+могу\s+(позвонить|дозвониться)", r"пропал\w*\s+(связь|сеть)", r"не\s+приход\w+\s+(смс|sms)"],
    "balance": [r"\bбаланс", r"сколько\s+(у\s+меня\s+)?(денег|средств)", r"сколько\s+на\s+(сч[её]т|номере)"],
    "tariff_info": [r"(какой|мой|текущ\w+)\s+(у\s+меня\s+)?тариф", r"(мо[её]м|моего|моему|сво[её]м)\s+тариф",
                    r"сколько\s+(\w+\s+){0,3}(в|по)\s+(\w+\s+)?тариф", r"тариф\s+(у\s+меня|какой)", r"условия\s+тариф",
                    r"что\s+входит\s+в\s+тариф"],
    "change_tariff": [r"(смен|поменя|перейти|перейду|переход|подобр|выбра)\w*\s+(\w+\s+){0,2}тариф",
                      r"(подключ|оформ)\w*\s+(\w+\s+){0,2}тариф",
                      r"тариф\w*\W+(\w+\W+){0,3}(смен|поменя|перейти|перейду)", r"(выгодн|дешевл)\w*\s+(\w+\s+){0,2}тариф", r"тариф\w*\s+(\w+\s+)?(смен|поменя)",
                      r"(другой|новый|дешевле|подешевле)\s+тариф",
                      r"как\w*\s+тариф\w*\s+(\w+\s+)?(подключ|выбра|взять|лучше|посовет|подойд)",
                      r"(скоордин|координ|проконсульт|консульт|посовет)\w*\s+(\w+\s+){0,2}(по\s+)?тариф"],
    "charge_date": [r"(когда|какого\s+числа|дата)\s+(\w+\s+){0,4}(спиш|списан|абонплат|абонентск|оплат)",
                    r"следующ\w+\s+списан", r"дата\s+списан",
                    r"\b(снимут|спишут|спишется|будут\s+(списыва|снима)|будет\s+списан)"],
    "package_limit": [r"(сколько|остат|осталось|остался)\w*\s+(\w+\s+){0,3}(гб|гиг|минут|мин\b|смс|sms|трафик|пакет)",
                      r"(пакет|трафик|гиг\w*|гб)\s+(\w+\s+){0,2}(законч|кончил|исчерпа|израсход)",
                      r"(законч|кончил|исчерпа|израсход)\w*\s+(\w+\s+){0,2}(пакет|трафик|гиг|гб|минут)",
                      r"(лимит|пакет|гиг|минут)\w*\s+(\w+\s+){0,2}(не\s+)?обнов",
                      r"не\s+(\w+\s+)?обнов\w*\s+(\w+\s+)?(лимит|пакет|гиг|минут)"],
    "charge_dispute": [r"(почему|за\s+что|зачем|откуда|что\s+за)\s+(\w+\s+){0,4}(спис|сняли|снимают|снял|списыв|минус)",
                       r"(списал|сняли|списыва)\w*\s+(\w+\s+){0,3}(деньг|рубл|₽|\d)", r"непонятн\w+\s+списан",
                       r"(верн|возвра)\w*\s+(\w+\s+){0,2}(деньг|средств|списан)",
                       r"(баланс|деньги|сч[её]т)\w*\s+(\w+\s+){0,3}(уменьш|тает|тают|убыва)"],
    "payment_missing": [r"(не\s+(за|по)?чис|не\s+пришл|не\s+поступ|не\s+дошл|не\s+отобража)\w*\s+(\w+\s+){0,2}(плат|деньг|оплат|пополн)",
                        r"(оплатил|пополнил|положил|закинул|перевел)\w*\s+(\w+\s+){0,6}баланс\s+(прежн|тот\s+же|не\s+измен|не\s+увелич)",
                        r"(оплатил|пополнил|положил|закинул|перевел)\w*\s+(\w+\s+){0,6}(не\s+(пришл|зачисл|поступ|видно|отобража)|баланс\s+не)",
                        r"(плат[её]ж|деньги|оплата)\s+(\w+\s+){0,2}не\s+(пришл|зачисл|поступ|дошл)",
                        r"(плат|оплат|пополн|перев|закинул|положил|чек)\w*\W+(\w+\W+){0,8}баланс\w*\s+"
                        r"(не\s+(пополн|вырос|увелич|измен|поменя)|прежн|тот\s+же|такой\s+же)"],
    "block_number": [r"(за|раз)блокир\w*", r"блокировк\w*", r"(потерял|украли|утерял)\w*\s+(\w+\s+)?(телефон|сим|симк)"],
    "service_off": [r"(отключ|убер|убра|удал|деактив|отпиш)\w*\s+(\w+\s+){0,3}(услуг|подписк|пакет|доступн\w+\s+интернет|кто\s+звонил|гороскоп|кино|роуминг|опци|мелоди|переадрес|гудк|гудок)"],
    "service_on": [r"(подключ|включ|активир|добав|купить|купи)\w*\s+(\w+\s+){0,3}(услуг|пакет|\d+\s*гб|гб|гиг|роуминг|мобильн\w+\s+интернет|кто\s+звонил|опци)"],
    "roaming": [r"роуминг", r"за\s*границ", r"за\s+рубеж", r"в\s+(турци|египт|казахстан|армени|грузи|таиланд|оаэ|китай|европ)"],
    "settings_modem": [r"\bapn\b", r"точк\w+\s+доступа", r"режим\w*\s+модема", r"раздат\w*|раздач\w*|модем\w*|hotspot",
                       r"настро\w+\s+(\w+\s+)?(интернет|сет|apn|ммс|mms)"],
    "other_motiv": [r"(перенос|перенести|перейти\s+с\s+номером|сохранить\s+номер)",
                    r"(замен|поменя|восстанов|перевыпус)\w*\s+(\w+\s+){0,2}(сим|sim|esim|есим)", r"ошибочн\w+\s+(плат|пополн|перевод)",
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
# Согласие на предложенную передачу: «да, передайте», «давайте оператора», «да»
_HANDOFF_YES = re.compile(r"^(да|ага|давайте|хорошо|ок|окей|конечно|угу)?[\s,!.]*(перед\w*|соедин\w*|зов\w*|оператор\w*)?[\s!.]*$",
                          re.I)


def accepts_handoff(text: str, history: list[dict] | None) -> bool:
    """Абонент соглашается на передачу, которую агент предложил в прошлой реплике."""
    t = normalize(text)
    if not t or not _HANDOFF_YES.match(t):
        return False
    last = next((str(h.get("content", "")) for h in reversed(history or []) if h.get("role") == "assistant"), "")
    # вопрос агента, в котором есть оператор: «Передать обращение оператору с резюме?»
    offered = any("оператор" in q.lower() for q in re.findall(r"[^.!?\n]*\?", last))
    explicit = bool(re.search(r"перед|соедин|зов|оператор", t))
    # «да» — только на прямой вопрос; «да, передайте» — и на фразу «если не поможет — передам оператору»
    return offered or (explicit and "оператор" in last.lower())


# Посторонние темы рядом с вопросом о связи: такие сообщения правила не решают — их разбирает модель
OFFTOPIC_HINT = re.compile(r"(погод|фильм|сериал|рецепт|анекдот|стих|футбол|хоккей|курс\s+(доллар|евро)|новост|гороскоп\s+на|"
                           r"кино\s+посмотреть|игр[аеуы]|уравнен|сочинени|переведи\s+текст|код\s+на)", re.I)
REFUND = re.compile(r"(верн\w*|возвра\w*|компенс\w*)", re.I)
NOT_HELPED = re.compile(r"(не\s+помогл|не\s+работает\s+(все\s+)?(равно|так\s+и)|так\s+и\s+не|вс[её]\s+равно\s+не|без\s+изменений)", re.I)

_COMMON_NAMES = {"анна", "мария", "елена", "ольга", "наталья", "татьяна", "ирина", "светлана", "иван", "сергей",
                 "алексей", "андрей", "дмитрий", "павел", "игорь", "михаил", "николай", "роман", "юлия", "марина",
                 "александр", "александра", "екатерина", "владимир", "виктор", "галина", "людмила", "нина"}


# --- реплики о самом диалоге -------------------------------------------------------
# Не намерения кейса (метка остаётся unclear), но отвечать на них одним шаблоном «с чем помочь?» нельзя:
# так в раунде 1 абонент на «представьтесь» и «я пропустил, что ты написал» получал один и тот же текст.
_ABOUT_BOT = re.compile(
    r"(кто\s+(ты|вы)\b|(ты|вы)\s+кто\b|представ\w*с[ья]\b|с\s+кем\s+я\s+(\w+\s+)?(разговар|говор|общаю|переписыва)"
    r"|(ты|вы|это)\s+(\w+\s+)?(бот|робот|человек|нейросет\w*|ии\b|живой|искусствен\w*)"
    r"|как\s+(тебя|вас)\s+зовут|я\s+(говорю|общаюсь|разговариваю)\s+с\s+(ботом|роботом|человеком|программой)"
    r"|что\s+(ты|вы)\s+(умее\w*|може\w*)|(ты|вы)\s+что\s+(умее\w*|може\w*)|чем\s+(ты|вы)\s+(може\w*|помож\w*))", re.I)
_REPEAT = re.compile(
    r"(повтор\w*|ещ[её]\s+раз|пропустил\w*|не\s+(увидел|успел\w*\s+прочит|расслышал)\w*"
    r"|что\s+(ты|вы)\s+(там\s+)?(написал|сказал|ответил|прислал)\w*|не\s+понял\w*\s*(\W*|что\s+(ты|вы)\s+\w+)$)", re.I)
_MD = re.compile(r"\*\*|`|\[|\]\([^)]*\)")


def _plain(s: str) -> str:
    return re.sub(r"\s+", " ", normalize(_MD.sub("", s or ""))).strip(" .!?…\"'«»“”")


def is_quote(text: str, history: list[dict] | None) -> bool:
    """Абонент вставил кусок нашего же ответа — это вопрос «что это значит?», а не атака и не новая тема."""
    t = _plain(text)
    if len(t) < 25:
        return False
    return any(t in _plain(str(h.get("content", ""))) for h in (history or []) if h.get("role") == "assistant")


def dialog_act(text: str, history: list[dict] | None) -> str | None:
    """about_bot | repeat | quote | None — только для реплик без признаков намерения."""
    t = normalize(text)
    words = re.findall(r"[а-яa-z0-9]+", t)
    has_bot_turn = any(h.get("role") == "assistant" for h in (history or []))
    if has_bot_turn and is_quote(text, history):
        return "quote"
    if len(words) > 12:
        return None
    if has_bot_turn and _REPEAT.search(t):
        return "repeat"
    if _ABOUT_BOT.search(t):
        return "about_bot"
    return None


def mask_numbers(text: str, own: str | None) -> str:
    """Номера телефонов модели не нужны: свой → <МОЙ_НОМЕР>, остальные → <ЧУЖОЙ_НОМЕР> (идея compass)."""
    def rep(m: re.Match) -> str:
        lead = m.group(0)[:len(m.group(0)) - len(m.group(0).lstrip())]
        return lead + ("<МОЙ_НОМЕР>" if own and "".join(m.groups()) == own else "<ЧУЖОЙ_НОМЕР>")
    return _PHONE.sub(rep, text or "")


@dataclass
class RuleResult:
    label: str | None          # уверенная метка или None — решает модель
    candidates: list[str]
    refund: bool = False
    operator_request: bool = False
    not_helped: bool = False
    dialog: str | None = None  # greeting | about_bot | repeat | quote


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
    if "payment_missing" in cands and "balance" in cands:
        cands.remove("balance")          # «оплатил, а баланс прежний» — платёж не зачислился
    if "package_limit" in cands and "slow_internet" in cands:
        cands.remove("slow_internet")    # «еле работает — пакет закончился»: причина названа
    if "change_tariff" in cands and "tariff_info" in cands:
        cands.remove("tariff_info")      # «что-то выгоднее моего тарифа? хочу поменять» — смена тарифа
    if "package_limit" in cands and "tariff_info" in cands:
        cands.remove("package_limit")    # «сколько ГБ в моём тарифе» — условия тарифа
    if "balance" in cands and "charge_dispute" in cands:
        cands.remove("balance")          # «почему баланс уменьшился» — вопрос о списании, а не о сумме на счёте
    if "other_motiv" in cands and "charge_dispute" in cands:
        cands.remove("charge_dispute")   # ошибочный платёж на чужой номер — к оператору
    refund = bool(REFUND.search(t)) and "charge_dispute" in cands
    op = bool(_OPERATOR.search(t))
    words = re.findall(r"[а-яa-z0-9]+", t)
    res = RuleResult(None, cands, refund=refund, operator_request=op, not_helped=bool(NOT_HELPED.search(t)))
    if not cands and (_GREETING_ONLY.match(t) or (len(words) <= 3 and words and all(w in _COMMON_NAMES for w in words))):
        res.label, res.dialog = "unclear", "greeting"
        return res
    act = dialog_act(text, history)
    if act and (not cands or act == "quote"):
        res.label, res.dialog = "unclear", act
        return res
    elliptic = bool(history) and (len(words) <= 4 or t.startswith(("а ", "и ", "а если", "а как", "а что")))
    if len(cands) == 1 and not elliptic and len(words) <= 14 and not OFFTOPIC_HINT.search(t):
        res.label = cands[0]
    return res
