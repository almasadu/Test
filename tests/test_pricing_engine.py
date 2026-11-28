"""Юнит-тесты расчётного ядра (docs/test_cases.md §1)."""
import math

import numpy as np
import pytest

from src.pricing_engine import (
    ValidationError, calculate_should_cost, discount_curve, list_categories, load_params,
    sensitivity, trucks_needed, volume_discount, waterfall_steps,
)

CATEGORIES = list(list_categories())


# TC-01
def test_metal_baseline_hand_calculation():
    r = calculate_should_cost("metal", 120)
    raw = 560 * 520
    premium = raw * 0.04
    processing = 12_000
    overhead = 0.05 * (raw + premium + processing)
    freight = 1200 * 11
    fixed = 180_000 / 120
    base = raw + premium + processing + overhead + freight + fixed  # пошлина 0
    expected_unit = base * (1 - 0.02) * (1 + 0.08)  # ступень 50 т → 2%
    assert r.base_cost_unit == pytest.approx(base, abs=0.01)
    assert r.discount == pytest.approx(0.02)
    assert r.should_cost_unit == pytest.approx(expected_unit, abs=0.01)
    assert r.should_cost_total == pytest.approx(expected_unit * 120, abs=0.5)
    assert r.should_cost_unit_gross == pytest.approx(expected_unit * 1.16, abs=0.01)


# TC-02
def test_logistics_truck_count_volume_bound():
    assert trucks_needed(10, 150, 20, 82) == 2   # объём лимитирует
    assert trucks_needed(45, 30, 20, 82) == 3    # вес лимитирует
    assert trucks_needed(0, 0, 20, 82) == 1      # минимум 1 ТС
    assert trucks_needed(20, 82, 20, 82) == 1    # ровно по вместимости
    r = calculate_should_cost("logistics", 10, {"cargo_weight_t": 10, "cargo_volume_m3": 150})
    linehaul = r.line_items[0]
    assert "2 ТС" in linehaul.name
    assert linehaul.value == pytest.approx(2 * 420 * 1250)


# TC-03
def test_it_duty_on_cif_value():
    r = calculate_should_cost("it_hardware", 5, {"duty_rate": 0.05})
    items = {li.name: li.value for li in r.line_items}
    cif = items["Железо (net от прайса)"] + items["Доставка"] + items["Страховка"]
    assert items["Пошлина"] == pytest.approx(0.05 * cif)
    assert items["Железо (net от прайса)"] == pytest.approx(9800 * 0.75 * 520)


# TC-04
@pytest.mark.parametrize("q", [0, -5, -0.001])
@pytest.mark.parametrize("category", CATEGORIES)
def test_zero_or_negative_quantity_blocked(category, q):
    with pytest.raises(ValidationError, match="больше 0"):
        calculate_should_cost(category, q)


def test_missing_quantity_blocked():
    for q in (None, float("nan"), ""):
        with pytest.raises(ValidationError, match="обязателен"):
            calculate_should_cost("metal", q)


# TC-05
@pytest.mark.parametrize("category,param", [
    ("metal", "base_price_usd"), ("metal", "target_margin"), ("metal", "duty_rate"),
    ("logistics", "rate_per_km"), ("logistics", "distance_km"),
    ("it_hardware", "list_price_usd"), ("it_hardware", "overhead_rate"),
])
def test_negative_values_rejected(category, param):
    with pytest.raises(ValidationError) as exc:
        calculate_should_cost(category, 10, {param: -1})
    assert "отрицательным" in str(exc.value)


def test_multiple_errors_reported_together():
    with pytest.raises(ValidationError) as exc:
        calculate_should_cost("metal", 0, {"base_price_usd": -1, "target_margin": -0.1})
    assert len(exc.value.errors) == 3


# TC-06
@pytest.mark.parametrize("missing", [None, float("nan"), np.nan, ""])
def test_missing_optional_uses_proxy_and_flags(missing):
    r = calculate_should_cost("metal", 120, {"distance_km": missing, "base_price_usd": 600})
    proxied = {a.param for a in r.assumptions}
    assert "distance_km" in proxied
    assert "base_price_usd" not in proxied
    assert r.inputs_used["distance_km"] == 1200.0
    assert r.uses_proxy


def test_no_proxy_when_all_inputs_given():
    params = load_params()
    from src.pricing_engine import get_param_specs
    full = {k: v["default"] for k, v in get_param_specs("it_hardware", params).items()}
    r = calculate_should_cost("it_hardware", 10, full)
    assert not r.uses_proxy


def test_category_override_defaults_applied():
    r = calculate_should_cost("logistics", 10)
    assert r.inputs_used["target_margin"] == 0.10
    assert "fx_rate" not in r.inputs_used  # ставки логистики в KZT, курс не нужен


# TC-07
def test_non_numeric_input_rejected():
    with pytest.raises(ValidationError, match="числом"):
        calculate_should_cost("metal", 100, {"base_price_usd": "abc"})
    with pytest.raises(ValidationError, match="числом"):
        calculate_should_cost("metal", "сто")
    with pytest.raises(ValidationError, match="конечным"):
        calculate_should_cost("metal", 100, {"base_price_usd": float("inf")})


def test_ru_formatted_string_inputs_accepted():
    r = calculate_should_cost("metal", "1 000", {"base_price_usd": "560,5"})
    assert r.quantity == 1000
    assert r.inputs_used["base_price_usd"] == 560.5


# TC-08
@pytest.mark.parametrize("category", CATEGORIES)
def test_discount_capped_at_max_for_huge_volume(category):
    r = calculate_should_cost(category, 1e9)
    assert r.discount == pytest.approx(r.inputs_used["max_discount"]) or r.discount <= 0.15
    assert r.discount <= 0.15 + 1e-12
    assert r.should_cost_unit > 0
    assert math.isfinite(r.should_cost_total)


def test_discount_cap_is_respected_by_log_model():
    cfg = {"model": "log", "k": 0.5, "q0": 1}
    assert volume_discount(1e12, cfg, 0.15) == pytest.approx(0.15)
    assert volume_discount(1e12, cfg, 0.99) == pytest.approx(0.5)  # жёсткий предел
    assert volume_discount(0.5, cfg, 0.15) == 0.0  # Q < Q0 → без отрицательной скидки


# TC-09
@pytest.mark.parametrize("category", CATEGORIES)
def test_discount_monotonic(category):
    curve = discount_curve(category, q_max=1e6)
    assert (np.diff(curve["discount"].to_numpy()) >= -1e-12).all()
    assert curve["discount"].max() <= 0.15 + 1e-12


# TC-10
def test_max_discount_above_limit_rejected():
    with pytest.raises(ValidationError):
        calculate_should_cost("metal", 10, {"max_discount": 0.9})


# TC-11
def test_unknown_category_raises():
    with pytest.raises(ValidationError, match="Неизвестная категория"):
        calculate_should_cost("food", 10)


# TC-12
@pytest.mark.parametrize("category", CATEGORIES)
def test_total_and_waterfall_consistency(category):
    r = calculate_should_cost(category, 37)
    assert r.should_cost_total == pytest.approx(r.should_cost_unit * 37)
    wf = waterfall_steps(r, include_vat=True)
    # шаги до Base Cost суммируются в Base Cost
    items = wf[wf["kind"] == "item"].iloc[: len(r.line_items)]
    assert items["value"].sum() == pytest.approx(r.base_cost_unit)
    base_idx = wf.index[wf["label"] == "Base Cost"][0]
    net_idx = wf.index[wf["label"] == "Should-Cost (без НДС)"][0]
    assert wf.loc[base_idx, "value"] + wf.loc[base_idx + 1: net_idx - 1, "value"].sum() == pytest.approx(r.should_cost_unit)
    assert wf.iloc[-1]["value"] == pytest.approx(r.should_cost_unit_gross)
    bd = r.breakdown_df()
    assert bd["Доля Base Cost, %"].sum() == pytest.approx(100)


# TC-13
def test_zero_margin_equals_base():
    r = calculate_should_cost("it_hardware", 1, {"target_margin": 0})
    assert r.discount == 0
    assert r.should_cost_unit == pytest.approx(r.base_cost_unit)


def test_fixed_order_cost_creates_scale_effect():
    small = calculate_should_cost("metal", 5, {"fixed_order_cost": 500_000})
    large = calculate_should_cost("metal", 40, {"fixed_order_cost": 500_000})
    assert small.should_cost_unit > large.should_cost_unit  # обе в ступени без скидки


# TC-14
def test_sensitivity_ranks_price_driver_first():
    s = sensitivity("metal", 120)
    assert s.iloc[0]["param"] in {"base_price_usd", "fx_rate"}
    assert (s["sc_high"] >= s["sc_low"] - 1e-9).all()
    assert {"vat_rate", "max_discount"}.isdisjoint(set(s["param"]))
    s_it = sensitivity("it_hardware", 20)
    assert s_it.iloc[0]["param"] in {"list_price_usd", "fx_rate"}
