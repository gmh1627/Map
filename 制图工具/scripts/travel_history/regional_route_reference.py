"""Use the reviewed Northeast regional map as the national route authority."""

from __future__ import annotations

import json
import re
from pathlib import Path

from qgis.core import QgsFeature, QgsVectorLayer

ROOT = Path(__file__).resolve().parents[3]
NORTHEAST_DIRECTORY = ROOT / "地图输出/区域线路图/东北漫游"
NORTHEAST_GEOMETRY = NORTHEAST_DIRECTORY / "东北漫游_数据.gpkg"
NORTHEAST_REPORT = NORTHEAST_DIRECTORY / "东北漫游_线路构建报告.json"


def trip_key(date, origin, destination):
    # The regional source uses zero-padded dates and some older train numbers.
    # Match the actual travel day and endpoints; retain the article's timetable.
    parts = re.findall(r"\d+", str(date))
    if len(parts) != 3:
        return None
    return (tuple(map(int, parts)), str(origin), str(destination))


def northeast_routes():
    layer = QgsVectorLayer(f"{NORTHEAST_GEOMETRY}|layername=trip_route", "Northeast reference", "ogr")
    if not layer.isValid() or layer.featureCount() != 8:
        raise RuntimeError("Northeast regional reference must contain eight reviewed railway routes")
    reports = {int(item["seq"]): item for item in json.loads(NORTHEAST_REPORT.read_text(encoding="utf-8"))["routes"]}
    references = {}
    for feature in layer.getFeatures():
        report = reports[int(feature["seq"])]
        identity = trip_key(feature["date"], feature["origin"], feature["destination"])
        if identity != trip_key(report["date"], report["origin"], report["destination"]) or identity in references:
            raise RuntimeError("Northeast reference geometry and construction report disagree")
        if feature.geometry().isEmpty():
            raise RuntimeError("Empty Northeast reference route")
        references[identity] = (QgsFeature(feature), report)
    return references


def referenced_route(record, feature, source):
    """Copy physical geometry while keeping the article's statistical fields."""
    length = float(feature["route_km"])
    ratio = length / record["distance_km"] if record["distance_km"] else None
    status = "unchecked" if ratio is None else "ok" if 0.72 <= ratio <= 1.18 else "review"
    output = QgsFeature()
    output.setGeometry(feature.geometry())
    output.setAttributes([
        record["seq"], record["date"], record["origin"], record["destination"],
        record["train"], record["service_class"], record["distance_km"], length,
        round(ratio, 3) if ratio is not None else None, int(feature["edge_count"]), status,
    ])
    report = {
        **source, **record,
        "route_km": length,
        "ratio": round(ratio, 3) if ratio is not None else None,
        "status": status,
        "control_points": record.get("control_points", source.get("control_points", [])),
        "geometry_source": str(NORTHEAST_GEOMETRY.relative_to(ROOT)).replace("\\", "/"),
        "geometry_source_layer": "trip_route",
        "geometry_source_seq": int(feature["seq"]),
        "geometry_source_train": str(feature["train"]),
    }
    return output, report
