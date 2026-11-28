# Multi-Category Should-Cost & Quote Analyzer

Прототип инструмента закупщика: рассчитывает **справедливую цену закупки (Should-Cost)** снизу вверх
из драйверов затрат и сравнивает с ней **коммерческие предложения (КП)** поставщиков.

Категории MVP: **Металлопрокат** · **Авто/ЖД логистика** · **IT-оборудование**.

## Веб-версия без установки

`frontend/index.html` — та же логика расчёта, перенесённая на JavaScript, в одном файле.
Откройте его двойным кликом в браузере или включите GitHub Pages
(Settings → Pages → Branch `main`, папка `/ (root)`) и откройте `…/frontend/`.
После правки `data/category_params.json` или шаблона пересоберите: `python frontend/build.py`.

## Быстрый старт (Streamlit)

```bash
pip install -r requirements.txt
streamlit run app.py
pytest
```

## ИИ-помощник

Вкладка «ИИ-помощник» объясняет расчёт, готовит стратегию переговоров и письмо поставщику
по данным текущего расчёта и КП (модели Claude через [OpenRouter](https://openrouter.ai)).

* **Streamlit:** скопируйте `.streamlit/secrets.toml.example` в `.streamlit/secrets.toml` и впишите
  `OPENROUTER_API_KEY` (на Streamlit Cloud — *Settings → Secrets*). Файл с ключом в `.gitignore`.
* **Веб-версия:** на claude.ai работает через аккаунт Claude без ключа; в `index.html` / GitHub Pages
  пользователь вставляет свой ключ OpenRouter в поле на вкладке — ключ уходит только в OpenRouter.

> Никогда не коммитьте API-ключ в репозиторий.

## Что умеет

| Блок | Возможности |
|---|---|
| Should-Cost | Raw + Conversion + Logistics & Duties → скидка за объём (с потолком 15%) → маржа → net / gross (НДС) |
| Допущения | Пустое поле → справочное значение (proxy) + флаг и уровень влияния в UI |
| Анализ КП | CSV/XLSX или демо; `pct_diff`, `z_score`, статусы Fair / Review / Overpriced / Below; эффективная цена с учётом отсрочки; ранжирование и экономия |
| Валидация | Q ≤ 0, отрицательные значения, NaN, нечисловые ячейки, «1 234,50», один поставщик, σ = 0, экстремальный объём — без падений |
| Графики | Waterfall, КП vs Should-Cost с коридором, boxplot + stripplot, tornado чувствительности, кривая скидки; экспорт PNG/SVG |
| Методология | Отдельная вкладка: формулы, источники данных, допущения, edge cases |

## Структура

```
app.py                      Streamlit UI (только ввод/вывод)
frontend/                   Веб-версия без сервера: page.template.html → build.py → index.html
src/pricing_engine.py       Формулы Should-Cost, валидация, proxy, чувствительность
src/quote_analyzer.py       Загрузка и очистка КП, отклонения, z-score, статусы, экономия
src/data_generator.py       Синтетические КП (фиксированный seed); `python -m src.data_generator`
src/charts.py               matplotlib / seaborn
src/ai_assistant.py         ИИ-помощник: контекст расчёта, промпты, OpenRouter (с потоковой выдачей)
data/category_params.json   Драйверы, defaults, источники — добавление категории без правки UI
data/sample_quotes*.csv     Примеры КП (в т.ч. `sample_quotes_dirty.csv` с ошибками)
tests/                      pytest: ядро, анализ КП, графики, ИИ-помощник (99 тестов)
docs/                       BRD, методология, реестр допущений, тест-кейсы, питч
```

## Документация

* [docs/BRD.md](docs/BRD.md) — цели, бизнес-правила BR-xx, требования FR-xx, открытые вопросы
* [docs/methodology.md](docs/methodology.md) — формулы по категориям, источники данных
* [docs/assumptions_log.md](docs/assumptions_log.md) — реестр допущений A-xx и прокси P-xx
* [docs/test_cases.md](docs/test_cases.md) — тест-кейсы TC-xx ↔ имена pytest-тестов
* [docs/pitch.md](docs/pitch.md) — питч проекта на 3–5 минут

> Значения по умолчанию — демонстрационные ориентиры, а не рыночные котировки.
