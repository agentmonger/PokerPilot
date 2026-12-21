FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
# which LLM provider adapter gets baked in — compose feeds it
# LLM_PROVIDERS; "all" builds a universal image
ARG LLM_PROVIDERS=ollama
RUN case "$LLM_PROVIDERS" in \
      ollama)    PKGS="langchain-ollama>=0.3" ;; \
      openai)    PKGS="langchain-openai>=0.2" ;; \
      anthropic) PKGS="langchain-anthropic>=0.2" ;; \
      all)       PKGS="langchain-ollama>=0.3 langchain-openai>=0.2 langchain-anthropic>=0.2" ;; \
      *)         echo "unknown LLM_PROVIDERS=$LLM_PROVIDERS" >&2; exit 1 ;; \
    esac && \
    pip install --no-cache-dir -r requirements.txt $PKGS
COPY app ./app

EXPOSE 8001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
