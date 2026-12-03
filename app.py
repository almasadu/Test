"""Multi-Category Should-Cost & Quote Analyzer — Streamlit UI.

Запуск: streamlit run app.py
UI только собирает ввод и показывает результат; вся логика — в src/ (NFR-02).
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from src import ai_assistant as ai
from src import charts
from src import cost_breakdown as cb
from src.data_generator import add_breakdown_gaps, add_dirty_rows, generate_breakdown, generate_quotes
from src.pricing_engine import (
    COMPONENT_LABELS, COMPONENTS, ValidationError, calculate_should_cost, discount_curve, get_param_specs, list_categories, load_params,
    sensitivity,
)
from src.quote_analyzer import (
    STATUS_BELOW, STATUS_FAIR, STATUS_ORDER, STATUS_OVER, STATUS_REVIEW, AnalysisConfig, QuoteValidationError,
    analyze_quotes, load_quotes, savings_summary,
)

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"

st.set_page_config(page_title="Should-Cost & Quote Analyzer", page_icon="📊", layout="wide")

PARAMS = load_params()
CATEGORIES = list_categories(PARAMS)
IMPACT_RU = {"high": "🔴 высокое", "medium": "🟠 среднее", "low": "⚪ низкое"}
STATUS_BG = {STATUS_FAIR: "#e3f6e6", STATUS_REVIEW: "#fff4d6", STATUS_BELOW: "#fde7dc", STATUS_OVER: "#fadcdc"}


def money(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ") + " ₸"


def fmt_table(df: pd.DataFrame, fmt: dict) -> pd.DataFrame:
    """Форматирует колонки в строки для отображения (пробел — разделитель тысяч)."""
    out = df.copy()
    for col, f in fmt.items():
        if col in out:
            out[col] = out[col].map(lambda v, f=f: "—" if pd.isna(v) else f(v))
    return out


def num(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def show_fig(fig, name: str) -> None:
    st.pyplot(fig, width="stretch")
    c1, c2, _ = st.columns([1, 1, 6])
    c1.download_button("PNG", charts.fig_to_bytes(fig, "png"), f"{name}.png", "image/png", key=f"png_{name}")
    c2.download_button("SVG", charts.fig_to_bytes(fig, "svg"), f"{name}.svg", "image/svg+xml", key=f"svg_{name}")
    plt.close(fig)


# ======================================================================================
# Sidebar: ввод
# ======================================================================================
with st.sidebar:
    st.header("Параметры расчёта")
    category = st.selectbox(
        "Категория закупки", list(CATEGORIES),
        format_func=lambda k: f"{CATEGORIES[k]} — {PARAMS['categories'][k].get('name_ru', '')}".rstrip(" —"),
    )
    cat_cfg = PARAMS["categories"][category]
    st.caption(f"Пример: {cat_cfg['example']}")

    quantity = st.number_input(
        f"Объём закупки Q, {cat_cfg['unit']}", value=float(cat_cfg["default_quantity"]), step=1.0,
        key=f"{category}_quantity", help="Обязательное поле. Q ≤ 0 блокирует расчёт (BR-07).",
    )
    st.info("Пустое поле → подставляется справочное значение (proxy) и расчёт помечается флагом.", icon="ℹ️")

    specs = get_param_specs(category, PARAMS)
    inputs: dict[str, float | None] = {}

    def param_input(name: str, spec: dict) -> None:
        is_share = spec["unit"] == "доля"
        default = spec["default"] * 100 if is_share else spec["default"]
        unit = "%" if is_share else spec["unit"]
        val = st.number_input(
            f"{spec['label']}, {unit}", value=None, placeholder=f"proxy: {default:g}",
            key=f"{category}_{name}", help=f"Источник: {spec['source']}. Влияние: {spec.get('impact', 'low')}.",
            format="%.4g" if is_share else "%.2f",
        )
        inputs[name] = None if val is None else (val / 100 if is_share else val)

    with st.expander(f"Драйверы категории «{cat_cfg['name']}»", expanded=True):
        for n, s in specs.items():
            if s["group"] == "category":
                param_input(n, s)
    with st.expander("Общие драйверы (курс, налоги, маржа)", expanded=False):
        for n, s in specs.items():
            if s["group"] == "common":
                param_input(n, s)

    def fill_defaults(clear: bool = False) -> None:
        for n, s in specs.items():
            st.session_state[f"{category}_{n}"] = None if clear else (
                s["default"] * 100 if s["unit"] == "доля" else s["default"])

    st.button("Заполнить поля справочными значениями", on_click=fill_defaults, width="stretch", key="btn_fill")
    st.button("Очистить поля (всё — proxy)", on_click=fill_defaults, kwargs={"clear": True}, key="btn_clear",
              width="stretch")

# ======================================================================================
# Расчёт
# ======================================================================================
st.title("Should-Cost & Quote Analyzer")
st.caption(f"Категория: **{cat_cfg['name']}** · единица: {cat_cfg['unit_long']} · валюта расчёта: KZT, без НДС")

result = None
try:
    result = calculate_should_cost(category, quantity, inputs, PARAMS)
except ValidationError as exc:
    st.error("**Расчёт заблокирован — исправьте входные данные:**\n\n" + "\n".join(f"- {e}" for e in exc.errors))

ai_quotes: tuple | None = None  # (analysis, summary) для ИИ-помощника
ai_breakdown: pd.DataFrame | None = None  # Cost Breakdown, сравнённый со Should-Cost

tab_sc, tab_bd, tab_quotes, tab_sens, tab_ai, tab_method = st.tabs(
    ["📊 Should-Cost", "🧾 Cost Breakdown", "📥 Анализ КП", "🎯 Чувствительность", "🤖 ИИ-помощник",
     "📘 Методология и требования"]
)

# --------------------------------------------------------------------------------------
with tab_sc:
    if result is None:
        st.warning("Нет результата: см. ошибки валидации выше.")
    else:
        c = st.columns(4)
        c[0].metric(f"Should-Cost за {result.unit} (без НДС)", money(result.should_cost_unit))
        c[1].metric(f"Should-Cost за {result.unit} (с НДС)", money(result.should_cost_unit_gross))
        c[2].metric("Партия (без НДС)", money(result.should_cost_total))
        c[3].metric("Скидка за объём", f"{result.discount:.1%}",
                    help=f"Потолок {result.inputs_used['max_discount']:.0%}")
        for w in result.warnings:
            st.warning(w)

        if result.assumptions:
            high = [a for a in result.assumptions if a.impact == "high"]
            msg = f"⚠️ **Использованы допущения / Proxy: {len(result.assumptions)}**"
            if high:
                msg += " — в т.ч. с высоким влиянием: " + ", ".join(a.label for a in high)
            (st.warning if high else st.info)(msg)
            with st.expander("Список допущений (подробнее — docs/assumptions_log.md)"):
                st.dataframe(pd.DataFrame([{
                    "Параметр": a.label, "Значение": f"{a.value * 100:g} %" if a.unit == "доля" else f"{a.value:g} {a.unit}",
                    "Источник прокси": a.source, "Влияние": IMPACT_RU.get(a.impact, a.impact),
                } for a in result.assumptions]), hide_index=True, width="stretch")
        else:
            st.success("Все драйверы заданы пользователем — допущения не использованы.")

        o1, o2 = st.columns(2)
        include_vat = o1.toggle("Показать НДС в каскаде", value=False)
        per_total = o2.toggle("Каскад на всю партию", value=False)
        show_fig(charts.waterfall_chart(result, include_vat=include_vat, per="total" if per_total else "unit"),
                 f"waterfall_{category}")

        left, right = st.columns([3, 2])
        with left:
            st.subheader("Разложение Base Cost")
            bd = result.breakdown_df()
            st.dataframe(fmt_table(bd, {"KZT за ед.": num, "Доля Base Cost, %": lambda v: f"{v:.1f}"}),
                         hide_index=True, width="stretch")
        with right:
            st.subheader("Итог")
            st.dataframe(pd.DataFrame({
                "Показатель": ["Base Cost", "− скидка за объём", "+ маржа", "Should-Cost net", "НДС", "Should-Cost gross"],
                "KZT за ед.": [result.base_cost_unit, -result.discount_amount_unit, result.margin_amount_unit,
                               result.should_cost_unit, result.vat_amount_unit, result.should_cost_unit_gross],
            }).pipe(fmt_table, {"KZT за ед.": num}), hide_index=True, width="stretch")

        st.subheader("Скидка за объём")
        curve = discount_curve(category, result.inputs_used["max_discount"],
                               q_max=max(result.quantity * 5, cat_cfg["default_quantity"] * 50), params=PARAMS)
        show_fig(charts.discount_curve_chart(curve, result.quantity, result.discount, result.unit,
                                             result.inputs_used["max_discount"],
                                             stepwise=cat_cfg["discount"]["model"] == "tiered"),
                 f"discount_{category}")

# --------------------------------------------------------------------------------------
SEVERITY_RU = {"error": "⛔ ошибка", "warning": "⚠️ исправлено", "imputed": "✏️ автозаполнение",
               "mismatch": "≠ расхождение", "info": "ℹ️ инфо"}
IMPUTED_BG = "background-color: #fff1c2"
BD_FIELDS = {"supplier_name": "Поставщик", **COMPONENT_LABELS, "margin_pct": "Маржа, %",
             "direct_subtotal": "Σ компонентов", "calculated_unit_price": "Цена по формуле",
             "quoted_unit_price": "Цена КП", "mismatch_pct": "КП vs формула, %", "imputed_fields": "Заполнено авто",
             "has_imputed_values": "Есть авто"}

with tab_bd:
    if result is None:
        st.warning("Сначала исправьте входные данные — без Should-Cost сравнивать разбивку не с чем.")
    else:
        st.markdown(
            "Единая структура **Supplier Cost Breakdown** (за единицу, KZT без НДС): `supplier_name`, "
            "`raw_material_cost`, `manufacturing_cost`, `logistics_packaging_cost`, `overhead_cost`, "
            "`margin_pct` (доля `0.12` или `12` / `12%`), `quoted_unit_price`; опционально `quantity`, `comment`."
        )
        st.latex(r"\text{direct\_subtotal} = \text{raw} + \text{manufacturing} + \text{logistics\_packaging} "
                 r"+ \text{overhead}")
        st.latex(r"\text{calculated\_unit\_price} = \text{direct\_subtotal} \times (1 + \text{margin\_pct})")

        if st.session_state.get("bd_category") != category:
            st.session_state.pop("breakdown", None)
            st.session_state["bd_category"] = category

        def on_bd_upload():
            f = st.session_state.get("bd_uploader")
            if f is not None:
                st.session_state["breakdown"] = ("file", f.name, f.getvalue())

        def load_bd_demo():
            demo = add_breakdown_gaps(generate_breakdown(category, result, n_suppliers=7,
                                                         seed=int(st.session_state.get("bd_seed", 11))))
            st.session_state["breakdown"] = ("demo", "Демо-файл с пропусками", demo)

        template = cb.breakdown_template(category, result, PARAMS)
        b1, b2, b3, b4 = st.columns([4, 2, 4, 1.4])
        b1.download_button("📄 Скачать шаблон Cost Breakdown", cb.to_file_bytes(template, "csv"),
                           f"cost_breakdown_template_{category}.csv", "text/csv", width="stretch",
                           key="bd_template_csv", help="CSV (UTF-8), 2 строки-примера вокруг эталона категории")
        b2.download_button("Шаблон .xlsx", cb.to_file_bytes(template, "xlsx"),
                           f"cost_breakdown_template_{category}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch",
                           key="bd_template_xlsx", help="Excel с листом-описанием колонок")
        b3.button("🧪 Загрузить демо-файл с пропусками", type="primary", width="stretch", key="bd_demo",
                  on_click=load_bd_demo)
        b4.number_input("seed", value=11, step=1, min_value=0, key="bd_seed", label_visibility="collapsed",
                        help="seed генератора демо-данных")
        st.file_uploader("…или загрузите Cost Breakdown поставщиков (CSV / Excel)", type=["csv", "xlsx", "xls"],
                         key="bd_uploader", on_change=on_bd_upload)

        with st.expander("Настройки валидации и автозаполнения"):
            s1, s2, s3 = st.columns(3)
            tolerance = s1.number_input("Допуск «цена КП vs формула», ±%", value=cb.get_tolerance(PARAMS),
                                        min_value=0.0, step=0.5, key="bd_tol")
            method = s2.radio("Метод заполнения пропусков", [cb.METHOD_NORMS, cb.METHOD_RECONCILE], key="bd_method",
                              format_func={cb.METHOD_NORMS: "По нормам категории",
                                           cb.METHOD_RECONCILE: "Добор до цены КП"}.get,
                              help="Нормы: пропуск = доля нормы × оценка base cost по известным компонентам. "
                                   "Добор: пропуски закрывают разницу цена/(1+маржа) − Σизвестных.")
            bd_reprice = s3.checkbox("Should-Cost под quantity строки", value=False, key="bd_reprice")
            norms = cb.get_norms(category, PARAMS)
            st.caption("Коэффициенты автозаполнения (доли direct_subtotal) для категории: "
                       + " · ".join(f"{COMPONENT_LABELS[c]} {norms[c]:.1%}" for c in COMPONENTS)
                       + f" · маржа {norms['margin_pct']:.0%}")

        source = st.session_state.get("breakdown")
        if source is None:
            st.info("Скачайте шаблон и заполните его, загрузите файл или нажмите «Загрузить демо-файл с пропусками».")
        else:
            kind, label, payload = source
            st.caption(f"Источник: **{label}**")
            try:
                if kind == "demo":
                    bd = cb.process_breakdown(payload, category, PARAMS, tolerance, method)
                else:
                    bd = cb.load_breakdown(payload, category, filename=label, params=PARAMS,
                                           tolerance_pct=tolerance, method=method)
                rep = bd.report

                st.subheader("Отчёт валидации и автозаполнения")
                k = st.columns(5)
                k[0].metric("Строк проверено", rep.rows_total)
                k[1].metric("Принято / отклонено", f"{rep.rows_valid} / {rep.rows_rejected}")
                k[2].metric("С автозаполнением", rep.rows_imputed, help="Строк, где заполнено хотя бы одно поле")
                k[3].metric("Полей заполнено", rep.fields_imputed)
                k[4].metric("Расхождений формулы", rep.mismatches,
                            help=f"|цена КП − Σкомпонентов × (1 + маржа)| > {rep.tolerance_pct:g}% расчётной цены")
                if rep.rows_rejected:
                    st.error("Отклонены строки: " + "; ".join(
                        f"№{r.row} «{r.supplier_name}» — {r.reason}" for r in bd.rejected.itertuples()))
                if rep.mismatches:
                    st.warning(f"У {rep.mismatches} поставщ. цена КП не сходится с формулой "
                               "Σкомпонентов × (1 + маржа) — запросите пояснение разницы.")
                for w in rep.warnings:
                    st.warning(w)
                if rep.fields_imputed:
                    st.info(f"Автоматически заполнено {rep.fields_imputed} полей в {rep.rows_imputed} строках "
                            "(подсвечены жёлтым). Это оценка по нормам категории — запросите у поставщиков "
                            "фактические значения.", icon="✏️")
                r1, r2 = st.columns([3, 2])
                with r1:
                    with st.expander(f"Журнал проверок ({len(rep.issues)})", expanded=False):
                        st.dataframe(rep.issues.assign(severity=rep.issues["severity"].map(SEVERITY_RU)).rename(
                            columns={"row": "Строка", "supplier": "Поставщик", "field": "Поле",
                                     "severity": "Тип", "message": "Сообщение"}), hide_index=True, width="stretch")
                with r2:
                    if rep.fields_imputed:
                        st.dataframe(rep.imputed_by_field_df(), hide_index=True, width="stretch")

                compared = cb.compare_to_should_cost(bd.data, result, AnalysisConfig(), reprice_by_quantity=bd_reprice)
                ai_breakdown = compared

                st.subheader("Данные после валидации и автозаполнения")
                cols = list(BD_FIELDS)
                view = compared[cols].copy()
                view["margin_pct"] = view["margin_pct"] * 100
                shown = fmt_table(view, {**{c: num for c in [*COMPONENTS, "direct_subtotal", "calculated_unit_price",
                                                             "quoted_unit_price"]},
                                         "margin_pct": lambda v: f"{v:.1f}", "mismatch_pct": lambda v: f"{v:+.1f}",
                                         "has_imputed_values": lambda v: "✏️ да" if v else ""})
                css = pd.DataFrame("", index=shown.index, columns=shown.columns)
                for i, flds in compared["imputed_fields"].items():
                    for fld in filter(None, (x.strip() for x in str(flds).split(","))):
                        if fld in css.columns:
                            css.loc[i, fld] = IMPUTED_BG
                css.loc[compared["formula_mismatch"].to_numpy(), "mismatch_pct"] = "background-color: #fadcdc"
                shown.columns = css.columns = [BD_FIELDS[c] for c in cols]
                st.dataframe(shown.style.apply(lambda _: css, axis=None), hide_index=True, width="stretch")
                st.download_button("Скачать очищенный Cost Breakdown (CSV)", cb.to_file_bytes(compared, "csv"),
                                   f"cost_breakdown_validated_{category}.csv", "text/csv", key="bd_dl")

                st.subheader("Отклонение от Should-Cost")
                kp = cb.breakdown_kpis(compared)
                ref = cb.benchmark_row(result)
                m = st.columns(4)
                m[0].metric(f"Should-Cost за {result.unit}", money(result.should_cost_unit))
                m[1].metric("Медиана: цена КП vs Should-Cost", f"{kp['median_dev_quoted_pct']:+.1f}%")
                m[2].metric("Медиана: цена по формуле vs Should-Cost", f"{kp['median_dev_calculated_pct']:+.1f}%")
                m[3].metric(f"Мин. цена КП: {kp['best_supplier']}", money(kp["best_price"]),
                            f"{kp['best_dev_pct']:+.1f}% к Should-Cost", delta_color="inverse")
                dev = compared[["supplier_name", "calculated_unit_price", "quoted_unit_price", "should_cost_unit",
                                "dev_calculated_vs_sc_pct", "dev_quoted_vs_sc_pct", "mismatch_pct", "status"]]
                dev = dev.sort_values("dev_quoted_vs_sc_pct").rename(columns={
                    "supplier_name": "Поставщик", "calculated_unit_price": "Цена по формуле",
                    "quoted_unit_price": "Цена КП", "should_cost_unit": "Should-Cost",
                    "dev_calculated_vs_sc_pct": "Формула vs SC, %", "dev_quoted_vs_sc_pct": "КП vs SC, %",
                    "mismatch_pct": "КП vs формула, %", "status": "Статус"})
                dev = fmt_table(dev, {**{c: num for c in ["Цена по формуле", "Цена КП", "Should-Cost"]},
                                      **{c: (lambda v: f"{v:+.1f}") for c in ["Формула vs SC, %", "КП vs SC, %",
                                                                             "КП vs формула, %"]}})
                st.dataframe(dev.style.map(lambda x: f"background-color: {STATUS_BG.get(x, '')}", subset=["Статус"]),
                             hide_index=True, width="stretch")

                show_fig(charts.breakdown_structure_chart(compared, ref, unit=result.unit),
                         f"breakdown_structure_{category}")
                show_fig(charts.breakdown_deviation_chart(compared), f"breakdown_deviation_{category}")
                show_fig(charts.component_deviation_heatmap(compared), f"breakdown_heatmap_{category}")
            except (cb.BreakdownValidationError, ValueError) as exc:
                st.error(f"Не удалось обработать Cost Breakdown: {exc}")

# --------------------------------------------------------------------------------------
with tab_quotes:
    if result is None:
        st.warning("Сначала исправьте входные данные — без Should-Cost сравнивать КП не с чем.")
    else:
        st.markdown(
            "Обязательные колонки: `supplier_name`, `unit_price`, `quantity`, `delivery_days`; "
            "опционально: `incoterms`, `payment_terms_days`. Цены — KZT за единицу без НДС. "
            "Разделитель `,` или `;`, числа вида `1 234,50` поддерживаются."
        )

        # источник КП хранится в session_state и привязан к категории
        if st.session_state.get("quotes_category") != category:
            st.session_state.pop("quotes", None)
            st.session_state["quotes_category"] = category

        def on_upload():
            f = st.session_state.get("uploader")
            if f is not None:
                st.session_state["quotes"] = ("file", f.name, f.getvalue())

        b1, b2, b3 = st.columns([2, 2, 3])
        seed = b3.number_input("seed демо-данных", value=42, step=1, min_value=0)
        if b1.button("Загрузить демо-КП", type="primary", width="stretch", key="btn_demo"):
            st.session_state["quotes"] = ("demo", "Демо-КП", generate_quotes(
                category, result.should_cost_unit, result.quantity, n_suppliers=7, seed=int(seed)))
        if b2.button("Демо-КП с ошибками в данных", width="stretch", key="btn_dirty"):
            st.session_state["quotes"] = ("demo", "Демо-КП с ошибками", add_dirty_rows(generate_quotes(
                category, result.should_cost_unit, result.quantity, n_suppliers=7, seed=int(seed))))
        st.file_uploader("…или загрузите CSV / Excel", type=["csv", "xlsx", "xls"], key="uploader",
                         on_change=on_upload)

        with st.expander("Настройки оценки (коридор, z-score, стоимость денег)"):
            k1, k2, k3, k4, k5 = st.columns(5)
            cfg = AnalysisConfig(
                lower_pct=k1.number_input("Нижняя граница Fair, %", value=-5.0, max_value=0.0, step=0.5),
                upper_pct=k2.number_input("Верхняя граница Fair, %", value=8.0, min_value=0.0, step=0.5),
                review_upper_pct=k3.number_input("Порог Overpriced, %", value=20.0, min_value=0.0, step=1.0),
                z_threshold=k4.number_input("Порог |z|", value=2.0, min_value=0.5, step=0.1),
                cost_of_capital=k5.number_input("Стоимость капитала, % год.", value=16.0, min_value=0.0, step=1.0) / 100,
            )
            reprice = st.checkbox("Пересчитывать Should-Cost под количество в каждом КП (BR-15)", value=True)

        source = st.session_state.get("quotes")
        if source is None:
            st.info("Загрузите файл или нажмите «Загрузить демо-КП».")
        else:
            kind, label, payload = source
            st.caption(f"Источник: **{label}**")
            try:
                cfg.validate()
                loaded = load_quotes(payload) if kind == "demo" else load_quotes(payload, filename=label)
                for w in loaded.warnings:
                    st.warning(w)
                if not loaded.rejected.empty:
                    with st.expander(f"Исключённые строки ({len(loaded.rejected)})"):
                        st.dataframe(loaded.rejected[["source_row", "supplier_name", "unit_price", "quantity",
                                                      "delivery_days", "reason"]], hide_index=True,
                                     width="stretch")

                sc_fn = (lambda q: calculate_should_cost(category, q, inputs, PARAMS).should_cost_unit) \
                    if reprice else result.should_cost_unit
                analysis = analyze_quotes(loaded.quotes, sc_fn, cfg)
                summary = savings_summary(analysis, result.quantity, result.should_cost_unit)
                ai_quotes = (analysis, summary)

                m = st.columns(4)
                m[0].metric(f"Лучшее КП: {summary['best_supplier']}", money(summary["best_unit_price"]),
                            help="Лучшая эффективная цена среди КП со статусом Fair / Review (BR-17)")
                m[1].metric("Экономия vs самое дорогое КП", money(summary["savings_vs_max"]))
                m[2].metric("Экономия vs среднее КП", money(summary["savings_vs_avg"]))
                m[3].metric("Потенциал переговоров до Should-Cost", money(summary["negotiation_potential"]),
                            f"−{summary['negotiation_potential_pct']:.1f}% к лучшему КП" if summary[
                                "negotiation_potential"] else None, delta_color="off",
                            help="Сколько можно снять с лучшего КП до уровня Should-Cost. 0 — лучшее КП уже ≤ Should-Cost.")
                st.caption(f"Экономия — на запрошенный объём Q = {result.quantity:g} {result.unit}. "
                           "Лучшее КП — среди Fair / Review по эффективной цене с учётом отсрочки (BR-17).")
                if summary["status_counts"].get(STATUS_BELOW):
                    st.warning("Есть КП ниже коридора: проверьте спецификацию, условия поставки и риск демпинга "
                               "до того, как выбирать их.")

                view = analysis.rename(columns={
                    "rank": "Ранг", "supplier_name": "Поставщик", "unit_price": "Цена за ед.",
                    "should_cost_unit": "Should-Cost", "abs_diff": "Δ, KZT", "pct_diff": "Δ, %", "z_score": "z-score",
                    "status": "Статус", "quantity": "Кол-во", "total_price": "Сумма КП", "delivery_days": "Срок, дн.",
                    "incoterms": "Incoterms", "payment_terms_days": "Отсрочка, дн.",
                    "effective_unit_price": "Эфф. цена",
                }).drop(columns=["z_outlier", "source_row"], errors="ignore")
                shown = fmt_table(view, {**{c: num for c in ["Цена за ед.", "Should-Cost", "Δ, KZT", "Сумма КП",
                                                             "Эфф. цена"]},
                                         "Кол-во": lambda v: f"{v:g}", "Срок, дн.": lambda v: f"{v:g}",
                                         "Отсрочка, дн.": lambda v: f"{v:g}",
                                         "Δ, %": lambda v: f"{v:+.1f}", "z-score": lambda v: f"{v:+.2f}"})
                styled = shown.style.map(lambda s: f"background-color: {STATUS_BG.get(s, '')}", subset=["Статус"])
                st.subheader("Ранжирование поставщиков")
                st.dataframe(styled, hide_index=True, width="stretch")
                st.download_button("Скачать анализ (CSV)", analysis.to_csv(index=False).encode("utf-8-sig"),
                                   f"quote_analysis_{category}.csv", "text/csv")

                show_fig(charts.quotes_comparison_chart(analysis, result.should_cost_unit, cfg, unit=result.unit),
                         f"quotes_vs_should_cost_{category}")
                show_fig(charts.price_distribution_chart(analysis, result.should_cost_unit, unit=result.unit),
                         f"price_distribution_{category}")
            except (QuoteValidationError, ValueError) as exc:
                st.error(f"Не удалось проанализировать КП: {exc}")

# --------------------------------------------------------------------------------------
with tab_sens:
    if result is None:
        st.warning("Нет результата: см. ошибки валидации выше.")
    else:
        delta = st.slider("Шаг изменения драйвера, ±%", 5, 30, 10, step=5) / 100
        sens = sensitivity(category, quantity, inputs, delta=delta, params=PARAMS)
        st.markdown("Какие данные важнее всего уточнить перед переговорами: каждый драйвер по очереди "
                    f"изменяется на ±{delta:.0%} при прочих равных.")
        show_fig(charts.tornado_chart(sens, result.should_cost_unit, delta=delta), f"tornado_{category}")
        st.dataframe(sens[["label", "value", "sc_low", "sc_high", "swing_pct"]].rename(columns={
            "label": "Драйвер", "value": "Значение", "sc_low": f"Should-Cost при −{delta:.0%}",
            "sc_high": f"Should-Cost при +{delta:.0%}", "swing_pct": "Размах, %"}).pipe(fmt_table, {
            "Значение": lambda v: f"{v:g}", f"Should-Cost при −{delta:.0%}": num, f"Should-Cost при +{delta:.0%}": num,
            "Размах, %": lambda v: f"{v:.2f}"}), hide_index=True, width="stretch")

# --------------------------------------------------------------------------------------
with tab_ai:
    st.subheader("ИИ-помощник закупщика")
    if result is None:
        st.warning("Нет результата: см. ошибки валидации выше.")
    else:
        st.caption("Модель видит текущий расчёт, допущения, Cost Breakdown и КП с других вкладок и отвечает "
                   "только по ним. "
                   "Запросы идут через OpenRouter; расход — с баланса вашего ключа.")
        api_key = ai.get_api_key(st.secrets)
        if not api_key:
            with st.container(border=True):
                st.markdown("**Нужен ключ OpenRouter.** Безопасный способ — секрет `OPENROUTER_API_KEY` в "
                            "`.streamlit/secrets.toml` (локально) или в *Settings → Secrets* на Streamlit Cloud. "
                            "Никогда не коммитьте ключ в репозиторий.")
                api_key = st.text_input("…или вставьте ключ только на эту сессию", type="password",
                                        key="ai_key_input", placeholder="sk-or-v1-…") or None
        model = st.selectbox("Модель", list(ai.MODELS), format_func=ai.MODELS.get, key="ai_model")

        history: list[dict] = st.session_state.setdefault("ai_chat", [])
        suppliers = list(dict.fromkeys(
            (list(ai_quotes[0]["supplier_name"]) if ai_quotes else [])
            + (list(ai_breakdown["supplier_name"]) if ai_breakdown is not None else [])))
        b1, b2, b3, b4 = st.columns([1, 1, 1, 1])
        pending = None
        if b1.button(ai.ACTIONS["explain"][0], width="stretch", disabled=not api_key, key="ai_explain"):
            pending = (ai.ACTIONS["explain"][0], ai.action_prompt("explain"))
        if b2.button(ai.ACTIONS["negotiate"][0], width="stretch", disabled=not (api_key and suppliers),
                     key="ai_negotiate", help=None if suppliers else "Сначала загрузите КП или Cost Breakdown"):
            pending = (ai.ACTIONS["negotiate"][0], ai.action_prompt("negotiate"))
        supplier = b4.selectbox("Поставщик для письма", suppliers or ["— нет КП —"], key="ai_supplier",
                                label_visibility="collapsed")
        if b3.button(ai.ACTIONS["email"][0], width="stretch", disabled=not (api_key and suppliers), key="ai_email"):
            pending = (f"{ai.ACTIONS['email'][0]}: {supplier}", ai.action_prompt("email", supplier))

        for m in history:
            with st.chat_message(m["role"]):
                st.markdown(m.get("display") or m["content"])
        question = st.chat_input("Спросите о расчёте или КП…", disabled=not api_key, key="ai_input")
        if question:
            pending = (question, question)

        if pending and api_key:
            display, prompt = pending
            context = ai.build_context(result, *(ai_quotes or (None, None)),
                                       sens=sensitivity(category, quantity, inputs, params=PARAMS),
                                       breakdown=ai_breakdown)
            with st.chat_message("user"):
                st.markdown(display)
            with st.chat_message("assistant"):
                try:
                    answer = st.write_stream(ai.chat_stream(ai.build_messages(context, prompt, history),
                                                            api_key, model=model))
                except ai.AIError as exc:
                    st.error(str(exc))
                    answer = None
            if answer:
                history += [{"role": "user", "content": prompt, "display": display},
                            {"role": "assistant", "content": answer}]
        if history and st.button("Очистить диалог", key="ai_clear"):
            history.clear()
            st.rerun()

# --------------------------------------------------------------------------------------
with tab_method:
    st.header("Методология расчёта")
    st.latex(r"\text{Base Cost}_{unit} = \text{Raw/Component} + \text{Conversion/Processing} + \text{Logistics \& Duties}")
    st.latex(r"\text{Volume Factor} = 1 - \text{Discount}(Q),\quad 0 \le \text{Discount}(Q) \le \text{max\_discount}")
    st.latex(r"\text{Should-Cost}_{unit} = \text{Base Cost}_{unit} \times \text{Volume Factor} \times (1 + \text{Target Margin})")
    st.latex(r"\text{Should-Cost}_{total} = \text{Should-Cost}_{unit} \times Q")
    st.latex(r"\text{pct\_diff} = \frac{p - \text{SC}}{\text{SC}} \times 100,\qquad z = \frac{p - \bar p}{\sigma_p}")

    st.subheader("Supplier Cost Breakdown")
    st.latex(r"\text{direct\_subtotal} = \text{raw\_material} + \text{manufacturing} + "
             r"\text{logistics\_packaging} + \text{overhead}")
    st.latex(r"\text{calculated\_unit\_price} = \text{direct\_subtotal} \times (1 + \text{margin\_pct}),\qquad "
             r"\text{mismatch} = \left|\frac{\text{quoted} - \text{calculated}}{\text{calculated}}\right| > 2\%")
    st.latex(r"\widehat{c}_{miss} = s_{miss} \times \frac{\sum c_{known}}{\sum s_{known}}"
             r"\quad\text{или}\quad s_{miss} \times \frac{\text{quoted}}{1 + m}\ \text{(если компонентов нет)}")
    st.dataframe(pd.DataFrame([{
        "Категория": f"{c['name']} — {c.get('name_ru', '')}",
        **{COMPONENT_LABELS[k]: f"{c['breakdown_norms'][k]:.1%}" for k in COMPONENTS},
        "Маржа": f"{c['breakdown_norms']['margin_pct']:.0%}",
    } for c in PARAMS["categories"].values()]), hide_index=True, width="stretch")
    st.caption("Коэффициенты автозаполнения = доли компонентов в direct_subtotal эталонной модели Should-Cost "
               "категории при справочных драйверах (docs/assumptions_log.md, A-16).")

    st.subheader("Правила оценки КП")
    st.table(pd.DataFrame({
        "Статус": [STATUS_OVER, STATUS_BELOW, STATUS_REVIEW, STATUS_FAIR],
        "Условие (проверка сверху вниз)": ["pct_diff > +20% или z > 2", "pct_diff < −5% или z < −2",
                                           "+8% < pct_diff ≤ +20%", "−5% ≤ pct_diff ≤ +8%"],
        "Действие закупщика": ["Исключить / жёсткие переговоры", "Проверить спецификацию и риск демпинга",
                               "Переговоры о снижении", "Можно принимать"],
    }))

    st.subheader(f"Входные данные и источники — {cat_cfg['name']}")
    st.dataframe(pd.DataFrame([{
        "Драйвер": s["label"], "Ключ": n, "Ед.": s["unit"], "Default (proxy)": s["default"],
        "Влияние": IMPACT_RU.get(s.get("impact"), ""), "Ожидаемый источник": s["source"],
        "Группа": "категория" if s["group"] == "category" else "общий",
    } for n, s in get_param_specs(category, PARAMS).items()]), hide_index=True, width="stretch")

    for title, fname in [("Математическая модель (methodology.md)", "methodology.md"),
                         ("Допущения и ограничения (assumptions_log.md)", "assumptions_log.md"),
                         ("Граничные случаи и тест-кейсы (test_cases.md)", "test_cases.md"),
                         ("Бизнес-требования (BRD.md)", "BRD.md")]:
        with st.expander(title):
            path = DOCS / fname
            st.markdown(path.read_text(encoding="utf-8") if path.exists() else f"Файл {fname} не найден.")
