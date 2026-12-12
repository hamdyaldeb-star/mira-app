FROM python:3.12-slim
WORKDIR /app
COPY . .
ENV MIRA_HOST=0.0.0.0 MIRA_ENV=prod MIRA_DB=/data/app.db
VOLUME /data
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["python","app.py"]
