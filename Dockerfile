FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/app/models \
    AUDIT_DB=/tmp/audit.db
# Hugging Face Spaces runs containers as user 1000
RUN useradd -m -u 1000 user
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY --chown=user:user . .
RUN mkdir -p /app/models && chown -R user:user /app
USER user
# Download the embedding model at build time so the first visitor does not wait
RUN python -c "from permit.embedder import FastEmbedder; FastEmbedder('BAAI/bge-small-en-v1.5')"
EXPOSE 7860
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "7860"]
