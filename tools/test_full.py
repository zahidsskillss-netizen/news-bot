"""ازموینه: د تېرو څو خبرونو بشپړ متن او بشپړ راپور چاپوي (هېڅ نه خپروي)."""
import json, os, sys
os.environ.setdefault("PROFILE", "tech")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot

log = json.load(open(bot.STATE_FILE, encoding="utf-8"))["log"]
for x in log[-int(os.environ.get("N", "3")):]:
    print("=" * 60, "\n", x["link"])
    full = bot.article_text(x["link"])
    print(f"د مقالې متن: {len(full)} توري")
    if len(full) < bot.MIN_ARTICLE_CHARS:
        print("⏭️ بشپړ متن نه لري")
        continue
    res = bot.ai_rewrite(x["title"], full)
    if not isinstance(res, tuple):
        print("AI:", res)
        continue
    title, summary, cat = res
    head, rest = bot.split_long(title, summary)
    print(f"سرلیک: {title}\n--- د انځور لاندې ({len(head)}) ---\n{head}\n--- پاتې ({len(rest)}) ---\n{rest}")
