"""Собирает автономный «Маршрут» для встроенного просмотра в чате."""

import argparse
import base64
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent


def read_stylesheet(href):
    sheet = ROOT / href

    def embed_font(match):
        font = (sheet.parent / match[1]).read_bytes()
        encoded = base64.b64encode(font).decode("ascii")
        return f"url(data:font/woff2;base64,{encoded})"

    return re.sub(r"url\(([^()]+\.woff2)\)", embed_font, sheet.read_text())


def export_route(destination):
    page = (ROOT / "index.html").read_text()
    styles = [read_stylesheet(href) for href in re.findall(r'<link rel="stylesheet" href="([^"]+)">', page)]
    scripts = [(ROOT / src).read_text() for src in re.findall(r'<script src="([^"]+)"></script>', page)]
    route = re.search(r'<section class="goods route"[^>]*></section>', page)[0]
    content = ['<style>', *styles, '</style>', '<main id="goods-round" aria-label="Маршрут">',
               route, '</main>', '<script>', *scripts, '</script>']
    destination.write_text("\n".join(content))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    export_route(parser.parse_args().destination)
