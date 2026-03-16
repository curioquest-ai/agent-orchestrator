FROM python:3.12-slim
WORKDIR /app
COPY subagent.py .
EXPOSE 8001
CMD ["python3", "subagent.py"]
