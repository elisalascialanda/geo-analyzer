"""
GEO Analyzer - motore di analisi
=================================

Implementa i controlli descritti nel report "Analisi GEO" applicato manualmente
al Centro Radiologico Ambrosiano, in forma automatica e riusabile per
qualsiasi sito.

Le 7 aree analizzate:
1. crawl    - Crawlability tecnica (sitemap, robots.txt, llms.txt)
2. meta     - Meta tag e markup on-page
3. content  - Struttura e qualita dei contenuti (heading, FAQ, contenuto nascosto)
4. schema   - Dati strutturati Schema.org (JSON-LD)
5. eeat     - Segnali E-E-A-T
6. nap      - Coerenza NAP e segnali locali
7. fresh    - Freschezza dei contenuti

Ogni check produce: passed (bool), label (str), detail (str).
Il punteggio per categoria e' la percentuale di check superati (0-100).
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

USER_AGENT = "GEOAnalyzerBot/1.0 (+https://example.com/geo-analyzer)"
MAX_PAGES_TO_INSPECT = 6
REQUEST_TIMEOUT = 15.0

PHONE_RE = re.compile(r"(\+?\d[\d\s().-]{7,}\d)")
AUTHOR_KEYWORDS = re.compile(
    r"\b(autore|scritto da|a cura di|revisionat[oa]|validat[oa] dal|reviewed by|written by)\b",
    re.IGNORECASE,
)
CREDENTIAL_KEYWORDS = re.compile(
    r"\b(albo|ordine dei medici|omceo|iscrizione|specializzat[oa] in|laureat[oa]|anni di esperienza)\b",
    re.IGNORECASE,
)
REVIEW_KEYWORDS = re.compile(
    r"\b(recension[ei]|testimonianz[ae]|valutazion[ei] dei client[ei]|google reviews?)\b",
    re.IGNORECASE,
)
HOURS_KEYWORDS = re.compile(
    r"\b(orari|lun[- ]ven|lunedi|apertura|orario di apertura)\b", re.IGNORECASE
)
FAQ_KEYWORDS = re.compile(r"\bfaq\b|domande frequenti", re.IGNORECASE)


@dataclass
class Check:
    key: str
    label: str
    passed: bool
    detail: str = ""


@dataclass
class Category:
    key: str
    name: str
    icon: str
    checks: list[Check] = field(default_factory=list)

    @property
    def score(self) -> int:
        if not self.checks:
            return 0
        return round(100 * sum(1 for c in self.checks if c.passed) / len(self.checks))


@dataclass
class PageData:
    url: str
    status_code: Optional[int] = None
    html: str = ""
    rendered_text: str = ""
    hidden_text_blocks: list[str] = field(default_factory=list)
    title: Optional[str] = None
    meta_description: Optional[str] = None
    canonical: Optional[str] = None
    og_tags: dict = field(default_factory=dict)
    meta_robots: Optional[str] = None
    h1_count: int = 0
    json_ld_types: list[str] = field(default_factory=list)
    has_faq_markup: bool = False
    has_faq_text: bool = False
    lastmod: Optional[str] = None
    error: Optional[str] = None


async def fetch_text(client: httpx.AsyncClient, url: str) -> tuple[Optional[int], str]:
    try:
        resp = await client.get(url, timeout=REQUEST_TIMEOUT, follow_redirects=True)
        return resp.status_code, resp.text
    except Exception:
        return None, ""


def normalize_origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


async def discover_urls(client: httpx.AsyncClient, start_url: str) -> list[dict]:
    """Ritorna una lista di {url, lastmod} a partire da una sitemap o da una singola pagina."""
    origin = normalize_origin(start_url)
    candidates: list[str] = []

    if start_url.rstrip("/").endswith(".xml"):
        candidates.append(start_url)
    else:
        candidates.append(urljoin(origin + "/", "sitemap.xml"))

    urls: list[dict] = []
    visited_sitemaps: set[str] = set()

    async def walk_sitemap(sitemap_url: str, depth: int = 0):
        if sitemap_url in visited_sitemaps or depth > 2:
            return
        visited_sitemaps.add(sitemap_url)
        status, text = await fetch_text(client, sitemap_url)
        if not status or status >= 400 or not text.strip():
            return
        try:
            soup = BeautifulSoup(text, "xml")
        except Exception:
            return
        sub_sitemaps = soup.find_all("sitemap")
        if sub_sitemaps:
            for sm in sub_sitemaps[:10]:
                loc = sm.find("loc")
                if loc and loc.text:
                    await walk_sitemap(loc.text.strip(), depth + 1)
            return
        for u in soup.find_all("url"):
            loc = u.find("loc")
            lastmod = u.find("lastmod")
            if loc and loc.text:
                urls.append({"url": loc.text.strip(), "lastmod": lastmod.text.strip() if lastmod else None})

    await walk_sitemap(candidates[0])

    if not urls:
        # Nessuna sitemap trovata: analizza solo la pagina fornita.
        urls.append({"url": start_url, "lastmod": None})

    return urls


def pick_representative_urls(urls: list[dict], home_hint: str) -> list[dict]:
    if len(urls) <= MAX_PAGES_TO_INSPECT:
        return urls
    origin = normalize_origin(home_hint)
    home = next((u for u in urls if u["url"].rstrip("/") == origin), None)
    others = [u for u in urls if u is not home]
    others_sorted = sorted(others, key=lambda u: len(u["url"]))
    picked = ([home] if home else []) + others_sorted[: MAX_PAGES_TO_INSPECT - (1 if home else 0)]
    return picked


async def fetch_robots(client: httpx.AsyncClient, origin: str) -> dict:
    status, text = await fetch_text(client, urljoin(origin + "/", "robots.txt"))
    result = {
        "present": bool(status and status < 400),
        "disallow_all": False,
        "blocks_ai_bots": False,
        "content_signal_declared": False,
        "content_signal_set": False,
        "raw": text[:4000],
    }
    if not result["present"]:
        return result
    ai_bots = ["gptbot", "claudebot", "perplexitybot", "google-extended", "ccbot", "anthropic-ai"]
    current_agent = "*"
    disallows: dict[str, list[str]] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            if "content-signal" in line.lower():
                result["content_signal_declared"] = True
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            current_agent = value.lower()
            disallows.setdefault(current_agent, [])
        elif key == "disallow":
            disallows.setdefault(current_agent, []).append(value)
        elif key == "content-signal":
            result["content_signal_declared"] = True
            if re.search(r"(search|ai-input|ai-train)\s*=\s*(yes|no)", value, re.IGNORECASE):
                result["content_signal_set"] = True
    for agent, rules in disallows.items():
        if "/" in rules:
            if agent == "*":
                result["disallow_all"] = True
            elif agent in ai_bots:
                result["blocks_ai_bots"] = True
    return result


async def fetch_llms_txt(client: httpx.AsyncClient, origin: str) -> bool:
    status, text = await fetch_text(client, urljoin(origin + "/", "llms.txt"))
    return bool(status and status < 400 and text.strip())


def parse_static_html(page: PageData):
    soup = BeautifulSoup(page.html, "html.parser")

    if soup.title and soup.title.text:
        page.title = soup.title.text.strip()

    desc = soup.find("meta", attrs={"name": "description"})
    if desc and desc.get("content"):
        page.meta_description = desc["content"].strip()

    canon = soup.find("link", attrs={"rel": "canonical"})
    if canon and canon.get("href"):
        page.canonical = canon["href"].strip()

    for tag in soup.find_all("meta", attrs={"property": re.compile(r"^og:")}):
        prop = tag.get("property")
        content = tag.get("content")
        if prop and content:
            page.og_tags[prop] = content

    robots_meta = soup.find("meta", attrs={"name": "robots"})
    if robots_meta and robots_meta.get("content"):
        page.meta_robots = robots_meta["content"].strip()

    page.h1_count = len(soup.find_all("h1"))

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or "{}")
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict):
                t = item.get("@type")
                if isinstance(t, list):
                    page.json_ld_types.extend(t)
                elif t:
                    page.json_ld_types.append(t)
                if t and "FAQPage" in (t if isinstance(t, list) else [t]):
                    page.has_faq_markup = True

    body_text = soup.get_text(" ", strip=True)
    page.has_faq_text = bool(FAQ_KEYWORDS.search(body_text)) or "?" in body_text and len(
        soup.find_all(["h3", "h4", "summary"])
    ) >= 3


async def render_and_diff(page: PageData, browser) -> None:
    """Renderizza la pagina con un browser headless e confronta il testo visibile
    con il testo presente nell'HTML grezzo, per trovare contenuto nascosto via CSS
    (es. accordion orfani, blocchi duplicati mai collegati a un trigger)."""
    ctx = await browser.new_context(user_agent=USER_AGENT)
    pw_page = await ctx.new_page()
    try:
        await pw_page.goto(page.url, timeout=20000, wait_until="networkidle")
        page.rendered_text = await pw_page.inner_text("body")

        hidden = await pw_page.evaluate(
            """
            () => {
                const results = [];
                const nodes = document.querySelectorAll('body *');
                for (const el of nodes) {
                    if (el.children.length > 0) continue;
                    const text = (el.textContent || '').trim();
                    if (text.length < 40) continue;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') {
                        results.push(text.slice(0, 160));
                    }
                }
                return results.slice(0, 20);
            }
            """
        )
        page.hidden_text_blocks = hidden
    except Exception as exc:
        page.error = f"rendering fallito: {exc}"
    finally:
        await ctx.close()


async def analyze_page(client: httpx.AsyncClient, browser, url: str, lastmod: Optional[str]) -> PageData:
    page = PageData(url=url, lastmod=lastmod)
    status, html = await fetch_text(client, url)
    page.status_code = status
    page.html = html
    if not status or status >= 400:
        page.error = f"HTTP {status}"
        return page
    parse_static_html(page)
    if browser is not None:
        await render_and_diff(page, browser)
    return page


def check_crawl(robots: dict, has_sitemap: bool, has_llms_txt: bool) -> Category:
    cat = Category("crawl", "Crawlability tecnica", "ti-world")
    cat.checks.append(Check("sitemap", "Sitemap trovata e leggibile", has_sitemap,
                             "Nessuna sitemap.xml raggiungibile" if not has_sitemap else ""))
    cat.checks.append(Check("robots_present", "robots.txt presente", robots["present"]))
    cat.checks.append(Check("no_disallow_all", "Nessun blocco totale ai crawler", not robots["disallow_all"],
                             "Disallow: / per tutti i bot" if robots["disallow_all"] else ""))
    cat.checks.append(Check("no_ai_block", "Bot AI non bloccati esplicitamente", not robots["blocks_ai_bots"],
                             "GPTBot/ClaudeBot/PerplexityBot risultano bloccati" if robots["blocks_ai_bots"] else ""))
    cat.checks.append(Check("content_signal", "Content-signal dichiarati esplicitamente (opzionale)",
                             robots["content_signal_set"],
                             "content-signal presente ma senza valori yes/no" if robots["content_signal_declared"] and not robots["content_signal_set"] else ""))
    cat.checks.append(Check("llms_txt", "File llms.txt presente (opzionale)", has_llms_txt))
    return cat


def check_meta(pages: list[PageData]) -> Category:
    cat = Category("meta", "Meta tag e markup", "ti-tags")
    valid = [p for p in pages if not p.error]
    titles = [p.title for p in valid if p.title]
    cat.checks.append(Check("title_present", "Title presente su tutte le pagine analizzate",
                             len(titles) == len(valid) and len(valid) > 0))
    cat.checks.append(Check("title_unique", "Title unici tra le pagine analizzate",
                             len(set(titles)) == len(titles) if titles else False))
    descs = [p.meta_description for p in valid if p.meta_description]
    cat.checks.append(Check("description_present", "Meta description presente",
                             len(descs) == len(valid) and len(valid) > 0))
    canon = [p for p in valid if p.canonical]
    cat.checks.append(Check("canonical_present", "Canonical presente", len(canon) == len(valid) and len(valid) > 0))
    og = [p for p in valid if p.og_tags.get("og:title") and p.og_tags.get("og:description")]
    cat.checks.append(Check("og_present", "Open Graph title+description presenti", len(og) == len(valid) and len(valid) > 0))
    return cat


def check_content(pages: list[PageData]) -> Category:
    cat = Category("content", "Struttura contenuti", "ti-file-text")
    valid = [p for p in pages if not p.error]
    single_h1 = [p for p in valid if p.h1_count == 1]
    cat.checks.append(Check("single_h1", "Un solo H1 per pagina", len(single_h1) == len(valid) and len(valid) > 0,
                             "Alcune pagine hanno 0 o piu' di un H1"))
    faq_pages = [p for p in valid if p.has_faq_text or p.has_faq_markup]
    cat.checks.append(Check("faq_present", "Almeno una pagina con FAQ in formato domanda/risposta",
                             len(faq_pages) > 0,
                             f"{len(faq_pages)}/{len(valid)} pagine con FAQ" if valid else ""))
    pages_with_hidden = [p for p in valid if p.hidden_text_blocks]
    cat.checks.append(Check("no_orphan_hidden_content", "Nessun blocco di testo nascosto/orfano rilevato",
                             len(pages_with_hidden) == 0,
                             f"{len(pages_with_hidden)} pagina/e con testo presente nell'HTML ma non visibile a schermo"
                             if pages_with_hidden else ""))
    thin = [p for p in valid if p.rendered_text and len(p.rendered_text) < 400]
    cat.checks.append(Check("not_too_thin", "Contenuto sufficientemente approfondito (non solo slogan)",
                             len(thin) < max(1, len(valid) // 2),
                             f"{len(thin)}/{len(valid)} pagine con meno di 400 caratteri di testo visibile"))
    return cat


def check_schema(pages: list[PageData]) -> Category:
    cat = Category("schema", "Dati strutturati", "ti-code")
    valid = [p for p in pages if not p.error]
    with_ld = [p for p in valid if p.json_ld_types]
    cat.checks.append(Check("jsonld_present", "JSON-LD presente su almeno una pagina", len(with_ld) > 0))
    all_types = {t for p in valid for t in p.json_ld_types}
    org_types = {"Organization", "LocalBusiness", "MedicalOrganization", "MedicalClinic", "Corporation"}
    cat.checks.append(Check("org_schema", "Tipo Organization/LocalBusiness presente",
                             bool(all_types & org_types)))
    faq_schema = any(p.has_faq_markup for p in valid)
    faq_text = any(p.has_faq_text for p in valid)
    cat.checks.append(Check("faqpage_schema", "FAQPage markup dove ci sono FAQ testuali",
                             faq_schema or not faq_text,
                             "FAQ testuali presenti ma senza markup FAQPage" if (faq_text and not faq_schema) else ""))
    review_types = {"Review", "AggregateRating"}
    cat.checks.append(Check("review_schema", "Review/AggregateRating presente (opzionale)",
                             bool(all_types & review_types)))
    return cat


def check_eeat(pages: list[PageData]) -> Category:
    cat = Category("eeat", "E-E-A-T", "ti-shield-check")
    valid = [p for p in pages if not p.error]
    texts = [p.rendered_text or p.html for p in valid]
    joined = " ".join(texts)
    cat.checks.append(Check("author_signal", "Autore o revisore dei contenuti indicato",
                             bool(AUTHOR_KEYWORDS.search(joined))))
    cat.checks.append(Check("credentials_signal", "Credenziali/qualifiche professionali menzionate",
                             bool(CREDENTIAL_KEYWORDS.search(joined))))
    cat.checks.append(Check("reviews_signal", "Recensioni o prove sociali presenti",
                             bool(REVIEW_KEYWORDS.search(joined))))
    return cat


def check_nap(pages: list[PageData]) -> Category:
    cat = Category("nap", "NAP e local", "ti-map-pin")
    valid = [p for p in pages if not p.error]
    texts = [p.rendered_text or p.html for p in valid]
    phones_per_page = [set(PHONE_RE.findall(t)) for t in texts]
    all_phones = set().union(*phones_per_page) if phones_per_page else set()
    cat.checks.append(Check("phone_present", "Numero di telefono individuato", len(all_phones) > 0))
    consistent = len(all_phones) <= 1 if all_phones else False
    cat.checks.append(Check("phone_consistent", "Numero di telefono coerente tra le pagine",
                             consistent, f"{len(all_phones)} numeri diversi trovati" if len(all_phones) > 1 else ""))
    joined = " ".join(texts)
    cat.checks.append(Check("hours_signal", "Orari di apertura pubblicati (opzionale)",
                             bool(HOURS_KEYWORDS.search(joined))))
    return cat


def check_freshness(pages: list[dict]) -> Category:
    cat = Category("fresh", "Freschezza contenuti", "ti-calendar-time")
    dated = [p for p in pages if p.get("lastmod")]
    cat.checks.append(Check("lastmod_present", "Date di ultima modifica dichiarate in sitemap", len(dated) > 0))
    if dated:
        years = []
        for p in dated:
            try:
                years.append(datetime.fromisoformat(p["lastmod"].replace("Z", "+00:00")))
            except Exception:
                continue
        if years:
            now = datetime.now(timezone.utc)
            recent = [y for y in years if (now - y).days < 365]
            cat.checks.append(Check("recently_updated", "Almeno meta' delle pagine aggiornate nell'ultimo anno",
                                     len(recent) >= max(1, len(years) // 2),
                                     f"{len(recent)}/{len(years)} pagine aggiornate negli ultimi 12 mesi"))
            spread_days = (max(years) - min(years)).days if len(years) > 1 else 0
            cat.checks.append(Check("homogeneous_updates", "Aggiornamento omogeneo tra le pagine",
                                     spread_days < 540,
                                     f"Scarto di {spread_days} giorni tra la pagina piu' vecchia e la piu' recente"))
    return cat


def build_issues(categories: list[Category]) -> list[dict]:
    issues = []
    for cat in categories:
        for chk in cat.checks:
            if not chk.passed:
                priority = "ALTA" if cat.key in ("schema", "content") and chk.key in (
                    "no_orphan_hidden_content", "jsonld_present", "org_schema") else "MEDIA"
                if chk.key in ("no_disallow_all", "no_ai_block"):
                    priority = "ALTA"
                issues.append({
                    "priority": priority,
                    "category": cat.name,
                    "title": chk.label,
                    "detail": chk.detail or "Controllo non superato.",
                })
    order = {"ALTA": 0, "MEDIA": 1, "BASSA": 2}
    issues.sort(key=lambda i: order.get(i["priority"], 1))
    return issues


async def run_analysis(start_url: str, render: bool = True, transport: Optional[httpx.AsyncBaseTransport] = None) -> dict:
    """transport e' usato solo nei test (httpx.MockTransport) per simulare la rete
    senza chiamate reali. In produzione resta None e si usa la rete vera."""
    origin = normalize_origin(start_url)
    client_kwargs = {"headers": {"User-Agent": USER_AGENT}, "trust_env": False, "mounts": {}}
    if transport is not None:
        client_kwargs = {"transport": transport, "headers": {"User-Agent": USER_AGENT}}
    async with httpx.AsyncClient(**client_kwargs) as client:
        robots_task = fetch_robots(client, origin)
        llms_task = fetch_llms_txt(client, origin)
        urls_task = discover_urls(client, start_url)
        robots, has_llms_txt, all_urls = await asyncio.gather(robots_task, llms_task, urls_task)

        has_sitemap = len(all_urls) > 0 and all_urls[0]["url"] != start_url or (
            len(all_urls) == 1 and all_urls[0]["url"] == start_url and start_url.endswith(".xml")
        )
        picked = pick_representative_urls(all_urls, start_url)

        browser = None
        playwright_ctx = None
        if render:
            try:
                from playwright.async_api import async_playwright
                playwright_ctx = await async_playwright().start()
                browser = await playwright_ctx.chromium.launch(args=["--no-sandbox"])
            except Exception:
                browser = None

        try:
            pages = await asyncio.gather(*[
                analyze_page(client, browser, u["url"], u["lastmod"]) for u in picked
            ])
        finally:
            if browser is not None:
                await browser.close()
            if playwright_ctx is not None:
                await playwright_ctx.stop()

    categories = [
        check_crawl(robots, has_sitemap or len(all_urls) > 1, has_llms_txt),
        check_meta(pages),
        check_content(pages),
        check_schema(pages),
        check_eeat(pages),
        check_nap(pages),
        check_freshness(all_urls),
    ]

    overall = round(sum(c.score for c in categories) / len(categories)) if categories else 0
    issues = build_issues(categories)

    return {
        "url": start_url,
        "overall_score": overall,
        "pages_analyzed": [
            {"url": p.url, "status": p.status_code, "error": p.error} for p in pages
        ],
        "categories": [
            {
                "key": c.key,
                "name": c.name,
                "icon": c.icon,
                "score": c.score,
                "checks": [
                    {"label": chk.label, "passed": chk.passed, "detail": chk.detail}
                    for chk in c.checks
                ],
            }
            for c in categories
        ],
        "issues": issues,
    }
