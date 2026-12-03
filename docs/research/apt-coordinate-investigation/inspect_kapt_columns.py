import json
from pathlib import Path
from openpyxl import load_workbook

path = Path.home() / "Downloads" / "20261127_\ub2e8\uc9c0_\uae30\ubcf8\uc815\ubcf4.xlsx"

wb = load_workbook(path, read_only=True, data_only=True)

try:
    ws = wb.worksheets[0]
    ws.reset_dimensions()

    for i, row in enumerate(
        ws.iter_rows(min_row=2, max_row=4, values_only=True),
        start=2
    ):
        print("Row:", i)
        for j, value in enumerate(row):
            print(j, json.dumps(value, ensure_ascii=True, default=str))
finally:
    wb.close()
