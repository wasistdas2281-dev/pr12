# Практична робота №11 — спостережуваність і контроль ресурсів AI-компонента

Це завершений навчальний проєкт на базі FastAPI та коду з ПР10. У ньому є структурований JSONL-журнал, кореляція `X-Request-ID` із фоновою задачею, розрахунок вартості, точний кеш із TTL, постійний денний бюджет, аналізатор журналу та інтерфейс оператора.

## Запуск без API-ключа

1. Встановіть Python 3.11 або новіший.
2. У цій папці створіть середовище й установіть залежності:

   ```bash
   python -m venv .venv
   # Windows PowerShell: .venv\Scripts\Activate.ps1
   # macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Скопіюйте `.env.example` у `.env`. За замовчуванням `LLM_PROVIDER=mock`, тому ключ не потрібен.
4. Запустіть:

   ```bash
   uvicorn app.main:app --reload
   ```

5. Відкрийте `http://127.0.0.1:8000`.

Щоб перейти на справжній OpenAI-сумісний API, змініть `LLM_PROVIDER=openai`, заповніть `LLM_API_KEY` і вкажіть сумісну модель у `LLM_MODEL`. Не додавайте `.env` до репозиторію.

## Перевірка

```bash
python -m unittest discover -s tests -v
python -m compileall -q app eval
```

Перевірено 9 модульних тестів. Для порівняння кешу на повторюваній послідовності:

```bash
python eval/replay.py --orders 20 --seed 1 --out eval/replay-nocache.json --fresh
# У .env увімкніть CACHE_ENABLED=1 і перезапустіть API
python eval/replay.py --orders 20 --seed 1 --out eval/replay-cache.json
python eval/replay.py --compare eval/replay-nocache.json eval/replay-cache.json
```

Аналіз JSONL-журналу:

```bash
python eval/analyze.py --log logs/app.jsonl --out eval/analysis.json
```

Звіт локального тестового прогону з підставним провайдером збережений у `eval/replay-smoke.json`. Пояснення результатів і відповіді на контрольні запитання — у `eval/findings.md` та `eval/control_answers.md`.

## Що реалізовано

- `telemetry.py` — JSON Lines, безпечні поля й request context;
- `gateway.py` — кеш, резервування бюджету, retry/backoff, timeout, fallback та запис кожної спроби;
- `costs.py` — ціна токенів із провайдерського `usage` або прозора оцінка при його відсутності;
- `cache.py` — SHA-256 ключ запиту, prompt version, TTL і атомарний JSON store;
- `budget.py` — атомарний денний ліміт із резервуванням, м'яким попередженням та жорсткою відмовою;
- `jobs.py` і `main.py` — фонова задача, SSE, скасування, request id, єдиний формат помилки;
- `eval/analyze.py` — повільні/невдалі/повторні виклики, витрати, кеш-хіти.

`logs/` і `state/` створюються автоматично та не містять ключів, текстів звернень або повних фактів клієнтів.
