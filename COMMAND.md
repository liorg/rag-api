# פקודות: מדריך, אינדקס ו־AI

הכול רץ על ה־VM ‏`scenariobot-ai-prod`, בתיקייה `~/rag-api`, אלא אם כתוב אחרת.

```bash
cd ~/rag-api
```

## התהליך

| שלב | מה קורה | איך |
|---|---|---|
| 1 | מעלים שינוי ל־repo המקור של המדריך | ידני |
| 2 | `scenariobot-guide` הציבורי מתעדכן | אוטומטי, GitHub Action |
| 3 | ה־indexer מאנדקס את מה שהשתנה | **אוטומטי כל לילה ב־03:00**, או ידני: סעיף 1 |
| 4 | rag-api טוען את המדריך החדש, בלי restart | אוטומטי, תוך דקה |

## 1. אינדוקס ידני

```bash
bash index.sh --dry-run      # רק מראה מה ישתנה, לא כותב כלום
bash index.sh                # מאנדקס ובודק ש־rag-api טען
bash index.sh --full         # בונה הכול מחדש (כ־9 דקות). רק אם משהו נראה שבור
```

איך קוראים את הפלט:

```
commit 39488b5c5aa2 | 31 units: +1 ~6 -0 =24
                                חדש  השתנה  נמחק  בלי שינוי
OK: rag-api answers from 39488b5c5aa2
```

`FAIL` בסוף: ראו "תקלות".

## 2. הריצה הלילית

```bash
sudo bash deploy/nightly.sh                     # התקנה, פעם אחת
systemctl list-timers guide-indexer.timer       # מתי הריצה הבאה ומתי הייתה האחרונה
journalctl -u guide-indexer -n 40 --no-pager    # מה קרה בריצות האחרונות
sudo systemctl start guide-indexer              # להריץ עכשיו בדיוק כמו בלילה
sudo bash deploy/nightly.sh remove              # ביטול
```

03:00 לפי שעון ישראל. אם המכונה הייתה כבויה, הריצה מתבצעת כשהיא עולה.

## 3. בדיקה

```bash
curl -s localhost:8080/health | python3 -m json.tool --no-ensure-ascii
```

תקין: `ok: true`, ‏`guide_commit` של המדריך האחרון, `refresh_error: null`.

```bash
# שאלה
curl -s localhost:8080/ask -H 'content-type: application/json' \
  -d '{"question":"איך יוצרים תרחיש חדש?"}' | python3 -m json.tool --no-ensure-ascii

# אותה שאלה, והטקסט מגיע בהדרגה
curl -sN localhost:8080/ask/stream -H 'content-type: application/json' \
  -d '{"question":"איך יוצרים תרחיש חדש?"}'

# Regex
curl -s localhost:8080/regex -H 'content-type: application/json' \
  -d '{"text":"מספר בן 6 ספרות"}'; echo
```

## 4. עדכון קוד

אחרי שינוי ב־repo, מחכים שה־GitHub Action יסיים, ואז:

```bash
bash update.sh
curl -s localhost:8080/health; echo
```

חזרה לגרסה קודמת (`sha-…` מתוך Docker Hub). ‏`update.sh` הבא מחזיר ל־`latest`:

```bash
echo "TAG=sha-..." >> .env && sudo docker compose up -d rag-api
```

## 5. שירותים ולוגים

```bash
sudo docker compose ps                              # מה רץ
sudo docker compose logs --tail 100 rag-api         # או llm / rerank
sudo docker compose restart rag-api                 # restart רק ל־API
sudo docker compose up -d llm rerank rag-api        # להעלות הכול
sudo docker compose stop                            # לעצור הכול
nvidia-smi                                          # זיכרון GPU, תקין: כ־20GB
df -h / /data                                       # מקום בדיסק
```

לא לכבות את ה־VM עצמו בלי צורך: אם אין GPU פנוי באזור, הוא לא יעלה שוב. ראו `vm-setup-runbook.md`.

## 6. הפעלה וכיבוי של ה־AI ב־UI

ב־Supabase ← SQL Editor:

```sql
select key, value from bot_config where key like 'ai.%';

update bot_config set value = 'active'   where key = 'ai.status';      -- המתג הראשי. כיבוי: inactive
update bot_config set value = 'on'       where key = 'ai.assistant';   -- העוזר. כיבוי: off
update bot_config set value = 'on'       where key = 'ai.regex';       -- Regex. כיבוי: off
```

## 7. בדיקה מ־`michal`

מוודא שה־backend מגיע ל־AI. הכתובת היא ה־IP הפנימי של ה־VM; אם הוחלף, `RAG_API_URL` ב־`/opt/scenario-stack/.env`:

```bash
curl -s --max-time 10 http://10.128.0.50:8080/health; echo
```

## תקלות

| מה רואים | מה עושים |
|---|---|
| `=31`, כלום לא השתנה, אבל העלית שינוי | ה־repo הציבורי עוד לא התעדכן. בודקים את ה־Action ב־GitHub |
| `another indexer is running` | ריצה אחרת באמצע. מחכים ומנסים שוב |
| `FAIL: indexed … did not load it` | מסתכלים ב־`refresh_error`. בדרך כלל כותרת ששונתה בפרק 05 או 06. התשובות ממשיכות מהמדריך הקודם |
| `/health` לא עונה | `sudo docker compose ps`, ואז הלוג של השירות שלא `healthy` |
| כפתור ה־AI אפור | סעיף 6, ואז סעיף 7 |
| `EAUTHQUERY user not found` | ב־Supabase: ‏`alter role rag_service with login;` |

ה־`.env` מכיל את סיסמת ה־DB: לא מעלים ל־git ולא מדביקים בצ'אט.
