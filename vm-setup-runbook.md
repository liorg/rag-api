# VM ל־rag-api: שמירת image והקמת מכונה חדשה

עודכן 30/12/2026.

- פקודות `gcloud` מריצים ב־Cloud Shell. פקודות `docker` מריצים על המכונה עצמה.
- מה נוסה: יצירת image הצליחה. הקמת VM ממנו נעצרה על מכסת הדיסק ועוד לא הושלמה. ההקמה מאפס לא הורצה ברצף.

## לפני שמתחילים

- **מכסות (us-central1):** כל VM צריך L4 אחד ו־250GB SSD (50 מערכת + 200 נתונים). `SSD_TOTAL_GB` היה 500, ומתוכו 290 בשימוש, אז למכונה שנייה צריך הגדלה ב־IAM & Admin ← Quotas.
- **לא מכבים את ה־VM הקיים.** אם אין L4 פנוי באזור, הוא לא יעלה שוב. עוצרים רק את ה־containers.
- **ה־image מכיל סודות:** ה־`.env` עם סיסמת ה־DB. לא לשתף אותו מחוץ לפרויקט.

## א. שמירת image

**1. על המכונה:**

```bash
sudo docker logout
cd ~/rag-api && sudo docker compose stop && sync
```

**2. ב־Cloud Shell:**

```bash
gcloud compute machine-images create ai-prod-img-20261230 \
  --source-instance=scenariobot-ai-prod --source-instance-zone=us-central1-c \
  --storage-location=us-central1

gcloud compute machine-images describe ai-prod-img-20261230 --format='value(status)'
```

**3. כשמופיע `READY`, על המכונה:**

```bash
cd ~/rag-api && sudo docker compose up -d llm rerank rag-api
```

שומרים image חדש אחרי שינוי בדרייבר, ב־Docker, בדיסק או במודל. שינוי קוד לא מצריך image, `update.sh` מביא אותו.

## ב. VM חדש מה־image

**1. ב־Cloud Shell:**

```bash
gcloud compute instances create scenariobot-ai-prod-2 \
  --zone=us-central1-a --source-machine-image=ai-prod-img-20261230 \
  --tags=scenariobot-ai,rag-api
```

ה־tags חובה: `scenariobot-ai` חוסם את המכונה מבחוץ, `rag-api` פותח את 8080 ל־`michal`. ה־image נשמר לפני שנוסף `rag-api`. חוקי ה־firewall עצמם שייכים לפרויקט, לא ל־image, ולא צריך ליצור אותם שוב.

אם אין L4 פנוי, משתמשים בלופ מסעיף ד'.

**2. על המכונה החדשה:** ה־containers נשמרו עצורים, ולכן שום דבר לא עולה עם ה־IP הישן.

```bash
df -h /data && nvidia-smi
cd ~/rag-api
IP=$(hostname -I | awk '{print $1}'); echo "$IP"
sed -i "s/^RAG_BIND_IP=.*/RAG_BIND_IP=$IP/" .env
./update.sh
curl -s localhost:8080/health
```

**3. אחרי ש־`/health` מחזיר `"ok":true`:**

- ב־`michal`, ב־`/opt/scenario-stack/.env`: ‏`RAG_API_URL=http://<ה־IP החדש>:8080`, ואז `sudo ./deploy.sh`.
- מוודאים שאין למכונה External IP. ב־rag-api אין login, ולכן פורט 8080 חייב להישאר פנימי.
- לא צריך indexer: המדריך כבר ב־Supabase, והמודלים על הדיסק.

## ג. VM מאפס, בלי image

**1. מכונה, ב־Cloud Shell:**

```bash
gcloud compute instances create scenariobot-ai-prod-2 \
  --zone=us-central1-a --machine-type=g2-standard-8 --maintenance-policy=TERMINATE \
  --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
  --boot-disk-size=50GB --boot-disk-type=pd-balanced \
  --create-disk=name=scenariobot-ai-prod-2-data,size=200GB,type=pd-balanced \
  --tags=scenariobot-ai,rag-api --no-address
```

עם `--no-address` צריך Cloud NAT באזור, אחרת המכונה לא תוכל להוריד images ומודלים.

**2. דרייבר NVIDIA, גרסה 580 ומעלה:**

```bash
curl -L https://storage.googleapis.com/compute-gpu-installation-us/installer/latest/cuda_installer.pyz -o cuda_installer.pyz
sudo python3 cuda_installer.pyz install_driver
```

המכונה עולה מחדש באמצע. מתחברים ומריצים שוב את השורה השנייה, ואז `nvidia-smi`.

**3. Docker ו־NVIDIA Container Toolkit:**

```bash
curl -fsSL https://get.docker.com | sudo sh

curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list

sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

**4. קוד, דיסק ובדיקה:**

```bash
git clone https://github.com/liorg/rag-api.git ~/rag-api && cd ~/rag-api
lsblk                                     # למצוא את הדיסק הריק של 200G
sudo bash prepare_disk.sh /dev/nvme0n2    # השם לפי lsblk. מסרב אם הדיסק לא ריק
sudo bash check_server.sh                 # צריך להסתיים ב: == fit ==
```

**5. קובץ `.env`:**

```bash
cp .env.example .env && chmod 600 .env && nano .env
```

| משתנה | ערך |
|---|---|
| `RAG_BIND_IP` | ה־IP הפנימי של המכונה (`hostname -I`) |
| `DATABASE_URL` | `postgresql://rag_service.PROJECT_REF:PASSWORD@POOLER_HOST:5432/postgres`, מ־Supabase ← Connect ← Session pooler |
| `VLLM_IMAGE` | `vllm/vllm-openai:v0.36.0`, לא לשנות |

את הסיסמה מעתיקים מה־`.env` של המכונה הקיימת. אם מחליפים אותה ב־`alter role`, צריך לעדכן את שתי המכונות.

**6. הרצה:**

```bash
./update.sh
curl -s localhost:8080/health
```

בפעם הראשונה יורדים ה־images והמודלים. עד ש־`llm` ו־`rerank` מוכנים, `/health` לא יחזיר `ok`.

## ד. לופ: לנסות עד שיש L4 פנוי

מריצים ב־Cloud Shell. עוצרים עם Ctrl+C.

**להפעיל מכונה קיימת שכבויה:**

```bash
VM=scenariobot-ai-prod; ZONE=us-central1-c
until gcloud compute instances start "$VM" --zone="$ZONE"; do
  echo "$(date +%T) אין L4 פנוי, מנסה שוב בעוד 60 שניות"; sleep 60
done
echo "עלה: $VM"
```

**להקים מכונה חדשה מ־image, בכל אחד משלושת האזורים:**

```bash
VM=scenariobot-ai-prod-2; IMG=ai-prod-img-20261230
while true; do
  for Z in us-central1-a us-central1-b us-central1-c; do
    if OUT=$(gcloud compute instances create "$VM" --zone="$Z" --source-machine-image="$IMG" --tags=scenariobot-ai,rag-api 2>&1); then
      echo "$OUT"; echo "עלה ב-$Z"; break 2
    fi
    if ! echo "$OUT" | grep -qiE "RESOURCE_POOL_EXHAUSTED|enough resources|currently unavailable|stockout"; then
      echo "$OUT"; echo "שגיאה אחרת, לא חוסר ב-L4. עוצר"; break 2
    fi
    echo "$(date +%T) אין L4 ב-$Z"
  done
  sleep 60
done
```

- הלופ השני עוצר על כל שגיאה שאינה חוסר ב־L4, למשל מכסה (`Quota … exceeded`). ניסיון חוזר לא פותר אותה.
- הלופ הראשון חוזר על **כל** שגיאה. אם מופיעה שגיאת מכסה או הרשאה, לעצור ולתקן.
- Cloud Shell מתנתק אחרי זמן בלי פעילות, ואז הלופ נעצר. להשאיר את החלון פתוח ולבדוק מדי פעם.
- מרגע שהמכונה עולה היא מחויבת, גם אם הלופ הצליח בלילה.

## ה. ניקוי

אחרי שהמכונה החדשה או ה־image החדש נבדקו:

```bash
gcloud compute machine-images delete ai-prod-img     # הישן, נוצר לפני ההתקנה
```

מכונה כבויה ממשיכה לעלות כסף על הדיסקים שלה.

## תקלות

| מה רואים | מה עושים |
|---|---|
| `ZONE_RESOURCE_POOL_EXHAUSTED` | אין L4 פנוי. הלופ מסעיף ד' |
| `Quota 'SSD_TOTAL_GB' exceeded` | לבקש הגדלת מכסה |
| rag-api לא עולה, `cannot assign requested address` | `RAG_BIND_IP` עדיין של המכונה הישנה |
| `ConnectTimeout` מ־`michal` | חסר tag `rag-api`: ‏`gcloud compute instances add-tags VM --zone=ZONE --tags=rag-api` |
| `sha-… is not on Docker Hub yet` | לחכות ל־GitHub Actions ולהריץ שוב `./update.sh` |
| `EAUTHQUERY user not found` | ב־Supabase: `alter role rag_service with login;` |
| Docker לא עולה אחרי restart | הדיסק `/data` לא מחובר: `lsblk`, `sudo mount -a` |
