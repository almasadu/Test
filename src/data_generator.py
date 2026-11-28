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
    "metal": ["СтальИнвест", "KazMetal Trade", "Евразия Прокат", "Арматура-Центр", "МеталлСнаб KZ",
              "Uralsteel Supply", "Темір Сервис", "ПромМеталл Астана"],
    "logistics": ["Жол Транс", "Steppe Logistics", "КазТрансЭкспедиция", "Silk Way Cargo", "Asia Freight KZ",
                  "Тұран Логистик", "Express Line", "Global Route"],
    "it_hardware": ["TechDistribution", "Astana IT Solutions", "Server Pro KZ", "Digital Systems", "NetPoint",
                    "Integra Group", "CloudHard", "Систем Интегратор"],
}
DELIVERY_DAYS = {"metal": (7, 30), "logistics": (1, 5), "it_hardware": (14, 60)}
INCOTERMS = {"metal": ["DAP", "FCA", "CPT", "DAP"], "logistics": ["n/a"], "it_hardware": ["DDP", "DAP", "CIP"]}
ROUNDING = {"metal": 100, "logistics": 500, "it_hardware": 1000}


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


def write_sample_files(data_dir: Path = DATA_DIR) -> list[Path]:
    data_dir.mkdir(parents=True, exist_ok=True)
    out = []
    metal = generate_quotes("metal", n_suppliers=7, seed=7)
    p = data_dir / "sample_quotes.csv"
    metal.to_csv(p, index=False)
    out.append(p)
    p = data_dir / "sample_quotes_dirty.csv"
    add_dirty_rows(metal).to_csv(p, index=False)
    out.append(p)
    for cat in ("logistics", "it_hardware"):
        p = data_dir / f"sample_quotes_{cat}.csv"
        generate_quotes(cat, n_suppliers=7, seed=7).to_csv(p, index=False)
        out.append(p)
    return out


if __name__ == "__main__":
    for path in write_sample_files():
        print(f"written {path}")
