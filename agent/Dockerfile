# Агент поддержки «Мотив». Контекст сборки — папка agent.
FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY serve.py .
COPY motiv_agent ./motiv_agent
EXPOSE 8201
HEALTHCHECK --interval=15s --timeout=3s --retries=3 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8201/health', timeout=2).status == 200 else 1)"
CMD ["uvicorn", "serve:app", "--host", "0.0.0.0", "--port", "8201"]
