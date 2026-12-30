``` bash
until gcloud compute instances start scenariobot-ai-prod --zone=us-central1-c; do
  date; sleep 120
done
```
