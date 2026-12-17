"""离线环境检查。启动时仅依赖标准库，诊断不打印路径和原始异常。"""

import re
import sys
import tempfile
import warnings
from contextlib import closing
from importlib import import_module


def _version(text):
    # 不把 rc、beta 等预发布版本当作同版本的正式版。
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?(?:\.post\d+)?(?:\+[^\s]+)?", text)
    if not match:
        return ()
    return tuple(int(n or 0) for n in match.groups())


def _package(name, module, minimum):
    try:
        installed = _version(import_module(module).__version__)
        if installed >= _version(minimum):
            if module == "PIL":
                import_module("PIL.Image").new("RGB", (1, 1))
                import_module("PIL.ImageFont").load_default(size=16)
            else:
                import_module("openpyxl").Workbook().close()
            print("[通过] {} {}".format(name, ".".join(map(str, installed))))
            return True
    except Exception:
        # 缺包、二进制组件损坏、旧解释器无法解析新版依赖时，继续检查其他项目。
        pass
    print('[失败] {} 缺失、版本过低或无法加载。请运行 python -m pip install "{}>={}"'
          .format(name, name, minimum))
    return False


def _sqlite():
    with closing(import_module("sqlite3").connect(":memory:")) as db:
        db.execute("CREATE TABLE checkup (n INTEGER)")
        db.execute("INSERT INTO checkup VALUES (1)")
        return db.execute("SELECT n FROM checkup").fetchone() == (1,)


def _temporary_file():
    with tempfile.TemporaryFile() as stream:
        stream.write(b"mathcheck")
        stream.seek(0)
        return stream.read() == b"mathcheck"


def _check(name, test, hint):
    try:
        if test():
            print("[通过] " + name)
            return True
    except Exception:
        pass
    print("[失败] {}。{}".format(name, hint))
    return False


def _font():
    # 依赖齐全后才复用绘图模块对各系统字体和 MATHCHECK_FONT 的实际检测。
    try:
        if import_module("mathcheck.render")._language([])[1]:
            print("[通过] 中文字体可用")
            return
    except Exception:
        print("[提示] 请先检查或取消 MATHCHECK_FONT 设置。")
    print("[提示] 未检测到可用的中文字体。可用 ASCII 化名运行英文示例。")
    print("       中文报表可安装 Noto Sans CJK，或用 MATHCHECK_FONT 指定中文字体文件。")


def run() -> int:
    python_ok = sys.version_info[:2] >= (3, 10)
    if python_ok:
        print("[通过] Python {}.{}.{}".format(*sys.version_info[:3]))
    else:
        print("[失败] 请安装 Python 3.10 或更高版本，并用新解释器重新检查。")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pillow = _package("Pillow", "PIL", "10.4")
        excel = _package("openpyxl", "openpyxl", "3.1.5")
        sqlite = _check("SQLite 读写", _sqlite, "请安装包含 sqlite3 的 Python 发行版。")
        temp = _check("临时文件读写", _temporary_file, "请检查临时目录的写入权限和剩余空间。")
        if python_ok and pillow and excel:
            _font()
        else:
            print("[提示] 请先修复 Python 或依赖，再检查中文字体。")
    return 0 if all((python_ok, pillow, excel, sqlite, temp)) else 1


if __name__ == "__main__":
    sys.exit(run())
