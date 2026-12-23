"""Evaluate explicitly consented labeled pairs without writing images or vectors to reports."""

import argparse
import csv
import json
import os
from pathlib import Path

import numpy as np

from app.config import get_settings
from app.services.faces import FaceEngine, unit
from app.services.images import decode_image


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate consented face pairs; never infer a universal threshold."
    )
    parser.add_argument(
        "pairs", type=Path, help='JSON array: [{"left":"path","right":"path","same":true}]'
    )
    parser.add_argument("--consented", action="store_true", required=True)
    parser.add_argument("--report", type=Path, default=Path("calibration.csv"))
    parser.add_argument("--thresholds", type=float, nargs="+", required=True)
    args = parser.parse_args()
    engine = FaceEngine(get_settings().model_manifest)
    rows = []
    for index, pair in enumerate(json.loads(args.pairs.read_text())):
        vectors = []
        for key in ("left", "right"):
            data = Path(pair[key]).read_bytes()
            vectors.append(
                engine.detect(decode_image(data, reference=True), reference=True)[0].embedding
            )
        rows.append(
            {
                "pair": index,
                "same": bool(pair["same"]),
                "cosine": float(np.dot(unit(vectors[0]), unit(vectors[1]))),
            }
        )
    with args.report.open("w") as output:
        os.chmod(args.report, 0o600)
        writer = csv.DictWriter(output, fieldnames=["pair", "same", "cosine"])
        writer.writeheader()
        writer.writerows(rows)
    for threshold in args.thresholds:
        false_match = sum(not row["same"] and row["cosine"] >= threshold for row in rows)
        missed = sum(row["same"] and row["cosine"] < threshold for row in rows)
        print(
            json.dumps(
                {
                    "threshold": threshold,
                    "pairs": len(rows),
                    "false_matches": false_match,
                    "missed_matches": missed,
                }
            )
        )


if __name__ == "__main__":
    main()
