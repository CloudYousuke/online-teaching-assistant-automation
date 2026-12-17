"""在本机批注作业、绘制化名成绩图、导出仅供助理使用的实名表格。"""

import os
from datetime import date, datetime, timedelta
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.writer.excel import ExcelWriter
from PIL import Image, ImageDraw, ImageFont, ImageOps


GRADES = {"初一": 7, "初二": 8, "初三": 9}
INK, TEAL, MUTED = "#123052", "#006F62", "#475F79"


def annotate(src: Path, dest: Path, marks: list[dict]) -> Path:
    """按正向照片上的比例坐标画勾或叉。左上角 (0, 0)，右下角 (1, 1)。"""
    if dest.exists() and src.samefile(dest):
        raise ValueError("批注文件不能覆盖原图")
    with Image.open(src) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
    image.info.clear()
    draw = ImageDraw.Draw(image)
    radius = max(4, round(min(image.size) * 0.045))
    width = max(2, round(radius / 5))
    for mark in marks:
        x, y, ok = mark["x"], mark["y"], mark["ok"]
        if type(ok) is not bool or any(
            type(n) not in (int, float) or not 0 <= n <= 1 for n in (x, y)
        ):
            raise ValueError("批注坐标须在 0 到 1 之间，ok 须为布尔值")
        cx, cy = round(x * (image.width - 1)), round(y * (image.height - 1))
        left, right = cx - radius, cx + radius
        top, bottom = cy - radius, cy + radius
        if ok:
            lines = [[(left, cy), (cx - radius // 3, bottom), (right, top)]]
        else:
            lines = [[(left, top), (right, bottom)], [(left, bottom), (right, top)]]
        for line in lines:
            draw.line(line, fill="#E51027", width=width, joint="curve")
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.save(dest, quality=95)
    return dest


def _font_file() -> str | None:
    override = os.getenv("MATHCHECK_FONT")
    if override:
        return override
    candidates = [
        Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc",
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Light.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    ]
    return next((str(p) for p in candidates if p.is_file()), None)


@lru_cache(maxsize=32)
def _font(path, size):
    try:
        return ImageFont.truetype(path, size) if path else ImageFont.load_default(size=size)
    except OSError as error:
        raise ValueError("无法读取字体，请将 MATHCHECK_FONT 指向可用的中文字体文件") from error


def _language(roster):
    path = _font_file()
    font = _font(path, 24)
    chinese = bytes(font.getmask("数")) != bytes(font.getmask("学"))
    if not chinese and any(not student["alias"].isascii() for student in roster):
        raise ValueError("请安装 Noto Sans CJK，或将 MATHCHECK_FONT 指向中文字体文件")
    return path, chinese


def _table(dest, font_file, title, period, note, headers, widths, rows,
           highlights=(), daily_columns=()):
    """表头和正文共用列宽。传入前由调用方筛掉所有非公开字段。"""
    w = sum(widths) + 56
    image = Image.new("RGB", (w, 254 + 66 * max(1, len(rows))), "#F1F5F9")
    draw = ImageDraw.Draw(image)

    def label(x, y, value, size, color, anchor="mm", limit=None):
        text = str(value)
        font = _font(font_file, size)
        if limit:
            while draw.textlength(text, font=font) > limit and size > 16:
                size -= 2
                font = _font(font_file, size)
            if draw.textlength(text, font=font) > limit:
                raise ValueError("化名过长，请缩短后重新生成")
        draw.text((x, y), text, fill=color, font=font, anchor=anchor)

    draw.rectangle((0, 0, w, 106), INK)
    draw.rectangle((28, 34, 35, 74), "#50DCC3")
    label(55, 52, title, 40, "white", "lm")
    label(w - 32, 54, period, 30, "#B4F4E9", "rm")
    label(32, 141, note, 26, MUTED, "lm")
    for i, row in enumerate([headers, *rows]):
        x, y = 28, 176 + 66 * i
        for j, (value, width) in enumerate(zip(row, widths)):
            bg = "#DDE6F0" if not i else ("#FFFFFF" if i % 2 else "#F8FAFC")
            color = INK
            if j in highlights:
                bg, color = ("#C5EBE4" if not i else "#E3F7F2"), TEAL
            if j in daily_columns and value == 0:
                color = "#A04205"
            draw.rectangle((x, y, x + width - 2, y + 64), bg)
            if value is not None:
                label(x + width // 2, y + 32, value, 24 if not i else 32, color,
                      limit=width - 10)
            x += width
    if not rows:
        label(w // 2, 274, "—", 32, MUTED)
    image.save(dest)
    return dest


def _workbook(dest, roster, scores, days):
    book = Workbook()
    sheet = book.active
    sheet.title = "数学打卡"
    sheet.freeze_panes = "E2"
    sheet.append(["学生编号", "姓名", "年级", "累计分", *days])
    for row, student in enumerate(roster, start=2):
        values = [scores.get((student["id"], d)) for d in days]
        sheet.append([None, None, None, sum(v for v in values if v is not None), *values])
        for column, key in enumerate(("id", "name", "grade"), start=1):
            # 显式写为字符串，保留前导零和等号，避免被 Excel 当成公式。
            cell = sheet.cell(row, column, str(student[key]))
            cell.data_type = "s"
    for cell in sheet[1]:
        sheet.column_dimensions[get_column_letter(cell.column)].width = 18 if cell.column < 3 else 14
        cell.fill = PatternFill("solid", fgColor=INK[1:])
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(horizontal="center")
    sheet.auto_filter.ref = sheet.dimensions
    # 投递清单包含附件哈希。固定文档时间和 ZIP 条目时间，避免重跑时生成新版本。
    book.properties.created = book.properties.modified = datetime.fromisoformat(days[-1])
    raw = BytesIO()
    ExcelWriter(book, ZipFile(raw, "w")).save()
    with ZipFile(raw) as source, ZipFile(dest, "w") as target:
        for name in source.namelist():
            target.writestr(ZipInfo(name), source.read(name), compress_type=ZIP_DEFLATED)
    return dest


def _date(day):
    parsed = date.fromisoformat(day)
    if day != parsed.isoformat():
        raise ValueError("日期格式须为 YYYY-MM-DD")
    return parsed


def reports(out: Path, day: str, roster: list[dict],
            scores: dict[tuple[str, str], int]) -> dict[str, Path]:
    """按 (学生编号, 卷面日) 取分。含 0 分的人数计入参与，缺交留空。"""
    _date(day)
    days = sorted({d for _, d in scores if d <= day} | {day})
    for d in days:
        _date(d)
    font, zh = _language(roster)
    out.mkdir(parents=True, exist_ok=True)
    files, summary = {}, []
    for grade, number in GRADES.items():
        students = [s for s in roster if s["grade"] == grade]
        today = [scores.get((s["id"], day)) for s in students]
        count = len(today) - today.count(None)
        name = grade if zh else f"Grade {number}"
        summary.append([name, len(today), count, today.count(1), today.count(0)])
        rows = [
            [s["alias"], score, sum(scores.get((s["id"], d), 0) for d in days)]
            for s, score in zip(students, today)
        ]
        files[grade] = _table(
            out / f"daily-g{number}-{day}.png", font,
            f"{name}   数学打卡" if zh else f"{name}   Daily maths", day,
            f"参与 {count} / {len(today)} 人     0 分计入参与，空白表示暂无记录" if zh
            else f"Submitted {count} / {len(today)}     Zero counts. Blank = no record.",
            ["化名", "当日得分", "累计分"] if zh else ["Alias", "Today", "Total"],
            [400, 260, 260], rows, highlights=(1,), daily_columns=(1,),
        )
    total = ["合计" if zh else "Total", *(sum(col) for col in list(zip(*summary))[1:])]
    files["助理"] = _table(
        out / f"assistant-{day}.png", font, "数学打卡汇总" if zh else "Daily maths", day,
        "按卷面日期统计，0 分计入参与人数" if zh else "Zero scores count as submissions.",
        ["年级", "在册", "参与", "1 分", "0 分"] if zh
        else ["Grade", "Enrolled", "Submitted", "1 point", "0 points"],
        [200, 180, 200, 170, 170], [*summary, total], (2,),
    )
    files["Excel"] = _workbook(out / f"assistant-{day}.xlsx", roster, scores, days)
    return files


def biweekly(out: Path, end: str, roster: list[dict],
             scores: dict[tuple[str, str], int]) -> dict[str, Path]:
    last = _date(end)
    days = [(last - timedelta(days=n)).isoformat() for n in range(13, -1, -1)]
    font, zh = _language(roster)
    out.mkdir(parents=True, exist_ok=True)
    headers = ["化名", "总分"] if zh else ["Alias", "Total"]
    for week in range(2):
        headers.extend(d[5:].replace("-", "/") for d in days[7 * week:7 * week + 7])
        headers.append(f"第{week + 1}周小计" if zh else f"Week {week + 1}")
    files = {}
    for grade, number in GRADES.items():
        rows = []
        for student in roster:
            if student["grade"] != grade:
                continue
            values = [scores.get((student["id"], d)) for d in days]
            first, second = values[:7], values[7:]
            rows.append([student["alias"], values.count(1),
                         *first, first.count(1), *second, second.count(1)])
        files[grade] = _table(
            out / f"biweekly-g{number}-{end}.png", font,
            f"{grade}   数学打卡双周表" if zh else f"Grade {number}   Two weeks",
            f"{days[0]}   /   {days[-1]}",
            "按卷面日期统计    0 分计入参与，空白表示暂无记录" if zh
            else "Zero counts as a submission. Blank = no record.",
            headers, [260, 96] + ([92] * 7 + [130]) * 2, rows,
            highlights=(1, 9, 17), daily_columns=(*range(2, 9), *range(10, 17)),
        )
    return files
