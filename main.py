"""Public lead monitor; no customer contact or automated bids."""

import argparse
import hashlib
import json
import math
import os
import re
import smtplib
import ssl
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
LISTING = "https://handyhand.dk/platform/opgaver"
ZONE = ZoneInfo("Europe/Copenhagen")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
# "-maling" and "maler<job>" may be part of a compound; the verb forms only take known
# prefixes, so that e.g. "normale" and "maleri" do not match.
KEYWORDS = re.compile(
    r"\b(?:\w*maling(?:en|er|erne)?|\w*maler(?:arbejde|opgave|firma|hjælp|mester|svend)\w*|"
    r"(?:om|op|over|sprøjte)?(?:male(?:s|t|de)?|maler(?:en|e|ne)?)|"
    r"(?:fuld)?spart(?:el|le|ling)|tapet(?:et|sering|sere)?|filt(?:en|ning)?|væv(?:et)?)\b", re.I
)
SURFACES = re.compile(r"\b(?:vægge?(?:ne|n)?|loft(?:et|er|erne)?)\b", re.I)
LARGE = re.compile(r"\b(hele (?:huset|ejendommen|lejligheden)|totalrenovering|facade|nybyggeri|større projekt)\b", re.I)


@dataclass
class Lead:
    source_id: str
    title: str
    description: str
    location: str
    budget: str
    age_minutes: int | None
    bids: int | None
    status: str
    url: str


def in_window(now=None):
    now = now or datetime.now(ZONE)
    if now.tzinfo is None:
        raise ValueError("Timezone-aware datetime required")
    return 8 <= now.astimezone(ZONE).hour < 21


def parse_age(text):
    text = text.strip().lower()
    match = re.fullmatch(r"(\d+)\s*(min(?:ut(?:ter)?)?\.?|time(?:r)?|t\.?|dag(?:e)?)\s+siden", text)
    if not match:
        return None
    number, unit = match.groups()
    return int(number) * (1 if unit.startswith("min") else 60 if unit.startswith(("time", "t.")) else 1440)


def parse_bids(text):
    match = re.fullmatch(r"\s*(\d+)\s+bud\s*", text, re.I)
    return int(match.group(1)) if match else None


def parse_budget(text):
    match = re.fullmatch(r"\s*(\d{1,3}(?:[.\s\u00a0]\d{3})*|\d+)\s*kr\.?\s*", text, re.I)
    return int(re.sub(r"\D", "", match.group(1))) if match else None


def locality(location):
    match = re.fullmatch(r"\s*([^,\d]+?)(?:\s*,\s*\d{4})?\s*", location)
    return " ".join(match.group(1).casefold().split()) if match else None


def location_estimate(location, config):
    name = locality(location)
    if name == "nordsjælland":
        return None, True
    point = config["places"].get(name)
    if point is None:
        return None
    lat1, lon1 = map(math.radians, config["origin"])
    lat2, lon2 = map(math.radians, point)
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    distance = 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0, 1 - a)))
    return distance, name in config["north_zealand"]


def in_area(location, config):
    estimate = location_estimate(location, config)
    return estimate is not None and (estimate[1] or estimate[0] <= config["max_distance_km"])


def assess(lead, config):
    text = f"{lead.title} {lead.description}"
    facebook = lead.source_id.startswith("facebook:")
    if (lead.age_minutes is None or lead.age_minutes > config["max_age_minutes"]
            or not KEYWORDS.search(text)):
        return None
    if facebook:
        if lead.location != "Ukendt":
            estimate = location_estimate(lead.location, config)
            if estimate is None or (estimate[0] is not None and estimate[0] > config["max_distance_km"]):
                return None
    elif lead.status.strip().upper() != "ÅBEN" or not in_area(lead.location, config) or LARGE.search(text):
        return None
    score = 45
    reasons = (["malerrelateret opslag", "lokation ukendt" if lead.location == "Ukendt" else "sted i søgeområdet"]
               if facebook else ["maleropgave i søgeområdet"])
    if lead.age_minutes < 120:
        score += 25
        reasons.append("under 2 timer gammel")
    if lead.bids is not None and lead.bids <= 3:
        score += 25
        reasons.append("højst 3 bud")
    elif lead.bids is None:
        reasons.append("antal bud ukendt")
    else:
        reasons.append("mere end 3 bud")
    if parse_budget(lead.budget) is not None:
        score += 5
        reasons.append("budget oplyst")
    return score, reasons


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"\w+", text))


def fingerprints(lead):
    source = f"source:{normalize(lead.source_id)}"
    location = locality(lead.location) or normalize(lead.location)
    content = f"content:{normalize(lead.title)}|{location}|{normalize(lead.description)}"
    values = [source, content]
    if len(normalize(lead.description)) >= 40 and lead.location != "Ukendt":
        values.append(f"body:{location}|{normalize(lead.description)}")
    return {hashlib.sha256(value.encode("utf-8")).hexdigest() for value in values}


def redact(text):
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[e-mail fjernet]", text)
    return re.sub(r"(?<!\w)(?:\+45[\s.-]*)?(?:\d[\s.-]*){8}(?!\w)", "[telefon fjernet]", text)


def email_for(lead, assessment, config):
    score, reasons = assessment
    estimate = location_estimate(lead.location, config)
    if estimate is None or estimate[0] is None:
        distance = "afstand ukendt"
    else:
        distance = f"ca. {round(estimate[0])} km i luftlinje mellem stedernes referencepunkter"
    msg = EmailMessage()
    msg["Subject"] = f"Nyt malerlead: {redact(lead.title)[:120]}"
    msg.set_content(
        f"Titel: {redact(lead.title)}\n"
        f"Beskrivelse: {redact(lead.description)[:600] or 'Ukendt'}\n"
        f"Lokation: {redact(lead.location)} ({distance}; ikke køreafstand)\n"
        f"Budget: {lead.budget or 'Ukendt'}\n"
        f"Alder: {lead.age_minutes} minutter\n"
        f"Bud: {lead.bids if lead.bids is not None else 'Ukendt'}\n"
        f"Score: {score}/100 – {', '.join(reasons)}\n"
        f"Link: {lead.url}\n"
    )
    return msg


class SMTPConfigurationError(Exception):
    pass


class CollectionError(Exception):
    pass


def deliver_email(msg):
    required = ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_TO")
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        raise SMTPConfigurationError("Manglende SMTP-indstillinger: " + ", ".join(missing))
    msg["From"] = os.environ["SMTP_FROM"]
    msg["To"] = os.environ["SMTP_TO"]
    port = int(os.environ.get("SMTP_PORT") or "465")
    if port == 587:
        connection = smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=30)
    else:
        connection = smtplib.SMTP_SSL(os.environ["SMTP_HOST"], port, timeout=30,
                                      context=ssl.create_default_context())
    with connection as smtp:
        if port == 587:
            smtp.starttls(context=ssl.create_default_context())
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)


def send_email(lead, assessment, config):
    deliver_email(email_for(lead, assessment, config))


def send_test_email():
    msg = EmailMessage()
    msg["Subject"] = "Testmail fra Bugtens Maler leadmonitor"
    msg.set_content("Dette er en test af e-mailopsætningen. Der er ikke fundet eller kontaktet en kunde.")
    deliver_email(msg)


def load_seen(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or any(not isinstance(item, str) or not HASH_RE.fullmatch(item) for item in data):
        raise ValueError("Invalid seen state")
    return set(data)


def save_seen(path, seen):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(sorted(seen), indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def process(leads, config, seen, dry_run, state_path, *, report_ids=False):
    counts = {"examined": 0, "eligible": 0, "duplicates": 0, "sent": 0}
    for lead in leads:
        counts["examined"] += 1
        result = assess(lead, config)
        if report_ids:
            print(f"Dry-run opgave {lead.source_id}: {'egnet' if result is not None else 'ikke egnet'}.")
        if result is None:
            continue
        ids = fingerprints(lead)
        if ids & seen:
            counts["duplicates"] += 1
            continue
        counts["eligible"] += 1
        if not dry_run:
            send_email(lead, result, config)
            seen.update(ids)
            save_seen(state_path, seen)
            counts["sent"] += 1
        else:
            # Suppress duplicates within a dry run without persisting the simulation.
            seen.update(ids)
    return counts


def facebook_age(text, now):
    text = " ".join(text.casefold().split())
    relative = re.fullmatch(r"(\d+)\s*(min\.?|minutter?|t\.?|timer?|d\.?|dage?)(?:\s+siden)?", text)
    if relative:
        number, unit = relative.groups()
        return int(number) * (1 if unit.startswith("min") else 60 if unit.startswith("t") else 1440)
    months = ("januar", "februar", "marts", "april", "maj", "juni",
              "juli", "august", "september", "oktober", "november", "december")
    absolute = re.search(r"(\d{1,2})\.\s+(" + "|".join(months) +
                         r")\s+(\d{4})\s+kl\.?\s*(\d{1,2})[.:](\d{2})", text)
    if absolute:
        day, month, year, hour, minute = absolute.groups()
        posted = datetime(int(year), months.index(month) + 1, int(day), int(hour), int(minute), tzinfo=ZONE)
        age = (now.timestamp() - posted.timestamp()) / 60
        return int(age) if age >= 0 else None
    return None


def facebook_location(text, config):
    matches = []
    for place in sorted([*config["places"], "nordsjælland"], key=len, reverse=True):
        for match in re.finditer(r"(?<!\w)" + re.escape(place) + r"(?!\w)", text, re.I):
            if not any(match.start() < end and start < match.end() for start, end, _ in matches):
                matches.append((match.start(), match.end(), place))
    places = {name for _, _, name in matches}
    for place in sorted(places):
        estimate = location_estimate(place, config)
        if estimate and estimate[0] is not None and estimate[0] > config["max_distance_km"]:
            return place.capitalize()
    return next(iter(places)).capitalize() if len(places) == 1 else "Ukendt"


def facebook_leads(items, config, now):
    leads = []
    seen_ids = set()
    for item in items:
        url = urlparse(item["url"])
        match = re.fullmatch(r"/groups/haandvaerkertilbud/posts/(\d+)/?", url.path)
        if (url.scheme != "https" or url.netloc != "www.facebook.com" or not match
                or item["shared"] or not item["body"]):
            continue
        post_id = match.group(1)
        age = facebook_age(item["age"], now)
        if post_id in seen_ids or age is None:
            continue
        seen_ids.add(post_id)
        body = item["body"].strip()
        if not KEYWORDS.search(body):
            continue
        budget = re.search(r"\bbudget\s*[:\-]?\s*(\d[\d.\s\u00a0]*\s*kr\.?)(?!\w)", body, re.I)
        bids = re.search(r"\b(\d+)\s+bud\b", body, re.I)
        leads.append(Lead("facebook:" + post_id, "Malerrelateret Facebook-opslag", body,
                          facebook_location(body, config), budget.group(1).strip() if budget else "",
                          age, int(bids.group(1)) if bids else None, "Ukendt",
                          f"https://www.facebook.com/groups/haandvaerkertilbud/posts/{post_id}/"))
    return leads


def facebook_items(page, limit):
    return page.evaluate("""limit => [...document.querySelectorAll('[role="article"]')]
      .filter(e => !e.parentElement.closest('[role="article"]'))
      .map(e => {
        const links = [...e.querySelectorAll('a[href]')].filter(a =>
          a.closest('[role="article"]') === e &&
          /^\\/groups\\/haandvaerkertilbud\\/posts\\/\\d+\\/?$/.test(a.pathname) &&
          !new URL(a.href).searchParams.has('comment_id'));
        const messages = [...e.querySelectorAll('[data-ad-rendering-role="story_message"]')]
          .filter(x => x.closest('[role="article"]') === e);
        const link = links[0];
        const body = messages[0]?.innerText || '';
        const header = body ? e.innerText.split(body, 1)[0] : '';
        return {url: link?.href || '', age: link?.getAttribute('aria-label') || link?.innerText || '',
          body, shared: messages.length !== 1 ||
          /\\b(?:har delt|delte|shared)\\b/i.test(header)};
      }).filter(item => item.url).slice(0, limit)""", limit)


def collect_facebook(config):
    from playwright.sync_api import Error as PlaywrightError, sync_playwright

    stage = "start"
    try:
        if not in_window():
            return []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.route("**/*", lambda route: route.continue_() if in_window() else route.abort())
                stage = "åbning af siden"
                page.goto(config["facebook_group_url"], wait_until="domcontentloaded", timeout=20000)
                close = page.get_by_role("button", name=re.compile(r"^(?:Luk|Close)$", re.I))
                if close.count() and close.first.is_visible():
                    close.first.click(timeout=1500)
                stage = "indlæsning af offentlige opslag"
                page.locator('[role="article"] a[href*="/groups/haandvaerkertilbud/posts/"]').first.wait_for(timeout=8000)
                stage = "læsning af offentlige opslag"
                items = {}
                limit = min(10, config["facebook_max_posts"])
                for step in range(4):
                    if not in_window():
                        break
                    for item in facebook_items(page, limit):
                        parsed = urlparse(item["url"])
                        match = re.fullmatch(r"/groups/haandvaerkertilbud/posts/(\d+)/?", parsed.path)
                        if match and parsed.scheme == "https" and parsed.netloc == "www.facebook.com":
                            items.setdefault(match.group(1), item)
                    if len(items) >= limit:
                        break
                    if step < 3:
                        page.mouse.wheel(0, 1800)
                        page.wait_for_timeout(700)
                print(f"Facebook: {len(items)} synlige opslag undersøgt.")
                return facebook_leads(list(items.values())[:limit], config, datetime.now(ZONE))
            finally:
                browser.close()
    except (PlaywrightError, ValueError, KeyError, TypeError) as exc:
        print(f"Facebook kunne ikke læses offentligt ved {stage} ({type(exc).__name__}); "
              "fortsætter med Handyhand.", file=sys.stderr)
        return []


def apply_distance_filter(page):
    timeout = 8000
    decline = page.locator("#CybotCookiebotDialogBodyButtonDecline")
    if decline.is_visible():
        decline.click(timeout=timeout)
    control = page.locator('button[data-section="location"]')
    control.click(timeout=timeout)
    page.get_by_placeholder("Søg efter en by").fill("Greve", timeout=timeout)
    page.get_by_role("button", name="Greve, Danmark", exact=True).click(timeout=timeout)
    slider = page.get_by_role("slider", name="Afstand")
    if slider.get_attribute("aria-valuetext", timeout=timeout) != "50 km":
        raise CollectionError("Unexpected Handyhand distance filter")
    slider.press("ArrowRight", timeout=timeout)
    if slider.get_attribute("aria-valuetext", timeout=timeout) != "75 km":
        raise CollectionError("Unexpected Handyhand distance filter")
    page.evaluate("""() => {
        const list = document.querySelector('app-task-list');
        if (!list) throw new Error('Task list unavailable');
        window.__leadMonitorListUpdated = false;
        window.__leadMonitorObserver = new MutationObserver(records => {
            if (records.some(record => record.target instanceof Element
                && record.target.classList.contains('task_list')
                && [...record.addedNodes].some(node => node instanceof Element
                    && node.matches('app-task-card')))) {
                window.__leadMonitorListUpdated = true;
            }
        });
        window.__leadMonitorObserver.observe(list, {childList: true, subtree: true});
    }""")
    page.get_by_role("button", name=re.compile(r"^Vis(?:\s+[\d.,+]+)?\s+opgaver?$")).click(timeout=timeout)
    control.filter(has_text="75 km fra Greve").wait_for(timeout=timeout)
    page.wait_for_function("() => window.__leadMonitorListUpdated === true", timeout=timeout)
    page.evaluate("() => window.__leadMonitorObserver.disconnect()")


def load_more(page, limit):
    from playwright.sync_api import Error as PlaywrightError

    cards = page.locator("app-task-card")
    button = page.get_by_role("button", name="Indlæs flere opgaver")
    failures = 0
    while 0 < (count := cards.count()) < limit and button.count() and failures < 4 and in_window():
        try:
            # The cookie banner covers the button; dispatching avoids having to give consent.
            button.first.dispatch_event("click", timeout=5000)
            # A click before the page has hydrated is ignored, so retry.
            cards.nth(count).wait_for(state="attached", timeout=5000)
        except PlaywrightError:
            failures += 1
    if failures == 4:
        print("Flere opgavekort kunne ikke indlæses; fortsætter med de viste.", file=sys.stderr)
    print(f"Opgavekort indlæst: {cards.count()}.")


def collect(config):
    from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright

    def gate(route):
        if in_window():
            route.continue_()
        else:
            route.abort()

    def open_listing(browser):
        page = browser.new_page()
        page.route("**/*", gate)
        page.goto(LISTING, wait_until="domcontentloaded", timeout=45000)
        page.locator("app-task-card a.task-item").first.wait_for(timeout=30000)
        return page

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        stage = "åbning af opgavelisten"
        try:
            if not in_window():
                return []
            page = open_listing(browser)
            try:
                apply_distance_filter(page)
            except (PlaywrightError, CollectionError):
                print("Handyhands afstandsfilter kunne ikke anvendes; bruger den offentlige standardliste.",
                      file=sys.stderr)
                page.close()
                if not in_window():
                    return []
                stage = "åbning af den offentlige standardliste"
                page = open_listing(browser)
            load_more(page, config["max_cards"])
            cards = page.locator("app-task-card")
            count = min(cards.count(), config["max_cards"])
            if not count:
                raise RuntimeError("Handyhand listing structure unavailable")
            candidates = []
            for i in range(count):
                card = cards.nth(i)
                item = card.evaluate("""e => {
                    const a = e.querySelector('a.task-item');
                    const loc = e.querySelector('ui-icon[name="location-05"]')?.parentElement?.querySelector('span');
                    const spans = [...e.querySelectorAll('span')].map(s => s.innerText.trim());
                    return {id:e.getAttribute('data-task-id'), url:a?.href,
                      title:e.querySelector('.title')?.innerText.trim(), location:loc?.innerText.trim(),
                      budget:e.querySelector('.budget')?.innerText.trim() || '',
                      age:e.querySelector('.time-ago')?.innerText.trim() || '',
                      bids:spans.find(s => /^\\d+\\s+bud$/i.test(s)) || ''};
                }""")
                if (not item["id"] or not item["id"].isdigit() or not item["url"]
                        or urlparse(item["url"]).netloc != "handyhand.dk"
                        or not re.fullmatch(r"/platform/opgaver/[^/]+/" + item["id"], urlparse(item["url"]).path)
                        or not item["title"] or not item["location"] or not item["age"]):
                    raise RuntimeError("Unexpected Handyhand card structure")
                age = parse_age(item["age"])
                if (in_area(item["location"], config)
                        and (KEYWORDS.search(item["title"]) or SURFACES.search(item["title"])) and age is not None
                        and age <= config["max_age_minutes"]):
                    candidates.append(item)
            candidates.sort(key=lambda item: (bool(KEYWORDS.search(item["title"])), int(item["id"])),
                            reverse=True)
            leads = []
            for item in candidates[:config["max_details"]]:
                if not in_window():
                    break
                stage = "indlæsning af opgavedetaljer"
                page.goto(item["url"], wait_until="domcontentloaded", timeout=45000)
                page.locator(".task_status_bar .active").first.wait_for(timeout=30000)
                if urlparse(page.url).path != urlparse(item["url"]).path:
                    raise RuntimeError("Unexpected Handyhand detail redirect")
                detail = page.evaluate("""() => ({
                    status: document.querySelector('.task_status_bar .active')?.innerText.trim(),
                    title: document.querySelector('h1')?.innerText.trim(),
                    description: [...document.querySelectorAll('app-task-description-images .description p:not(.dueDate)')]
                        .map(p => p.innerText.trim()).filter(Boolean).join('\\n'),
                    location: document.querySelector('app-task-details .loc_details p.details_body')?.innerText.trim()
                })""")
                if not all(detail.get(key) for key in ("status", "title", "description", "location")):
                    raise RuntimeError("Handyhand detail structure unavailable")
                current = page.locator(f'app-task-card[data-task-id="{item["id"]}"]')
                bids = parse_bids(item["bids"])
                if current.count() == 1:
                    bid_texts = current.locator("span").all_inner_texts()
                    fresh_bids = next((value for value in (parse_bids(text) for text in bid_texts)
                                       if value is not None), None)
                    if fresh_bids is not None:
                        bids = fresh_bids
                leads.append(Lead("handyhand:" + item["id"], detail["title"], detail["description"],
                                  detail["location"], item["budget"], parse_age(item["age"]),
                                  bids, detail["status"], item["url"]))
            return leads
        except PlaywrightTimeoutError as exc:
            raise CollectionError(f"Kilden svarede ikke ved {stage}.") from exc
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--test-email", action="store_true")
    args = parser.parse_args()
    if args.test_email:
        send_test_email()
        print("Testmail sendt.")
        return
    if not in_window():
        print("Uden for tidsvinduet i Europe/Copenhagen; ingen data hentet.")
        return
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    seen_path = ROOT / "seen.json"
    seen = load_seen(seen_path)
    dry_run = args.dry_run or os.environ.get("EMAILS_ENABLED", "").lower() != "true"
    leads = collect(config)
    if config["facebook_enabled"]:
        leads.extend(collect_facebook(config))
    counts = process(leads, config, seen, dry_run, seen_path, report_ids=args.dry_run)
    print(f"Dry-run: {dry_run}; detaljer undersøgt: {counts['examined']}; "
          f"egnede: {counts['eligible']}; dubletter: {counts['duplicates']}; sendt: {counts['sent']}.")


if __name__ == "__main__":
    try:
        main()
    except (SMTPConfigurationError, CollectionError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        # Exceptions from browser and SMTP libraries can include sensitive source data.
        print(f"Overvågning fejlede ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
