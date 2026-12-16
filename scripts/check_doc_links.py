"""检查 Git 暂存区中 Markdown 的行内相对链接和标题锚点。"""
from functools import cache
import posixpath
import re
import subprocess
from urllib.parse import unquote, urlsplit


def git(*args):
    return subprocess.check_output(["git", *args], text=True)


@cache
def document(path):
    return re.sub(r"^```.*?^```.*?$", "", git("show", ":" + path), flags=re.M | re.S)


@cache
def headings(path):
    result = set()
    for title in re.findall(r"^#{1,6}\s+(.+)$", document(path), re.M):
        title = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", title)
        base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
        slug = base
        i = 0
        while slug in result:
            i += 1
            slug = f"{base}-{i}"
        result.add(slug)
    return result


def main():
    files = set(git("ls-files", "-z").split("\0")) - {""}
    docs = {p for p in files if p.endswith(".md")}
    errors = count = 0
    for path in sorted(docs):
        for raw in re.findall(r"\]\(([^)\s]+)\)", document(path)):
            url = urlsplit(raw)
            if url.scheme or url.netloc:
                continue
            count += 1
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(url.path))) if url.path else path
            exists = target in files or any(p.startswith(target + "/") for p in files)
            if not exists or (url.fragment and target in docs and unquote(url.fragment) not in headings(target)):
                print(f"{path} -> {raw}")
                errors += 1
    print(f"{len(docs)} 份文档，{count} 个相对链接，{errors} 个错误")
    return int(errors != 0)


if __name__ == "__main__":
    raise SystemExit(main())
