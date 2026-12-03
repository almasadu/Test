"""Тесты генератора данных и графиков (docs/test_cases.md §3)."""
import matplotlib.pyplot as plt
import pandas as pd
import pytest

from src import charts
from src.data_generator import add_dirty_rows, generate_quotes
from src.pricing_engine import calculate_should_cost, discount_curve, list_categories, sensitivity
from src.quote_analyzer import analyze_quotes, load_quotes

CATEGORIES = list(list_categories())


# TC-40
def test_generator_reproducible():
    a = generate_quotes("maintenance_equipment", seed=1)
    b = generate_quotes("maintenance_equipment", seed=1)
    c = generate_quotes("maintenance_equipment", seed=2)
    pd.testing.assert_frame_equal(a, b)
    assert not a.equals(c)


# TC-41
@pytest.mark.parametrize("category", CATEGORIES)
def test_generated_quotes_valid_for_all_categories(category):
    df = generate_quotes(category, n_suppliers=7)
    res = load_quotes(df)
    assert len(res.quotes) == 7 and res.rejected.empty
    dirty = load_quotes(add_dirty_rows(df))
    assert len(dirty.quotes) == 7 and len(dirty.rejected) == 4


# TC-42
@pytest.mark.parametrize("category", CATEGORIES)
def test_all_charts_render(category):
    r = calculate_should_cost(category, 30)
    a = analyze_quotes(load_quotes(generate_quotes(category, r.should_cost_unit, 30)).quotes,
                       lambda q: calculate_should_cost(category, q).should_cost_unit)
    figs = [
        charts.waterfall_chart(r, include_vat=True),
        charts.waterfall_chart(r, per="total"),
        charts.quotes_comparison_chart(a, r.should_cost_unit, unit=r.unit),
        charts.price_distribution_chart(a, r.should_cost_unit, unit=r.unit),
        charts.tornado_chart(sensitivity(category, 30), r.should_cost_unit),
        charts.discount_curve_chart(discount_curve(category), 30, r.discount, r.unit, 0.15),
    ]
    for fig in figs:
        assert charts.fig_to_bytes(fig, "png", dpi=40)[:4] == b"\x89PNG"
        assert b"<svg" in charts.fig_to_bytes(fig, "svg")
        plt.close(fig)


# TC-43
def test_charts_single_supplier():
    r = calculate_should_cost("maintenance_equipment", 10)
    a = analyze_quotes(generate_quotes("maintenance_equipment", r.should_cost_unit, 10, n_suppliers=1), r.should_cost_unit)
    for fig in (charts.quotes_comparison_chart(a, r.should_cost_unit), charts.price_distribution_chart(a, r.should_cost_unit)):
        assert charts.fig_to_bytes(fig, "png", dpi=40)
        plt.close(fig)


def test_fmt_money():
    assert charts.fmt_money(12_345_678) == "12.35 млн"
    assert charts.fmt_money(345_290) == "345.3 тыс."
    assert charts.fmt_money(1500) == "1 500"
    assert charts.fmt_money(float("nan")) == "—"
