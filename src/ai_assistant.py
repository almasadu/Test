"""ИИ-помощник закупщика через OpenRouter (OpenAI-совместимый Chat Completions API).

Ключ берётся из st.secrets / переменной окружения OPENROUTER_API_KEY и никогда не хранится в коде.
Модуль не зависит от Streamlit: контекст собирается из результатов pricing_engine и quote_analyzer.
"""
from __future__ import annotations

import json
import os
from typing import Any, Iterator

import pandas as pd
import requests

from .pricing_engine import COMPONENT_LABELS, COMPONENTS, ShouldCostResult

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
MODELS = {
    "anthropic/claude-haiku-5.5": "Claude Haiku 5.5 — быстро и дёшево (по умолчанию)",
    "anthropic/claude-sonnet-5.5": "Claude Sonnet 5.5 — глубже анализ, дороже",
    "anthropic/claude-opus-5.5": "Claude Opus 5.5 — самый сильный, дороже",
}
MAX_CONTEXT_QUOTES = 30
MAX_TOKENS = 3000  # с запасом: Sonnet/Opus сначала тратят часть токенов на рассуждение


def reasoning_for(model: str) -> dict:
    """Haiku отвечает без рассуждения (быстрее, дешевле); у Sonnet/Opus оно обязательно — делаем коротким."""
    return {"enabled": False} if "haiku" in model else {"effort": "low"}

SYSTEM_PROMPT = """Ты — опытный эксперт по закупкам (category manager) и аналитик Should-Cost в Казахстане.
Тебе передают расчёт справедливой цены (Should-Cost) и, если есть, анализ коммерческих предложений (КП).
Правила:
- Опирайся только на переданные данные. Не выдумывай рыночные цены, курсы, названия компаний и факты.
- Если значение помечено как допущение (proxy), прямо скажи, что его нужно подтвердить.
- Суммы — в тенге (₸) без НДС, если не сказано иное. Числа пиши с пробелом между тысячами.
- Отвечай по-русски, кратко и по делу, в Markdown: короткие заголовки, списки, жирным — ключевые цифры.
- Статусы КП: Fair / Competitive (−5…+8% к Should-Cost), Review Required (+8…+20%),
  Overpriced / Anomaly (> +20% или z > 2), Below Corridor / Verify (< −5%: риск демпинга или не той спецификации).
- Cost Breakdown поставщика: цена по формуле = (сырьё + производство + логистика/упаковка + накладные) × (1 + маржа).
  Значения с «≈» оценены по нормам категории, а не раскрыты поставщиком — их нужно запросить. Компоненты,
  заметно превышающие эталон Should-Cost, и расхождение цены КП с формулой — главные аргументы в переговорах."""

ACTIONS = {
    "explain": (
        "Объяснить расчёт",
        "Объясни расчёт Should-Cost для руководителя простым языком: из чего складывается цена (крупнейшие статьи "
        "в %), как влияют скидка за объём и маржа, какие допущения самые рискованные и что уточнить в первую "
        "очередь (используй анализ чувствительности). До 200 слов.",
    ),
    "negotiate": (
        "Стратегия переговоров",
        "Подготовь стратегию переговоров по этим КП: с кем торговаться в первую очередь и почему, целевая цена "
        "и порог ухода (walk-away) для каждого ключевого поставщика, 2–3 аргумента на основе декомпозиции "
        "Should-Cost, что делать с КП ниже коридора и с аномально дорогими, как использовать отсрочку платежа "
        "и сроки поставки. Кратко, списками.",
    ),
    "email": (
        "Письмо поставщику",
        "Напиши деловое письмо поставщику «{supplier}» с просьбой пересмотреть цену. Вежливо, но твёрдо: "
        "сошлись на анализ структуры затрат (без раскрытия всех внутренних расчётов), назови целевую цену за "
        "единицу, предложи, что можем дать взамен (объём, сроки, условия оплаты), укажи срок ответа. "
        "Неизвестное (имена, компания, даты) оставь в [квадратных скобках]. Только текст письма с темой.",
    ),
}


class AIError(RuntimeError):
    """Понятная пользователю ошибка обращения к ИИ."""


# --------------------------------------------------------------------------------------
# Ключ и контекст
# --------------------------------------------------------------------------------------
def get_api_key(secrets: Any = None) -> str | None:
    """Ключ из st.secrets (если передан) или переменной окружения. Пустая строка = нет ключа."""
    key = None
    if secrets is not None:
        try:
            key = secrets.get("OPENROUTER_API_KEY")
        except Exception:  # noqa: BLE001 — нет secrets.toml
            key = None
    key = key or os.environ.get("OPENROUTER_API_KEY")
    return key.strip() if isinstance(key, str) and key.strip() else None


def _fmt(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def build_context(
    result: ShouldCostResult,
    analysis: pd.DataFrame | None = None,
    summary: dict | None = None,
    sens: pd.DataFrame | None = None,
    breakdown: pd.DataFrame | None = None,
) -> str:
    """Текстовое описание текущего расчёта для промпта (компактно, без лишних данных).

    `breakdown` — результат cost_breakdown.compare_to_should_cost (Cost Breakdown поставщиков).
    """
    r = result
    lines = [
        f"## Категория: {r.category_name}; единица: {r.unit}; объём Q = {r.quantity:g} {r.unit}",
        f"Should-Cost за {r.unit}: {_fmt(r.should_cost_unit)} ₸ без НДС ({_fmt(r.should_cost_unit_gross)} ₸ с НДС "
        f"{r.vat_rate:.0%}); на партию: {_fmt(r.should_cost_total)} ₸ без НДС.",
        f"Base Cost {_fmt(r.base_cost_unit)} ₸; скидка за объём {r.discount:.1%} (потолок "
        f"{r.inputs_used['max_discount']:.0%}); маржа поставщика {r.target_margin:.1%}.",
        "### Статьи затрат за единицу",
    ]
    base = r.base_cost_unit or 1
    lines += [f"- {li.name} [{li.bucket}]: {_fmt(li.value)} ₸ ({li.value / base:.1%} от Base Cost)" for li in r.line_items]
    if r.assumptions:
        lines.append("### Допущения (proxy, не подтверждены пользователем)")
        for a in r.assumptions:
            val = f"{a.value * 100:g}%" if a.unit == "доля" else f"{a.value:g} {a.unit}"
            lines.append(f"- {a.label} = {val}; влияние {a.impact}; источник для уточнения: {a.source}")
    else:
        lines.append("Все драйверы заданы пользователем (допущений нет).")
    if sens is not None and not sens.empty:
        lines.append("### Чувствительность (±10% драйвера → изменение Should-Cost)")
        lines += [f"- {row.label}: ±{row.swing_pct / 2:.1f}%" for row in sens.head(5).itertuples()]
    if analysis is not None and not analysis.empty:
        lines.append(f"### КП поставщиков (n = {len(analysis)}; цены за {r.unit} без НДС)")
        for row in analysis.head(MAX_CONTEXT_QUOTES).itertuples():
            z = "—" if pd.isna(row.z_score) else f"{row.z_score:+.2f}"
            lines.append(
                f"- #{row.rank} {row.supplier_name}: {_fmt(row.unit_price)} ₸ ({row.pct_diff:+.1f}% к Should-Cost "
                f"{_fmt(row.should_cost_unit)}), z={z}, статус {row.status}, кол-во {row.quantity:g}, срок "
                f"{row.delivery_days:g} дн., {row.incoterms}, отсрочка {row.payment_terms_days:g} дн., "
                f"эфф. цена {_fmt(row.effective_unit_price)} ₸"
            )
    if summary:
        lines.append(
            f"### Экономия на Q = {summary['reference_quantity']:g}: лучшее КП {summary['best_supplier']} "
            f"({_fmt(summary['best_unit_price'])} ₸); vs самое дорогое {_fmt(summary['savings_vs_max'])} ₸; "
            f"vs среднее {_fmt(summary['savings_vs_avg'])} ₸; потенциал до Should-Cost "
            f"{_fmt(summary['negotiation_potential'])} ₸."
        )
    if breakdown is not None and not breakdown.empty:
        ref = r.component_structure()
        lines.append(
            "### Эталонная структура Should-Cost (за единицу после скидки): "
            + "; ".join(f"{COMPONENT_LABELS[c]} {_fmt(ref[c])} ₸" for c in COMPONENTS)
            + f"; маржа {ref['margin_pct']:.1%}"
        )
        lines.append(f"### Cost Breakdown поставщиков (n = {len(breakdown)}; "
                     "≈ — значение заполнено автоматически по нормам категории, не от поставщика)")
        for row in breakdown.head(MAX_CONTEXT_QUOTES).to_dict("records"):
            imp = str(row.get("imputed_fields") or "")
            comps = ", ".join(
                f"{COMPONENT_LABELS[c]} {'≈' if c in imp else ''}{_fmt(row[c])} ₸ ({row[f'{c}_vs_sc_pct']:+.0f}%)"
                for c in COMPONENTS
            )
            lines.append(
                f"- {row['supplier_name']}: {comps}; маржа {'≈' if 'margin_pct' in imp else ''}{row['margin_pct']:.1%}; "
                f"цена по формуле {_fmt(row['calculated_unit_price'])} ₸; цена КП {_fmt(row['quoted_unit_price'])} ₸ "
                f"({row['dev_quoted_vs_sc_pct']:+.1f}% к Should-Cost); "
                + ("РАСХОЖДЕНИЕ формулы " + f"{row['mismatch_pct']:+.1f}%; " if row.get("formula_mismatch") else "")
                + f"статус {row['status']}"
            )
    return "\n".join(lines)


def build_messages(context: str, question: str, history: list[dict] | None = None) -> list[dict]:
    """System + данные расчёта + история чата + новый вопрос."""
    msgs = [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "Данные текущего расчёта:\n\n" + context},
            {"role": "assistant", "content": "Данные получил. Задайте вопрос."}]
    for m in (history or [])[-10:]:
        if m.get("role") in ("user", "assistant") and m.get("content"):
            msgs.append({"role": m["role"], "content": str(m["content"])})
    msgs.append({"role": "user", "content": question})
    return msgs


def action_prompt(action: str, supplier: str | None = None) -> str:
    if action not in ACTIONS:
        raise AIError(f"Неизвестное действие «{action}».")
    return ACTIONS[action][1].format(supplier=supplier or "[поставщик]")


# --------------------------------------------------------------------------------------
# Вызов OpenRouter
# --------------------------------------------------------------------------------------
def _error_from_response(resp: requests.Response) -> AIError:
    try:
        detail = resp.json().get("error", {}).get("message", "")
    except ValueError:
        detail = resp.text[:200]
    hints = {
        400: "Некорректный запрос к модели",
        401: "Ключ OpenRouter не принят — проверьте или перевыпустите его",
        402: "На балансе OpenRouter недостаточно средств — пополните его или выберите модель дешевле",
        403: "Доступ к модели запрещён для этого ключа",
        408: "Модель не ответила вовремя — попробуйте ещё раз",
        429: "Слишком много запросов — подождите минуту",
    }
    base = hints.get(resp.status_code, "Сервис ИИ временно недоступен" if resp.status_code >= 500 else "Ошибка ИИ")
    return AIError(f"{base} (HTTP {resp.status_code}){': ' + detail if detail else ''}.")


def _post(api_key: str, payload: dict, stream: bool, timeout: float) -> requests.Response:
    if not api_key:
        raise AIError("Не задан ключ OpenRouter.")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Title": "Should-Cost Analyzer",
    }
    try:
        resp = requests.post(OPENROUTER_URL, headers=headers, json={**payload, "stream": stream},
                             timeout=timeout, stream=stream)
    except requests.Timeout:
        raise AIError("Модель не ответила вовремя — попробуйте ещё раз.") from None
    except requests.RequestException as exc:
        raise AIError(f"Нет соединения с OpenRouter: {exc.__class__.__name__}.") from None
    if resp.status_code != 200:
        raise _error_from_response(resp)
    return resp


def chat(messages: list[dict], api_key: str, model: str = DEFAULT_MODEL, max_tokens: int = MAX_TOKENS,
         temperature: float = 0.3, timeout: float = 90) -> str:
    """Один ответ целиком."""
    resp = _post(api_key, {"model": model, "messages": messages, "max_tokens": max_tokens,
                           "temperature": temperature, "reasoning": reasoning_for(model)}, stream=False, timeout=timeout)
    try:
        choice = resp.json()["choices"][0]
        text = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise AIError("Модель вернула ответ в неожиданном формате.") from None
    if not text or not str(text).strip():
        if choice.get("finish_reason") == "length":
            raise AIError("Модель исчерпала лимит длины ответа — задайте вопрос уже.")
        raise AIError("Модель вернула пустой ответ — переформулируйте вопрос.")
    return str(text)


def iter_sse_text(lines: Iterator[bytes | str]) -> Iterator[str]:
    """Достаёт фрагменты текста из потока Server-Sent Events OpenAI-формата."""
    got_text, finish = False, None
    for raw in _with_end(lines):
        if raw is _END:
            break
        if not raw:
            continue
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        if not line.startswith("data:"):
            continue  # комментарии «: OPENROUTER PROCESSING» и пустые строки
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            obj = json.loads(data)
        except ValueError:
            continue
        if obj.get("error"):
            raise AIError(f"Ошибка модели: {obj['error'].get('message', 'неизвестно')}.")
        choices = obj.get("choices") or [{}]
        finish = choices[0].get("finish_reason") or finish
        delta = (choices[0].get("delta") or {}).get("content")
        if delta:
            got_text = True
            yield delta
    if not got_text:
        if finish == "length":
            raise AIError("Модель исчерпала лимит длины ответа — задайте вопрос уже.")
        raise AIError("Модель вернула пустой ответ — попробуйте ещё раз или переформулируйте вопрос.")


_END = object()


def _with_end(lines):
    yield from lines
    yield _END


def chat_stream(messages: list[dict], api_key: str, model: str = DEFAULT_MODEL, max_tokens: int = MAX_TOKENS,
                temperature: float = 0.3, timeout: float = 90) -> Iterator[str]:
    """Ответ по частям (для st.write_stream)."""
    resp = _post(api_key, {"model": model, "messages": messages, "max_tokens": max_tokens,
                           "temperature": temperature, "reasoning": reasoning_for(model)}, stream=True, timeout=timeout)
    with resp:
        yield from iter_sse_text(resp.iter_lines())
