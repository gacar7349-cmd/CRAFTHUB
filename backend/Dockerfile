FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY __init__.py ./backend/__init__.py
COPY app ./backend/app
COPY alembic.ini ./alembic.ini
COPY alembic ./backend/alembic
RUN useradd --create-home --uid 10001 crafthub && mkdir -p /app/logs /app/storage && chown -R crafthub:crafthub /app
USER crafthub
EXPOSE 8000
CMD ["uvicorn","backend.app.main:app","--host","0.0.0.0","--port","8000"]
