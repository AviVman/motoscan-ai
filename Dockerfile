FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /srv/motoscan

COPY app/ ./app/

EXPOSE 8080

CMD ["python3", "app/server.py"]
