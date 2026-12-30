# Guide indexer: md → chunks → bge-m3 → Supabase. CPU torch — an incremental run embeds a handful of chunks,
# so it doesn't compete with vLLM for the L4.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY indexer ./indexer
ENV HF_HOME=/models EMBED_DEVICE=cpu GUIDE_DIR=/data/guide
ENTRYPOINT ["python", "-m", "indexer"]
CMD ["--git"]
