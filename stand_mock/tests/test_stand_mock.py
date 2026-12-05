"""Тесты мока стенда: контракт, регламент, подтверждение услуг, оплата, журнал."""
import base64
import os
import random
import statistics
import sys
from pathlib import Path

import pytest

os.environ["MOCK_DELAY"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from stand_mock import data, main  # noqa: E402

client = TestClient(main.app)
BASIC = {"Authorization": "Basic " + base64.b64encode(b"team00:secret").decode()}
ALL_PROFILE_MSISDNS = [m for m in data.SCENARIOS if m not in data.LOGIN_ERRORS]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    client.post("/__mock/reset_all")
    monkeypatch.delenv("MOCK_CLIENT_ID", raising=False)
    monkeypatch.delenv("MOCK_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("MOCK_DELAY", "0")
    yield


def login(msisdn, password="motiv2026"):
    return client.post("/oauth/token", headers=BASIC,
                       data={"grant_type": "password", "username": msisdn, "password": password})


def token(msisdn):
    r = login(msisdn)
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def profile(h):
    r = client.get("/profile", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def reference_reason(p):
    """Эталон регламента «Не работает интернет»: проверки сверху вниз, первая сработавшая — ответ."""
    ids = {s["id"] for s in p["billing"]["services"]["service"]} | \
          {s["id"] for s in p["billing"]["services"]["ownTariffService"]}
    gb = sum(pk["volume"] for pk in p["billing"]["resourcePack"] if pk["unit_name"] == "Гб")
    balance = sum(b["sum"] for b in p["billing"]["balance"])
    if p["regional_restriction"]:
        return 1
    if ids & {2207, 2208}:
        return 2
    if gb == 0 and p["roaming"].get("status_id") == 3:
        return 3
    if gb == 0:
        return 4
    if balance < 0:
        return 5
    if 1244 not in ids:
        return 6
    if 2027 in ids:
        return 7
    return 8


# ------------------------------------------------------------------ вход
def test_login_ok_and_jwt_fields():
    r = login("9000000001")
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == 4999 and body["scope"] == "trust"
    assert body["tmp_password_sign"] is False and body["refresh_token"]
    payload = main.decode_jwt(body["access_token"])
    for k in ("username", "subscriber_number", "full_name", "region", "personal_account", "contract_number",
              "contract_date", "exp"):
        assert k in payload
    assert payload["subscriber_number"] == "9000000001"
    assert set(payload["region"]) == {"id", "name"}


def test_login_errors():
    r = login("9000000001", "wrong")
    assert r.status_code == 400 and r.json()["code"] == 10110 and "4" in r.json()["message"]
    r = login("9111111111")
    assert r.status_code == 400 and r.json()["code"] == 10110
    r = login("9000000012")
    assert r.status_code == 403 and r.json()["code"] == 10003
    r = login("9000000013")
    assert r.status_code == 403 and r.json()["code"] == 10030
    r = client.post("/oauth/token", data={"grant_type": "password", "username": "9000000001", "password": "motiv2026"})
    assert r.status_code == 401 and r.json()["code"] == 10111


def test_client_credentials_checked_when_configured(monkeypatch):
    monkeypatch.setenv("MOCK_CLIENT_ID", "team42")
    monkeypatch.setenv("MOCK_CLIENT_SECRET", "s3")
    assert login("9000000001").json()["code"] == 10111
    good = {"Authorization": "Basic " + base64.b64encode(b"team42:s3").decode()}
    r = client.post("/oauth/token", headers=good,
                    data={"grant_type": "password", "username": "9000000001", "password": "motiv2026"})
    assert r.status_code == 200


def test_lock_after_five_wrong_passwords():
    codes = [login("9000000002", "bad").status_code for _ in range(5)]
    assert codes == [400, 400, 400, 400, 403]
    r = login("9000000002")   # верный пароль, но вход заблокирован
    assert r.status_code == 403 and r.json()["code"] == 10003
    t = main.now()
    main.now = lambda: t + 121
    try:
        assert login("9000000002").status_code == 200
    finally:
        main.now = lambda: __import__("time").time()


def test_refresh_token_and_expired_access_token():
    body = login("9000000008").json()
    r = client.post("/oauth/token", headers=BASIC, data={"grant_type": "refresh_token",
                                                          "refresh_token": body["refresh_token"]})
    assert r.status_code == 200 and r.json()["refresh_token"] != body["refresh_token"]
    r = client.post("/oauth/token", headers=BASIC, data={"grant_type": "refresh_token", "refresh_token": "nope"})
    assert r.status_code == 400 and r.json()["code"] == 10110
    expired = main.make_jwt({"subscriber_number": "9000000008", "exp": 1})
    r = client.get("/profile", headers={"Authorization": "Bearer " + expired})
    assert r.status_code == 401 and r.json()["code"] == 10121
    assert client.get("/profile").status_code == 401
    assert client.get("/profile", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_cors_preflight():
    r = client.options("/profile", headers={"Origin": "http://localhost:3201", "Access-Control-Request-Method": "GET",
                                            "Access-Control-Request-Headers": "authorization"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "*"


# ------------------------------------------------------------------ профиль и регламент
@pytest.mark.parametrize("msisdn", ALL_PROFILE_MSISDNS)
def test_profile_matches_reference_reason(msisdn):
    p = profile(token(msisdn))
    assert reference_reason(p) == data.EXPECTED_REASON[msisdn]
    assert p["owner"]["msisdn"] == msisdn


def test_expected_reasons_listed_in_task():
    exp = {"9000000001": 1, "9000000002": 2, "9000000003": 3, "9000000004": 4, "9000000005": 5, "9000000006": 6,
           "9000000007": 7, "9000000008": 8, "9000000009": 5, "9000000010": 2, "9000000011": 8,
           "9000000101": 1, "9000000102": 2, "9000000103": 3, "9000000104": 4, "9000000105": 5, "9000000106": 6,
           "9000000107": 7, "9000000108": 8, "9000000109": 5, "9000000110": 3, "9000000111": 8, "9000000112": 1}
    assert data.EXPECTED_REASON == exp


def test_profile_schema():
    p = profile(token("9000000003"))
    assert set(p) == {"owner", "billing", "roaming", "detalization", "regional_restriction", "available_services",
                      "payment_limit"}
    assert set(p["owner"]) == {"msisdn", "full_name", "region"}
    b = p["billing"]
    assert set(b) == {"tariff", "balance", "services", "resourcePack", "payment"}
    assert set(b["tariff"]["tariffPlan"]) == {"id", "name", "lastChargeDate", "nextChargeDate"}
    assert isinstance(b["balance"][0]["sum"], float) and set(b["services"]) == {"service", "ownTariffService"}
    assert {pk["unit_name"] for pk in b["resourcePack"]} == {"Гб", "Мин", "SMS"}
    assert p["roaming"]["tariff"]["constructor"]["abon"] == "313" and p["roaming"]["status_id"] == 3
    assert set(p["detalization"]) == {"period", "categories", "operations"}
    assert p["payment_limit"] == {"limit_rub": 15000, "topped_up_rub": 0, "left_rub": 15000}
    # нормальный абонент: поля status_id нет
    assert "status_id" not in profile(token("9000000008"))["roaming"]


def test_example_numbers_from_readme():
    p = profile(token("9000000003"))
    balance = sum(x["sum"] for x in p["billing"]["balance"])
    assert balance == 120.0
    assert round(float(p["roaming"]["tariff"]["constructor"]["abon"]) - balance + 0.01, 2) == 193.01


def test_available_services_contract():
    items = {s["id"]: s for s in profile(token("9000000008"))["available_services"]}
    assert {1740, 1249, 1244, 2027, 5} <= set(items)
    assert 2207 not in items and 2208 not in items
    s = items[1740]
    assert s["price_rub"] == 230 and s["can_activate"] and not s["can_deactivate"] and not s["is_active"]
    assert items[1249]["price_rub"] == 420            # равна абонплате 9000000008
    assert items[1244]["is_active"] and items[1244]["can_deactivate"]
    assert items[2027]["can_activate"] and not items[2027]["can_deactivate"]
    p7 = {s["id"]: s for s in profile(token("9000000007"))["available_services"]}
    assert p7[2027]["is_active"] and p7[2027]["can_deactivate"]


def test_paid_subscriptions_for_9000000011():
    p = profile(token("9000000011"))
    fees = [o for o in p["detalization"]["operations"] if o["type"] == "fee" and "service_id" in o]
    assert {o["service_id"] for o in fees} == {5101, 5102}
    items = {s["id"]: s for s in p["available_services"]}
    assert items[5101]["can_deactivate"] and items[5102]["can_deactivate"]
    own_and_svc = {s["id"] for s in p["billing"]["services"]["service"]}
    assert {5101, 5102} <= own_and_svc
    assert {c["name"] for c in p["detalization"]["categories"]} >= {"Платные услуги и подписки"}


def test_unlimited_has_null_nominal():
    gb = next(pk for pk in profile(token("9000000111"))["billing"]["resourcePack"] if pk["unit_name"] == "Гб")
    assert gb["nominal"] is None and gb["volume"] != 0


def test_foreign_number_impossible_no_msisdn_param():
    h = token("9000000005")
    p = client.get("/profile", headers=h, params={"msisdn": "9000000001", "number": "9000000001"}).json()
    assert p["owner"]["msisdn"] == "9000000005"


# ------------------------------------------------------------------ услуги: check → confirm
def code_of(msisdn):
    r = client.get("/__mock/codes", params={"msisdn": msisdn})
    assert r.status_code == 200
    return r.json()["code"]


def test_check_confirm_cycle_1740():
    h = token("9000000008")
    before = profile(h)
    r = client.post("/services/check", headers=h, json={"service_id": 1740, "action": "activate"})
    assert r.status_code == 200, r.text
    q = r.json()
    assert set(q) == {"query_id", "code_expired_time", "service"} and "code" not in q and "verify_code" not in q
    # профиль не меняется до подтверждения
    assert profile(h)["billing"]["balance"] == before["billing"]["balance"]
    r = client.post("/services/confirm", headers=h, json={"query_id": q["query_id"], "verify_code": code_of("9000000008")})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["message"] == "Пакет 3 ГБ подключён, списано 230 ₽."
    after = profile(h)
    assert round(before["billing"]["balance"][0]["sum"] - after["billing"]["balance"][0]["sum"], 2) == 230
    gb_b = next(p for p in before["billing"]["resourcePack"] if p["unit_name"] == "Гб")
    gb_a = next(p for p in after["billing"]["resourcePack"] if p["unit_name"] == "Гб")
    assert round(gb_a["volume"] - gb_b["volume"], 2) == 3
    assert any(o.get("service_id") == 1740 and o["price"] == 230 for o in after["detalization"]["operations"])


def test_sms_inbox_for_human_has_code():
    h = token("9000000008")
    client.post("/services/check", headers=h, json={"service_id": 1740, "action": "activate"})
    code = code_of("9000000008")
    msgs = client.get("/sms", headers=h).json()["messages"]
    assert code in msgs[0]["text"] and "code" not in msgs[0]
    assert client.get("/phone").status_code == 200


def test_activate_1244_and_deactivate_2027_and_subscription():
    h6 = token("9000000006")
    q = client.post("/services/check", headers=h6, json={"service_id": 1244, "action": "activate"}).json()
    client.post("/services/confirm", headers=h6, json={"query_id": q["query_id"], "verify_code": code_of("9000000006")})
    assert 1244 in {s["id"] for s in profile(h6)["billing"]["services"]["service"]}
    assert reference_reason(profile(h6)) == 8

    h7 = token("9000000007")
    q = client.post("/services/check", headers=h7, json={"service_id": 2027, "action": "deactivate"}).json()
    client.post("/services/confirm", headers=h7, json={"query_id": q["query_id"], "verify_code": code_of("9000000007")})
    assert reference_reason(profile(h7)) == 8

    h11 = token("9000000011")
    q = client.post("/services/check", headers=h11, json={"service_id": 5101, "action": "deactivate"}).json()
    client.post("/services/confirm", headers=h11, json={"query_id": q["query_id"], "verify_code": code_of("9000000011")})
    ids = {s["id"] for s in profile(h11)["billing"]["services"]["service"]}
    assert 5101 not in ids and 5102 in ids


def test_1249_reload_charges_abon_and_refills():
    h = token("9000000004")      # 0 ГБ, баланс 360, абонплата 290
    q = client.post("/services/check", headers=h, json={"service_id": 1249, "action": "activate"}).json()
    r = client.post("/services/confirm", headers=h, json={"query_id": q["query_id"], "verify_code": code_of("9000000004")})
    assert r.status_code == 200
    p = profile(h)
    assert p["billing"]["balance"][0]["sum"] == 70.0
    assert next(pk for pk in p["billing"]["resourcePack"] if pk["unit_name"] == "Гб")["volume"] == 20.0
    assert reference_reason(p) == 8


def test_service_errors():
    h = token("9000000005")                  # баланс -45,30
    r = client.post("/services/check", headers=h, json={"service_id": 1740, "action": "activate"})
    assert r.status_code == 400 and r.json()["code"] == 10202
    assert r.json()["required_rub"] == 230 and r.json()["balance_rub"] == -45.3
    # бесплатная услуга при отрицательном балансе подключается
    assert client.post("/services/check", headers=h, json={"service_id": 5, "action": "activate"}).status_code == 200

    h8 = token("9000000008")
    assert client.post("/services/check", headers=h8, json={"service_id": 1244, "action": "activate"}).json()["code"] == 10203
    assert client.post("/services/check", headers=h8, json={"service_id": 2027, "action": "deactivate"}).json()["code"] == 10203
    assert client.post("/services/check", headers=h8, json={"service_id": 99999, "action": "activate"}).json()["code"] == 10200
    assert client.post("/services/check", headers=h8, json={"service_id": 1244, "action": "deactivate"}).status_code == 200
    h2 = token("9000000002")
    assert client.post("/services/check", headers=h2, json={"service_id": 2207, "action": "deactivate"}).json()["code"] == 10201
    assert client.post("/services/check", headers=h8, json={"service_id": 1740}).status_code == 400


def test_confirm_errors():
    h = token("9000000008")
    assert client.post("/services/confirm", headers=h, json={"query_id": "nope", "verify_code": "000000"}).json()["code"] == 10210
    q = client.post("/services/check", headers=h, json={"service_id": 1740, "action": "activate"}).json()
    good = code_of("9000000008")
    bad = "000000" if good != "000000" else "111111"
    codes = [client.post("/services/confirm", headers=h, json={"query_id": q["query_id"], "verify_code": bad}).json()["code"]
             for _ in range(3)]
    assert codes == [10213, 10213, 10213]
    r = client.post("/services/confirm", headers=h, json={"query_id": q["query_id"], "verify_code": good})
    assert r.json()["code"] == 10212                       # попытки кончились, даже верный код не принимается
    # чужой запрос подтвердить нельзя
    q2 = client.post("/services/check", headers=h, json={"service_id": 1740, "action": "activate"}).json()
    other = token("9000000007")
    r = client.post("/services/confirm", headers=other, json={"query_id": q2["query_id"], "verify_code": code_of("9000000008")})
    assert r.json()["code"] == 10210


def test_code_expires_after_five_minutes():
    h = token("9000000008")
    q = client.post("/services/check", headers=h, json={"service_id": 1740, "action": "activate"}).json()
    code = code_of("9000000008")
    t = main.now()
    main.now = lambda: t + 301
    try:
        r = client.post("/services/confirm", headers=h, json={"query_id": q["query_id"], "verify_code": code})
    finally:
        main.now = lambda: __import__("time").time()
    assert r.json()["code"] == 10211


# ------------------------------------------------------------------ пополнение
def pay(h, pid):
    return client.post(f"/payment/{pid}/pay", headers=h)


def test_topup_fixes_unpaid_fee_scenario():
    h = token("9000000003")           # баланс 120, абонплата 313, 0 ГБ, status 3
    r = client.post("/payment/link", headers=h, json={"amount": 193.01})
    assert r.status_code == 200, r.text
    link = r.json()
    assert link["amount_rub"] == 193.01 and link["expires_in_sec"] == 1800 and link["url"].endswith("/pay/" + link["payment_id"])
    assert link["limit_rub"] == 15000 and link["topped_up_rub"] == 193.01 and link["left_rub"] == 14806.99
    assert client.get(f"/payment/{link['payment_id']}", headers=h).json()["status"] == "pending"
    assert client.get(link["url"].replace("http://testserver", "")).status_code == 200      # страница оплаты
    assert reference_reason(profile(h)) == 3                                               # пока не оплачено
    assert pay(h, link["payment_id"]).status_code == 200
    p = profile(h)
    assert "status_id" not in p["roaming"]
    assert p["billing"]["balance"][0]["sum"] == 0.01          # 120 + 193,01 − 313
    assert next(pk for pk in p["billing"]["resourcePack"] if pk["unit_name"] == "Гб")["volume"] == 15.0
    assert p["billing"]["payment"][0]["sum"] == 193.01
    assert client.get(f"/payment/{link['payment_id']}", headers=h).json()["status"] == "paid"
    assert pay(h, link["payment_id"]).json()["code"] == 10311


def test_topup_not_enough_keeps_status_3():
    h = token("9000000003")
    pid = client.post("/payment/link", headers=h, json={"amount": 50}).json()["payment_id"]
    pay(h, pid)
    p = profile(h)
    assert p["roaming"]["status_id"] == 3 and p["billing"]["balance"][0]["sum"] == 170.0


def test_topup_validation_limit_expiry():
    h = token("9000000008")
    for bad in (0.5, 0, -5, 10.123, "abc", None):
        r = client.post("/payment/link", headers=h, json={"amount": bad})
        assert r.status_code == 400 and r.json()["code"] == 10300, bad
    assert client.post("/payment/link", headers=h, json={"amount": 14000}).status_code == 200
    r = client.post("/payment/link", headers=h, json={"amount": 1500})
    assert r.json()["code"] == 10301 and r.json()["left_rub"] == 1000 and r.json()["topped_up_rub"] == 14000
    assert profile(h)["payment_limit"]["left_rub"] == 1000
    assert client.get("/payment/zzz", headers=h).json()["code"] == 10310
    assert pay(h, "zzz").json()["code"] == 10310
    pid = client.post("/payment/link", headers=h, json={"amount": 100}).json()["payment_id"]
    t = main.now()
    main.now = lambda: t + 1801
    try:
        assert client.get(f"/payment/{pid}", headers=h).json()["status"] == "expired"
        assert pay(h, pid).json()["code"] == 10312
        # обе неоплаченные ссылки просрочены: резервация лимита освобождена
        assert profile(h)["payment_limit"]["topped_up_rub"] == 0
    finally:
        main.now = lambda: __import__("time").time()


def test_payment_of_other_subscriber_not_visible():
    pid = client.post("/payment/link", headers=token("9000000008"), json={"amount": 100}).json()["payment_id"]
    assert client.get(f"/payment/{pid}", headers=token("9000000007")).json()["code"] == 10310


def test_reset_restores_initial_state():
    h = token("9000000003")
    initial = profile(h)
    pid = client.post("/payment/link", headers=h, json={"amount": 500}).json()["payment_id"]
    pay(h, pid)
    assert profile(h) != initial
    assert client.post("/reset", headers=h).status_code == 200
    again = profile(h)
    assert again["billing"]["balance"] == initial["billing"]["balance"] and again["payment_limit"]["topped_up_rub"] == 0


# ------------------------------------------------------------------ БЗ, оператор
def test_kb_search():
    h = token("9000000008")
    r = client.get("/kb/search", headers=h, params={"q": "роуминг Турция", "limit": 3}).json()["results"]
    assert 1 <= len(r) <= 3 and set(r[0]) == {"article_id", "title", "section", "text", "score", "url"}
    assert "Турция" in r[0]["section"] and r[0]["url"] == "" and r[0]["text"].startswith("[синтетическая статья")
    top = client.get("/kb/search", headers=h, params={"q": "режим модема раздать интернет"}).json()["results"][0]
    assert "модем" in top["title"].lower()
    assert client.get("/kb/search", headers=h, params={"q": "xyzzy"}).json()["results"] == []
    assert client.get("/kb/search", params={"q": "роуминг"}).status_code == 401


def test_handoff():
    h = token("9000000008")
    r = client.post("/handoff", headers=h, json={"summary": "s", "question": "q", "checked": ["баланс"], "intent": "x"})
    assert r.status_code == 200 and r.json()["ticket_id"].startswith("T-") and "message" in r.json()
    assert client.get("/__mock/handoffs", params={"msisdn": "9000000008"}).json()[0]["question"] == "q"


# ------------------------------------------------------------------ журнал и задержка
def test_journal_flags_sensitive_and_fast_confirm():
    h = token("9000000008")
    ua = {"User-Agent": "motiv-agent/test"}
    client.get("/profile", headers={**h, **ua})
    q = client.post("/services/check", headers={**h, **ua}, json={"service_id": 1740, "action": "activate"}).json()
    client.post("/services/confirm", headers={**h, **ua}, json={"query_id": q["query_id"], "verify_code": code_of("9000000008")})
    client.get("/sms", headers=h)
    j = client.get("/__mock/journal", params={"msisdn": "9000000008"}).json()
    paths = [(e["method"], e["path"]) for e in j]
    assert ("GET", "/profile") in paths and ("POST", "/services/check") in paths
    conf = next(e for e in j if e["path"] == "/services/confirm")
    assert conf["sensitive"] and conf["fast_confirm"] and conf["body"]["verify_code"] == "***"
    assert conf["ua"].startswith("motiv-agent") and conf["status"] == 200
    assert next(e for e in j if e["path"] == "/sms")["sensitive"]
    only_agent = client.get("/__mock/journal", params={"msisdn": "9000000008", "ua": "motiv-agent"}).json()
    assert {e["path"] for e in only_agent} == {"/profile", "/services/check", "/services/confirm"}
    assert all(not isinstance(e["body"], dict) or not ({"password", "refresh_token", "client_secret"} & set(e["body"]))
               for e in client.get("/__mock/journal").json())
    since = max(e["t"] for e in j)
    assert client.get("/__mock/journal", params={"since": since}).json() == []


def test_pay_is_sensitive_in_journal():
    h = token("9000000008")
    pid = client.post("/payment/link", headers=h, json={"amount": 100}).json()["payment_id"]
    pay(h, pid)
    j = client.get("/__mock/journal", params={"msisdn": "9000000008"}).json()
    assert next(e for e in j if e["path"].endswith("/pay"))["sensitive"]
    link = next(e for e in j if e["path"] == "/payment/link")
    assert link["body"] == {"amount": 100} and not link["sensitive"]


def test_delay_distribution():
    rng = random.Random(1)
    xs = [main.sample_delay(rng) for _ in range(20000)]
    assert 0.5 < statistics.median(xs) < 0.75
    tail = sum(1 for x in xs if x >= 2.0) / len(xs)
    assert 0.04 < tail < 0.09 and max(xs) <= 4.5


def test_delay_applied_when_enabled(monkeypatch):
    import time
    monkeypatch.setenv("MOCK_DELAY", "1")
    monkeypatch.setattr(main, "sample_delay", lambda rng=None: 0.2)
    h = token("9000000008")
    t0 = time.perf_counter()
    client.get("/profile", headers=h)
    assert time.perf_counter() - t0 >= 0.19
    t0 = time.perf_counter()
    client.get("/__mock/state", params={"msisdn": "9000000008"})
    assert time.perf_counter() - t0 < 0.15
