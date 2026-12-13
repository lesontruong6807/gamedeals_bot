#!/usr/bin/env python3
"""Báo deal game Steam / Epic giảm >= 90% và miễn phí 100% qua Telegram.

Nguồn: CheapShark (giá Steam + Epic), Steam appdetails (xác minh giá + thông tin game).
"""
import html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

CS_API = "https://www.cheapshark.com/api/1.0/deals"
STEAM_API = "https://store.steampowered.com/api/appdetails"
STORES = {"1": "Steam", "25": "Epic Games"}

# ---------------- Bộ lọc: chỉnh ở đây ----------------
MIN_PCT = 90              # giảm tối thiểu (100% = miễn phí luôn được báo)
STEAM_MIN_PRICE = 15.0    # Steam 90-99%: giá gốc tối thiểu (USD), tránh game rác
STEAM_MIN_RATING = 80     # Steam 90-99%: % đánh giá tích cực tối thiểu
STEAM_MIN_REVIEWS = 1000  # Steam 90-99%: số đánh giá tối thiểu
EPIC_MIN_PRICE = 20.0     # Epic: chỉ báo game miễn phí 100% có giá gốc từ mức này
FORGET_DAYS = 3           # deal biến mất quá lâu mới coi là kết thúc (để báo lại khi sale lại)
IMG_WIDTH = 320           # độ rộng ảnh (px) của tin game miễn phí
SEND_IMAGES = True        # True: mỗi game 1 thẻ có ảnh nhỏ; False: gom thành danh sách chữ
STORE_TAG = {"Steam": "🟦 Steam", "Epic Games": "⬛ Epic"}  # nhãn phân biệt cửa hàng
CHUNK = 3800              # độ dài tối đa mỗi tin danh sách (Telegram cho 4096)
# -----------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")
STATUS = os.path.join(HERE, "status.json")
HEARTBEAT_DAYS = 7
ERROR_COOLDOWN_H = 24
UA = {"User-Agent": "gamedeals-telegram-bot/1.0 (+https://github.com/lesontruong6807/gamedeals_bot)",
      "Accept": "application/json"}


def get_json(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as ex:
            body = ex.read()[:200].decode("utf-8", "replace")
            print(f"HTTP {ex.code} từ {url} (lần {i + 1}/{tries}): {body}")
            if i == tries - 1 or ex.code in (401, 403, 404):
                raise
            time.sleep(3 * (i + 1))


def fetch(src):
    if src:  # test offline: --file sample.json
        return json.load(open(src))
    out = []
    for page in range(40):
        q = urllib.parse.urlencode({"storeID": "1,25", "onSale": 1, "sortBy": "Savings",
                                    "pageSize": 60, "pageNumber": page})
        try:
            rows = get_json(f"{CS_API}?{q}")
        except urllib.error.HTTPError:
            if out:  # đã có dữ liệu các trang đầu (mức giảm cao nhất) -> dùng tạm
                print(f"Bỏ qua trang {page}, dùng {len(out)} deal đã lấy.")
                break
            raise
        out += rows
        if not rows or float(rows[-1]["savings"]) < MIN_PCT:
            break
        time.sleep(0.4)
    return out


def num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def is_free(d):
    return num(d["savings"]) >= 99.5


def qualifies(d):
    if d.get("storeID") not in STORES or num(d["savings"]) < MIN_PCT:
        return False
    if d["storeID"] != "1":  # Epic: chỉ game miễn phí 100% có giá gốc từ EPIC_MIN_PRICE
        return is_free(d) and num(d["normalPrice"]) >= EPIC_MIN_PRICE
    if is_free(d):
        return True
    return (num(d["normalPrice"]) >= STEAM_MIN_PRICE
            and num(d.get("steamRatingPercent")) >= STEAM_MIN_RATING
            and num(d.get("steamRatingCount")) >= STEAM_MIN_REVIEWS)


def rank(d):  # miễn phí trước, rồi game nhiều người đánh giá, rồi giảm sâu
    return (not is_free(d), -num(d.get("steamRatingCount")), -num(d["savings"]))


def steam_details(appid):
    try:
        j = get_json(f"{STEAM_API}?appids={appid}&cc=us&l=english")[str(appid)]
        return j["data"] if j.get("success") else None
    except Exception:
        return None


def build(d):
    """Gom thông tin hiển thị. Trả None nếu Steam xác nhận deal không còn đạt mức giảm."""
    cur, orig, pct = num(d["salePrice"]), num(d["normalPrice"]), round(num(d["savings"]))
    info = {"title": d["title"], "store": STORES[d["storeID"]], "image": html.unescape(d.get("thumb") or "") or None,
            "genres": [], "desc": "", "release": None, "rating": None, "meta": None,
            "link": f"https://www.cheapshark.com/redirect?dealID={d['dealID']}"}
    if num(d.get("steamRatingCount")) > 0:
        info["rating"] = (d.get("steamRatingText") or "", int(num(d["steamRatingPercent"])),
                          int(num(d["steamRatingCount"])))
    if num(d.get("metacriticScore")) > 0:
        info["meta"] = int(num(d["metacriticScore"]))
    if num(d.get("releaseDate")) > 0:
        info["release"] = time.strftime("%Y", time.gmtime(num(d["releaseDate"])))
    appid = d.get("steamAppID")
    if d["storeID"] == "1" and appid:
        info["link"] = f"https://store.steampowered.com/app/{appid}/"
        det = steam_details(appid)
        if det:
            po = det.get("price_overview")
            if po:
                if po["discount_percent"] < MIN_PCT:
                    return None  # dữ liệu CheapShark đã cũ
                cur, orig, pct = po["final"] / 100, po["initial"] / 100, po["discount_percent"]
            info["genres"] = [g["description"] for g in det.get("genres", [])][:3]
            info["desc"] = det.get("short_description", "")
            info["release"] = (det.get("release_date") or {}).get("date") or info["release"]
            info["image"] = det.get("header_image") or info["image"]
    info.update(cur=cur, orig=orig, pct=pct)
    return info


def esc(t):
    return html.escape(t, quote=False)


def meta_line(i):
    parts = []
    if i["rating"]:
        _, pct, cnt = i["rating"]
        parts.append(f"⭐ {pct}% tích cực ({cnt:,})")
    if i["meta"]:
        parts.append(f"Metacritic {i['meta']}")
    if i["genres"]:
        parts.append(esc(", ".join(i["genres"])))
    if i["release"]:
        parts.append(esc(str(i["release"])[-4:] if len(str(i["release"])) >= 4 else str(i["release"])))
    return " · ".join(parts)


def fmt_card(i):
    tag = STORE_TAG.get(i["store"], i["store"])
    lines = [f"{tag} · <b>{esc(i['title'])}</b>"]
    if i["cur"] == 0:
        lines.append(f"🆓 <b>MIỄN PHÍ 100%</b> (giá gốc ${i['orig']:,.2f})")
    else:
        lines.append(f"🔥 <b>-{i['pct']}%</b> · <b>${i['cur']:,.2f}</b> <s>${i['orig']:,.2f}</s>")
    if meta_line(i):
        lines.append(meta_line(i))
    if i["cur"] == 0 and i["desc"]:
        d = i["desc"] if len(i["desc"]) <= 160 else i["desc"][:157].rstrip() + "..."
        lines.append(esc(d))
    lines.append(f'<a href="{esc(i["link"])}">Xem trên {i["store"]}</a>')
    return "\n".join(lines)


def fmt_line(i):
    tag = STORE_TAG.get(i["store"], i["store"])
    lines = [f"{tag} · <b>{esc(i['title'])}</b> — <b>-{i['pct']}%</b> · ${i['cur']:,.2f} <s>${i['orig']:,.2f}</s>"]
    m = meta_line(i)
    link = f'<a href="{esc(i["link"])}">Xem</a>'
    lines.append(f"{m} · {link}" if m else link)
    return "\n".join(lines)


def chunks(header, blocks):
    """Ghép các khối thành nhiều tin, mỗi tin không quá CHUNK ký tự."""
    msgs, cur = [], header
    for b in blocks:
        if len(cur) + len(b) + 2 > CHUNK and cur != header:
            msgs.append(cur)
            cur = header + " (tiếp)"
        cur += "\n\n" + b
    msgs.append(cur)
    return msgs


def tg(method, fields, retry=True):
    tok = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    data = urllib.parse.urlencode(fields).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/{method}", data, timeout=30)
    except urllib.error.HTTPError as ex:
        if ex.code == 429 and retry:  # gửi quá nhanh -> chờ theo yêu cầu của Telegram rồi thử lại
            time.sleep(min(int(ex.headers.get("Retry-After", "5")) + 1, 60))
            return tg(method, fields, retry=False)
        print(f"Telegram {method} lỗi {ex.code}: {ex.read().decode('utf-8', 'replace')[:300]}")
        raise


def small(url):
    return "https://wsrv.nl/?" + urllib.parse.urlencode({"url": url, "w": IMG_WIDTH, "output": "jpg"})


def send(text, dry, image=None, silent=False):
    if dry:
        print(("[ảnh nhỏ: %s]\n" % image if image else "") + ("[im lặng]\n" if silent else "") + text,
              "\n" + "-" * 40)
        return
    chat = os.environ["TELEGRAM_CHAT_ID"].strip()
    extra = {"disable_notification": "true"} if silent else {}
    if image and len(text) <= 1024:  # giới hạn caption của Telegram
        for photo in (small(image), image):  # ảnh thu nhỏ trước, rồi ảnh gốc
            try:
                tg("sendPhoto", {"chat_id": chat, "photo": photo, "caption": text,
                                 "parse_mode": "HTML", **extra})
                return
            except Exception:
                pass
    try:
        tg("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML",
                           "disable_web_page_preview": "true", **extra})
    except urllib.error.HTTPError:  # lỗi định dạng HTML -> gửi chữ thường
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        tg("sendMessage", {"chat_id": chat, "text": plain, "disable_web_page_preview": "true", **extra})


def load(path):
    return json.load(open(path)) if os.path.exists(path) else {}


def run(dry, src, full=False):
    now = time.time()
    seen = {k: v for k, v in load(STATE).items() if now - v["t"] < FORGET_DAYS * 86400}
    cands = sorted((d for d in fetch(src) if qualifies(d)), key=rank)
    free_items, list_items = [], []
    for d in cands:
        key, free = f"{d['storeID']}:{d['gameID']}", is_free(d)
        prev = seen.get(key)
        if not full and prev and (prev["free"] or not free):  # đã báo, không có gì mới
            prev["t"] = now
            continue
        seen[key] = {"t": now, "free": free}
        info = build(d)
        if info is None:  # Steam xác nhận deal đã hết
            continue
        (free_items if info["cur"] == 0 else list_items).append(info)
        if not dry and not src:
            time.sleep(0.3)  # nhẹ tay với API của Steam
    pause = 0 if dry else 1.1
    total = len(free_items) + len(list_items)
    if total:
        title = "Danh sách đầy đủ" if full else "Deal mới"
        summary = f"<b>{title}: {total} game</b>"
        if free_items:
            summary += f"\n🆓 {len(free_items)} game miễn phí 100%"
        if list_items:
            summary += f"\n🔥 {len(list_items)} game Steam giảm từ {MIN_PCT}%"
        send(summary, dry)
        time.sleep(pause)
        for i in free_items:
            send(fmt_card(i), dry, i["image"])
            time.sleep(pause)
        if SEND_IMAGES:
            for i in list_items:  # thẻ có ảnh nhỏ, gửi im lặng để không rung máy liên tục
                send(fmt_card(i), dry, i["image"], silent=True)
                time.sleep(pause)
        elif list_items:
            for m in chunks(f"<b>{len(list_items)} game giảm từ {MIN_PCT}%</b>",
                            [fmt_line(i) for i in list_items]):
                send(m, dry)
                time.sleep(pause)
    elif full:
        send("<b>Danh sách đầy đủ</b>\n\nHiện chưa có game nào đạt tiêu chí.", dry)
    if not dry and not full:
        json.dump(seen, open(STATE, "w"))
    return cands


def explain(ex):
    if isinstance(ex, urllib.error.HTTPError) and ex.code in (403, 429):
        return f"Nguồn dữ liệu từ chối hoặc giới hạn truy cập (HTTP {ex.code})."
    if isinstance(ex, urllib.error.HTTPError):
        host = urllib.parse.urlparse(ex.url).netloc
        return f"Máy chủ {host} phản hồi lỗi HTTP {ex.code}."
    if isinstance(ex, (json.JSONDecodeError, KeyError, TypeError)):
        return "Dữ liệu nhận về có định dạng không như dự kiến. Có thể nguồn đã thay đổi cấu trúc."
    return f"Lỗi kết nối hoặc lỗi không xác định ({type(ex).__name__})."


def main():
    dry = "--dry-run" in sys.argv
    src = sys.argv[sys.argv.index("--file") + 1] if "--file" in sys.argv else None
    full = "--full" in sys.argv or os.environ.get("FULL_LIST", "").lower() == "true"
    status, now, changed = load(STATUS), time.time(), False
    try:
        cands = run(dry, src, full)
    except Exception as ex:
        if now - status.get("last_error_sent", 0) >= ERROR_COOLDOWN_H * 3600:
            try:
                send("<b>Cảnh báo hệ thống</b>\n\nBot chưa kiểm tra được deal game trong lần chạy này.\n"
                     f"Nguyên nhân: {html.escape(explain(ex))}\n\n"
                     "Bot sẽ tự thử lại ở lần chạy kế tiếp. Nếu lỗi kéo dài, "
                     "vui lòng kiểm tra tab Actions của repository để xem chi tiết.", dry)
                status["last_error_sent"] = now
            except Exception:
                pass
        status["in_error"] = True
        if not dry:
            json.dump(status, open(STATUS, "w"))
        raise
    if status.pop("in_error", False):
        send("<b>Thông báo hệ thống</b>\n\nBot đã hoạt động trở lại bình thường.", dry)
        changed = True
    if now - status.get("last_heartbeat", 0) >= HEARTBEAT_DAYS * 86400:
        free = sum(1 for d in cands if is_free(d))
        send("<b>Báo cáo định kỳ</b>\n\nBot đang hoạt động bình thường. "
             f"Hiện có {len(cands)} deal đạt tiêu chí, trong đó {free} game miễn phí.", dry)
        status["last_heartbeat"] = now
        changed = True
    if changed and not dry:
        json.dump(status, open(STATUS, "w"))


if __name__ == "__main__":
    main()
