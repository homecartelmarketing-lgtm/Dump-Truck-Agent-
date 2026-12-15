FROM python:3.12-slim

WORKDIR /app

COPY requirements-railway.txt .
RUN pip install --no-cache-dir -r requirements-railway.txt

COPY hub_db.py hub_server.py ./
COPY hub_ui ./hub_ui

ENV PYTHONUNBUFFERED=1
EXPOSE 8080

CMD ["python", "hub_server.py"]
