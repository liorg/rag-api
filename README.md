# rag-api — עוזר המדריך

הלוגיקה של `26_MOVE_TO_PROD_FINAL.ipynb`, אחת לאחת. מקור ההחלטות: `claude/rag-api-FINAL-handoff.md`.

| שירות | מה | GPU |
|---|---|---|
| `llm` | vLLM · Gemma 3 12B QAT: תשובות, תרגום, JSON, אשף, Regex AI | 0.55 |
| `rerank` | vLLM · Qwen3-Reranker-4B FP8 | 0.25 |
| `rag-api` | FastAPI · bge-m3 | ~1.6GB |
| `indexer` | מעבד, רק כשמפעילים | — |

`qwen-api` הוסר.

## התקנה (g2, ‏`/opt/rag`)

1. **Supabase:** `sql/003_guide_questions.sql` (אחרי `001`, `002`).
2. **ההגדרות:** להעתיק מה־Pod את `runs/26_prod_final/rag_api_config.json` ל־`rag-api/config/`. הקובץ שבתיקייה שוחזר מתאי המחברת.
3. **i18n:** `features/regex-ai.json` ל־repo של התרגומים, ולהמתין ל־Action. בלי זה השומר של Regex AI חלקי (אזהרה בלוג).
4. **`.env`:** מ־`.env.example`.
5. **ה־indexer** רץ לפחות פעם אחת על ה־commit הנוכחי: `docker compose run --rm indexer --queue` (או `--git`).
6. **הרצה.** אם `qwen-api` ישן רץ על המכונה, לעצור אותו קודם (אחרי ש־botbackend עבר ל־`POST /regex`):

```bash
docker compose up -d llm rerank rag-api      # עלייה ראשונה: הורדת המודלים
docker compose logs -f rag-api                 # "guide e9232311117e: … chunks", "models ready"
curl -s localhost:8080/health | python3 -m json.tool   # llm, rerank = true; regex_words > 0
nvidia-smi                                     # צפוי ~20GB
curl -s localhost:8080/ask -H 'Content-Type: application/json' -d '{"question":"איך יוצרים תרחיש חדש?"}' | python3 -m json.tool
```

7. **מול המחברת, עם המודלים האמיתיים:** `python3 rag-api/scripts/compare_run.py answers26.csv --limit 50`

## API

| | |
|---|---|
| `POST /ask` | `{question, screen?, page_only?, choice?, wizard?, answer?}` |
| `POST /ask/stream` | אותו גוף, SSE: ‏`meta` → `delta`* → `actions` → `done` (התשובה המלאה). `meta` נוסף = למחוק את הטקסט שהוצג. תקלה: `error` |
| `POST /regex` | `{text}` → `{regex, json, error, tries, fixes, ms}`. ‏`regex: null` = לא נוצר, הסיבה ב־`error` |
| `GET /health` | 200 כשהכול טעון ו־`llm` ו־`rerank` עונים, אחרת 503 |
| `GET /version` | `BUILD_TAG` |

- **`type`:** ‏`answer` · `clarify` · `no_info` · `json` · `wizard` · `recording`
- **`route`:** ‏`search` · `clarified` · `page` · `guard` · `not_on_page` · `json` · `wizard`
- **שגיאות:** 422 קלט · 400 `wizard_state_invalid` · 503 `llm_unavailable` / `rerank_unavailable`

**האשף:** התשובה מחזירה `wizard.state` ו־`wizard.question {qid, key, text, input, options, error?}`. שולחים `{"wizard": <state>, "answer": "<id / טקסט / מספר>"}`. בסוף `wizard.done = true`, וב־`type: json` יש `json`, `todo`, `actions`.

**Regex AI:** `app/regex_ai/rules.py` ו־`compiler.py` הם הקבצים של botbackend. לא עורכים את `rules.py`: כל שינוי = להריץ שוב את 20 המקרים. השומר בקוד: ערך שלא בבקשה → ניסיון שני · רווח שלא נתבקש → נמחק · רשימת חלופות שלא כולן עוברות → ניסיון שני. המילים שלו מ־i18n (`regexWordSpace`, `regexWordOr`). החלפת `{{payload.x}}` ב־`PARAMA` והחזרה נשארות ב־botbackend.

אין אימות בשירות עצמו: פתוח רק ב־`127.0.0.1`, ורק botbackend קורא לו, מאחורי Cloudflare Access.

## איך זה עובד

- **ה־reranker** מקבל token ids מ־rag-api, שמחזיק רק את ה־tokenizer. בעלייה נשלח זוג בדיקה, ואם הציונים הפוכים השירות לא עולה. לא להחליף כרטיס או גרסת vLLM בלי למדוד שוב.
- **הקטעים והווקטורים נטענים מ־Supabase לזיכרון** והחיפוש מדויק. `match_guide_chunks` לא מסנן לפי פרק או מסך, ו־HNSW מקורב.
- **`index.json`, `records.json`, ‏05, ‏06** מגיעים מ־GitHub באותו commit שה־indexer רשם.
- **עדכון מדריך בלי restart:** כל 60 שנ׳ נבדקת ריצת indexer חדשה. מדריך שלא נטען (למשל כותרת ששונתה ב־05) לא מחליף את הקיים, והסיבה ב־`/health` → `refresh_error`.
- **מונחים וטקסטי האשף** מ־`/i18n/bundle`, עם עותק אחרון בדיסק.
- **לוג:** `rag.guide_questions`. בלי משתמש, ובצעדי האשף בלי הטקסט שהוקלד.

## בדיקות

```bash
pip install fastapi httpx numpy "psycopg[binary]" pytest
GUIDE_DIR=/path/to/scenariobot-guide python -m pytest tests -q      # בלי GPU ובלי DB
```
