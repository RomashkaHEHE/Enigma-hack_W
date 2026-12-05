"""Термины организаторов: как Мотив сам называет услуги в базе знаний и документах кейса.

Шаги:
1. --fetch собирает снимок базы знаний в kb_snapshot.json: живой стенд (GET /kb/search по названиям и вариантам
   из services.jsonl и по общим запросам) и мок (stand_mock/kb.py, разбирается через ast). Без --fetch берется
   готовый снимок, сеть не нужна.
2. Из статей снимка и документов кейса вытаскиваются названия услуг, пакетов, опций и подписок: текст в кавычках
   и слова с заглавной буквы после слов «услуга», «опция», «пакет», «подписка», «функция», плюс код рядом.
3. Термины сопоставляются с записями services.jsonl, результат пишется в kb_terms.json.
4. --apply дописывает в services.jsonl варианты с source "kb". Чужие строки файла остаются байт в байт.

К стенду скрипт ходит только на /oauth/token и /kb/search. Доступ читается из переменных окружения STAND_URL,
CLIENT_ID, CLIENT_SECRET или из файла --env; значения нигде не печатаются и не сохраняются. Пароль тестового
абонента берется из --password или STAND_PASSWORD (он есть в README комплекта).

Запуск: python -X utf8 variants/compass/lexicon/build_kb_terms.py [--fetch] [--apply]
"""
from __future__ import annotations

import argparse
import ast
import base64
import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL = HERE.parents[3]  # папка, где рядом лежат репозиторий, team-kit и решение команды
COMPASS_SRC = REAL / "reshenie_commani" / "Enigma" / "variants" / "compass"
DEFAULT_ENV = COMPASS_SRC / ".env"
DEFAULT_MOCK_KB = COMPASS_SRC / "stand_mock" / "kb.py"
DEFAULT_LEXICON = HERE / "services.jsonl"
DEFAULT_SNAPSHOT = HERE / "kb_snapshot.json"

ALLOWED_PATHS = ("/oauth/token", "/kb/search")
PAUSE = 0.6  # секунд между запросами: не чаще пары в секунду
GENERAL_QUERIES = ["услуги", "подписки", "пакеты", "опции", "отключить услугу", "подключить услугу",
                   "подключить пакет", "платные услуги", "платные подписки", "дополнительный пакет",
                   "как отключить подписку", "управление услугами"]


def norm(text: str) -> str:
    return " ".join(re.findall(r"[a-zа-я0-9]+", (text or "").lower().replace("ё", "е")))


def read_lexicon(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# --- живой стенд ---
def stand_access(env_file: Path) -> dict[str, str]:
    """три значения доступа: сначала окружение, потом файл; наружу не выводятся."""
    keys = ("STAND_URL", "CLIENT_ID", "CLIENT_SECRET")
    got = {k: os.environ[k] for k in keys if os.environ.get(k)}
    if len(got) < len(keys) and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() in keys:
                    got.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    missing = [k for k in keys if not got.get(k)]
    if missing:
        raise SystemExit("нет доступа к стенду, не заданы: " + ", ".join(missing))
    return got


class Stand:
    """только вход и поиск по базе знаний; другие адреса стенда вызвать нельзя."""

    def __init__(self, access: dict[str, str], username: str, password: str, timeout: float = 30.0):
        self._url = access["STAND_URL"].rstrip("/")
        self._basic = base64.b64encode(f"{access['CLIENT_ID']}:{access['CLIENT_SECRET']}".encode()).decode()
        self._login = {"grant_type": "password", "username": username, "password": password}
        self._timeout = timeout
        self._token = ""
        self.requests = 0

    def _call(self, path: str, *, query: dict | None = None, form: dict | None = None, auth: str) -> dict:
        if path not in ALLOWED_PATHS:
            raise PermissionError(f"вызов {path} запрещен")
        url = self._url + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = urllib.parse.urlencode(form).encode() if form else None
        req = urllib.request.Request(url, data=data, headers={"Authorization": auth,
                                                              "User-Agent": "compass-lexicon/1.0"})
        kind = ""
        for attempt in range(4):  # сеть до стенда рвется, повторяем с растущей паузой
            time.sleep(PAUSE + 2 * attempt)
            self.requests += 1
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    # в сообщение идет только код: адрес и заголовки не показываем
                    raise RuntimeError(f"стенд ответил {e.code} на {path}") from None
                kind = f"HTTP {e.code}"
            except Exception as e:  # noqa: BLE001  текст чужой ошибки может содержать адрес, берем только тип
                kind = type(e).__name__
        raise RuntimeError(f"стенд недоступен на {path}: {kind}") from None

    def login(self) -> None:
        self._token = self._call("/oauth/token", form=self._login, auth="Basic " + self._basic)["access_token"]

    def search(self, q: str, limit: int = 5) -> list[dict]:
        if not self._token:
            self.login()
        for attempt in (0, 1):
            try:
                d = self._call("/kb/search", query={"q": q, "limit": limit}, auth="Bearer " + self._token)
                return [x for x in d.get("results") or [] if isinstance(x, dict)]
            except RuntimeError as e:
                if attempt or " 401 " not in str(e):
                    raise
                self.login()  # токен истек
        return []


def lexicon_queries(lexicon: list[dict]) -> list[str]:
    """название каждой услуги без пояснений и все ее варианты, затем общие запросы."""
    out: dict[str, str] = {}
    for r in lexicon:
        texts = [re.sub(r"\([^)]*\)|[«»\"]", " ", r.get("name") or "")] + [a["text"] for a in r.get("aliases") or []]
        for t in texts:
            t = " ".join(t.split())
            if t:
                out.setdefault(norm(t), t)
    for q in GENERAL_QUERIES:
        out.setdefault(norm(q), q)
    return list(out.values())


def fetch_live(stand: Stand, queries: list[str], limit: int) -> tuple[list[dict], int]:
    """фрагменты статей по всем запросам; потом один круг по заголовкам найденных статей."""
    found: dict[tuple, dict] = {}

    def run(qs: list[str]) -> None:
        for n, q in enumerate(qs, 1):
            if n % 40 == 0:
                print(f"  {n} из {len(qs)}, фрагментов {len(found)}", flush=True)
            for x in stand.search(q, limit):
                key = (x.get("article_id"), x.get("section") or "", x.get("text") or "")
                item = found.setdefault(key, {"origin": "live", "article_id": x.get("article_id"),
                                              "title": x.get("title") or "", "section": x.get("section") or "",
                                              "text": x.get("text") or "", "queries": []})
                if len(item["queries"]) < 5:
                    item["queries"].append(q)

    run(queries)
    asked = {norm(q) for q in queries}
    titles = list(dict.fromkeys(f["title"] for f in found.values() if f["title"] and norm(f["title"]) not in asked))
    run(titles)
    return list(found.values()), len(queries) + len(titles)


# --- мок базы знаний ---
def read_mock_kb(path: Path) -> list[dict]:
    """статьи мока из литерала ARTICLES, без импорта модуля."""
    if not path.is_file():
        return []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "ARTICLES" for t in node.targets):
            return [{"origin": "mock", "article_id": aid, "title": title, "section": section, "text": text,
                     "queries": []}
                    for aid, title, sections in ast.literal_eval(node.value) for section, text in sections]
    return []


def build_snapshot(args: argparse.Namespace, lexicon: list[dict]) -> dict:
    password = args.password or os.environ.get("STAND_PASSWORD")
    if not password:
        raise SystemExit("нужен пароль тестового абонента: --password или STAND_PASSWORD (см. README комплекта)")
    stand = Stand(stand_access(args.env), args.username, password)
    queries = lexicon_queries(lexicon)
    print(f"запросов к базе знаний: {len(queries)} и круг по заголовкам, пауза {PAUSE} с")
    live, asked = fetch_live(stand, queries, args.limit)
    live.sort(key=lambda f: (str(f["article_id"]), f["section"]))
    mock = read_mock_kb(args.mock_kb)
    return {"note": "снимок базы знаний для словаря услуг: origin live это статьи стенда хакатона, origin mock это "
                    "придуманные статьи из stand_mock/kb.py",
            "fetched": dt.date.today().isoformat(), "queries": asked, "limit": args.limit,
            "articles": live + mock}


# --- документы кейса ---
TESTOVOE = REAL.parent
DOCS = {"intents.md": TESTOVOE / "intents.md", "README.html": TESTOVOE / "README.html",
        "01-Кейс.docx": REAL / "01-Кейс.docx", "team-kit/README.md": REAL / "team-kit" / "README.md"}


def doc_text(path: Path) -> str:
    if not path.is_file():
        return ""
    if path.suffix == ".docx":
        import zipfile
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    t = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".html":
        t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S)
        t = re.sub(r"<[^>]+>", " ", t)
    return t


# --- извлечение терминов ---
KEY = r"(?:услуг\w*|опци\w*|пакет\w*|подписк\w*|функци\w*|сервис\w*)"
QUOTED = re.compile(r"[«\"]([А-ЯЁA-Z][^«»\"\n]{1,48})[»\"]")
CODE = re.compile(r"\b(\d{3,4})\b")


def stem(w: str) -> str:
    return w[:5]


def stems(text: str) -> frozenset:
    return frozenset(stem(w) for w in norm(text).split() if len(w) > 1)


def extract(texts: list[tuple[str, str]]) -> list[dict]:
    """термины: заглавное в кавычках рядом со словом-маркером услуги (в 40 знаках до) или с кодом рядом."""
    out: dict[str, dict] = {}
    for evidence, text in texts:
        for m in QUOTED.finditer(text):
            term = " ".join(m.group(1).split())
            if len(term.split()) > 6:
                continue
            before = text[max(0, m.start() - 40):m.start()].lower()
            around = text[max(0, m.start() - 30):m.end() + 30]
            codes = CODE.findall(around)
            if not re.search(KEY, before) and not codes:
                continue
            item = out.setdefault(norm(term), {"term": term, "evidence": [], "codes": set()})
            if evidence not in item["evidence"]:
                item["evidence"].append(evidence)
            item["codes"].update(codes)
    return [{**v, "codes": sorted(v["codes"])} for v in out.values()]


def bind(term: dict, lexicon: list[dict]) -> int | None:
    """индекс записи словаря: сперва по коду рядом, потом по совпадению основ с названием или вариантом."""
    st = stems(term["term"])
    if not st:
        return None
    names = [[r.get("name") or ""] + [a["text"] for a in r.get("aliases") or []] for r in lexicon]
    # сначала точное совпадение основ, потом вложение, и только потом код рядом плюс общее слово
    for test in (lambda s: s == st, lambda s: len(st) > 1 and st <= s):
        for i, ns in enumerate(names):
            if any(n and test(stems(n)) for n in ns):
                return i
    for i, r in enumerate(lexicon):
        if r.get("code") is not None and str(r["code"]) in term["codes"] and any(stems(n) & st for n in names[i]):
            return i
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="Термины организаторов из базы знаний и документов кейса")
    ap.add_argument("--fetch", action="store_true", help="заново собрать снимок с живого стенда и из мока")
    ap.add_argument("--env", type=Path, default=DEFAULT_ENV, help="файл с STAND_URL, CLIENT_ID, CLIENT_SECRET")
    ap.add_argument("--username", default="9000000001", help="тестовый абонент для входа")
    ap.add_argument("--password", default=None, help="пароль тестового абонента; иначе STAND_PASSWORD")
    ap.add_argument("--limit", type=int, default=5, help="фрагментов на запрос")
    ap.add_argument("--mock-kb", type=Path, default=DEFAULT_MOCK_KB)
    ap.add_argument("--lexicon", type=Path, default=DEFAULT_LEXICON)
    ap.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    ap.add_argument("--apply", action="store_true", help="дописать варианты kb в services.jsonl")
    ap.add_argument("--mock-only", action="store_true", help="снимок только из мока, без стенда")
    args = ap.parse_args()

    lexicon = read_lexicon(args.lexicon)
    if args.mock_only:
        snap = {"note": "только мок: живая база знаний не собрана", "fetched": dt.date.today().isoformat(),
                "articles": read_mock_kb(args.mock_kb)}
        args.snapshot.write_text(json.dumps(snap, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    elif args.fetch:
        snap = build_snapshot(args, lexicon)
        args.snapshot.write_text(json.dumps(snap, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    snap = json.loads(args.snapshot.read_text(encoding="utf-8"))
    arts = snap["articles"]
    for origin in ("live", "mock"):
        part = [a for a in arts if a["origin"] == origin]
        print(f"снимок, {origin}: фрагментов {len(part)}, статей {len({a['article_id'] for a in part})}")

    texts = [(("kb:" if a["origin"] == "live" else "mock-kb:") + str(a["article_id"]),
              f"{a['title']}\n{a['section']}\n{a['text']}") for a in arts]
    texts += [("doc:" + name, doc_text(p)) for name, p in DOCS.items()]
    terms = extract(texts)
    for t in terms:
        i = bind(t, lexicon)
        t["bound_code"] = lexicon[i].get("code") if i is not None else None
        t["bound_name"] = (lexicon[i].get("name") or lexicon[i].get("note", "")[:40]) if i is not None else None
        t["_i"] = i
    bound = [t for t in terms if t["_i"] is not None]
    print(f"терминов {len(terms)}, привязано {len(bound)}")
    (HERE / "kb_terms.json").write_text(json.dumps([{k: v for k, v in t.items() if k != "_i"} for t in terms],
                                                   ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if not args.apply:
        return
    # варианты kb дописываем только к привязанным записям; непривязанные термины остаются в kb_terms.json на ручной разбор
    added = 0
    for t in bound:
        r = lexicon[t["_i"]]
        have = {norm(r.get("name") or "")} | {norm(a["text"]) for a in r.get("aliases") or []}
        if norm(t["term"]) in have:
            continue
        r.setdefault("aliases", []).append({"text": t["term"].lower(), "source": "kb", "evidence": t["evidence"][0]})
        added += 1
    args.lexicon.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in lexicon), encoding="utf-8")
    print(f"в словарь добавлено вариантов kb: {added}")


if __name__ == "__main__":
    main()
