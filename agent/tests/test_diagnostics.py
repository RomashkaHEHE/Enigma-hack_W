"""Регламент «Не работает интернет»: 8 причин строго по порядку, суммы пополнения, кнопки только из профиля."""
from __future__ import annotations

from decimal import Decimal

import pytest

from motiv_agent import diagnostics as dg
from motiv_agent.config import Settings
from motiv_agent.profile import parse_profile

CFG = Settings(whitelist_url="https://example.test/white", captcha_url="https://example.test/captcha")

# эталон: абонент -> причина по регламенту (1–8); 9→5 (минус + нет 1244), 10→2 (2208 + 0 ГБ), 1xx — «скрытые» варианты мока
EXPECTED = {**{f"9000000{n:03d}": n for n in range(1, 9)}, "9000000009": 5, "9000000010": 2,
            **{f"9000000{100 + n}": n for n in range(1, 9)}, "9000000109": 5, "9000000110": 3, "9000000111": 8, "9000000112": 1}


@pytest.mark.parametrize("msisdn,reason", sorted(EXPECTED.items()))
def test_reason_by_regulation(profiles, msisdn, reason):
    d = dg.diagnose(parse_profile(profiles[msisdn]), CFG)
    assert d.reason == reason, (msisdn, d.title)


def test_checks_go_top_down_and_stop_at_first(profiles):
    p = parse_profile(profiles["9000000009"])        # минус + нет 1244: первая причина — 5, шестую не проверяем
    seen = [n for n, _, _ in dg.iter_checks(p, CFG)]
    assert seen == [1, 2, 3, 4, 5]
    p = parse_profile(profiles["9000000010"])        # 2208 + 0 ГБ: первая — 2
    assert [n for n, _, _ in dg.iter_checks(p, CFG)] == [1, 2]


def test_topup_fee_not_charged(profiles):
    p = parse_profile(profiles["9000000003"])
    d = dg.diagnose(p, CFG)
    assert d.topup == (p.abon - p.balance + Decimal("0.01"))
    assert d.topup == Decimal("193.01")
    (b,) = [x for x in d.buttons if x["kind"] == "topup"]
    assert b["amount"] == 193.01 and "193,01" in b["label"]


def test_topup_negative_balance(profiles):
    p = parse_profile(profiles["9000000005"])
    d = dg.diagnose(p, CFG)
    assert d.topup == -p.balance + 10
    assert [x["amount"] for x in d.buttons if x["kind"] == "topup"] == [float(d.topup)]


def test_topup_never_below_stand_minimum(profiles):
    p = parse_profile(profiles["9000000110"])        # абонплата − баланс + 0,01 = 0,51 < 1 ₽ (минимум стенда)
    d = dg.diagnose(p, CFG)
    assert d.reason == 3 and d.topup == Decimal("1.00")


def test_service_buttons_only_what_profile_allows(profiles):
    for msisdn, raw in profiles.items():
        p = parse_profile(raw)
        d = dg.diagnose(p, CFG)
        for b in d.buttons:
            if b["kind"] != "service":
                continue
            a = p.avail(b["service_id"])
            assert a is not None, (msisdn, b)
            assert b["action"] in ("activate", "deactivate")      # никакого «auto»
            assert (a.can_activate if b["action"] == "activate" else a.can_deactivate), (msisdn, b)


def test_reason_buttons(profiles):
    d4 = dg.diagnose(parse_profile(profiles["9000000004"]), CFG)
    ids = {b["service_id"] for b in d4.buttons if b["kind"] == "service"}
    assert ids <= {1249, 1740} and ids
    d6 = dg.diagnose(parse_profile(profiles["9000000006"]), CFG)
    assert [(b["service_id"], b["action"]) for b in d6.buttons] == [(1244, "activate")]
    d7 = dg.diagnose(parse_profile(profiles["9000000007"]), CFG)
    assert [(b["service_id"], b["action"]) for b in d7.buttons] == [(2027, "deactivate")]
    d2 = dg.diagnose(parse_profile(profiles["9000000002"]), CFG)
    assert d2.buttons[0]["kind"] == "link" and "Пройти проверку" in d2.buttons[0]["label"]
    d1 = dg.diagnose(parse_profile(profiles["9000000001"]), CFG)
    assert d1.buttons[0]["kind"] == "link" and "срока снятия" in d1.advice.lower()


def test_voice_scope_skips_internet_only_reasons(profiles):
    p = parse_profile(profiles["9000000006"])        # нет 1244: для «нет связи» это не причина
    assert dg.diagnose(p, CFG, "internet").reason == 6
    assert dg.diagnose(p, CFG, "voice").reason == 8


def test_missing_amounts_are_not_guessed(profiles):
    raw = dict(profiles["9000000003"])
    raw = {**raw, "roaming": {"status_id": 3}}       # нет абонентской платы -> сумму посчитать нельзя
    with pytest.raises(dg.NoData):
        dg.diagnose(parse_profile(raw), CFG)
