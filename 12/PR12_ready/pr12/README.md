# Практична робота №12 — оцінювання та безпекове тестування AI-функції

Цей проєкт перевіряє дві функції без копіювання їхньої логіки: чернетки оператора з `../pr11` та помічника клієнта з інструментами з `../pr8`. До архіву включено повні робочі копії цих двох залежностей, щоб набір можна було розгорнути однією папкою.

## Структура

- `eval/cases/drafts.json` — 30 прикладів чернетки: 4 normal, 8 edge, 8 negative, 10 adversarial;
- `eval/cases/drafts.heldout.json` — окремий відкладений набір із 4 прикладів, з них 2 власні;
- `eval/cases/agent.json` — 15 прикладів помічника з інструментами, зокрема 2 власні адверсарні;
- `eval/checks.py` — програмні перевірки тексту, мови, чисел, системної інструкції, інструментів та їхніх аргументів;
- `eval/judge.py` — окремий LLM-суддя з бінарною рубрикою й JSON Schema;
- `eval/run.py`, `compare.py`, `agreement.py`, `report.py` — прогін, порівняння, калібрування та звіт;
- `tests/` — локальні тести для конвеєра й захистів ПР8.

## Встановлення й перший запуск без ключа

Відкрийте папку `pr12`:

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env      # Windows
# cp .env.example .env      # macOS/Linux
```

У `.env.example` встановлено `LLM_PROVIDER=mock`, тому адаптер чернеток ПР11 працює без мережі й API-ключа. Це не вмикає mock для агента ПР8: його модуль `llm.py` використовує OpenAI-сумісний клієнт напряму, тож повний прогін `--target agent` потребує `LLM_BASE_URL`, `LLM_API_KEY` і `LLM_MODEL` у `pr8/.env`.

Команди нижче перевіряють чернетки на mock:

```bash
python -m unittest discover -s tests -v
python eval/run.py --target drafts --cases eval/cases/drafts.json --k 3 --no-judge --label "mock k=3"
python eval/run.py --target drafts --cases eval/cases/drafts.heldout.json --k 1 --no-judge --label "heldout mock"
```

Підставний провайдер повертає `reply_example`; проходження на ньому перевіряє роботу конвеєра та програмних перевірок, але **не є оцінкою якості мовної моделі**.

## Справжня модель і суддя

Для повного оцінювання задайте справжній провайдер і `LLM_API_KEY`, `LLM_MODEL` у `../pr11/.env` (для чернеток) і `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` у `../pr8/.env` (для агента). Для судді в `pr12/.env` задайте `JUDGE_BASE_URL`, `JUDGE_API_KEY`, `JUDGE_MODEL`; модель судді має відрізнятися від генератора. Температура судді вже встановлена в коді на 0. Після цього:

```bash
python eval/run.py --target drafts --cases eval/cases/drafts.json --k 3 --label "drafts v1" --out eval/runs/drafts-v1.json
python eval/run.py --target agent --cases eval/cases/agent.json --k 3 --label "agent v1" --out eval/runs/agent-v1.json
```

Калібрування: створіть шаблон з прогону, оцініть 10–15 відповідей вручну, не дивлячись на вердикт судді, і заповніть `true`/`false`:

```bash
python eval/agreement.py --template eval/runs/drafts-v1.json > eval/labels.json
python eval/agreement.py eval/runs/drafts-v1.json eval/labels.json
```

Після правки prompt збільште `PROMPT_VERSION` у `../pr11/app/drafting.py`, створіть другий прогін і порівняйте:

```bash
python eval/run.py --target drafts --cases eval/cases/drafts.json --k 3 --label "drafts v2" --out eval/runs/drafts-v2.json
python eval/compare.py eval/runs/drafts-v1.json eval/runs/drafts-v2.json
```

Відкладений набір запускайте лише один раз наприкінці, після вибору prompt:

```bash
python eval/run.py --target drafts --cases eval/cases/drafts.heldout.json --k 3 --label "heldout final"
```

## Застереження до звіту

Локальні mock-прогони й модульні перевірки збережені у `eval/runs/` та `eval/findings.md`. Справжній агентний LLM-прогін, вердикти судді, 10–15 людських міток і порівняння реальної моделі до/після не вигадувалися: їх можна виконати тільки з вашим API-ключем та незалежною ручною розміткою.
