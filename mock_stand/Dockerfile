FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . ./mock_stand
EXPOSE 8102
CMD ["uvicorn", "mock_stand.app:app", "--host", "0.0.0.0", "--port", "8102"]
