# Immagine ufficiale Microsoft con Chromium/Playwright gia' installato e
# tutte le librerie di sistema necessarie per il rendering headless.
FROM mcr.microsoft.com/playwright/python:v1.47.0-jammy

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 8000

# --workers basso di default: il rendering headless e' pesante in CPU/RAM,
# meglio scalare orizzontalmente (piu' istanze) che con troppi worker per istanza.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
