# Лабораторна робота №9 — CI/CD and Continuous Testing

Варіант 07. SUT B «Доставка посилок».

У репозиторії є GitHub Actions workflow `.github/workflows/ci.yml`.
Після `git push` або відкриття PR послідовно виконуються:
`build → unit → integration → api`.

Для інтеграційних тестів GitHub Actions автоматично запускає PostgreSQL.
Для API-тестів використовується Testcontainers із PostgreSQL та Uvicorn.
Кожен етап тестування завантажує JUnit XML report в Artifacts.

## Локальний запуск з PyCharm

1. Відкрити цю папку як проєкт.
2. Створити Python 3.12 virtual environment.
3. Встановити залежності: `python -m pip install -e ".[lab6]"`.
4. Unit: `python -m pytest -v tests/test_unit.py` (12 тестових випадків).
5. API: `python -m pytest -v tests/test_lab6_api.py` (потрібен Docker Desktop).
6. Integration: створити локальну БД PostgreSQL, виконати `migrations/V1__create_tables.sql`, встановити змінні `DB_*` та запустити `python -m pytest -v tests/test_environment.py tests/test_integration.py -m "not intentional_fail"`.

У PyCharm тести можна запускати зеленою стрілкою біля файлу або тесту.

## Як показати GREEN та RED в GitHub Actions

1. Завантажити папку проєкту в порожній репозиторій та зробити push у `main`.
2. GitHub → вкладка Actions → Lab 9 - CI Tests → відкрити запуск.
3. Після успіху показати 4 jobs та звіти в Artifacts.
4. Для демонстрації RED тимчасово змінити у `tests/test_unit.py` перше очікуване значення `(1000, 100, 7000)` на `(1000, 100, 9999)` та зробити commit + push у гілку `demo-fail`.
5. В Actions цей запуск має стати FAILED; відкрити Unit tests → Run unit tests, показати `AssertionError` та JUnit XML у unit-report.
6. Повернути значення `7000` і ще раз зробити push, щоб показати успішний pipeline. У `main` залишити правильний тест.

**Увага:** тест ЛР4 `test_intentional_failure_for_defense` спеціально не входить до зеленого pipeline через маркер `intentional_fail`. Його можна показати окремо для захисту ЛР4.

## Терміни

- CI — автоматична перевірка коду після змін.
- Pipeline — увесь процес автоматичних перевірок.
- Job — окреме завдання (build, unit, integration, api).
- Trigger — подія, що запускає перевірку (push або pull request).
- Runner — віртуальна машина, на якій виконуються jobs.
- Artifact — збережений звіт або файл (JUnit XML).
