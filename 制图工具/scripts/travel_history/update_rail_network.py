"""Refresh the local railway layers from checksum-verified Geofabrik extracts.

Run with QGIS Python after installing osmium. Existing non-railway layers and
the previous GeoPackage are retained. Re-export the web after this command;
historical journey geometries are not recalculated by a network refresh.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import osmium
from osgeo import ogr, osr

ROOT = Path(__file__).resolve().parents[3]
# libosmium on Windows requires an ASCII path for its native file reader.
CACHE = ROOT / ".rail-network-cache"
SOURCE = ROOT / "制图工具/数据源/GeoPackage/travel_map_home2_min_gan.gpkg"
PROVENANCE = Path(__file__).with_name("rail_network_source.json")
EXTRACTS = {
    "china": "https://download.geofabrik.de/asia/china-latest.osm.pbf",
    "taiwan": "https://download.geofabrik.de/asia/taiwan-latest.osm.pbf",
}


def download(name: str, url: str) -> tuple[Path, dict]:
    expected = urllib.request.urlopen(url + ".md5", timeout=60).read().decode().split()[0]
    path = CACHE / f"{name}-{expected}.osm.pbf"
    legacy = CACHE / f"{name}-latest.osm.pbf"
    if legacy.exists() and not path.exists():
        with legacy.open("rb") as source:
            matches = hashlib.file_digest(source, "md5").hexdigest() == expected
        if matches:
            legacy.replace(path)
    partial = path.with_suffix(".partial")
    if not path.exists():
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as response:
            total = int(response.headers["Content-Length"])
        offset = partial.stat().st_size if partial.exists() else 0
        chunks = [(start, min(start + 16 * 1048576, total) - 1) for start in range(offset, total, 16 * 1048576)]
        def fetch(bounds):
            start, end = bounds
            part = CACHE / f"{name}-{start}-{end}.part"
            for attempt in range(3):
                have = part.stat().st_size if part.exists() else 0
                if have == end - start + 1:
                    return part
                try:
                    request = urllib.request.Request(url, headers={"Range": f"bytes={start + have}-{end}"})
                    with urllib.request.urlopen(request, timeout=60) as response:
                        if response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {start + have}-{end}/"):
                            raise RuntimeError("Server did not honor download range")
                        with part.open("ab") as target:
                            while chunk := response.read(256 * 1024):
                                target.write(chunk)
                    if part.stat().st_size == end - start + 1:
                        print(f"{name}: downloaded range {start / 1048576:.0f}–{(end + 1) / 1048576:.0f} MiB", flush=True)
                        return part
                except (OSError, TimeoutError):
                    if attempt == 2:
                        raise
            raise RuntimeError(f"Incomplete range: {bounds}")
        with ThreadPoolExecutor(max_workers=4) as pool:
            parts = list(pool.map(fetch, chunks))
        with partial.open("ab") as target:
            for part in parts:
                with part.open("rb") as source:
                    shutil.copyfileobj(source, target)
        if partial.stat().st_size != total:
            raise RuntimeError(f"Incomplete download: {name}")
        partial.replace(path)
        for part in parts:
            part.unlink()
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "md5").hexdigest()
    if digest != expected:
        raise RuntimeError(f"Checksum mismatch: {path}; preserve the file and fetch a dated matching extract")
    reader = osmium.io.Reader(str(path))
    header = reader.header()
    stamp = header.get("osmosis_replication_timestamp")
    reader.close()
    print(f"Verified {name}: {stamp}, MD5 {digest}", flush=True)
    return path, {"url": url, "md5": digest, "bytes": path.stat().st_size, "osm_timestamp": stamp}


class Railways(osmium.SimpleHandler):
    def __init__(self, dataset):
        super().__init__()
        self.dataset = dataset
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)
        self.lines = dataset.CreateLayer("china_railwayosm__lines", srs, ogr.wkbLineString)
        self.points = dataset.CreateLayer("china_railwayosm__points", srs, ogr.wkbPoint)
        self.line_fields = ["osm_id", "name", "highway", "waterway", "aerialway", "barrier", "man_made", "railway", "other_tags"]
        self.point_fields = ["osm_id", "name", "barrier", "highway", "ref", "address", "is_in", "place", "man_made", "other_tags"]
        for layer, fields in [(self.lines, self.line_fields), (self.points, self.point_fields)]:
            for name in fields:
                layer.CreateField(ogr.FieldDefn(name, ogr.OFTString))
        self.line_count = self.point_count = 0
        self.seen_ways = set()
        self.seen_nodes = set()
        dataset.StartTransaction()

    def add(self, obj, layer, fields, geometry):
        tags = dict(obj.tags)
        feature = ogr.Feature(layer.GetLayerDefn())
        for field in fields:
            if field == "osm_id":
                feature.SetField(field, str(obj.id))
            elif field == "other_tags":
                # Match GDAL's OSM hstore representation used by downstream scripts.
                remaining = {k: v for k, v in tags.items() if k not in fields or k == "railway" and layer == self.points}
                feature.SetField(field, ",".join(f"{json.dumps(k, ensure_ascii=False)}=>{json.dumps(v, ensure_ascii=False)}" for k, v in remaining.items()))
            elif field in tags:
                feature.SetField(field, tags[field])
        feature.SetGeometry(geometry)
        if layer.CreateFeature(feature) != ogr.OGRERR_NONE:
            raise RuntimeError(f"Unable to write OSM object {obj.id}")
        if (self.line_count + self.point_count) % 10000 == 0:
            self.dataset.CommitTransaction()
            self.dataset.StartTransaction()

    def node(self, node):
        if not node.tags.get("railway") or node.id in self.seen_nodes:
            return
        self.seen_nodes.add(node.id)
        geometry = ogr.Geometry(ogr.wkbPoint)
        geometry.AddPoint_2D(node.location.lon, node.location.lat)
        self.point_count += 1
        self.add(node, self.points, self.point_fields, geometry)

    def way(self, way):
        if not way.tags.get("railway") or way.id in self.seen_ways:
            return
        self.seen_ways.add(way.id)
        if len(way.nodes) < 2:
            return
        geometry = ogr.Geometry(ogr.wkbLineString)
        for node in way.nodes:
            if not node.location.valid():
                raise RuntimeError(f"Missing node location on railway {way.id}")
            geometry.AddPoint_2D(node.lon, node.lat)
        self.line_count += 1
        self.add(way, self.lines, self.line_fields, geometry)


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    downloads = [download(name, url) for name, url in EXTRACTS.items()]
    with SOURCE.open("rb") as source:
        previous_hash = hashlib.file_digest(source, "sha256").hexdigest()
    backup = CACHE / f"previous_{previous_hash[:12]}.gpkg"
    if not backup.exists():
        shutil.copy2(SOURCE, backup)
    candidate = CACHE / "updated_railway_source.gpkg"
    shutil.copy2(SOURCE, candidate)
    ogr.UseExceptions()
    dataset = ogr.Open(str(candidate), 1)
    for name in ["china_railwayosm__lines", "china_railwayosm__points", "china_railwayosm__multilinestrings"]:
        if dataset.GetLayerByName(name) is not None:
            dataset.DeleteLayer(name)
    handler = Railways(dataset)
    for path, _ in downloads:
        print(f"Extracting railway ways and nodes from {path.name}", flush=True)
        # Keep the location index limited to railway nodes, rather than all
        # nodes in the 1.6 GB nationwide extract.
        filtered = CACHE / f"{path.stem}-railway.osm.pbf"
        with osmium.BackReferenceWriter(str(filtered), ref_src=str(path), overwrite=True) as writer:
            for obj in osmium.FileProcessor(str(path), entities=osmium.osm.NODE | osmium.osm.WAY).with_filter(osmium.filter.KeyFilter("railway")):
                writer.add(obj)
        handler.apply_file(str(filtered), locations=True, idx="flex_mem")
        print(f"Extracted {handler.line_count} ways, {handler.point_count} nodes", flush=True)
    dataset.CommitTransaction()
    lines, points = handler.line_count, handler.point_count
    del handler, dataset
    if lines < 300000 or points < 10000:
        raise RuntimeError(f"Unexpectedly small national railway extract: {lines}/{points}")
    with sqlite3.connect(candidate) as conn:
        if conn.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Invalid candidate GeoPackage")
        conn.execute("VACUUM")
    provenance = {
        "provider": "Geofabrik / OpenStreetMap contributors",
        "license": "ODbL 1.0",
        "extracts": [metadata for _, metadata in downloads],
        "railway_ways": lines,
        "railway_nodes": points,
        "previous_source_sha256": previous_hash,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "historical_routes": "Existing recorded journey geometry retained; national background and station layers refreshed.",
    }
    staged = SOURCE.with_suffix(".refresh.gpkg")
    shutil.copy2(candidate, staged)
    staged.replace(SOURCE)
    PROVENANCE.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(provenance, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
