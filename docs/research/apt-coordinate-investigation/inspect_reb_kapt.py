import csv
import json
from pathlib import Path
from itertools import islice

root = Path.home() / "Downloads"

paths = sorted({
    *root.glob("20261127*"),
    *root.glob("*20260831*")
})


def show(value):
    print(json.dumps(value, ensure_ascii=True, default=str))


for path in paths:
    if not path.is_file():
        continue

    print("\n=== FILE ===")
    show(path.name)

    if path.suffix.lower() == ".csv":
        for encoding in ("utf-8-sig", "cp949"):
            try:
                with path.open(encoding=encoding, newline="") as f:
                    reader = csv.reader(f)
                    samples = list(islice(reader, 4))
                    total = len(samples) + sum(1 for _ in reader)

                print("Encoding:", encoding)
                print("Rows including header:", total)

                for row in samples:
                    show(row)
                break
            except UnicodeDecodeError:
                continue
        else:
            print("Unsupported encoding")

    elif path.suffix.lower() == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError:
            print("openpyxl is not installed")
            continue

        wb = load_workbook(
            path, read_only=True, data_only=True
        )

        try:
            for ws in wb.worksheets:
                show(ws.title)
                print("Sheet rows:", ws.max_row)

                for row in ws.iter_rows(
                    max_row=5, values_only=True
                ):
                    show(row)
        finally:
            wb.close()

    else:
        print("Unsupported extension")
