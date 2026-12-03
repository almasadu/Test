# Методология расчёта Should-Cost

Все суммы — в **KZT за единицу** категории, без НДС, если не указано иное.
Параметры и значения по умолчанию — в `data/category_params.json`.

## 1. Общая модель

$$\text{Base Cost}_{unit} = \underbrace{\text{Raw}}_{\text{сырьё / компоненты}} + \underbrace{\text{Conversion}}_{\text{переработка + накладные}} + \underbrace{\text{Logistics \& Duties}}_{\text{доставка + пошлины}}$$

$$\text{Volume Factor} = 1 - \text{Discount}(Q), \qquad 0 \le \text{Discount}(Q) \le \text{max\_discount}$$

$$\text{Should-Cost}_{unit} = \text{Base Cost}_{unit} \times \text{Volume Factor} \times (1 + m)$$

$$\text{Should-Cost}_{total} = \text{Should-Cost}_{unit} \times Q, \qquad \text{Gross} = \text{Net} \times (1 + \text{VAT})$$

Маржа начисляется на **дисконтированную** базу (cost-plus): поставщик сначала отдаёт
объёмную скидку из своей себестоимости, затем закладывает маржу.

### 1.1. Скидка за объём

**Ступенчатая (tiered)** — во всех трёх категориях MVP: берётся скидка наибольшей ступени с порогом ≤ Q.

| Оборудование для ТОиР, шт | 0 | 5 | 20 | 50 | 100 |
|---|---|---|---|---|---|
| Скидка | 0% | 2% | 5% | 8% | 10% |

| Резиновые рукава, м | 0 | 200 | 500 | 1000 | 3000 |
|---|---|---|---|---|---|
| Скидка | 0% | 2% | 4% | 7% | 10% |

| IT-оборудование, шт | 0 | 10 | 25 | 50 | 100 |
|---|---|---|---|---|---|
| Скидка | 0% | 3% | 6% | 9% | 12% |

**Логарифмическая (log)** поддерживается движком для категорий с затухающим эффектом масштаба:

$$\text{Discount}(Q) = \min\big(\text{max\_discount},\ \max(0,\ k \cdot \ln(Q / Q_0))\big)$$

В обоих случаях результат обрезается потолком `max_discount` (по умолчанию 15%), поэтому
при любом Q цена остаётся ≥ 85% от Base × (1+m) и никогда не уходит в 0 или минус.

## 2. Общие драйверы

| Параметр | Смысл | Default | Источник данных |
|---|---|---|---|
| `fx_rate` | Курс USD→KZT | 520 | Нацбанк РК |
| `duty_rate` | Ставка ввозной пошлины | 0% (ЕАЭС / ITA) | ЕТТ ЕАЭС по ТН ВЭД |
| `vat_rate` | НДС (справочно) | 16% | НК РК |
| `overhead_rate` | Накладные поставщика (SG&A) | 4–8% по категории | Бенчмарк отрасли |
| `target_margin` | Целевая маржа | 7–12% по категории | Бенчмарк EBIT |
| `max_discount` | Потолок объёмной скидки | 15% | Политика категории |

## 3. Категорные модели

Каждая статья относится к одной из трёх корзин каскада (Raw / Conversion / Logistics & Duties)
**и** к одному из четырёх компонентов Supplier Cost Breakdown (§6) — так эталон сравним
с разбивкой поставщика «один к одному».

### 3.1. Maintenance Equipment — оборудование для ТОиР (единица — шт)

Пример: насосный агрегат 15 кВт на раме с муфтой и КИП.

| Статья | Корзина | Компонент Breakdown | Формула |
|---|---|---|---|
| Компоненты (двигатель, насос, рама) | Raw | raw_material | `components_usd × fx_rate` |
| Сборка | Conversion | manufacturing | `assembly_hours × labor_rate_kzt` |
| Испытания и сертификация | Conversion | manufacturing | `testing_cost_kzt` |
| Гарантийный резерв | Conversion | overhead | `warranty_pct × (компоненты + сборка + испытания)` |
| Накладные | Conversion | overhead | `overhead_rate × (компоненты + сборка + испытания)` |
| Доставка | Logistics | logistics_packaging | `freight_usd_per_unit × fx_rate` |
| Упаковка (обрешётка, консервация) | Logistics | logistics_packaging | `packaging_kzt` |
| Пошлина | Duties | logistics_packaging | `duty_rate × (компоненты + доставка)` — база CIF, default 5% |

### 3.2. Industrial Rubber Hoses — промышленные резиновые рукава (единица — погонный метр сборки)

Пример: РВД 2SN DN25 (две стальные оплётки), сборки по 5 м с опрессованными фитингами.
Все ставки в KZT, курс не используется.

| Статья | Корзина | Компонент Breakdown | Формула |
|---|---|---|---|
| Резиновая смесь | Raw | raw_material | `compound_kg_per_m × rubber_price_kzt_per_kg × (1 + scrap_rate)` |
| Армирование (проволока) | Raw | raw_material | `wire_kg_per_m × wire_price_kzt_per_kg × (1 + scrap_rate)` |
| Фитинги | Raw | raw_material | `2 × fitting_price_kzt / assembly_length_m` |
| Экструзия, оплётка, вулканизация | Conversion | manufacturing | `processing_cost_per_m` |
| Опрессовка | Conversion | manufacturing | `crimping_cost_kzt / assembly_length_m` |
| Накладные | Conversion | overhead | `overhead_rate × (материалы + производство)` |
| Доставка | Logistics | logistics_packaging | `freight_kzt_per_kg × (compound_kg_per_m + wire_kg_per_m)` |
| Упаковка | Logistics | logistics_packaging | `packaging_kzt_per_m` |
| Пошлина | Duties | logistics_packaging | `duty_rate × (материалы + доставка)` (default 0 — ЕАЭС) |

Короткие сборки дороже за метр: два фитинга и опрессовка распределяются на меньшую длину —
это ключевой аргумент при обсуждении цены «за метр» с поставщиком.

### 3.3. IT Equipment — IT-оборудование (единица — шт)

| Статья | Корзина | Компонент Breakdown | Формула |
|---|---|---|---|
| Железо (net от прайса) | Raw | raw_material | `list_price_usd × (1 − partner_discount_pct) × fx_rate` |
| Конфигурация и сборка (CTO) | Conversion | manufacturing | `config_cost_usd × fx_rate` |
| Гарантия/сервис | Conversion | overhead | `Железо × warranty_pct` |
| Накладные дистрибьютора | Conversion | overhead | `overhead_rate × (Железо + CTO + гарантия)` |
| Доставка | Logistics | logistics_packaging | `freight_usd_per_unit × fx_rate` |
| Страховка | Logistics | logistics_packaging | `insurance_pct × Железо` |
| Пошлина | Duties | logistics_packaging | `duty_rate × (Железо + доставка + страховка)` — база CIF |

Партнёрская скидка от прайса (deal registration) — это **не** объёмная скидка: она отражает
разрыв между list price и реальной ценой канала. Объёмная скидка вендора идёт отдельно, по ступеням.

## 4. Анализ КП

Для каждой строки КП *i* с ценой $p_i$ и Should-Cost $s_i$ (пересчитанным под объём КП, BR-15):

$$\text{abs\_diff}_i = p_i - s_i, \qquad \text{pct\_diff}_i = \frac{p_i - s_i}{s_i} \times 100$$

$$z_i = \frac{p_i - \bar p}{\sigma_p}, \quad \sigma_p \text{ — выборочное СКО (ddof = 1)}$$

z-score считается при n ≥ 3 и σ > 0, иначе — пусто (защита от деления на ноль).
Ограничение: при n предложений максимально возможный |z| = (n−1)/√n, т.е. порог |z| > 2
достижим только при n ≥ 6. Поэтому z — **дополнительный** сигнал, основной — `pct_diff`.

**Статус** (проверяется сверху вниз, `pct_diff` округляется до 6 знаков):

| Условие | Статус |
|---|---|
| `pct_diff > 20` или `z > 2` | Overpriced / Anomaly |
| `pct_diff < −5` или `z < −2` | Below Corridor / Verify |
| `pct_diff > 8` | Review Required |
| иначе (−5 ≤ pct ≤ 8) | Fair / Competitive |

**Эффективная цена** с учётом отсрочки (r — годовая стоимость капитала, default 16%):

$$p^{eff}_i = \frac{p_i}{1 + r \cdot \text{payment\_terms\_days}_i / 365}$$

**Экономия** считается на запрошенный объём Q; $p_{best}$ — цена лучшего по эффективной цене КП среди статусов Fair/Review (BR-17):

* vs самое дорогое КП: $(p_{max} - p_{best}) \times Q$
* vs среднее КП: $(\bar p - p_{best}) \times Q$
* потенциал переговоров: $\max(0,\ p_{best} - s) \times Q$ — сколько ещё можно снять с лучшего КП до Should-Cost.

## 5. Чувствительность

Каждый числовой драйвер по очереди изменяется на ±10% при прочих равных; строится
tornado-диаграмма изменения Should-Cost за единицу. Показывает, какие данные важнее
всего уточнить перед переговорами.

## 6. Supplier Cost Breakdown: формула, валидация, автозаполнение

Реализация — `src/cost_breakdown.py`, правила BR-18…BR-24, тест-кейсы TC-44…TC-58.

### 6.1. Унифицированная структура (за единицу, KZT без НДС)

| Колонка | Обяз. | Смысл |
|---|---|---|
| `supplier_name` | да | Поставщик |
| `raw_material_cost` | да | Сырьё, материалы, покупные компоненты |
| `manufacturing_cost` | да | Производство / сборка / армирование / опрессовка / конфигурация |
| `logistics_packaging_cost` | да | Доставка, упаковка, страховка, пошлины |
| `overhead_cost` | да | Накладные: SG&A, гарантийный резерв, сервис |
| `margin_pct` | да | Маржа: доля (`0.12`) или проценты (`12`, `12%`) |
| `quoted_unit_price` | да | Цена КП за единицу |
| `quantity`, `comment` | нет | Объём цены; комментарий |

Колонка обязана **присутствовать** в файле; пустые **значения** допустимы — их заполняет §6.3.
Принимаются синонимы (`supplier`, `margin`, `unit_price`, `Raw Material` …), регистр и пробелы не важны.

$$\text{direct\_subtotal} = \text{raw\_material} + \text{manufacturing} + \text{logistics\_packaging} + \text{overhead}$$

$$\text{calculated\_unit\_price} = \text{direct\_subtotal} \times (1 + \text{margin\_pct})$$

$$\text{mismatch\_pct} = \frac{\text{quoted} - \text{calculated}}{\text{calculated}} \times 100, \qquad \text{formula\_mismatch} = |\text{mismatch\_pct}| > 2\%$$

Допуск 2% (`breakdown.tolerance_pct` в JSON, меняется в UI) покрывает округление цены КП.

### 6.2. Правила валидации (по порядку)

1. Нет обязательной колонки → файл не обрабатывается, сообщение со списком колонок и ссылкой на шаблон.
2. Полностью пустые строки (артефакт Excel) пропускаются и не считаются.
3. Числа: поддерживаются `1 234,50`, `1,234.50`, неразрывные пробелы. Текст (`по запросу`),
   отрицательные значения, `inf`, цена ≤ 0 → значение считается **пропуском** (warning в журнале) и заполняется по §6.3.
4. Маржа: `12%` → 0.12; число > 1 → проценты (/100); итог вне [0; 1) → пропуск. Значение `1` трактуется как 100% и отклоняется.
5. Нет ни одного компонента **и** цены КП → строка отклоняется (оценить нечего).
6. Σ компонентов = 0 → строка отклоняется.
7. Пустой `supplier_name` → техническое имя «Поставщик (строка N)»; дубли поставщиков → предупреждение.

### 6.3. Автозаполнение пропусков (коэффициенты категории)

Нормы $s_c$ — доли компонентов в `direct_subtotal` эталонной модели Should-Cost категории
при справочных драйверах (`breakdown_norms` в `data/category_params.json`, $\sum s_c = 1$),
маржа по умолчанию $m_0$ = целевая маржа категории:

| Категория | raw_material | manufacturing | logistics_packaging | overhead | margin |
|---|---|---|---|---|---|
| Maintenance Equipment | 77.8% | 5.2% | 7.9% | 9.1% | 12% |
| Industrial Rubber Hoses | 65.5% | 23.2% | 5.1% | 6.2% | 12% |
| IT Equipment | 86.4% | 0.9% | 2.0% | 10.7% | 7% |

Алгоритм для строки (K — известные компоненты, M — пропущенные, P — цена КП):

1. Маржа пропущена → $m = m_0$.
2. Есть хотя бы один известный компонент (метод **norms**, по умолчанию) — оценка base cost по известным:
   $$\hat c_j = s_j \cdot \frac{\sum_{k \in K} c_k}{\sum_{k \in K} s_k}, \quad j \in M$$
3. Компонентов нет, цена КП есть — цена раскладывается по нормам: $\hat c_j = s_j \cdot P / (1 + m)$.
4. Метод **reconcile** (опция UI «Добор до цены КП»): если есть P и известные компоненты,
   $\hat c_j = \big(P/(1+m) - \sum_K c_k\big) \cdot s_j / \sum_M s_m$; при отрицательном остатке — откат к п. 2.
5. Цена КП пропущена → принимается равной `calculated_unit_price` (флаг `quoted_unit_price`).

Каждая строка получает `imputed_fields` (список заполненных колонок) и `has_imputed_values`.
Метод norms сохраняет информативность проверки формулы: если поставщик раскрыл не всё и цена КП
не сходится с оценкой — это сигнал запросить недостающие данные.

### 6.4. Сравнение со Should-Cost

Эталон в той же структуре: компоненты Should-Cost после объёмной скидки
(скидка распределяется пропорционально), маржа = `target_margin`, так что
$\sum c^{SC} \times (1 + m^{SC}) = \text{Should-Cost}_{unit}$.

| Метрика | Формула |
|---|---|
| `dev_calculated_vs_sc_pct` | calculated / SC − 1 |
| `dev_quoted_vs_sc_pct` | quoted / SC − 1 → статус по правилам §4 (коридор, z-score) |
| `<component>_vs_sc_pct` | $c / c^{SC} − 1$ — тепловая карта «где переплата» |
| `margin_vs_sc_pp` | $m − m^{SC}$, п.п. |
| `savings_potential_unit` | max(0, quoted − SC) |

Опционально Should-Cost пересчитывается под `quantity` строки (как BR-15 для КП).

## 7. Ожидаемые источники данных (целевая архитектура)

| Данные | Источник | Частота |
|---|---|---|
| Курс валют | API Нацбанка РК | Ежедневно |
| Компоненты ТОиР | Прайсы производителей двигателей/насосов, спецификации | Ежеквартально |
| Резина, проволока, фитинги | Индексы цен на каучук, прайсы смесителей и метизных заводов | Ежемесячно |
| Cost Breakdown поставщиков | Запрос в RFQ по шаблону (`Скачать шаблон Cost Breakdown`) | По каждой закупке |
| Прайсы IT | Конфигураторы вендоров, прайс дистрибьютора | По запросу |
| Пошлины | ЕТТ ЕАЭС | При изменении |
| Объёмы, история цен | ERP (заказы на закупку) | Онлайн |
| Накладные / маржа | Финотчётность поставщиков, отраслевые бенчмарки | Ежегодно |
