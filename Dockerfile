FROM python:3.11-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir .

EXPOSE 8765

CMD ["mirrorbrain", "serve", "--config", "/data/config.yaml", "--host", "0.0.0.0", "--port", "8765"]
