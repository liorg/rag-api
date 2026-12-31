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

לסגירה של ה־VM עצמו: סעיף 7.

## 6. הדלקה וכיבוי של ה־AI (flags)

ב־Supabase ← SQL Editor. נכנס לתוקף מיד, בלי restart. מי שהמסך כבר פתוח אצלו יראה את השינוי אחרי ריענון.

```sql
select key, value from bot_config where key like 'ai.%' order by key;     -- המצב עכשיו

update bot_config set value = 'inactive' where key = 'ai.status';         -- לכבות את כל ה־AI
update bot_config set value = 'active'   where key = 'ai.status';         -- להדליק
```

`ai.status` הוא המתג הראשי: `inactive` מכבה הכול. כדי לכבות רק חלק אחד:

```sql
update bot_config set value = 'off' where key = 'ai.assistant';           -- העוזר. הדלקה: on
update bot_config set value = 'off' where key = 'ai.regex';               -- Regex. הדלקה: on
```

## 7. סגירה ופתיחה של ה־VM

### סגירה

**1. קודם ה־flag,** כדי שהמשתמשים יראו AI כבוי ולא שגיאות. ב־Supabase:

```sql
update bot_config set value = 'inactive' where key = 'ai.status';
```

**2. מוודאים שאין אינדוקס באמצע.** על ה־VM, צריך להופיע `inactive`:

```bash
systemctl is-active guide-indexer
```

**3. סוגרים.** ב־Cloud Shell:

```bash
gcloud compute instances stop scenariobot-ai-prod --zone=us-central1-c
gcloud compute instances describe scenariobot-ai-prod --zone=us-central1-c --format='value(status)'   # TERMINATED
```

- **אין הבטחה שהמכונה תעלה שוב מיד:** אם אין L4 פנוי באזור, מחכים. לא סוגרים לפני זמן שבו חייבים את ה־AI.
- מכונה סגורה לא מחויבת על GPU, אבל כן על הדיסקים.
- אין צורך ב־`docker compose stop` לפני הסגירה. מי שעוצר כך, השירותים לא יעלו לבד בפתיחה.

### פתיחה

**1. ב־Cloud Shell.** מנסה שוב כל דקה עד שיש L4. עוצרים עם Ctrl+C, למשל אם מופיעה שגיאת הרשאה או מכסה:

```bash
until gcloud compute instances start scenariobot-ai-prod --zone=us-central1-c; do
  echo "$(date +%T) מנסה שוב בעוד דקה"; sleep 60
done
```

**2. על ה־VM, מחכים שהמודלים ייטענו** (כמה דקות):

```bash
until curl -sf localhost:8080/health; do echo "$(date +%T) עוד לא מוכן"; sleep 15; done; echo
```

אם אחרי 15 דקות עוד לא מוכן, מעלים מחדש לפי הסדר (המודלים נשארים בדיסק):

```bash
cd ~/rag-api
sudo docker compose down
sudo docker compose up -d llm rerank rag-api
```

**3. רק אחרי `"ok":true`, מדליקים.** ב־Supabase:

```sql
update bot_config set value = 'active' where key = 'ai.status';
```

אם הריצה הלילית הוחמצה, היא רצה לבד בפתיחה. ה־IP הפנימי לא משתנה.

## 8. בדיקה מ־`michal`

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
| כפתור ה־AI אפור | סעיף 6, ואז סעיף 8 |
| `EAUTHQUERY user not found` | ב־Supabase: ‏`alter role rag_service with login;` |

ה־`.env` מכיל את סיסמת ה־DB: לא מעלים ל־git ולא מדביקים בצ'אט.
