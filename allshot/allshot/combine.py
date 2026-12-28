"""Puts many screens into one picture. The monitors stay next to each other as on the desk, and so do the screens of each VM. Every VM
gets a place beside or below them, with its name above it."""
from PIL import Image, ImageDraw, ImageFont

GAP, BACK, INK = 24, (36, 36, 40), (235, 235, 235)
LONGEST = 30000                     # pixels; many programs cannot open wider pictures
FONTS = ("/usr/share/fonts/truetype/ubuntu/Ubuntu[wdth,wght].ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")


def _font(size):
    for path in FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _squeeze(spans):
    """Move [(start, length)] together where nothing is, for monitors that were left out."""
    moved, reach, shift = {}, None, 0
    for start, length in sorted(set(spans)):
        if reach is not None and start > reach:
            shift += start - reach
        moved[start] = start - shift
        reach = max(reach if reach is not None else start, start + length)
    first = min(moved.values())
    return {k: v - first for k, v in moved.items()}


def desk(screens):
    """One picture of the monitors of a computer or VM, placed as they are on its desk. screens: [dict(image, place=(x, y, w, h))]"""
    if len(screens) == 1:
        return screens[0]["image"]
    scale = max(s["image"].width / s["place"][2] for s in screens)      # nothing is made smaller
    places = [[round(v * scale) for v in s["place"]] for s in screens]
    xs, ys = _squeeze([(p[0], p[2]) for p in places]), _squeeze([(p[1], p[3]) for p in places])
    places = [(xs[x], ys[y], w, h) for x, y, w, h in places]
    out = Image.new("RGB", (max(p[0] + p[2] for p in places), max(p[1] + p[3] for p in places)), BACK)
    for s, (x, y, w, h) in zip(screens, places):
        image = s["image"]
        out.paste(image if image.size == (w, h) else image.resize((w, h), Image.Resampling.LANCZOS), (x, y))
    return out


def rows(sizes, gap):
    """Split the pictures, in order, into rows so that the whole is closest to the shape of a wide screen."""
    best = None
    for first in range(len(sizes)):
        for last in range(first, len(sizes)):
            limit = max(sum(w + gap for w, _h in sizes[first:last + 1]), max(w + gap for w, _h in sizes))
            lines, used = [[]], 0
            for i, (w, _h) in enumerate(sizes):
                if lines[-1] and used + w + gap > limit:
                    lines.append([])
                    used = 0
                lines[-1].append(i)
                used += w + gap
            wide = max(sum(sizes[i][0] + gap for i in line) for line in lines)
            high = sum(max(sizes[i][1] for i in line) + gap for line in lines)
            score = max(wide / 16, high / 9)
            if best is None or score < best[0]:
                best = (score, lines)
    return best[1]


def combine(screens):
    """screens: [dict(title, image, place, desk, group)]. Those with the same desk belong together, with the group's name or their titles above."""
    desks = {}
    for s in screens:
        desks.setdefault(s["desk"], []).append(s)
    tiles = [(ss[0]["group"] if ss[0]["group"] and len(ss) > 1 else ", ".join(s["title"] for s in ss), desk(ss)) for ss in desks.values()]
    if len(tiles) == 1:
        return tiles[0][1]
    text = max(18, min(48, max(image.height for _t, image in tiles) // 45))
    bar, font = round(text * 1.7), _font(text)
    sizes = [(image.width, image.height + bar) for _t, image in tiles]
    lines = rows(sizes, GAP)
    wide = max(sum(sizes[i][0] + GAP for i in line) for line in lines) + GAP
    high = sum(max(sizes[i][1] for i in line) + GAP for line in lines) + GAP
    out = Image.new("RGB", (wide, high), BACK)
    draw = ImageDraw.Draw(out)
    y = GAP
    for line in lines:
        x = GAP
        for i in line:
            title, image = tiles[i]
            while title and draw.textlength(title, font) > image.width:
                title = title[:-2].rstrip("…") + "…" if len(title) > 2 else ""
            draw.text((x, y + bar // 2), title, INK, font, anchor="lm")
            out.paste(image, (x, y + bar))
            x += image.width + GAP
        y += max(sizes[i][1] for i in line) + GAP
    if max(out.size) > LONGEST:
        out.thumbnail((LONGEST, LONGEST), Image.Resampling.LANCZOS)
    return out
