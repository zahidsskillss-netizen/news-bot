"""
د خبرونو اتومات روباټ — Ghora Graphics
له RSS فیډونو تازه خبرونه راټولوي او په ټلګرام چینل کې یې خپروي.
"""
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import feedparser
import requests

from card import make_card
import fb

# PROFILE: د بل چینل لپاره (لکه «cricket») — خپل config، سرچینې، تاریخچه، لوګو او روباټ
PROFILE = os.environ.get("PROFILE", "").strip()
_SUFFIX = f"_{PROFILE}" if PROFILE else ""
_CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"config{_SUFFIX}.json")
try:
    with open(_CFG_PATH, encoding="utf-8") as _f:
        _CFG = json.load(_f)
except (FileNotFoundError, json.JSONDecodeError):
    _CFG = {}


def setting(name):
    """لومړی GitHub Secrets، که نه وي نو config.json"""
    return (os.environ.get(name) or _CFG.get(name) or "").strip()


TOKEN = setting("TELEGRAM_BOT_TOKEN")
MAIN_TOKEN = TOKEN                               # د اصلي روباټ Token — د کوډ شوو فایلونو کیلي
if PROFILE:
    # د دې چینل روباټ Token د اصلي روباټ له لارې (/cricket …) کوډ شوی ساتل شوی
    _tok = fb._decrypt(os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{PROFILE}_token.enc"), MAIN_TOKEN)
    TOKEN = (_tok or {}).get("token", "")
CHANNEL = setting("TELEGRAM_CHANNEL")          # لکه: @mynewschannel
SIGNATURE = setting("CHANNEL_SIGNATURE")       # د هر پوسټ په پای کې (اختیاري)
CARD_STYLE = setting("CARD_STYLE") or "1"   # 1-5، یا "auto" چې هر ځل بدل شي
FB_PAGE_NAME = setting("FB_PAGE_NAME")         # که څو پاڼې لرئ، د پاڼې نوم
if PROFILE and not CHANNEL:                       # چینل د /connect په وخت پخپله موندل شوی
    CHANNEL = (_tok or {}).get("channel", "")
if not SIGNATURE and setting("SIGNATURE_EMOJI") and CHANNEL.startswith("@"):
    SIGNATURE = f"{setting('SIGNATURE_EMOJI')} {CHANNEL}"
HANDLE = setting("CARD_HANDLE") or ("t.me/" + CHANNEL.lstrip("@") if CHANNEL else "")  # پر کارت لیکل کېږي
if setting("CARD_HEADER"):
    os.environ["CARD_HEADER"] = setting("CARD_HEADER")
if setting("CARD_LOGO"):
    os.environ["CARD_LOGO"] = setting("CARD_LOGO")
if setting("OUTPUT_LANG"):
    os.environ["CARD_LANG"] = setting("OUTPUT_LANG")
MAX_PER_RUN = 1                                                  # په هر ځل یو خبر
MIN_GAP_MIN = int(setting("MIN_GAP_MIN") or 20)                   # د دوو خبرونو ترمنځ لږ تر لږه دقیقې
MIN_SCORE = int(setting("MIN_SCORE") or 4)                        # له دې ټیټ ارزښت خبرونه نه خپرېږي
MAX_AGE_H = int(setting("MAX_AGE_H") or 8)                         # له دې زاړه خبرونه پرېښودل کېږي
REQUIRE_PHOTO = (setting("REQUIRE_PHOTO") or "").lower() in ("1", "true", "yes")
PRIORITY_WORDS = [w.strip().lower() for w in setting("PRIORITY_WORDS").split(",") if w.strip()]
# FULL_ARTICLE: لنډ خبر نه، بلکې د مقالې بشپړ متن (ټولې لارښوونې/ګامونه) په پښتو کې
FULL_ARTICLE = (setting("FULL_ARTICLE") or "").lower() in ("1", "true", "yes")
MIN_ARTICLE_CHARS = int(setting("MIN_ARTICLE_CHARS") or 700)     # له دې لنډ متن «نیمګړی» ګڼل کېږي
BOT_NAME = setting("BOT_NAME")                                    # د روباټ ښکاره نوم (په چینل کې د لاسلیک په توګه)


def _html(r):
    """د پاڼې متن په سم کوډ (ډېری پښتو پاڼې UTF-8 دي، خو سرپاڼه یې نه وايي)."""
    try:
        return r.content.decode("utf-8")
    except UnicodeDecodeError:
        return r.text


class _Feed:
    def __init__(self, entries):
        self.entries = entries


def scrape_list(spec):
    """«پاڼه|د لینک بڼه» — د یوې ویب‌پاڼې د خبرونو لیست (لکه ACB) RSS ته ورته کوي.
    سرلیک له لینک یا پاڼې؛ متن او انځور وروسته له page_info."""
    from html import unescape
    from urllib.parse import urljoin
    page, _, pat = spec.partition("|")
    r = requests.get(page.strip(), headers=UA, timeout=30)
    r.raise_for_status()
    out, seen_l = [], set()
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', _html(r), re.S | re.I):
        href = urljoin(page, unescape(m.group(1)))
        if pat and pat.strip() not in href:
            continue
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", unescape(m.group(2)))).strip()
        if href in seen_l and not text:
            continue
        if href in seen_l:
            for e in out:                      # که لومړی لینک بې متنه و (انځور)، سرلیک ورزیاتوو
                if e["link"] == href and len(text) > len(e["title"]):
                    e["title"] = text
            continue
        seen_l.add(href)
        out.append({"link": href, "title": text, "summary": ""})
    for e in out[:12]:                         # بې سرلیکه: له پاڼې og:title
        if len(e["title"].split()) < 4:
            try:
                h = _html(requests.get(e["link"], headers=UA, timeout=20))
                t = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', h) or \
                    re.search(r"<title>(.*?)</title>", h, re.S)
                if t:
                    e["title"] = unescape(t.group(1)).split(" | ")[0].strip()
            except Exception:
                pass
    return _Feed([_Entry(e) for e in out[:12] if e["title"]])


class _Entry(dict):
    """feedparser ته ورته (e.get / e.link)."""
    def __getattr__(self, k):
        return self.get(k)


FILTER_WORDS = [w.strip().lower() for w in setting("FILTER_WORDS").split(",") if w.strip()]


def topic_match(entry):
    """د * سرچینو لپاره: FILTER_WORDS (که وي)، که نه کرکټ."""
    if not FILTER_WORDS:
        return is_cricket(entry)
    text = (entry.get("title", "") + " " + entry.get("summary", ""))[:800].lower()
    return any(w in text for w in FILTER_WORDS)


def gnews_url(link):
    """news.google.com/rss/articles/… → د خبر اصلي پته (چې انځور او متن ترې واخیستل شي)."""
    import json as _j
    from urllib.parse import quote, urlparse
    try:
        aid = urlparse(link).path.rstrip("/").split("/")[-1]
        h = {"User-Agent": UA["User-Agent"], "Cookie": "CONSENT=YES+cb.20240101-00-p0.en+FX+000"}
        html = ""
        for base in ("https://news.google.com/articles/", "https://news.google.com/rss/articles/"):
            r = requests.get(base + aid, headers=h, timeout=20)
            if "data-n-a-sg" in r.text:
                html = r.text
                break
        sg = re.search(r'data-n-a-sg="([^"]+)"', html)
        ts = re.search(r'data-n-a-ts="([^"]+)"', html)
        if not (sg and ts):
            print("  gnews: نښې ونه موندل شوې", r.status_code)
            return None
        inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
                 f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{aid}",{ts.group(1)},"{sg.group(1)}"]')
        body = "f.req=" + quote(_j.dumps([[["Fbv4je", inner, None, "generic"]]]))
        r = requests.post("https://news.google.com/_/DotsSplashUi/data/batchexecute", data=body, timeout=20,
                          headers={**h, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
        chunk = r.text.split("\n\n", 1)[1] if "\n\n" in r.text else r.text
        data = _j.loads(chunk)
        for row in data:
            if isinstance(row, list) and len(row) > 2 and row[1] == "Fbv4je" and row[2]:
                url = _j.loads(row[2])[1]
                if url.startswith("http"):
                    return url
        print("  gnews: ځواب کې لینک نه و")
    except Exception as ex:
        print("  gnews:", ex)
    return None


def priority(entry):
    """لومړیتوب: که PRIORITY_WORDS وي (لکه د افغانستان کرکټ)، هغه؛ که نه، کرکټ."""
    if not PRIORITY_WORDS:
        return is_cricket(entry)
    text = (entry.get("title", "") + " " + entry.get("summary", ""))[:800].lower()
    return any(w in text for w in PRIORITY_WORDS)
GEMINI_KEY = setting("GEMINI_API_KEY")         # اختیاري: د AI لنډیز/ژباړې لپاره
GEMINI_MODELS = [m for m in [setting("GEMINI_MODEL"), "gemini-flash-latest", "gemini-3.8-flash", "gemini-flash-lite-latest"] if m]
DRY_RUN = os.environ.get("DRY_RUN") == "1"                        # یوازې ازموینه، نشر نه کوي

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, f"posted{_SUFFIX}.json")
FEEDS_FILE = os.path.join(HERE, f"feeds{_SUFFIX}.txt")
BRAND = setting("BRAND") or "بصرام ټي وي"
AI_FOCUS = setting("AI_FOCUS")                  # د چینل ځانګړی موضوع (لکه یوازې کرکټ)
UA = {"User-Agent": "Mozilla/5.0 (GhoraNewsBot)"}


# ---------- مرستندویه ----------
def set_channel_photo():
    """که CHANNEL_PHOTO بدل شوی وي، د چینل انځور (پروفایل) پخپله بدلوي."""
    path = setting("CHANNEL_PHOTO")
    if not path or DRY_RUN or not TOKEN:
        return
    path = os.path.join(HERE, path)
    if not os.path.exists(path):
        return
    import hashlib
    h = hashlib.sha1(open(path, "rb").read()).hexdigest()[:12] + CHANNEL
    st = load_state()
    if st.get("channel_photo") == h:
        return
    with open(path, "rb") as f:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/setChatPhoto", data={"chat_id": CHANNEL},
                          files={"photo": f}, timeout=60).json()
    print("🖼️ د چینل انځور:", "بدل شو" if r.get("ok") else r.get("description"))
    if r.get("ok"):
        st["channel_photo"] = h
        save_state(st)


def load_feeds():
    feeds = []
    with open(FEEDS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "|" not in line:
                continue
            name, url = [p.strip() for p in line.split("|", 1)]
            feeds.append((name, url))      # که نوم په * پای ته رسېږي: یوازې د کرکټ خبرونه
    return feeds


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"posted": []}


def save_state(state):
    state["posted"] = state["posted"][-3000:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=0)


def clean_text(raw, limit=350):
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0]
        text = cut + "…"
    return text


def find_image(entry):
    for key in ("media_content", "media_thumbnail"):
        for m in entry.get(key, []) or []:
            if m.get("url"):
                return m["url"]
    for enc in entry.get("enclosures", []) or []:
        if (enc.get("type") or "").startswith("image") and enc.get("href"):
            return enc["href"]
    texts = [entry.get("summary", "") or ""] + [c.get("value", "") for c in entry.get("content", []) or []]
    for tx in texts:
        m = re.search(r'<img[^>]+src=["\']([^"\']+)', tx)
        if m:
            return m.group(1)
    return None


def is_news(entry):
    """راډیويي/ویډیويي پروګرامونه او ډېر لنډ سرلیکونه پرېږدي."""
    for enc in entry.get("enclosures", []) or []:
        if (enc.get("type") or "").startswith(("audio", "video")):
            return False
    link = entry.get("link", "") or ""
    if any(x in link for x in ("/av/", "/audio/", "/video/", "/z/", "/podcast")):
        return False
    title = entry.get("title", "")
    if any(x in title for x in ("درسي ساعت", "د درس ساعت", "درس ساعت", "خبري ګړۍ", "ورځني خبرونه", "خبرونه -", "پروګرام")):
        return False
    return len(title.split()) >= 4


def _meta_tags(t):
    """د پاڼې ټول <meta> ټګونه (د خاصیتونو ترتیب هر ډول چې وي)."""
    out = {}
    for tag in re.findall(r"<meta\s[^>]*>", t, re.I):
        attrs = dict((k.lower(), v) for k, _, v in re.findall(r'([\w:-]+)\s*=\s*(["\'])(.*?)\2', tag))
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key and "content" in attrs and key not in out:
            out[key] = html.unescape(attrs["content"])
    return out


def page_info(url):
    """د خبر له پاڼې لنډیز او انځورونه راخلي → (desc, [image urls])."""
    desc, imgs = "", []
    try:
        t = _html(requests.get(url, headers=UA, timeout=20))
        meta = _meta_tags(t)
        for k in ("og:description", "description", "twitter:description"):
            if meta.get(k):
                desc = clean_text(meta[k])
                break
        for k in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src"):
            if meta.get(k) and meta[k] not in imgs:
                imgs.append(meta[k])
        # د مقالې لومړی لوی انځور (که meta نه وي)
        for src in re.findall(r'<img[^>]+(?:data-src|src)=["\']([^"\']+\.(?:jpe?g|png|webp)[^"\']*)', t, re.I)[:6]:
            if not any(x in src.lower() for x in ("logo", "icon", "avatar", "banner", "ads")):
                imgs.append(requests.compat.urljoin(url, src))
    except Exception as e:
        print(f"  ⚠️ پاڼه خلاصه نه شوه: {e}")
    return desc, imgs


def article_text(url, entry=None, limit=7000):
    """د مقالې بشپړ متن: لومړی د RSS بشپړ content، که نه د پاڼې له پراګرافونو."""
    best = ""
    for c in (entry.get("content", []) or []) if entry else []:
        t = clean_text(re.sub(r"</p>|<br\s*/?>|</li>|</h\d>", "\n", c.get("value", "")), 10 ** 6)
        if len(t) > len(best):
            best = t
    if len(best) >= 1500 or not url:
        return best[:limit]
    try:
        page = _html(requests.get(url, headers=UA, timeout=25))
        try:
            import trafilatura
            t = trafilatura.extract(page, include_comments=False, include_tables=True, favor_recall=True) or ""
        except Exception:
            t = ""
        if len(t) < 400:   # بدیل: د <p> او <li> متنونه
            page = re.sub(r"<(script|style|nav|footer|aside|header)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
            paras = [clean_text(x, 2000) for x in re.findall(r"<(?:p|li|h2|h3)[^>]*>(.*?)</(?:p|li|h2|h3)>", page, re.S | re.I)]
            t = "\n".join(x for x in paras if len(x) > 30)
        if len(t) > len(best):
            best = t
    except Exception as ex:
        print(f"  ⚠️ د مقالې متن رانغی: {str(ex)[:80]}")
    return best[:limit]


def download_image(urls, referer=None):
    """له لیست څخه لومړی سم انځور راښکته کوي؛ که ونه شو، None."""
    from io import BytesIO
    from PIL import Image
    if isinstance(urls, str):
        urls = [urls]
    headers = dict(UA)
    if referer:
        headers["Referer"] = referer
    for url in [u for u in urls if u]:
        try:
            r = requests.get(url, headers=headers, timeout=25)
            r.raise_for_status()
            im = Image.open(BytesIO(r.content)).convert("RGB")
            if im.width >= 250 and im.height >= 150:
                im.info["src"] = url
                return im
        except Exception as e:
            print(f"  ⚠️ انځور راښکته نه شو: {str(e)[:80]}")
    print("  🖼️ انځور پیدا نه شو")
    return None


CRICKET_WORDS = ("کرکټ", "کریکټ", "کرېکټ", "کرکټ", "cricket", "ICC", "ACB", "T20", "ټي-ټوینټي",
                 "ټي ټوینټي", "ورلډ کپ", "نړیوال جام", "راشد خان", "نبي", "ګرباز", "ابراهیم زدران",
                 "اکرم", "لوبډله", "ویکټ", "منډې")


def is_cricket(entry):
    text = (entry.get("title", "") + " " + entry.get("summary", ""))[:600]
    return any(w.lower() in text.lower() for w in CRICKET_WORDS[:9]) or \
        sum(w in text for w in CRICKET_WORDS[9:]) >= 2


STOP = set("د په کې ته له او چې دې یې هم دا هغه یو پر سره څخه نه شو شوی شوې شوي کړ کړي کوي وايي ویل وویل "
             "یا تر باندې لپاره اړه کال ورځ نن".split()) | set(
    "the a an of to in on for and or is are was were be been with at by from as its it this that new "
    "how why what your you can will has have now after over into about more".split())


def title_words(t):
    t = re.sub(r"[^\w\s]", " ", t or "")
    return {w for w in t.split() if len(w) > 1 and w not in STOP}


BLOCK = re.compile(r"پاپ\b|پاپ |واتیکان|واتيکان|کلیسا|کليسا|کلیسې|مسیحی|مسیحي|مسيحي|عیسوي|عيسوي|عیسویان|کاتولیک|"
                   r"کرسمس|کریسمس|انجیل|پادری|پادري|کشیش|\bpope\b|vatican|church|christian|christmas", re.I)


_EXTRA = [w.strip() for w in (setting("BLOCK_WORDS") or "").split(",") if w.strip()]
EXTRA_BLOCK = re.compile("|".join(re.escape(w) for w in _EXTRA), re.I) if _EXTRA else None


def blocked(*texts):
    """د کلیسا/پاپ او ورته موضوعاتو خبرونه، او د چینل خپلې منع شوې کلمې (BLOCK_WORDS)."""
    return any(BLOCK.search(t or "") or (EXTRA_BLOCK and EXTRA_BLOCK.search(t or "")) for t in texts)


def fit_caption(title, summary):
    """راپور دومره لنډوي چې له سرلیک او لاسلیک سره د یوه انځور لاندې (۱۰۲۴ توري) ځای شي — په بشپړه جمله پرې کېږي."""
    room = 1024 - len(build_message(title, ""))
    s = summary.strip()
    if len(s) <= room:
        return s
    cut = s[:room]
    end = max(cut.rfind(x) for x in ("۔", ".", "؟", "!", "\n"))
    return (cut[:end + 1] if end > room * 0.5 else cut.rsplit(" ", 1)[0] + "…").strip()


def is_duplicate(title, state):
    """که همدا خبر (له بلې سرچینې یا په بل ډول لیکل شوی) مخکې خپور شوی وي."""
    a = title_words(title)
    if len(a) < 2:
        return False
    for old in state.get("titles", [])[-250:]:
        b = set(old)
        if not b:
            continue
        common = len(a & b)
        if common / max(1, min(len(a), len(b))) >= 0.5 and common >= 2:
            return True
    return False


def remember_title(title, state):
    state.setdefault("titles", []).append(sorted(title_words(title)))
    state["titles"] = state["titles"][-400:]


def entry_time(entry):
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    return time.mktime(t) if t else 0


# ---------- AI ----------
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()            # په GitHub Actions کې پخپله شته
GH_MODEL = os.environ.get("GH_MODEL", "openai/gpt-4.1-mini").strip()

PROMPT = (
    f"ته د «{BRAND}» خبري چینل لیکوال یې. لاندې خبر په بشپړه توګه په خپلو نویو ټکو او "
    "نوې جملې جوړښت سره په روانه، سمه پښتو کې بیا ولیکه. د اصلي متن جملې مه کاپي کوه. "
    "که خبر په بله ژبه وي، پښتو ته یې وژباړه. حقایق، نومونه او شمېرې مه بدلوه، "
    "هېڅ شی ورته مه زیاتوه، خپل نظر مه ورکوه، او د خبري اژانس نوم مه یادوه. "
    "د متن د نشتوالي یا کمښت په اړه هېڅ مه لیکه؛ یوازې له موجودو معلوماتو کار واخله.\n"
    "په دیني موضوعاتو کې درناوی وساته.\n"
    "همدارنګه وټاکه:\n"
    + (("- " + AI_FOCUS + "\n") if AI_FOCUS else "") +
    "- ډول: که دا ریښتینی خبر وي «خبر» ولیکه؛ که درس، پروګرام، اعلان، مرکه‌یي خپرونه، "
    "ورځنۍ لنډیز، سرګرمي یا بل شی وي «نه» ولیکه.\n"
    "- اسلامي: «نامناسب» ولیکه که خبر په لاندې هر یوه کې وي، که نه «مناسب»:\n"
    "  • له اسلامي اصولو سره ټکر: شراب، قمار، فحشا، نڅا، کنسرټونه، د موسیقۍ محفلونه، نوې سندرې یا البومونه، بې‌حیا سرګرمي؛\n"
    "  • د اسلام ضد یا د دین سپکاوی، یا د اسلامي شعائرو په اړه منفي/ملنډې وهونکی خبر؛\n"
    "  • د کلیسا، پاپ، واتیکان، مسیحیت، کرسمس یا د نورو دینونو مذهبي چارو او مشرانو خبرونه؛\n"
    "  • د اسلامي امارت (طالبانو) ضد خبر: نیوکه، تورونه، بندیزونو/محدودیتونو ته منفي کتنه، د مخالفینو "
    "(لکه د پخواني حکومت چارواکو، مقاومت جبهې، د امارت مخالفو ډلو) ادعاوې او بیانونه، یا داسې راپور چې امارت بد معرفي کوي.\n"
    "  شک کې «نامناسب» ولیکه.\n"
    "- ارزښت: له ۱ تر ۱۰ — د افغانانو لپاره دا خبر څومره مهم او په زړه پورې دی (کوچنۍ، محلي، "
    "تفریحي یا بې‌اهمیته پېښې ټیټه نمره؛ افغانستان، سیمه، لوی نړیوال خبرونه او کرکټ لوړه نمره).\n"
    "- تکرار: که دا خبر د لاندې «خپاره شوي خبرونو» له کوم یوه سره **همغه پېښه یا موضوع** وي — که څه هم په بل ډول "
    "لیکل شوی، له بلې سرچینې وي، یا د همغې پېښې غبرګون، تعقیب، نوې شمېرې یا تبصره وي — «هو» ولیکه. "
    "یوازې هغه وخت «نه» چې بشپړه نوې پېښه وي. شک کې «هو» ولیکه.\n"
    "- برخه: یوه کلمه — سیاست، اقتصاد، امنیت، ټولنه، کرکټ، سپورت، روغتیا، ټکنالوژي، نړۍ، نور.\n"
    "ځواب یوازې په دې بڼه ورکړه:\n"
    "ډول: خبر/نه\n"
    "اسلامي: مناسب/نامناسب\n"
    "ارزښت: (شمېره)\n"
    "تکرار: هو/نه\n"
    "برخه: ...\n"
    "سرلیک: (تر ۱۴ ټکو لنډ)\n"
    + ("لنډیز: (بشپړ راپور — لاندې ګوره)\n\n" if FULL_ARTICLE
       else f"لنډیز: {setting('SUMMARY_HINT') or '(۲ یا ۳ لنډې جملې)'}\n\n")
    + ("د «لنډیز» برخه دلته لنډه نه، بلکې **بشپړ او ګټور راپور** وي: د اصلي مقالې ټول مهم معلومات، لاملونه، "
       "ګامونه او لارښوونې په ترتیب سره راوړه، چې لوستونکی یې بې له اصلي سرچینې پوه او عمل پرې وکړای شي. "
       "که مقاله لارښود وي، هر ګام یا لار په جلا کرښه د ▫️ یا ۱. ۲. ۳. په نښه ولیکه. "
       "لومړی یوه لنډه سریزه جمله، بیا اصلي برخې، او په پای کې یوه لنډه پایله. "
       "اوږدوالی: ۱۲۰ تر ۳۲۰ ټکي (که اصلي متن لنډ وي، لنډ یې ولیکه، خو هېڅ شی مه جوړوه). "
       "اعلانونه، د پلورنځیو تخفیفونه، د لیکوال/سایت یادونې او «نور ولولئ» لینکونه مه راوړه. "
       "د دې چینل لپاره ګټور لارښودونه (how-to)، د ستونزو حل لارې او زده‌کړیز راپورونه هم «ډول: خبر» ګڼل کېږي. "
       "یوازې پښتو (او د نومونو لپاره انګلیسي) توري وکاروه. "
       "ژبه: ډېره ساده، روانه او ورځنۍ پښتو ولیکه چې یو عام افغان لوستونکی یې سمدستي پوه شي — لکه یو ملګري ته چې "
       "خبره تشریح کوې. له انګلیسي څخه کلمه په کلمه ژباړه مه کوه؛ مانا یې په خپلو اسانه ټکو ووایه. "
       "مغلق، کتابي یا جوړ شوي اصطلاحات مه کاروه؛ که تخنیکي کلمه اړینه وي، هغه نوم ولیکه چې خلک یې پېژني "
       "(لکه موبایل، چارج، کیمره، اپډېټ) او که اړتیا وي په لنډه یې تشریح کړه. "
       "نېټې په روښانه بڼه ولیکه، لکه «د ډسمبر په ۱۰مه»؛ «لړۍ» مه کاروه، «ماډل» یا «موبایل» ووایه. "
       "د شرکتونو او وسایلو نومونه په هغه بڼه ولیکه چې په افغانستان کې مشهور دي (لکه شیاومي، سامسنګ، اپل). "
       "سرلیک هم ساده او روښانه وي، داسې چې لوستونکی له لومړي ځل پوه شي خبر څه دی. "
       "که اصلي متن یوازې یو لنډ خبر یا اعلان وي چې بشپړ ګټور راپور ترې نه جوړېږي، «ډول: نه» ولیکه.\n\n"
       if FULL_ARTICLE else "")
)


LANG = (setting("OUTPUT_LANG") or "ps").lower()
if LANG == "en":
    PROMPT = (
        f"You are the writer for the «{BRAND}» technology channel. Rewrite the article below completely in your own "
        "words in clear, simple, natural English that an ordinary reader (including non-native speakers) understands "
        "immediately. Do not copy sentences from the original. Never change facts, names or numbers, add nothing, "
        "give no personal opinion, and do not name the news agency or website. Never mention that text is missing.\n"
        + (("- " + AI_FOCUS + "\n") if AI_FOCUS else "") +
        "Also decide:\n"
        "- TYPE: «news» for real news, a useful how-to guide, a fix for a common problem or an educational tech "
        "report; «no» for ads, deals/discount lists, podcasts, promos, or a short teaser that cannot become a complete "
        "useful report.\n"
        "- ISLAMIC: «unsuitable» if the story is mainly about alcohol, gambling, pornography, dating apps, dancing, "
        "concerts, music, songs, singers, films, series, video games/gaming or the entertainment industry (even if "
        "AI/tech related); anything mocking or attacking Islam; church, Pope, Vatican, Christmas or other religions' "
        "affairs; or anything against the Islamic Emirate of Afghanistan. Otherwise «suitable». If unsure: «unsuitable».\n"
        "- SCORE: 1–10, how important and interesting this is for a global tech audience (new devices, AI progress, "
        "useful guides high; stock prices, lawsuits, small business news low).\n"
        "- DUPLICATE: «yes» if it is the same event/topic as any of the «already published» items below (even from "
        "another source, a follow-up or a reaction); «no» only for a completely new story. If unsure: «yes».\n"
        "- CATEGORY: one word (AI, Mobile, Computers, Internet, Science, Space, Security, Apps, Other).\n"
        "Reply ONLY in this format (plain text, no markdown):\n"
        "TYPE: news/no\nISLAMIC: suitable/unsuitable\nSCORE: (number)\nDUPLICATE: yes/no\nCATEGORY: ...\n"
        "TITLE: (clear, simple headline, max 14 words)\n"
        "BODY: a complete, useful report — one short intro sentence, then all the important information, causes, "
        "steps and tips from the article in order (put each step or point on its own line starting with ▫️ or "
        "1. 2. 3.), and one short closing sentence. 120–320 words (shorter if the source is short; never invent). "
        "No ads, store deals, author/site mentions or «read more» links. Use simple everyday words; briefly explain "
        "any technical term.\n\n"
    )


def _parse(out):
    out = re.sub(r"(?m)^\s*\*\*([^*:：]+)\*\*", r"\1", out)          # **TITLE**: → TITLE:
    t = re.search(r"(?:سرلیک|TITLE)\s*[:：]\s*(.+)", out)
    s = re.search(r"(?:لنډیز|BODY)\s*[:：]\s*(.+)", out, re.S)
    k = re.search(r"(?:ډول|TYPE)\s*[:：]\s*(\S+)", out)
    i = re.search(r"(?:اسلامي|ISLAMIC)\s*[:：]\s*(\S+)", out)
    c = re.search(r"(?:برخه|CATEGORY)\s*[:：]\s*(\S+)", out)
    d = re.search(r"(?:تکرار|DUPLICATE)\s*[:：]\s*(\S+)", out)
    v = re.search(r"(?:ارزښت|SCORE)\s*[:：]\s*([\d۰-۹]+)", out)
    if t and s:
        if k and ("نه" in k.group(1) or k.group(1).strip("*").lower() == "no"):
            return "SKIP:خبر نه دی"
        if i and ("نامناسب" in i.group(1) or "unsuitable" in i.group(1).lower()):
            return "SKIP:اسلامي اصول"
        if d and ("هو" in d.group(1) or d.group(1).strip("*").lower() == "yes"):
            return "SKIP:تکراري خبر (بلې سرچینې خپور کړی و)"
        cat = c.group(1).strip("*") if c else ""
        if v and "کرکټ" not in cat:
            score = int(v.group(1).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")))
            if score < MIN_SCORE:
                return f"SKIP:کم ارزښت ({score})"
        return t.group(1).strip().strip("*"), s.group(1).strip().strip("*"), cat
    return None


def _github_models(prompt):
    r = requests.post(
        "https://models.github.ai/inference/chat/completions",
        headers={"Authorization": f"Bearer {GH_TOKEN}", "Content-Type": "application/json",
                 "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
        json={"model": GH_MODEL, "messages": [{"role": "user", "content": prompt}],
              "temperature": 0.7},
        timeout=60,
    )
    if r.status_code != 200 or not r.text.strip().startswith("{"):
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"]


def _gemini(prompt):
    last = None
    for model in GEMINI_MODELS * 2:
        for cfg in ({"thinkingConfig": {"thinkingLevel": "low"}}, {}):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"},
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": cfg},
                    timeout=50,
                )
            except requests.RequestException as e:
                last = f"{model}: {e.__class__.__name__}"
                break
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts if not p.get("thought"))
            last = f"{model}: HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code in (401, 403):
                raise RuntimeError(last)
            if r.status_code != 400:
                break
        time.sleep(3)
    raise RuntimeError(last)


def ai_rewrite(title, summary, recent=()):
    """خبر په نویو ټکو بیا لیکي. که ناکام شي، None ورکوي."""
    prev = "\n".join(f"- {t}" for t in recent) or "- (هېڅ)"
    if LANG == "en":
        prompt = PROMPT + f"Already published (last 2 days):\n{prev}\n\nNew article:\nTitle: {title}\nText: {summary}"
    else:
        prompt = PROMPT + f"خپاره شوي خبرونه (وروستۍ ورځ):\n{prev}\n\nنوی خبر:\nسرلیک: {title}\nمتن: {summary}"
    for name, fn, ok in (("Gemini", _gemini, GEMINI_KEY),):
        if not ok:
            continue
        try:
            res = _parse(fn(prompt))
            if res:
                return res
            print(f"  ⚠️ {name}: ځواب سم نه و")
        except Exception as e:
            print(f"  ⚠️ {name} AI ناکام شو: {e}")
    return None


# ---------- ټلګرام ----------
def tg(method, data, files=None):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    for _ in range(3):
        r = requests.post(url, data=data, files=files, timeout=60)
        if files:
            for f in files.values():
                f.seek(0)
        res = r.json()
        if res.get("ok"):
            return True
        wait = (res.get("parameters") or {}).get("retry_after")
        if wait:
            time.sleep(int(wait) + 1)
            continue
        print(f"  ❌ ټلګرام تېروتنه ({method}): {res.get('description')}")
        return False
    return False


def fb_caption(title, summary, source=None):
    parts = [title]
    if summary:
        parts.append(summary)
    if source:
        parts.append(f"سرچینه: {source}")
    parts.append(("📢 Telegram: " if setting("OUTPUT_LANG") == "en" else "📢 ټلګرام: ") + HANDLE)
    if setting("FB_TAGS"):
        parts.append(setting("FB_TAGS"))
    return "\n\n".join(parts)


def build_message(title, summary, source=None, link=None):
    parts = [f"<b>{html.escape(title)}</b>"]
    if summary:
        parts.append(html.escape(summary))
    if source and link:
        parts.append(f"📰 سرچینه: {html.escape(source)}\n🔗 <a href=\"{html.escape(link)}\">بشپړ خبر</a>")
    if SIGNATURE:
        parts.append(html.escape(SIGNATURE))
    return "\n\n".join(parts)


def split_long(title, summary):
    """اوږد راپور: (د انځور لاندې لنډ متن، پاتې بشپړ متن) — د ټلګرام د ۱۰۲۴ توري حد لپاره."""
    paras = [p.strip() for p in summary.split("\n") if p.strip()]
    head, rest = [], list(paras)
    budget = 1024 - len(title) - len(SIGNATURE or "") - 60
    while rest and len("\n".join(head + rest[:1])) <= budget:
        head.append(rest.pop(0))
    if not head and rest:                        # لومړی پراګراف هم ډېر اوږد دی
        cut = rest[0][:budget].rsplit(" ", 1)[0]
        head, rest[0] = [cut + "…"], "…" + rest[0][len(cut):].strip()
    return "\n".join(head), "\n".join(rest)


def publish(text, card_path=None, image_url=None, title=None, summary=None):
    if DRY_RUN:
        print("---- (DRY RUN) ----\n" + text + f"\n[کارت: {card_path}]\n")
        return True
    if card_path and len(text) > 1024 and title and summary:
        # بشپړ راپور: انځور + سرلیک + لومړۍ برخه، بیا سمدستي پاتې راپور (د انځور ځواب په توګه)
        head, rest = split_long(title, summary)
        cap = f"<b>{html.escape(title)}</b>\n\n{html.escape(head)}" + ("\n\n👇" if rest else "")
        with open(card_path, "rb") as f:
            res = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendPhoto", timeout=60, files={"photo": f},
                                data={"chat_id": CHANNEL, "caption": cap, "parse_mode": "HTML"}).json()
        if res.get("ok"):
            if not rest:
                return True
            body = html.escape(rest) + (f"\n\n{html.escape(SIGNATURE)}" if SIGNATURE else "")
            return tg("sendMessage", {"chat_id": CHANNEL, "text": body[:4096], "parse_mode": "HTML",
                                      "disable_web_page_preview": "true",
                                      "reply_to_message_id": res["result"]["message_id"]})
        print(f"  ❌ ټلګرام تېروتنه (sendPhoto): {res.get('description')}")
    if card_path and len(text) <= 1024:
        with open(card_path, "rb") as f:
            if tg("sendPhoto", {"chat_id": CHANNEL, "caption": text, "parse_mode": "HTML"},
                  files={"photo": f}):
                return True
    if image_url and len(text) <= 1024:
        if tg("sendPhoto", {"chat_id": CHANNEL, "photo": image_url, "caption": text, "parse_mode": "HTML"}):
            return True
    return tg("sendMessage", {"chat_id": CHANNEL, "text": text, "parse_mode": "HTML",
                              "disable_web_page_preview": "true"})


FB = None


# ---------- اصلي کار ----------
def main():
    if not DRY_RUN and (not TOKEN or not CHANNEL):
        sys.exit("TELEGRAM_BOT_TOKEN او TELEGRAM_CHANNEL په Secrets کې ورکړئ.")

    if not DRY_RUN:
        me = requests.get(f"https://api.telegram.org/bot{TOKEN}/getMe", timeout=20).json()
        if not me.get("ok"):
            sys.exit(f"❌ د روباټ Token سم نه دی: {me.get('description')}")
        print(f"🤖 روباټ: @{me['result']['username']} ({me['result'].get('first_name')}) | AI: {'هو' if GEMINI_KEY else 'نه'}")
        if BOT_NAME and me["result"].get("first_name") != BOT_NAME:
            # په چینل کې د پوسټ لاسلیک د روباټ نوم دی — که بل نوم (لکه «سپین غر رباټ») وي، سمول
            r = requests.post(f"https://api.telegram.org/bot{TOKEN}/setMyName", data={"name": BOT_NAME}, timeout=20).json()
            print("  🏷️ د روباټ نوم:", "بدل شو → " + BOT_NAME if r.get("ok") else r.get("description"))

    global FB
    if PROFILE:   # د دې چینل خپله فیسبوک پاڼه (د /facebook په وخت جوړېږي)
        FB = fb.get_page(MAIN_TOKEN, FB_PAGE_NAME, os.path.join(HERE, f"fb_page_{PROFILE}.enc"), strict=True) \
            if (TOKEN and not DRY_RUN and os.path.exists(os.path.join(HERE, f"fb_page_{PROFILE}.enc"))) else None
    else:
        FB = fb.get_page(TOKEN, FB_PAGE_NAME) if (TOKEN and not DRY_RUN) else None
    set_channel_photo()
    if FB:
        print(f"📘 فیسبوک: {FB[2]}")

    state = load_state()
    if FB and state.get("fb_queue") and not DRY_RUN:
        # فیسبوک بیا وصل شو: هغه خبرونه چې یوازې ټلګرام ته تللي وو (وروستي ۵)
        for q in state.pop("fb_queue")[-5:]:
            try:
                ph = download_image([q["img"]]) if q.get("img") else None
                c = make_card(q["title"], q["summary"], HANDLE, "/tmp/fbq.jpg", CARD_STYLE, photo=ph, source=q.get("source"))
                if fb.post_photo(FB[0], FB[1], c, fb_caption(q["title"], q["summary"])):
                    print(f"  📘 پاتې خبر فیسبوک ته ولېږل شو: {q['title'][:50]}")
                time.sleep(5)
            except Exception as ex:
                print("fb queue:", ex)
        save_state(state)
    seen = set(state["posted"])
    first_run = not state["posted"]
    items = []

    for name, url in load_feeds():
        try:
            if url.startswith("html:"):            # RSS نه لري: د خبرونو پاڼه لوستل
                feed = scrape_list(url[5:])
            else:
                r = requests.get(url, headers=UA, timeout=30)
                r.raise_for_status()
                feed = feedparser.parse(r.content)
            newest = max((entry_time(x) for x in feed.entries), default=0)
            fresh_n = sum(1 for x in feed.entries if (x.get("link") or x.get("id")) not in seen)
            print(f"✅ {name}: {len(feed.entries)} خبرونه، نوي: {fresh_n}، تر ټولو نوی: "
                  f"{datetime.fromtimestamp(newest, timezone.utc):%m-%d %H:%M} UTC")
        except Exception as e:
            print(f"⚠️ {name} راونه رسېد: {e}")
            continue
        only_cricket = name.endswith("*")              # په سرچینه کې یوازې د چینل موضوع (کرکټ یا FILTER_WORDS)
        if url.startswith("html:") and url not in state.setdefault("seeded", []):
            # نېټه نه لري: لومړی ځل اوسني خبرونه زاړه ګڼل کېږي، یوازې له دې وروسته نوي خبرونه
            state["posted"].extend(e.get("link") for e in feed.entries)
            state["seeded"].append(url)
            print(f"  🌱 {name}: {len(feed.entries)} اوسني خبرونه زاړه وګڼل شول")
            continue
        for e in feed.entries:
            if not is_news(e) or (only_cricket and not topic_match(e)):
                continue
            link = e.get("link") or e.get("id")
            if link and link not in seen:
                items.append((entry_time(e), name, e, link))

    # د هر خبر لومړی لیدل (د زوړوالي لپاره)
    now = time.time()
    fs = state.setdefault("first_seen", {})
    live = {l for _, _, _, l in items}
    for k in [k for k in fs if k not in live]:
        del fs[k]
    fresh = []
    for t, name, e, link in items:
        fs.setdefault(link, now)
        born = t if 0 < t <= now else fs[link]
        if now - born > MAX_AGE_H * 3600:
            state["posted"].append(link)            # ډېر زوړ — پرېښودل
        else:
            fresh.append((born, name, e, link))
    items = fresh
    # کرکټ ته لومړیتوب، بیا نوي خبرونه لومړی
    items.sort(key=lambda x: (priority(x[2]), x[0]), reverse=True)
    last = state.get("last_post_ts", 0)
    wait = MIN_GAP_MIN * 60 - (now - last)
    print(f"\n🆕 نوي خبرونه: {len(items)}" + (f" — تر بل خبر {int(wait // 60) + 1} دقیقې پاتې" if wait > 0 else ""))
    if first_run:
        for _, _, _, link in items[1:]:
            state["posted"].append(link)
        items = items[:1]
    if wait > 0 and not DRY_RUN:
        items = []

    recent = [x["title"] for x in state.get("log", [])
              if x.get("t", "") >= datetime.fromtimestamp(now - 48 * 3600, timezone.utc).isoformat()][-60:]
    posted_now, tries = 0, 0
    for _, name, e, link in items:
        if posted_now >= MAX_PER_RUN or tries >= 6:
            break
        title = clean_text(e.get("title", ""), 200)
        gnews = "news.google.com" in (link or "")
        if gnews:                                   # Google News: «سرلیک - رسنۍ»
            src = (e.get("source") or {}).get("title") or ""
            if src and title.endswith(" - " + src):
                title = title[: -len(src) - 3].strip()
            name = src or name
        if is_duplicate(title, state):
            print(f"  ♻️ دا خبر مخکې خپور شوی، پرېښودل شو: {title[:50]}")
            state["posted"].append(link)
            continue
        summary = clean_text(e.get("summary", ""))
        if summary == title:
            summary = ""
        real = gnews_url(link) if gnews else link     # د Google News اصلي لینک
        page_desc, page_img = page_info(real) if real else ("", [])
        if REQUIRE_PHOTO and not page_img and not find_image(e):
            print(f"  ⏭️ انځور نه لري، پرېښودل شو: {title[:50]}")
            state["posted"].append(link)
            continue
        if len(summary) < 40:
            summary = page_desc or summary
        if FULL_ARTICLE:
            full = article_text(real, e)
            if len(full) < MIN_ARTICLE_CHARS:
                print(f"  ⏭️ بشپړ متن نه لري ({len(full)} توري)، پرېښودل شو: {title[:50]}")
                state["posted"].append(link)
                continue
            summary = full
        if not summary:
            print(f"  ⏭️ متن نه لري، پرېښودل شو: {title[:50]}")
            state["posted"].append(link)
            continue
        if blocked(title, summary, link):
            print(f"  ⏭️ پرېښودل شو (کلیسا/پاپ/نامناسب): {title[:50]}")
            state["posted"].append(link)
            continue
        tries += 1
        rewritten = ai_rewrite(title, summary, recent)
        if isinstance(rewritten, str):          # خبر نه دی، تکراري، کم ارزښت، یا له اسلامي اصولو سره سمون نه لري
            print(f"  ⏭️ پرېښودل شو ({rewritten[5:]}): {title[:50]}")
            state["posted"].append(link)
            continue
        if not rewritten:
            # AI نه وي نو د خبر ډول او اسلامي اصول نه شو کتلای — راتلونکي ځل بیا کوشش
            print(f"  ⏸️ AI ځواب ورنه کړ، وروسته: {title[:50]}")
            continue
        orig_title = title
        title, summary, category = rewritten
        if FULL_ARTICLE:                         # د AI markdown نښې (**، ##) په ټلګرام کې نه ښکارېږي
            summary = re.sub(r"\*\*|__|^#+\s*", "", summary, flags=re.M).strip()
            # د AI ګډوډي: کوریايي/چینايي/جاپاني توري
            title, summary = (re.sub(r"[\u0530-\u058f\u0590-\u05ff\u0900-\u0dff\u0e00-\u0e7f\u10a0-\u10ff\u1100-\u11ff\u3040-\u30ff\u3130-\u318f\u4e00-\u9fff\uac00-\ud7af]+", "", x)
                              for x in (title, summary))
        if blocked(title, summary):
            print(f"  ⏭️ پرېښودل شو (کلیسا/پاپ/نامناسب): {title[:50]}")
            state["posted"].append(link)
            continue
        if is_duplicate(title, state):
            print(f"  ♻️ ورته خبر مخکې خپور شوی، پرېښودل شو: {title[:50]}")
            state["posted"].append(link)
            continue
        photo = download_image(page_img + [find_image(e)], referer=real or link)
        if photo is None and REQUIRE_PHOTO:
            print(f"  ⏭️ انځور نه شو راښکته کېدای، پرېښودل شو: {title[:50]}")
            state["posted"].append(link)
            continue
        n = len(state["posted"])
        style = (n % 5) + 1 if CARD_STYLE == "auto" else CARD_STYLE
        card_path = os.path.join("/tmp", f"card_{n}.jpg")
        # په متن کې سرچینه نشته؛ یوازې په انځور کې ډېر کوچنی نوم
        card_sum = summary.split("\n")[0][:220] if FULL_ARTICLE else summary   # کارت ته یوازې سریزه
        card = make_card(title, card_sum, HANDLE, card_path, style, photo=photo, source=name)
        if (setting("FIT_CAPTION") or "") == "1":
            summary = fit_caption(title, summary)
        ok = publish(build_message(title, summary), card_path=card, title=title, summary=summary)
        fb_text = fb_caption(title, summary)
        if ok and not DRY_RUN:
            if FB and fb.post_photo(FB[0], FB[1], card, fb_text):
                print("  📘 فیسبوک ته هم ولېږل شو")
            else:
                state.setdefault("fb_queue", []).append({"title": title, "summary": summary,
                                                          "img": photo.info.get("src") if photo is not None else None,
                                                          "source": name})
                state["fb_queue"] = state["fb_queue"][-30:]
        if ok:
            posted_now += 1
            state["last_post_ts"] = time.time()
            state["posted"].append(link)
            remember_title(orig_title, state)
            remember_title(title, state)
            # د ویډیويي راپور لپاره د خبر یادښت
            state.setdefault("log", []).append({
                "t": datetime.now(timezone.utc).isoformat(), "title": title, "summary": summary,
                "img": photo.info.get("src") if photo is not None else None,
                "imgs": [u for u in dict.fromkeys(page_img + [find_image(e)]) if u][:5],
                "source": name, "cat": category, "link": link})
            state["log"] = state["log"][-150:]
            save_state(state) if not DRY_RUN else None    # سمدستي ساتل، چې بیا خپور نه شي
            print(f"  📤 {title[:60]}")

    if first_run:
        print("ℹ️ لومړی ځل: یوازې تر ټولو تازه خبرونه خپاره شول.")

    state["last_run"] = datetime.now(timezone.utc).isoformat()
    if not DRY_RUN:
        save_state(state)


if __name__ == "__main__":
    main()
