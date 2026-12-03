"""Генератор синтетических КП поставщиков для демо и тестов (NFR-04: фиксированный seed).

Запуск `python -m src.data_generator` пересоздаёт data/sample_quotes*.csv.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .pricing_engine import calculate_should_cost, load_params

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Вымышленные названия поставщиков
SUPPLIERS = {
    "maintenance_equipment": ["ТехРемСервис", "PumpService KZ", "Индустриал Механик", "Агрегат-Центр",
                              "Maintenance Pro", "Сарыарка Машинери", "МехСнаб Астана", "EquipTech Asia"],
    "industrial_hoses": ["РукавПром", "HydroFlex KZ", "Шланг-Центр", "Гидравлика Сервис", "RubberLine",
                         "ПромРТИ Караганда", "FluidTech", "Евразия РВД"],
    "it_hardware": ["TechDistribution", "Astana IT Solutions", "Server Pro KZ", "Digital Systems", "NetPoint",
                    "Integra Group", "CloudHard", "Систем Интегратор"],
}
DELIVERY_DAYS = {"maintenance_equipment": (21, 75), "industrial_hoses": (3, 21), "it_hardware": (14, 60)}
INCOTERMS = {"maintenance_equipment": ["DAP", "FCA", "CPT", "DDP"], "industrial_hoses": ["DAP", "FCA", "EXW"],
             "it_hardware": ["DDP", "DAP", "CIP"]}
ROUNDING = {"maintenance_equipment": 1000, "industrial_hoses": 10, "it_hardware": 1000}


def generate_quotes(
    category: str,
    should_cost_unit: float | None = None,
    quantity: float | None = None,
    n_suppliers: int = 6,
    seed: int = 42,
    include_outlier: bool = True,
    include_low_bid: bool = True,
    include_partial_volume: bool = True,
) -> pd.DataFrame:
    """Синтетические КП вокруг Should-Cost.

    Типичная наценка поставщика к Should-Cost ~ N(+6%, 6%); опционально добавляются
    выброс (+30…40%), подозрительно дешёвое КП (−9…−12%) и КП на частичный объём.
    """
    params = load_params()
    cat = params["categories"][category]
    quantity = float(quantity or cat["default_quantity"])
    if should_cost_unit is None:
        should_cost_unit = calculate_should_cost(category, quantity, params=params).should_cost_unit
    n = int(np.clip(n_suppliers, 1, len(SUPPLIERS[category])))
    rng = np.random.default_rng(seed)

    markup = rng.normal(0.06, 0.06, n).clip(-0.04, 0.18)
    if include_outlier and n >= 4:
        markup[-1] = rng.uniform(0.30, 0.40)
    if include_low_bid and n >= 5:
        markup[-2] = rng.uniform(-0.12, -0.09)

    step = ROUNDING[category]
    prices = np.round(should_cost_unit * (1 + markup) / step) * step
    quantities = np.full(n, quantity)
    if include_partial_volume and n >= 3:
        quantities[1] = max(1.0, round(quantity * 0.5))  # предложение на часть объёма (BR-15)

    lo, hi = DELIVERY_DAYS[category]
    names = list(rng.choice(SUPPLIERS[category], size=n, replace=False))
    return pd.DataFrame({
        "supplier_name": names,
        "unit_price": prices,
        "quantity": quantities,
        "delivery_days": rng.integers(lo, hi + 1, n),
        "incoterms": rng.choice(INCOTERMS[category], n),
        "payment_terms_days": rng.choice([0, 30, 45, 60, 90], n),
    })


def add_dirty_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Добавляет некорректные строки для демонстрации валидации (TC-21)."""
    dirty = pd.DataFrame([
        {"supplier_name": "Без цены ТОО", "unit_price": None, "quantity": df["quantity"].iloc[0],
         "delivery_days": 10, "incoterms": "DAP", "payment_terms_days": 30},
        {"supplier_name": "Ошибка ввода", "unit_price": -1 * df["unit_price"].iloc[0],
         "quantity": df["quantity"].iloc[0], "delivery_days": 12, "incoterms": "DAP", "payment_terms_days": 0},
        {"supplier_name": "Нулевой объём", "unit_price": df["unit_price"].iloc[0], "quantity": 0,
         "delivery_days": 9, "incoterms": "FCA", "payment_terms_days": 0},
        {"supplier_name": None, "unit_price": df["unit_price"].iloc[0], "quantity": df["quantity"].iloc[0],
         "delivery_days": 15, "incoterms": "DAP", "payment_terms_days": 45},
    ])
    return pd.concat([df, dirty], ignore_index=True)


def generate_breakdown(
    category: str,
    should_cost=None,
    n_suppliers: int = 6,
    seed: int = 42,
) -> pd.DataFrame:
    """Синтетические Supplier Cost Breakdown вокруг эталонной структуры Should-Cost.

    Каждый компонент поставщика = эталон × N(1.04, 0.07); маржа = норма + N(0, 3 п.п.).
    Цена КП = direct_subtotal × (1 + маржа) с округлением категории (формула сходится).
    """
    from .cost_breakdown import COMPONENTS, benchmark_row

    params = load_params()
    cat = params["categories"][category]
    sc = should_cost or calculate_should_cost(category, cat["default_quantity"], params=params)
    ref = benchmark_row(sc)
    n = int(np.clip(n_suppliers, 1, len(SUPPLIERS[category])))
    rng = np.random.default_rng(seed)
    names = list(rng.choice(SUPPLIERS[category], size=n, replace=False))
    rows = []
    for name in names:
        comps = {c: round(float(ref[c] * rng.normal(1.04, 0.07)), 2) for c in COMPONENTS}
        margin = float(np.clip(ref["margin_pct"] + rng.normal(0, 0.03), 0.02, 0.35))
        price = round(sum(comps.values()) * (1 + margin) / ROUNDING[category]) * ROUNDING[category]
        rows.append({"supplier_name": name, **comps, "margin_pct": round(margin, 4),
                     "quoted_unit_price": float(price), "quantity": cat["default_quantity"], "comment": ""})
    return pd.DataFrame(rows)


def add_breakdown_gaps(df: pd.DataFrame) -> pd.DataFrame:
    """Демо-файл «с пропусками»: типичные дефекты реальных Cost Breakdown (TC-44…TC-55).

    Требует ≥ 6 строк. Дефекты: пропуск компонента, пропуск маржи, маржа в «%», два пропуска,
    нечисловое значение, расхождение формулы (+12% к цене), только цена КП, пустая строка,
    строка без данных (отклоняется).
    """
    if len(df) < 6:
        raise ValueError("Для демо с пропусками нужно ≥ 6 поставщиков.")
    d = df.copy().astype(object)
    d.loc[0, "manufacturing_cost"] = None
    d.loc[0, "comment"] = "Не раскрыта стоимость производства"
    d.loc[1, "margin_pct"] = None
    d.loc[1, "comment"] = "Маржа не указана"
    d.loc[2, "margin_pct"] = f"{float(df.loc[2, 'margin_pct']) * 100:.1f}%"
    d.loc[2, "logistics_packaging_cost"] = None
    d.loc[2, "overhead_cost"] = None
    d.loc[2, "comment"] = "Маржа в процентах, логистика и накладные не раскрыты"
    d.loc[3, "overhead_cost"] = "по запросу"
    d.loc[3, "comment"] = "Текст вместо числа"
    d.loc[4, "quoted_unit_price"] = round(float(df.loc[4, "quoted_unit_price"]) * 1.12, 2)
    d.loc[4, "comment"] = "Цена КП не сходится с разбивкой"
    for c in ("raw_material_cost", "manufacturing_cost", "logistics_packaging_cost", "overhead_cost", "margin_pct"):
        d.loc[5, c] = None
    d.loc[5, "comment"] = "Разбивка не предоставлена, только цена"
    tail = pd.DataFrame([
        {c: None for c in d.columns},
        {**{c: None for c in d.columns}, "supplier_name": "Нет данных ТОО", "comment": "Пустая анкета"},
    ])
    return pd.concat([d, tail], ignore_index=True)


def write_sample_files(data_dir: Path = DATA_DIR) -> list[Path]:
    data_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for cat in SUPPLIERS:
        quotes = generate_quotes(cat, n_suppliers=7, seed=7)
        p = data_dir / f"sample_quotes_{cat}.csv"
        quotes.to_csv(p, index=False)
        out.append(p)
        if cat == "maintenance_equipment":
            p = data_dir / "sample_quotes_dirty.csv"
            add_dirty_rows(quotes).to_csv(p, index=False)
            out.append(p)
        bd = generate_breakdown(cat, n_suppliers=7, seed=11)
        p = data_dir / f"sample_breakdown_{cat}.csv"
        add_breakdown_gaps(bd).to_csv(p, index=False)
        out.append(p)
    return out


if __name__ == "__main__":
    for path in write_sample_files():
        print(f"written {path}")
