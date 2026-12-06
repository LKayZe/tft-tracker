FROM python:3.12-slim
WORKDIR /app
# Police pour l'image « Voir le lobby » (pseudos avec accents, symboles…)
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py .
COPY tracker ./tracker
VOLUME /app/data
CMD ["python", "bot.py"]
