#!/usr/bin/env python3
"""Generate a large, entirely fictional JSON Lines file to demo jsonl_search.

Every person, address, phone number and order is made up:
  * email addresses use the reserved example.com/.org/.net domains (RFC 2606);
  * phone numbers use the 06-00 block, which is not issued to subscribers;
  * customer numbers and document numbers are random strings.

The output is the same for the same --seed, and deliberately contains what
real exports contain: nested objects, arrays, numbers and booleans, names in
several scripts, dates and phone numbers in mixed notations, CRLF lines, a
byte order mark, a few broken and Windows-1252 lines, very long values, and a
field that only appears near the end of the file.

Usage:
    python demo/make_demo_data.py                       # 250,000 records -> demo/demo_customers.jsonl
    python demo/make_demo_data.py --records 2000000     # about 1.5 GB
    python demo/make_demo_data.py --out C:\\tmp\\big.jsonl --seed 7
"""

import argparse
import json
import random
import sys
import time
from pathlib import Path

FIRST_NAMES = [
    "Anna", "Bram", "Chloé", "Daan", "Emma", "Finn", "Gül", "Hugo", "Iris", "Jesse",
    "Kees", "Lotte", "Mila", "Noah", "Olivia", "Pieter", "Quinten", "Roos", "Sem", "Tess",
    "Ümit", "Vera", "Wout", "Xander", "Yara", "Zoë", "José", "Søren", "Zoltán", "Łukasz",
    "Иван", "Ольга", "Γιώργος", "Ελένη", "陽翔", "さくら", "محمد", "فاطمة", "Ngozi", "Aiyana",
]
LAST_NAMES = [
    "de Vries", "Jansen", "van den Berg", "Bakker", "Visser", "Smit", "Meijer", "de Boer",
    "Mulder", "de Groot", "Bos", "Vos", "Peters", "Hendriks", "van Leeuwen", "Dekker",
    "Brouwer", "de Wit", "Dijkstra", "Smits", "Müller", "García", "Nowak", "Øvergaard",
    "Petrov", "Παπαδόπουλος", "佐藤", "Haddad", "Okafor", "O'Brien",
]
CITIES = [
    ("Amsterdam", "NL"), ("Rotterdam", "NL"), ("Utrecht", "NL"), ("Den Haag", "NL"),
    ("Groningen", "NL"), ("Maastricht", "NL"), ("’s-Hertogenbosch", "NL"), ("Zwolle", "NL"),
    ("Antwerpen", "BE"), ("Liège", "BE"), ("Köln", "DE"), ("München", "DE"),
    ("Kraków", "PL"), ("Αθήνα", "GR"), ("Москва", "RU"), ("東京", "JP"), ("Lisboa", "PT"),
]
STREETS = ["Hoofdstraat", "Kerkstraat", "Dorpsstraat", "Stationsweg", "Molenweg", "Schoolstraat",
           "Lindelaan", "Julianastraat", "Beatrixlaan", "Marktplein", "Rue de la Paix", "Hauptstraße"]
TAGS = ["vip", "newsletter", "beta", "b2b", "churn-risk", "loyal", "student", "senior", "prepaid"]
PRODUCTS = [("SIM-ONLY-10", 10.0), ("SIM-ONLY-25", 17.5), ("PHONE-BASIC", 149.0),
            ("PHONE-PRO", 899.0), ("ROUTER", 79.95), ("TV-BOX", 49.0), ("INSURANCE", 6.5)]
STATUSES = ["active", "active", "active", "suspended", "closed", "pending"]
MAIL_DOMAINS = ["example.com", "example.org", "example.net"]


def fake_phone(rng: random.Random) -> str:
    """A number from the unissued 06-00 block, in one of several notations."""
    d = f"00{rng.randrange(10**6):06d}"                  # the 8 digits after "06"
    return rng.choice([
        f"06{d}",
        f"06-{d}",
        f"06 {d[0:2]} {d[2:4]} {d[4:6]} {d[6:8]}",
        f"+316{d}",
        f"+31 (0)6 {d}",
        f"00316{d}",
    ])


def fake_date(rng: random.Random, start_year: int, end_year: int) -> tuple[str, str]:
    """(ISO date, the same date in a mixed notation)."""
    y, m, d = rng.randint(start_year, end_year), rng.randint(1, 12), rng.randint(1, 28)
    iso = f"{y}-{m:02d}-{d:02d}"
    shown = rng.choice([iso, f"{d:02d}-{m:02d}-{y}", f"{d}/{m}/{y}", f"{y}{m:02d}{d:02d}", f"{d:02d}.{m:02d}.{y}"])
    return iso, shown


def make_record(rng: random.Random, n: int, total: int) -> dict:
    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    city, country = rng.choice(CITIES)
    _, birth = fake_date(rng, 1940, 2007)
    since, _ = fake_date(rng, 2005, 2026)
    local = f"{first}.{last}".lower().replace(" ", "").replace("'", "")
    if not local.isascii():
        local = f"customer{n}"
    rec = {
        "customer_id": f"CUST-{n:08d}",
        "FirstName": first,
        "LastName": last,
        "email": f"{local}{rng.randrange(1000)}@{rng.choice(MAIL_DOMAINS)}".replace("..", "."),
        "phone": fake_phone(rng),
        "birthdate": birth,
        "status": rng.choice(STATUSES),
        "customer_since": since,
        "address": {
            "street": f"{rng.choice(STREETS)} {rng.randint(1, 250)}",
            "zip": f"{rng.randint(1000, 9999)} {chr(65 + rng.randrange(26))}{chr(65 + rng.randrange(26))}",
            "city": city,
            "country": country,
        },
        "tags": rng.sample(TAGS, rng.randint(0, 3)),
        "orders": [
            {"sku": sku, "price": price, "qty": rng.randint(1, 3), "paid": rng.random() > 0.1}
            for sku, price in rng.sample(PRODUCTS, rng.randint(0, 3))
        ],
        "credit_score": rng.randint(300, 850),
        "marketing_opt_in": rng.random() > 0.6,
        "document_number": f"{chr(65 + rng.randrange(26))}{chr(65 + rng.randrange(26))}{rng.randrange(10**7):07d}",
    }
    if rng.random() < 0.05:
        rec["notes"] = rng.choice([
            "Klant belde over factuur [januari]; 50% korting toegezegd",
            "Prefers e-mail_contact only",
            "Verhuisd, oude adres: zie [/archive]",
        ])
    if rng.random() < 0.02:
        rec["company"] = {"name": f"{last} B.V.", "kvk": f"{rng.randrange(10**8):08d}"}
    if rng.random() < 0.001:
        rec["profile_photo"] = "data:image/png;base64," + "iVBORw0KGgo" * 200   # too long to index
    if n > total * 0.98:
        rec["loyalty_tier"] = rng.choice(["bronze", "silver", "gold"])          # appears only at the end
    return rec


def generate(out: Path, records: int, seed: int) -> dict:
    rng = random.Random(seed)
    stats = {"records": 0, "broken": 0, "cp1252": 0, "crlf": 0, "example": None}
    with open(out, "wb") as fh:
        fh.write(b"\xef\xbb\xbf")                                  # BOM, as Windows tools write it
        for n in range(1, records + 1):
            rec = make_record(rng, n, records)
            if stats["example"] is None and n >= min(records, 1234) and rec["orders"]:
                stats["example"] = rec                             # used for the suggested queries
            line = json.dumps(rec, ensure_ascii=False).encode("utf-8")
            r = rng.random()
            if r < 0.0002:
                fh.write(line[: len(line) // 2] + b"\n")             # truncated: unreadable on purpose
                stats["broken"] += 1
                continue
            if r < 0.0004:
                rec = {"customer_id": f"CUST-{n:08d}", "FirstName": "René", "LastName": "Leclère",
                       "city": "Liège", "note": "legacy system export"}
                line = json.dumps(rec, ensure_ascii=False).encode("cp1252")   # not UTF-8
                stats["cp1252"] += 1
            if rng.random() < 0.1:
                fh.write(line + b"\r\n")
                stats["crlf"] += 1
            else:
                fh.write(line + b"\n")
            stats["records"] += 1
            if n % 500 == 0 and rng.random() < 0.05:
                fh.write(b"\n")                                     # stray blank line
    return stats


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Generate fictional demo data for jsonl_search.")
    p.add_argument("--records", type=int, default=250_000, help="number of records (default 250,000)")
    p.add_argument("--out", type=Path, default=Path(__file__).with_name("demo_customers.jsonl"),
                   help="output file (default: demo/demo_customers.jsonl)")
    p.add_argument("--seed", type=int, default=42, help="random seed; the same seed gives the same file")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    args = p.parse_args(argv)
    if args.records < 1:
        p.error("--records must be at least 1")
    if args.out.exists() and not args.force:
        p.error(f"{args.out} exists; add --force to overwrite it")

    for stream in (sys.stdout, sys.stderr):      # Windows pipes default to cp1252
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    start = time.perf_counter()
    stats = generate(args.out, args.records, args.seed)
    size = args.out.stat().st_size
    print(f"Wrote {stats['records']:,} records ({size / 1_048_576:,.1f} MB) to {args.out} "
          f"in {time.perf_counter() - start:.1f}s")
    print(f"  includes {stats['broken']} broken line(s), {stats['cp1252']} Windows-1252 line(s), "
          f"{stats['crlf']:,} CRLF line(s), a byte order mark and a late 'loyalty_tier' field")
    ex = stats["example"] or {}
    digits = "".join(ch for ch in ex.get("phone", "") if ch.isdigit())
    print("\nTry:")
    print(f"  python jsonl_search.py {args.out}")
    suggestions = [
        "index", "info", "fields", "errors",
        "search lastname:muller",                       # finds Müller
        "search city:liege",                            # finds Liège, also in the Windows-1252 lines
        "search first:иван",                            # Cyrillic
        "search birthdate:1985 status:active",          # partial date + AND
        "find first:zo",                                # substring: Zoë, Zoltán
        "search sku:router paid:false",                 # inside the orders array
        "search loyaltytier:gold",                      # field that only appears at the end
        "count tags:vip",
    ]
    if ex:
        suggestions += [
            f"search any:{ex['customer_id']}",
            f"search phone:+316{digits[-8:]}",          # stored as {ex['phone']!r}
            f"search email:{ex['email'].upper()}",
            f"show {ex['customer_id']}",
        ]
    suggestions.append("export lastname:petrov --redact email,phone petrov.jsonl")
    for cmd in suggestions:
        print(f"    {cmd}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
