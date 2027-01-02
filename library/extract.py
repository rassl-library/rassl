"""Turn lines of text read from a cover into title, author, publisher, year and ISBN. Rules only, no AI."""
import re

LANGS = {"si": "Sinhala", "ta": "Tamil", "en": "English"}
PUBLISHER = re.compile(r"\b(press|publish\w*|publications?|printers?|printing|books|services|university|institute|society|"
                       r"department|ministry|ltd|limited|pvt|& co|& sons|& bros|company)\b|ප්\u200d?රකාශ|මුද්\u200d?රණාල|"
                       r"පොත්[\u200c\u200d]?\s*(?:හල|මැදුර|සමාගම)|"
                       r"සමාගම|பதிப்பக|வெளியீ|அச்சக", re.I)
BY = re.compile(r"^\s*(?:written|translated|edited|compiled|selected|introduced|retold|with an introduction)?"
                r"(?:\s*(?:and|&)\s*(?:translated|edited|annotated|compiled))?\s*\bby\b[\s:.-]*"
                # "A NOVEL BY" in spaced capitals is often read as one word
                r"|^\s*an?\s*(?:novel|novella|story|play|memoir|biography|collection)\s*by\b[\s:.-]*", re.I)
NOT_NAME = {"the", "of", "and", "in", "on", "a", "an", "to", "for", "from", "with", "history", "edition", "volume",
            "vol", "revised", "introduction", "ceylon", "lanka", "india", "part", "new", "illustrated", "isbn"}


def isbn13(s):
    """Return a valid ISBN-13 for an ISBN-10 or ISBN-13, or None when the check digit is wrong."""
    s = re.sub(r"[^0-9Xx]", "", s or "").upper()
    if len(s) == 10 and re.fullmatch(r"\d{9}[\dX]", s):
        if sum((10 - i) * (10 if ch == "X" else int(ch)) for i, ch in enumerate(s)) % 11:
            return None
        s = "978" + s[:9]
        return s + str(-sum(int(ch) * (1, 3)[i % 2] for i, ch in enumerate(s)) % 10)
    if len(s) == 13 and s.isdigit() and s[:3] in ("978", "979"):
        if sum(int(ch) * (1, 3)[i % 2] for i, ch in enumerate(s)) % 10 == 0:
            return s
    return None


def find_isbn(text):
    """Look for a printed ISBN, undoing letter/digit mix-ups. The check digit guards against bad guesses."""
    swap = str.maketrans("OoQDIl|SBZ", "0000111582")
    for m in re.finditer(r"[I1l|][S5][B8][NM][^\dOIl]{0,12}([\dOoQDIl|SBZXx][\dOoQDIl|SBZXx\s.\-–—]{8,20})", text):
        chunk = re.sub(r"[\s.\-–—]", "", m[1].translate(swap))
        for n in (13, 10):
            got = isbn13(chunk[:n]) if len(chunk) >= n else None
            if got:
                return got
    for m in re.finditer(r"97[89][\d\s\-–]{10,16}", text):
        got = isbn13(re.sub(r"\D", "", m[0])[:13])
        if got:
            return got
    return None


def other_isbns(text):
    """Every further ISBN the photos could hold: a second printed one, or the digits under a barcode with one misread.

    Books do get printed with a wrong ISBN, often that of another title in the series. These are only candidates:
    the caller must check that the record found for one agrees with the cover.
    """
    out = []
    for m in re.finditer(r"(?<!\d)97[89](?:[\s\-–]?\d){10}(?!\d)", text):
        d = re.sub(r"\D", "", m[0])
        if isbn13(d):
            out.insert(0, d)
            continue
        for i in range(3, 13):
            out += [s for alt in {"3": "8", "8": "3", "1": "7", "7": "1", "5": "6", "6": "5", "0": "8"}.get(d[i], "")
                    if (s := isbn13(d[:i] + alt + d[i + 1:]))]
    return list(dict.fromkeys(out))[:4]


def script(text):
    si, ta = len(re.findall("[\u0d80-\u0dff]", text)), len(re.findall("[\u0b80-\u0bff]", text))
    la = len(re.findall("[A-Za-z]", text))
    return max((si, "si"), (ta, "ta"), (la, "en"))[1] if si + ta + la else ""


def tidy(s):
    s = " ".join(s.split()).strip(" .,:;-–|*_\"“”'‘’\u200b\u200c\u200d")
    return s.title().replace("'S", "'s") if s.isupper() and len(s) > 4 else s


def looks_like_name(t):
    w = [x.strip(",;:|") for x in t.split() if re.search(r"[^\W\d_]", x)]
    if not 2 <= len(w) <= 6 or re.search(r"\d", t) or PUBLISHER.search(t):
        return False
    return not any(x.lower().strip(".") in NOT_NAME for x in w) and all(x[:1].isupper() or script(x) != "en" for x in w)


def guess(front, others=()):
    """front: [{text, h, y, conf}] in reading order. others: text lines from the back and title pages."""
    lines = [l for l in front if len(re.sub(r"[\W\d_]", "", l["text"])) >= 2 and l["conf"] >= .5]
    # Some titles are only a number (08:45, 1984). Believe it when it is read clearly and is the largest thing there.
    tallest = max((l["h"] for l in lines), default=0)
    lines = [l for l in front if l in lines or (l["conf"] >= .9 and l["h"] > 1.25 * tallest
                                                and re.fullmatch(r"\d[\d\s:.,/-]{0,8}\d", l["text"]))]
    out = {}
    back = [l["text"] for l in others]
    everything = "\n".join([l["text"] for l in front] + back)
    if lines:
        pub = [l for l in lines if PUBLISHER.search(l["text"])]
        body = [l for l in lines if l not in pub] or lines
        top = max(l["h"] for l in body)
        i = next(k for k, l in enumerate(body) if l["h"] == top)
        a = b = i   # the title is the run of large lines around the largest one
        while a > 0 and body[a - 1]["h"] >= .74 * top and not looks_like_name(body[a - 1]["text"]):
            a -= 1
        while b + 1 < len(body) and body[b + 1]["h"] >= .74 * top and not BY.match(body[b + 1]["text"]):
            b += 1
        out["title"] = tidy(" ".join(l["text"] for l in body[a:b + 1]))
        rest = body[:a] + body[b + 1:]
        author = ""
        for k, l in enumerate(rest):
            if BY.match(l["text"]):
                author = BY.sub("", l["text"]) or (rest[k + 1]["text"] if k + 1 < len(rest) else "")
                break
        if not author:
            # A Sinhala or Tamil line has no capitals to go by; five full words or more are a subtitle, not a name.
            names = [l for l in rest if looks_like_name(l["text"])
                     and (script(l["text"]) == "en" or sum(not w.endswith(".") for w in l["text"].split()) <= 4)]
            if names:
                # In Sinhala and Tamil a subtitle can look like a name; the author is usually the last such line.
                author = names[-1]["text"] if script(names[0]["text"]) != "en" else max(names, key=lambda l: l["h"])["text"]
        out["author"] = tidy(author)
        if pub:
            out["publisher"] = tidy(pub[-1]["text"])
        out["language"] = LANGS.get(script(out["title"]), "")
        if not script(out["title"]):   # a number is in no language, so go by the rest of the cover
            out["language"] = LANGS.get(script(" ".join(l["text"] for l in lines if script(l["text"]) != "en")), "")
    if not out.get("publisher"):
        p = [t for t in back if PUBLISHER.search(t) and len(t) < 70 and not re.search(r"\d{4}", t)]
        out["publisher"] = tidy(p[0]) if p else ""
    m = (re.search(r"(?:©|\(c\)|copyright|published|printed|edition|impression|මුද්\u200d?රණ|பதிப்பு)\D{0,40}(1[5-9]\d\d|20[0-4]\d)", everything, re.I)
         or re.search(r"(?<![\d-])(1[5-9]\d\d|20[0-4]\d)(?![\d-])", "\n".join(l["text"] for l in front)))
    out["year"] = m[1] if m else ""
    return {k: v for k, v in out.items() if v}
