FROM python:3.12-slim
WORKDIR /app
COPY subagent.py .
# Port is configured per-agent via docker-compose PORT env var
CMD ["python3", "subagent.py"]
