"""Тесты анализа КП (docs/test_cases.md §2)."""
import io

import numpy as np
import pandas as pd
import pytest

from src.pricing_engine import calculate_should_cost
from src.quote_analyzer import (
    STATUS_BELOW, STATUS_FAIR, STATUS_OVER, STATUS_REVIEW, AnalysisConfig, QuoteValidationError,
    analyze_quotes, classify, load_quotes, parse_number, savings_summary,
)


def make_df(prices, quantity=100, **extra):
    n = len(prices)
    data = {
        "supplier_name": [f"S{i}" for i in range(n)],
        "unit_price": prices,
        "quantity": [quantity] * n,
        "delivery_days": [10] * n,
        "incoterms": ["DAP"] * n,
        "payment_terms_days": [0] * n,
    }
    data.update(extra)
    return pd.DataFrame(data)


def csv_bytes(text: str) -> io.BytesIO:
    buf = io.BytesIO(text.encode("utf-8"))
    buf.name = "quotes.csv"
    return buf


# TC-20
def test_missing_required_columns_raise():
    df = make_df([100, 110]).drop(columns=["unit_price"])
    with pytest.raises(QuoteValidationError, match="unit_price"):
        load_quotes(df)


def test_column_names_normalized():
    df = make_df([100]).rename(columns={"supplier_name": " Supplier Name ", "unit_price": "UNIT_PRICE"})
    assert len(load_quotes(df).quotes) == 1


# TC-21
def test_dirty_rows_dropped_with_warnings():
    text = (
        "supplier_name,unit_price,quantity,delivery_days\n"
        "A,100,10,5\n"
        "B,,10,5\n"
        "C,-10,10,5\n"
        "D,105,0,5\n"
        ",101,10,5\n"
        "E,abc,10,5\n"
        "F,102,10,\n"
        "G,103,10,7\n"
    )
    res = load_quotes(csv_bytes(text))
    assert list(res.quotes["supplier_name"]) == ["A", "G"]
    assert len(res.rejected) == 6
    msg = " ".join(res.warnings)
    assert "Пропущено строк: 6 из 8" in msg
    assert "стр. 3" in msg  # строка B (заголовок = стр. 1)
    analysis = analyze_quotes(res.quotes, 100.0)
    assert len(analysis) == 2


# TC-22
def test_single_supplier_no_division_by_zero():
    res = load_quotes(make_df([110]))
    a = analyze_quotes(res.quotes, 100.0)
    assert a.loc[0, "pct_diff"] == pytest.approx(10.0)
    assert np.isnan(a.loc[0, "z_score"])
    assert a.loc[0, "status"] == STATUS_REVIEW
    s = savings_summary(a, 100)
    assert s["savings_vs_max"] == 0 and s["savings_vs_avg"] == 0


def test_two_suppliers_z_not_computed():
    a = analyze_quotes(make_df([100, 300]), 100.0)
    assert a["z_score"].isna().all()


# TC-23
def test_identical_prices_zero_std():
    a = analyze_quotes(make_df([100, 100, 100, 100]), 100.0)
    assert a["z_score"].isna().all()
    assert (a["status"] == STATUS_FAIR).all()


# TC-24
@pytest.mark.parametrize("price,expected", [
    (95.0, STATUS_FAIR), (108.0, STATUS_FAIR), (100.0, STATUS_FAIR),
    (108.01, STATUS_REVIEW), (120.0, STATUS_REVIEW),
    (120.01, STATUS_OVER), (94.99, STATUS_BELOW),
])
def test_status_boundaries(price, expected):
    pct = (price - 100.0) / 100.0 * 100
    assert classify(pct, np.nan) == expected


def test_custom_corridor():
    cfg = AnalysisConfig(lower_pct=-2, upper_pct=3, review_upper_pct=10)
    assert classify(4, np.nan, cfg) == STATUS_REVIEW
    assert classify(-3, np.nan, cfg) == STATUS_BELOW
    with pytest.raises(ValueError):
        AnalysisConfig(lower_pct=5).validate()


# TC-25
def test_z_score_outlier_flagged():
    prices = [100, 101, 99, 100, 102, 98, 100, 101, 99, 200]
    a = analyze_quotes(make_df(prices), 100.0)
    out = a[a["unit_price"] == 200].iloc[0]
    assert out["z_score"] > 2
    assert out["z_outlier"]
    assert out["status"] == STATUS_OVER
    # z-выброс в рамках коридора по %: цена 107 при плотной группе ≈ 100
    tight = [100.0] * 4 + [100.1] * 5 + [107.0]
    b = analyze_quotes(make_df(tight), 100.0)
    assert b.iloc[-1]["status"] == STATUS_OVER and b.iloc[-1]["pct_diff"] < 8


# TC-26
def test_savings_summary():
    a = analyze_quotes(make_df([100, 110, 130]), 95.0)
    s = savings_summary(a, reference_quantity=10)
    assert s["best_supplier"] == "S0"
    assert s["savings_vs_max"] == pytest.approx((130 - 100) * 10)
    assert s["savings_vs_avg"] == pytest.approx((340 / 3 - 100) * 10)
    assert s["negotiation_potential"] == pytest.approx(5 * 10)
    assert s["status_counts"][STATUS_OVER] == 1


def test_best_supplier_skips_below_and_overpriced():
    a = analyze_quotes(make_df([50, 104, 140]), 100.0)  # 50 — Below, 140 — Over
    s = savings_summary(a, 10)
    assert s["best_supplier"] == "S1"
    assert s["negotiation_potential"] == pytest.approx(4 * 10)
    only_below = analyze_quotes(make_df([50, 60]), 100.0)
    assert savings_summary(only_below)["best_supplier"] == "S0"  # fallback, без исключения


# TC-27
def test_should_cost_callable_per_quantity():
    df = make_df([1_800_000, 1_800_000])
    df["quantity"] = [10, 60]  # ступени скидки 2% и 8%
    sc = lambda q: calculate_should_cost("maintenance_equipment", q).should_cost_unit
    a = analyze_quotes(df, sc).set_index("quantity")
    assert a.loc[60, "should_cost_unit"] < a.loc[10, "should_cost_unit"]
    assert a.loc[10, "should_cost_unit"] == pytest.approx(sc(10))


def test_non_positive_should_cost_rejected():
    with pytest.raises(ValueError):
        analyze_quotes(make_df([100]), 0)


# TC-28
def test_empty_file_handled():
    with pytest.raises(QuoteValidationError, match="нет ни одной валидной"):
        load_quotes(csv_bytes("supplier_name,unit_price,quantity,delivery_days\n"))
    with pytest.raises(QuoteValidationError, match="пуст"):
        load_quotes(csv_bytes(""))


# TC-29
def test_load_excel(tmp_path):
    path = tmp_path / "quotes.xlsx"
    make_df([100, 105, 111]).to_excel(path, index=False)
    res = load_quotes(str(path))
    assert len(res.quotes) == 3
    assert res.quotes["unit_price"].dtype == float


def test_semicolon_csv_with_ru_numbers():
    text = "supplier_name;unit_price;quantity;delivery_days\nA;\"1 234,50\";10;5\nB;1300;10;5\n"
    res = load_quotes(csv_bytes(text))
    assert res.quotes.loc[0, "unit_price"] == pytest.approx(1234.5)


# TC-30
def test_optional_columns_missing():
    df = make_df([100, 101]).drop(columns=["incoterms", "payment_terms_days"])
    res = load_quotes(df)
    assert (res.quotes["incoterms"] == "n/a").all()
    assert (res.quotes["payment_terms_days"] == 0).all()
    assert sum("отсутствует" in w for w in res.warnings) == 2


# TC-31
@pytest.mark.parametrize("raw,expected", [
    ("1 234,50", 1234.5), ("1 234,5", 1234.5), ("1,234.50", 1234.5), ("99.9", 99.9), (42, 42.0),
])
def test_ru_number_format_parsed(raw, expected):
    assert parse_number(raw) == pytest.approx(expected)


def test_unparseable_number_is_nan():
    assert np.isnan(parse_number("n/a")) and np.isnan(parse_number(None)) and np.isnan(parse_number(""))


# TC-32
def test_effective_price_payment_terms():
    df = make_df([100, 100], payment_terms_days=[0, 90])
    a = analyze_quotes(df, 100.0)
    deferred = a[a["payment_terms_days"] == 90].iloc[0]
    assert deferred["effective_unit_price"] == pytest.approx(100 / (1 + 0.16 * 90 / 365))
    assert deferred["rank"] == 1  # отсрочка выигрывает при равной цене
