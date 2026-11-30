"""د هر خبر لپاره څو انځورونه: د خبر له پاڼې، او که کم وو، له Wikimedia Commons (وړیا، قانوني انځورونه)."""
import re

import requests

import bot

UA = {"User-Agent": "BisramTV-NewsBot/1.0 (https://t.me/bisramtv)"}
BAD = re.compile(r"nude|naked|erotic|sex|bikini|lingerie|alcohol|wine|beer|casino|tattoo|concert|"
                 r"logo|map|flag_of|coat_of_arms|diagram|chart|svg|icon|signature|document|scan|"
                 r"army|military|soldier|troop|marine|navy|nato|isaf|security.forces|ana_|anp_|police|"
                 r"u\.s\.|us_|american|coalition|isaf|dvids|battalion|regiment|combat|weapon|rifle|"
                 r"embassy|governor_|ministry_of|portrait|woman|women|girl|actress|model", re.I)

KW_PROMPT = (
    "Give 2 short, SPECIFIC English image-search queries (2-4 words each) for real photos of the exact "
    "place, building, landmark or object this Pashto news story is about (for example 'Qosh Tepa canal', "
    "'Kunar province valley', 'Torkham border crossing'). If the story has no specific photographable "
    "place or object, reply NONE. Do NOT use names of people. One query per line, nothing else.\n\n"
)


def keywords(sg):
    try:
        out = bot._gemini(KW_PROMPT + f"{sg.get('title', '')}\n{sg.get('summary', '')[:500]}") if bot.GEMINI_KEY else ""
    except Exception as e:
        print("keywords AI:", e)
        out = ""
    qs = [re.sub(r"[^A-Za-z0-9 \-]", "", q).strip() for q in (out or "").splitlines()]
    return [q for q in qs if 2 < len(q) < 60 and q.upper() != "NONE"][:2]


def commons(query, n=4):
    """Wikimedia Commons → د انځورونو URL (۱۶۰۰px)."""
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=20, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"{query} filetype:bitmap", "gsrlimit": 15,
            "prop": "imageinfo", "iiprop": "url|size|mime", "iiurlwidth": 1600})
        pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    except Exception as e:
        print("commons:", e)
        return []
    out = []
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        if BAD.search(p.get("title", "")) or ii.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        w, h = ii.get("width", 0), ii.get("height", 0)
        if w < 900 or h < 500 or not (1.1 < w / max(1, h) < 2.4):      # پراخ (landscape) انځورونه
            continue
        out.append(ii.get("thumburl") or ii.get("url"))
        if len(out) >= n:
            break
    return out


def _ahash(im):
    import numpy as np
    a = np.asarray(im.convert("L").resize((12, 12)), dtype=np.float32)
    return (a > a.mean()).flatten()


VISION_PROMPT = (
    "You are a strict photo editor for an Afghan Islamic news channel.\n"
    "News story (Pashto):\n{story}\n\n"
    "Look at the photo. Answer YES if it fits this story: it shows the same event, place, people, object "
    "or subject the story is about (a photo a news editor would normally put on this story). "
    "Answer NO if it clearly belongs to a different story or subject, or if it shows alcohol, "
    "churches/crosses, gore or indecency, or is only a logo/text graphic.\n"
    "Reply with one word: YES or NO."
)


def relevant(im, sg):
    """Gemini انځور ګوري: آیا رښتیا د همدې خبر دی؟ (که AI نه وي → نه)."""
    if not bot.GEMINI_KEY:
        return False
    import base64
    import io
    sm = im.convert("RGB")
    sm.thumbnail((640, 640))
    buf = io.BytesIO()
    sm.save(buf, "JPEG", quality=80)
    story = f"{sg.get('title', '')}\n{(sg.get('summary') or '')[:600]}"
    parts = [{"text": VISION_PROMPT.format(story=story)},
             {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}]
    models = ["gemini-flash-lite-latest"] + [m for m in bot.GEMINI_MODELS if m != "gemini-flash-lite-latest"]
    for model in models[:3]:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": bot.GEMINI_KEY, "Content-Type": "application/json"},
                              json={"contents": [{"parts": parts}],
                                    "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}}}, timeout=40)
            if r.status_code == 400:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  headers={"x-goog-api-key": bot.GEMINI_KEY, "Content-Type": "application/json"},
                                  json={"contents": [{"parts": parts}]}, timeout=40)
            if r.status_code == 200:
                out = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"]
                              if not p.get("thought"))
                return out.strip().upper().startswith("YES")
        except Exception as e:
            print("vision:", e)
    return False


def gather(sg, want=4):
    """د یوه خبر انځورونه: لومړی د خبر خپل اصلي انځور (تل)، بیا نور — خو یوازې هغه چې AI ومني
    چې رښتیا د همدې خبر دي. که نور ونه موندل شول، یوازې اصلي انځور."""
    ims, hashes = [], []

    def fetch(url, referer):
        if "wikimedia.org" in url:                    # Wikimedia روښانه User-Agent غواړي
            import io
            from PIL import Image
            try:
                r = requests.get(url, headers=UA, timeout=30)
                r.raise_for_status()
                return Image.open(io.BytesIO(r.content)).convert("RGB")
            except Exception as e:
                print("    commons download:", e)
                return None
        return bot.download_image([url], referer=referer)

    def add(url, referer=None, check=True):
        im = fetch(url, referer)
        if im is None or im.width < 400:
            return
        h = _ahash(im)
        if any((h != x).mean() < 0.12 for x in hashes):          # همغه انځور په بل اندازه
            return
        if check and not relevant(im, sg):
            print(f"    ✗ نامربوط انځور پرېښودل شو")
            return
        hashes.append(h)
        ims.append(im)

    if sg.get("img"):
        add(sg["img"], sg.get("link"), check=False)              # اصلي انځور (په کارت کې هم همدا و)
    for u in dict.fromkeys(sg.get("imgs") or []):
        if len(ims) >= want:
            break
        if u != sg.get("img"):
            add(u, sg.get("link"))
    if len(ims) < want:
        for q in keywords(sg):
            for u in commons(q, 3):
                if len(ims) >= want:
                    break
                add(u)
            if len(ims) >= want:
                break
    print(f"  🖼️ {len(ims)} انځورونه: {sg.get('title', '')[:40]}")
    return ims
