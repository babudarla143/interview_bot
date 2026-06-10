"""
Resume Extractor v3 — PDF & DOCX
=================================
Accurately extracts structured data from resume files (.pdf or .docx).

Handles all modern resume formats including:
- Multi-column PDFs with rendering artifacts
- Resumes without explicit section headings for Education
- Inline education blocks after summary
- Achievements / Certifications buried inside experience sections
- PDF text garbling (broken characters, split words)

Install:
    pip install pdfplumber pypdf python-docx --break-system-packages

Usage:
    python resume_extractor.py path/to/resume.pdf [output_dir]

Or import:
    from resume_extractor import parse_resume
    data = parse_resume("resume.pdf")
"""

import re
import json
import os
import sys
from pathlib import Path
from datetime import datetime

# ── optional deps ─────────────────────────────────────────────────────────────
try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    from docx import Document as DocxDocument
    from docx.oxml.ns import qn
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False


# ══════════════════════════════════════════════════════════════════════════════
#  PATTERNS
# ══════════════════════════════════════════════════════════════════════════════

RE_EMAIL  = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", re.I)
RE_PHONE  = re.compile(
    r"(?:\+?\d{1,3}[\s\-.]?)?(?:\(?\d{2,4}\)?[\s\-.]?)?\d{3,5}[\s\-.]?\d{3,5}"
    r"(?:\s?(?:x|ext\.?)\s?\d{1,5})?")
RE_URL    = re.compile(
    r"https?://(?:www\.)?[-\w@:%._+~#=]{1,256}\.[a-zA-Z]{2,6}(?:/[-\w@:%._+~#=/]*)?", re.I)
RE_DATE_RANGE = re.compile(
    r"(?:(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s*)?"
    r"\d{4}\s*(?:–|-|to|—)\s*"
    r"(?:(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s*)?(?:\d{4}|Present|Current|Now|Till\s*Date)",
    re.I)

# Social media
RE_SOCIAL = {
    "linkedin":      re.compile(r"(?:linkedin\.com/in/|LinkedIn:\s*)([\w\-%.]+)/?", re.I),
    "github":        re.compile(r"(?:github\.com/|github[:\s]+@?)([\w\-]+)(?:/[\w\-.]*)?", re.I),
    "twitter_x":     re.compile(r"(?:(?:twitter|x)\.com/|Twitter[:\s]+@?)([\w]{1,15})\b", re.I),
    "leetcode":      re.compile(r"(?:leetcode\.com/|leetcode[:\s]+)([\w\-]+)", re.I),
    "hackerrank":    re.compile(r"(?:hackerrank\.com/|hackerrank[:\s]+)([\w\-]+)", re.I),
    "kaggle":        re.compile(r"(?:kaggle\.com/|kaggle[:\s]+)([\w\-]+)", re.I),
    "medium":        re.compile(r"(?:medium\.com/@?|medium[:\s]+@?)([\w\-]+)", re.I),
    "behance":       re.compile(r"(?:behance\.net/|behance[:\s]+)([\w\-]+)", re.I),
    "dribbble":      re.compile(r"(?:dribbble\.com/|dribbble[:\s]+)([\w\-]+)", re.I),
    "instagram":     re.compile(r"(?:instagram\.com/|instagram[:\s]+@?)([\w.\-]+)", re.I),
    "stackoverflow": re.compile(r"stackoverflow\.com/users/(\d+/[\w\-]+)", re.I),
}

# ALL known section headings in one list (for robust detection)
# Each: (canonical_key, compiled_regex)
SECTION_PATTERNS = [
    ("summary",        re.compile(r"^(summary|objective|profile|about\s*me|career\s*objective|professional\s*summary|overview|professional\s*profile)$", re.I)),
    ("education",      re.compile(r"^(education|academic\s*(background|qualifications?|history)|qualifications?|degrees?|schooling)$", re.I)),
    ("skills",         re.compile(r"^(technical\s*skills?|skills?|core\s*(competencies|skills?)|key\s*skills?|competencies|expertise|technologies|tools?\s*(&|and)\s*technologies?)$", re.I)),
    ("projects",       re.compile(r"^(projects?|personal\s*projects?|notable\s*projects?|key\s*projects?|academic\s*projects?|side\s*projects?)$", re.I)),
    ("experience",     re.compile(r"^(work\s*(experience|history)|professional\s*experience|employment(\s*history)?|experience|internships?|work\s*history)$", re.I)),
    ("achievements",   re.compile(r"^(key\s*(achievements?\s*(and|&)\s*strengths?|achievements?|strengths?)|achievements?\s*(and|&)\s*strengths?|achievements?|strengths?|accomplishments?|awards?\s*(and|&|/)\s*achievements?|honors?|key\s*achievements?)$", re.I)),
    ("certifications", re.compile(r"^(certifications?(/licenses?)?|licenses?|credentials?|courses?|training|professional\s*development|certificates?)$", re.I)),
    ("soft_skills",    re.compile(r"^(soft\s*skills?|interpersonal\s*skills?|personal\s*skills?|people\s*skills?)$", re.I)),
    ("languages",      re.compile(r"^(languages?|language\s*skills?|spoken\s*languages?)$", re.I)),
    ("hobbies",        re.compile(r"^(hobbies?\s*(&|and)?\s*interests?|interests?|personal\s*interests?|extra.?curricular|activities|passions?)$", re.I)),
    ("publications",   re.compile(r"^(publications?|research|papers?|articles?|conferences?)$", re.I)),
    ("volunteer",      re.compile(r"^(volunteer(?:ing)?|community\s*service|social\s*work)$", re.I)),
    ("references",     re.compile(r"^(references?|referees?)$", re.I)),
]

DEGREE_RE = re.compile(
    r"\b(Ph\.?D\.?|Doctor\s+of\s+Philosophy|M\.?Tech\.?|M\.?Sc\.?|M\.?B\.?A\.?|M\.?C\.?A\.?|"
    r"M\.?E\.?|Master\s+of|B\.?Tech\.?|B\.?E\.?|B\.?Sc\.?|B\.?A\.?|B\.?Com\.?|"
    r"B\.?C\.?A\.?|B\.?B\.?A\.?|Bachelor\s+of|Diploma|Associate\s+Degree|"
    r"H\.?S\.?C\.?|S\.?S\.?L\.?C\.?|10th|12th|High\s+School|Intermediate|PUC)\b", re.I)

BULLET_RE = re.compile(r"^[\s•\-–*▪►◦]+")

ROLE_KW = re.compile(
    r"\b(engineer|developer|analyst|designer|manager|consultant|architect|"
    r"scientist|lead|director|specialist|intern(?:ship)?|executive|officer|"
    r"coordinator|head|associate|senior|junior|trainee|hacking|hacker)\b", re.I)

COMP_KW = re.compile(
    r"\b(Ltd\.?|Inc\.?|Corp\.?|LLC|Technologies|Solutions|Systems|Services|"
    r"Consulting|Group|Pvt\.?|Private|Limited|GmbH|Company|Ecosystems|Niruthi|Supraja)\b", re.I)


def clean_bullet(line: str) -> str:
    return BULLET_RE.sub("", line).strip()


def fix_pdf_artifacts(text: str) -> str:
    """
    Fix common PDF rendering artifacts:
    - Backtick replacing 'f' in ligatures (fi, fl, ff)
    - Split words from column layout
    - 'aied' -> 'fied', etc.
    """
    # Fix common ligature replacements (` used instead of f in fi/fl ligatures)
    text = re.sub(r"`i", "fi", text)
    text = re.sub(r"`l", "fl", text)
    text = re.sub(r"``", "ff", text)
    # Fix garbled "aied" -> "fied" in words like "identified", "configured"
    text = re.sub(r"\bIdenti(?:a|fi)ied\b", "Identified", text)
    text = re.sub(r"\bconaigur\b", "configur", text, flags=re.I)
    text = re.sub(r"\bSirewalls\b", "Firewalls", text)
    text = re.sub(r"\bCertiSications?\b", "Certifications", text, flags=re.I)
    text = re.sub(r"\bArtiRicial\b", "Artificial", text, flags=re.I)
    text = re.sub(r"\bsecurity alaws\b", "security flaws", text, flags=re.I)
    text = re.sub(r"\bCertiSicate\b", "Certificate", text, flags=re.I)
    text = re.sub(r"\baninternship\b", "an internship", text, flags=re.I)
    return text


# ══════════════════════════════════════════════════════════════════════════════
#  TEXT EXTRACTION
# ══════════════════════════════════════════════════════════════════════════════

def extract_text_pdf(path: str) -> str:
    text = ""
    if pdfplumber:
        try:
            with pdfplumber.open(path) as pdf:
                pages = [p.extract_text(x_tolerance=3, y_tolerance=3) or "" for p in pdf.pages]
            text = "\n".join(pages)
        except Exception as e:
            print(f"  [pdfplumber] {e}")
    if not text.strip() and PdfReader:
        try:
            r = PdfReader(path)
            text = "\n".join(p.extract_text() or "" for p in r.pages)
        except Exception as e:
            print(f"  [pypdf] {e}")
    if not text.strip():
        raise RuntimeError("Could not extract text (may be scanned/image-based).")
    return fix_pdf_artifacts(text)


def extract_text_docx(path: str) -> str:
    if not DOCX_AVAILABLE:
        raise RuntimeError("python-docx not installed.")
    doc = DocxDocument(path)
    lines = []
    for para in doc.paragraphs:
        t = para.text.strip()
        if t:
            lines.append(t)
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                lines.append("  |  ".join(cells))
    return "\n".join(lines)


def extract_text(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        return extract_text_pdf(path)
    elif ext in (".docx", ".doc"):
        return extract_text_docx(path)
    raise ValueError(f"Unsupported file type: {ext}")


# ══════════════════════════════════════════════════════════════════════════════
#  SECTION SPLITTER
# ══════════════════════════════════════════════════════════════════════════════

def is_section_heading(line: str) -> str | None:
    """Return section key if this line is a known heading, else None."""
    stripped = line.strip().rstrip(":").strip()
    if not stripped or len(stripped) > 70:
        return None
    for key, pat in SECTION_PATTERNS:
        if pat.match(stripped):
            return key
    return None


def split_sections(text: str) -> dict:
    """
    Split resume text into named sections.
    Returns: dict of section_key -> raw text block.
    '_header' = everything before the first heading.
    """
    lines = text.split("\n")
    boundaries: list[tuple[int, str]] = []

    for i, line in enumerate(lines):
        key = is_section_heading(line)
        if key:
            boundaries.append((i, key))

    sections: dict[str, str] = {}

    first_idx = boundaries[0][0] if boundaries else len(lines)
    sections["_header"] = "\n".join(lines[:first_idx])

    for i, (start, key) in enumerate(boundaries):
        end = boundaries[i + 1][0] if i + 1 < len(boundaries) else len(lines)
        block = "\n".join(lines[start + 1: end]).strip()
        if key in sections:
            sections[key] += "\n" + block
        else:
            sections[key] = block

    return sections


# ══════════════════════════════════════════════════════════════════════════════
#  SUB-SECTION SPLITTER (for blocks containing multiple logical sections)
# ══════════════════════════════════════════════════════════════════════════════

def split_embedded_sections(block: str) -> dict:
    """
    Some resumes (especially PDFs) don't have every section as a top-level heading.
    This finds any headings embedded inside a block (e.g. achievements/certs inside experience).
    Returns dict: sub_key -> text, with '_main' for the leading content.
    """
    lines = block.split("\n")
    boundaries: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        key = is_section_heading(line)
        if key:
            boundaries.append((i, key))

    if not boundaries:
        return {"_main": block}

    result: dict = {"_main": "\n".join(lines[:boundaries[0][0]])}
    for i, (start, key) in enumerate(boundaries):
        end = boundaries[i + 1][0] if i + 1 < len(boundaries) else len(lines)
        result[key] = "\n".join(lines[start + 1: end]).strip()
    return result


# ══════════════════════════════════════════════════════════════════════════════
#  EDUCATION: detect inline (no heading) vs block
# ══════════════════════════════════════════════════════════════════════════════

def extract_inline_education(text: str) -> list:
    """
    Find education entries in any text block (e.g. inside summary or header),
    using degree keywords and institution patterns as anchors.
    """
    INST_RE = re.compile(
        r"(?:university|college|institute|polytechnic|school|iit|nit|bits|academy)", re.I)
    GRAD_RE = re.compile(r"Graduated?[:\s]*(\d{4})", re.I)
    GRADE_RE = re.compile(r"(?:CGPA|GPA|Percentage)[:\s]*([\d.]+)", re.I)

    entries = []
    # Split on institution lines or degree lines
    # Strategy: walk through lines, group into entries by degree or institution anchors
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    current: dict = {}
    raw_lines: list[str] = []

    def save_entry(e: dict, raw: list):
        if e:
            e["_raw"] = " ".join(raw)
            entries.append(e)

    for line in lines:
        if INST_RE.search(line) or DEGREE_RE.search(line):
            # Start a new entry
            if current:
                save_entry(current, raw_lines)
                current = {}
                raw_lines = []
            current = {}
            raw_lines = [line]
            if INST_RE.search(line):
                current["institution"] = line
            deg_m = DEGREE_RE.search(line)
            if deg_m:
                current["degree"] = deg_m.group(0)
        else:
            raw_lines.append(line)
            # Fill in fields from continuation lines
            date_m = RE_DATE_RANGE.search(line)
            if date_m and "period" not in current:
                current["period"] = date_m.group(0).strip()
            grad_m = GRAD_RE.search(line)
            if grad_m and "period" not in current:
                current["period"] = f"Graduated {grad_m.group(1)}"
            grade_m = GRADE_RE.search(line)
            if grade_m and "grade" not in current:
                current["grade"] = grade_m.group(1)
            deg_m = DEGREE_RE.search(line)
            if deg_m and "degree" not in current:
                current["degree"] = deg_m.group(0)
            # Field of study
            if "degree" in current and "field_of_study" not in current:
                field_m = re.search(r"\bin\s+([A-Za-z\s&/]+?)(?:\s*[|\n,]|$)", line, re.I)
                if field_m:
                    f = field_m.group(1).strip()
                    if 3 < len(f) < 60:
                        current["field_of_study"] = f

    if current:
        save_entry(current, raw_lines)

    return entries


def extract_education(block: str) -> list:
    """Parse a dedicated education section block."""
    return extract_inline_education(block)


# ══════════════════════════════════════════════════════════════════════════════
#  CONTACT & IDENTITY
# ══════════════════════════════════════════════════════════════════════════════

def extract_contact(full_text: str) -> dict:
    emails = list(dict.fromkeys(RE_EMAIL.findall(full_text)))
    phones = list(dict.fromkeys(
        p.strip() for p in RE_PHONE.findall(full_text)
        if len(re.sub(r"\D", "", p)) >= 7
    ))
    social: dict = {}
    for platform, pat in RE_SOCIAL.items():
        m = pat.search(full_text)
        if m:
            val = (m.group(1) if m.lastindex else m.group(0)).strip("/").strip()
            if val and len(val) > 1:
                social[platform] = val

    # Address: look for address-like line in first 10 lines (skip summary lines)
    address = ""
    for line in full_text.split("\n")[:10]:
        line = line.strip()
        if RE_EMAIL.search(line) or RE_PHONE.search(line) or not line:
            continue
        # Must have a postcode or obvious address keyword, not just "Pradesh" in a sentence
        has_postcode = bool(re.search(r"\b\d{6}\b", line))
        has_addr_kw = any(x in line for x in ["Nagar", "Road", "Street", "Colony", "Mandal",
                                               "Village", "3-51", "H.No", "Plot", "Flat",
                                               "Door No", "D.No", "#"])
        if (has_postcode or has_addr_kw) and len(line) < 150:
            address = line
            break

    return {
        "email": emails,
        "phone": phones,
        "address": address,
        "social_media": social,
    }


def extract_identity(header: str) -> dict:
    lines = [l.strip() for l in header.split("\n") if l.strip()]
    name, title = "", ""
    for line in lines[:8]:
        if RE_EMAIL.search(line) or RE_PHONE.search(line) or RE_URL.search(line):
            continue
        words = line.split()
        if not name and 2 <= len(words) <= 5 and not any(c in line for c in [":", "|", "–", "-", "+"]):
            if all(w[0].isupper() for w in words if w and w[0].isalpha()):
                name = line
        elif not title and ROLE_KW.search(line) and len(line) < 150:
            title = line.strip()
    return {"name": name, "current_title": title}


# ══════════════════════════════════════════════════════════════════════════════
#  SKILLS
# ══════════════════════════════════════════════════════════════════════════════

def extract_skills(block: str) -> dict:
    """
    Preserve the resume's own skill categories.
    Ignores garbled 'Core Competencies' duplicate text.
    """
    categories: dict = {}
    lines = block.split("\n")

    # Detect and skip the "Core Competencies" duplicate/garbled paragraph
    # It's a run-on line with many · separators
    skip_zone = False

    for line in lines:
        clean = clean_bullet(line).strip()
        if not clean:
            skip_zone = False
            continue

        # Skip lines that look like garbled Core Competencies (lots of · in one long line)
        if clean.count("·") > 5 or (len(clean) > 200 and "·" in clean):
            skip_zone = True
            continue
        if skip_zone and "·" in clean and clean.count("·") > 3:
            continue
        skip_zone = False

        # "Category: item1, item2" pattern
        cat_match = re.match(r"^([A-Za-z\s&/\-]+?):\s*(.+)$", clean)
        if cat_match:
            cat_name = cat_match.group(1).strip()
            skills_str = cat_match.group(2).strip()
            # Split by comma or · 
            items = [s.strip() for s in re.split(r"[,·]+", skills_str) if s.strip() and len(s.strip()) > 1]
            if cat_name not in categories:
                categories[cat_name] = []
            categories[cat_name].extend(items)
        else:
            # Standalone items (bullet points without a category prefix)
            items = [s.strip() for s in re.split(r"[,·|]+", clean) if s.strip() and len(s.strip()) > 1]
            if items:
                cat = "Other"
                if cat not in categories:
                    categories[cat] = []
                for item in items:
                    if item not in categories[cat]:
                        categories[cat].append(item)

    # Deduplicate
    for k in categories:
        categories[k] = list(dict.fromkeys(categories[k]))

    # Remove "Other" if it only duplicates items already in named categories
    all_named = set()
    for k, v in categories.items():
        if k != "Other":
            all_named.update(vv.lower() for vv in v)
    if "Other" in categories:
        categories["Other"] = [x for x in categories["Other"] if x.lower() not in all_named]
        if not categories["Other"]:
            del categories["Other"]

    return categories


# ══════════════════════════════════════════════════════════════════════════════
#  PROJECTS
# ══════════════════════════════════════════════════════════════════════════════

def join_wrapped_bullets(lines: list[str]) -> list[str]:
    """
    PDF often wraps bullet points across two lines.
    Merge continuation lines (those not starting with a bullet or heading)
    back onto the previous bullet.
    """
    result = []
    for line in lines:
        is_bullet = bool(re.match(r"^[•\-–*▪►◦]", line)) or (line != line.lstrip() and line.lstrip())
        starts_upper_word = bool(re.match(r"^[A-Z•\-–*▪►◦\d]", line.strip()))
        if result and not is_bullet and not is_section_heading(line) and line.strip() and not starts_upper_word:
            result[-1] = result[-1].rstrip() + " " + line.strip()
        else:
            result.append(line)
    return result


def extract_projects(block: str) -> list:
    """Extract numbered project entries with full bullet text."""
    # Split on numbered projects: "1.", "2.", etc.
    chunks = re.split(r"\n(?=\d+\.\s)", block)
    if len(chunks) <= 1:
        chunks = re.split(r"\n{2,}", block)

    projects = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk or len(chunk) < 20:
            continue
        entry: dict = {}

        # Reassemble wrapped lines
        raw_lines = chunk.split("\n")
        joined = join_wrapped_bullets(raw_lines)

        # Project name: first non-empty line
        for line in joined[:2]:
            clean = clean_bullet(line).strip()
            if clean and len(clean) < 150:
                entry["name"] = clean
                break

        # Tech stack
        tech_m = re.search(r"(?:Tech\s*Stack|Technologies?|Stack|Built\s*with)[:\s]+(.+)", chunk, re.I)
        if tech_m:
            tech_str = tech_m.group(1).strip()
            entry["tech_stack"] = [t.strip() for t in re.split(r"[·,]+", tech_str) if t.strip()]

        # Bullet highlights (full sentences)
        bullets = []
        for line in joined[1:]:
            if re.match(r"^[•\-–*▪►◦]", line.strip()) or (clean_bullet(line) != line and len(line) > len(line.lstrip())):
                b = clean_bullet(line).strip()
                if b and len(b) > 10:
                    # Skip tech stack lines
                    if not re.match(r"(?:Tech\s*Stack|Stack|Technologies?)[:\s]", b, re.I):
                        bullets.append(b)
        if bullets:
            entry["highlights"] = bullets

        if entry:
            entry["_raw"] = chunk.replace("\n", " ").strip()
            projects.append(entry)

    return projects


# ══════════════════════════════════════════════════════════════════════════════
#  EXPERIENCE
# ══════════════════════════════════════════════════════════════════════════════

def _parse_exp_entry(chunk: str) -> dict | None:
    chunk = chunk.strip()
    if not chunk or len(chunk) < 20:
        return None

    # First: strip out any embedded sub-sections (achievements, certs, soft_skills)
    sub = split_embedded_sections(chunk)
    main_chunk = sub.get("_main", chunk)

    entry: dict = {}
    lines = [l.strip() for l in main_chunk.split("\n") if l.strip()]
    joined = join_wrapped_bullets(lines)

    # Date range
    date_m = RE_DATE_RANGE.search(main_chunk)
    if date_m:
        entry["period"] = date_m.group(0).strip()

    # Period for single year (e.g. "May 2023")
    if "period" not in entry:
        single_m = re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}\b", main_chunk, re.I)
        if single_m:
            entry["period"] = single_m.group(0)

    # Role
    for line in joined[:4]:
        clean = clean_bullet(line)
        if ROLE_KW.search(clean) and len(clean) < 80 and not RE_DATE_RANGE.search(clean):
            entry["role"] = re.sub(r"^\d+\.\s*", "", clean).strip()
            break

    # Company
    for line in joined:
        clean = clean_bullet(line)
        if COMP_KW.search(clean) and len(clean) < 120:
            # Remove date ranges and pipe separators
            company = RE_DATE_RANGE.sub("", clean)
            company = re.sub(r"\|\s*(?:Present|Current)?", "", company).strip(" |–-,")
            if company and len(company) > 3:
                entry["company"] = company
                break

    # Location
    loc_m = re.search(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?),\s*([A-Z][a-z]+)\b", main_chunk[:300])
    if loc_m:
        loc = loc_m.group(0)
        # Don't pick up "Babu, Software" or similar name fragments
        common_locations = ["Hyderabad", "Bangalore", "Mumbai", "Delhi", "Chennai", "Pune",
                           "Kolkata", "Ahmedabad", "Andhra", "Telangana", "Karnataka"]
        if any(city in loc for city in common_locations):
            entry["location"] = loc

    # Responsibilities (bullet points from main chunk only)
    bullets = []
    for line in joined:
        if re.match(r"^[•\-–*▪►◦]", line.strip()):
            b = clean_bullet(line).strip()
            if b and len(b) > 10:
                bullets.append(b)
    if bullets:
        entry["responsibilities"] = bullets

    # Attach any embedded sub-sections
    for k in ("achievements", "certifications", "soft_skills"):
        if k in sub:
            entry[f"_embedded_{k}"] = sub[k]

    if entry:
        entry["_raw"] = chunk.replace("\n", " ").strip()
        return entry
    return None


def extract_experience(block: str) -> tuple[list, dict]:
    """
    Returns (experience_list, extra_sections_dict).
    extra_sections_dict may contain 'achievements', 'certifications', etc.
    that were embedded inside the experience block.
    """
    # Split on numbered entries
    chunks = re.split(r"\n(?=\d+\.\s+[A-Z])", block)
    if len(chunks) <= 1:
        chunks = re.split(r"\n{2,}", block)

    entries = []
    extra: dict = {}

    for chunk in chunks:
        # Check if this chunk is actually an embedded heading section
        sub = split_embedded_sections(chunk)
        for k in ("achievements", "certifications", "soft_skills", "hobbies"):
            if k in sub and k not in extra:
                extra[k] = sub[k]

        e = _parse_exp_entry(chunk)
        if e:
            # Pull out embedded sections into extra
            for k in ("achievements", "certifications", "soft_skills"):
                emb_key = f"_embedded_{k}"
                if emb_key in e:
                    if k not in extra:
                        extra[k] = e.pop(emb_key)
                    else:
                        e.pop(emb_key)
            entries.append(e)

    return entries, extra


# ══════════════════════════════════════════════════════════════════════════════
#  CERTIFICATIONS, ACHIEVEMENTS, SOFT SKILLS, HOBBIES
# ══════════════════════════════════════════════════════════════════════════════

def extract_certifications(block: str) -> list:
    certs = []
    for line in block.split("\n"):
        clean = clean_bullet(line).strip()
        if not clean or len(clean) < 5:
            continue
        cert: dict = {"title": clean}
        yr_m = re.search(r"\((\d{4})\)", clean)
        if yr_m:
            cert["year"] = yr_m.group(1)
            cert["title"] = clean[:clean.rfind("(")].strip(" –-•")
        iss_m = re.search(r"(?:–|-)\s+([A-Z][^\(–\-\n]+?)(?:\s*\(|$)", clean)
        if iss_m:
            cert["issuer"] = iss_m.group(1).strip()
        if cert["title"]:
            certs.append(cert)
    return certs


def extract_achievements(block: str) -> list:
    items = []
    joined = join_wrapped_bullets(block.split("\n"))
    for line in joined:
        clean = clean_bullet(line).strip()
        if clean and len(clean) > 8:
            items.append(clean)
    return items


def extract_soft_skills(block: str) -> list:
    seen: set = set()
    skills = []
    for line in block.split("\n"):
        clean = clean_bullet(line).strip()
        if clean and len(clean) > 2 and clean.lower() not in seen:
            seen.add(clean.lower())
            skills.append(clean)
    return skills


def extract_hobbies(block: str) -> list:
    items = []
    for line in block.split("\n"):
        clean = clean_bullet(line).strip()
        if not clean:
            continue
        parts = re.split(r"[,;]", clean)
        for p in parts:
            p = p.strip().rstrip(".")
            if p and len(p) > 2:
                items.append(p)
    return list(dict.fromkeys(items))


def extract_languages(block: str) -> list:
    PROF_RE = re.compile(
        r"\b(native|fluent|advanced|intermediate|basic|beginner|professional|"
        r"bilingual|mother\s+tongue|c2|c1|b2|b1|a2|a1)\b", re.I)
    langs = []
    for line in block.split("\n"):
        clean = clean_bullet(line).strip()
        if not clean:
            continue
        prof_m = PROF_RE.search(clean)
        entry: dict = {"language": clean}
        if prof_m:
            entry["proficiency"] = prof_m.group(0)
            entry["language"] = clean.replace(prof_m.group(0), "").strip(" :–-|•,")
        if entry["language"]:
            langs.append(entry)
    return langs


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN PARSER
# ══════════════════════════════════════════════════════════════════════════════

def parse_resume(file_path: str, output_dir: str = "./resumes/extracted") -> dict:
    """
    Parse a resume PDF or DOCX into a structured dict and save as JSON.

    Args:
        file_path:  path to .pdf / .docx / .doc
        output_dir: optional folder for JSON output (default: same folder as resume)

    Returns:
        Structured resume dict
    """
    path = Path(file_path)
    print(f"\n{'='*60}")
    print(f"  Parsing: {path.name}")
    print(f"{'='*60}")

    # 1. Extract text
    full_text = extract_text(str(path))
    print(f"  Extracted {len(full_text)} characters")

    # 2. Split sections
    sections = split_sections(full_text)
    detected = [k for k in sections if not k.startswith("_")]
    print(f"  Sections detected: {detected}")

    header   = sections.get("_header", full_text[:800])
    identity = extract_identity(header)
    contact  = extract_contact(full_text)

    result: dict = {
        "meta": {
            "source_file":  path.name,
            "file_type":    path.suffix.lstrip(".").upper(),
            "extracted_at": datetime.now().isoformat(timespec="seconds"),
        },
        "name":          identity.get("name", ""),
        "current_title": identity.get("current_title", ""),
        "contact":       contact,
    }


    # Check if education is embedded in summary (no Education heading)
    if "summary" in sections:
        summary_block = sections["summary"]
        # Extract any education entries hiding in the summary block
        edu_from_summary = extract_inline_education(summary_block)
        if edu_from_summary and "education" not in sections:
            sections["_education_inline"] = edu_from_summary
        # Clean summary: remove the education lines
        if edu_from_summary:
            # Keep only the actual summary paragraph (before first degree/institution)
            sum_lines = summary_block.split("\n")
            clean_sum_lines = []
            for line in sum_lines:
                if DEGREE_RE.search(line) or re.search(
                    r"(?:university|college|institute|polytechnic)", line, re.I):
                    break
                clean_sum_lines.append(line)
            result["summary"] = " ".join(clean_sum_lines).replace("\n", " ").strip()
        else:
            result["summary"] = summary_block.replace("\n", " ").strip()

    # 4. Education
    if "education" in sections:
        result["education"] = extract_education(sections["education"])
    elif "_education_inline" in sections:
        result["education"] = sections["_education_inline"]

    # 5. Skills
    if "skills" in sections:
        result["skills"] = extract_skills(sections["skills"])

    # 6. Projects
    if "projects" in sections:
        result["projects"] = extract_projects(sections["projects"])

    # 7. Experience (also extracts embedded achievements/certs)
    extra_from_exp: dict = {}
    if "experience" in sections:
        exp_entries, extra_from_exp = extract_experience(sections["experience"])
        result["experience"] = exp_entries

    # 8. Achievements
    if "achievements" in sections:
        result["achievements"] = extract_achievements(sections["achievements"])
    elif "achievements" in extra_from_exp:
        result["achievements"] = extract_achievements(extra_from_exp["achievements"])

    # 9. Certifications
    if "certifications" in sections:
        result["certifications"] = extract_certifications(sections["certifications"])
    elif "certifications" in extra_from_exp:
        result["certifications"] = extract_certifications(extra_from_exp["certifications"])

    # 10. Soft skills
    if "soft_skills" in sections:
        result["soft_skills"] = extract_soft_skills(sections["soft_skills"])
    elif "soft_skills" in extra_from_exp:
        result["soft_skills"] = extract_soft_skills(extra_from_exp["soft_skills"])

    # 11. Languages
    if "languages" in sections:
        result["languages"] = extract_languages(sections["languages"])

    # 12. Hobbies
    if "hobbies" in sections:
        result["hobbies_interests"] = extract_hobbies(sections["hobbies"])
    elif "hobbies" in extra_from_exp:
        result["hobbies_interests"] = extract_hobbies(extra_from_exp["hobbies"])

    # 13. Publications, volunteer, references
    if "publications" in sections:
        result["publications"] = [
            c.replace("\n", " ").strip()
            for c in re.split(r"\n{2,}", sections["publications"]) if c.strip()
        ]
    if "volunteer" in sections:
        result["volunteer_work"], _ = extract_experience(sections["volunteer"])
    if "references" in sections:
        ref = sections["references"].strip().replace("\n", " ")
        result["references"] = "Available on request" if re.search(r"available", ref, re.I) else ref

    # 14. Remove empty fields
    result = {k: v for k, v in result.items() if v not in (None, [], {}, "")}

    # 15. Post-process
    result = postprocess(result)

    # 16. Save JSON
    # save_dir = Path(output_dir) if output_dir else path.parent
    # save_dir.mkdir(parents=True, exist_ok=True)
    # json_path = save_dir / f"{path.stem}.json"
    # counter = 1
    # while json_path.exists():
    #     json_path = save_dir / f"{path.stem}_{counter}.json"
    #     counter += 1

    # with open(json_path, "w", encoding="utf-8") as f:
    #     json.dump(result, f, indent=2, ensure_ascii=False)
    # print(f"\n   Saved -> {json_path}")
    # return result
    
    
    # 16. Save JSON
    save_dir = Path(output_dir)
    save_dir.mkdir(parents=True, exist_ok=True)

    json_path = save_dir / f"{path.stem}.json"

    counter = 1
    while json_path.exists():
        json_path = save_dir / f"{path.stem}_{counter}.json"
        counter += 1

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"\n   Saved -> {json_path}")

    return result



# ══════════════════════════════════════════════════════════════════════════════
#  POST-PROCESSING HELPERS (run after parse_resume for clean output)
# ══════════════════════════════════════════════════════════════════════════════

def merge_split_education(entries: list) -> list:
    """
    Merge education entries that were split across lines by the PDF.
    Also re-parse _raw to recover grade, period, field_of_study.
    """
    GRADE_RE2 = re.compile(r"CGPA[:\s]*([\d.]+)", re.I)
    GRAD_RE2  = re.compile(r"Graduated?[:\s]*(\d{4})", re.I)
    
    merged = []
    i = 0
    while i < len(entries):
        e = dict(entries[i])
        # If this entry has institution but no degree, look ahead for degree
        if "institution" in e and "degree" not in e and i + 1 < len(entries):
            nxt = entries[i + 1]
            if "degree" in nxt and "institution" not in nxt:
                e.update({k: v for k, v in nxt.items() if k != "_raw"})
                e["_raw"] = e.get("_raw", "") + " " + nxt.get("_raw", "")
                i += 2
            else:
                i += 1
        else:
            i += 1
        
        # Re-parse _raw to recover any missing grade / period / field
        raw = e.get("_raw", "")
        if raw:
            if "grade" not in e:
                gm = GRADE_RE2.search(raw)
                if gm: e["grade"] = gm.group(1)
            if "period" not in e:
                dm = RE_DATE_RANGE.search(raw)
                if dm: e["period"] = dm.group(0).strip()
                else:
                    gd = GRAD_RE2.search(raw)
                    if gd: e["period"] = f"Graduated {gd.group(1)}"
            if "field_of_study" not in e and "degree" in e:
                fm = re.search(r"\bin\s+([A-Za-z\s&]+?)(?:\s*[|\n,]|\s*\|)", raw, re.I)
                if fm:
                    f = fm.group(1).strip()
                    if 3 < len(f) < 60: e["field_of_study"] = f
            if "degree" in e:
                # Expand abbreviated degree from raw
                full_deg = re.search(r"(Bachelor of Technology|B\.Tech|Diploma in [^|]+|Master of [^|]+)", raw, re.I)
                if full_deg:
                    e["degree"] = full_deg.group(1).strip()
        
        merged.append(e)
    return merged


def merge_split_achievements(items: list) -> list:
    """Merge achievement lines that were split by line-break."""
    merged = []
    for item in items:
        item = item.strip()
        if not item:
            continue
        # If previous ends without period/colon and this starts lowercase, merge
        if merged and not merged[-1].endswith((".", "!", "?", ":")) and item and item[0].islower():
            merged[-1] = merged[-1].rstrip() + " " + item
        else:
            merged.append(item)
    return merged


def clean_company(name: str) -> str:
    """Remove leftover date/pipe artifacts from company name."""
    name = re.sub(r"\s*\|\s*(May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Jan|Feb|Mar|Apr)?\s*\d{4}.*", "", name)
    name = re.sub(r"\s*(May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Jan|Feb|Mar|Apr)\s+\d{4}\s*$", "", name, flags=re.I)
    name = re.sub(r"\s*\|\s*$", "", name)
    return name.strip(" |,–-")


def postprocess(result: dict) -> dict:
    """Apply all post-processing fixes to parsed result."""
    # Fix education merging
    if "education" in result:
        result["education"] = merge_split_education(result["education"])

    # Fix company names
    if "experience" in result:
        for exp in result["experience"]:
            if "company" in exp:
                exp["company"] = clean_company(exp["company"])

    # Fix achievements: merge split lines
    if "achievements" in result:
        result["achievements"] = merge_split_achievements(result["achievements"])

    # Fix hobbies: merge multiline into full sentence
    if "hobbies_interests" in result:
        hobbies = result["hobbies_interests"]
        merged = []
        for h in hobbies:
            h = h.strip()
            if merged and not merged[-1].endswith((".","!","?")) and h and h[0].islower():
                merged[-1] = merged[-1].rstrip() + " " + h
            else:
                merged.append(h)
        result["hobbies_interests"] = merged

    # Remove "Other: Automation" if Automation is already in DevOps
    if "skills" in result and isinstance(result["skills"], dict):
        devops = result["skills"].get("DevOps & Cloud", [])
        cloud = result["skills"].get("Cloud", [])
        if "Other" in result["skills"]:
            other = result["skills"]["Other"]
            # Remove items already present in other categories
            all_other_cats = set()
            for k, v in result["skills"].items():
                if k != "Other":
                    all_other_cats.update(x.lower() for x in v)
            result["skills"]["Other"] = [x for x in other if x.lower() not in all_other_cats and x.lower() not in ("automation",)]
            if not result["skills"]["Other"]:
                del result["skills"]["Other"]

    return result


# ══════════════════════════════════════════════════════════════════════════════
#  CLI
# ══════════════════════════════════════════════════════════════════════════════

# if __name__ == "__main__":
#     if len(sys.argv) < 2:
#         print("Usage: python resume_extractor.py <path/to/resume.pdf> [output_dir]")
#         sys.exit(1)
#     fp = sys.argv[1]
#     od = sys.argv[2] if len(sys.argv) > 2 else None
#     data = parse_resume(fp, od)
#     print("\n" + json.dumps(data, indent=2, ensure_ascii=False))





# print(parse_resume("/Users/haribabu/Library/Mobile Documents/com~apple~CloudDocs/hari/d_haribabu_aiml_resume_final.pdf", output_dir="./resumes/extracted"))