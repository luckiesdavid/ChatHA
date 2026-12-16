FROM python:3.13-alpine
RUN apk add --no-cache tzdata
WORKDIR /app
COPY server.py chat.js index.html ./
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-u", "server.py"]
