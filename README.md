# Multi-Category Should-Cost & Quote Analyzer

Прототип инструмента закупщика: рассчитывает **справедливую цену закупки (Should-Cost)** снизу вверх
из драйверов затрат и сравнивает с ней **коммерческие предложения (КП)** поставщиков.

Категории MVP: **Maintenance Equipment** (оборудование для ТОиР) · **Industrial Rubber Hoses**
(промышленные резиновые рукава) · **IT Equipment**.

**v2.0 — Supplier Cost Breakdown:** загрузка разбивки себестоимости от поставщиков, валидация,
автозаполнение пропусков коэффициентами категории и сравнение структуры цены с эталоном Should-Cost.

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

## Supplier Cost Breakdown

Вкладка **🧾 Cost Breakdown** (Streamlit):

1. **Скачать шаблон Cost Breakdown** (CSV или XLSX) и отправить поставщикам вместе с RFQ.
2. Загрузить заполненные файлы — или нажать **Загрузить демо-файл с пропусками**.
3. Посмотреть **Отчёт валидации и автозаполнения**: сколько строк проверено, принято и отклонено,
   сколько полей заполнено автоматически (по колонкам), у кого цена КП не сходится с формулой.
4. Таблица после очистки: автозаполненные ячейки подсвечены жёлтым; выгрузка CSV.
5. Сравнение со Should-Cost: метрики, статусы и 3 графика — структура цены по поставщикам vs эталон,
   отклонение цен от бенчмарка, тепловая карта «где переплата» по компонентам.

| Колонка | Смысл (за единицу, KZT без НДС) |
|---|---|
| `supplier_name` | Поставщик |
| `raw_material_cost` | Сырьё / материалы / покупные компоненты |
| `manufacturing_cost` | Производство, сборка, армирование, опрессовка, конфигурация |
| `logistics_packaging_cost` | Доставка, упаковка, страховка, пошлины |
| `overhead_cost` | Накладные (SG&A, гарантия, сервис) |
| `margin_pct` | Маржа: `0.12`, `12` или `12%` |
| `quoted_unit_price` | Цена КП |

```
direct_subtotal       = raw_material + manufacturing + logistics_packaging + overhead
calculated_unit_price = direct_subtotal × (1 + margin_pct)        # расхождение с ценой КП > 2% → флаг
```

Пропуски и невалидные значения заполняются по нормам структуры категории (доли `direct_subtotal`
из эталонной модели, `breakdown_norms` в `data/category_params.json`); каждая строка получает
`imputed_fields` и `has_imputed_values`. Подробно — [methodology §6](docs/methodology.md).
Пример файла с пропусками: `data/sample_breakdown_<категория>.csv`.

Веб-версия (`frontend/`) считает Should-Cost и КП по новым категориям; Cost Breakdown пока
есть только в Streamlit.

## ИИ-помощник

Вкладка «ИИ-помощник» объясняет расчёт, готовит стратегию переговоров и письмо поставщику
по данным текущего расчёта, Cost Breakdown и КП (модели Claude через [OpenRouter](https://openrouter.ai)).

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
| Cost Breakdown | Шаблон CSV/XLSX, демо с пропусками, проверка колонок и чисел, автозаполнение по нормам категории, флаг расхождения формулы, отчёт валидации, 3 графика |
| Методология | Отдельная вкладка: формулы (включая Cost Breakdown и коэффициенты автозаполнения), источники данных, допущения, edge cases |

## Структура

```
app.py                      Streamlit UI (только ввод/вывод)
frontend/                   Веб-версия без сервера: page.template.html → build.py → index.html
src/pricing_engine.py       Формулы Should-Cost, валидация, proxy, чувствительность
src/quote_analyzer.py       Загрузка и очистка КП, отклонения, z-score, статусы, экономия
src/cost_breakdown.py       Supplier Cost Breakdown: валидация, автозаполнение, сравнение со Should-Cost, шаблон
src/data_generator.py       Синтетические КП и Cost Breakdown (фиксированный seed); `python -m src.data_generator`
src/charts.py               matplotlib / seaborn
src/ai_assistant.py         ИИ-помощник: контекст расчёта, промпты, OpenRouter (с потоковой выдачей)
data/category_params.json   Драйверы, defaults, источники — добавление категории без правки UI
data/sample_quotes*.csv     Примеры КП (в т.ч. `sample_quotes_dirty.csv` с ошибками)
data/sample_breakdown_*.csv Примеры Cost Breakdown с пропусками, по категориям
tests/                      pytest: ядро, анализ КП, Cost Breakdown, графики, ИИ-помощник (149 тестов)
docs/                       BRD, методология, реестр допущений, тест-кейсы, питч
```

## Документация

* [docs/BRD.md](docs/BRD.md) — цели, бизнес-правила BR-xx, требования FR-xx, открытые вопросы
* [docs/methodology.md](docs/methodology.md) — формулы по категориям, источники данных
* [docs/assumptions_log.md](docs/assumptions_log.md) — реестр допущений A-xx, прокси P-xx и коэффициентов автозаполнения N-xx
* [docs/test_cases.md](docs/test_cases.md) — тест-кейсы TC-xx ↔ имена pytest-тестов
* [docs/pitch.md](docs/pitch.md) — питч проекта на 3–5 минут

> Значения по умолчанию — демонстрационные ориентиры, а не рыночные котировки.
