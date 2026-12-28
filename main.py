"""Public Handyhand lead monitor; no customer contact or automated bids."""

import argparse
import hashlib
import json
import os
import re
import smtplib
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
KEYWORDS = re.compile(r"\b(mal(?:ing|er|es|e)|spart(?:el|le|ling)|tapet(?:sering|sere)?|filt|væv)\b", re.I)
LARGE = re.compile(r"\b(hele (?:huset|ejendommen|lejligheden)|totalrenovering|facade|nybyggeri|større projekt)\b", re.I)
SMALL = re.compile(r"\b(lille|mindre|enkelt(?:e)?|en væg|et rum|ét rum|et loft|en dør|en karm)\b", re.I)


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


def local_verified(location):
    # Only the city of Greve is currently verified to lie within the requested radius.
    return bool(re.fullmatch(r"\s*Greve(?:\s*,\s*2670)?\s*", location, re.I))


def is_small(text, limit):
    if LARGE.search(text):
        return False
    areas = re.findall(r"\b(\d+(?:[,.]\d+)?)\s*(?:m²|m2|kvm|kvadratmeter)(?!\w)", text, re.I)
    if areas:
        return all(float(area.replace(",", ".")) <= limit for area in areas)
    return bool(SMALL.search(text))


def assess(lead, config):
    text = f"{lead.title} {lead.description}"
    if (lead.status.strip().upper() != "ÅBEN" or not local_verified(lead.location)
            or lead.age_minutes is None or lead.age_minutes > config["max_age_minutes"]
            or not KEYWORDS.search(text) or not is_small(text, config["max_area_m2"])):
        return None
    budget = parse_budget(lead.budget)
    if budget is not None and budget > config["max_budget_dkk"]:
        return None
    score = 50
    reasons = ["maleropgave i Greve", "lille omfang angivet"]
    if lead.age_minutes < 120:
        score += 25
        reasons.append("under 2 timer gammel")
    if lead.bids is not None and lead.bids <= 3:
        score += 25
        reasons.append("højst 3 bud")
    return score, reasons


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"\w+", text))


def fingerprints(lead):
    source = f"source:{normalize(lead.source_id)}"
    location = "greve" if local_verified(lead.location) else normalize(lead.location)
    content = f"content:{normalize(lead.title)}|{location}|{normalize(lead.description)}"
    return {hashlib.sha256(value.encode("utf-8")).hexdigest() for value in (source, content)}


def redact(text):
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[e-mail fjernet]", text)
    return re.sub(r"(?<!\w)(?:\+45[\s.-]*)?(?:\d[\s.-]*){8}(?!\w)", "[telefon fjernet]", text)


def email_for(lead, assessment):
    score, reasons = assessment
    msg = EmailMessage()
    msg["Subject"] = f"Nyt malerlead: {redact(lead.title)[:120]}"
    msg.set_content(
        f"Titel: {redact(lead.title)}\n"
        f"Beskrivelse: {redact(lead.description)[:600] or 'Ukendt'}\n"
        f"Sted: {redact(lead.location)} (afstand i km ukendt)\n"
        f"Budget: {lead.budget or 'Ukendt'}\n"
        f"Alder: {lead.age_minutes} minutter\n"
        f"Bud: {lead.bids if lead.bids is not None else 'Ukendt'}\n"
        f"Score: {score}/100 – {', '.join(reasons)}\n"
        f"Link: {lead.url}\n"
    )
    return msg


def send_email(lead, assessment):
    required = ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_TO")
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        raise RuntimeError("Missing SMTP settings: " + ", ".join(missing))
    msg = email_for(lead, assessment)
    msg["From"] = os.environ["SMTP_FROM"]
    msg["To"] = os.environ["SMTP_TO"]
    with smtplib.SMTP_SSL(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "465")), timeout=30) as smtp:
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)


def load_seen(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or any(not isinstance(item, str) or not HASH_RE.fullmatch(item) for item in data):
        raise ValueError("Invalid seen state")
    return set(data)


def save_seen(path, seen):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(sorted(seen), indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def process(leads, config, seen, dry_run, state_path):
    counts = {"examined": 0, "eligible": 0, "duplicates": 0, "sent": 0}
    for lead in leads:
        counts["examined"] += 1
        result = assess(lead, config)
        if result is None:
            continue
        ids = fingerprints(lead)
        if ids & seen:
            counts["duplicates"] += 1
            continue
        counts["eligible"] += 1
        if not dry_run:
            send_email(lead, result)
            seen.update(ids)
            save_seen(state_path, seen)
            counts["sent"] += 1
        else:
            # Suppress duplicates within a dry run without persisting the simulation.
            seen.update(ids)
    return counts


def collect(config):
    from playwright.sync_api import sync_playwright

    def gate(route):
        if in_window():
            route.continue_()
        else:
            route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.route("**/*", gate)
            if not in_window():
                return []
            page.goto(LISTING, wait_until="domcontentloaded", timeout=45000)
            page.locator("app-task-card a.task-item").first.wait_for(timeout=30000)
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
                if (item["title"] and item["location"] and local_verified(item["location"])
                        and KEYWORDS.search(item["title"]) and age is not None
                        and age <= config["max_age_minutes"]):
                    candidates.append(item)
            candidates.sort(key=lambda item: int(item["id"]), reverse=True)
            leads = []
            for item in candidates[:config["max_details"]]:
                if not in_window():
                    break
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
                bids = None
                if current.count() == 1:
                    bid_texts = current.locator("span").all_inner_texts()
                    bids = next((value for value in (parse_bids(text) for text in bid_texts)
                                 if value is not None), None)
                leads.append(Lead("handyhand:" + item["id"], detail["title"], detail["description"],
                                  detail["location"], item["budget"], parse_age(item["age"]),
                                  bids, detail["status"], item["url"]))
            return leads
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not in_window():
        print("Uden for tidsvinduet i Europe/Copenhagen; ingen data hentet.")
        return
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    seen_path = ROOT / "seen.json"
    seen = load_seen(seen_path)
    dry_run = args.dry_run or os.environ.get("EMAILS_ENABLED", "").lower() != "true"
    counts = process(collect(config), config, seen, dry_run, seen_path)
    print(f"Dry-run: {dry_run}; detaljer undersøgt: {counts['examined']}; "
          f"egnede: {counts['eligible']}; dubletter: {counts['duplicates']}; sendt: {counts['sent']}.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Exceptions from browser and SMTP libraries can include sensitive source data.
        print(f"Overvågning fejlede ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
