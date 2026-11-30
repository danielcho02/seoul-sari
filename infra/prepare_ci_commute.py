"""Generate synthetic commute files for CI packaging checks only."""

import json
import os
from pathlib import Path

from sari.commute.build import file_sha256, load_dong_walk, write_dong_walk
from sari.commute.graph import load_graph
from tests import s4_fixtures as fx


def main() -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Synthetic commute generation is allowed only in GitHub Actions")

    root = Path(__file__).resolve().parent.parent
    derived = root / "backend" / "data" / "derived"

    graph_path = derived / "commute_graph_v1.json"
    walk_path = derived / "dong_station_walk_v1.json"

    for path in (graph_path, walk_path):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Refusing to overwrite commute data: {path}")

    derived.mkdir(parents=True, exist_ok=True)

    graph_data = {
        "version": 1,
        "lines": [
            {"id": k, "name": k, "headway_min": v}
            for k, v in fx.HEADWAYS.items()
        ],
        "stations": [
            {"id": i, "name": n, "lat": la, "lng": lo, "lines": ls}
            for i, n, la, lo, ls in fx.STATIONS
        ],
        "edges": [
            {"from": a, "to": b, "line": ln, "minutes": m, "km": km}
            for a, b, ln, m, km in fx.EDGES
        ],
    }

    with graph_path.open("x", encoding="utf-8") as file:
        json.dump(graph_data, file, ensure_ascii=False)

    graph = load_graph(graph_path)
    graph_sha256 = file_sha256(graph_path)

    points = {d.adm_cd10: (d.lat, d.lng) for d in fx.DONGS}

    write_dong_walk(walk_path, points, graph, graph_sha256)

    walks = load_dong_walk(
        walk_path,
        graph_sha256=graph_sha256,
        rep_points=points,
    )

    print("Synthetic commute data generated for CI packaging only")
    print(f"Stations: {len(graph.stations)}")
    print(f"Dongs: {len(walks)}")
    print(f"Graph SHA-256: {graph_sha256}")


if __name__ == "__main__":
    main()