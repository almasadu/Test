"""Тесты Supplier Cost Breakdown: валидация, автозаполнение, сравнение со Should-Cost (docs/test_cases.md §5)."""
import io

import numpy as np
import pandas as pd
import pytest

from src import cost_breakdown as cb
from src.charts import breakdown_deviation_chart, breakdown_structure_chart, component_deviation_heatmap
from src.data_generator import add_breakdown_gaps, generate_breakdown
from src.pricing_engine import COMPONENTS, calculate_should_cost, list_categories

CAT = "industrial_hoses"
NORMS = cb.get_norms(CAT)


def row(**kw):
    base = {"supplier_name": "S", "raw_material_cost": 650.0, "manufacturing_cost": 230.0,
            "logistics_packaging_cost": 60.0, "overhead_cost": 60.0, "margin_pct": 0.12,
            "quoted_unit_price": 1120.0}
    base.update(kw)
    return base


def process(*rows, **kw):
    return cb.process_breakdown(pd.DataFrame(list(rows)), CAT, **kw)


# TC-44
def test_formula_direct_subtotal_and_calculated_price():
    r = process(row())
    d = r.data.iloc[0]
    assert d["direct_subtotal"] == pytest.approx(1000)
    assert d["calculated_unit_price"] == pytest.approx(1120)
    assert d["margin_amount"] == pytest.approx(120)
    assert not d["formula_mismatch"] and not d["has_imputed_values"]
    assert d["imputed_fields"] == ""
    assert r.report.fields_imputed == 0 and r.report.mismatches == 0


# TC-45
@pytest.mark.parametrize("value,expected", [
    (0.12, 0.12), ("0.12", 0.12), (12, 0.12), ("12", 0.12), ("12%", 0.12), ("12,5 %", 0.125), ("0,08", 0.08),
    (1, 1.0), ("abc", np.nan), (None, np.nan),
])
def test_margin_fraction_or_percent(value, expected):
    v = cb.parse_margin(value)
    if np.isnan(expected):
        assert np.isnan(v)
    else:
        assert v == pytest.approx(expected)


def test_margin_in_percent_gives_same_result():
    a = process(row(margin_pct=0.12)).data.iloc[0]
    b = process(row(margin_pct="12%")).data.iloc[0]
    c = process(row(margin_pct=12)).data.iloc[0]
    assert a["calculated_unit_price"] == pytest.approx(b["calculated_unit_price"]) == pytest.approx(
        c["calculated_unit_price"])
    assert not b["has_imputed_values"]


# TC-46
def test_missing_required_columns_raise():
    df = pd.DataFrame([row()]).drop(columns=["overhead_cost", "margin_pct"])
    with pytest.raises(cb.BreakdownValidationError, match="overhead_cost, margin_pct"):
        cb.process_breakdown(df, CAT)


def test_column_aliases_and_case_accepted():
    df = pd.DataFrame([row()]).rename(columns={"supplier_name": "Supplier", "margin_pct": "Margin",
                                               "quoted_unit_price": "Unit Price", "raw_material_cost": "Raw Material"})
    r = cb.process_breakdown(df, CAT)
    assert r.data.iloc[0]["calculated_unit_price"] == pytest.approx(1120)


# TC-47
def test_formula_mismatch_flagged_above_tolerance():
    r = process(row(quoted_unit_price=1120 * 1.05), row(supplier_name="T", quoted_unit_price=1120 * 1.01))
    d = r.data.set_index("supplier_name")
    assert d.loc["S", "formula_mismatch"] and d.loc["S", "mismatch_pct"] == pytest.approx(5)
    assert not d.loc["T", "formula_mismatch"]
    assert r.report.mismatches == 1
    assert (r.report.issues["severity"] == "mismatch").sum() == 1
    # допуск настраивается
    assert process(row(quoted_unit_price=1120 * 1.05), tolerance_pct=6).report.mismatches == 0


# TC-48
def test_missing_component_imputed_by_norms():
    r = process(row(manufacturing_cost=None))
    d = r.data.iloc[0]
    known = 650 + 60 + 60
    share_known = NORMS["raw_material_cost"] + NORMS["logistics_packaging_cost"] + NORMS["overhead_cost"]
    assert d["manufacturing_cost"] == pytest.approx(NORMS["manufacturing_cost"] * known / share_known)
    assert d["imputed_fields"] == "manufacturing_cost"
    assert d["has_imputed_values"]
    assert r.report.imputed_by_field["manufacturing_cost"] == 1


# TC-49
def test_missing_margin_imputed_with_category_norm():
    r = process(row(margin_pct=None))
    d = r.data.iloc[0]
    assert d["margin_pct"] == pytest.approx(NORMS["margin_pct"])
    assert "margin_pct" in d["imputed_fields"]


# TC-50
def test_all_components_missing_split_quoted_price_by_norms():
    r = process(row(raw_material_cost=None, manufacturing_cost=None, logistics_packaging_cost=None,
                    overhead_cost=None, margin_pct=0.12, quoted_unit_price=2240))
    d = r.data.iloc[0]
    assert d["direct_subtotal"] == pytest.approx(2000)
    for c in COMPONENTS:
        assert d[c] == pytest.approx(NORMS[c] * 2000)
    assert d["calculated_unit_price"] == pytest.approx(2240)
    assert not d["formula_mismatch"]
    assert set(d["imputed_fields"].split(", ")) == set(COMPONENTS)


# TC-51
@pytest.mark.parametrize("bad", ["по запросу", "-5", -5, float("inf")])
def test_invalid_component_value_treated_as_missing(bad):
    r = process(row(overhead_cost=bad))
    d = r.data.iloc[0]
    assert "overhead_cost" in d["imputed_fields"]
    assert d["overhead_cost"] > 0
    assert ((r.report.issues["field"] == "overhead_cost") & (r.report.issues["severity"] == "warning")).any()


def test_ru_number_format_accepted():
    r = process(row(raw_material_cost="1 650,5", quoted_unit_price="2 240,00"))
    assert r.data.iloc[0]["raw_material_cost"] == pytest.approx(1650.5)
    assert not r.data.iloc[0]["has_imputed_values"]


@pytest.mark.parametrize("bad", [100, 150, "-3%", 1.0])
def test_margin_out_of_range_imputed(bad):
    d = process(row(margin_pct=bad)).data.iloc[0]
    assert d["margin_pct"] == pytest.approx(NORMS["margin_pct"])
    assert "margin_pct" in d["imputed_fields"]


# TC-52
def test_missing_quoted_price_filled_from_formula():
    r = process(row(quoted_unit_price=None))
    d = r.data.iloc[0]
    assert d["quoted_unit_price"] == pytest.approx(1120)
    assert d["imputed_fields"] == "quoted_unit_price"
    assert not d["formula_mismatch"]


# TC-53
def test_row_without_components_and_price_rejected_and_blank_rows_skipped():
    empty = {k: None for k in row()}
    r = process(row(), empty, row(supplier_name="X", raw_material_cost=None, manufacturing_cost=None,
                                  logistics_packaging_cost=None, overhead_cost=None, margin_pct=None,
                                  quoted_unit_price=None))
    assert r.report.rows_total == 2  # полностью пустая строка не считается
    assert r.report.rows_valid == 1 and r.report.rows_rejected == 1
    assert r.rejected.iloc[0]["supplier_name"] == "X"


def test_zero_components_rejected():
    r = process(row(), row(supplier_name="Z", raw_material_cost=0, manufacturing_cost=0,
                           logistics_packaging_cost=0, overhead_cost=0))
    assert list(r.rejected["supplier_name"]) == ["Z"]


def test_no_valid_rows_raises():
    with pytest.raises(cb.BreakdownValidationError, match="Нет ни одной строки"):
        process(row(raw_material_cost=None, manufacturing_cost=None, logistics_packaging_cost=None,
                    overhead_cost=None, quoted_unit_price="abc"))


def test_missing_supplier_name_gets_technical_name():
    d = process(row(supplier_name=None)).data.iloc[0]
    assert d["supplier_name"].startswith("Поставщик (строка 2")


# TC-54
def test_reconcile_method_closes_gap_to_quoted_price():
    r = process(row(manufacturing_cost=None, quoted_unit_price=1232), method=cb.METHOD_RECONCILE)
    d = r.data.iloc[0]
    assert d["manufacturing_cost"] == pytest.approx(1232 / 1.12 - 770)
    assert not d["formula_mismatch"]
    # известные ≥ цены → откат к нормам с предупреждением
    r2 = process(row(manufacturing_cost=None, quoted_unit_price=500), method=cb.METHOD_RECONCILE)
    assert r2.data.iloc[0]["manufacturing_cost"] > 0
    assert r2.report.issues["message"].str.contains("применено заполнение по нормам").any()


# TC-55
@pytest.mark.parametrize("category", list(list_categories()))
def test_demo_file_with_gaps_report(category):
    df = add_breakdown_gaps(generate_breakdown(category, n_suppliers=7, seed=11))
    r = cb.process_breakdown(df, category)
    rep = r.report
    assert rep.rows_total == 8 and rep.rows_valid == 7 and rep.rows_rejected == 1
    assert rep.rows_imputed == 5
    assert rep.fields_imputed == 10
    assert rep.mismatches >= 1
    assert r.data["has_imputed_values"].sum() == rep.rows_imputed
    assert r.data[list(COMPONENTS)].notna().all().all()
    summary = rep.summary_df().set_index("Показатель")["Значение"]
    assert summary["Строк проверено"] == 8


def test_generated_breakdown_is_reproducible_and_consistent():
    a = generate_breakdown(CAT, seed=3)
    assert a.equals(generate_breakdown(CAT, seed=3))
    r = cb.process_breakdown(a, CAT)
    assert r.report.mismatches == 0 and r.report.fields_imputed == 0


# TC-56
def test_compare_to_should_cost():
    sc = calculate_should_cost(CAT, 600)
    ref = cb.benchmark_row(sc)
    exact = {"supplier_name": "Эталон", **{c: ref[c] for c in COMPONENTS}, "margin_pct": ref["margin_pct"],
             "quoted_unit_price": sc.should_cost_unit}
    high = {**exact, "supplier_name": "Дорогой", "raw_material_cost": ref["raw_material_cost"] * 1.2,
            "quoted_unit_price": sc.should_cost_unit * 1.3}
    r = cb.process_breakdown(pd.DataFrame([exact, high]), CAT)
    c = cb.compare_to_should_cost(r.data, sc).set_index("supplier_name")
    assert c.loc["Эталон", "dev_calculated_vs_sc_pct"] == pytest.approx(0, abs=1e-9)
    assert c.loc["Эталон", "dev_quoted_vs_sc_pct"] == pytest.approx(0, abs=1e-9)
    assert c.loc["Дорогой", "raw_material_cost_vs_sc_pct"] == pytest.approx(20)
    assert c.loc["Дорогой", "dev_quoted_vs_sc_pct"] == pytest.approx(30)
    assert c.loc["Дорогой", "status"] == "Overpriced / Anomaly"
    assert c.loc["Эталон", "status"] == "Fair / Competitive"
    k = cb.breakdown_kpis(c.reset_index())
    assert k["best_supplier"] == "Эталон"


def test_compare_reprices_by_quantity():
    sc = calculate_should_cost(CAT, 100)
    df = pd.DataFrame([row(quantity=100), row(supplier_name="T", quantity=5000)])
    r = cb.process_breakdown(df, CAT)
    c = cb.compare_to_should_cost(r.data, sc, reprice_by_quantity=True).set_index("supplier_name")
    assert c.loc["T", "should_cost_unit"] < c.loc["S", "should_cost_unit"]
    flat = cb.compare_to_should_cost(r.data, sc)
    assert flat["should_cost_unit"].nunique() == 1


# TC-57
def test_template_round_trip_csv_and_xlsx():
    tpl = cb.breakdown_template(CAT)
    assert list(tpl.columns[: len(cb.REQUIRED_COLUMNS)]) == cb.REQUIRED_COLUMNS
    for fmt, name in (("csv", "t.csv"), ("xlsx", "t.xlsx")):
        r = cb.load_breakdown(cb.to_file_bytes(tpl, fmt), CAT, filename=name)
        assert r.report.rows_valid == 2
        assert r.data.iloc[0]["has_imputed_values"] is np.False_ or not r.data.iloc[0]["has_imputed_values"]
        assert "overhead_cost" in r.data.iloc[1]["imputed_fields"]
    x = pd.read_excel(io.BytesIO(cb.to_file_bytes(tpl, "xlsx")), sheet_name=None)
    assert set(x) == {"cost_breakdown", "описание"}


def test_semicolon_csv_and_empty_file():
    text = ("supplier_name;raw_material_cost;manufacturing_cost;logistics_packaging_cost;overhead_cost;"
            "margin_pct;quoted_unit_price\nA;650;230;60;60;12%;1 120\n")
    r = cb.load_breakdown(text.encode("utf-8"), CAT, filename="a.csv")
    assert r.data.iloc[0]["calculated_unit_price"] == pytest.approx(1120)
    with pytest.raises(cb.BreakdownValidationError, match="пуст"):
        cb.load_breakdown(b"", CAT, filename="e.csv")


def test_unknown_category_and_method():
    with pytest.raises(cb.BreakdownValidationError, match="Неизвестная категория"):
        cb.process_breakdown(pd.DataFrame([row()]), "metal")
    with pytest.raises(ValueError):
        process(row(), method="magic")


# TC-58
def test_breakdown_charts_render():
    import matplotlib.pyplot as plt

    sc = calculate_should_cost(CAT, 600)
    r = cb.process_breakdown(add_breakdown_gaps(generate_breakdown(CAT, sc, n_suppliers=7, seed=11)), CAT)
    c = cb.compare_to_should_cost(r.data, sc)
    for fig in (breakdown_structure_chart(c, cb.benchmark_row(sc), "м"), breakdown_deviation_chart(c),
                component_deviation_heatmap(c)):
        assert fig.axes
        plt.close(fig)


def test_ai_context_includes_breakdown():
    from src import ai_assistant as ai

    sc = calculate_should_cost(CAT, 600)
    r = cb.process_breakdown(add_breakdown_gaps(generate_breakdown(CAT, sc, n_suppliers=7, seed=11)), CAT)
    c = cb.compare_to_should_cost(r.data, sc)
    text = ai.build_context(sc, breakdown=c)
    assert "Cost Breakdown поставщиков" in text and "≈" in text and "РАСХОЖДЕНИЕ" in text
