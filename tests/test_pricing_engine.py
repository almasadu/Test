"""Юнит-тесты расчётного ядра (docs/test_cases.md §1)."""
import math

import numpy as np
import pytest

from src.pricing_engine import (
    ValidationError, calculate_should_cost, discount_curve, list_categories, load_params,
    COMPONENTS, sensitivity, volume_discount, waterfall_steps,
)

CATEGORIES = list(list_categories())


# TC-01
def test_maintenance_baseline_hand_calculation():
    r = calculate_should_cost("maintenance_equipment", 12)
    components = 2400 * 520
    assembly = 8 * 6000
    testing = 35_000
    production = components + assembly + testing
    warranty = 0.03 * production
    overhead = 0.08 * production
    freight = 90 * 520
    packaging = 15_000
    duty = 0.05 * (components + freight)  # база CIF
    base = production + warranty + overhead + freight + packaging + duty
    expected_unit = base * (1 - 0.02) * (1 + 0.12)  # ступень 5 шт → 2%
    assert r.base_cost_unit == pytest.approx(base, abs=0.01)
    assert r.discount == pytest.approx(0.02)
    assert r.should_cost_unit == pytest.approx(expected_unit, abs=0.01)
    assert r.should_cost_unit == pytest.approx(1_760_495.52, abs=0.01)
    assert r.should_cost_total == pytest.approx(expected_unit * 12, abs=0.5)
    assert r.should_cost_unit_gross == pytest.approx(expected_unit * 1.16, abs=0.01)


# TC-02
def test_hoses_per_metre_hand_calculation():
    r = calculate_should_cost("industrial_hoses", 600)
    rubber = 0.9 * 1500 * 1.04
    wire = 0.45 * 900 * 1.04
    fittings = 2 * 2500 / 5
    processing = 700
    crimping = 1500 / 5
    overhead = 0.07 * (rubber + wire + fittings + processing + crimping)
    freight = 120 * (0.9 + 0.45)
    packaging = 60
    base = rubber + wire + fittings + processing + crimping + overhead + freight + packaging  # пошлина 0
    assert r.base_cost_unit == pytest.approx(base, abs=1e-6)
    assert r.discount == pytest.approx(0.04)  # ступень 500 м
    assert r.should_cost_unit == pytest.approx(base * 0.96 * 1.12, abs=1e-6)
    assert "fx_rate" not in r.inputs_used  # все ставки в KZT


def test_hoses_longer_assembly_spreads_fittings():
    short = calculate_should_cost("industrial_hoses", 600, {"assembly_length_m": 1})
    long_ = calculate_should_cost("industrial_hoses", 600, {"assembly_length_m": 20})
    assert short.should_cost_unit > long_.should_cost_unit


# TC-03
def test_it_duty_on_cif_value():
    r = calculate_should_cost("it_hardware", 5, {"duty_rate": 0.05})
    items = {li.name: li.value for li in r.line_items}
    cif = items["Железо (net от прайса)"] + items["Доставка"] + items["Страховка"]
    assert items["Конфигурация и сборка (CTO)"] == pytest.approx(80 * 520)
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
            calculate_should_cost("maintenance_equipment", q)


# TC-05
@pytest.mark.parametrize("category,param", [
    ("maintenance_equipment", "components_usd"), ("maintenance_equipment", "target_margin"),
    ("maintenance_equipment", "duty_rate"),
    ("industrial_hoses", "rubber_price_kzt_per_kg"), ("industrial_hoses", "processing_cost_per_m"),
    ("it_hardware", "list_price_usd"), ("it_hardware", "overhead_rate"),
])
def test_negative_values_rejected(category, param):
    with pytest.raises(ValidationError) as exc:
        calculate_should_cost(category, 10, {param: -1})
    assert "отрицательным" in str(exc.value)


def test_multiple_errors_reported_together():
    with pytest.raises(ValidationError) as exc:
        calculate_should_cost("maintenance_equipment", 0, {"components_usd": -1, "target_margin": -0.1})
    assert len(exc.value.errors) == 3


# TC-06
@pytest.mark.parametrize("missing", [None, float("nan"), np.nan, ""])
def test_missing_optional_uses_proxy_and_flags(missing):
    r = calculate_should_cost("maintenance_equipment", 12, {"assembly_hours": missing, "components_usd": 2500})
    proxied = {a.param for a in r.assumptions}
    assert "assembly_hours" in proxied
    assert "components_usd" not in proxied
    assert r.inputs_used["assembly_hours"] == 8.0
    assert r.uses_proxy


def test_no_proxy_when_all_inputs_given():
    params = load_params()
    from src.pricing_engine import get_param_specs
    full = {k: v["default"] for k, v in get_param_specs("it_hardware", params).items()}
    r = calculate_should_cost("it_hardware", 10, full)
    assert not r.uses_proxy


def test_category_override_defaults_applied():
    r = calculate_should_cost("industrial_hoses", 10)
    assert r.inputs_used["target_margin"] == 0.12
    assert r.inputs_used["overhead_rate"] == 0.07
    assert "fx_rate" not in r.inputs_used  # ставки рукавов в KZT, курс не нужен


# TC-07
def test_non_numeric_input_rejected():
    with pytest.raises(ValidationError, match="числом"):
        calculate_should_cost("maintenance_equipment", 100, {"components_usd": "abc"})
    with pytest.raises(ValidationError, match="числом"):
        calculate_should_cost("maintenance_equipment", "сто")
    with pytest.raises(ValidationError, match="конечным"):
        calculate_should_cost("maintenance_equipment", 100, {"components_usd": float("inf")})


def test_ru_formatted_string_inputs_accepted():
    r = calculate_should_cost("maintenance_equipment", "1 000", {"components_usd": "2400,5"})
    assert r.quantity == 1000
    assert r.inputs_used["components_usd"] == 2400.5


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
        calculate_should_cost("maintenance_equipment", 10, {"max_discount": 0.9})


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


@pytest.mark.parametrize("category", CATEGORIES)
def test_component_structure_reconciles_to_should_cost(category):
    """BR-18: эталонная структура Cost Breakdown × (1 + маржа) = Should-Cost."""
    r = calculate_should_cost(category, 250)
    st = r.component_structure()
    assert sum(st[c] for c in COMPONENTS) * (1 + st["margin_pct"]) == pytest.approx(r.should_cost_unit)
    assert {li.component for li in r.line_items} <= set(COMPONENTS)


@pytest.mark.parametrize("category", CATEGORIES)
def test_breakdown_norms_match_reference_model(category):
    """A-16: нормы автозаполнения откалиброваны по эталонной модели (±1.5 п.п.)."""
    params = load_params()
    norms = params["categories"][category]["breakdown_norms"]
    assert sum(norms[c] for c in COMPONENTS) == pytest.approx(1.0)
    r = calculate_should_cost(category, params["categories"][category]["default_quantity"])
    st = r.component_structure()
    total = sum(st[c] for c in COMPONENTS)
    for c in COMPONENTS:
        assert st[c] / total == pytest.approx(norms[c], abs=0.015)
    assert norms["margin_pct"] == pytest.approx(r.target_margin)


# TC-14
def test_sensitivity_ranks_price_driver_first():
    s = sensitivity("maintenance_equipment", 12)
    assert s.iloc[0]["param"] in {"components_usd", "fx_rate"}
    assert (s["sc_high"] >= s["sc_low"] - 1e-9).all()
    assert {"vat_rate", "max_discount"}.isdisjoint(set(s["param"]))
    s_it = sensitivity("it_hardware", 20)
    assert s_it.iloc[0]["param"] in {"list_price_usd", "fx_rate"}
