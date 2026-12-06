"""Shared helpers for profile_csv.py and build_warehouse.py.

verify.py deliberately does NOT import this module: its pandas path must
not share parsing code with the SQL path it checks.

Standard library only.
"""

import csv
import json
import os
import re
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

csv.field_size_limit(16 * 1024 * 1024)

ROLES = ["deal_id", "deal_name", "company", "owner", "stage", "amount", "currency",
         "created_date", "close_date", "last_activity_date", "source", "notes"]
DATE_ROLES = ["created_date", "close_date", "last_activity_date"]
STATUSES = ("open", "won", "lost")


# --------------------------------------------------------------------------
# I/O contract: JSON on stdout, readable errors on stderr, non-zero on failure
# --------------------------------------------------------------------------

def setup_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def emit(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


class UserError(Exception):
    """A problem the user must fix (bad input, refused build). Exit code 2."""


def fail(script, msg, code=2):
    print(f"{script}: error: {msg}", file=sys.stderr)
    sys.exit(code)


# --------------------------------------------------------------------------
# Encoding, delimiter, reading
# --------------------------------------------------------------------------

def detect_encoding(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "latin-1"


def _count_outside_quotes(line, ch):
    n, in_q = 0, False
    for c in line:
        if c == '"':
            in_q = not in_q
        elif c == ch and not in_q:
            n += 1
    return n


def detect_delimiter(path, encoding):
    with open(path, encoding=encoding, newline="") as f:
        header = f.readline()
    counts = {d: _count_outside_quotes(header, d) for d in (",", ";", "\t")}
    best = max(counts, key=counts.get)
    if counts[best] == 0:
        raise UserError("could not detect a delimiter (no comma, semicolon or tab in the header line)")
    return best, counts


def read_rows(path, encoding, delimiter):
    """Return (header, records). records = list of (row_num, start_line, cells).
    row_num is the 1-based data record index; start_line the physical line."""
    try:
        f = open(path, encoding=encoding, newline="")
    except OSError as e:
        raise UserError(f"cannot open {path}: {e.strerror}")
    with f:
        reader = csv.reader(f, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            raise UserError("the file is empty")
        except UnicodeDecodeError:
            raise UserError(f"file is not valid {encoding}; set 'encoding' in the mapping")
        header = [h.strip() for h in header]
        records = []
        row_num = 0
        start = reader.line_num + 1
        try:
            for cells in reader:
                if not cells or (len(cells) == 1 and cells[0].strip() == "" and len(header) > 1):
                    start = reader.line_num + 1
                    continue  # blank physical line - not a record
                row_num += 1
                records.append((row_num, start, cells))
                start = reader.line_num + 1
        except UnicodeDecodeError:
            raise UserError(f"file is not valid {encoding}; set 'encoding' in the mapping")
        except csv.Error as e:
            raise UserError(f"CSV structure error near line {reader.line_num}: {e}")
    dupes = {h for h in header if header.count(h) > 1}
    if dupes:
        raise UserError(f"duplicate column headers: {sorted(dupes)}")
    return header, records


# --------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------

_TIME = r"(?:([ T])(\d{1,2}):(\d{2})(?::(\d{2}))?)?"
ISO_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})" + _TIME + r"$")
NUM_RE = re.compile(r"^(\d{1,2})([/.\-])(\d{1,2})\2(\d{4}|\d{2})" + _TIME + r"$")


def _valid(y, m, d):
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


def _time_suffix(sep, has_sec):
    if sep is None:
        return ""
    return f"{sep}%H:%M" + (":%S" if has_sec else "")


def looks_like_date(v):
    v = v.strip()
    return bool(ISO_RE.match(v) or NUM_RE.match(v))


def analyze_dates(values):
    """Count values consistent only with DD/MM, only with MM/DD, ISO, ambiguous
    (both valid), invalid and unrecognised. Never picks silently: when the
    evidence does not single out one order, `ambiguous` is True."""
    iso = only_dm = only_md = both = invalid = unrecognized = blank = 0
    iso_patterns, num_patterns = set(), set()
    for raw in values:
        v = raw.strip()
        if not v:
            blank += 1
            continue
        m = ISO_RE.match(v)
        if m:
            if _valid(int(m.group(1)), int(m.group(2)), int(m.group(3))):
                iso += 1
                iso_patterns.add(("%Y-%m-%d", _time_suffix(m.group(4), m.group(7) is not None)))
            else:
                invalid += 1
            continue
        m = NUM_RE.match(v)
        if not m:
            unrecognized += 1
            continue
        a, sep, b, y = int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)
        yy = int(y) if len(y) == 4 else 2000 + int(y)
        dm, md = _valid(yy, b, a), _valid(yy, a, b)
        num_patterns.add((sep, len(y), _time_suffix(m.group(5), m.group(8) is not None)))
        if dm and md:
            both += 1
        elif dm:
            only_dm += 1
        elif md:
            only_md += 1
        else:
            invalid += 1

    def fmts(order):
        out = [p + t for p, t in sorted(iso_patterns)]
        for sep, ylen, t in sorted(num_patterns):
            yf = "%Y" if ylen == 4 else "%y"
            first, second = ("%d", "%m") if order == "DM" else ("%m", "%d")
            out.append(f"{first}{sep}{second}{sep}{yf}{t}")
        return out

    ambiguous, reason = False, None
    if num_patterns:
        if only_dm and not only_md:
            candidates = [fmts("DM")]
        elif only_md and not only_dm:
            candidates = [fmts("MD")]
        elif only_dm and only_md:
            ambiguous, reason = True, (f"mixed evidence: {only_dm} value(s) valid only as DD/MM and "
                                       f"{only_md} only as MM/DD - the column may mix formats")
            candidates = [fmts("DM"), fmts("MD")]
        else:
            ambiguous, reason = True, (f"all {both} day/month value(s) are valid both as DD/MM and MM/DD; "
                                       "the data cannot tell them apart - ask the user")
            candidates = [fmts("DM"), fmts("MD")]
    else:
        candidates = [fmts("DM")] if iso_patterns else []
    return {
        "non_blank": iso + only_dm + only_md + both + invalid + unrecognized,
        "blank": blank, "iso": iso, "only_dd_mm": only_dm, "only_mm_dd": only_md,
        "ambiguous_values": both, "invalid": invalid, "unrecognized": unrecognized,
        "date_format_candidates": candidates, "ambiguous": ambiguous, "ambiguity_reason": reason,
    }


def format_order(fmt):
    """'DM', 'MD' or None (ISO / no day-month pair) for a strptime format."""
    i, j = fmt.find("%d"), fmt.find("%m")
    if i < 0 or j < 0 or fmt.find("%Y") == 0:
        return None
    return "DM" if i < j else "MD"


def parse_date(value, formats):
    """Exact strptime against each format in order. Returns ISO date or raises ValueError."""
    v = value.strip()
    for fmt in formats:
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(v)


# --------------------------------------------------------------------------
# Amounts
# --------------------------------------------------------------------------

SPACES = "    "
KNOWN_SYMBOLS = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR",
                 "R$": "BRL", "C$": "CAD", "A$": "AUD", "CHF": "CHF", "kr": None, "zł": "PLN"}
CODE_RE = re.compile(r"(?<![A-Za-z])([A-Z]{3})(?![A-Za-z])")


def _strip_currency(s, symbols):
    """Remove currency codes/symbols. Returns (rest, currency or None, unknown_symbol or None)."""
    cur = None
    m = CODE_RE.search(s)
    if m:
        cur = m.group(1)
        s = s[:m.start()] + s[m.end():]
    for sym in sorted(symbols, key=len, reverse=True):
        if sym and sym in s:
            code = symbols[sym]
            if cur and code and cur != code:
                raise ValueError(f"conflicting currency markers {cur!r} and {sym!r}")
            cur = cur or code
            s = s.replace(sym, "", 1)
    leftover = re.sub(r"[\d.,()\-+" + SPACES + r"']", "", s)
    return s, cur, (leftover or None)


def parse_amount(raw, decimal, thousands, symbols):
    """Parse one amount cell with an explicit style. Returns (value, currency) or
    (None, None) for blank; raises ValueError if it does not fit the style."""
    s = raw.strip()
    if not s:
        return None, None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    s, cur, unknown = _strip_currency(s, symbols)
    if unknown:
        raise ValueError(f"unrecognised symbol {unknown!r}")
    s = s.strip(SPACES)
    if s.startswith("-") or s.endswith("-"):
        if neg:
            raise ValueError("double negative")
        neg, s = True, s.strip("-").strip(SPACES)
    if thousands == " ":
        for sp in SPACES:
            s = s.replace(sp, " ")
    elif any(sp in s for sp in SPACES):
        raise ValueError("unexpected space inside number")
    t, d = re.escape(thousands) if thousands else None, re.escape(decimal)
    pat = r"^\d+(?:" + d + r"\d+)?$"
    if t:
        pat = r"^(?:\d{1,3}(?:" + t + r"\d{3})+|\d+)(?:" + d + r"\d+)?$"
    if not re.match(pat, s):
        raise ValueError("does not match the amount style")
    if thousands:
        s = s.replace(thousands, "")
    s = s.replace(decimal, ".")
    try:
        val = Decimal(s)
    except InvalidOperation:
        raise ValueError("not a number")
    return float(-val if neg else val), cur


def analyze_amounts(values):
    symbols_seen, codes_seen = {}, {}
    votes = {"dot_decimal": 0, "comma_decimal": 0, "space_thousands": 0, "ambiguous": 0, "plain": 0}
    parens = negatives = blank = 0
    for raw in values:
        v = raw.strip()
        if not v:
            blank += 1
            continue
        if v.startswith("(") and v.endswith(")"):
            parens += 1
        if "-" in v:
            negatives += 1
        for c in CODE_RE.findall(v):
            codes_seen[c] = codes_seen.get(c, 0) + 1
        for sym in sorted(KNOWN_SYMBOLS, key=len, reverse=True):
            if len(sym) < 3 and sym in v and not sym.isalpha():
                symbols_seen[sym] = symbols_seen.get(sym, 0) + 1
                break
        core = re.sub(r"[^\d.," + SPACES + r"]", "", v).strip(SPACES)
        has_space = any(sp in core for sp in SPACES)
        if "." in core and "," in core:
            votes["dot_decimal" if core.rfind(".") > core.rfind(",") else "comma_decimal"] += 1
        elif "," in core or "." in core:
            sep = "," if "," in core else "."
            tail = core.rsplit(sep, 1)[1]
            if core.count(sep) > 1:
                votes["comma_decimal" if sep == "." else "dot_decimal"] += 1
            elif len(tail) in (1, 2):
                votes["comma_decimal" if sep == "," else "dot_decimal"] += 1
            elif len(tail) == 3 and not has_space:
                votes["ambiguous"] += 1
            else:
                votes["comma_decimal" if sep == "," else "dot_decimal"] += 1
            if has_space:
                votes["space_thousands"] += 1
        else:
            votes["space_thousands" if has_space else "plain"] += 1

    if votes["dot_decimal"] and not votes["comma_decimal"]:
        style = {"decimal": ".", "thousands": " " if votes["space_thousands"] else ","}
        label, amb = "1,234.56", False
    elif votes["comma_decimal"] and not votes["dot_decimal"]:
        style = {"decimal": ",", "thousands": " " if votes["space_thousands"] else "."}
        label, amb = ("1 234,56" if votes["space_thousands"] else "1.234,56"), False
    elif not votes["dot_decimal"] and not votes["comma_decimal"] and not votes["ambiguous"]:
        style = {"decimal": ".", "thousands": " " if votes["space_thousands"] else ""}
        label, amb = "plain digits (no decimal separator seen)", False
    else:
        style, label, amb = None, "ambiguous", True

    sym_map = {s: KNOWN_SYMBOLS[s] for s in symbols_seen if KNOWN_SYMBOLS.get(s)}
    unparseable, examples = 0, []
    if style:
        for raw in values:
            if not raw.strip():
                continue
            try:
                parse_amount(raw, style["decimal"], style["thousands"], sym_map)
            except ValueError:
                unparseable += 1
                if len(examples) < 5:
                    examples.append(raw.strip()[:40])
    return {
        "blank": blank, "symbols": symbols_seen, "currency_codes": codes_seen,
        "parentheses_negatives": parens, "minus_negatives": negatives,
        "style_votes": votes, "detected_style": label, "ambiguous": amb,
        "proposed_style": style, "proposed_currency_symbols": sym_map,
        "unparseable_under_proposed_style": unparseable, "unparseable_examples": examples,
    }


# --------------------------------------------------------------------------
# PII / free text / role inference
# --------------------------------------------------------------------------

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[\d\s().\-]{7,}$")
PII_HEADER_WORDS = ("email", "e-mail", "mail", "phone", "mobile", "tel", "contact", "owner",
                    "first name", "last name", "full name", "rep", "assigned", "salesperson",
                    "commercial", "address", "person")


def norm_header(h):
    return re.sub(r"[^\w]+", " ", h.casefold()).strip()


def shape(v, limit=24):
    out = []
    for c in v[:limit]:
        out.append("9" if c.isdigit() else "A" if c.isupper() else "a" if c.isalpha() else c)
    return "".join(out) + ("…" if len(v) > limit else "")


def pii_kind(header, values):
    nb = [v.strip() for v in values if v.strip()]
    if nb:
        if sum(bool(EMAIL_RE.match(v)) for v in nb) / len(nb) >= 0.5:
            return "email"
        if sum(bool(PHONE_RE.match(v)) and sum(c.isdigit() for c in v) >= 7
               and not looks_like_date(v) for v in nb) / len(nb) >= 0.5:
            return "phone"
    h = " " + norm_header(header) + " "
    for w in PII_HEADER_WORDS:
        if f" {w} " in h or (len(w) > 4 and w in h):
            return "person_name_or_contact"
    return None


def is_free_text(values):
    nb = [v for v in values if v.strip()]
    if not nb:
        return False
    avg = sum(len(v) for v in nb) / len(nb)
    return avg > 40 or any("\n" in v or "\r" in v for v in nb)


SYNONYMS = {
    "deal_id": ["record id", "deal id", "id", "opportunity id", "deal_id", "lead id", "deal number"],
    "deal_name": ["deal name", "opportunity name", "deal", "opportunity", "deal title"],
    "company": ["company", "company name", "account", "account name", "organization",
                "organisation", "société", "societe", "entreprise", "client", "customer"],
    "owner": ["deal owner", "owner", "sales rep", "rep", "account owner", "assigned to",
              "salesperson", "commercial", "opportunity owner", "owner name"],
    "stage": ["deal stage", "stage", "pipeline stage", "étape", "etape", "phase", "status", "stage name"],
    "amount": ["amount", "deal value", "value", "revenue", "montant", "deal amount", "price", "deal size"],
    "currency": ["currency", "devise", "currency code", "deal currency"],
    "created_date": ["create date", "created date", "created", "created at", "date created",
                     "date de création", "date de creation", "creation date", "open date", "created on"],
    "close_date": ["close date", "closed date", "close", "expected close date", "date de clôture",
                   "date de cloture", "closed at", "closed on", "won date"],
    "last_activity_date": ["last activity date", "last activity", "last contacted",
                           "last touch", "last activity at", "last engagement date"],
    "source": ["source", "original source", "lead source", "deal source", "channel", "origine",
               "source type"],
    "notes": ["notes", "note", "description", "comments", "comment", "details", "memo", "next step"],
}


def infer_role(header, inferred_type, free_text):
    h = norm_header(header)
    for role, syns in SYNONYMS.items():
        if h in (norm_header(s) for s in syns):
            return role, 0.9
    best = None
    for role, syns in SYNONYMS.items():
        for s in syns:
            ns = norm_header(s)
            if len(ns) >= 4 and (f" {ns} " in f" {h} "):
                if best is None or len(ns) > best[2]:
                    best = (role, 0.6, len(ns))
    if best:
        return best[0], best[1]
    if free_text:
        return "notes", 0.4
    return "ignore", 0.3


# --------------------------------------------------------------------------
# Working directory hygiene
# --------------------------------------------------------------------------

def ensure_gitignore(out_dir):
    """If out_dir is inside a git work tree, make sure it is git-ignored.
    Returns a short dict describing what happened."""
    out_abs = os.path.abspath(out_dir)
    cur = out_abs
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            root = cur
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            return {"git_repo": False}
        cur = parent
    rel = os.path.relpath(out_abs, root).replace(os.sep, "/").strip("/")
    if rel in ("", "."):
        return {"git_repo": True, "added": False, "note": "output dir is the repo root; not adding"}
    pattern = rel + "/"
    gi = os.path.join(root, ".gitignore")
    lines = []
    if os.path.exists(gi):
        with open(gi, encoding="utf-8", errors="replace") as f:
            lines = [ln.strip() for ln in f]
    if any(ln in (rel, pattern, "/" + rel, "/" + pattern) for ln in lines):
        return {"git_repo": True, "added": False, "pattern": pattern, "already_present": True}
    with open(gi, "a", encoding="utf-8") as f:
        if lines and lines[-1] != "":
            f.write("\n")
        f.write(f"# crm-sales-analyst working files (may contain personal data)\n{pattern}\n")
    return {"git_repo": True, "added": True, "pattern": pattern, "gitignore": gi}
