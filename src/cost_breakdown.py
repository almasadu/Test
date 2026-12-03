"""Supplier Cost Breakdown: загрузка, валидация, автозаполнение пропусков и сравнение со Should-Cost.

Унифицированная структура (за единицу, KZT без НДС) — BR-18…BR-24 в docs/BRD.md,
формулы и коэффициенты автозаполнения — docs/methodology.md §6, допущения — A-15…A-20.

    direct_subtotal       = raw_material_cost + manufacturing_cost
                            + logistics_packaging_cost + overhead_cost
    calculated_unit_price = direct_subtotal × (1 + margin_pct)
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .pricing_engine import (
    COMPONENT_LABELS,
    COMPONENTS,
    ShouldCostResult,
    calculate_should_cost,
    load_params,
)
from .quote_analyzer import AnalysisConfig, classify, parse_number, read_quotes_file, z_scores

MARGIN = "margin_pct"
PRICE = "quoted_unit_price"
SUPPLIER = "supplier_name"
REQUIRED_COLUMNS = [SUPPLIER, *COMPONENTS, MARGIN, PRICE]
OPTIONAL_COLUMNS = ["quantity", "comment"]
IMPUTABLE = [*COMPONENTS, MARGIN, PRICE]

FIELD_LABELS = {
    SUPPLIER: "Поставщик",
    **COMPONENT_LABELS,
    MARGIN: "Маржа",
    PRICE: "Цена КП",
}

# Синонимы колонок (после приведения к нижнему регистру и замены пробелов на «_»)
COLUMN_ALIASES = {
    "supplier": SUPPLIER, "поставщик": SUPPLIER, "vendor": SUPPLIER,
    "raw_material": "raw_material_cost", "raw_materials_cost": "raw_material_cost", "сырьё": "raw_material_cost",
    "сырье": "raw_material_cost", "material_cost": "raw_material_cost",
    "manufacturing": "manufacturing_cost", "production_cost": "manufacturing_cost", "производство": "manufacturing_cost",
    "logistics_cost": "logistics_packaging_cost", "logistics_packaging": "logistics_packaging_cost",
    "логистика": "logistics_packaging_cost",
    "overhead": "overhead_cost", "накладные": "overhead_cost",
    "margin": MARGIN, "маржа": MARGIN,
    "quoted_price": PRICE, "unit_price": PRICE, "price": PRICE, "цена": PRICE,
}

DEFAULT_TOLERANCE_PCT = 2.0  # BR-21
METHOD_NORMS = "norms"
METHOD_RECONCILE = "reconcile"


class BreakdownValidationError(ValueError):
    """Файл Cost Breakdown невозможно обработать (нет обязательных колонок / нет данных)."""


@dataclass
class BreakdownReport:
    """Отчёт валидации и автозаполнения (FR-35)."""

    rows_total: int
    rows_valid: int
    rows_rejected: int
    rows_imputed: int
    fields_imputed: int
    imputed_by_field: dict[str, int]
    mismatches: int
    tolerance_pct: float
    method: str
    issues: pd.DataFrame  # row, supplier, field, severity, message
    warnings: list[str] = field(default_factory=list)

    def summary_df(self) -> pd.DataFrame:
        rows = [
            ("Строк проверено", self.rows_total),
            ("Строк принято к анализу", self.rows_valid),
            ("Строк отклонено", self.rows_rejected),
            ("Строк с автозаполнением", self.rows_imputed),
            ("Полей заполнено автоматически", self.fields_imputed),
            (f"Расхождений формулы (> {self.tolerance_pct:g}%)", self.mismatches),
        ]
        return pd.DataFrame(rows, columns=["Показатель", "Значение"])

    def imputed_by_field_df(self) -> pd.DataFrame:
        return pd.DataFrame(
            [(FIELD_LABELS.get(k, k), k, v) for k, v in self.imputed_by_field.items() if v],
            columns=["Поле", "Колонка", "Заполнено"],
        )


@dataclass
class BreakdownResult:
    data: pd.DataFrame
    rejected: pd.DataFrame
    report: BreakdownReport
    category: str


# --------------------------------------------------------------------------------------
# Нормы категории
# --------------------------------------------------------------------------------------
def get_norms(category: str, params: dict | None = None) -> dict[str, float]:
    """Нормы структуры затрат (доли direct_subtotal, сумма = 1) и маржа по умолчанию (A-16)."""
    params = params or load_params()
    cats = params["categories"]
    if category not in cats:
        raise BreakdownValidationError(f"Неизвестная категория «{category}». Доступны: {', '.join(cats)}")
    norms = dict(cats[category]["breakdown_norms"])
    total = sum(norms[c] for c in COMPONENTS)
    if total <= 0:
        raise BreakdownValidationError(f"Нормы структуры для «{category}» не заданы.")
    for c in COMPONENTS:  # нормируем на случай ручной правки JSON
        norms[c] = norms[c] / total
    return norms


def get_tolerance(params: dict | None = None) -> float:
    params = params or load_params()
    return float(params.get("breakdown", {}).get("tolerance_pct", DEFAULT_TOLERANCE_PCT))


# --------------------------------------------------------------------------------------
# Парсинг значений
# --------------------------------------------------------------------------------------
def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    cols = []
    for c in df.columns:
        key = str(c).strip().lower().replace(" ", "_").replace("-", "_")
        cols.append(COLUMN_ALIASES.get(key, key))
    df.columns = cols
    return df.loc[:, ~pd.Index(cols).duplicated()]


def parse_margin(value: Any) -> float:
    """Маржа как доля: «0.12», «12», «12%», «12,5 %» → 0.12 / 0.125 (BR-19).

    Значения > 1 трактуются как проценты и делятся на 100. Нечисловое → NaN.
    """
    if isinstance(value, str):
        s = value.strip()
        if s.endswith("%"):
            v = parse_number(s[:-1])
            return v / 100 if np.isfinite(v) else np.nan
    v = parse_number(value)
    if not np.isfinite(v):
        return np.nan
    return v / 100 if v > 1 else v


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------------------------------
# Валидация + автозаполнение
# --------------------------------------------------------------------------------------
def fmt_int(v: float) -> str:
    return f"{v:,.0f}".replace(",", "\u00a0")


def _issue(issues: list, row: int, supplier: str, fld: str, severity: str, message: str) -> None:
    issues.append({"row": row, "supplier": supplier, "field": fld, "severity": severity, "message": message})


def process_breakdown(
    df: pd.DataFrame,
    category: str,
    params: dict | None = None,
    tolerance_pct: float | None = None,
    method: str = METHOD_NORMS,
) -> BreakdownResult:
    """Валидирует Cost Breakdown, заполняет пропуски нормами категории и считает цену по формуле.

    method:
      * ``norms`` (по умолчанию) — пропущенный компонент = доля нормы × оценка direct_subtotal,
        восстановленная по известным компонентам (BR-20).
      * ``reconcile`` — если есть цена КП, пропуски добирают разницу P/(1+m) − Σизвестных
        пропорционально нормам (формула тогда сходится по построению).
    """
    if method not in (METHOD_NORMS, METHOD_RECONCILE):
        raise ValueError(f"Неизвестный метод автозаполнения «{method}».")
    params = params or load_params()
    norms = get_norms(category, params)
    tol = get_tolerance(params) if tolerance_pct is None else float(tolerance_pct)
    if tol < 0:
        raise ValueError("Допуск расхождения не может быть отрицательным.")

    if df is None or len(df.columns) == 0:
        raise BreakdownValidationError("Файл не содержит колонок.")
    df = normalize_columns(df)
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing_cols:
        raise BreakdownValidationError(
            "Отсутствуют обязательные колонки: " + ", ".join(missing_cols)
            + ". Ожидаются: " + ", ".join(REQUIRED_COLUMNS)
            + " (+ опционально " + ", ".join(OPTIONAL_COLUMNS) + "). Скачайте шаблон Cost Breakdown."
        )
    # Полностью пустые строки (частый артефакт Excel) не считаем
    empty_mask = df[REQUIRED_COLUMNS].apply(lambda col: col.map(_is_blank)).all(axis=1)
    df = df.loc[~empty_mask].reset_index(drop=True)
    if df.empty:
        raise BreakdownValidationError("В файле нет строк с данными.")

    issues: list[dict] = []
    warnings: list[str] = []
    out_rows: list[dict] = []
    rejected_rows: list[dict] = []
    imputed_by_field = {c: 0 for c in IMPUTABLE}
    extra_cols = [c for c in df.columns if c not in REQUIRED_COLUMNS]

    for i, raw in df.iterrows():
        row_no = int(i) + 2  # номер строки в файле (строка 1 — заголовок)
        supplier = raw[SUPPLIER]
        if _is_blank(supplier):
            supplier = f"Поставщик (строка {row_no})"
            _issue(issues, row_no, supplier, SUPPLIER, "warning", "Не указан поставщик — присвоено техническое имя.")
        supplier = str(supplier).strip()

        values: dict[str, float] = {}
        imputed: list[str] = []
        # 1. Числовая валидация (BR-19)
        for c in [*COMPONENTS, PRICE]:
            cell = raw[c]
            v = parse_number(cell)
            if _is_blank(cell):
                v = np.nan
            elif not np.isfinite(v):
                _issue(issues, row_no, supplier, c, "warning",
                       f"«{FIELD_LABELS[c]}»: нечисловое значение «{cell}» — считается пропуском.")
                v = np.nan
            elif v < 0 or (c == PRICE and v == 0):
                _issue(issues, row_no, supplier, c, "warning",
                       f"«{FIELD_LABELS[c]}»: недопустимое значение {v:g} — считается пропуском.")
                v = np.nan
            values[c] = v
        cell = raw[MARGIN]
        m = parse_margin(cell)
        if _is_blank(cell):
            m = np.nan
        elif not np.isfinite(m):
            _issue(issues, row_no, supplier, MARGIN, "warning", f"«Маржа»: нечисловое значение «{cell}» — считается пропуском.")
        elif not (0 <= m < 1):
            _issue(issues, row_no, supplier, MARGIN, "warning",
                   f"«Маржа»: {m:.0%} вне диапазона 0…100% — считается пропуском.")
            m = np.nan
        elif (isinstance(cell, str) and cell.strip().endswith("%")) or parse_number(cell) > 1:
            _issue(issues, row_no, supplier, MARGIN, "info",
                   f"«Маржа» указана в процентах («{cell}») — приведена к доле {m:.4g}.")
        values[MARGIN] = m

        known = {c: values[c] for c in COMPONENTS if np.isfinite(values[c])}
        missing = [c for c in COMPONENTS if c not in known]
        price = values[PRICE]

        # Строку без компонентов и без цены оценить нельзя (BR-22)
        if not known and not np.isfinite(price):
            _issue(issues, row_no, supplier, "—", "error",
                   "Нет ни одного компонента затрат и цены КП — строка отклонена.")
            rejected_rows.append({"row": row_no, SUPPLIER: supplier,
                                  "reason": "Нет компонентов затрат и цены КП"})
            continue

        # 2. Маржа (BR-20, A-16)
        if not np.isfinite(values[MARGIN]):
            values[MARGIN] = norms[MARGIN]
            imputed.append(MARGIN)
            _issue(issues, row_no, supplier, MARGIN, "imputed",
                   f"«Маржа» заполнена нормой категории {norms[MARGIN]:.0%}.")
        m = values[MARGIN]

        # 3. Компоненты
        if missing:
            share_known = sum(norms[c] for c in known)
            filled: dict[str, float] | None = None
            how = ""
            if method == METHOD_RECONCILE and np.isfinite(price) and known:
                remainder = price / (1 + m) - sum(known.values())
                share_missing = sum(norms[c] for c in missing)
                if remainder > 0 and share_missing > 0:
                    filled = {c: remainder * norms[c] / share_missing for c in missing}
                    how = "остаток цены КП, распределённый по нормам"
                else:
                    _issue(issues, row_no, supplier, "—", "warning",
                           "Известные компоненты уже ≥ цены КП без маржи — применено заполнение по нормам.")
            if filled is None and known and share_known > 0:
                base = sum(known.values()) / share_known  # оценка direct_subtotal по известным
                filled = {c: norms[c] * base for c in missing}
                how = "норма категории × оценка base cost по известным компонентам"
            if filled is None:  # компонентов нет совсем — раскладываем цену КП по нормам
                base = price / (1 + m)
                filled = {c: norms[c] * base for c in missing}
                how = "цена КП / (1 + маржа) × норма категории"
            for c, v in filled.items():
                values[c] = float(v)
                imputed.append(c)
                _issue(issues, row_no, supplier, c, "imputed",
                       f"«{FIELD_LABELS[c]}» заполнено: {fmt_int(v)} ({how}, доля {norms[c]:.0%}).")

        direct = float(sum(values[c] for c in COMPONENTS))
        if direct <= 0:
            _issue(issues, row_no, supplier, "—", "error", "Сумма компонентов затрат = 0 — строка отклонена.")
            rejected_rows.append({"row": row_no, SUPPLIER: supplier, "reason": "Сумма компонентов = 0"})
            continue
        calculated = direct * (1 + m)

        # 4. Цена КП
        if not np.isfinite(price):
            price = calculated
            values[PRICE] = price
            imputed.append(PRICE)
            _issue(issues, row_no, supplier, PRICE, "imputed",
                   "«Цена КП» не указана — принята равной расчётной цене по формуле.")

        gap = price - calculated
        mismatch_pct = gap / calculated * 100
        mismatch = abs(mismatch_pct) > tol
        if mismatch:
            _issue(issues, row_no, supplier, PRICE, "mismatch",
                   f"Цена КП отличается от расчётной (Σкомпонентов × (1 + маржа)) на {mismatch_pct:+.1f}% "
                   f"(допуск ±{tol:g}%)."
                   + (" Часть полей заполнена автоматически — расхождение может быть следствием оценки."
                      if imputed else ""))

        for c in imputed:
            imputed_by_field[c] += 1
        rec = {SUPPLIER: supplier, **{c: values[c] for c in COMPONENTS}, MARGIN: m, PRICE: price,
               "direct_subtotal": direct, "margin_amount": direct * m, "calculated_unit_price": calculated,
               "price_gap": gap, "mismatch_pct": mismatch_pct, "formula_mismatch": bool(mismatch),
               "imputed_fields": ", ".join(imputed), "has_imputed_values": bool(imputed), "source_row": row_no}
        for c in extra_cols:
            rec[c] = parse_number(raw[c]) if c == "quantity" else raw[c]
        out_rows.append(rec)

    data = pd.DataFrame(out_rows)
    rejected = pd.DataFrame(rejected_rows, columns=["row", SUPPLIER, "reason"])
    if data.empty:
        raise BreakdownValidationError("Нет ни одной строки, пригодной для анализа. "
                                       + "; ".join(f"строка {r['row']}: {r['reason']}" for r in rejected_rows))
    dups = data[SUPPLIER][data[SUPPLIER].duplicated()].unique()
    if len(dups):
        warnings.append("Повторяющиеся поставщики: " + ", ".join(map(str, dups)) + ".")

    issues_df = pd.DataFrame(issues, columns=["row", "supplier", "field", "severity", "message"])
    report = BreakdownReport(
        rows_total=len(df),
        rows_valid=len(data),
        rows_rejected=len(rejected),
        rows_imputed=int(data["has_imputed_values"].sum()),
        fields_imputed=int(sum(imputed_by_field.values())),
        imputed_by_field=imputed_by_field,
        mismatches=int(data["formula_mismatch"].sum()),
        tolerance_pct=tol,
        method=method,
        issues=issues_df,
        warnings=warnings,
    )
    return BreakdownResult(data=data, rejected=rejected, report=report, category=category)


def load_breakdown(source: Any, category: str, filename: str | None = None, **kwargs) -> BreakdownResult:
    """Читает CSV/XLSX (путь, байты, UploadedFile) и обрабатывает его `process_breakdown`."""
    try:
        df = read_quotes_file(source, filename)
    except ValueError as exc:
        raise BreakdownValidationError(str(exc)) from None
    return process_breakdown(df, category, **kwargs)


# --------------------------------------------------------------------------------------
# Сравнение со Should-Cost
# --------------------------------------------------------------------------------------
def benchmark_row(should_cost: ShouldCostResult) -> dict[str, float]:
    """Эталонная строка Should-Cost в структуре Cost Breakdown."""
    st = should_cost.component_structure()
    direct = sum(st[c] for c in COMPONENTS)
    return {SUPPLIER: "Should-Cost", **{c: st[c] for c in COMPONENTS}, MARGIN: st[MARGIN],
            "direct_subtotal": direct, "margin_amount": direct * st[MARGIN],
            "calculated_unit_price": should_cost.should_cost_unit, PRICE: should_cost.should_cost_unit}


def compare_to_should_cost(
    data: pd.DataFrame,
    should_cost: ShouldCostResult,
    cfg: AnalysisConfig | None = None,
    reprice_by_quantity: bool = False,
) -> pd.DataFrame:
    """Добавляет отклонения от Should-Cost: цены по формуле, цены КП и каждого компонента (BR-23).

    Статус КП — по тем же правилам, что и анализ КП (BR-10…BR-14), по отклонению цены КП.
    При `reprice_by_quantity` и наличии колонки quantity Should-Cost пересчитывается под объём строки.
    """
    cfg = cfg or AnalysisConfig()
    out = data.copy()
    cache: dict[float, ShouldCostResult] = {}

    def sc_for(q: Any) -> ShouldCostResult:
        if not reprice_by_quantity or not np.isfinite(parse_number(q)) or parse_number(q) <= 0:
            return should_cost
        q = float(parse_number(q))
        if q not in cache:
            cache[q] = calculate_should_cost(should_cost.category, q, should_cost.inputs_used)
        return cache[q]

    qty = out["quantity"] if "quantity" in out.columns else pd.Series([np.nan] * len(out), index=out.index)
    scs = [sc_for(q) for q in qty]
    structs = [s.component_structure() for s in scs]
    out["should_cost_unit"] = [s.should_cost_unit for s in scs]
    out["sc_direct_subtotal"] = [sum(st[c] for c in COMPONENTS) for st in structs]
    for c in COMPONENTS:
        ref = np.array([st[c] for st in structs])
        with np.errstate(divide="ignore", invalid="ignore"):
            out[f"{c}_vs_sc_pct"] = np.where(ref > 0, (out[c].to_numpy() - ref) / ref * 100, np.nan)
    out["margin_vs_sc_pp"] = (out[MARGIN] - np.array([st[MARGIN] for st in structs])) * 100
    out["dev_calculated_vs_sc_pct"] = (out["calculated_unit_price"] / out["should_cost_unit"] - 1) * 100
    out["dev_quoted_vs_sc_pct"] = (out[PRICE] / out["should_cost_unit"] - 1) * 100
    out["z_score"] = z_scores(out[PRICE], cfg.min_n_for_z)
    out["status"] = [classify(p, z, cfg) for p, z in zip(out["dev_quoted_vs_sc_pct"], out["z_score"])]
    out["savings_potential_unit"] = (out[PRICE] - out["should_cost_unit"]).clip(lower=0)
    return out


def breakdown_kpis(compared: pd.DataFrame) -> dict[str, float]:
    """Сводные метрики для карточек UI."""
    q = compared["dev_quoted_vs_sc_pct"]
    best = compared.loc[compared[PRICE].idxmin()]
    return {
        "suppliers": int(len(compared)),
        "median_dev_quoted_pct": float(q.median()),
        "median_dev_calculated_pct": float(compared["dev_calculated_vs_sc_pct"].median()),
        "max_dev_quoted_pct": float(q.max()),
        "best_supplier": str(best[SUPPLIER]),
        "best_price": float(best[PRICE]),
        "best_dev_pct": float(best["dev_quoted_vs_sc_pct"]),
        "savings_potential_unit_total": float(compared["savings_potential_unit"].sum()),
    }


# --------------------------------------------------------------------------------------
# Шаблон
# --------------------------------------------------------------------------------------
TEMPLATE_HELP = {
    SUPPLIER: "Название поставщика",
    "raw_material_cost": "Сырьё / материалы / покупные компоненты, KZT за единицу",
    "manufacturing_cost": "Производство, сборка, армирование, опрессовка, конфигурация, KZT за единицу",
    "logistics_packaging_cost": "Доставка, упаковка, страховка, пошлины, KZT за единицу",
    "overhead_cost": "Накладные (SG&A, гарантия, сервис), KZT за единицу",
    MARGIN: "Маржа: доля (0.12) или проценты (12 / 12%)",
    PRICE: "Цена КП за единицу без НДС, KZT",
    "quantity": "Опционально: объём, на который дана цена",
    "comment": "Опционально: комментарий",
}


def breakdown_template(category: str, should_cost: ShouldCostResult | None = None,
                       params: dict | None = None) -> pd.DataFrame:
    """Шаблон Cost Breakdown с 2 примерами строк, построенными вокруг эталона категории."""
    params = params or load_params()
    cat = params["categories"][category]
    sc = should_cost or calculate_should_cost(category, cat["default_quantity"], params=params)
    ref = benchmark_row(sc)
    rows = []
    for name, k, margin, comment in (
        ("Поставщик A (пример)", 1.00, ref[MARGIN], "Все поля заполнены"),
        ("Поставщик B (пример)", 1.06, ref[MARGIN] + 0.03, "Маржа в процентах; пустые ячейки будут заполнены"),
    ):
        comps = {c: round(ref[c] * k, 2) for c in COMPONENTS}
        price = round(sum(comps.values()) * (1 + margin), 2)
        row = {SUPPLIER: name, **comps, MARGIN: round(margin, 4), PRICE: price,
               "quantity": cat["default_quantity"], "comment": comment}
        rows.append(row)
    rows[1][MARGIN] = f"{rows[1][MARGIN] * 100:g}%"
    rows[1]["overhead_cost"] = None  # демонстрирует автозаполнение
    return pd.DataFrame(rows, columns=[*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS])


def to_file_bytes(df: pd.DataFrame, fmt: str = "csv", sheet: str = "cost_breakdown") -> bytes:
    """CSV (UTF-8 с BOM — корректно открывается в Excel) или XLSX с листом-описанием колонок."""
    if fmt == "csv":
        return df.to_csv(index=False).encode("utf-8-sig")
    if fmt == "xlsx":
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xw:
            df.to_excel(xw, index=False, sheet_name=sheet)
            pd.DataFrame(
                [(c, TEMPLATE_HELP.get(c, ""), "да" if c in REQUIRED_COLUMNS else "нет") for c in df.columns],
                columns=["Колонка", "Описание", "Обязательная"],
            ).to_excel(xw, index=False, sheet_name="описание")
        return buf.getvalue()
    raise ValueError(f"Неизвестный формат «{fmt}».")
