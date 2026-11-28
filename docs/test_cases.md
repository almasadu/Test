# Тест-кейсы и граничные случаи

Автотесты: `pytest` (папка `tests/`). Колонка «Тест» — имя функции.

## 1. Расчётное ядро (`tests/test_pricing_engine.py`)

| ID | Сценарий | Вход | Ожидаемый результат | Тест |
|---|---|---|---|---|
| TC-01 | Ручной пересчёт металлопроката | Все defaults, Q = 120 т | Совпадение с расчётом «на бумаге» до 0.01 KZT | `test_metal_baseline_hand_calculation` |
| TC-02 | Логистика: объём лимитирует | 10 т, 150 м³, ТС 20 т / 82 м³ | 2 ТС на отправку | `test_logistics_truck_count_volume_bound` |
| TC-03 | IT: пошлина от CIF | duty 5% | Пошлина = 5% × (железо + доставка + страховка) | `test_it_duty_on_cif_value` |
| TC-04 | **Нулевой/отрицательный объём** | Q = 0, Q = −5 | `ValidationError`, расчёт заблокирован | `test_zero_or_negative_quantity_blocked` |
| TC-05 | **Отрицательные цена / пошлина / маржа** | −1 | `ValidationError` с названием поля | `test_negative_values_rejected` |
| TC-06 | Пропуск необязательного драйвера | `distance_km = None / NaN` | Подставлен default, флаг Proxy | `test_missing_optional_uses_proxy_and_flags` |
| TC-07 | Нечисловой ввод | `"abc"` | `ValidationError` | `test_non_numeric_input_rejected` |
| TC-08 | **Экстремальный объём** | Q = 10⁹ | Скидка = `max_discount` (15%), цена > 0 | `test_discount_capped_at_max_for_huge_volume` |
| TC-09 | Монотонность скидки | Q = 1…10⁶ | Скидка не убывает с ростом Q | `test_discount_monotonic` |
| TC-10 | Потолок скидки выше лимита | `max_discount = 0.9` | `ValidationError` | `test_max_discount_above_limit_rejected` |
| TC-11 | Неизвестная категория | `"food"` | `ValidationError` | `test_unknown_category_raises` |
| TC-12 | Согласованность итогов | Любая категория | total = unit × Q; сумма шагов waterfall = unit | `test_total_and_waterfall_consistency` |
| TC-13 | Нулевая маржа и скидка | m = 0, Q мал | Should-Cost = Base Cost | `test_zero_margin_equals_base` |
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

## 4. Ручная приёмка UI

| ID | Шаг | Ожидание |
|---|---|---|
| UI-01 | Q = 0 в поле объёма | Красное сообщение, результаты не показаны |
| UI-02 | Очистить поле «Расстояние» | Блок «Использованы допущения» с этим полем |
| UI-03 | Загрузить `data/sample_quotes_dirty.csv` | Предупреждение о пропущенных строках, отчёт по остальным |
| UI-04 | Переключить 3 категории + «Демо-КП» | Таблица и 3 графика для каждой |
| UI-05 | Вкладка «Методология» | Формулы, источники, допущения, edge cases |
