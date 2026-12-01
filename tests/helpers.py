from PIL import Image, ImageDraw


def make_image(path, size=(1024, 1536), color=(120, 170, 200), exif=False, text_corner=False):
    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    for y in range(size[1]):
        shade = int(80 * y / size[1])
        d.line([(0, y), (size[0], y)], fill=(color[0], min(255, color[1] + shade), color[2]))
    if text_corner:
        w, h = size
        for i in range(6):
            d.text((w - 160 + i * 18, h - 60), "AI", fill=(255, 255, 255))
            d.rectangle([w - 150 + i * 20, h - 90, w - 140 + i * 20, h - 30], outline=(255, 255, 255), width=3)
    kw = {}
    if exif:
        ex = Image.Exif()
        ex[0x010E] = "c2pa test description"
        kw["exif"] = ex.tobytes()
    img.save(path, **kw)
    return path
