# Linux image (Debian). The same engine code will later run inside the customer agent image.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY engine engine
COPY backend backend
COPY frontend frontend
COPY config config
COPY README.md NOTES.md ./
EXPOSE 8000
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
