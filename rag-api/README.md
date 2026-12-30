# rag-api — עוזר המדריך

הלוגיקה של `26_MOVE_TO_PROD_FINAL.ipynb`, אחת לאחת. מקור ההחלטות: `claude/rag-api-FINAL-handoff.md`.

| שירות | מה | GPU |
|---|---|---|
| `llm` | vLLM · Gemma 3 12B QAT: תשובות, תרגום, JSON, אשף, Regex AI | 0.55 |
| `rerank` | vLLM · Qwen3-Reranker-4B FP8 | 0.25 |
| `rag-api` | FastAPI · bge-m3 | ~1.6GB |
| `indexer` | מעבד, רק כשמפעילים | — |

`qwen-api` הוסר.

## גרסה ל־VM דרך git

`git push` ל־main → GitHub Actions: בדיקות ובניית `liorgr/rag-api` ו־`liorgr/guide-indexer` → ב־VM: `./update.sh` (מושך את ה־images של אותו commit ומעלה). השרת לא בונה כלום. חזרה לגרסה קודמת: `TAG=sha-…` ב־`.env` ואז `sudo docker compose up -d rag-api`.

- ה־repo פרטי, וכולל גם את הקבצים של `guide-indexer.zip` בתיקייה הראשית.
- Secrets ב־GitHub: `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`. ה־`.env` נשאר רק ב־VM.

## התקנה (g2, ‏`/opt/rag`)

0. **דיסק (פעם אחת, מכונה חדשה):** `sudo bash prepare_disk.sh /dev/nvme0n2`. מפרמט את דיסק הנתונים הריק, מחבר אותו ל־`/data` ומעביר אליו את האחסון של Docker (images, מודלים).
1. **Supabase:** `sql/003_guide_questions.sql` (אחרי `001`, `002`).
2. **ההגדרות:** להעתיק מה־Pod את `runs/26_prod_final/rag_api_config.json` ל־`rag-api/config/`. הקובץ שבתיקייה שוחזר מתאי המחברת.
3. **i18n:** `features/regex-ai.json` ו־`features/guide-wizard-ui.json` ל־repo של התרגומים, ולהמתין ל־Action. בלי זה השומר של Regex AI חלקי (אזהרה בלוג).
4. **`.env`:** מ־`.env.example` (`RAG_BIND_IP` = ה־IP הפנימי של המכונה).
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
8. **מהירות ה־reranker על המכונה:** `docker compose exec rag-api python -m app.bench_rerank` (ב־L4 נמדד: שאלה אחת 1.1s, ‏8 במקביל 8.5s)

## API

| | |
|---|---|
| `POST /ask` | `{question, screen?, page_only?, choice?, wizard?, answer?}` |
| `POST /ask/stream` | אותו גוף, SSE: ‏`meta` → `delta`* → `actions` → `done` (התשובה המלאה). `meta` נוסף = למחוק את הטקסט שהוצג. תקלה: `error` |
| `POST /wizard` | האשף מכפתור, בלי צ׳אט. פתיחה: `{lang, scenario?, record?}` · המשך: `{state, answer}` |
| `POST /regex` | `{text}` → `{regex, json, error, tries, fixes, ms}`. ‏`regex: null` = לא נוצר, הסיבה ב־`error` |
| `GET /health` | 200 כשהכול טעון ו־`llm` ו־`rerank` עונים, אחרת 503 |
| `GET /version` | `BUILD_TAG` |

- **`type`:** ‏`answer` · `clarify` · `no_info` · `json` · `wizard` · `recording`
- **`route`:** ‏`search` · `clarified` · `page` · `guard` · `not_on_page` · `json` · `wizard`
- **שגיאות:** 422 קלט / `scenario_invalid` · 400 `wizard_state_invalid` · 503 `llm_unavailable` / `rerank_unavailable`

**האשף:** התשובה מחזירה `wizard.state` ו־`wizard.question {qid, key, text, input, options, error?}`. שולחים `{"wizard": <state>, "answer": "<id / טקסט / מספר>"}`. בסוף `wizard.done = true`, וב־`type: json` יש `json`, `todo`, `actions`.

**האשף מכפתור (`POST /wizard`):** אותו גוף תשובה כמו `/ask`, ובנוסף `steps`: מה יש בתרחיש עד עכשיו (`{n, side, type, key, label, text, new}`).

- **מהטבלה של Design:** `{"lang": "he"}` → השאלה הראשונה היא שם התרחיש. `"record": true` → קודם מציע להקליט.
- **מתוך העורך:** `{"lang": "he", "scenario": <ה־JSON של Export>}` → `message` (`guideWizContinue`, ‏`message_vars.n`), `steps`, והשאלה שאחרי הצעד האחרון: EXPECT → "ומה עונים?", ‏SEND → "מה הבוט שולח עכשיו?". צעדים קיימים לא משתנים, רק נוספים אחריהם.
- **בסוף:** `json` מלא, ובנוסף להעתקה והורדה הפעולה `apply_json` (להעביר לעורך). בעיות שהיו בתרחיש מקודם ב־`json_warnings`, לא ב־`json_errors`.
- **i18n:** `features/guide-wizard-ui.json` (שני מפתחות חדשים).

**Regex AI:** `app/regex_ai/rules.py` ו־`compiler.py` הם הקבצים של botbackend. לא עורכים את `rules.py`: כל שינוי = להריץ שוב את 20 המקרים. השומר בקוד: ערך שלא בבקשה → ניסיון שני · רווח שלא נתבקש → נמחק · רשימת חלופות שלא כולן עוברות → ניסיון שני. המילים שלו מ־i18n (`regexWordSpace`, `regexWordOr`). החלפת `{{payload.x}}` ב־`PARAMA` והחזרה נשארות ב־botbackend.

**רשת:** פנימית בלבד, בלי Cloudflare. botbackend קורא ל־`http://<RAG_BIND_IP>:8080`. `llm` ו־`rerank` לא פתוחים מחוץ ל־compose. אין אימות בשירות עצמו, ולכן אסור לפתוח את 8080 ל־IP החיצוני, ורצוי להגביל ב־firewall של GCP ל־IP של botbackend.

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
