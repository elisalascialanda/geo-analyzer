# GEO Analyzer

Strumento che analizza un sito (o una sitemap.xml) e verifica quanto e' leggibile
e citabile dai motori generativi (Google AI Overview, ChatGPT, Perplexity),
applicando in automatico i controlli descritti nell'analisi GEO fatta a mano sul
Centro Radiologico Ambrosiano: crawlability tecnica, meta tag, struttura dei
contenuti (incluso il rilevamento di contenuto nascosto/orfano nel DOM), dati
strutturati Schema.org, segnali E-E-A-T, coerenza NAP e freschezza dei
contenuti.

## Come e' fatto

- `app/analyzer.py` - il motore di analisi (fetch HTTP con `httpx`, parsing con
  `BeautifulSoup`, rendering headless con Playwright per confrontare l'HTML
  grezzo con cio' che l'utente vede davvero a schermo).
- `app/main.py` - API FastAPI (`GET /api/analyze?url=...`) che espone il motore.
- `app/static/index.html` - interfaccia web che chiama l'API e mostra i
  risultati (punteggio, 7 categorie, problemi prioritizzati).
- `test_analyzer.py` - test automatici che verificano la logica di parsing e di
  rilevamento del contenuto nascosto usando pagine finte (nessuna rete reale).
- `Dockerfile` - immagine pronta per il deploy, basata sull'immagine ufficiale
  Playwright (Chromium e le librerie di sistema sono gia' incluse).

## Eseguirlo in locale con Docker

```bash
docker build -t geo-analyzer .
docker run -p 8000:8000 geo-analyzer
```

Poi apri `http://localhost:8000` nel browser.

## Eseguirlo in locale senza Docker

Richiede Python 3.10+.

```bash
pip install -r requirements.txt
playwright install --with-deps chromium
uvicorn app.main:app --reload
```

## Eseguire i test

```bash
pip install -r requirements.txt
python test_analyzer.py
```

I test non fanno chiamate di rete reali: simulano sitemap, robots.txt e pagine
HTML con `httpx.MockTransport`, cosi' puoi modificare la logica di analisi e
verificare subito che non si sia rotto nulla.

## Pubblicarlo online con un link (Render.com)

Render e' la scelta piu' semplice per questo progetto perche' supporta Docker
nativamente (quindi Chromium/Playwright funzionano senza configurazioni
aggiuntive), da' un URL pubblico HTTPS gratuito appena fatto il deploy, e
permette di scalare aumentando piano/istanze quando serve.

1. Crea un repository Git (GitHub o GitLab) con il contenuto di questa
   cartella e caricalo.
2. Vai su [render.com](https://render.com) e crea un account (questo passaggio
   lo devi fare tu: creare account e collegare metodi di pagamento non e' 
   qualcosa che posso fare al posto tuo).
3. "New +" -> "Web Service" -> collega il repository appena creato.
4. Render rileva il `Dockerfile` automaticamente. Lascia le impostazioni di
   build predefinite.
5. Scegli il piano:
   - piano gratuito/starter per provarlo (si "addormenta" se inattivo e ha
     poca RAM: sufficiente per test, non per traffico reale);
   - piano Standard o superiore per uso reale, perche' il rendering headless
     con Playwright consuma piu' RAM di una tipica API.
6. Deploy. Render assegna un URL tipo `https://geo-analyzer-xxxx.onrender.com`,
   gia' raggiungibile da chiunque.
7. Per scalare: in Render puoi aumentare il numero di istanze (scaling
   orizzontale) quando il traffico cresce, invece di aumentare i worker per
   istanza (il Dockerfile usa apposta `--workers 1`, perche' ogni analisi apre
   un browser headless ed e' pesante in CPU/RAM: meglio piu' istanze leggere
   che una sola istanza sovraccarica).

### Alternative equivalenti

- **Railway.app**: stesso principio di Render (deploy da Dockerfile, URL
  pubblico, scaling a consumo), interfaccia leggermente diversa.
- **Fly.io**: piu' controllo (regioni, scaling automatico via `fly.toml`), utile
  se in futuro serve distribuire il servizio vicino agli utenti.
- **AWS/GCP/Azure con un container registry**: da valutare solo se il progetto
  cresce molto, perche' richiede piu' configurazione (rete, load balancer,
  certificati) rispetto a Render/Railway.

## Limiti attuali e possibili estensioni

- Il rendering con Playwright analizza al massimo `MAX_PAGES_TO_INSPECT` pagine
  per sito (impostato a 6 in `app/analyzer.py`) per tenere sotto controllo i
  tempi di risposta: alzalo se vuoi un'analisi piu' estesa a scapito della
  velocita'.
- I controlli su E-E-A-T, FAQ e NAP sono euristici (basati su parole chiave e
  pattern): danno un'indicazione solida ma non sostituiscono una lettura umana
  per i casi limite.
- Per un uso con molto traffico conviene aggiungere una coda (es. Redis + RQ o
  Celery) cosi' le richieste di analisi non bloccano il server web mentre il
  browser headless lavora: al momento ogni richiesta `/api/analyze` esegue
  l'analisi in modo sincrono rispetto alla risposta HTTP.
