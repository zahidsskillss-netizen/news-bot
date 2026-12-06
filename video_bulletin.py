"""
Bisram TV — سهارنی او ماښامنی ویډیويي خبري راپور (یوټیوب)

  python video_bulletin.py tick     هر ځل د خبرونو روباټ سره: ټلګرام ګوري، راپور چمتو کوي، Voice راټولوي
  python video_bulletin.py render   ویډیو جوړوي، یوټیوب ته یې پورته کوي او خبر ورکوي

د ټلګرام امرونه (یوازې مالک ته، @Tazakhabarbot کې):
  /start bisram   مالک ثبتول (یو ځل)
  /new            همدا اوس نوی راپور
  /status         څو برخې پاتې دي
  /redo 3         درېیمه برخه بیا ثبتول
  /build          چې ټولې ونه رسېږي هم، ویډیو جوړه کړه
  /cancel         اوسنی راپور لغوه
  /youtube        یوټیوب سره نښلول
"""
import json
import math
import os
import random
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

import bot
import yt

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "bulletin.json")      # یوازې tick یې لیکي
DONE_FILE = os.path.join(HERE, "bulletin_done.json")  # یوازې render یې لیکي
POSTED = os.path.join(HERE, "posted.json")
KEY = bot.TOKEN
N_NEWS = int(bot.setting("BULLETIN_NEWS") or 8)       # په هر راپور کې تر ۸ خبرونو (لږ تر لږه ۲)
AUTO_AFTER_MIN = 40      # که تر دې وخته ثبت رانه شي، لیکلی راپور جوړېږي
SLOTS = {"morning": (6, 0, "سهارني"), "noon": (12, 0, "غرمني"), "evening": (18, 0, "ماښامني")}
PS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
OWNER_CODE = "bisram"


def now_kabul():
    return datetime.now(timezone.utc) + timedelta(hours=4, minutes=30)


def ps_date(d=None):
    d = d or now_kabul()
    from card import PS_MONTHS
    return f"{d.day} {PS_MONTHS[d.month - 1]} {d.year}".translate(PS)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(st):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def tg(method, **data):
    files = data.pop("files", None)
    r = requests.post(f"https://api.telegram.org/bot{KEY}/{method}", data=data, files=files, timeout=60)
    return r.json()


def say(st, text, **kw):
    if st.get("owner"):
        return tg("sendMessage", chat_id=st["owner"], text=text, parse_mode="HTML", **kw)


# ---------------- د راپور چمتو کول ----------------
NARRATE = (
    "ته د «بصرام ټي وي» خبري ویاند لپاره متن لیکې. لاندې خبر د غږیز لوستلو لپاره "
    "په روانه، ساده او رسمي پښتو کې په ۴۰ تر ۶۵ ټکو کې ولیکه. جملې لنډې وي، چې په اسانۍ ولوستل شي. "
    "حقایق مه بدلوه، څه مه ورزیاتوه، خپل نظر مه ورکوه. سلام، ښه راغلاست یا د ځان پېژندنه مه لیکه؛ "
    "یوازې د خبر متن ولیکه، بل هېڅ نه.\n\n"
)


def narration(item):
    text = f"سرلیک: {item['title']}\nمتن: {item.get('summary', '')}"
    try:
        out = bot._gemini(NARRATE + text) if bot.GEMINI_KEY else ""
        out = re.sub(r"[*#_]", "", out or "").strip()
        if 60 < len(out) < 900:
            return out
    except Exception as e:
        print("narration AI:", e)
    return f"{item['title']}. {item.get('summary', '')}"


def pick_news(hours=14, used=()):
    log = load(POSTED, {}).get("log", [])
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    used = set(used)
    fresh = [x for x in log if datetime.fromisoformat(x["t"]) >= since and x.get("link") not in used
             and not bot.blocked(x.get("title"), x.get("summary"))]
    fresh.sort(key=lambda x: (x.get("cat") == "کرکټ", bool(x.get("img")), x["t"]), reverse=True)
    out, seen = [], []
    for x in fresh:
        w = bot.title_words(x["title"])
        if any(len(w & s) / max(1, min(len(w), len(s))) >= 0.45 for s in seen):
            continue
        seen.append(w)
        out.append(x)
        if len(out) >= N_NEWS:
            break
    return out


def prepare(st, slot):
    # تېر راپورونو کې راغلي خبرونه بیا نه راځي؛ سهار شپې خبرونه هم پکې وي
    items = pick_news(14 if slot == "morning" else 10, st.get("used_links", []))
    if len(items) < 2:
        say(st, "⚠️ د راپور لپاره کافي نوي خبرونه نشته (لږ تر لږه ۲ پکار دي).")
        return
    label = SLOTS.get(slot, (0, 0, ""))[2] or "ځانګړي"
    segs = []
    for i, it in enumerate(items):
        script = narration(it)
        if i == 0:
            script = (f"السلام علیکم! د بصرام ټي وي {label} خبرونو ته ښه راغلاست. "
                      f"نن {ps_date()} ده. لومړی خبر: ") + script
        if i == len(items) - 1:
            script += " دا وو د نن خبرونه. له موږ سره د ملګرتیا مننه، د الله په امان."
        segs.append({"title": it["title"], "summary": it.get("summary", ""), "script": script, "img": it.get("img"),
                     "imgs": it.get("imgs", []), "link": it.get("link"),
                     "source": it.get("source", ""), "cat": it.get("cat", "")})
    st["used_links"] = (st.get("used_links", []) + [it.get("link") for it in items if it.get("link")])[-120:]
    st["current"] = {"id": now_kabul().strftime("%Y%m%d-%H%M"), "slot": slot, "label": label,
                     "created": time.time(), "segs": segs, "voices": {}, "status": "waiting",
                     "redo": None}
    head = (f"🎙️ <b>د بصرام ټي وي {label} ویډیويي خبرونه</b> — {ps_date()}\n\n"
            "📌 ټول خبرونه په <b>یوه ثبت</b> کې ولولئ (Voice یا د مایک فایل mp3/m4a).\n"
            "⏸️ د هر خبر ترمنځ <b>۲ ثانیې چوپ</b> شئ، چې روباټ یې سم جلا کړي.\n"
            "(که غواړئ، هر خبر په جلا Voice کې هم لېږلای شئ.)\n"
            f"⏱️ که تر <b>{AUTO_AFTER_MIN} دقیقو</b> ثبت رانه شي، لیکلې ویډیو (له موزیک سره) پخپله جوړېږي او خپرېږي.\n"
            "همدا اوس بې غږه جوړول: /auto\n")
    body = "\n\n".join(f"<b>{str(i).translate(PS)}.</b> {sg['script']}" for i, sg in enumerate(segs, 1))
    msg = head + "\n" + body
    if len(msg) <= 4000:
        say(st, msg)
    else:
        say(st, head)
        for i, sg in enumerate(segs, 1):
            say(st, f"<b>{str(i).translate(PS)}.</b> {sg['script']}")


# ---------------- ټلګرام: امرونه او Voice ----------------
def handle(st, msg):
    chat = msg.get("chat", {}).get("id")
    text = (msg.get("text") or "").strip()
    if text.startswith("/start"):
        if OWNER_CODE in text.lower() and not st.get("owner"):
            st["owner"] = chat
            say(st, "✅ تاسو د بصرام ټي وي د ویډیويي راپور مالک ثبت شوئ.\n"
                    "هره ورځ سهار ۶، غرمه ۱۲ او ماښام ۶ بجې به د خبرونو متن درته راشي.\n"
                    "همدا اوس د ازموینې لپاره: /new")
        return
    if chat != st.get("owner"):
        return
    cur = st.get("current")
    if text == "/new":
        if cur and cur.get("status") in ("ready", "rendering"):
            say(st, "⏳ اوسنۍ ویډیو جوړېږي. چې خلاصه شي، بیا /new ولیکئ.")
        else:
            prepare(st, "manual")
    elif text == "/status":
        if not cur:
            say(st, "اوس هېڅ راپور روان نه دی. نوی: /new")
        else:
            got = sorted(int(k) for k in cur["voices"])
            miss = [i for i in range(1, len(cur["segs"]) + 1) if i not in got]
            say(st, f"وضعیت: {cur['status']}\nترلاسه: {got}\nپاتې: {miss or 'هېڅ'}")
    elif text.startswith("/redo"):
        m = re.search(r"\d+", text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")))
        if cur and m and 1 <= int(m.group()) <= len(cur["segs"]):
            cur["redo"] = int(m.group())
            sg = cur["segs"][cur["redo"] - 1]
            say(st, f"🔁 د {cur['redo']} برخې نوی Voice راولېږئ:\n\n{sg['script']}")
    elif text == "/build":
        if cur and (cur["voices"] or cur.get("full")):
            cur["status"] = "ready"
    elif text.startswith("/cricket") or text.startswith("/connect"):
        # /connect <profile> <token>  (یا: /cricket <token>)
        parts = text.split()
        prof = "cricket" if parts[0] == "/cricket" else (parts[1] if len(parts) > 2 else "")
        tok = parts[-1] if len(parts) > 1 else ""
        try:
            tg("deleteMessage", chat_id=chat, message_id=msg.get("message_id"))  # Token په چټ کې پاتې نه شي
        except Exception:
            pass
        cfg_p = os.path.join(HERE, f"config_{prof}.json")
        if not prof or not os.path.exists(cfg_p) or not re.fullmatch(r"\d+:[\w-]{30,}", tok):
            say(st, "🤖 د روباټ Token داسې ولېږئ:\n<code>/connect tech 123456:ABC…</code>")
        else:
            import fb
            r = requests.get(f"https://api.telegram.org/bot{tok}/getMe", timeout=20).json()
            if not r.get("ok"):
                say(st, "⚠️ دا Token سم نه دی.")
            else:
                me = r["result"]
                ch = json.load(open(cfg_p, encoding="utf-8")).get("TELEGRAM_CHANNEL") or ""
                if not ch:     # هغه چینل چې روباټ پکې Admin شوی (د Telegram له تازه پېښو)
                    up = requests.get(f"https://api.telegram.org/bot{tok}/getUpdates",
                                      params={"allowed_updates": '["my_chat_member"]'}, timeout=20).json()
                    for u in reversed(up.get("result") or []):
                        cm = u.get("my_chat_member") or {}
                        c = cm.get("chat") or {}
                        if c.get("type") == "channel" and (cm.get("new_chat_member") or {}).get("status") == "administrator":
                            ch = "@" + c["username"] if c.get("username") else str(c["id"])
                            break
                old = fb._decrypt(os.path.join(HERE, f"{prof}_token.enc"), KEY) or {}
                ch = ch or old.get("channel", "")
                fb.encrypt_to(os.path.join(HERE, f"{prof}_token.enc"), {"token": tok, "channel": ch}, KEY)
                if not ch:
                    say(st, f"✅ روباټ وصل شو: @{me['username']}\n⚠️ خو چینل یې ونه موند. روباټ په خپل چینل کې "
                            "<b>Admin</b> کړئ (د پیغام لېږلو اجازه)، بیا همدا پیغام یو ځل بیا ولېږئ.")
                else:
                    m = requests.get(f"https://api.telegram.org/bot{tok}/getChatMember",
                                     params={"chat_id": ch, "user_id": me["id"]}, timeout=20).json()
                    st_ = (m.get("result") or {}).get("status")
                    say(st, f"✅ روباټ وصل شو: @{me['username']}\n"
                            + (f"✅ په {ch} کې Admin دی — خبرونه به پیل شي." if st_ in ("administrator", "creator")
                               else f"⚠️ روباټ لا په {ch} کې Admin نه دی. مهرباني وکړئ Admin یې کړئ."))
    elif text == "/auto":
        if cur and cur["status"] == "waiting":
            cur["auto"] = True
            cur["status"] = "ready"
            say(st, "📝 لیکلې ویډیو (له موزیک سره) جوړېږي… (۱۰ تر ۱۵ دقیقې)")
        else:
            say(st, "اوس هېڅ راپور د ثبت په انتظار نه دی.")
    elif text == "/channel":
        st["check_channel"] = True
        st["yt_channel"] = None
    elif text == "/cancel":
        st["current"] = None
        say(st, "❌ راپور لغوه شو.")
    elif text.startswith("/facebook"):
        tok = text.split(maxsplit=1)[1].strip() if len(text.split()) > 1 else ""
        try:
            tg("deleteMessage", chat_id=chat, message_id=msg.get("message_id"))  # Token په چټ کې پاتې نه شي
        except Exception:
            pass
        if not tok:
            say(st, "📘 نوی Token داسې ولېږئ:\n<code>/facebook EAAxxxx…</code>")
        else:
            import fb
            ok, info = fb.reconnect(KEY, tok, "Bisram,بصرام")
            if not ok:
                say(st, f"⚠️ فیسبوک وصل نه شو: {info}")
            else:
                lines = [f"✅ فیسبوک بیا وصل شو: {info}"]
                ccfg = os.path.join(HERE, "config_cricket.json")
                if os.path.exists(ccfg):
                    cname = json.load(open(ccfg, encoding="utf-8")).get("FB_PAGE_NAME") or "Jahan"
                    got = fb.reconnect_extra(KEY, cname, os.path.join(HERE, "fb_page_cricket.enc"))
                    lines.append(f"✅ د کرکټ پاڼه: {got}" if got else
                                 "⚠️ د کرکټ پاڼه ونه موندل شوه. پاڼې چې Token ورته اجازه لري: "
                                 + "، ".join(fb.all_pages(KEY)) + "\nپه Graph API Explorer کې د Token جوړولو پر مهال "
                                 "دواړه پاڼې وټاکئ.")
                say(st, "\n".join(lines))
    elif text == "/youtube":
        try:
            dev = yt.start_device(KEY)
        except Exception as e:
            dev = None
            print("device:", e)
        if not dev:
            say(st, "⚠️ د یوټیوب Client لا نه دی ورکړل شوی، یا تېروتنه وشوه.")
        else:
            st["yt_device"] = dev
            say(st, f"🔑 <b>یوټیوب سره نښلول</b>\n\n۱. دا لینک خلاص کړئ: {dev['verification_url']}\n"
                    f"۲. دا کوډ ولیکئ: <code>{dev['user_code']}</code>\n"
                    f"۳. د یوټیوب چینل Gmail وټاکئ او <b>Allow</b> ووهئ.\n\n"
                    f"(که «Google hasn't verified this app» ولیکل شو: Advanced ← Go to Bisram News)")
    elif (msg.get("voice") or msg.get("audio") or msg.get("document")) and cur and cur["status"] == "waiting":
        f = msg.get("voice") or msg.get("audio") or msg.get("document")
        n = len(cur["segs"])
        is_doc = bool(msg.get("document"))
        long_one = is_doc or (f.get("duration") or 0) >= 45
        if long_one and not cur["voices"] and not cur.get("redo"):
            # ټول راپور په یوه ثبت کې
            if (f.get("file_size") or 0) > 20 * 1024 * 1024:
                say(st, "⚠️ فایل له ۲۰MB لوی دی. مهرباني وکړئ mp3 یا m4a ولېږئ، یا Voice.")
                return
            cur["full"] = {"file_id": f["file_id"], "dur": f.get("duration", 0)}
            cur["status"] = "ready"
            say(st, "✅ ثبت ترلاسه شو! روباټ یې په خبرونو وېشي او ویډیو جوړوي… (۵ تر ۱۰ دقیقې)")
            return
        idx = cur.pop("redo", None) or next((i for i in range(1, n + 1) if str(i) not in cur["voices"]), None)
        cur["redo"] = None
        if not idx:
            say(st, "ټولې برخې دمخه ترلاسه شوې. د بیا ثبتولو لپاره: /redo 2")
            return
        cur["voices"][str(idx)] = {"file_id": f["file_id"], "dur": f.get("duration", 0)}
        left = [i for i in range(1, n + 1) if str(i) not in cur["voices"]]
        if left:
            say(st, f"✅ {str(idx).translate(PS)} برخه ترلاسه شوه. اوس <b>{str(left[0]).translate(PS)}</b> برخه راولېږئ.")
        else:
            cur["status"] = "ready"
            say(st, "✅ ټولې برخې ترلاسه شوې! ویډیو جوړېږي… (۵ تر ۱۰ دقیقې)")


def tick():
    if not KEY:
        return
    st = load(STATE_FILE, {"offset": 0, "owner": None, "current": None, "done": []})
    res = tg("getUpdates", offset=st.get("offset", 0), timeout=0, allowed_updates='["message"]')
    if not res.get("ok") and res.get("error_code") == 409:
        # زاړه سایټ (geniusclub) سره اړیکه غوڅول — د مالک په اجازه
        print("deleteWebhook:", tg("deleteWebhook"))
        res = tg("getUpdates", offset=st.get("offset", 0), timeout=0, allowed_updates='["message"]')
    if not res.get("ok"):
        print("getUpdates:", res)
    else:
        print("updates:", len(res.get("result", [])))
    for u in res.get("result", []):
        st["offset"] = u["update_id"] + 1
        if u.get("message"):
            try:
                handle(st, u["message"])
            except Exception as e:
                print("handle error:", e)
    # یوټیوب اجازه
    dev = st.get("yt_device")
    if dev:
        try:
            ok = yt.poll_device(KEY, dev)
        except Exception as e:
            ok = None
            print("poll:", e)
        if ok:
            st["yt_device"] = None
            st["yt_channel"] = None
            say(st, "✅ یوټیوب وصل شو! له اوس وروسته ویډیوګانې پخپله اپلوډ کېږي.")
        elif ok is False:
            st["yt_device"] = None
            say(st, "⚠️ د یوټیوب اجازې وخت تېر شو. بیا: /youtube")
    # کوم چینل وصل دی؟ (یو ځل یې مالک ته ووایه)
    if st.get("owner") and yt.connected(KEY) and (not st.get("yt_channel") or st.pop("check_channel", False)):
        try:
            chans, err = yt.my_channels(KEY)
            print("channels:", chans, err)
            if chans:
                st["yt_channel"] = chans[0][1]
                say(st, f"📺 ویډیوګانې به دې یوټیوب چینل ته ځي: <b>{chans[0][1]}</b>\n"
                        f"https://youtube.com/channel/{chans[0][0]}\n\n"
                        "که دا سم چینل نه وي: /youtube بیا ولیکئ او په حساب ټاکلو کې د Bisram TV چینل وټاکئ.")
            else:
                st["yt_channel"] = "-"
                say(st, "⚠️ په دې Gmail کې یوټیوب چینل ونه موندل شو. /youtube بیا ولیکئ او هغه حساب وټاکئ چې Bisram TV چینل لري.")
        except Exception as e:
            print("channel check:", e)
    # سهار او ماښام
    k = now_kabul()
    for slot, (hh, mm, _) in SLOTS.items():
        tag = f"{k:%Y-%m-%d}-{slot}"
        start = k.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if st.get("owner") and start <= k < start + timedelta(hours=2) and tag not in st.get("done", []):
            st.setdefault("done", []).append(tag)
            st["done"] = st["done"][-20:]
            cur = st.get("current")
            if cur and cur["status"] == "waiting" and cur["voices"]:
                say(st, "ℹ️ تېر راپور نیمګړی پاتې شو. نوی راپور راغی.")
            prepare(st, slot)
    cur = st.get("current")
    if cur and cur["status"] == "waiting" and not cur["voices"] and not cur.get("full") \
            and time.time() - cur.get("created", 0) > AUTO_AFTER_MIN * 60:
        cur["auto"] = True
        cur["status"] = "ready"
        say(st, "⏱️ ثبت رانه غی — لیکلې ویډیو (له موزیک سره) پخپله جوړېږي او خپرېږي.")
    done = load(DONE_FILE, {})
    if cur and cur["id"] in done and cur["status"] != "done":
        cur["status"] = "done"
        cur["video"] = done[cur["id"]]
    if cur and cur["status"] == "ready":
        cur["status"] = "rendering"
        cur["render_started"] = time.time()
        save(st)
        subprocess.run(["gh", "workflow", "run", "bulletin.yml", "--ref", "main"], check=False)
    elif cur and cur["status"] == "rendering" and time.time() - cur.get("render_started", 0) > 3600:
        cur["status"] = "ready"     # که ودرېد، بیا هڅه
    save(st)


# ---------------- ویډیو جوړول ----------------
W, H, FPS = 1920, 1080, 30
WORK = "/tmp/bulletin"


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def dur(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def tg_download(file_id, out):
    r = tg("getFile", file_id=file_id)
    path = r["result"]["file_path"]
    with open(out, "wb") as f:
        f.write(requests.get(f"https://api.telegram.org/file/bot{KEY}/{path}", timeout=120).content)
    return out


def silences(wav):
    """د چوپتیا ځایونه → [(start, end)]"""
    out = subprocess.run(["ffmpeg", "-i", wav, "-af", "silencedetect=noise=-33dB:d=0.7", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    st = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", out)]
    en = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", out)]
    found = list(zip(st, en))
    if len(found) >= 2:
        return found
    # د شاتني غږ سره: د غږ کچې له مخې (د هر ثبت لپاره جلا حد)
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", wav, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True).stdout
    a = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    hop = 800                                                  # 50ms
    n = len(a) // hop
    if n < 20:
        return found
    rms = np.sqrt((a[:n * hop].reshape(n, hop) ** 2).mean(1) + 1e-10)
    db = 20 * np.log10(rms)
    db = np.convolve(db, np.ones(3) / 3, mode="same")
    floor, speech = np.percentile(db, 10), np.percentile(db, 70)
    thr = floor + max(4.0, (speech - floor) * 0.3)
    low = db < thr
    out2, i = [], 0
    while i < n:
        if low[i]:
            j = i
            while j < n and low[j]:
                j += 1
            if (j - i) * 0.05 >= 0.6:
                out2.append((i * 0.05, j * 0.05))
            i = j
        else:
            i += 1
    return out2


def split_full(wav, scripts, outdir):
    """یو اوږد ثبت د خبرونو په شمېر وېشي: د متن اوږدوالي له مخې اټکل، بیا نږدې چوپتیا ته."""
    total = dur(wav)
    n = len(scripts)
    w = [max(1, len(s.split())) for s in scripts]
    cum = [sum(w[:k + 1]) / sum(w) for k in range(n - 1)]
    sil = [(a, b) for a, b in silences(wav) if b - a >= 0.7 and 2 < a < total - 2]
    # ۱) ارادي وقفې (تر ټولو اوږدې چوپتیاوې) — که کافي وي، همدا پرې کول
    longest = sorted(sil, key=lambda x: x[1] - x[0], reverse=True)[:n - 1]
    if len(longest) == n - 1 and min(b - a for a, b in longest) >= 1.2:
        cuts = sorted((a + b) / 2 for a, b in longest)
        sil = []                                   # لاندې اټکل ته اړتیا نشته
    else:
        cuts = None
    if cuts is None:
        cuts = _estimate_cuts(total, cum, sil, n)
    return _cut(wav, total, cuts, n, outdir, len(sil))


def _estimate_cuts(total, cum, sil, n):
    cuts, last = [], 0.0
    for k, c in enumerate(cum):
        exp = total * c
        win = max(10.0, total / n * 0.45)
        cand = [(a, b) for a, b in sil if abs((a + b) / 2 - exp) <= win and (a + b) / 2 > last + 3]
        if cand:
            # اوږده چوپتیا او نږدې ځای غوره
            a, b = max(cand, key=lambda x: (x[1] - x[0]) * 2 - abs((x[0] + x[1]) / 2 - exp) / win)
            cut = (a + b) / 2
        else:
            cut = max(exp, last + 3)
        cuts.append(cut)
        last = cut
    return cuts


def speech_bounds(wav, start, end, head=0.12, tail=0.25):
    """د یوې برخې د خبرو لومړی او وروستی ځای (د شاتني غږ له مخې) — وقفه پرې کېږي."""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", wav,
                          "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    hop = 320                                                   # 20ms
    n = len(x) // hop
    if n < 25:
        return start, end
    db = 20 * np.log10(np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(1) + 1e-10))
    db = np.convolve(np.pad(db, 2, mode="edge"), np.ones(5) / 5, mode="valid")
    floor, speech = np.percentile(db, 8), np.percentile(db, 75)
    thr = floor + max(6.0, (speech - floor) * 0.35)
    on = np.where(db > thr)[0]
    if len(on) == 0:
        return start, end
    a = max(0.0, on[0] * 0.02 - head)
    b = min(n * 0.02, (on[-1] + 1) * 0.02 + tail)
    return start + a, start + b


def _cut(wav, total, cuts, n, outdir, nsil):
    edges = [0.0] + cuts + [total]
    print("cuts:", [round(x, 1) for x in cuts], "total:", round(total, 1), "silences:", nsil)
    parts = []
    for i in range(n):
        out = f"{outdir}/v{i + 1}.wav"
        a, b = speech_bounds(wav, edges[i], edges[i + 1])
        ff("-i", wav, "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-ar", "48000", "-ac", "2", out)
        print(f"  part {i + 1}: {edges[i]:.2f}-{edges[i + 1]:.2f} → {a:.2f}-{b:.2f}")
        parts.append(out)
    return parts


def write_rgba_clip(path, frames_fn, n):
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
                          "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "qtrle", path],
                         stdin=subprocess.PIPE)
    import numpy as np
    for i in range(n):
        p.stdin.write((np.clip(frames_fn(i / FPS), 0, 1) * 255).astype("uint8").tobytes())
    p.stdin.close()
    p.wait()


def segment(i, sg, voice_wav, photo, out):
    import numpy as np
    from PIL import Image
    import motion as m
    from card import cover
    vd = dur(voice_wav)
    D = round(vd + 0.55, 2)
    d = f"{WORK}/s{i}"
    os.makedirs(d, exist_ok=True)
    # شالید: انځور (cover) + لاندې تیاره + کیڼ پاس لوګو
    bgimg = cover(photo, int(W * 1.15), int(H * 1.15)) if photo else None
    if bgimg is None:
        g = Image.linear_gradient("L").resize((int(W * 1.15), int(H * 1.15)))
        bgimg = Image.composite(Image.new("RGB", g.size, (13, 71, 161)), Image.new("RGB", g.size, (33, 150, 243)), g)
    bgimg.save(f"{d}/bg.jpg", quality=93)
    yy = np.linspace(0, 1, H)[:, None]
    a = (np.clip((yy - 0.5) / 0.5, 0, 1) ** 1.6 * 200).astype("uint8")
    shade = np.zeros((H, W, 4), "uint8")
    shade[..., 3] = np.repeat(a, W, axis=1)
    over = Image.fromarray(shade, "RGBA")
    from card import logo_clean
    lg = logo_clean(250)
    over.alpha_composite(lg, (40, 30))
    over.save(f"{d}/over.png")
    # Lower third: ننوتل، درېدل، وتل
    lt = m.LowerThird(sg["title"], "تازه خبر", sub=f"سرچینه: {sg['source']}" if sg.get("source") else "Bisram TV")
    n_in = int(1.7 * FPS)
    write_rgba_clip(f"{d}/lt_in.mov", lambda t: lt.frame(t, 100), n_in)
    hold = (np.clip(lt.frame(1.8, 100), 0, 1) * 255).astype("uint8")
    Image.fromarray(hold, "RGBA").save(f"{d}/lt_hold.png")
    n_out = int(0.8 * FPS)
    write_rgba_clip(f"{d}/lt_out.mov", lambda t: lt.frame(10 - 0.8 + t, 10), n_out)
    # شاته موزیک (ډېر ورو)
    mus = f"{d}/music.wav"
    m.write_wav(mus, m.pad(D + 0.5, random.choice((98, 110, 123))) * 0.5)
    t_out = max(1.8, D - 0.8)
    dx = random.choice((-1, 1))
    xexpr = f"(iw-{W})/2+{dx}*(iw-{W})/2*(t/{D}-0.5)"
    flt = (
        f"[0:v]crop={W}:{H}:'{xexpr}':'(ih-{H})/2+(ih-{H})/4*(t/{D}-0.5)',fps={FPS},format=rgba[bg];"
        f"[bg][1:v]overlay=0:0[b1];"
        f"[b1][2:v]overlay=0:0:enable='lt(t,1.7)'[b2];"
        f"[b2][3:v]overlay=0:0:enable='between(t,1.7,{t_out})'[b3];"
        f"[4:v]setpts=PTS+{t_out}/TB[lo];[b3][lo]overlay=0:0:enable='gte(t,{t_out})':eof_action=pass[b4];"
        f"[b4]fade=t=in:st=0:d=0.3,fade=t=out:st={D - 0.3}:d=0.3,format=yuv420p[v];"
        f"[5:a]adelay=200|200,loudnorm=I=-16:TP=-1.5:LRA=11[va];[6:a]volume=0.10[mu];"
        f"[va][mu]amix=inputs=2:duration=longest:normalize=0,atrim=0:{D},afade=t=out:st={D - 0.2}:d=0.2[a]"
    )
    ff("-loop", "1", "-t", str(D), "-i", f"{d}/bg.jpg", "-loop", "1", "-t", str(D), "-i", f"{d}/over.png",
       "-i", f"{d}/lt_in.mov", "-loop", "1", "-t", str(D), "-i", f"{d}/lt_hold.png", "-i", f"{d}/lt_out.mov",
       "-i", voice_wav, "-i", mus, "-filter_complex", flt, "-map", "[v]", "-map", "[a]",
       "-t", str(D), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
       "-video_track_timescale", "15360",
       "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", out)
    return dur(out)


# ---------------- لیکلی (بې غږه) راپور ----------------
def _bg_layers(d, photo):
    import numpy as np
    from PIL import Image
    from card import cover, logo_clean
    bgimg = cover(photo, int(W * 1.15), int(H * 1.15)) if photo else None
    if bgimg is None:
        g = Image.linear_gradient("L").resize((int(W * 1.15), int(H * 1.15)))
        bgimg = Image.composite(Image.new("RGB", g.size, (13, 71, 161)), Image.new("RGB", g.size, (33, 150, 243)), g)
    bgimg.save(f"{d}/bg.jpg", quality=93)
    yy = np.linspace(0, 1, H)[:, None]
    a = (np.clip((yy - 0.5) / 0.5, 0, 1) ** 1.6 * 200).astype("uint8")
    shade = np.zeros((H, W, 4), "uint8")
    shade[..., 3] = np.repeat(a, W, axis=1)
    over = Image.fromarray(shade, "RGBA")
    over.alpha_composite(logo_clean(250), (40, 30))
    over.save(f"{d}/over.png")


GLUE = {"د", "په", "له", "تر", "پر", "چې", "او", "یې", "هم", "دا", "دغه", "هغه", "کې", "سره", "یو", "یوه", "خو", "که", "به"}
POST = {"ته", "کې", "سره", "څخه", "نه", "لپاره", "پورې", "دي", "دی", "ده", "و", "وو"}   # له مخکنۍ کلمې سره پاتې کېږي


def chunk_words(text, n=5, max_w=1150, font=None, size=62):
    """متن په ۴–۵ کلمو ټوټو وېشي (د جملې په پای کې ماتېږي، او له پلنوالي نه نه وځي)."""
    import motion as m
    out, cur = [], []
    words = text.split()
    for k, w in enumerate(words):
        if not cur and out and w in POST:
            out[-1] += " " + w
            continue
        cur.append(w)
        end_sent = w.endswith(("۔", ".", "؟", "!", "،")) and len(cur) >= 2
        nxt_wide = False
        if k + 1 < len(words) and len(cur) >= 3:
            nxt_wide = m.text_layer(" ".join(cur + [words[k + 1]]), font or m.HEAD, size).width > max_w
        if len(cur) >= n or end_sent or nxt_wide:
            carry = []
            while len(cur) > 2 and cur[-1] in GLUE:          # «د»، «په»، «چې»… د ټوټې په پای کې نه پاتې کېږي
                carry.insert(0, cur.pop())
            out.append(" ".join(cur))
            cur = carry
    if cur:
        if out and len(cur) <= 2 and len((out[-1] + " " + " ".join(cur)).split()) <= 7:
            out[-1] += " " + " ".join(cur)
        else:
            out.append(" ".join(cur))
    return out


def read_time(chunk):
    return round(0.42 * len(chunk.split()) + 0.7, 2)


def text_segment(i, sg, photo, out):
    """بې غږه خبر: د خبر متن په Lower third کې ۴–۵ کلمې، یو په بل پسې — لکه څوک چې یې لولي."""
    import numpy as np
    from PIL import Image
    import motion as m
    d = f"{WORK}/s{i}"
    os.makedirs(d, exist_ok=True)
    _bg_layers(d, photo)
    title = sg["title"].strip()
    body = (sg.get("summary") or "").strip()
    TXT = os.path.join(HERE, "assets", "BahijTheSans-Bold.ttf")
    chunks = [(c, m.HEAD) for c in chunk_words(title, font=m.HEAD, size=64)] + \
             [(c, TXT) for c in chunk_words(body, font=TXT, size=58)]
    layers = [np.pad(m.to_np(m.text_layer(c, f, 64 if f == m.HEAD else 58, m.NAVY, pad=6)),
                     ((0, 0), (0, 28), (0, 0))) for c, f in chunks]          # له ښۍ کږې څنډې لږ لرې
    lt = m.LowerThird(chunks[0][0], "تازه خبر", sub=f"سرچینه: {sg['source']}" if sg.get("source") else "Bisram TV")
    lt.bw = max(900, min(1500, max(l.shape[1] for l in layers) + 120))
    lt.bh, lt.lines = 120, 1
    lt.head = layers[0]
    # د هرې ټوټې وخت
    t0 = 1.7
    times, t = [], t0
    for k, (c, _) in enumerate(chunks):
        rt = read_time(c) + (0.6 if k == 0 else 0)            # سرلیک لږ ډېر پاتې کېږي
        times.append((t, t + rt))
        t += rt
    D = round(t + 0.9, 2)
    t_out = D - 0.8
    n_in = int(t0 * FPS)
    write_rgba_clip(f"{d}/lt_in.mov", lambda tt: lt.frame(tt, 100), n_in)
    blank = np.zeros((10, 10, 4), np.float32)
    lt.head = blank
    hold = (np.clip(lt.frame(1.8, 100), 0, 1) * 255).astype("uint8")
    Image.fromarray(hold, "RGBA").save(f"{d}/lt_hold.png")
    lt.head = layers[-1]
    write_rgba_clip(f"{d}/lt_out.mov", lambda tt: lt.frame(10 - 0.8 + tt, 10), int(0.8 * FPS))
    # د متن کلیپ (یوازې د پټۍ سیمه، چې ژر جوړ شي)
    RW, RH = 1500, 150
    right_x = W - 90 - m.LW - 50                            # د متن ښی څنډه (لکه LowerThird)
    # (د LowerThird سرلیک هم همدلته دی)
    cy = H - 190 + 25
    rx0, ry0 = right_x - RW, int(cy - RH / 2)
    lay8 = [(np.clip(l, 0, 1) * 255).astype("uint8") for l in layers]

    def tframe(tt):
        f = np.zeros((RH, RW, 4), np.uint8)
        k = next((j for j, (a, b) in enumerate(times) if a <= tt < b), len(times) - 1)
        a, b = times[k]
        lay = lay8[k]
        pin = 1.0 if k == 0 else min(1.0, (tt - a) / 0.25)
        pout = 1.0 if k == len(times) - 1 else min(1.0, max(0.0, (b - tt) / 0.18))
        al = min(pin, pout)
        if al <= 0:
            return f
        ease = 1 - (1 - pin) ** 3
        dx = int(50 * (1 - ease))
        h, w = lay.shape[:2]
        x = RW - w - dx
        y = (RH - h) // 2
        x0, sx = max(0, x), max(0, -x)
        ww = min(w - sx, RW - x0)
        hh = min(h, RH - y)
        f[y:y + hh, x0:x0 + ww] = lay[:hh, sx:sx + ww]
        f[y:y + hh, x0:x0 + ww, 3] = (f[y:y + hh, x0:x0 + ww, 3] * al).astype(np.uint8)
        return f
    n_txt = int((t_out - t0) * FPS) + 1
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
                          "-s", f"{RW}x{RH}", "-r", str(FPS), "-i", "-", "-c:v", "qtrle", f"{d}/txt.mov"],
                         stdin=subprocess.PIPE)
    for fi in range(n_txt):
        p.stdin.write(tframe(t0 + fi / FPS).tobytes())
    p.stdin.close()
    p.wait()
    dx_ = random.choice((-1, 1))
    xexpr = f"(iw-{W})/2+{dx_}*(iw-{W})/2*(t/{D}-0.5)"
    flt = (
        f"[0:v]crop={W}:{H}:'{xexpr}':'(ih-{H})/2+(ih-{H})/4*(t/{D}-0.5)',fps={FPS},format=rgba[bg];"
        f"[bg][1:v]overlay=0:0[b1];"
        f"[b1][2:v]overlay=0:0:enable='lt(t,{t0})'[b2];"
        f"[b2][3:v]overlay=0:0:enable='between(t,{t0},{t_out})'[b3];"
        f"[5:v]setpts=PTS+{t0}/TB[tx];[b3][tx]overlay={rx0}:{ry0}:enable='between(t,{t0},{t_out})':eof_action=pass[b3b];"
        f"[4:v]setpts=PTS+{t_out}/TB[lo];[b3b][lo]overlay=0:0:enable='gte(t,{t_out})':eof_action=pass[b4];"
        f"[b4]fade=t=in:st=0:d=0.3,fade=t=out:st={D - 0.3}:d=0.3,format=yuv420p[v]"
    )
    ff("-loop", "1", "-t", str(D), "-i", f"{d}/bg.jpg", "-loop", "1", "-t", str(D), "-i", f"{d}/over.png",
       "-i", f"{d}/lt_in.mov", "-loop", "1", "-t", str(D), "-i", f"{d}/lt_hold.png", "-i", f"{d}/lt_out.mov",
       "-i", f"{d}/txt.mov", "-f", "lavfi", "-t", str(D), "-i", "anullsrc=r=48000:cl=stereo",
       "-filter_complex", flt, "-map", "[v]", "-map", "6:a",
       "-t", str(D), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
       "-video_track_timescale", "15360", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", out)
    return dur(out)


def add_music(video, out, intro_len):
    """ټولې ویډیو ته شاته موزیک (له انټرو وروسته پیلېږي، په پای کې ورو کېږي)."""
    mus = next((os.path.join(HERE, "assets", f) for f in ("bg_music.mp3", "bg_music.m4a", "bg_music.wav")
                if os.path.exists(os.path.join(HERE, "assets", f))), None)
    total = vdur(video)
    if not mus:
        import motion as m
        mus = f"{WORK}/pad.wav"
        m.write_wav(mus, m.pad(total + 1, 110) * 0.6)
    ms = int(intro_len * 1000)
    ff("-i", video, "-stream_loop", "-1", "-i", mus, "-filter_complex",
       f"[1:a]aresample=48000,afade=t=in:st=0:d=1.2,adelay={ms}:all=1,loudnorm=I=-19:TP=-2:LRA=9,"
       f"aresample=48000,atrim=0:{total},afade=t=out:st={max(0, total - 2.5)}:d=2.5[mu];"
       f"[0:a][mu]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89[a]",
       "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
       "-movflags", "+faststart", out)


def normalize(src, out):
    """هر برخه: 1080p/30fps، او غږ دقیق د ویډیو هومره اوږد (چې غږ او انځور سره برابر پاتې شي)."""
    vd = float(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=duration", "-of", "csv=p=0", src], capture_output=True, text=True).stdout
               .strip() or dur(src))
    n = round(vd * FPS) / FPS
    has_audio = bool(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                                     "stream=index", "-of", "csv=p=0", src], capture_output=True, text=True).stdout.strip())
    a_in = [] if has_audio else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    ff("-i", src, *a_in,
       "-filter_complex",
       f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},"
       f"tpad=stop_mode=clone:stop_duration=1,trim=0:{n},setpts=PTS-STARTPTS,format=yuv420p[v];"
       f"[{0 if has_audio else 1}:a]aresample=48000,apad,atrim=0:{n},asetpts=PTS-STARTPTS[a]",
       "-map", "[v]", "-map", "[a]", "-t", f"{n}",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-video_track_timescale", "15360",
       "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", out)
    return n


def vdur(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                          "stream=nb_read_packets", "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    return int(out.strip()) / FPS


def assemble(parts, final):
    """دقیق یوځای کول: انځور بې له بدلون، او غږ د هرې برخې د انځور تر دقیق اوږدوالي پرې/ډک کېږي
    (PCM)، بیا یوازې یو ځل AAC — نو په ټوله ویډیو کې غږ یو ملي ثانیه هم مخکې/وروسته نه ځي."""
    vl, al = f"{WORK}/vlist.txt", f"{WORK}/alist.txt"
    with open(vl, "w") as fv, open(al, "w") as fa:
        for k, p in enumerate(parts):
            n = vdur(p)
            wav = f"{WORK}/a{k}.wav"
            ff("-i", p, "-vn", "-af", f"aresample=48000,apad,atrim=end_sample={round(n * 48000)}",
               "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", wav)
            fv.write(f"file '{p}'\n")
            fa.write(f"file '{wav}'\n")
    ff("-f", "concat", "-safe", "0", "-i", vl, "-f", "concat", "-safe", "0", "-i", al,
       "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
       "-movflags", "+faststart", final)


def thumbnail(cur, photo, out):
    from PIL import Image, ImageDraw
    from card import cover, logo_clean, font, HEAD, tw, rtl, fit, shade
    TW, TH = 1280, 720
    img = (cover(photo, TW, TH) if photo else Image.new("RGB", (TW, TH), (13, 71, 161))).convert("RGBA")
    img.alpha_composite(shade(TW, 460, 0, 235), (0, TH - 460))
    d = ImageDraw.Draw(img)
    lg = logo_clean(260)
    img.alpha_composite(lg, (24, 18))
    lab = f"{cur['label']} خبرونه"
    f = font(HEAD, 92)
    w = tw(d, lab, f)
    d.rounded_rectangle((TW - 50 - w - 50, 40, TW - 50, 170), 18, fill=(229, 57, 53))
    rtl(d, (TW - 75, 104), lab, f, (255, 255, 255), "rm")
    tf, tl = fit(d, cur["segs"][0]["title"], HEAD, [74, 66, 58], TW - 100, 2)
    y = TH - 70 - len(tl) * int(tf.size * 1.25)
    for ln in tl:
        rtl(d, (TW - 50, y), ln, tf, (255, 255, 255))
        y += int(tf.size * 1.25)
    rtl(d, (TW - 50, TH - 60), ps_date(), font(HEAD, 40), (255, 202, 40))
    img.convert("RGB").save(out, quality=92)
    return out


def ts(sec):
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


def render():
    import motion as m
    # د خبرونو روباټ ښايي لا خپل وضعیت نه وي ساتلی — تر ۶ دقیقو انتظار
    for attempt in range(19):
        st = load(STATE_FILE, {})
        cur = st.get("current")
        if cur and cur.get("status") in ("rendering", "ready") and cur["id"] not in load(DONE_FILE, {}):
            break
        if attempt == 18:
            print("هېڅ راپور د جوړېدو لپاره نشته")
            return
        time.sleep(20)
        subprocess.run("git fetch -q origin main && git checkout -q origin/main -- bulletin.json bulletin_done.json "
                       "2>/dev/null || git checkout -q origin/main -- bulletin.json", shell=True, cwd=HERE)
    os.makedirs(WORK, exist_ok=True)
    say(st, "🎬 ویډیو جوړېږي…")
    parts, chapters, t = [], [], 0.0
    full_parts = None
    auto = bool(cur.get("auto"))
    if auto:
        segs = list(enumerate(cur["segs"], 1))
    elif cur.get("full"):
        src = tg_download(cur["full"]["file_id"], f"{WORK}/full_src")
        ff("-i", src, "-vn", "-ar", "48000", "-ac", "2", f"{WORK}/full.wav")
        full_parts = split_full(f"{WORK}/full.wav", [sg["script"] for sg in cur["segs"]], WORK)
        segs = list(enumerate(cur["segs"], 1))
    else:
        segs = [(i, sg) for i, sg in enumerate(cur["segs"], 1) if str(i) in cur["voices"]]
    photos = {}
    for i, sg in segs:
        photos[i] = bot.download_image([sg.get("img")]) if sg.get("img") else None
    # ۱) Intro: د لومړي خبر انځور په شین سکرین کې
    first_photo = next((photos[i] for i, _ in segs if photos.get(i)), None)
    t += normalize(os.path.join(HERE, "assets", "intro.mp4"), f"{WORK}/p0.mp4")
    trans = os.path.join(HERE, "assets", "transition.mp4")
    tr_part = None
    if os.path.exists(trans):
        normalize(trans, f"{WORK}/tr.mp4")
        tr_part = f"{WORK}/tr.mp4"
    parts.append(f"{WORK}/p0.mp4")
    chapters.append(("00:00", "پیل"))
    # ۲) هر خبر
    intro_len = t
    for i, sg in segs:
        if auto:
            if tr_part and len(parts) > 1:
                parts.append(tr_part)
                t += vdur(tr_part)
            chapters.append((ts(t), sg["title"]))
            if not sg.get("summary"):
                sg["summary"] = re.sub(r"^.*?لومړی خبر:\s*", "", sg.get("script", ""))
                sg["summary"] = re.sub(r"\s*دا وو د نن خبرونه.*$", "", sg["summary"])
            import news_scene
            import photos as P
            try:
                pics = P.gather(sg) or ([photos[i]] if photos.get(i) else [])
            except Exception as e:
                print("photos:", e)
                pics = [photos[i]] if photos.get(i) else []
            t += news_scene.render(sg, pics, f"{WORK}/p{i}.mp4", FPS)
            parts.append(f"{WORK}/p{i}.mp4")
            print("text segment", i, "ok")
            continue
        if full_parts:
            wav = full_parts[i - 1]
        else:
            ogg = tg_download(cur["voices"][str(i)]["file_id"], f"{WORK}/v{i}.ogg")
            wav = f"{WORK}/v{i}.wav"
            ff("-i", ogg, "-ar", "48000", "-ac", "2", wav)
        if tr_part and len(parts) > 1:  # د دوو خبرونو ترمنځ ټرانزیشن
            parts.append(tr_part)
            t += vdur(tr_part)
        chapters.append((ts(t), sg["title"]))
        t += segment(i, sg, wav, photos.get(i), f"{WORK}/p{i}.mp4")
        parts.append(f"{WORK}/p{i}.mp4")
        print("segment", i, "ok")
    # ۳) Outro
    t += normalize(os.path.join(HERE, "assets", "outro.mp4"), f"{WORK}/pz.mp4")
    parts.append(f"{WORK}/pz.mp4")
    final = f"{WORK}/bisram_{cur['id']}.mp4"
    if auto:
        assemble(parts, f"{WORK}/nomusic.mp4")
        add_music(f"{WORK}/nomusic.mp4", final, intro_len)
    else:
        assemble(parts, final)
    thumb = thumbnail(cur, first_photo, f"{WORK}/thumb.jpg")

    # ۴) سرلیک، Description، Tags، Hashtags
    title = f"بصرام ټي وي | {cur['label']} خبرونه | {ps_date()} — {cur['segs'][0]['title']}"
    cats = {sg.get("cat") for _, sg in segs if sg.get("cat")}
    hashtags = ["#بصرام_ټي_وي", "#پښتو_خبرونه", "#افغانستان", "#تازه_خبرونه"] + \
               [f"#{c}" for c in cats if c and c != "نور"][:3]
    desc = (f"د بصرام ټي وي {cur['label']} خبرونه — {ps_date()}\n\n"
            "په دې خپرونه کې:\n" + "\n".join(f"{a} {b}" for a, b in chapters) +
            f"\n\n📢 ټلګرام: https://t.me/bisramtv\n📘 فیسبوک: Bisram TV\n\n"
            "زموږ چینل سبسکرایب کړئ او د زنګ تڼۍ ووهئ، چې هره ورځ تازه خبرونه ترلاسه کړئ.\n\n" +
            " ".join(hashtags))
    tags = ["بصرام ټي وي", "Bisram TV", "پښتو خبرونه", "افغانستان خبرونه", "تازه خبرونه", "Pashto news",
            "Afghanistan news", f"{cur['label']} خبرونه"] + [c for c in cats if c and c != "نور"]
    # ۵) اپلوډ
    link = None
    if yt.connected(KEY):
        try:
            vid, priv = yt.upload(KEY, final, title, desc, tags, "public", thumb)
            link = f"https://youtu.be/{vid}"
            note = "" if priv == "public" else \
                "\n\n⚠️ یوټیوب ویډیو Private کړه (پروژه لا تایید شوې نه ده). په YouTube Studio کې یې Public کړئ."
            say(st, f"✅ ویډیو یوټیوب ته پورته شوه:\n{link}{note}")
        except Exception as e:
            print("upload error:", e)
            say(st, f"⚠️ یوټیوب ته پورته نه شوه: {str(e)[:300]}")
    else:
        say(st, "ℹ️ یوټیوب لا وصل نه دی (/youtube). ویډیو درته دلته لېږم.")
    # فیسبوک پاڼې ته هم
    try:
        import fb
        page = fb.get_page(KEY)
        if page:
            fb_desc = (f"🎬 د بصرام ټي وي {cur['label']} ویډیويي خبرونه — {ps_date()}\n\n"
                       + "\n".join(f"• {sg['title']}" for _, sg in segs)
                       + (f"\n\n▶️ یوټیوب: {link}" if link else "") + "\n📢 ټلګرام: t.me/bisramtv\n\n"
                       + " ".join(hashtags))
            with open(final, "rb") as f:
                r = requests.post(f"https://graph-video.facebook.com/v23.0/{page[0]}/videos",
                                  data={"access_token": page[1], "title": title[:250], "description": fb_desc},
                                  files={"source": f}, timeout=1800).json()
            if r.get("id"):
                say(st, f"📘 ویډیو فیسبوک پاڼې ته هم پورته شوه: https://facebook.com/{r['id']}")
            else:
                print("facebook video:", r)
                say(st, f"⚠️ فیسبوک ته پورته نه شوه: {(r.get('error') or {}).get('message', '')[:200]}")
    except Exception as e:
        print("facebook video error:", e)
    # ویډیو مالک ته (که له ۵۰MB کمه وي)
    if os.path.getsize(final) < 49 * 1024 * 1024:
        with open(final, "rb") as f:
            tg("sendVideo", chat_id=st["owner"], caption=title[:1000], supports_streaming="true",
               files={"video": f})
    else:
        small = f"{WORK}/small.mp4"
        ff("-i", final, "-vf", "scale=1280:720", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
           "-c:a", "aac", "-b:a", "128k", small)
        if os.path.getsize(small) < 49 * 1024 * 1024:
            with open(small, "rb") as f:
                tg("sendVideo", chat_id=st["owner"], caption="(کوچنۍ نسخه) " + title[:900],
                   supports_streaming="true", files={"video": f})
    # په چینل کې خبر: که کوچنۍ وي، پخپله ویډیو؛ که نه، انځور او لینک
    cap = (f"🎬 <b>د بصرام ټي وي {cur['label']} خبرونه</b> — {ps_date()}\n\n"
           + "\n".join(f"🔹 {sg['title']}" for _, sg in segs)
           + (f"\n\n▶️ یوټیوب: {link}" if link else "") + "\n\n📢 @bisramtv")[:1000]
    vid_file = final if os.path.getsize(final) < 49 * 1024 * 1024 else f"{WORK}/small.mp4"
    sent = False
    if os.path.exists(vid_file) and os.path.getsize(vid_file) < 49 * 1024 * 1024:
        with open(vid_file, "rb") as f, open(thumb, "rb") as th:
            r = tg("sendVideo", chat_id=bot.CHANNEL, caption=cap, parse_mode="HTML", supports_streaming="true",
                   files={"video": f, "thumbnail": th})
        sent = r.get("ok")
        print("channel video:", sent, r.get("description"))
    if not sent and link:
        with open(thumb, "rb") as f:
            tg("sendPhoto", chat_id=bot.CHANNEL, caption=f"🎬 <b>{cur['label']} ویډیويي خبرونه</b> — {ps_date()}\n\n"
               f"▶️ {link}\n\n📢 @bisramtv", parse_mode="HTML", files={"photo": f})
    done = load(DONE_FILE, {})
    done[cur["id"]] = link
    with open(DONE_FILE, "w", encoding="utf-8") as f:
        json.dump(dict(list(done.items())[-30:]), f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tick"
    {"tick": tick, "render": render}[cmd]()
