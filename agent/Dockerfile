FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY motiv_agent ./motiv_agent
EXPOSE 8101
CMD ["uvicorn", "motiv_agent.main:app", "--host", "0.0.0.0", "--port", "8101"]
