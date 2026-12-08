"""Serve a design proposal over the existing local catalog and Nuxt build."""
import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

THEMES = Path(__file__).resolve().parent
PROJECT = THEMES.parents[1]
sys.path.insert(0, str(PROJECT / "e2e"))
from origin import origin_server


def prepare(directory: Path, theme: str) -> None:
    public = PROJECT / "frontend/.output/public"
    if not (public / "200.html").is_file():
        raise SystemExit("Сначала соберите frontend по инструкции frontend/README.md")
    (directory / "_nuxt").symlink_to(public / "_nuxt", target_is_directory=True)
    (directory / "design-assets").symlink_to(THEMES.parent / "assets", target_is_directory=True)
    (directory / "theme.css").symlink_to(THEMES / f"{theme}.css")
    for template in public.rglob("*.html"):
        target = directory / template.relative_to(public)
        target.parent.mkdir(parents=True, exist_ok=True)
        page = template.read_text().replace("<html ", f'<html data-design="{theme}" ', 1)
        if f'data-design="{theme}"' not in page:
            page = page.replace("<html>", f'<html data-design="{theme}">', 1)
        target.write_text(page.replace("</head>", '<link rel="stylesheet" href="/theme.css"></head>', 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("theme", choices=("atlas", "registry"))
    parser.add_argument("--api-port", type=int, default=62776)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    port = args.port or {"atlas": 62777, "registry": 62778}[args.theme]
    with TemporaryDirectory(prefix="goulash-theme-") as temp:
        prepare(Path(temp), args.theme)
        with origin_server(Path(temp), args.api_port, port) as server:
            print(f"http://localhost:{port}/", flush=True)
            server.serve_forever()
