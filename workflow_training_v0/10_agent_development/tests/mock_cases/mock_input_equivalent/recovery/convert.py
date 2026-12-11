# Deterministic transform: raw quadrant table -> figure-ready matrix table.
# Reads raw_data/quadrant.tsv (columns X, Y, cell_type), selects the
# scientific-semantic key fields required by the figure consumer, and writes
# the processed matrix. Deterministic: no randomness, fixed order.
import csv
import os

SRC = os.path.join(os.path.dirname(__file__), "..", "raw_data", "quadrant.tsv")
DST = os.path.join(os.path.dirname(__file__), "..", "..", "reconstruction", "processed_input", "matrix.tsv")
KEY_FIELDS = ["X", "Y", "cell_type"]


def convert():
    os.makedirs(os.path.dirname(DST), exist_ok=True)
    with open(SRC, "r", encoding="utf-8", newline="") as fin, \
            open(DST, "w", encoding="utf-8", newline="") as fout:
        reader = csv.DictReader(fin, delimiter="\t")
        writer = csv.DictWriter(fout, fieldnames=KEY_FIELDS, delimiter="\t",
                                extrasaction="ignore")
        writer.writeheader()
        for row in reader:
            writer.writerow(row)
    return DST


if __name__ == "__main__":
    print(convert())
