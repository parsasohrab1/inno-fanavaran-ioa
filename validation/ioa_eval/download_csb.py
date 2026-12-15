"""Download public CSB investigation narratives for IOA evaluation."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "validation" / "data" / "raw"
PROC = ROOT / "validation" / "data" / "processed"
UA = "Mozilla/5.0 (compatible; IOA-research/1.0; +https://github.com/parsasohrab1/inno-fanavaran-ioa)"


def fetch(url: str, retries: int = 3) -> bytes:
    last = None
    for i in range(retries):
        try:
            req = Request(url, headers={"User-Agent": UA})
            with urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last}")


def normalize(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def extract_record(html: bytes, meta: dict) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else meta["name"]
    lines = [re.sub(r"\s+", " ", l).strip() for l in soup.get_text("\n").splitlines()]
    lines = [l for l in lines if l]
    full = "\n".join(lines)

    def after_label(label: str, stop_labels: list[str]) -> str:
        idx = None
        for i, l in enumerate(lines):
            if l.lower().startswith(label.lower()) or label.lower() in l.lower() and len(l) < len(label) + 40:
                idx = i
                break
        if idx is None:
            return ""
        out = []
        for l in lines[idx + 1 :]:
            low = l.lower()
            if any(low.startswith(s.lower()) for s in stop_labels):
                break
            out.append(l)
            if sum(len(x) for x in out) > 4000:
                break
        return " ".join(out).strip()

    stops = [
        "Accident Type",
        "Investigation Status",
        "Location:",
        "Accident Occurred On",
        "Final Report Released",
        "Downloads",
        "Recommendations",
        "News Releases",
        "Related News",
        "Video",
        "Photo",
        "Board Votes",
        "Contact",
        "Print",
        "Accident Description",
        "Investigation Overview",
        "Key Findings",
        "Home",
    ]
    desc = after_label("Accident Description", stops)
    overview = after_label("Investigation Overview", stops)
    if len(desc) < 80:
        m = re.search(
            r"Accident Description\s*(.*?)\s*(Accident Type:|Investigation Status:|Location:)",
            full,
            re.I | re.S,
        )
        if m:
            desc = re.sub(r"\s+", " ", m.group(1)).strip()
    body = desc if len(desc) >= len(overview or "") else (overview or "")
    if len(body) < 80:
        paras = re.split(r"\n+", full)
        cands = [
            p
            for p in paras
            if len(p) > 120 and re.search(r"(explod|fire|release|killed|injured|worker)", p, re.I)
        ]
        body = max(cands, key=len) if cands else " ".join(paras[20:40])

    m = re.search(r"Accident Type:\s*([^\n|]+)", full)
    accident_type = m.group(1).strip() if m else ""
    m = re.search(r"Location:\s*Location:\s*([^\n|]+)", full) or re.search(
        r"Location:\s*([^\n|]+)", full
    )
    location = m.group(1).strip() if m else ""
    m = re.search(r"Accident Occurred On:\s*([0-9/]+)", full)
    occurred = m.group(1).strip() if m else ""
    m = re.search(r"Final Report Released On:\s*([0-9/]+)", full)
    released = m.group(1).strip() if m else ""

    pdfs = []
    for a in soup.find_all("a", href=True):
        t = " ".join(a.get_text().split()).lower()
        h = a["href"]
        if ("final" in t and ("report" in t or "investigation" in t)) or (
            h.lower().endswith(".pdf") and "final" in h.lower()
        ):
            if h.startswith("/"):
                h = "https://www.csb.gov" + h
            pdfs.append({"title": " ".join(a.get_text().split())[:120], "url": h})

    body = re.sub(r"\s+", " ", body).strip()
    return {
        **meta,
        "page_title": title,
        "accident_type": accident_type,
        "location": location,
        "occurred_on": occurred,
        "released_on": released,
        "description": body,
        "overview": re.sub(r"\s+", " ", overview or "").strip(),
        "pdfs": pdfs[:5],
        "char_len": len(body),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sleep", type=float, default=0.35)
    parser.add_argument("--min-chars", type=int, default=200)
    args = parser.parse_args()

    RAW.mkdir(parents=True, exist_ok=True)
    PROC.mkdir(parents=True, exist_ok=True)
    pages = RAW / "pages"
    pages.mkdir(exist_ok=True)

    sm = RAW / "sitemap.xml"
    if not sm.exists():
        sm.write_bytes(fetch("https://www.csb.gov/sitemap.xml"))
    locs = re.findall(r"<loc>([^<]+)</loc>", sm.read_text(errors="ignore"))

    done = RAW / "completed.html"
    if not done.exists():
        done.write_bytes(
            fetch("https://www.csb.gov/investigations/completed-investigations/?Type=2")
        )
    soup = BeautifulSoup(done.read_text(errors="ignore"), "lxml")
    investigations = []
    for sel in soup.find_all("select"):
        if "InvestigationId" in (sel.get("name") or ""):
            for o in sel.find_all("option"):
                v = (o.get("value") or "").strip()
                t = " ".join(o.get_text().split())
                if v.isdigit():
                    investigations.append({"id": v, "name": t})

    cands = []
    for loc in locs:
        p = urlparse(loc).path.strip("/")
        if not p or "/" in p:
            continue
        cands.append(loc)

    def best_url(name: str):
        nn = normalize(name)
        best, best_score = None, 0.0
        for loc in cands:
            slug = normalize(urlparse(loc).path.strip("/").replace("-", " "))
            nt, st = set(nn.split()), set(slug.split())
            if not nt or not st:
                continue
            j = len(nt & st) / len(nt | st)
            r = SequenceMatcher(None, nn, slug).ratio()
            score = 0.6 * j + 0.4 * r
            if score > best_score:
                best_score, best = score, loc
        return best, best_score

    matched = []
    for inv in investigations:
        url, score = best_url(inv["name"])
        if url and score >= 0.45:
            matched.append({**inv, "url": url, "match_score": round(score, 3)})

    (RAW / "match_report.json").write_text(
        json.dumps({"matched": matched, "n": len(matched)}, indent=2)
    )

    records, errors = [], []
    for i, meta in enumerate(matched):
        slug = re.sub(r"[^a-z0-9]+", "-", meta["name"].lower()).strip("-")[:80]
        dest = pages / f"{meta['id']}_{slug}.html"
        try:
            if not dest.exists() or dest.stat().st_size < 1000:
                dest.write_bytes(fetch(meta["url"]))
                time.sleep(args.sleep)
            rec = extract_record(dest.read_bytes(), meta)
            records.append(rec)
        except Exception as e:  # noqa: BLE001
            errors.append({"id": meta["id"], "name": meta["name"], "url": meta["url"], "error": str(e)})
        if (i + 1) % 25 == 0:
            print(f"processed {i+1}/{len(matched)}")

    usable = [r for r in records if r["char_len"] >= args.min_chars]
    out = PROC / "csb_investigations.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for r in usable:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    prov = {
        "source": "US Chemical Safety and Hazard Investigation Board (CSB) public website",
        "source_url": "https://www.csb.gov/investigations/completed-investigations/?Type=2",
        "sitemap_url": "https://www.csb.gov/sitemap.xml",
        "licence": (
            "U.S. government work; CSB website content is generally public domain as a "
            "federal government work (17 U.S.C. §105). Verify current csb.gov terms for reuse."
        ),
        "download_date_utc": datetime.now(timezone.utc).isoformat(),
        "n_matched": len(matched),
        "n_usable": len(usable),
        "n_errors": len(errors),
        "errors": errors,
        "corpus_sha256": digest,
        "corpus_path": str(out.relative_to(ROOT)),
        "min_chars": args.min_chars,
    }
    (PROC / "DATA_PROVENANCE.json").write_text(json.dumps(prov, indent=2))
    print(json.dumps({"n_usable": len(usable), "sha256": digest, "errors": len(errors)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
