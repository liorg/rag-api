# פרק 28 במדריך: עוזר ה-AI (31.12.2026)

חבילה: `guide-ai-chapter.zip` (guide + UI 0.8.19 + תרגומים). בלי שינוי ב-backend. עוד לא הועלה ולא אונדקס.

## מה השתנה במדריך
- חדש: `28-ai-assistant.md`, `img/screen-assistant.svg`, `img/screen-assistant-designer.svg`, 6 פעולות.
- עודכנו: 05, 06, 14, 16, 17, README, והתרשימים `screen-scenarios`, `screen-designer`, `screen-topbar` (כפתור ה-AI). נוצרים מ-`img/_generate_screens.py`.
- build עבר: 28 פרקים, 104 פעולות, 41 מסכים.

## סדר
1. `guide/` ל-repo המקור, ולחכות ש-`liorg/scenariobot-guide` מתעדכן.
2. ב-VM: `cd ~/rag-api && sudo docker compose --profile indexer run --rm indexer --git --dry-run`, ואז בלי `--dry-run`. צפוי: 7 קבצים משתנים (05, 06, 14, 16, 17, 28, README).
3. `curl -s localhost:8080/health` → `guide_commit` חדש, `refresh_error: null` (מתעדכן לבד תוך דקה).
4. תרגומים (`guide-28.json`, `help-28.json`) ו-UI.

## UI 0.8.19
כפתור "בנה עם AI" ברשימת התרחישים: אייקון פלוס (`AiPlusMark`) בלי מילה, ו-tooltip (`Tip.jsx`), גם לכפתור ה-AI בכל שורה. המדריך והתרשים עודכנו בהתאם.

## UI 0.8.18
`data-guide`: `ai-badge`, `sc-ai-new`, `sc-0-ai`, `ast-page-only`, `ast-update`, `ast-export`. פעולות של `screen-assistant*` זמינות גם מתוך ה-Designer. פרק 28 ב-Help.
