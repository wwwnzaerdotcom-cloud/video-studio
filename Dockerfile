FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    ffmpeg \
    fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /tmp/AI_Studio /tmp/temp_workspace && chmod -R 777 /tmp

ENV PORT=7860
EXPOSE 7860

CMD ["python", "app.py"]

