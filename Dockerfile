FROM python:3.12.16-slim
WORKDIR /app
COPY run.py ./
COPY src/ ./src/
COPY config/policies.json ./config/
COPY data/sample.jsonl data/challenge.jsonl data/challenge-labels.json ./data/
COPY tools/ ./tools/
CMD ["python", "run.py", "demo"]
