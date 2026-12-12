"""Build QQ pages from a Tieba first floor without changing stored candidates."""
import asyncio
import logging
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .cards import FONT
from .core import CST, clean_excerpt
from .presentation import image_urls, load_image

log = logging.getLogger(__name__)
WIDTH, HEIGHT, PAD = 1080, 4600, 32
INNER = WIDTH - 2 * PAD


def parse(post, data, cfg):
    floor = next((x for x in data.get("post_list", []) if str(x.get("floor")) == "1"), {})
    uid = str(floor.get("author_id") or "")
    user = next((x for x in data.get("user_list", []) if uid and str(x.get("id")) == uid),
                floor.get("author") or {})
    post = replace(post, author=user.get("name_show") or user.get("name") or post.author)
    blocks, seen = [], set()
    remaining = int(cfg.get("summary_length", 500))
    limit = min(20, max(1, int(cfg.get("tieba_card_images", 12))))
    truncated = False

    def picture(urls):
        nonlocal truncated
        if not urls or urls[0] in seen:
            return
        seen.add(urls[0])
        if len(seen) <= limit:
            blocks.append(("image", urls))
        else:
            truncated = True

    for item in floor.get("content") or []:
        kind = str(item.get("type"))
        if kind == "3":
            picture(image_urls([item.get(k) for k in
                                ("origin_src", "original_pic", "big_cdn_src", "cdn_src", "src", "big_pic")], 4))
        elif item.get("text") and remaining > 0:
            value = str(item["text"])
            if blocks and blocks[-1][0] == "text":
                value = blocks.pop()[1] + value
            blocks.append(("text", value))
            remaining -= len(str(item["text"]))
    if not any(k == "text" for k, _ in blocks) and post.summary:
        blocks.insert(0, ("text", post.summary))
    if not seen:
        for url in image_urls(post.images, limit):
            picture([url])
    if truncated:
        blocks.append(("note", "更多配图请查看原帖"))
    full = "".join(v for k, v in blocks if k == "text").casefold()
    if any(str(w).strip().casefold() in full for w in cfg.get("blocked_words", []) if str(w).strip()):
        blocks = [("note", "正文已按屏蔽词设置隐藏")]
    return post, user, blocks


def decode(raw, avatar=False):
    with Image.open(BytesIO(raw)) as src:
        if src.width * src.height > 24000000:
            raise ValueError("oversize")
        src.draft("RGB", (INNER, HEIGHT))
        im = ImageOps.exif_transpose(src).convert("RGBA")
        if avatar:
            return ImageOps.fit(im, (84, 84))
        height = max(1, round(INNER * im.height / im.width))
        if height > 15000:
            raise ValueError("too tall")
        return im.resize((INNER, height), Image.Resampling.LANCZOS)


def check_image(raw):
    # Retain compressed bytes until layout, decoding one picture at a time.
    with Image.open(BytesIO(raw)) as src:
        if src.width * src.height > 24000000 or INNER * src.height > 15000 * src.width:
            raise ValueError("oversize")
        src.verify()
    return raw


async def fetch(session, urls, avatar=False):
    for url in urls:
        raw = await load_image(session, url, max_bytes=8 * 1024 * 1024)
        if raw:
            try:
                if avatar:
                    return url, await asyncio.to_thread(decode, raw, True)
                return url, await asyncio.to_thread(check_image, raw)
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
    return None, None


class Pages:
    def __init__(self):
        self.files = []
        self.reset()

    def reset(self):
        self.canvas = Image.new("RGB", (WIDTH, HEIGHT), "white")
        self.draw = ImageDraw.Draw(self.canvas)
        self.y = PAD

    def finish(self):
        buf = BytesIO()
        self.canvas.crop((0, 0, WIDTH, min(self.y + PAD, HEIGHT))).save(
            buf, "JPEG", quality=92, subsampling=0)
        self.files.append(buf.getvalue())

    def space(self, h):
        if self.y + h > HEIGHT - PAD:
            self.finish()
            self.reset()

    def label(self, x, y, text, size, color="#17181b", bold=0):
        font = ImageFont.truetype(str(FONT), size)
        self.draw.text((x, y), text, color, font=font, anchor="lm", stroke_width=bold)

    def paragraph(self, text, size, step, bold=0, color="#17181b"):
        font = ImageFont.truetype(str(FONT), size)
        for para in text.splitlines():
            line, width = "", 0
            for char in para:
                w = font.getlength(char)
                if width + w > INNER - 4:
                    self.space(step)
                    self.label(PAD, self.y + step//2, line, size, color, bold)
                    self.y += step
                    line, width = "", 0
                line += char
                width += w
            self.space(step)
            self.label(PAD, self.y + step//2, line, size, color, bold)
            self.y += step
        self.y += 22

    def header(self, p, user, avatar, forum, icon):
        d = self.draw
        blue = "#4078ff"
        d.rounded_rectangle((32, 30, 92, 90), 15, blue)
        self.label(45, 58, "贴", 34, "white", 1)
        if icon is not None:
            mask = Image.new("L", (60, 60))
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 59, 59), 12, 255)
            self.canvas.paste(icon.resize((60, 60)), (32, 30), mask)
        self.label(110, 58, clean_excerpt(forum, 24) + "吧", 34, bold=1)
        d.line((32, 118, 1048, 118), "#eceef2", 2)
        d.ellipse((32, 156, 116, 240), "#edf1fc")
        self.label(55, 196, (p.author or "贴")[0], 38, blue)
        if avatar is not None:
            mask = Image.new("L", (84, 84))
            ImageDraw.Draw(mask).ellipse((0, 0, 83, 83), 255)
            self.canvas.paste(avatar, (32, 156), mask)
        name = clean_excerpt(p.author, 19) or "楼主"
        self.label(136, 174, name, 36)
        level = str(user.get("level_id") or "")
        if level.isdigit() and level != "0":
            x = 154 + int(ImageFont.truetype(str(FONT), 36).getlength(name))
            d.rounded_rectangle((x, 156, x+88, 195), 8, blue)
            self.label(x+9, 174, "Lv."+level[:2], 24, "white")
        date = datetime.fromtimestamp(p.created, CST).strftime("%Y-%m-%d %H:%M") if p.created else ""
        self.label(136, 222, date+"   "+clean_excerpt(user.get("ip_address"), 12), 29, "#9499a5")
        self.y = 270
        if p.title:
            self.paragraph(clean_excerpt(p.title, 140), 54, 76, 1)

    def picture(self, im):
        for top in range(0, im.height, HEIGHT - 2*PAD):
            part = im.crop((0, top, INNER, min(im.height, top+HEIGHT-2*PAD)))
            self.space(part.height)
            mask = Image.new("L", part.size)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, INNER-1, part.height-1), 15, 255)
            self.canvas.paste(part, (PAD, self.y), Image.composite(
                part.getchannel("A"), Image.new("L", part.size), mask))
            self.y += part.height + 22

    def footer(self, p):
        self.space(88)
        y = self.y + 46
        d = self.draw
        d.line((32, self.y, 1048, self.y), "#edeff4", 2)
        self.label(36, y, "贴吧精华" if p.good else "贴吧热帖", 32, "#4975df")
        d.rounded_rectangle((490,y-16,530,y+14), 12, outline="#252932", width=3)
        d.line([(501,y+12),(504,y+20),(513,y+13)], "#252932", 3)
        self.label(548, y, str(p.comments), 32)
        self.label(812, y, "赞  "+str(p.likes if p.likes is not None else "—"), 32)
        self.y += 80


def render(p, user, blocks, avatar, cfg, icon=None):
    pages = Pages()
    info = cfg.get("include_title_author", True)
    if info:
        pages.header(p, user, avatar, cfg.get("tieba_forum", "女神异闻录夜幕魅影"), icon)
    remaining = int(cfg.get("summary_length", 500))
    failures = set()
    for index, (kind, value) in enumerate(blocks):
        if kind == "image" and value is not None:
            try:
                pages.picture(decode(value))
            except (OSError, ValueError, Image.DecompressionBombError):
                failures.add(index)
                pages.paragraph("配图无法解码，请查看原帖", 32, 48, color="#888e9b")
        elif kind == "text" and cfg.get("include_summary", True) and remaining:
            text = clean_excerpt(value, remaining, True)
            remaining -= len(text)
            if text and not (info and text == p.title):
                pages.paragraph(text, 46, 67)
        elif kind == "note" or kind == "image":
            pages.paragraph(value or "配图加载失败，请查看原帖", 32, 48, color="#888e9b")
    if info:
        pages.footer(p)
    if pages.y > PAD:
        pages.finish()
    return pages.files, failures


async def build(sources, p, cfg):
    try:
        data = await asyncio.wait_for(sources.tb("c/f/pb/page", kz=p.id, pn=1, rn=2, lz=1), 8)
        p, user, blocks = parse(p, data, cfg)
        icons = image_urls([(data.get("forum") or {}).get("avatar")])
    except Exception as exc:
        log.warning("Tieba %s detail: %s", p.id, type(exc).__name__)
        icons = []
        p, user, blocks = parse(p, {}, cfg)
    jobs = [(i, urls) for i, (k, urls) in enumerate(blocks) if k == "image"]
    if user.get("portrait") and cfg.get("include_title_author", True):
        portrait = quote(str(user["portrait"]).split("?")[0], safe="")
        jobs.append((-1, ["https://himg.bdimg.com/sys/portrait/item/"+portrait]))
    if icons and cfg.get("include_title_author", True):
        jobs.append((-2, icons))
    avatar, icon, delivered = None, None, {}
    sem = asyncio.Semaphore(3)

    async def run(i, urls):
        async with sem:
            url, im = await fetch(sources.session, urls, i < 0)
            return i, url, im

    tasks = [asyncio.create_task(run(i, urls)) for i, urls in jobs]
    if tasks:
        try:
            await asyncio.wait(tasks, timeout=18)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    for (i, _), task in zip(jobs, tasks):
        url, im = (None, None) if task.cancelled() or task.exception() else task.result()[1:]
        if i == -2:
            icon = im
        elif i == -1:
            avatar = im
        else:
            blocks[i] = ("image", im)
            if im is not None:
                delivered[i] = {"post": p.key, "url": url.split("?")[0]}
            else:
                log.warning("Tieba %s image %d unavailable", p.id, i)
    pages, failures = await asyncio.to_thread(render, p, user, blocks, avatar, cfg, icon)
    return pages, [item for i, item in delivered.items() if i not in failures]
