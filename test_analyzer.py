import asyncio
import sys

import httpx

sys.path.insert(0, ".")
from app.analyzer import (
    PageData, parse_static_html, check_crawl, check_meta, check_content,
    check_schema, check_eeat, check_nap, check_freshness, build_issues,
    run_analysis, fetch_robots, fetch_llms_txt, discover_urls,
)

SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://esempio-clinica.it/sitemap-pages.xml</loc></sitemap>
</sitemapindex>"""

SITEMAP_PAGES = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://esempio-clinica.it/</loc><lastmod>2026-06-01T09:00:00+00:00</lastmod></url>
  <url><loc>https://esempio-clinica.it/contatti/</loc><lastmod>2024-01-15T09:00:00+00:00</lastmod></url>
</urlset>"""

ROBOTS_TXT = "User-agent: *\nDisallow:\n\n# content-signal: search=yes, ai-input=yes\n"

HOME_HTML = """<html><head>
<title>Clinica Esempio - Diagnostica</title>
<meta name="description" content="Clinica esempio per test">
<link rel="canonical" href="https://esempio-clinica.it/">
<meta property="og:title" content="Clinica Esempio">
<meta property="og:description" content="Diagnostica di esempio">
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"MedicalClinic","name":"Clinica Esempio","telephone":"+39 02 1234567"}
</script>
</head>
<body>
<h1>Benvenuti</h1>
<p>Scritto da Dr. Mario Rossi, iscrizione Albo dei Medici n. 12345.</p>
<h3>Quanto dura una visita?</h3>
<p>Circa 30 minuti.</p>
<h3>Serve la prescrizione?</h3>
<p>Si, in alcuni casi.</p>
<h3>Come prenotare?</h3>
<p>Tramite telefono o sito.</p>
<p>Telefono: +39 02 1234567</p>
</body></html>"""

CONTATTI_HTML = """<html><head>
<title>Contatti - Clinica Esempio</title>
<meta name="description" content="Contatti della clinica esempio">
<link rel="canonical" href="https://esempio-clinica.it/contatti/">
<meta property="og:title" content="Contatti">
<meta property="og:description" content="Come raggiungerci">
</head>
<body>
<h1>Contatti</h1>
<p>Telefono: +39 02 7654321</p>
</body></html>"""


def handler(request):
    url = str(request.url)
    if url.endswith("sitemap.xml"):
        return httpx.Response(200, text=SITEMAP_INDEX)
    if url.endswith("sitemap-pages.xml"):
        return httpx.Response(200, text=SITEMAP_PAGES)
    if url.endswith("robots.txt"):
        return httpx.Response(200, text=ROBOTS_TXT)
    if url.endswith("llms.txt"):
        return httpx.Response(404, text="")
    if url == "https://esempio-clinica.it/":
        return httpx.Response(200, text=HOME_HTML)
    if url.endswith("/contatti/"):
        return httpx.Response(200, text=CONTATTI_HTML)
    return httpx.Response(404, text="")


async def main():
    failures = []

    def check(name, cond):
        status = "OK" if cond else "FAIL"
        print("[" + status + "] " + name, flush=True)
        if not cond:
            failures.append(name)

    page = PageData(url="https://esempio-clinica.it/")
    page.html = HOME_HTML
    parse_static_html(page)
    check("title estratto correttamente", page.title == "Clinica Esempio - Diagnostica")
    check("meta description estratta", page.meta_description == "Clinica esempio per test")
    check("canonical estratto", page.canonical == "https://esempio-clinica.it/")
    check("og:title estratto", page.og_tags.get("og:title") == "Clinica Esempio")
    check("un solo H1 rilevato", page.h1_count == 1)
    check("JSON-LD MedicalClinic rilevato", "MedicalClinic" in page.json_ld_types)
    check("FAQ testuali rilevate", page.has_faq_text is True)
    check("FAQPage markup assente", page.has_faq_markup is False)

    page_hidden = PageData(url="https://esempio-clinica.it/moc/")
    page_hidden.rendered_text = "Testo visibile breve"
    page_hidden.hidden_text_blocks = ["Preparazione risonanza magnetica non pertinente..."]
    cat_h = check_content([page_hidden])
    orphan = next(c for c in cat_h.checks if c.key == "no_orphan_hidden_content")
    check("contenuto nascosto segnalato come problema", orphan.passed is False)

    page_clean = PageData(url="https://esempio-clinica.it/moc/")
    page_clean.rendered_text = "Testo visibile " * 60
    page_clean.hidden_text_blocks = []
    cat_c = check_content([page_clean])
    orphan_clean = next(c for c in cat_c.checks if c.key == "no_orphan_hidden_content")
    check("pagina pulita non genera falsi positivi", orphan_clean.passed is True)

    home = PageData(url="https://esempio-clinica.it/")
    home.html = HOME_HTML
    home.rendered_text = HOME_HTML
    contatti = PageData(url="https://esempio-clinica.it/contatti/")
    contatti.html = CONTATTI_HTML
    contatti.rendered_text = CONTATTI_HTML

    cat_eeat = check_eeat([home, contatti])
    check("autore rilevato", next(c for c in cat_eeat.checks if c.key == "author_signal").passed)
    check("credenziali rilevate", next(c for c in cat_eeat.checks if c.key == "credentials_signal").passed)

    cat_nap = check_nap([home, contatti])
    phone_consistent = next(c for c in cat_nap.checks if c.key == "phone_consistent")
    check("telefoni incoerenti rilevati", phone_consistent.passed is False)

    cat_a = check_crawl({"present": True, "disallow_all": True, "blocks_ai_bots": False,
                          "content_signal_declared": False, "content_signal_set": False}, True, False)
    issues = build_issues([cat_a])
    check("Disallow totale genera priorita ALTA", issues[0]["priority"] == "ALTA")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        robots = await fetch_robots(client, "https://esempio-clinica.it")
        check("robots.txt: nessun blocco totale", robots["disallow_all"] is False)
        check("robots.txt: content-signal dichiarato", robots["content_signal_declared"] is True)

        has_llms = await fetch_llms_txt(client, "https://esempio-clinica.it")
        check("llms.txt assente", has_llms is False)

        urls = await discover_urls(client, "https://esempio-clinica.it/sitemap.xml")
        check("sitemap index seguita (2 URL)", len(urls) == 2)
        check("lastmod estratto", urls[0]["lastmod"] == "2026-06-01T09:00:00+00:00")

    result = await run_analysis(
        "https://esempio-clinica.it/sitemap.xml", render=False, transport=httpx.MockTransport(handler)
    )
    check("punteggio complessivo 0-100", 0 <= result["overall_score"] <= 100)
    check("pagine trovate in sitemap analizzate", len(result["pages_analyzed"]) == 2)
    check("7 categorie prodotte", len(result["categories"]) == 7)
    check("issues e' una lista", isinstance(result["issues"], list))

    print("", flush=True)
    if failures:
        print(str(len(failures)) + " test falliti: " + str(failures), flush=True)
        sys.exit(1)
    print("TUTTI I TEST SUPERATI", flush=True)


asyncio.run(main())
