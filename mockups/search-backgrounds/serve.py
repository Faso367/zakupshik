"""Show the search backgrounds on the locally built Nuxt catalog."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "e2e"))
from origin import origin_server


if __name__ == "__main__":
    public = PROJECT / "frontend/.output/public"
    if not (public / "200.html").is_file():
        raise SystemExit("Сначала соберите Nuxt по frontend/README.md")
    with TemporaryDirectory(prefix="goulash-backgrounds-") as temp:
        root = Path(temp)
        for item in public.iterdir():
            (root / item.name).symlink_to(item, target_is_directory=item.is_dir())
        (root / "backgrounds").symlink_to(HERE, target_is_directory=True)
        with origin_server(root, 62776, 62779) as server:
            print("http://localhost:62779/backgrounds/preview.html", flush=True)
            server.serve_forever()
