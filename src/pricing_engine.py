"""Расчётное ядро Should-Cost.

Чистые функции без зависимости от UI. Формулы описаны в docs/methodology.md,
бизнес-правила (BR-xx) — в docs/BRD.md, допущения (A-xx, P-xx) — в docs/assumptions_log.md.
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

PARAMS_PATH = Path(__file__).resolve().parent.parent / "data" / "category_params.json"

BUCKET_RAW = "Raw / Component"
BUCKET_CONVERSION = "Conversion / Processing"
BUCKET_LOGISTICS = "Logistics & Duties"
BUCKETS = (BUCKET_RAW, BUCKET_CONVERSION, BUCKET_LOGISTICS)

HARD_MAX_DISCOUNT = 0.5  # BR-06: жёсткий предел потолка скидки


class ValidationError(ValueError):
    """Ошибка валидации входных данных. `errors` — список понятных сообщений."""

    def __init__(self, errors: list[str] | str):
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class LineItem:
    name: str
    bucket: str
    value: float  # KZT за единицу


@dataclass(frozen=True)
class Assumption:
    param: str
    label: str
    value: float
    unit: str
    source: str
    impact: str


@dataclass
class ShouldCostResult:
    category: str
    category_name: str
    unit: str
    currency: str
    quantity: float
    line_items: list[LineItem]
    inputs_used: dict[str, float]
    assumptions: list[Assumption]
    discount: float
    target_margin: float
    vat_rate: float
    warnings: list[str] = field(default_factory=list)

    # --- производные величины -------------------------------------------------
    def bucket_total(self, bucket: str) -> float:
        return float(sum(li.value for li in self.line_items if li.bucket == bucket))

    @property
    def base_cost_unit(self) -> float:
        return float(sum(li.value for li in self.line_items))

    @property
    def volume_factor(self) -> float:
        return 1.0 - self.discount

    @property
    def discount_amount_unit(self) -> float:
        return self.base_cost_unit * self.discount

    @property
    def margin_amount_unit(self) -> float:
        return self.base_cost_unit * self.volume_factor * self.target_margin

    @property
    def should_cost_unit(self) -> float:
        """Should-Cost за единицу без НДС (BR-04)."""
        return self.base_cost_unit * self.volume_factor * (1.0 + self.target_margin)

    @property
    def vat_amount_unit(self) -> float:
        return self.should_cost_unit * self.vat_rate

    @property
    def should_cost_unit_gross(self) -> float:
        return self.should_cost_unit + self.vat_amount_unit

    @property
    def should_cost_total(self) -> float:
        return self.should_cost_unit * self.quantity

    @property
    def should_cost_total_gross(self) -> float:
        return self.should_cost_unit_gross * self.quantity

    @property
    def uses_proxy(self) -> bool:
        return bool(self.assumptions)

    def breakdown_df(self) -> pd.DataFrame:
        df = pd.DataFrame(
            [{"Статья": li.name, "Корзина": li.bucket, "KZT за ед.": li.value} for li in self.line_items]
        )
        base = self.base_cost_unit
        df["Доля Base Cost, %"] = np.where(base > 0, df["KZT за ед."] / base * 100, 0.0)
        return df

    def summary(self) -> dict[str, float]:
        return {
            "base_cost_unit": self.base_cost_unit,
            "discount": self.discount,
            "should_cost_unit": self.should_cost_unit,
            "should_cost_unit_gross": self.should_cost_unit_gross,
            "should_cost_total": self.should_cost_total,
            "should_cost_total_gross": self.should_cost_total_gross,
        }


# --------------------------------------------------------------------------------------
# Справочник параметров
# --------------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _load_params_cached(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_params(path: str | Path | None = None) -> dict:
    """Загружает справочник категорий (копия, безопасно модифицировать)."""
    return copy.deepcopy(_load_params_cached(str(path or PARAMS_PATH)))


def list_categories(params: dict | None = None) -> dict[str, str]:
    params = params or load_params()
    return {key: cat["name"] for key, cat in params["categories"].items()}


def _get_category(category: str, params: dict) -> dict:
    cats = params["categories"]
    if category not in cats:
        raise ValidationError(
            f"Неизвестная категория «{category}». Доступны: {', '.join(cats)}"
        )
    return cats[category]


def get_param_specs(category: str, params: dict | None = None) -> dict[str, dict]:
    """Спецификации всех драйверов категории (общие + специфичные).

    Значения default для общих драйверов берутся с учётом `overrides` категории.
    """
    params = params or load_params()
    cat = _get_category(category, params)
    specs: dict[str, dict] = {}
    excluded = set(cat.get("exclude_common", []))
    for name, spec in params["common"].items():
        if name in excluded:
            continue
        s = dict(spec, group="common")
        if name in cat.get("overrides", {}):
            s["default"] = cat["overrides"][name]
        specs[name] = s
    for name, spec in cat["params"].items():
        specs[name] = dict(spec, group="category")
    return specs


# --------------------------------------------------------------------------------------
# Валидация и подстановка прокси
# --------------------------------------------------------------------------------------
def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _to_float(value: Any) -> float:
    if isinstance(value, bool):
        raise TypeError("bool")
    if isinstance(value, str):
        value = value.replace(" ", "").replace(" ", "").replace(",", ".")
    return float(value)


def validate_quantity(quantity: Any) -> float:
    """BR-07: объём обязателен, числовой, > 0."""
    if _is_missing(quantity):
        raise ValidationError("Объём закупки (quantity) обязателен.")
    try:
        q = _to_float(quantity)
    except (TypeError, ValueError):
        raise ValidationError(f"Объём закупки должен быть числом, получено «{quantity}».") from None
    if not math.isfinite(q):
        raise ValidationError("Объём закупки должен быть конечным числом.")
    if q <= 0:
        raise ValidationError(f"Объём закупки должен быть больше 0 (получено {q:g}). Расчёт заблокирован.")
    return q


def resolve_inputs(
    category: str, inputs: Mapping[str, Any] | None, params: dict | None = None
) -> tuple[dict[str, float], list[Assumption], list[str]]:
    """Валидирует ввод пользователя и подставляет прокси (BR-08, BR-09).

    Возвращает (значения, список допущений, предупреждения). При ошибках — ValidationError.
    """
    params = params or load_params()
    specs = get_param_specs(category, params)
    inputs = dict(inputs or {})
    resolved: dict[str, float] = {}
    assumptions: list[Assumption] = []
    errors: list[str] = []
    warnings: list[str] = []

    unknown = sorted(set(inputs) - set(specs) - {"quantity"})
    if unknown:
        warnings.append(f"Проигнорированы неизвестные параметры: {', '.join(unknown)}")

    for name, spec in specs.items():
        raw_value = inputs.get(name)
        if _is_missing(raw_value):
            value = float(spec["default"])
            resolved[name] = value
            assumptions.append(
                Assumption(name, spec["label"], value, spec["unit"], spec["source"], spec.get("impact", "low"))
            )
            continue
        try:
            value = _to_float(raw_value)
        except (TypeError, ValueError):
            errors.append(f"Значение «{spec['label']}» должно быть числом, получено «{raw_value}».")
            continue
        if not math.isfinite(value):
            errors.append(f"Значение «{spec['label']}» должно быть конечным числом.")
            continue
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and value < lo:
            if lo == 0:
                errors.append(f"Значение «{spec['label']}» не может быть отрицательным (получено {value:g}).")
            else:
                errors.append(f"Значение «{spec['label']}» должно быть ≥ {lo:g} (получено {value:g}).")
            continue
        if hi is not None and value > hi:
            errors.append(f"Значение «{spec['label']}» должно быть ≤ {hi:g} (получено {value:g}).")
            continue
        resolved[name] = value

    if "max_discount" in resolved and resolved["max_discount"] > HARD_MAX_DISCOUNT:
        errors.append(f"Потолок скидки не может превышать {HARD_MAX_DISCOUNT:.0%}.")

    if errors:
        raise ValidationError(errors)
    return resolved, assumptions, warnings


# --------------------------------------------------------------------------------------
# Скидка за объём
# --------------------------------------------------------------------------------------
def volume_discount(quantity: float, discount_cfg: Mapping[str, Any], max_discount: float) -> float:
    """Discount(Q) — ступенчатая или логарифмическая, обрезанная в [0, max_discount] (BR-05, BR-06)."""
    cap = min(max(float(max_discount), 0.0), HARD_MAX_DISCOUNT)
    if quantity <= 0:
        return 0.0
    model = discount_cfg.get("model", "tiered")
    if model == "tiered":
        d = 0.0
        for threshold, disc in sorted(discount_cfg.get("tiers", []), key=lambda t: t[0]):
            if quantity >= threshold:
                d = float(disc)
    elif model == "log":
        k = float(discount_cfg.get("k", 0.03))
        q0 = float(discount_cfg.get("q0", 1.0))
        d = k * math.log(quantity / q0) if quantity > q0 else 0.0
    else:
        raise ValidationError(f"Неизвестная модель скидки «{model}».")
    return float(min(max(d, 0.0), cap))


# --------------------------------------------------------------------------------------
# Категорные модели: возвращают список статей за единицу (KZT)
# --------------------------------------------------------------------------------------
def _metal_items(v: dict[str, float], q: float) -> list[LineItem]:
    raw = v["base_price_usd"] * v["fx_rate"]
    premium = raw * v["grade_premium_pct"]
    processing = v["processing_cost_per_t"]
    overhead = v["overhead_rate"] * (raw + premium + processing)
    freight = v["distance_km"] * v["tariff_per_tkm"]
    fixed = v["fixed_order_cost"] / q
    duty = v["duty_rate"] * (raw + premium + processing + freight)  # A-05: база CIF
    return [
        LineItem("Металл по рынку", BUCKET_RAW, raw),
        LineItem("Надбавка за марку/профиль", BUCKET_CONVERSION, premium),
        LineItem("Переработка", BUCKET_CONVERSION, processing),
        LineItem("Накладные", BUCKET_CONVERSION, overhead),
        LineItem("Доставка (т·км)", BUCKET_LOGISTICS, freight),
        LineItem("Фикс. расходы на партию", BUCKET_LOGISTICS, fixed),
        LineItem("Пошлина", BUCKET_LOGISTICS, duty),
    ]


def trucks_needed(weight_t: float, volume_m3: float, cap_t: float, cap_m3: float) -> int:
    """A-11: количество ТС = лимитирующее ограничение по весу или объёму, минимум 1."""
    by_weight = math.ceil(round(weight_t / cap_t, 9)) if cap_t > 0 else 1
    by_volume = math.ceil(round(volume_m3 / cap_m3, 9)) if cap_m3 > 0 else 1
    return int(max(1, by_weight, by_volume))


def _logistics_items(v: dict[str, float], q: float) -> list[LineItem]:
    n = trucks_needed(v["cargo_weight_t"], v["cargo_volume_m3"], v["truck_capacity_t"], v["truck_capacity_m3"])
    linehaul = n * v["rate_per_km"] * v["distance_km"]  # ставки в KZT
    fuel = linehaul * v["fuel_surcharge_pct"]
    overhead = v["overhead_rate"] * (linehaul + fuel)
    fees = n * v["route_fees_per_truck"]
    duty = v["duty_rate"] * linehaul
    return [
        LineItem(f"Линейная ставка ({n} ТС)", BUCKET_RAW, linehaul),
        LineItem("Топливная надбавка", BUCKET_CONVERSION, fuel),
        LineItem("Накладные экспедитора", BUCKET_CONVERSION, overhead),
        LineItem("Сборы на маршруте", BUCKET_LOGISTICS, fees),
        LineItem("Пошлина", BUCKET_LOGISTICS, duty),
    ]


def _it_items(v: dict[str, float], q: float) -> list[LineItem]:
    hardware = v["list_price_usd"] * (1 - v["partner_discount_pct"]) * v["fx_rate"]
    warranty = hardware * v["warranty_pct"]
    overhead = v["overhead_rate"] * (hardware + warranty)
    freight = v["freight_usd_per_unit"] * v["fx_rate"]
    insurance = v["insurance_pct"] * hardware
    duty = v["duty_rate"] * (hardware + freight + insurance)  # A-05: база CIF
    return [
        LineItem("Железо (net от прайса)", BUCKET_RAW, hardware),
        LineItem("Гарантия / сервис", BUCKET_CONVERSION, warranty),
        LineItem("Накладные дистрибьютора", BUCKET_CONVERSION, overhead),
        LineItem("Доставка", BUCKET_LOGISTICS, freight),
        LineItem("Страховка", BUCKET_LOGISTICS, insurance),
        LineItem("Пошлина", BUCKET_LOGISTICS, duty),
    ]


CATEGORY_MODELS = {
    "metal": _metal_items,
    "logistics": _logistics_items,
    "it_hardware": _it_items,
}


# --------------------------------------------------------------------------------------
# Публичный API
# --------------------------------------------------------------------------------------
def calculate_should_cost(
    category: str,
    quantity: Any,
    inputs: Mapping[str, Any] | None = None,
    params: dict | None = None,
) -> ShouldCostResult:
    """Рассчитывает Should-Cost за единицу и за партию.

    `inputs` — словарь драйверов; отсутствующие/пустые/NaN значения заменяются прокси.
    Бросает ValidationError при некорректных данных (BR-07, BR-08).
    """
    params = params or load_params()
    cat = _get_category(category, params)
    errors: list[str] = []
    q = None
    try:
        q = validate_quantity(quantity)
    except ValidationError as exc:
        errors.extend(exc.errors)
    try:
        values, assumptions, warnings = resolve_inputs(category, inputs, params)
    except ValidationError as exc:
        errors.extend(exc.errors)
    if errors:
        raise ValidationError(errors)

    items = CATEGORY_MODELS[category](values, q)
    discount = volume_discount(q, cat["discount"], values["max_discount"])
    if discount >= values["max_discount"] > 0:
        warnings.append(f"Скидка за объём достигла потолка {values['max_discount']:.0%} (BR-06).")

    return ShouldCostResult(
        category=category,
        category_name=cat["name"],
        unit=cat["unit"],
        currency=params["_meta"]["calc_currency"],
        quantity=q,
        line_items=items,
        inputs_used=values,
        assumptions=assumptions,
        discount=discount,
        target_margin=values["target_margin"],
        vat_rate=values["vat_rate"],
        warnings=warnings,
    )


def waterfall_steps(result: ShouldCostResult, include_vat: bool = True) -> pd.DataFrame:
    """Шаги каскадной диаграммы: статьи → Base Cost → −скидка → +маржа → Should-Cost (→ +НДС → gross).

    kind: 'item' (прирост), 'subtotal'/'total' (уровень с нуля), 'decrease' (уменьшение).
    """
    rows = [{"label": li.name, "value": li.value, "kind": "item", "bucket": li.bucket} for li in result.line_items]
    rows.append({"label": "Base Cost", "value": result.base_cost_unit, "kind": "subtotal", "bucket": ""})
    rows.append({"label": f"Скидка за объём ({result.discount:.1%})", "value": -result.discount_amount_unit,
                 "kind": "decrease", "bucket": ""})
    rows.append({"label": f"Маржа ({result.target_margin:.1%})", "value": result.margin_amount_unit,
                 "kind": "item", "bucket": ""})
    rows.append({"label": "Should-Cost (без НДС)", "value": result.should_cost_unit, "kind": "total", "bucket": ""})
    if include_vat:
        rows.append({"label": f"НДС ({result.vat_rate:.0%})", "value": result.vat_amount_unit,
                     "kind": "item", "bucket": ""})
        rows.append({"label": "Should-Cost (с НДС)", "value": result.should_cost_unit_gross,
                     "kind": "total", "bucket": ""})
    return pd.DataFrame(rows)


def sensitivity(
    category: str,
    quantity: Any,
    inputs: Mapping[str, Any] | None = None,
    delta: float = 0.10,
    params: dict | None = None,
) -> pd.DataFrame:
    """Чувствительность Should-Cost (net) к изменению каждого драйвера на ±delta (FR-06)."""
    params = params or load_params()
    base = calculate_should_cost(category, quantity, inputs, params)
    specs = get_param_specs(category, params)
    values = dict(base.inputs_used)
    rows = []
    skip = {"vat_rate", "max_discount"}  # не влияют на net / влияют только у потолка
    for name, val in values.items():
        if name in skip:
            continue
        spec = specs[name]
        lo_v = float(np.clip(val * (1 - delta), spec.get("min", -np.inf), spec.get("max", np.inf)))
        hi_v = float(np.clip(val * (1 + delta), spec.get("min", -np.inf), spec.get("max", np.inf)))
        sc_lo = calculate_should_cost(category, base.quantity, {**values, name: lo_v}, params).should_cost_unit
        sc_hi = calculate_should_cost(category, base.quantity, {**values, name: hi_v}, params).should_cost_unit
        rows.append({
            "param": name, "label": spec["label"], "value": val,
            "sc_low": sc_lo, "sc_high": sc_hi,
            "delta_low": sc_lo - base.should_cost_unit, "delta_high": sc_hi - base.should_cost_unit,
        })
    df = pd.DataFrame(rows)
    df["swing"] = (df["delta_high"] - df["delta_low"]).abs()
    df["swing_pct"] = df["swing"] / base.should_cost_unit * 100 if base.should_cost_unit else 0.0
    return df.sort_values("swing", ascending=False).reset_index(drop=True)


def discount_curve(category: str, max_discount: float | None = None, q_max: float | None = None,
                   params: dict | None = None, points: int = 200) -> pd.DataFrame:
    """Кривая Discount(Q) для графика."""
    params = params or load_params()
    cat = _get_category(category, params)
    specs = get_param_specs(category, params)
    cap = specs["max_discount"]["default"] if max_discount is None else max_discount
    q_max = q_max or max(cat["default_quantity"] * 50, 10)
    qs = np.unique(np.concatenate([np.geomspace(1, q_max, points),
                                   [t[0] for t in cat["discount"].get("tiers", []) if t[0] > 0]]))
    return pd.DataFrame({"quantity": qs, "discount": [volume_discount(q, cat["discount"], cap) for q in qs]})
