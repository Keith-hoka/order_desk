"""Build the second demo: an electrical wholesaler's orders, in every format
customers really send.

Everything is invented -- company names, product codes, people -- and
generated from one seed: about 250 products, 15 customers, 36 orders as email
text, digital PDF purchase orders, scanned POs, photographed handwritten
notes, Excel order forms, Chinese chat screenshots and mixed Chinese-English
emails, plus the ERP export that says what each order was keyed in as. The
output under data/demo_electrical/ is committed; run this only to change it.
A rerun reproduces every file byte for byte except the Excel order forms,
which carry the time they were saved.

The images need a Chinese font and a handwriting-like font (macOS system
fonts by default; pass --cjk-font / --hand-font elsewhere).
"""

import argparse
import csv
import io
import json
import random
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

import openpyxl
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SEED = 20261201
OUT = Path("data/demo_electrical")
WHOLESALER = "Southline Electrical Supplies (demo data)"
ORDERS_ADDRESS = "orders@southline-demo.test"
AEDT = timezone(timedelta(hours=11))


def products() -> list[dict]:
    """About 250 invented products: code, name, unit, moq, max, price."""
    rows: list[dict] = []

    def add(code: str, name: str, unit: str, moq: int, price: float) -> None:
        row = {"Item Code": code, "Description": name, "UOM": unit, "Min Qty": moq}
        rows.append({**row, "Max Qty": moq * 400, "Sell Price": f"{price:.2f}"})

    for poles, tag in ((1, "single pole"), (2, "double pole"), (3, "three pole")):
        for amps in (6, 10, 16, 20, 25, 32, 40, 50, 63):
            add(
                f"MCB-{poles}P{amps:02d}",
                f"{amps}A {tag} MCB 6kA",
                "each",
                1,
                6.4 + amps * 0.11 + poles * 3,
            )
    for amps in (25, 40, 63):
        for ma in (30, 100):
            add(f"RCD-{amps}-{ma}", f"{amps}A {ma}mA RCD 2 pole", "each", 1, 38 + amps * 0.3)
    for size in ("1.0", "1.5", "2.5", "4.0", "6.0", "10", "16"):
        code = size.replace(".0", "").replace(".", "")  # 1.0 -> 1, 10 -> 10
        add(
            f"TPS-{code}-100",
            f"{size}mm twin and earth cable 100m",
            "roll",
            1,
            52 + float(size) * 31,
        )
        add(
            f"SDI-{code}-100",
            f"{size}mm single core building wire 100m",
            "roll",
            1,
            24 + float(size) * 14,
        )
    for mm in (16, 20, 25, 32, 40, 50):
        add(f"CON-R{mm}", f"{mm}mm rigid conduit 4m grey", "length", 10, 2.1 + mm * 0.12)
        add(f"CON-F{mm}", f"{mm}mm flexible corrugated conduit 25m", "roll", 1, 14 + mm * 0.9)
        add(f"CPL-{mm}", f"{mm}mm conduit coupling", "bag", 1, 3.2 + mm * 0.05)
        add(f"SAD-{mm}", f"{mm}mm conduit saddle", "bag", 1, 2.6 + mm * 0.04)
        add(f"ELB-{mm}", f"{mm}mm conduit elbow 90 degree", "bag", 1, 4.1 + mm * 0.07)
    for watts, length in ((20, 600), (40, 1200), (60, 1500)):
        for kelvin in (3000, 4000, 6000):
            add(
                f"LED-B{length}-{kelvin // 100}",
                f"LED batten {length}mm {watts}W {kelvin}K",
                "each",
                2,
                14 + watts * 0.42,
            )
    for watts in (7, 10, 13):
        for kelvin in (3000, 4000):
            add(
                f"LED-D{watts:02d}-{kelvin // 100}",
                f"LED downlight {watts}W 90mm cutout {kelvin}K",
                "each",
                4,
                5.2 + watts * 0.5,
            )
    for gang in (1, 2, 3, 4):
        add(f"SWT-{gang}G", f"{gang} gang wall switch 10A white", "each", 5, 3.4 + gang * 1.8)
        add(f"GPO-{gang}G", f"{gang} gang power point 10A white", "each", 5, 5.9 + gang * 2.4)
    for ip in ("IP55", "IP66"):
        for size in ("100x100x70", "150x110x70", "200x150x100", "300x220x120"):
            add(
                f"JB-{ip[2:]}-{size.split('x')[0]}",
                f"junction box {ip} {size}mm",
                "each",
                2,
                6.5 + int(size.split("x")[0]) * 0.07,
            )
    for length, width in ((100, 2.5), (150, 3.6), (200, 4.8), (300, 4.8), (370, 7.6)):
        for colour in ("black", "natural"):
            add(
                f"TIE-{length}-{colour[0].upper()}",
                f"cable tie {length}mm x {width}mm {colour} bag of 100",
                "bag",
                5,
                1.9 + length * 0.012,
            )
    for amps in (20, 32, 40, 63):
        add(f"ISO-{amps}", f"{amps}A rotary isolator IP66", "each", 1, 21 + amps * 0.5)
    for ways in (4, 6, 8, 12, 18, 24):
        add(f"DB-{ways:02d}", f"{ways} way surface distribution board", "each", 1, 34 + ways * 4.4)
    for mm in (20, 25, 32):
        add(f"GLD-{mm}", f"{mm}mm cable gland nylon IP68", "bag", 1, 6.8 + mm * 0.2)
    for size in ("6", "10", "16", "25", "35"):
        add(
            f"LUG-{size}",
            f"{size}mm2 copper cable lug M8 bag of 25",
            "bag",
            1,
            7.5 + int(size) * 0.6,
        )
    for colour in ("red", "black", "blue", "green", "white"):
        add(
            f"TAPE-{colour[:3].upper()}",
            f"PVC insulation tape 18mm x 20m {colour}",
            "roll",
            10,
            1.35,
        )
    for metres in (2, 3, 5, 10):
        add(f"EXT-{metres:02d}", f"extension lead 10A {metres}m", "each", 2, 7.5 + metres * 1.6)
    for amps in (10, 15, 20):
        add(f"PLG-{amps}", f"{amps}A 3 pin plug top clear", "each", 5, 3.1 + amps * 0.12)
        add(f"SKT-{amps}", f"{amps}A 3 pin extension socket clear", "each", 5, 3.6 + amps * 0.12)
    for size in ("25x16", "40x25", "50x50", "100x50"):
        add(
            f"DUCT-{size.replace('x', '')}",
            f"cable duct {size}mm 4m white",
            "length",
            5,
            4.4 + int(size.split("x")[0]) * 0.11,
        )
    for cores in (3, 4):
        for size in ("1.5", "2.5", "4.0", "6.0", "10", "16"):
            code = size.replace(".", "")
            add(
                f"ORG-{cores}C{code}",
                f"{size}mm {cores} core and earth orange circular 100m",
                "roll",
                1,
                88 + float(size) * 44 * cores / 3,
            )
    for amps in (10, 16, 20, 32):
        for curve in ("C", "D"):
            add(
                f"RCBO-{amps}{curve}",
                f"{amps}A RCBO 30mA {curve} curve 1 pole",
                "each",
                1,
                27 + amps * 0.4,
            )
    for size in ("M16", "M20", "M25", "M32"):
        add(f"LN-{size}", f"{size} locknut nylon bag of 50", "bag", 1, 4.2)
        add(f"ADP-{size}", f"{size} plain to screwed adaptor bag of 20", "bag", 1, 5.6)
    for mm in (6, 8, 10, 12):
        for length in (40, 60, 80):
            add(
                f"ANC-{mm}{length}",
                f"{mm}mm x {length}mm nylon anchor bag of 100",
                "bag",
                1,
                3.3 + mm * 0.3 + length * 0.02,
            )
    for watts in (10, 20, 30, 50, 100, 150):
        add(f"FLD-{watts:03d}", f"LED floodlight {watts}W IP65 5000K", "each", 1, 12 + watts * 0.62)
    for metres in (30, 50, 100):
        for size in ("4", "6"):
            add(
                f"SOL-{size}-{metres}",
                f"{size}mm solar DC cable twin {metres}m",
                "roll",
                1,
                31 + int(size) * 6 + metres * 0.9,
            )
    for ways in (1, 2, 4, 6):
        add(
            f"WP-GPO{ways}",
            f"weatherproof power point IP53 {ways} outlet",
            "each",
            2,
            13 + ways * 5.5,
        )
        add(f"MB-{ways}G", f"{ways} gang mounting block 34mm white", "each", 5, 1.4 + ways * 0.8)
    for kind, price in (("smoke alarm 240V photoelectric", 28.5), ("exhaust fan 250mm ceiling", 46.0),
                        ("doorbell transformer 8V", 17.9), ("sensor light twin spot LED", 39.0),
                        ("emergency exit sign LED", 64.0), ("bulkhead light LED 20W IP65", 31.5),
                        ("time clock 24 hour DIN rail", 27.0), ("contactor 25A 2 pole 240V coil", 33.4),
                        ("surge diverter 40kA single phase", 58.0), ("earth stake 1.4m copper clad", 12.6)):  # fmt: skip
        add(f"MISC-{len(rows):03d}", kind, "each", 1, price)
    return rows


CUSTOMERS = [
    ("C1001", "Northgate Electrical Contractors", "northgate-elec.test", "Mei Lin"),
    ("C1002", "Harbour Sparks", "harboursparks.test", "Tony Russo"),
    ("C1003", "Kelso Building Services", "kelsobuild.test", "Priya Nair"),
    ("C1004", "Brightway Shopfitting", "brightway-fit.test", "Sam O'Dea"),
    ("C1005", "Wattle Grove Maintenance", "wattlegrove.test", "Jo Petrovic"),
    ("C1006", "Ming Fa Renovation 明發裝修", "mingfa-reno.test", "陳先生"),
    ("C1007", "Golden Bridge Trading 金橋貿易", "goldenbridge.test", "王小姐"),
    ("C1008", "Parkside Strata Services", "parkside-strata.test", "Alan Whitby"),
    ("C1009", "Rapid Response Electrical", "rapidresponse-elec.test", "Dee Okafor"),
    ("C1010", "Hillcrest Air and Power", "hillcrest-ap.test", "Marco Bell"),
    ("C1011", "Eastwood Home Lighting 東木燈飾", "eastwood-light.test", "李太太"),
    ("C1012", "Coastline Solar Installers", "coastline-solar.test", "Bree Hammond"),
    ("C1013", "Ironbark Fabrication", "ironbark-fab.test", "Glen Tran"),
    ("C1014", "Lucky Star Kitchens 福星廚櫃", "luckystar-kitchens.test", "張師傅"),
    ("C1015", "Two Rivers Property Care", "tworivers-pc.test", "Nadia Farouk"),
]

# how people really name things; {name} is the catalogue description
ENGLISH_WORDINGS = [
    "{name}",
    "{short}",
    "{short} pls",
    "{code}",
    "{short} ({code})",
]
FORMATS = (
    ["body"] * 10 + ["pdf"] * 6 + ["scan"] * 4 + ["photo"] * 4 + ["xlsx"] * 5 + ["chat_zh"] * 4 + ["mixed_zh"] * 3
)  # fmt: skip
ZH_NAMES = {
    "MCB": "空气开关",
    "TPS": "电线",
    "CON": "线管",
    "LED": "灯",
    "SWT": "开关",
    "GPO": "插座",
    "JB": "接线盒",
    "TIE": "扎带",
    "TAPE": "电工胶布",
}


def short_name(name: str) -> str:
    """A clerk's shorthand: drop the trailing spec words."""
    words = name.replace(" 6kA", "").replace(" white", "").replace(" grey", "").split()
    return " ".join(words[:4]) if len(words) > 4 else " ".join(words)


def zh_wording(product: dict) -> str:
    prefix = product["Item Code"].split("-")[0]
    specs = [word for word in product["Description"].split() if any(ch.isdigit() for ch in word)]
    return f"{' '.join(specs[:2])} {ZH_NAMES[prefix]}"


def make_orders(rng: random.Random, catalogue: list[dict]) -> list[dict]:
    orders = []
    formats = FORMATS[:]
    rng.shuffle(formats)
    start = datetime(2026, 11, 2, 8, 30, tzinfo=AEDT)
    favourites = {code: rng.sample(catalogue, 14) for code, *_ in CUSTOMERS}
    for n, fmt in enumerate(formats):
        chinese = fmt in ("chat_zh", "mixed_zh")
        pool = [c for c in CUSTOMERS if ("一" <= c[1][-1] <= "鿿") == chinese]
        code, company, domain, contact = rng.choice(pool)
        lines = []
        for product in rng.sample(favourites[code], rng.randint(2, 5)):
            quantity = product["Min Qty"] * rng.choice((1, 2, 3, 5, 10))
            if chinese and product["Item Code"].split("-")[0] in ZH_NAMES:
                wording = zh_wording(product)
            else:
                template = rng.choice(ENGLISH_WORDINGS)
                wording = template.format(
                    name=product["Description"],
                    short=short_name(product["Description"]),
                    code=product["Item Code"],
                )
            lines.append({"sku": product["Item Code"], "quantity": quantity, "wording": wording,
                          "unit": product["UOM"]})  # fmt: skip
        when = start + timedelta(days=n * 0.78, minutes=rng.randint(0, 400))
        po = (
            f"PO-{rng.randint(10000, 99999)}"
            if fmt in ("pdf", "scan", "xlsx") or rng.random() < 0.3
            else None
        )
        orders.append({
            "n": n + 1, "format": fmt, "customer_code": code, "company": company,
            "sender": f"{contact} <orders@{domain}>", "contact": contact, "when": when,
            "po": po, "lines": lines, "ref": f"SO-{26000 + n + 1}",
        })  # fmt: skip
    return orders


# --- rendering ---


def order_text(order: dict) -> str:
    lines = "\n".join(f"{line['quantity']} x {line['wording']}" for line in order["lines"])
    po = f"Our PO {order['po']}.\n" if order["po"] else ""
    return f"Hi,\n\nPlease supply the following:\n\n{lines}\n\n{po}Thanks,\n{order['contact']}\n{order['company']}\n"


def mixed_text(order: dict) -> str:
    lines = "\n".join(f"{line['wording']} x {line['quantity']}" for line in order["lines"])
    return f"你好，\n\n麻烦帮我下单 (order please):\n\n{lines}\n\n这周五前送到 if possible. 谢谢!\n{order['contact']}\n{order['company']}\n"


def pdf_po(order: dict) -> bytes:
    pdf = FPDF()
    pdf.creation_date = order["when"]  # not today's: the same seed gives the same bytes
    pdf.add_page()
    pdf.set_font("helvetica", "B", 15)
    pdf.cell(text="PURCHASE ORDER", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=11)
    company = order["company"].encode("latin-1", "ignore").decode().strip()
    for text in (company + "  (demo data)", f"PO number: {order['po']}",
                 f"Date: {order['when']:%d %B %Y}", f"To: {WHOLESALER}", " "):  # fmt: skip
        pdf.cell(text=text, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", "B", 11)
    pdf.cell(110, 8, "Description", border=1)
    pdf.cell(25, 8, "Qty", border=1)
    pdf.cell(30, 8, "Unit", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=11)
    for line in order["lines"]:
        pdf.cell(110, 8, line["wording"], border=1)
        pdf.cell(25, 8, str(line["quantity"]), border=1)
        pdf.cell(30, 8, line["unit"], border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.cell(text=" ", new_x="LMARGIN", new_y="NEXT")
    contact = order["contact"].encode("latin-1", "ignore").decode().strip() or "Purchasing"
    pdf.cell(text=f"Ordered by: {contact}", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def _page(lines: list[str], font: ImageFont.FreeTypeFont, size=(1100, 760), ink="#1c2340",
          paper="#fbfaf5", step=64, jitter: random.Random | None = None) -> Image.Image:  # fmt: skip
    img = Image.new("RGB", size, paper)
    draw = ImageDraw.Draw(img)
    for i, text in enumerate(lines):
        dx = jitter.randint(-6, 10) if jitter else 0
        draw.text((60 + dx, 50 + i * step), text, fill=ink, font=font)
    return img


def scanned_po(order: dict, rng: random.Random, font_path: str) -> bytes:
    """A printed PO as it comes off a flatbed: slightly skewed, grey, soft."""
    font = ImageFont.truetype(font_path, 30)
    company = order["company"].encode("ascii", "ignore").decode().strip()
    rows = ["PURCHASE ORDER", f"{company} (demo data)", f"PO number: {order['po']}",
            f"Date: {order['when']:%d/%m/%Y}", ""]  # fmt: skip
    rows += [
        f"{line['quantity']:>5}  {line['unit']:<7} {line['wording']}" for line in order["lines"]
    ]
    img = _page(rows, font, size=(1240, 900), paper="#eeeeea", step=58)
    img = img.rotate(rng.uniform(-1.6, 1.6), expand=True, fillcolor="#eeeeea").convert("L")
    img = img.filter(ImageFilter.GaussianBlur(0.7))
    out = io.BytesIO()
    stamp = order["when"].timetuple()
    img.save(out, format="PDF", resolution=110, creationDate=stamp, modDate=stamp)
    return out.getvalue()


def photo_note(order: dict, rng: random.Random, font_path: str) -> bytes:
    """A handwritten note photographed on a bench."""
    font = ImageFont.truetype(font_path, 44)
    rows = ["order for " + order["company"].split()[0] + " (demo)"]
    rows += [f"{line['wording']}  x {line['quantity']}" for line in order["lines"]]
    rows += ["- " + order["contact"]]
    img = _page(rows, font, size=(1300, 140 + 78 * len(rows)), ink="#1b2a6b", paper="#f6f0dc",
                step=78, jitter=rng)  # fmt: skip
    img = img.rotate(rng.uniform(-4, 4), expand=True, fillcolor="#8a7f6a")
    out = io.BytesIO()
    img.filter(ImageFilter.GaussianBlur(0.9)).save(out, format="JPEG", quality=72)
    return out.getvalue()


def chat_screenshot(order: dict, font_path: str) -> bytes:
    """A chat on a phone, in Chinese: the order as speech bubbles."""
    font = ImageFont.truetype(font_path, 34)
    small = ImageFont.truetype(font_path, 24)
    bubbles = ["老板，帮我下个单（演示数据）"]
    bubbles += [
        f"{line['wording']} {line['quantity']}{'个' if line['unit'] == 'each' else '份'}"
        for line in order["lines"]
    ]
    bubbles += ["明天能送吗？"]
    img = Image.new("RGB", (750, 220 + 96 * len(bubbles)), "#ededed")
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, 750, 96), fill="#f7f7f7")
    draw.text((290, 28), order["contact"], fill="#111", font=font)
    y = 130
    for text in bubbles:
        width = int(draw.textlength(text, font=font)) + 44
        draw.rounded_rectangle((30, y, 30 + width, y + 72), radius=14, fill="#ffffff")
        draw.text((52, y + 16), text, fill="#111", font=font)
        y += 96
    draw.text((300, y + 10), order["when"].strftime("%m月%d日 %H:%M"), fill="#999", font=small)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def order_form(order: dict) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Order"
    sheet.append([f"{order['company']} — order form (demo data)"])
    sheet.append(["PO", order["po"]])
    sheet.append([])
    sheet.append(["Item", "Qty", "Unit"])
    for line in order["lines"]:
        sheet.append([line["wording"], line["quantity"], line["unit"]])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


ATTACHED = {
    "pdf": ("purchase-order.pdf", "application", "pdf"),
    "scan": ("scan.pdf", "application", "pdf"),
    "photo": ("IMG_order.jpg", "image", "jpeg"),
    "xlsx": (
        "order-form.xlsx",
        "application",
        "vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
    "chat_zh": ("wechat-screenshot.png", "image", "png"),
}


def message(order: dict, rng: random.Random, fonts: dict) -> bytes:
    msg = EmailMessage()
    msg["From"] = order["sender"]
    msg["To"] = ORDERS_ADDRESS
    msg["Date"] = order["when"]
    msg["Message-ID"] = f"<demo-{order['n']:03d}@{order['sender'].split('@')[1].rstrip('>')}>"
    fmt = order["format"]
    if fmt == "body":
        msg["Subject"] = f"Order {order['po'] or ''}".strip()
        msg.set_content(order_text(order))
    elif fmt == "mixed_zh":
        msg["Subject"] = "下单 order"
        msg.set_content(mixed_text(order), charset="gbk", cte="8bit")
    else:
        msg["Subject"] = {"pdf": f"PO {order['po']}", "scan": "Scanned order", "photo": "order",
                          "xlsx": f"Order form {order['po']}", "chat_zh": "Fwd: 客户订单"}[fmt]  # fmt: skip
        msg.set_content("Please see attached.\n" if fmt != "chat_zh" else "见截图\n")
        data = {
            "pdf": lambda: pdf_po(order),
            "scan": lambda: scanned_po(order, rng, fonts["print"]),
            "photo": lambda: photo_note(order, rng, fonts["hand"]),
            "xlsx": lambda: order_form(order),
            "chat_zh": lambda: chat_screenshot(order, fonts["cjk"]),
        }[fmt]()
        name, maintype, subtype = ATTACHED[fmt]
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
        msg.set_boundary(f"=====demo-{order['n']:03d}=====")  # not random: stable bytes
    return msg.as_bytes()


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cjk-font", default="/System/Library/Fonts/STHeiti Medium.ttc")
    parser.add_argument(
        "--hand-font", default="/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf"
    )
    parser.add_argument(
        "--print-font", default="/System/Library/Fonts/Supplemental/Courier New.ttf"
    )
    args = parser.parse_args()
    fonts = {"cjk": args.cjk_font, "hand": args.hand_font, "print": args.print_font}

    rng = random.Random(SEED)
    catalogue = products()
    orders = make_orders(rng, catalogue)
    (OUT / "orders").mkdir(parents=True, exist_ok=True)
    write_csv(OUT / "products.csv", catalogue)
    write_csv(OUT / "customers.csv", [
        {"Customer Code": code, "Company Name": company, "Domain": domain}
        for code, company, domain, _ in CUSTOMERS
    ])  # fmt: skip
    truth = []
    for order in orders:
        name = f"{order['n']:02d}-{order['format']}.eml"
        (OUT / "orders" / name).write_bytes(message(order, rng, fonts))
        for line in order["lines"]:
            truth.append({"Order No": order["ref"], "Customer PO": order["po"] or "",
                          "Customer": order["company"], "Order Date": f"{order['when']:%Y-%m-%d}",
                          "Item Code": line["sku"], "Qty": line["quantity"]})  # fmt: skip
    write_csv(OUT / "erp_export.csv", truth)
    summary = {"seed": SEED, "products": len(catalogue), "customers": len(CUSTOMERS),
               "orders": len(orders), "order_lines": len(truth),
               "formats": {f: FORMATS.count(f) for f in sorted(set(FORMATS))}}  # fmt: skip
    (OUT / "MANIFEST.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
