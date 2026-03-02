#!/usr/bin/env python3
"""
APAC Faculty Profile Scraper (Compliant Demo) - v0.3

Fixes for China faculty portals:
- Works when seeds are portal homepages (directories) by discovering profile URLs via list pages.
- List-page URL matching is now flexible (id= can appear anywhere in query).
- Supports seeds that are already list pages (e.g., xyjslb.jsp?id=..., xyjs_list.jsp?id=..., unit_teacherlist.jsp?id=...)
- Carries an "affiliation hint" from list pages into the final profile row (if the profile page doesn't show unit/department).

Still compliant:
- robots.txt check (skippable with --no-robots)
- clear User-Agent + rate limiting
- no login/CAPTCHA bypass
- no de-obfuscation of emails (hashes stay blank)

Usage:
  python demo.py --seeds seeds.china_portals.txt --out out.csv --discover --delay 2.0 --max-profiles-per-portal 10
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import time
import urllib.parse
import urllib.robotparser
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Any

import requests
from bs4 import BeautifulSoup

DEFAULT_UA = "APAC-ResearchInstitute-DemoScraper/0.3 (contact: data-governance@example.edu)"

PROFILE_PATTERNS = [
    re.compile(r"/[a-z0-9_]+/zh_CN/(index\.htm)?$", re.I),
    re.compile(r"/[a-z0-9_]+/en/(index\.htm)?$", re.I),
    re.compile(r"/_s\d+/[a-z0-9]+/main\.psp$", re.I),  # ECNU style
]

LISTPAGE_PATTERNS = [
    re.compile(r"/xyjslb\.jsp\?.*id=\d+", re.I),          # Fudan
    re.compile(r"/xyjs_list\.jsp\?.*id=\d+", re.I),       # SJTU
    re.compile(r"/unit_teacherlist\.jsp\?.*id=\d+", re.I) # Tongji
]

PORTAL_RULES = {
    "faculty.fudan.edu.cn": {
        "start_pages": ["https://faculty.fudan.edu.cn/xylbtb.jsp?urltype=tree.TreeTempUrl&wbtreeid=1013"],
        "list_page_regex": re.compile(r"/xyjslb\.jsp\?.*id=\d+", re.I),
    },
    "faculty.sjtu.edu.cn": {
        "start_pages": ["https://faculty.sjtu.edu.cn/yxsz.jsp?urltype=tree.TreeTempUrl&wbtreeid=1011"],
        "list_page_regex": re.compile(r"/xyjs_list\.jsp\?.*id=\d+", re.I),
    },
    "faculty.tongji.edu.cn": {
        "start_pages": ["https://faculty.tongji.edu.cn/units_new.jsp?urltype=tree.TreeTempUrl&wbtreeid=1004"],
        "list_page_regex": re.compile(r"/unit_teacherlist\.jsp\?.*id=\d+", re.I),
    },
    "faculty.ecnu.edu.cn": {"start_pages": [], "list_page_regex": None},
}

CN_TITLES = [
    "预聘教授","预聘副教授","预聘助理教授","长聘教轨副教授","长聘教轨助理教授",
    "教授","副教授","助理教授","讲师",
    "研究员","副研究员","助理研究员","青年研究员","青年副研究员","工程师","高级工程师",
]

@dataclass
class FetchResult:
    ok: bool
    status: str
    url: str
    html: Optional[str] = None
    notes: str = ""

def _safe_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())

def looks_like_email(s: str) -> bool:
    s = (s or "").strip()
    if "@" not in s:
        return False
    return bool(re.search(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", s, re.I))

def is_local_path(url: str) -> bool:
    return url.startswith("file://") or (not url.startswith("http") and os.path.exists(url))

def load_local_html(path_or_file_url: str) -> str:
    path = path_or_file_url
    if path_or_file_url.startswith("file://"):
        path = urllib.parse.urlparse(path_or_file_url).path
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()

def robots_allows(url: str, user_agent: str, timeout: float = 10.0) -> Tuple[bool, str]:
    parsed = urllib.parse.urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = requests.get(robots_url, timeout=timeout, headers={"User-Agent": user_agent})
        if r.status_code >= 400:
            return True, f"robots.txt not available (HTTP {r.status_code}); allowed-by-default in this demo"
        rp.parse(r.text.splitlines())
        allowed = rp.can_fetch(user_agent, url)
        return allowed, "allowed by robots.txt" if allowed else "disallowed by robots.txt"
    except Exception as e:
        return True, f"robots.txt fetch failed ({type(e).__name__}); allowed-by-default in this demo"

def fetch_url(url: str, user_agent: str, timeout: float = 20.0, check_robots: bool = True) -> FetchResult:
    if is_local_path(url):
        try:
            html = load_local_html(url)
            return FetchResult(True, "LOCAL", url, html=html, notes="loaded local file")
        except Exception as e:
            return FetchResult(False, "LOCAL_ERROR", url, html=None, notes=str(e))

    if check_robots:
        allowed, reason = robots_allows(url, user_agent=user_agent)
        if not allowed:
            return FetchResult(False, "ROBOTS_BLOCK", url, html=None, notes=reason)

    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": user_agent})
        if r.status_code >= 400:
            return FetchResult(False, f"HTTP_{r.status_code}", url, html=None, notes="request failed")
        r.encoding = r.encoding or "utf-8"
        return FetchResult(True, f"HTTP_{r.status_code}", url, html=r.text, notes="fetched")
    except Exception as e:
        return FetchResult(False, "FETCH_ERROR", url, html=None, notes=str(e))

def extract_links_and_text(html: str, base_url: str) -> List[Tuple[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    out: List[Tuple[str, str]] = []
    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        if not href:
            continue
        u = urllib.parse.urljoin(base_url, href)
        t = _safe_text(a.get_text())
        out.append((u, t))
    seen = set()
    dedup: List[Tuple[str, str]] = []
    for u, t in out:
        if u in seen:
            continue
        seen.add(u)
        dedup.append((u, t))
    return dedup

def same_domain(u: str, domain: str) -> bool:
    return urllib.parse.urlparse(u).netloc.lower() == domain.lower()

def is_list_page_url(url: str) -> bool:
    p = urllib.parse.urlparse(url)
    path_q = p.path + ("?" + p.query if p.query else "")
    return any(rgx.search(path_q) for rgx in LISTPAGE_PATTERNS)

def is_probable_profile_url(url: str) -> bool:
    p = urllib.parse.urlparse(url)
    if not p.netloc:
        return False
    path = p.path or ""
    if any(rgx.search(path) for rgx in PROFILE_PATTERNS):
        return True
    if p.netloc.lower() == "faculty.sjtu.edu.cn" and re.fullmatch(r"/[a-z0-9_]+/?", path, re.I):
        return True
    return False

def extract_affiliation_hint_from_link_text(t: str) -> str:
    t = _safe_text(t)
    if not t:
        return ""
    m = re.search(r"所在单位[:：]\s*([^ ]{2,50})", t)
    if m:
        return _safe_text(m.group(1))
    parts = t.split(" ")
    if len(parts) >= 2:
        unit = _safe_text(" ".join(parts[1:]))
        unit = re.sub(r"(职称[:：].*)$", "", unit).strip()
        return unit
    return ""

def discover_profiles_from_list_page(list_url: str,
                                    user_agent: str,
                                    timeout: float,
                                    check_robots: bool,
                                    max_profiles: int,
                                    delay: float) -> Tuple[List[Tuple[str, str]], str]:
    fr = fetch_url(list_url, user_agent=user_agent, timeout=timeout, check_robots=check_robots)
    if not fr.ok or not fr.html:
        return [], f"list_page_failed:{fr.status}:{fr.notes}"

    links = extract_links_and_text(fr.html, list_url)
    profiles: List[Tuple[str, str]] = []
    for u, txt in links:
        if is_probable_profile_url(u):
            hint = extract_affiliation_hint_from_link_text(txt)
            profiles.append((u, hint))
            if len(profiles) >= max_profiles:
                break
    time.sleep(max(0.0, delay))
    if not profiles:
        return [], "list_page_ok_but_found_0_profiles (page may be JS-rendered or links are not in <a href>)"
    return profiles, f"discovered_{len(profiles)}_profiles_from_list_page"

def discover_profiles_from_portal(portal_url: str,
                                 user_agent: str,
                                 timeout: float,
                                 check_robots: bool,
                                 max_profiles: int,
                                 delay: float) -> Tuple[List[Tuple[str, str]], str]:
    parsed = urllib.parse.urlparse(portal_url)
    domain = parsed.netloc.lower()
    rule = PORTAL_RULES.get(domain)
    if not rule or not rule.get("start_pages"):
        return [], f"portal_discovery_not_supported_for:{domain}"

    list_page_regex = rule.get("list_page_regex")
    start_pages = rule.get("start_pages", [])
    list_pages: List[str] = []

    for sp in start_pages:
        fr = fetch_url(sp, user_agent=user_agent, timeout=timeout, check_robots=check_robots)
        if not fr.ok or not fr.html:
            continue
        links = extract_links_and_text(fr.html, sp)
        for u, _ in links:
            if not same_domain(u, domain):
                continue
            p = urllib.parse.urlparse(u)
            path_q = p.path + ("?" + p.query if p.query else "")
            if list_page_regex and list_page_regex.search(path_q):
                list_pages.append(u)
        time.sleep(max(0.0, delay))

    list_pages = list(dict.fromkeys(list_pages))

    profiles: List[Tuple[str, str]] = []
    notes = []
    for lp in list_pages[:12]:
        if len(profiles) >= max_profiles:
            break
        found, note = discover_profiles_from_list_page(
            lp, user_agent=user_agent, timeout=timeout, check_robots=check_robots,
            max_profiles=max_profiles - len(profiles), delay=delay
        )
        notes.append(note)
        for u, hint in found:
            if u not in [x[0] for x in profiles]:
                profiles.append((u, hint))
        time.sleep(max(0.0, delay))

    if not profiles:
        return [], "portal_discovery_ran_but_found_0_profiles (" + ";".join(notes[:3]) + ")"
    return profiles, f"portal_discovery_ok ({';'.join(notes[:3])})"

def extract_jsonld_person(soup: BeautifulSoup) -> Optional[Dict[str, Any]]:
    scripts = soup.find_all("script", attrs={"type": "application/ld+json"})
    for sc in scripts:
        txt = (sc.string or sc.get_text() or "").strip()
        if not txt:
            continue
        try:
            data = json.loads(txt)
        except Exception:
            continue
        candidates = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for obj in candidates:
            if not isinstance(obj, dict):
                continue
            typ = obj.get("@type") or obj.get("type")
            if isinstance(typ, list):
                typ = typ[0] if typ else None
            if typ and str(typ).lower() == "person":
                return obj
            if "@graph" in obj and isinstance(obj["@graph"], list):
                for node in obj["@graph"]:
                    if isinstance(node, dict) and str(node.get("@type", "")).lower() == "person":
                        return node
    return None

def normalize_affiliation(aff: Any) -> str:
    if not aff:
        return ""
    if isinstance(aff, str):
        return _safe_text(aff)
    if isinstance(aff, dict):
        return _safe_text(aff.get("name") or aff.get("@id") or "")
    if isinstance(aff, list):
        return _safe_text(" / ".join([normalize_affiliation(a) for a in aff if normalize_affiliation(a)]))
    return _safe_text(str(aff))

def extract_email_from_mailto(soup: BeautifulSoup) -> str:
    a = soup.find("a", href=re.compile(r"^mailto:", re.I))
    if not a:
        return ""
    href = a.get("href", "")
    email = href.split("mailto:", 1)[-1].split("?")[0]
    return _safe_text(email)

def page_text(soup: BeautifulSoup) -> str:
    return _safe_text(soup.get_text(" ", strip=True))

def pick_name_from_headings(soup: BeautifulSoup) -> str:
    for tag in ["h1", "h2", "h3", "h4", "h5"]:
        h = soup.find(tag)
        if not h:
            continue
        t = _safe_text(h.get_text())
        if not t:
            continue
        if t in {"首页", "Home", "教师个人主页", "FACULTY PROFILE", "导航"}:
            continue
        if len(t) > 40:
            continue
        return t
    return ""

def extract_fields_from_textblob(txt: str) -> Dict[str, str]:
    out = {"job_title": "", "affiliation": "", "email": ""}
    m = re.search(r"(职称|Academic Titles|Professional Title|专业技术职务)[:：]\s*([^\s]{1,40})", txt)
    if m:
        out["job_title"] = _safe_text(m.group(2))
    if not out["job_title"]:
        for t in CN_TITLES:
            if re.search(rf"(^|[\s：:]){re.escape(t)}($|[\s，,；;])", txt):
                out["job_title"] = t
                break
    m = re.search(r"(所在单位|School/Department|部门|直属机构)[:：]\s*([^\s]{2,80})", txt)
    if m:
        out["affiliation"] = _safe_text(m.group(2))
    m = re.search(r"(E-?Mail|电子邮箱|邮箱)[:：]\s*([^\s]{3,200})", txt, re.I)
    if m:
        cand = _safe_text(m.group(2))
        out["email"] = cand if looks_like_email(cand) else ""
    return out

def extract_research_interests_heuristic(soup: BeautifulSoup) -> str:
    headings = soup.find_all(["h1", "h2", "h3", "h4", "h5"])
    target = None
    for h in headings:
        t = _safe_text(h.get_text())
        if re.search(r"\b(research|interests|research interests)\b", t, re.I) or ("研究方向" in t) or ("研究领域" in t):
            target = h
            break
    if not target:
        return ""
    texts = []
    for sib in target.find_all_next():
        if sib.name in ["h1", "h2", "h3", "h4", "h5"]:
            break
        if sib.name in ["p", "li", "div"]:
            texts.append(_safe_text(sib.get_text()))
        if len(" ".join(texts)) > 600:
            break
    return _safe_text(" ".join(texts))

def extract_profile(html: str, source_url: str, affiliation_hint: str = "") -> Tuple[Dict[str, str], str]:
    soup = BeautifulSoup(html, "lxml")
    txt = page_text(soup)
    person = extract_jsonld_person(soup)
    if person:
        name = _safe_text(person.get("name") or "")
        job_title = _safe_text(person.get("jobTitle") or "")
        affiliation = normalize_affiliation(person.get("affiliation") or person.get("worksFor"))
        email = _safe_text(person.get("email") or "")
        email = email if looks_like_email(email) else ""
        if not email:
            email = extract_email_from_mailto(soup)
            email = email if looks_like_email(email) else ""
        desc = _safe_text(person.get("description") or "")
        research = desc or extract_research_interests_heuristic(soup)
        profile_url = _safe_text(person.get("url") or source_url)
        extra = extract_fields_from_textblob(txt)
        rec = {
            "name": name or pick_name_from_headings(soup),
            "job_title": job_title or extra["job_title"],
            "affiliation": affiliation or extra["affiliation"] or affiliation_hint,
            "email": email or extra["email"],
            "research_interests": research,
            "profile_url": profile_url,
        }
        return rec, "jsonld"

    name = pick_name_from_headings(soup)
    if not name:
        title = soup.find("title")
        if title:
            name = _safe_text(title.get_text()).split("|")[0].strip()

    fields = extract_fields_from_textblob(txt)
    email = fields["email"] or extract_email_from_mailto(soup)
    if email and not looks_like_email(email):
        email = ""
    rec = {
        "name": name,
        "job_title": fields["job_title"],
        "affiliation": fields["affiliation"] or affiliation_hint,
        "email": email,
        "research_interests": extract_research_interests_heuristic(soup),
        "profile_url": source_url,
    }
    return rec, "heuristic"

def load_seeds(path: str) -> List[str]:
    seeds = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            seeds.append(line)
    return seeds

def write_csv(rows: List[Dict[str, str]], out_path: str) -> None:
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    cols = ["name", "job_title", "affiliation", "email", "research_interests",
            "profile_url", "source_url", "scraped_at", "method", "notes"]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", default="out.csv")
    ap.add_argument("--user-agent", default=DEFAULT_UA)
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--timeout", type=float, default=25.0)
    ap.add_argument("--no-robots", action="store_true")
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--max-profiles-per-portal", type=int, default=10)
    args = ap.parse_args()

    now = dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    seeds = load_seeds(args.seeds)

    expanded: List[Tuple[str, str, str, str]] = []  # url, origin, hint, discover_note

    for s in seeds:
        if not args.discover or not s.startswith("http"):
            expanded.append((s, s, "", ""))
            continue

        p = urllib.parse.urlparse(s)
        domain = p.netloc.lower()
        is_portal_home = (p.path in {"", "/"} or s.endswith("/")) and domain in PORTAL_RULES
        is_list = is_list_page_url(s)

        if is_list:
            profs, note = discover_profiles_from_list_page(
                s, user_agent=args.user_agent, timeout=args.timeout,
                check_robots=not args.no_robots, max_profiles=args.max_profiles_per_portal,
                delay=args.delay
            )
            if profs:
                for u, hint in profs:
                    expanded.append((u, s, hint, note))
            else:
                expanded.append((s, s, "", note))
            continue

        if is_portal_home:
            profs, note = discover_profiles_from_portal(
                s, user_agent=args.user_agent, timeout=args.timeout,
                check_robots=not args.no_robots, max_profiles=args.max_profiles_per_portal,
                delay=args.delay
            )
            if profs:
                for u, hint in profs:
                    expanded.append((u, s, hint, note))
            else:
                expanded.append((s, s, "", note))
            continue

        expanded.append((s, s, "", ""))

    rows: List[Dict[str, str]] = []
    for i, (url, origin, hint, dnote) in enumerate(expanded, 1):
        fr = fetch_url(url, user_agent=args.user_agent, timeout=args.timeout, check_robots=not args.no_robots)
        if not fr.ok or not fr.html:
            rows.append({
                "name": "", "job_title": "", "affiliation": "", "email": "",
                "research_interests": "", "profile_url": "", "source_url": url,
                "scraped_at": now, "method": "", "notes": f"{fr.status}: {fr.notes} | origin={origin} | discover={dnote}",
            })
        else:
            rec, method = extract_profile(fr.html, source_url=url, affiliation_hint=hint)
            if origin == url and url.startswith("http") and (urllib.parse.urlparse(url).path in {"", "/"}):
                if args.discover:
                    rec["notes"] = (rec.get("notes","") + f" | portal_seed_discovery={dnote}").strip(" |")
                else:
                    rec["notes"] = (rec.get("notes","") + " | seed looks like portal homepage; run with --discover or provide profile URLs").strip(" |")

            rec.update({
                "source_url": url,
                "scraped_at": now,
                "method": method,
                "notes": (rec.get("notes","") + (" | " + fr.notes if fr.notes else "") + f" | origin={origin}" + (f" | discover={dnote}" if dnote else "")).strip(" |"),
            })
            rows.append(rec)

        if i < len(expanded):
            time.sleep(max(0.0, args.delay))

    write_csv(rows, args.out)
    print(f"Done. Wrote {len(rows)} rows -> {args.out}")

if __name__ == "__main__":
    main()
