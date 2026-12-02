from pathlib import Path
import json

root = Path.home() / "Downloads"

for name in ("build_seoul", "jibun_seoul"):
    paths = [
        p for p in root.rglob(name + "*")
        if p.is_file() and p.stem == name
    ]

    if len(paths) != 1:
        print(name, "Found files:", len(paths))
        for path in paths:
            print(path)
        continue

    path = paths[0]

    print("\n=== FILE ===")
    print("Path:", path)
    print("Bytes:", path.stat().st_size)

    with path.open("rb") as f:
        samples = [f.readline() for _ in range(3)]

    for encoding in ("utf-8-sig", "cp949"):
        try:
            lines = [raw.decode(encoding) for raw in samples]
            break
        except UnicodeDecodeError:
            continue
    else:
        print("Unsupported encoding")
        continue

    print("Encoding:", encoding)

    for i, line in enumerate(lines, 1):
        fields = line.rstrip("\r\n").split("|")

        print("\nRow:", i)
        print("Columns:", len(fields))

        for j, value in enumerate(fields):
            print(j, json.dumps(value, ensure_ascii=False))
