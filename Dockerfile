FROM python:3.12-slim
WORKDIR /app

# Only what the app needs. The answer key and .env never enter the image.
COPY pyproject.toml ./
COPY src ./src
COPY results ./results
COPY seed/data ./seed/data

# -e keeps the code in /app/src, so the app finds /app/results.
RUN pip install --no-cache-dir -e .

RUN useradd --create-home web
USER web

# Render sets PORT (10000 by default).
CMD ["sh", "-c", "exec uvicorn reconpilot.web.app:app --host 0.0.0.0 --port ${PORT:-10000}"]
