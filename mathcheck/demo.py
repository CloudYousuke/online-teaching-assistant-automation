"""只从下面的算式和虚构来件生成一次本地演练，不读取现有资料。"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .engine import bank_key, dayof, evaluate, expected_week, put

DAY = "2025-04-08"
MONDAY = "2025-04-07"
EDITIONS = {"A": "初一上", "B": "初二", "C": "初三"}
LABELS = {"初一上": "7A", "初一下": "7B", "初二": "8", "初三": "9"}
ALIASES = {"A": "Alex", "B": "Blair", "C": "Casey"}


def _question(edition, day):
    n = dayof(day).day
    if edition == "初一上":
        problem, answer = f"x + 5 = {n + 5}", n
        reason = f"等式两边减去 5，得 x = {n}。"
    elif edition == "初一下":
        problem, answer = f"2x - 1 = {2 * n + 1}", n + 1
        reason = f"等式两边加 1，再除以 2，得 x = {n + 1}。"
    elif edition == "初二":
        problem, answer = f"(x + 2) / 3 = {n}", 3 * n - 2
        reason = f"等式两边乘 3，再减 2，得 x = {3 * n - 2}。"
    else:
        problem, answer = f"x^2 = {n * n},   x > 0", n
        reason = f"{n} 的平方是 {n * n}，题目限定 x 为正数，故取正根 {n}。"
    return {"Q1": {"problem": problem, "answer": str(answer), "reason": reason, "checked": True}}


def _worksheet(path, sid, day, problem, answer):
    """图片用 ASCII 字符，未安装中文字体也能生成和批注。"""
    image = Image.new("RGB", (1000, 600), "#F1F5F9")
    draw = ImageDraw.Draw(image)
    navy, teal = "#123052", "#006F62"

    def label(x, y, value, size, color=navy, anchor="lm"):
        draw.text((x, y), value, font=ImageFont.load_default(size=size),
                  fill=color, anchor=anchor)

    draw.rectangle((0, 0, 1000, 100), navy)
    label(60, 50, "DAILY MATH   /   DEMO", 32, "white")
    label(940, 50, day, 34, "#B4F4E9", "rm")
    label(60, 150, f"{ALIASES[sid]}   /   Grade {LABELS[EDITIONS[sid]]}", 30, teal)
    draw.rounded_rectangle((58, 198, 942, 535), radius=20, fill="white")
    label(96, 252, "Q1    Solve for x.", 30)
    label(96, 323, problem, 50)
    draw.line((96, 383, 900, 383), fill="#DDE6F0", width=3)
    label(96, 456, "Answer", 30, teal)
    label(270, 456, f"x = {answer}", 50)
    image.save(path)


def build(root: Path, *, with_reviews=True) -> None:
    """生成新目录，已存在时拒绝覆盖，全部来件时间为北京时间。"""
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    (root / "original").mkdir()
    roster = [
        {"id": sid, "name": f"虚构学生{sid}", "alias": alias,
         "grade": EDITIONS[sid][:2], "rooms": [f"room-{sid}"]}
        for sid, alias in ALIASES.items()
    ]
    put(root / "config.json", {
        "mode": "practice", "small": "small", "main": "main", "roster": roster,
        "targets": {"初一": "grade-7", "初二": "grade-8", "初三": "grade-9", "助理": "assistant"},
    })
    bank = {key: _question(*key.split("/")) for key in expected_week(MONDAY)}
    put(root / "bank.json", bank)
    put(root / "history.json", [])
    put(root / "reviews.json", {})

    # 消息编号、学生、到达日期、时间、卷面日、实际写下的答案、是否订正。
    # m02 和 m03 内容相同但消息编号不同。m09 恰好落在下一轮起点。
    events = [
        ("m01", "A", MONDAY, "22:01:00", MONDAY, "7", False),
        ("m02", "A", DAY, "20:20:00", DAY, "9", False),
        ("m03", "A", DAY, "20:21:00", DAY, "9", False),
        ("m04", "A", DAY, "20:35:00", DAY, "8", True),
        ("m05", "B", DAY, "21:10:00", DAY, "24", False),
        ("m06", "A", DAY, "21:12:00", None, None, False),
        ("m07", "A", DAY, "21:30:00", "2025-04-06", "6", False),
        ("m08", "C", DAY, "22:00:59", DAY, "8", False),
        ("m09", "B", DAY, "22:01:00", DAY, "22", True),
    ]
    inbox, synthetic = [], {}
    for mid, sid, arrived, clock, paper, answer, revised in events:
        room = f"room-{sid}"
        msg = {"id": mid, "room": room, "sender": f"family-{sid}", "account": "small",
               "at": f"{arrived}T{clock}+08:00"}
        if paper is None:
            msg.update(kind="question", text="这题除了移项，还有其他做法吗？")
        else:
            msg.update(kind="image", file=f"{mid}.png")
            edition = EDITIONS[sid]
            q = _question(edition, paper)["Q1"]
            _worksheet(root / "original" / msg["file"], sid, paper, q["problem"], answer)
            synthetic[f"{room}/{mid}"] = (sid, paper, edition, answer, revised)
        inbox.append(msg)
    put(root / "inbox.json", inbox)
    if not with_reviews:
        return

    # 先让引擎按原图生成票据。只有这批已知的合成数据可按预设答案填入复核。
    tickets = evaluate(root, DAY)[-1]["tickets"]
    reviews = {}
    for source, ticket in tickets.items():
        sid, paper, edition, answer, revised = synthetic[source]
        key = bank_key(edition, paper)
        page = {"day": paper, "edition": edition, "revision": revised}
        evidence = f"虚构卷面日期 {paper}，在本次题库周之外。"
        if key in bank:
            q = bank[key]["Q1"]
            evidence = f"虚构卷面日期 {paper}，作答 x = {answer}。{q['reason']}"
            page.update(bank_sha256=ticket["bank"][key], marks=[{
                "q": "Q1", "observed": f"x = {answer}", "ok": answer == q["answer"],
                "x": 0.86, "y": 0.76,
            }])
        reviews[source] = {"binding": ticket["binding"], "verified": True,
                           "classification": "homework", "student": sid,
                           "evidence": evidence, "pages": [page]}
    put(root / "reviews.json", reviews)
