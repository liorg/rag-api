# rag-api — מצב הפריסה

עודכן 30/12/2026. השירות רץ ב-VM עם המודלים האמיתיים. עוד לא מחובר ל-botbackend ול-UI.

## איפה

| | |
|---|---|
| VM | `scenariobot-ai-prod` (g2-standard-8, L4), IP פנימי `10.128.0.50`, גישה דרך console בלבד |
| תיקייה | `~/rag-api` (compose project `rag-api`; לא להעביר, ה-volumes עם המודלים קשורים לשם) |
| repo | `github.com/liorg/rag-api` (ציבורי): `rag-api/`, `guide-indexer/`, `sql/`, `deploy/` |
| images | `liorgr/rag-api`, `liorgr/guide-indexer`, תגים `sha-<7>` + `latest`. Actions בונה רק image שהתיקייה שלו השתנתה, אחרת רק מתייג |
| עדכון גרסה | `./update.sh` (או `--pull-only`) |
| DB | Supabase, סכמה `rag`, משתמש `rag_service`, Session pooler `aws-1-ap-southeast-1.pooler.supabase.com:5432`. הסיסמה רק ב-`.env` של ה-VM |
| רשת | פנימי בלבד, פורט 8080. לא Cloudflare |

## הרצות

```bash
sudo docker compose run --rm indexer --git --dry-run   # מה ישתנה
sudo docker compose run --rm indexer --git             # מאנדקס רק מה שהשתנה
```

טעינה ראשונה: 30 יחידות, 1,219 chunks, 512 שניות על CPU. rag-api קולט commit חדש לבד.
שינוי כותרת או frontmatter במדריך: להריץ `_build_index.py` לפני commit, ב-repo המקור.

## נמדד (מודלים אמיתיים, בקשה אחת בכל פעם)

| | זמן |
|---|---|
| ‏/ask בעברית | 6.5–9s (הראשונה אחרי עלייה 12.6s) |
| ‏/ask באנגלית | 3.3s |
| מתוכם חיפוש + rerank | 0.5–1.8s. כ-85% מהזמן הוא כתיבת התשובה ב-Gemma |
| ‏/regex | 4.3s (בקשה ראשונה) |
| ‏/wizard | 3ms, בלי מודל |
| זיכרון GPU | 19,473 מתוך 23,034 MiB |

לכן ב-UI להשתמש ב-`/ask/stream`.

## תקלות שנפתרו

- `EAUTHQUERY user not found`: ל-`rag_service` לא היה LOGIN. `alter role rag_service with login password '…'`.
- תשובה שגויה ל"איך יוצרים תרחיש": במדריך לא היה הסבר. נוסף הסעיף "Creating a new scenario".

## פתוח

- מדידת הזמן עד האות הראשונה ב-stream, `compare_run.py` מול answers26.csv, `bench_rerank`.
- `config/rag_api_config.json` ב-repo שוחזר מהמחברת. להחליף בקובץ האמיתי מה-Pod.
- botbackend: ניתוב ל-`/ask/stream`, `/wizard`, `/regex`.
- UI: חלון העוזר, כפתור AI בטבלת התרחישים וב-Designer.
- עדכון אוטומטי של המדריך: `deploy/guide-push.yml` + `deploy/crontab.txt`.
- להעלות את `features/regex-ai.json` ו-`features/guide-wizard-ui.json` ל-repo התרגומים.
