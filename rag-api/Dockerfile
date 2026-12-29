FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 HF_HOME=/models DATA_DIR=/data/rag-api TOKENIZERS_PARALLELISM=false
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY config ./config
ARG BUILD_TAG=dev
ENV BUILD_TAG=$BUILD_TAG
EXPOSE 8080
# one worker: the models live in this process
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
