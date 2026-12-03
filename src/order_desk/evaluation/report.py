"""What an evaluation leaves behind: one printable page and the files every
figure on it can be recomputed from.

orders.csv has one row per paired order, lines.csv one per order line,
unpaired.csv what could not be scored and why, run.json the parameters and
counts. The page is written in English, 简体中文 and 繁體中文.
"""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path

ORDER_COLUMNS = ["set", "item_id", "erp_ref", "customer", "date", "erp_lines", "extracted_lines",
                 "filled_lines", "lines_right", "skus_right", "fully_correct", "clean",
                 "baseline_lines_right"]  # fmt: skip

TEXT = {
    "en": {
        "title": "Your orders, read by the system",
        "headline": "of order lines came out with the right product and quantity, "
        "before anyone checked them",
        "basis": "Measured on {test} of your orders, after learning from {learn} earlier ones. "
        "Answer key: what your staff entered into your system.",
        "baseline": "On day one, before learning from your history",
        "fully": "Orders with every line right",
        "filled": "Of the lines the system filled in a product for, the share that were right",
        "left": "Lines the system left for a person to pick the product",
        "sku": "Lines with the right product",
        "quantity": "Right quantity, where the product was right",
        "clean": "Orders the system marked as needing no attention that were fully right",
        "flagged": "Orders with a mistake that the system flagged for a person",
        "counts": "{messages} messages read · {paired} matched to an order in your system · "
        "{unpaired_messages} messages and {unpaired_erp} orders could not be matched and were "
        "not scored · {skipped_files} files could not be read",
        "saving": "Time and cost, from the numbers you gave us",
        "saving_line": "{orders_per_month} orders a month × ({manual_minutes} − {review_minutes}) "
        "minutes × ${hourly_rate} an hour = {hours:.0f} hours, ${dollars:,.0f} a month",
        "limits": "Limits: the answer key is what was keyed into your system, so an order changed "
        "by phone shows as a difference. A person approves every order before it is exported. "
        "Ranges are 95% intervals; with few orders they are wide.",
        "range": "range",
        "na": "not enough orders",
    },
    "zh-Hans": {
        "title": "系统读取您的订单的结果",
        "headline": "的订单行在人工检查之前，产品和数量就已经正确",
        "basis": "在您的 {test} 张订单上测得，系统先从较早的 {learn} 张订单中学习。"
        "对照答案：您的员工录入系统的内容。",
        "baseline": "第一天、尚未学习您的历史订单时",
        "fully": "每一行都正确的订单",
        "filled": "系统自己填入产品的订单行中，正确的比例",
        "left": "系统没有把握、留给人工选择产品的订单行",
        "sku": "产品正确的订单行",
        "quantity": "产品正确时，数量也正确的比例",
        "clean": "系统标为无需处理、且完全正确的订单",
        "flagged": "有错误、且被系统标出交给人工的订单",
        "counts": "读取 {messages} 封邮件 · {paired} 封与您系统中的订单配对 · "
        "{unpaired_messages} 封邮件和 {unpaired_erp} 张订单无法配对，未计分 · "
        "{skipped_files} 个文件无法读取",
        "saving": "时间与成本（依您提供的数字）",
        "saving_line": "每月 {orders_per_month} 张订单 × "
        "({manual_minutes} − {review_minutes}) 分钟 "
        "× 每小时 ${hourly_rate} = 每月 {hours:.0f} 小时、${dollars:,.0f}",
        "limits": "限制：对照答案是录入您系统的内容，因此电话中更改过的订单会显示为差异。"
        "每张订单都由人批准后才会导出。范围为 95% 区间；订单少时范围较宽。",
        "range": "范围",
        "na": "订单数量不足",
    },
    "zh-Hant": {
        "title": "系統讀取您的訂單的結果",
        "headline": "的訂單行在人工檢查之前，產品和數量就已經正確",
        "basis": "在您的 {test} 張訂單上測得，系統先從較早的 {learn} 張訂單中學習。"
        "對照答案：您的員工輸入系統的內容。",
        "baseline": "第一天、尚未學習您的歷史訂單時",
        "fully": "每一行都正確的訂單",
        "filled": "系統自己填入產品的訂單行中，正確的比例",
        "left": "系統沒有把握、留給人工選擇產品的訂單行",
        "sku": "產品正確的訂單行",
        "quantity": "產品正確時，數量也正確的比例",
        "clean": "系統標為無需處理、且完全正確的訂單",
        "flagged": "有錯誤、且被系統標出交給人工的訂單",
        "counts": "讀取 {messages} 封郵件 · {paired} 封與您系統中的訂單配對 · "
        "{unpaired_messages} 封郵件和 {unpaired_erp} 張訂單無法配對，未計分 · "
        "{skipped_files} 個檔案無法讀取",
        "saving": "時間與成本（依您提供的數字）",
        "saving_line": "每月 {orders_per_month} 張訂單 × "
        "({manual_minutes} − {review_minutes}) 分鐘 "
        "× 每小時 ${hourly_rate} = 每月 {hours:.0f} 小時、${dollars:,.0f}",
        "limits": "限制：對照答案是輸入您系統的內容，因此電話中更改過的訂單會顯示為差異。"
        "每張訂單都由人核准後才會匯出。範圍為 95% 區間；訂單少時範圍較寬。",
        "range": "範圍",
        "na": "訂單數量不足",
    },
}

STYLE = """
body{font:15px/1.5 system-ui,"PingFang SC","Microsoft JhengHei",sans-serif;color:#1c1c1c;
max-width:44rem;margin:2rem auto;padding:0 1.25rem}
h1{font-size:1.3rem;margin:0 0 1.2rem}
.big{font-size:3.4rem;font-weight:600;line-height:1}
.sub{color:#555;margin:.3rem 0 1rem}
table{width:100%;border-collapse:collapse;margin:1rem 0}
td{padding:.45rem 0;border-top:1px solid #ddd;vertical-align:top}
td.n{text-align:right;white-space:nowrap;padding-left:1rem;font-variant-numeric:tabular-nums}
.small{color:#666;font-size:.85rem}
@media print{body{margin:1cm auto}}
"""


def _pct(metric: dict, text: dict) -> str:
    if metric["value"] is None:
        return text["na"]
    figure = f"{metric['value']:.0%}"
    if metric["ci"]:
        low, high = metric["ci"]
        figure += f' <span class="small">({text["range"]} {low:.0%}–{high:.0%})</span>'
    return figure


def render(result: dict, lang: str) -> str:
    text, scores, counts = TEXT[lang], result["scores"], result["counts"]
    rows = [
        ("filled", "filled_right_share"),
        ("left", "left_share"),
        ("fully", "orders_fully_correct_share"),
        ("sku", "sku_accuracy"),
        ("quantity", "quantity_accuracy"),
        ("clean", "clean_orders_correct_share"),
        ("flagged", "wrong_orders_flagged_share"),
    ]
    body = [
        f"<h1>{html.escape(text['title'])} — {html.escape(result['org'])}</h1>",
        f'<div class="big">{_pct(scores["lines_right_share"], text)}</div>',
        f'<p class="sub">{text["headline"]}</p>',
        f'<p class="small">{text["basis"].format(**counts)}</p>',
        "<table>",
    ]
    if result["baseline"]:
        figure = _pct(result["baseline"]["lines_right_share"], text)
        body.append(f'<tr><td>{text["baseline"]}</td><td class="n">{figure}</td></tr>')
    for label, metric in rows:
        body.append(
            f'<tr><td>{text[label]}</td><td class="n">{_pct(scores[metric], text)}</td></tr>'
        )
    body.append("</table>")
    if result["saving"]:
        saving = result["saving"]
        line = text["saving_line"].format(
            **saving["inputs"], hours=saving["hours_per_month"], dollars=saving["dollars_per_month"]
        )
        body.append(f"<p><strong>{text['saving']}</strong><br>{html.escape(line)}</p>")
    body.append(f'<p class="small">{text["counts"].format(**counts)}</p>')
    body.append(f'<p class="small">{text["limits"]}</p>')
    return (
        f'<!doctype html><html lang="{lang}"><meta charset="utf-8">'
        f"<title>{html.escape(text['title'])}</title><style>{STYLE}</style>"
        f"<body>{''.join(body)}</body></html>"
    )


def _csv(path: Path, header: list[str], rows: list) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def write_outputs(
    out_dir: Path,
    result: dict,
    orders: list[dict],
    lines: list[list],
    unpaired: list[dict],
    skipped: list[dict],
    rejected: list[dict],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    _csv(
        out_dir / "orders.csv",
        ORDER_COLUMNS,
        [[o.get(c, "") for c in ORDER_COLUMNS] for o in orders],
    )
    _csv(out_dir / "lines.csv", ["set", "erp_ref", "side", "sku", "quantity", "right"], lines)
    extra = [{"side": "file", "ref": s["file"], "reason": s["reason"]} for s in skipped]
    extra += [{"side": "erp_row", "ref": r["row"], "reason": r["reason"]} for r in rejected]
    rows = [[u["side"], u["ref"], u["reason"]] for u in unpaired + extra]
    _csv(out_dir / "unpaired.csv", ["side", "ref", "reason"], rows)
    (out_dir / "run.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), "utf-8")
    for lang in TEXT:
        (out_dir / f"report.{lang}.html").write_text(render(result, lang), encoding="utf-8")
