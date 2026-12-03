"""Графики matplotlib / seaborn (FR-20…FR-24). Каждая функция возвращает matplotlib.figure.Figure."""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import seaborn as sns  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

from .pricing_engine import (  # noqa: E402
    BUCKET_CONVERSION,
    BUCKET_LOGISTICS,
    BUCKET_RAW,
    COMPONENT_LABELS,
    COMPONENTS,
    ShouldCostResult,
    waterfall_steps,
)
from .quote_analyzer import STATUS_BELOW, STATUS_FAIR, STATUS_ORDER, STATUS_OVER, STATUS_REVIEW, AnalysisConfig  # noqa: E402

# Палитра: валидированный категориальный порядок + зарезервированные статусные цвета
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
SURFACE = "#ffffff"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
BUCKET_COLORS = {BUCKET_RAW: SERIES[0], BUCKET_CONVERSION: SERIES[1], BUCKET_LOGISTICS: SERIES[2]}
COMPONENT_COLORS = dict(zip(COMPONENTS, SERIES[:4]))
TOTAL_COLOR = "#3d3d3d"
DISCOUNT_COLOR = SERIES[7]
MARGIN_COLOR = SERIES[6]
VAT_COLOR = "#b5b5b5"
STATUS_COLORS = {
    STATUS_FAIR: "#0aac23",
    STATUS_REVIEW: "#fbb315",
    STATUS_BELOW: "#f18a59",
    STATUS_OVER: "#dc3c3d",
}
STATUS_ICONS = {STATUS_FAIR: "✓", STATUS_REVIEW: "!", STATUS_BELOW: "?", STATUS_OVER: "✕"}

STYLE = {
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "axes.titlecolor": INK, "axes.titleweight": "bold",
    "axes.titlesize": 13, "axes.titlelocation": "left", "axes.titlepad": 22, "axes.labelsize": 10,
    "xtick.color": INK_2, "ytick.color": INK_2, "xtick.labelsize": 9, "ytick.labelsize": 9,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": False,
    "grid.color": GRID, "grid.linewidth": 0.8, "legend.frameon": False, "legend.fontsize": 9,
    "font.family": "DejaVu Sans", "text.color": INK,
}


def fmt_money(v: float, short: bool = True) -> str:
    """12 345 678 → «12.35 млн»; 345 290 → «345.3 тыс.»."""
    if not np.isfinite(v):
        return "—"
    a = abs(v)
    if short and a >= 1e9:
        return f"{v / 1e9:.2f} млрд"
    if short and a >= 1e6:
        return f"{v / 1e6:.2f} млн"
    if short and a >= 1e4:
        return f"{v / 1e3:.1f} тыс."
    return f"{v:,.0f}".replace(",", " ")


def _axis_money(ax, axis: str = "x") -> None:
    fmt = matplotlib.ticker.FuncFormatter(lambda v, _: fmt_money(v))
    (ax.xaxis if axis == "x" else ax.yaxis).set_major_formatter(fmt)


def _finish(fig, ax, subtitle: str | None = None, grid_axis: str = "x") -> None:
    ax.grid(axis=grid_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    if subtitle:
        ax.text(0, 1.01, subtitle, transform=ax.transAxes, fontsize=9, color=INK_2, va="bottom")
    fig.tight_layout()


# --------------------------------------------------------------------------------------
# 1. Waterfall
# --------------------------------------------------------------------------------------
def waterfall_chart(result: ShouldCostResult, include_vat: bool = False, per: str = "unit"):
    """Каскад: статьи затрат → Base Cost → −скидка → +маржа → Should-Cost (→ НДС)."""
    steps = waterfall_steps(result, include_vat=include_vat).copy()
    mult = result.quantity if per == "total" else 1.0
    steps["value"] *= mult
    starts, colors, running = [], [], 0.0
    n_items = len(result.line_items)
    for i, row in steps.iterrows():
        if row["kind"] in ("subtotal", "total"):
            starts.append(0.0)
            running = row["value"]
            colors.append(TOTAL_COLOR)
            continue
        starts.append(running if row["value"] >= 0 else running + row["value"])
        running += row["value"]
        if i < n_items:
            colors.append(BUCKET_COLORS[row["bucket"]])
        elif row["kind"] == "decrease":
            colors.append(DISCOUNT_COLOR)
        elif row["label"].startswith("НДС"):
            colors.append(VAT_COLOR)
        else:
            colors.append(MARGIN_COLOR)
    widths = steps["value"].abs().to_numpy()
    lefts = np.array(starts)

    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 0.48 * len(steps) + 1.6))
        y = np.arange(len(steps))
        ax.barh(y, widths, left=lefts, color=colors, height=0.62, edgecolor=SURFACE, linewidth=2)
        # соединительные линии между шагами
        levels = [s + w if k not in ("subtotal", "total") and v >= 0 else (s if k not in ("subtotal", "total") else w)
                  for s, w, k, v in zip(lefts, widths, steps["kind"], steps["value"])]
        for i in range(len(steps) - 1):
            ax.plot([levels[i], levels[i]], [i + 0.31, i + 0.69], color=INK_2, lw=0.8, ls=":")
        xmax = (lefts + widths).max()
        for i, (left, w, v, k) in enumerate(zip(lefts, widths, steps["value"], steps["kind"])):
            label = fmt_money(v)
            if k in ("subtotal", "total"):
                label = f"{fmt_money(v)} KZT"
            ax.text(left + w + xmax * 0.008, i, label, va="center", fontsize=9,
                    color=INK, fontweight="bold" if k in ("subtotal", "total") else "normal")
        ax.set_yticks(y, steps["label"])
        for tick, k in zip(ax.get_yticklabels(), steps["kind"]):
            if k in ("subtotal", "total"):
                tick.set_fontweight("bold")
                tick.set_color(INK)
        ax.invert_yaxis()
        ax.set_xlim(0, xmax * 1.2)
        _axis_money(ax)
        ax.set_xlabel(f"KZT за {'партию' if per == 'total' else result.unit}")
        ax.set_title(f"Декомпозиция Should-Cost — {result.category_name}")
        handles = [Patch(color=c, label=b) for b, c in BUCKET_COLORS.items()] + [
            Patch(color=DISCOUNT_COLOR, label="Скидка за объём"), Patch(color=MARGIN_COLOR, label="Маржа"),
            Patch(color=TOTAL_COLOR, label="Итог / подытог")]
        if include_vat:
            handles.append(Patch(color=VAT_COLOR, label="НДС"))
        ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, -0.9 / (len(steps) * 0.48 + 1.6)), ncols=4)
        sub = f"Q = {result.quantity:g} {result.unit}" + (" · есть допущения (proxy)" if result.uses_proxy else "")
        _finish(fig, ax, sub)
    return fig


# --------------------------------------------------------------------------------------
# 2. Сравнение КП с Should-Cost
# --------------------------------------------------------------------------------------
def quotes_comparison_chart(analysis: pd.DataFrame, should_cost_unit: float, cfg: AnalysisConfig | None = None,
                            unit: str = "ед."):
    """Цены поставщиков vs линия Should-Cost с коридором Fair и зоной Review."""
    cfg = cfg or AnalysisConfig()
    df = analysis.sort_values("unit_price").reset_index(drop=True)
    sc = float(should_cost_unit)
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 0.5 * len(df) + 2.0))
        y = np.arange(len(df))
        ax.axvspan(sc * (1 + cfg.lower_pct / 100), sc * (1 + cfg.upper_pct / 100), color=STATUS_COLORS[STATUS_FAIR],
                   alpha=0.10, lw=0, label=f"Коридор Fair ({cfg.lower_pct:+g}%…{cfg.upper_pct:+g}%)")
        ax.axvspan(sc * (1 + cfg.upper_pct / 100), sc * (1 + cfg.review_upper_pct / 100),
                   color=STATUS_COLORS[STATUS_REVIEW], alpha=0.10, lw=0,
                   label=f"Зона Review ({cfg.upper_pct:+g}%…{cfg.review_upper_pct:+g}%)")
        ax.barh(y, df["unit_price"], color=[STATUS_COLORS[s] for s in df["status"]], height=0.6,
                edgecolor=SURFACE, linewidth=2)
        # индивидуальный Should-Cost, если пересчитан под объём КП (BR-15)
        if "should_cost_unit" in df and not np.allclose(df["should_cost_unit"], sc):
            ax.scatter(df["should_cost_unit"], y, marker="|", s=260, color=INK, lw=2, zorder=4,
                       label="Should-Cost под объём КП")
        ax.axvline(sc, color=INK, lw=2, zorder=3, label=f"Should-Cost: {fmt_money(sc)} KZT")
        xmax = max(df["unit_price"].max(), sc * (1 + cfg.review_upper_pct / 100))
        for i, row in df.iterrows():
            ax.text(row["unit_price"] + xmax * 0.01, i,
                    f"{fmt_money(row['unit_price'])}  ({row['pct_diff']:+.1f}%) {STATUS_ICONS[row['status']]}",
                    va="center", fontsize=9, color=INK)
        labels = [f"{r.supplier_name}" + (f"  · {r.quantity:g} {unit}" if r.quantity != df['quantity'].mode()[0] else "")
                  for r in df.itertuples()]
        ax.set_yticks(y, labels)
        ax.invert_yaxis()
        ax.set_xlim(0, xmax * 1.25)
        _axis_money(ax)
        ax.set_xlabel(f"Цена за {unit}, KZT без НДС")
        ax.set_title("КП поставщиков vs Should-Cost")
        status_handles = [Patch(color=STATUS_COLORS[s], label=f"{STATUS_ICONS[s]} {s}") for s in STATUS_ORDER
                          if s in set(df["status"])]
        h, lbl = ax.get_legend_handles_labels()
        ax.legend(handles=h + status_handles, loc="upper center", bbox_to_anchor=(0.5, -0.12 - 0.6 / (len(df) + 4)),
                  ncols=3)
        _finish(fig, ax, "Отсортировано по цене; % — отклонение от Should-Cost")
    return fig


# --------------------------------------------------------------------------------------
# 3. Распределение цен: boxplot + stripplot
# --------------------------------------------------------------------------------------
def price_distribution_chart(analysis: pd.DataFrame, should_cost_unit: float, unit: str = "ед."):
    """Разброс цен КП (boxplot) и отдельные предложения (stripplot), выбросы подписаны."""
    df = analysis.copy()
    df["_row"] = "КП"
    sc = float(should_cost_unit)
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 3.6))
        sns.boxplot(data=df, x="unit_price", y="_row", ax=ax, width=0.45, color="#eef3fb",
                    linecolor=INK_2, linewidth=1.2, fliersize=0, whis=1.5)
        np.random.seed(1)  # воспроизводимый jitter
        sns.stripplot(data=df, x="unit_price", y="_row", hue="status", ax=ax, palette=STATUS_COLORS,
                      hue_order=[s for s in STATUS_ORDER if s in set(df["status"])], size=11, jitter=0.12,
                      edgecolor=SURFACE, linewidth=2)
        ax.axvline(sc, color=INK, lw=2, label="Should-Cost")
        q1, q3 = df["unit_price"].quantile([0.25, 0.75])
        iqr = q3 - q1
        flag = (df["unit_price"] > q3 + 1.5 * iqr) | (df["unit_price"] < q1 - 1.5 * iqr) | df.get("z_outlier", False)
        flag = flag | df["status"].isin([STATUS_OVER, STATUS_BELOW])
        for k, (_, r) in enumerate(df[flag].iterrows()):
            ax.annotate(f"{r['supplier_name']}\n{r['pct_diff']:+.1f}%", (r["unit_price"], 0),
                        xytext=(0, 30 if k % 2 == 0 else -38), textcoords="offset points", ha="center",
                        fontsize=8.5, color=INK, arrowprops=dict(arrowstyle="-", color=INK_2, lw=0.8))
        ax.set_ylabel("")
        ax.set_yticks([])
        ax.spines["left"].set_visible(False)
        _axis_money(ax)
        ax.set_xlabel(f"Цена за {unit}, KZT без НДС")
        ax.set_title("Разброс цен и выбросы")
        ax.set_ylim(0.75, -0.75)
        h, lbl = ax.get_legend_handles_labels()
        lbl = [f"{STATUS_ICONS.get(x, '')} {x}".strip() for x in lbl]
        ax.legend(h, lbl, loc="upper center", bbox_to_anchor=(0.5, -0.28), ncols=5)
        n = len(df)
        sub = (f"n = {n}; медиана {fmt_money(df['unit_price'].median())}, "
               f"разброс (IQR) {fmt_money(iqr)}; подписаны выбросы и КП вне коридора")
        _finish(fig, ax, sub)
    return fig


# --------------------------------------------------------------------------------------
# 4. Tornado (чувствительность) и 5. Кривая скидки
# --------------------------------------------------------------------------------------
def tornado_chart(sens: pd.DataFrame, should_cost_unit: float, top: int = 8, delta: float = 0.10):
    df = sens.head(top).iloc[::-1]
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 0.5 * len(df) + 1.8))
        y = np.arange(len(df))
        ax.barh(y, df["delta_low"], color=SERIES[0], height=0.6, label=f"Драйвер −{delta:.0%}",
                edgecolor=SURFACE, linewidth=1)
        ax.barh(y, df["delta_high"], color=SERIES[1], height=0.6, label=f"Драйвер +{delta:.0%}",
                edgecolor=SURFACE, linewidth=1)
        ax.axvline(0, color=INK, lw=1)
        lim = max(df["delta_low"].abs().max(), df["delta_high"].abs().max(), 1) * 1.35
        for i, r in enumerate(df.itertuples()):
            ax.text(lim * 0.98, i, f"±{r.swing_pct / 2:.1f}%", va="center", ha="right", fontsize=9, color=INK_2)
        ax.set_yticks(y, df["label"])
        ax.set_xlim(-lim, lim)
        _axis_money(ax)
        ax.set_xlabel("Изменение Should-Cost за единицу, KZT")
        ax.set_title("Чувствительность Should-Cost к драйверам")
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.9 / (0.5 * len(df) + 1.8)), ncols=2)
        _finish(fig, ax, f"Базовый Should-Cost {fmt_money(should_cost_unit)} KZT; справа — среднее влияние в %")
    return fig


def discount_curve_chart(curve: pd.DataFrame, quantity: float, current_discount: float, unit: str = "ед.",
                         max_discount: float | None = None, stepwise: bool = True):
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 3.8))
        if stepwise:
            ax.step(curve["quantity"], curve["discount"] * 100, where="post", color=SERIES[0], lw=2)
        else:
            ax.plot(curve["quantity"], curve["discount"] * 100, color=SERIES[0], lw=2)
        if max_discount is not None:
            ax.axhline(max_discount * 100, color=INK_2, lw=1, ls="--")
            ax.text(curve["quantity"].min(), max_discount * 100, f" потолок {max_discount:.0%}", va="bottom",
                    fontsize=9, color=INK_2)
        ax.scatter([quantity], [current_discount * 100], s=80, color=SERIES[0], edgecolor=SURFACE, lw=2, zorder=5)
        ax.annotate(f"Q = {quantity:g} {unit}: {current_discount:.1%}", (quantity, current_discount * 100),
                    xytext=(8, 8), textcoords="offset points", fontsize=9, color=INK)
        ax.set_xscale("log")
        ax.set_xlabel(f"Объём закупки, {unit} (лог. шкала)")
        ax.set_ylabel("Скидка за объём, %")
        ax.set_ylim(0, max(curve["discount"].max(), max_discount or 0) * 100 * 1.25 + 0.5)
        ax.set_title("Кривая скидки за объём")
        _finish(fig, ax, None, grid_axis="y")
    return fig


# --------------------------------------------------------------------------------------
# 6–8. Supplier Cost Breakdown (FR-36…FR-38)
# --------------------------------------------------------------------------------------
def breakdown_structure_chart(compared: pd.DataFrame, benchmark: dict, unit: str = "ед."):
    """Структура цены поставщиков (компоненты + маржа) vs эталон Should-Cost.

    Заштрихованы автоматически заполненные компоненты; ◆ — цена КП (если не совпадает с формулой).
    """
    df = compared.sort_values("calculated_unit_price").reset_index(drop=True)
    rows = [benchmark] + df.to_dict("records")
    labels = ["Should-Cost (эталон)"] + [
        f"{r['supplier_name']}" + ("  *" if r.get("has_imputed_values") else "") for r in rows[1:]
    ]
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 0.55 * len(rows) + 2.4))
        y = np.arange(len(rows))
        left = np.zeros(len(rows))
        parts = [*COMPONENTS, "margin_amount"]
        colors = {**COMPONENT_COLORS, "margin_amount": MARGIN_COLOR}
        names = {**COMPONENT_LABELS, "margin_amount": "Маржа"}
        for part in parts:
            vals = np.array([float(r[part]) for r in rows])
            imputed = [
                i > 0 and (part if part != "margin_amount" else "margin_pct") in str(rows[i].get("imputed_fields", ""))
                for i in range(len(rows))
            ]
            ax.barh(y, vals, left=left, color=colors[part], height=0.62, edgecolor=SURFACE, linewidth=1.5,
                    label=names[part], hatch=None)
            for i in np.where(imputed)[0]:
                ax.barh(y[i], vals[i], left=left[i], height=0.62, color="none", edgecolor=SURFACE, hatch="////",
                        linewidth=0)
            left += vals
        sc_price = float(benchmark["calculated_unit_price"])
        ax.axvline(sc_price, color=INK, lw=1.6, ls="--", zorder=3, label=f"Should-Cost: {fmt_money(sc_price)}")
        xmax = max(left.max(), max(float(r["quoted_unit_price"]) for r in rows))
        for i, r in enumerate(rows):
            q, c = float(r["quoted_unit_price"]), float(r["calculated_unit_price"])
            if i > 0 and r.get("formula_mismatch"):
                ax.scatter(q, i, marker="D", s=70, color=INK, zorder=5, edgecolor=SURFACE, linewidth=1.5)
            text = fmt_money(c) if i == 0 else f"{fmt_money(q)}  ({(q / sc_price - 1) * 100:+.1f}%)"
            if i > 0 and r.get("formula_mismatch"):
                text += f"  ◆ формула {fmt_money(c)}"
            ax.text(max(q, c) + xmax * 0.022, i, text, va="center", fontsize=8.5, color=INK)
        ax.set_yticks(y, labels)
        ax.get_yticklabels()[0].set_fontweight("bold")
        ax.invert_yaxis()
        ax.set_xlim(0, xmax * 1.32)
        _axis_money(ax)
        ax.set_xlabel(f"Цена за {unit}, KZT без НДС")
        ax.set_title("Структура цены: поставщики vs Should-Cost")
        h, lbl = ax.get_legend_handles_labels()
        h += [Patch(facecolor="#bbbbbb", hatch="////", edgecolor=SURFACE, label="Заполнено автоматически"),
              plt.Line2D([], [], marker="D", ls="", color=INK, label="Цена КП ≠ формула")]
        ax.legend(handles=h, loc="upper center", bbox_to_anchor=(0.5, -0.1 - 0.5 / (len(rows) + 4)), ncols=4)
        _finish(fig, ax, "Сумма компонентов × (1 + маржа); * — есть автозаполненные поля; % — цена КП к Should-Cost")
    return fig


def breakdown_deviation_chart(compared: pd.DataFrame, cfg: AnalysisConfig | None = None):
    """Отклонение цены КП и цены по формуле от Should-Cost, % (с коридором Fair / Review)."""
    cfg = cfg or AnalysisConfig()
    df = compared.sort_values("dev_quoted_vs_sc_pct").reset_index(drop=True)
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 0.6 * len(df) + 2.2))
        y = np.arange(len(df))
        ax.axvspan(cfg.lower_pct, cfg.upper_pct, color=STATUS_COLORS[STATUS_FAIR], alpha=0.10, lw=0,
                   label=f"Коридор Fair ({cfg.lower_pct:+g}%…{cfg.upper_pct:+g}%)")
        ax.axvspan(cfg.upper_pct, cfg.review_upper_pct, color=STATUS_COLORS[STATUS_REVIEW], alpha=0.10, lw=0,
                   label=f"Зона Review (до {cfg.review_upper_pct:+g}%)")
        h = 0.36
        ax.barh(y - h / 2, df["dev_quoted_vs_sc_pct"], height=h, color=[STATUS_COLORS[s] for s in df["status"]],
                edgecolor=SURFACE, linewidth=1)
        ax.barh(y + h / 2, df["dev_calculated_vs_sc_pct"], height=h, color="#c9c9c9", edgecolor=SURFACE,
                linewidth=1, label="Цена по формуле (Σ × (1 + маржа))")
        ax.axvline(0, color=INK, lw=1.6)
        span = max(abs(df["dev_quoted_vs_sc_pct"]).max(), abs(df["dev_calculated_vs_sc_pct"]).max(),
                   cfg.review_upper_pct)
        for i, r in df.iterrows():
            v = r["dev_quoted_vs_sc_pct"]
            ax.text(v + (span * 0.02 if v >= 0 else -span * 0.02), i - h / 2,
                    f"{v:+.1f}% {STATUS_ICONS[r['status']]}", va="center", ha="left" if v >= 0 else "right",
                    fontsize=8.5, color=INK)
        ax.set_yticks(y, [f"{n}" + ("  *" if imp else "") for n, imp in zip(df["supplier_name"], df["has_imputed_values"])])
        ax.invert_yaxis()
        lo = min(df["dev_quoted_vs_sc_pct"].min(), df["dev_calculated_vs_sc_pct"].min(), cfg.lower_pct)
        ax.set_xlim(lo - span * 0.25, span * 1.25)
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:+.0f}%"))
        ax.set_xlabel("Отклонение от Should-Cost, %")
        ax.set_title("Отклонение цен от бенчмарка Should-Cost")
        status_handles = [Patch(color=STATUS_COLORS[s], label=f"Цена КП: {STATUS_ICONS[s]} {s}") for s in STATUS_ORDER
                          if s in set(df["status"])]
        hh, _ = ax.get_legend_handles_labels()
        ax.legend(handles=hh + status_handles, loc="upper center",
                  bbox_to_anchor=(0.5, -0.12 - 0.6 / (len(df) + 4)), ncols=3)
        _finish(fig, ax, "Верхний столбец — цена КП (цвет = статус), нижний — цена по формуле; * — автозаполнение")
    return fig


def component_deviation_heatmap(compared: pd.DataFrame):
    """Тепловая карта: отклонение каждого компонента поставщика от эталона Should-Cost, %."""
    cols = [f"{c}_vs_sc_pct" for c in COMPONENTS]
    mat = compared.set_index("supplier_name")[cols].copy()
    mat.columns = [COMPONENT_LABELS[c].replace(" / ", " /\n").replace(" и ", "\nи ") for c in COMPONENTS]
    mat["Маржа,\nп.п."] = compared.set_index("supplier_name")["margin_vs_sc_pp"]
    # маски автозаполненных ячеек — подписываем «≈»
    imputed = compared.set_index("supplier_name")["imputed_fields"].fillna("")
    annot = mat.copy().astype(object)
    for sup in mat.index:
        flds = str(imputed.loc[sup]) if not isinstance(imputed.loc[sup], pd.Series) else str(imputed.loc[sup].iloc[0])
        for c, lbl in zip([*COMPONENTS, "margin_pct"], mat.columns):
            v = mat.loc[sup, lbl]
            v = v.iloc[0] if isinstance(v, pd.Series) else v
            mark = "≈" if c in flds else ""
            annot.loc[sup, lbl] = "—" if not np.isfinite(v) else f"{mark}{v:+.0f}"
    lim = float(np.nanmax(np.abs(mat.to_numpy(dtype=float)))) if np.isfinite(mat.to_numpy(dtype=float)).any() else 1
    lim = max(lim, 10.0)
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(10, 0.45 * len(mat) + 2.4))
        sns.heatmap(mat.astype(float), annot=annot.to_numpy(), fmt="", cmap="RdBu_r", center=0, vmin=-lim, vmax=lim,
                    linewidths=2, linecolor=SURFACE, ax=ax, cbar_kws={"label": "% к эталону (маржа — п.п.)"},
                    annot_kws={"fontsize": 9})
        ax.set_xlabel("")
        ax.set_ylabel("")
        ax.tick_params(axis="x", rotation=0)
        ax.set_title("Отклонение компонентов от структуры Should-Cost")
        ax.text(0, 1.01, "Красный — дороже эталона, синий — дешевле; ≈ — значение заполнено автоматически",
                transform=ax.transAxes, fontsize=9, color=INK_2, va="bottom")
        fig.tight_layout()
    return fig


def fig_to_bytes(fig, fmt: str = "png", dpi: int = 200) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, dpi=dpi, bbox_inches="tight")
    return buf.getvalue()
