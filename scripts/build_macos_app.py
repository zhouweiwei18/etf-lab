"""Package the existing locked environment as a standalone Apple Silicon app."""
import argparse
import importlib.metadata
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
APP_NAME = "ETF 量化实验室"


def _run(*args, **options):
    return subprocess.run(args, cwd=PROJECT, check=True, **options)


def _copy_runtime(destination, work):
    if sys.platform != "darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("请使用 Apple Silicon Mac 上项目的 Python 3.12 环境打包")
    if sys.prefix == sys.base_prefix:
        raise RuntimeError("请使用项目 .venv 中锁定的 Python 和依赖")
    base = Path(sys.base_prefix)
    executable = destination / "bin/python3.12"
    executable.parent.mkdir(parents=True)
    shutil.copy2(Path(sys.executable).resolve(), executable)
    shutil.copytree(base / "lib", destination / "lib",
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "pkgconfig"))

    uv = shutil.which("uv")
    if not uv:
        for candidate in (
            Path("/opt/homebrew/bin/uv"),
            Path("/usr/local/bin/uv"),
            Path.home() / ".local/bin/uv",
        ):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                uv = str(candidate)
                break
    if not uv:
        raise RuntimeError("构建机缺少 uv")
    exported = _run(uv, "export", "--locked", "--offline", "--no-dev", "--no-emit-project",
                    "--no-hashes", "--no-header", text=True, stdout=subprocess.PIPE,
                    env={**os.environ, "UV_CACHE_DIR": str(work / "uv-cache")}).stdout
    target = destination / "lib/python3.12/site-packages"
    target.mkdir()
    for line in exported.splitlines():
        if not line or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^ ;]+)", line)
        if not match:
            raise RuntimeError(f"未识别的运行依赖锁定项：{line}")
        name, version = match.groups()
        distribution = importlib.metadata.distribution(name)
        if distribution.version != version:
            raise RuntimeError(f"{name} 已安装版本 {distribution.version} 与锁定版本 {version} 不同")
        for record in distribution.files or ():
            if ".." in record.parts or "__pycache__" in record.parts or record.suffix == ".pyc":
                continue
            source = Path(distribution.locate_file(record))
            if source.is_file():
                output = target / record
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, output)
    return executable


def _build_app(image_root, work, version):
    app = image_root / f"{APP_NAME}.app"
    contents = app / "Contents"
    launcher = contents / "MacOS/ETF Lab"
    launcher.parent.mkdir(parents=True)
    resources = contents / "Resources"
    python = _copy_runtime(resources / "Python", work)
    shutil.copytree(PROJECT / "etflab", resources / "App/etflab",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    _run(python, "-IB", "-c",
         "import fastapi, uvicorn, pydantic, sqlite3; from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')",
         env={"PATH": "/usr/bin:/bin"})
    _run(python, "-B", "-c",
         "import etflab.api, etflab.desktop, etflab.public_market, etflab.ai_predictor, etflab.deepseek_client",
         env={"PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1", "PYTHONPATH": str(resources / "App")})

    swift_build = work / "swift-build"
    package_dir = PROJECT / "macos/ETFLabApp"
    swift_cmd = ["/usr/bin/swift", "build", "-c", "release", "--package-path", package_dir,
                 "--arch", "arm64", "--scratch-path", swift_build]
    if os.environ.get("ETFLAB_SWIFT_SDK"):
        swift_cmd.extend(["--sdk", os.environ["ETFLAB_SWIFT_SDK"]])
    if os.environ.get("ETFLAB_SWIFT_BUILD_SYSTEM"):
        swift_cmd.extend(["--build-system", os.environ["ETFLAB_SWIFT_BUILD_SYSTEM"]])
    _run(*swift_cmd, env={**os.environ, "CLANG_MODULE_CACHE_PATH": str(work / "swift-cache")})
    built_bin = swift_build / "arm64-apple-macosx/release/ETFLabApp"
    if not built_bin.is_file():
        built_bin = swift_build / "release/ETFLabApp"
    shutil.copy2(built_bin, launcher)
    launcher.chmod(0o755)

    icon = work / "icon.png"
    _run(launcher, "--render-icon", icon)
    iconset = work / "AppIcon.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale, suffix in ((1, ""), (2, "@2x")):
            pixels = str(size * scale)
            _run("/usr/bin/sips", "-z", pixels, pixels, icon, "--out",
                 iconset / f"icon_{size}x{size}{suffix}.png", stdout=subprocess.DEVNULL)
    _run("/usr/bin/iconutil", "-c", "icns", iconset, "-o", resources / "AppIcon.icns")
    with (contents / "Info.plist").open("wb") as plist:
        plistlib.dump({
            "CFBundleName": APP_NAME, "CFBundleDisplayName": APP_NAME, "CFBundleExecutable": launcher.name,
            "CFBundleIdentifier": "local.etflab.desktop", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version, "CFBundleVersion": version,
            "LSMinimumSystemVersion": "14.0", "LSRequiresNativeExecution": True,
            "NSHighResolutionCapable": True, "CFBundleIconFile": "AppIcon",
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "ETF Lab Snapshot JSON",
                    "CFBundleTypeRole": "Viewer",
                    "LSHandlerRank": "Alternate",
                    "LSItemContentTypes": ["public.json"],
                }
            ],
        }, plist)
    _run("/usr/bin/codesign", "--force", "--deep", "--sign", "-", app)
    _run("/usr/bin/codesign", "--verify", "--strict", app)
    (image_root / "Applications").symlink_to("/Applications")


def _default_output_path(version: str) -> Path:
    versions_dir = PROJECT / "versions"
    versions_dir.mkdir(parents=True, exist_ok=True)
    candidate = versions_dir / f"ETF-Lab-v{version}-arm64.dmg"
    if not candidate.exists():
        return candidate
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    stamped = versions_dir / f"ETF-Lab-v{version}-arm64-{stamp}.dmg"
    counter = 2
    while stamped.exists():
        stamped = versions_dir / f"ETF-Lab-v{version}-arm64-{stamp}-{counter}.dmg"
        counter += 1
    return stamped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, help="可选：自定义 .dmg 输出路径（默认输出到 versions/）")
    args = parser.parse_args()
    version = tomllib.loads((PROJECT / "pyproject.toml").read_text())["project"]["version"]
    if args.output is None:
        output = _default_output_path(version)
    else:
        output = args.output.resolve()
        if output.parent == (PROJECT / "versions").resolve():
            output.parent.mkdir(parents=True, exist_ok=True)
        if output.suffix != ".dmg" or not output.parent.is_dir() or output.exists():
            parser.error("请在已存在的目录中指定未使用的 .dmg 路径")
    with tempfile.TemporaryDirectory(prefix="etflab-build-") as folder:
        work = Path(folder)
        image_root = work / "image"
        image_root.mkdir()
        _build_app(image_root, work, version)
        image = work / "installer.dmg"
        _run("/usr/bin/hdiutil", "create", "-srcfolder", image_root, "-volname", APP_NAME,
             "-format", "UDZO", "-ov", image)
        _run("/usr/bin/hdiutil", "verify", image)
        with image.open("rb") as source, output.open("xb") as artifact:
            shutil.copyfileobj(source, artifact)
    print(output)


if __name__ == "__main__":
    main()
