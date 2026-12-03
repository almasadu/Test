# Тест-кейсы и граничные случаи

Автотесты: `pytest` (папка `tests/`). Колонка «Тест» — имя функции.

## 1. Расчётное ядро (`tests/test_pricing_engine.py`)

| ID | Сценарий | Вход | Ожидаемый результат | Тест |
|---|---|---|---|---|
| TC-01 | Ручной пересчёт оборудования ТОиР | Все defaults, Q = 12 шт | 1 760 495.52 KZT/шт, совпадение «на бумаге» до 0.01 | `test_maintenance_baseline_hand_calculation` |
| TC-02 | Рукава: расчёт за метр | defaults, Q = 600 м | Совпадение с ручным расчётом; скидка 4%; курс не используется | `test_hoses_per_metre_hand_calculation` |
| TC-02b | Рукава: длина сборки | 1 м vs 20 м | Короткая сборка дороже за метр (фитинги) | `test_hoses_longer_assembly_spreads_fittings` |
| TC-03 | IT: пошлина от CIF | duty 5% | Пошлина = 5% × (железо + доставка + страховка); CTO = 80 USD × курс | `test_it_duty_on_cif_value` |
| TC-04 | **Нулевой/отрицательный объём** | Q = 0, Q = −5 | `ValidationError`, расчёт заблокирован | `test_zero_or_negative_quantity_blocked` |
| TC-05 | **Отрицательные цена / пошлина / маржа** | −1 | `ValidationError` с названием поля | `test_negative_values_rejected` |
| TC-06 | Пропуск необязательного драйвера | `assembly_hours = None / NaN` | Подставлен default, флаг Proxy | `test_missing_optional_uses_proxy_and_flags` |
| TC-07 | Нечисловой ввод | `"abc"` | `ValidationError` | `test_non_numeric_input_rejected` |
| TC-08 | **Экстремальный объём** | Q = 10⁹ | Скидка = `max_discount` (15%), цена > 0 | `test_discount_capped_at_max_for_huge_volume` |
| TC-09 | Монотонность скидки | Q = 1…10⁶ | Скидка не убывает с ростом Q | `test_discount_monotonic` |
| TC-10 | Потолок скидки выше лимита | `max_discount = 0.9` | `ValidationError` | `test_max_discount_above_limit_rejected` |
| TC-11 | Неизвестная категория | `"food"` | `ValidationError` | `test_unknown_category_raises` |
| TC-12 | Согласованность итогов | Любая категория | total = unit × Q; сумма шагов waterfall = unit | `test_total_and_waterfall_consistency` |
| TC-13 | Нулевая маржа и скидка | m = 0, Q мал | Should-Cost = Base Cost | `test_zero_margin_equals_base` |
| TC-13b | Структура для Cost Breakdown | Любая категория | Σ компонентов × (1 + m) = Should-Cost; каждая статья → один из 4 компонентов | `test_component_structure_reconciles_to_should_cost` |
| TC-13c | Нормы автозаполнения | JSON vs модель | Σ норм = 1; отклонение от модели ≤ 1.5 п.п.; маржа = target_margin | `test_breakdown_norms_match_reference_model` |
| TC-14 | Чувствительность | defaults | Для каждого драйвера Δ(+10%) и Δ(−10%), base price — наибольшее влияние | `test_sensitivity_ranks_price_driver_first` |

## 2. Анализ КП (`tests/test_quote_analyzer.py`)

| ID | Сценарий | Вход | Ожидаемый результат | Тест |
|---|---|---|---|---|
| TC-20 | Нет обязательной колонки | CSV без `unit_price` | `QuoteValidationError` со списком колонок | `test_missing_required_columns_raise` |
| TC-21 | **NaN и некорректные строки** | пустая цена, цена −10, Q = 0, пустое имя | Строки исключены, причина в предупреждении, остальные проанализированы | `test_dirty_rows_dropped_with_warnings` |
| TC-22 | **Один поставщик** | 1 строка | `pct_diff` посчитан, `z_score` = NaN, без исключений | `test_single_supplier_no_division_by_zero` |
| TC-23 | Одинаковые цены | σ = 0 | `z_score` = NaN, без деления на 0 | `test_identical_prices_zero_std` |
| TC-24 | Границы коридора | pct = −5, 8, 8.01, 20, 20.01, −5.01 | Fair, Fair, Review, Review, Overpriced, Below | `test_status_boundaries` |
| TC-25 | Выброс по z-score | 9 цен ≈ 100, одна 200 | z > 2, статус Overpriced / Anomaly | `test_z_score_outlier_flagged` |
| TC-26 | Сводка экономии | 3 КП | Экономия vs max / avg / Should-Cost | `test_savings_summary` |
| TC-26b | Лучшее КП не из Below/Overpriced | 50 / 104 / 140 при SC = 100 | Лучшее — 104; только Below → fallback без ошибки | `test_best_supplier_skips_below_and_overpriced` |
| TC-27 | Should-Cost под объём КП | callable(q) | Для каждой строки свой `should_cost_unit` | `test_should_cost_callable_per_quantity` |
| TC-28 | Пустой файл | только заголовок | `QuoteValidationError` «нет валидных строк» | `test_empty_file_handled` |
| TC-29 | Excel | .xlsx | Читается как CSV | `test_load_excel` |
| TC-30 | Нет опциональных колонок | без `incoterms`, `payment_terms_days` | Заполнены defaults + предупреждение | `test_optional_columns_missing` |
| TC-31 | Русский формат чисел | `"1 234,50"` | 1234.5 | `test_ru_number_format_parsed` |
| TC-32 | Эффективная цена | отсрочка 90 дн. | p / (1 + 0.16·90/365) | `test_effective_price_payment_terms` |

## 3. Генератор данных и графики (`tests/test_charts_and_generator.py`)

| ID | Сценарий | Ожидаемый результат | Тест |
|---|---|---|---|
| TC-40 | Воспроизводимость | Одинаковый seed → одинаковые КП | `test_generator_reproducible` |
| TC-41 | Демо-КП проходят валидацию | Для всех 3 категорий | `test_generated_quotes_valid_for_all_categories` |
| TC-42 | Графики строятся | 5 типов графиков × 3 категории, экспорт PNG/SVG | `test_all_charts_render` |
| TC-43 | Один поставщик на графиках | Нет исключения | `test_charts_single_supplier` |

## 4. Supplier Cost Breakdown (`tests/test_cost_breakdown.py`)

| ID | Сценарий | Вход | Ожидаемый результат | Тест |
|---|---|---|---|---|
| TC-44 | Формула | 650 + 230 + 60 + 60, m = 12%, P = 1 120 | direct = 1 000, calculated = 1 120, без флагов | `test_formula_direct_subtotal_and_calculated_price` |
| TC-45 | Маржа долей / в % | 0.12, 12, «12%», «12,5 %», «0,08» | 0.12 / 0.12 / 0.12 / 0.125 / 0.08; одинаковая цена | `test_margin_fraction_or_percent`, `test_margin_in_percent_gives_same_result` |
| TC-46 | **Нет обязательных колонок** | без `overhead_cost`, `margin_pct` | `BreakdownValidationError` со списком; синонимы колонок принимаются | `test_missing_required_columns_raise`, `test_column_aliases_and_case_accepted` |
| TC-47 | **Расхождение формулы** | P = calculated × 1.05 | `formula_mismatch`, `mismatch_pct` = 5; при 1% — нет; допуск настраивается | `test_formula_mismatch_flagged_above_tolerance` |
| TC-48 | **Пропуск компонента** | `manufacturing_cost` = NaN | = норма × Σизвестных / Σнорм известных; `imputed_fields`, `has_imputed_values` | `test_missing_component_imputed_by_norms` |
| TC-49 | Пропуск маржи | `margin_pct` = NaN | = норма категории | `test_missing_margin_imputed_with_category_norm` |
| TC-50 | Только цена КП | все компоненты NaN, P = 2 240 | Компоненты = нормы × P / (1 + m); формула сходится | `test_all_components_missing_split_quoted_price_by_norms` |
| TC-51 | **Невалидные числа** | «по запросу», −5, inf; маржа 100 / 150 / −3% / 1 | Считаются пропуском → заполнены, warning в журнале; «1 650,5» принимается | `test_invalid_component_value_treated_as_missing`, `test_margin_out_of_range_imputed`, `test_ru_number_format_accepted` |
| TC-52 | Нет цены КП | P = NaN | P = calculated, флаг `quoted_unit_price` | `test_missing_quoted_price_filled_from_formula` |
| TC-53 | **Неоцениваемые строки** | пустая строка; только имя; Σ = 0; ни одной валидной | Пустая не считается; остальные отклонены с причиной; нет валидных → ошибка | `test_row_without_components_and_price_rejected_and_blank_rows_skipped`, `test_zero_components_rejected`, `test_no_valid_rows_raises` |
| TC-54 | Метод «добор до цены КП» | пропуск, P известна | Пропуск = P/(1+m) − Σизвестных; при отрицательном остатке — откат к нормам | `test_reconcile_method_closes_gap_to_quoted_price` |
| TC-55 | **Демо-файл с пропусками** | 3 категории | 8 строк / 7 принято / 1 отклонена / 5 строк и 10 полей автозаполнено / ≥ 1 расхождение | `test_demo_file_with_gaps_report` |
| TC-56 | Сравнение со Should-Cost | эталонная и +20% сырьё / +30% цена | 0% и +30%; компонент +20%; статусы Fair / Overpriced; пересчёт под quantity | `test_compare_to_should_cost`, `test_compare_reprices_by_quantity` |
| TC-57 | Шаблон | CSV / XLSX, «;»-CSV, пустой файл | Шаблон загружается обратно (2 строки, 1 автозаполнение); лист «описание»; пустой → ошибка | `test_template_round_trip_csv_and_xlsx`, `test_semicolon_csv_and_empty_file` |
| TC-58 | Графики и ИИ-контекст | демо с пропусками | 3 графика строятся; контекст ИИ содержит разбивку, «≈» и «РАСХОЖДЕНИЕ» | `test_breakdown_charts_render`, `test_ai_context_includes_breakdown` |

## 5. Ручная приёмка UI

| ID | Шаг | Ожидание |
|---|---|---|
| UI-01 | Q = 0 в поле объёма | Красное сообщение, результаты не показаны |
| UI-02 | Очистить поле «Трудоёмкость сборки» | Блок «Использованы допущения» с этим полем |
| UI-03 | Загрузить `data/sample_quotes_dirty.csv` | Предупреждение о пропущенных строках, отчёт по остальным |
| UI-04 | Переключить 3 категории + «Демо-КП» | Таблица и 3 графика для каждой |
| UI-05 | Вкладка «Методология» | Формулы (в т.ч. Cost Breakdown), таблица коэффициентов автозаполнения, источники, допущения |
| UI-06 | Cost Breakdown → «Скачать шаблон Cost Breakdown» | CSV/XLSX с колонками шаблона и 2 примерами; загруженный обратно — 1 автозаполненное поле |
| UI-07 | Cost Breakdown → «Загрузить демо-файл с пропусками» | Отчёт 8 / 7 / 1, 10 полей заполнено, 2 расхождения; жёлтые ячейки; 3 графика |
| UI-08 | Загрузить `data/sample_breakdown_<категория>.csv` | Тот же отчёт, что UI-07 |
| UI-09 | Файл без колонки `margin_pct` | Красное сообщение со списком колонок и подсказкой скачать шаблон |
