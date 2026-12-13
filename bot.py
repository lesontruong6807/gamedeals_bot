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
STEAM_MIN_REVIEWS = 1000  # Steam 90-99%: số đánh giá tối thiểu (Epic chỉ báo game free 100%)
MAX_PER_RUN = 8           # tối đa số tin mỗi lần chạy (phần còn lại để lần sau)
FIRST_RUN_MAX = 5         # lần chạy đầu tiên: chỉ gửi tối đa chừng này deal 90-99%
FORGET_DAYS = 3           # deal biến mất quá lâu mới coi là kết thúc (để báo lại khi sale lại)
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
    if is_free(d):
        return True
    if d["storeID"] != "1":  # Epic: chỉ báo game miễn phí 100%
        return False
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


def fmt(i, with_desc=True):
    e = lambda t: html.escape(t, quote=False)
    lines = [f"🎮 <b>{e(i['title'])}</b> · {i['store']}"]
    if i["cur"] == 0:
        lines.append(f"🆓 <b>MIỄN PHÍ 100%</b> (giá gốc ${i['orig']:,.2f})")
    else:
        lines.append(f"🔥 <b>Giảm {i['pct']}%</b>: <b>${i['cur']:,.2f}</b>  <s>${i['orig']:,.2f}</s>")
    if i["rating"]:
        txt, pct, cnt = i["rating"]
        extra = f" · Metacritic {i['meta']}" if i["meta"] else ""
        lines.append(f"⭐ {e(txt)} {pct}% ({cnt:,} đánh giá){extra}".replace("  ", " "))
    elif i["meta"]:
        lines.append(f"⭐ Metacritic {i['meta']}")
    tags = ", ".join(i["genres"])
    if tags or i["release"]:
        lines.append("🏷 " + " · ".join(x for x in (e(tags) if tags else "",
                                                    f"Phát hành: {e(str(i['release']))}" if i["release"] else "") if x))
    if with_desc and i["desc"]:
        desc = i["desc"] if len(i["desc"]) <= 220 else i["desc"][:217].rstrip() + "..."
        lines.append("📝 " + e(desc))
    lines.append(f"🔗 {i['link']}")
    return "\n".join(lines)


def tg(method, fields):
    tok = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    data = urllib.parse.urlencode(fields).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/{method}", data, timeout=30)
    except urllib.error.HTTPError as ex:
        print(f"Telegram {method} lỗi {ex.code}: {ex.read().decode('utf-8', 'replace')[:300]}")
        raise


def send(text, dry, image=None):
    if dry:
        print(("[ảnh: %s]\n" % image if image else "") + text, "\n" + "-" * 40)
        return
    chat = os.environ["TELEGRAM_CHAT_ID"].strip()
    if image and len(text) <= 1024:  # giới hạn caption của Telegram
        try:
            tg("sendPhoto", {"chat_id": chat, "photo": image, "caption": text, "parse_mode": "HTML"})
            return
        except Exception:
            pass  # ảnh hoặc định dạng lỗi -> thử tin chữ
    try:
        tg("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML",
                           "disable_web_page_preview": "true"})
    except urllib.error.HTTPError:  # lỗi định dạng HTML -> gửi chữ thường
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        tg("sendMessage", {"chat_id": chat, "text": plain, "disable_web_page_preview": "true"})


def load(path):
    return json.load(open(path)) if os.path.exists(path) else {}


def run(dry, src):
    first = not os.path.exists(STATE)
    now = time.time()
    seen = {k: v for k, v in load(STATE).items() if now - v["t"] < FORGET_DAYS * 86400}
    cands = sorted((d for d in fetch(src) if qualifies(d)), key=rank)
    sent = nonfree = 0
    for d in cands:
        key, free = f"{d['storeID']}:{d['gameID']}", is_free(d)
        prev = seen.get(key)
        if prev and (prev["free"] or not free):  # đã báo, không có gì mới
            prev["t"] = now
            continue
        if first and not free and nonfree >= FIRST_RUN_MAX:
            seen[key] = {"t": now, "free": free}  # lần đầu: ghi nhớ im lặng
            continue
        if sent >= MAX_PER_RUN:
            continue  # chưa đánh dấu -> lần chạy sau sẽ báo tiếp
        seen[key] = {"t": now, "free": free}
        info = build(d)
        if info is None:
            continue
        text = fmt(info)
        if len(text) > 1024:
            text = fmt(info, with_desc=False)
        send(text, dry, info["image"])
        sent += 1
        nonfree += 0 if free else 1
        if not dry:
            time.sleep(1)
    if not dry:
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
    status, now, changed = load(STATUS), time.time(), False
    try:
        cands = run(dry, src)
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
