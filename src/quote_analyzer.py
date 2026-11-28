"""Загрузка, валидация и анализ коммерческих предложений (КП) против Should-Cost.

Правила статусов: BR-10…BR-14 в docs/BRD.md, формулы — docs/methodology.md §4.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Union

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = ["supplier_name", "unit_price", "quantity", "delivery_days"]
OPTIONAL_COLUMNS = {"incoterms": "n/a", "payment_terms_days": 0}  # A-12, A-09
NUMERIC_COLUMNS = ["unit_price", "quantity", "delivery_days", "payment_terms_days"]

STATUS_FAIR = "Fair / Competitive"
STATUS_REVIEW = "Review Required"
STATUS_OVER = "Overpriced / Anomaly"
STATUS_BELOW = "Below Corridor / Verify"
STATUS_ORDER = [STATUS_FAIR, STATUS_BELOW, STATUS_REVIEW, STATUS_OVER]

ShouldCost = Union[float, Callable[[float], float]]


class QuoteValidationError(ValueError):
    """Файл КП невозможно проанализировать (нет колонок / нет валидных строк)."""


@dataclass
class AnalysisConfig:
    lower_pct: float = -5.0       # BR-10
    upper_pct: float = 8.0        # BR-10
    review_upper_pct: float = 20.0  # BR-11 / BR-12
    z_threshold: float = 2.0      # BR-12
    min_n_for_z: int = 3          # BR-14
    cost_of_capital: float = 0.16  # A-08

    def validate(self) -> None:
        if not (self.lower_pct <= 0 <= self.upper_pct <= self.review_upper_pct):
            raise ValueError("Коридор должен удовлетворять: нижняя ≤ 0 ≤ верхняя ≤ порог Review.")
        if self.z_threshold <= 0:
            raise ValueError("Порог z-score должен быть > 0.")


@dataclass
class LoadResult:
    quotes: pd.DataFrame
    rejected: pd.DataFrame
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------------------
# Загрузка и очистка
# --------------------------------------------------------------------------------------
def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip().lower().replace(" ", "_") for c in df.columns]
    return df


def parse_number(value: Any) -> float:
    """Число из ячейки: поддерживает «1 234,50», «1234.5», неразрывные пробелы. Иначе NaN."""
    if value is None:
        return np.nan
    if isinstance(value, (int, float, np.number)) and not isinstance(value, bool):
        return float(value)
    s = str(value).strip().replace(" ", "").replace(" ", "").replace(" ", "")
    if not s:
        return np.nan
    if "," in s and "." in s:  # «1,234.50» — запятая как разделитель тысяч
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return np.nan


def read_quotes_file(source: Any, filename: str | None = None) -> pd.DataFrame:
    """Читает CSV/XLSX из пути, file-like (в т.ч. Streamlit UploadedFile) или байтов."""
    name = filename or getattr(source, "name", None) or (str(source) if isinstance(source, (str, Path)) else "")
    is_excel = str(name).lower().endswith((".xlsx", ".xls"))
    if isinstance(source, (str, Path)):
        with open(source, "rb") as fh:
            data = fh.read()
    elif isinstance(source, bytes):
        data = source
    else:
        data = source.getvalue() if hasattr(source, "getvalue") else source.read()
    if not data or not data.strip():
        raise QuoteValidationError("Файл пуст.")
    source = io.BytesIO(data)
    try:
        if is_excel:
            return pd.read_excel(source, dtype=object)
        # sep=None — автоопределение «,» / «;» (Excel в RU-локали сохраняет с «;»)
        return pd.read_csv(source, sep=None, engine="python", dtype=object, encoding="utf-8-sig")
    except pd.errors.EmptyDataError:
        raise QuoteValidationError("Файл пуст.") from None
    except Exception as exc:  # noqa: BLE001 — любой сбой парсинга превращаем в понятное сообщение
        raise QuoteValidationError(f"Не удалось прочитать файл: {exc}") from None


def clean_quotes(df: pd.DataFrame) -> LoadResult:
    """Валидирует таблицу КП: проверяет колонки, приводит типы, отбрасывает некорректные строки (FR-13)."""
    if df is None or len(df.columns) == 0:
        raise QuoteValidationError("Файл не содержит колонок.")
    df = _normalize_columns(df)
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise QuoteValidationError(
            f"Отсутствуют обязательные колонки: {', '.join(missing)}. "
            f"Ожидаются: {', '.join(REQUIRED_COLUMNS)} (+ опционально {', '.join(OPTIONAL_COLUMNS)})."
        )
    warnings: list[str] = []
    for col, default in OPTIONAL_COLUMNS.items():
        if col not in df.columns:
            df[col] = default
            warnings.append(f"Колонка «{col}» отсутствует — подставлено «{default}» (допущение).")

    df = df.dropna(how="all").reset_index(drop=True)
    df["source_row"] = df.index + 2  # номер строки в файле (с учётом заголовка)
    df["supplier_name"] = df["supplier_name"].astype("string").str.strip()
    for col in NUMERIC_COLUMNS:
        df[col] = df[col].map(parse_number).astype(float)

    pt_missing = df["payment_terms_days"].isna()
    if pt_missing.any():
        df.loc[pt_missing, "payment_terms_days"] = OPTIONAL_COLUMNS["payment_terms_days"]
        warnings.append(f"Пустые условия оплаты в {int(pt_missing.sum())} стр. — принята предоплата (0 дн.).")
    df["incoterms"] = df["incoterms"].astype("string").fillna("n/a").str.strip().replace("", "n/a")

    reasons = pd.Series([""] * len(df), index=df.index, dtype=object)

    def flag(mask: pd.Series, text: str) -> None:
        mask = mask.fillna(False).astype(bool)
        reasons[mask] = reasons[mask].map(lambda r: f"{r}; {text}" if r else text)

    flag(df["supplier_name"].isna() | (df["supplier_name"] == ""), "нет имени поставщика")
    flag(df["unit_price"].isna(), "пустая/нечисловая цена")
    flag(df["unit_price"] <= 0, "цена ≤ 0")
    flag(df["quantity"].isna(), "пустое/нечисловое количество")
    flag(df["quantity"] <= 0, "количество ≤ 0")
    flag(df["delivery_days"].isna(), "пустой/нечисловой срок поставки")
    flag(df["delivery_days"] < 0, "срок поставки < 0")
    flag(df["payment_terms_days"] < 0, "отсрочка < 0")

    bad = reasons != ""
    rejected = df[bad].assign(reason=reasons[bad])
    quotes = df[~bad].reset_index(drop=True)
    if bad.any():
        details = "; ".join(f"стр. {r.source_row}: {r.reason}" for r in rejected.itertuples())
        warnings.append(f"Пропущено строк: {int(bad.sum())} из {len(df)} ({details}).")
    if quotes.empty:
        raise QuoteValidationError("В файле нет ни одной валидной строки КП. " + " ".join(warnings))

    dup = quotes["supplier_name"].duplicated(keep=False)
    if dup.any():
        warnings.append("Несколько КП от одного поставщика: " + ", ".join(sorted(quotes.loc[dup, "supplier_name"].unique())))
    return LoadResult(quotes=quotes, rejected=rejected.reset_index(drop=True), warnings=warnings)


def load_quotes(source: Any, filename: str | None = None) -> LoadResult:
    """Загрузка + валидация. `source` — путь, file-like, bytes или готовый DataFrame."""
    df = source.copy() if isinstance(source, pd.DataFrame) else read_quotes_file(source, filename)
    return clean_quotes(df)


# --------------------------------------------------------------------------------------
# Анализ
# --------------------------------------------------------------------------------------
def classify(pct_diff: float, z: float, cfg: AnalysisConfig | None = None) -> str:
    """Статус КП (BR-10…BR-13). Проверка сверху вниз."""
    cfg = cfg or AnalysisConfig()
    pct = round(float(pct_diff), 6)
    z_ok = z is not None and not pd.isna(z)
    if pct > cfg.review_upper_pct or (z_ok and z > cfg.z_threshold):
        return STATUS_OVER
    if pct < cfg.lower_pct or (z_ok and z < -cfg.z_threshold):
        return STATUS_BELOW
    if pct > cfg.upper_pct:
        return STATUS_REVIEW
    return STATUS_FAIR


def z_scores(prices: pd.Series, min_n: int = 3) -> pd.Series:
    """z-score цен; NaN если n < min_n или σ = 0 (защита от деления на ноль, BR-14)."""
    prices = prices.astype(float)
    if len(prices) < min_n:
        return pd.Series(np.nan, index=prices.index)
    std = prices.std(ddof=1)
    if not np.isfinite(std) or np.isclose(std, 0.0):
        return pd.Series(np.nan, index=prices.index)
    return (prices - prices.mean()) / std


def analyze_quotes(
    quotes: pd.DataFrame,
    should_cost: ShouldCost,
    cfg: AnalysisConfig | None = None,
) -> pd.DataFrame:
    """Сравнение КП с Should-Cost.

    `should_cost` — число (единый Should-Cost за ед.) или функция q -> Should-Cost за ед.
    (BR-15: пересчёт под количество из КП).
    """
    cfg = cfg or AnalysisConfig()
    cfg.validate()
    df = quotes.copy()
    if callable(should_cost):
        cache: dict[float, float] = {}
        df["should_cost_unit"] = [cache.setdefault(q, float(should_cost(q))) for q in df["quantity"]]
    else:
        df["should_cost_unit"] = float(should_cost)
    if (df["should_cost_unit"] <= 0).any() or df["should_cost_unit"].isna().any():
        raise ValueError("Should-Cost должен быть > 0 для расчёта отклонения.")

    df["total_price"] = df["unit_price"] * df["quantity"]
    df["abs_diff"] = df["unit_price"] - df["should_cost_unit"]
    df["pct_diff"] = df["abs_diff"] / df["should_cost_unit"] * 100
    df["z_score"] = z_scores(df["unit_price"], cfg.min_n_for_z)
    df["status"] = [classify(p, z, cfg) for p, z in zip(df["pct_diff"], df["z_score"])]
    df["z_outlier"] = df["z_score"].abs() > cfg.z_threshold
    df["effective_unit_price"] = df["unit_price"] / (1 + cfg.cost_of_capital * df["payment_terms_days"] / 365)
    df["rank"] = df["effective_unit_price"].rank(method="min").astype(int)
    df = df.sort_values(["rank", "delivery_days"]).reset_index(drop=True)

    cols = ["rank", "supplier_name", "unit_price", "should_cost_unit", "abs_diff", "pct_diff", "z_score",
            "status", "quantity", "total_price", "delivery_days", "incoterms", "payment_terms_days",
            "effective_unit_price", "z_outlier"]
    extra = [c for c in df.columns if c not in cols]
    return df[cols + extra]


def savings_summary(analysis: pd.DataFrame, reference_quantity: float | None = None,
                    should_cost_unit: float | None = None) -> dict[str, Any]:
    """Сводка экономии (FR-14) на запрошенный объём.

    Лучшее КП — ранг 1 среди Fair/Review; если таких нет — среди не-Overpriced; иначе среди всех.
    КП ниже коридора (Below) не выбирается по умолчанию: его сначала нужно верифицировать.
    """
    if analysis.empty:
        return {}
    q = float(reference_quantity) if reference_quantity else float(analysis["quantity"].median())
    pool = analysis[analysis["status"].isin([STATUS_FAIR, STATUS_REVIEW])]
    if pool.empty:
        pool = analysis[analysis["status"] != STATUS_OVER]
    if pool.empty:
        pool = analysis
    best = pool.sort_values("rank").iloc[0]
    sc = float(should_cost_unit) if should_cost_unit else float(best["should_cost_unit"])
    p_best, p_max, p_avg = float(best["unit_price"]), float(analysis["unit_price"].max()), float(analysis["unit_price"].mean())
    return {
        "reference_quantity": q,
        "n_quotes": int(len(analysis)),
        "best_supplier": str(best["supplier_name"]),
        "best_unit_price": p_best,
        "should_cost_unit": sc,
        "savings_vs_max": (p_max - p_best) * q,
        "savings_vs_avg": (p_avg - p_best) * q,
        "negotiation_potential": max(0.0, p_best - sc) * q,
        "negotiation_potential_pct": max(0.0, p_best - sc) / p_best * 100 if p_best else 0.0,
        "status_counts": analysis["status"].value_counts().reindex(STATUS_ORDER, fill_value=0).to_dict(),
    }
