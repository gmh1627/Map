"""Validate generated travel-history QGIS artifacts."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from railway_stats import railway_statistics, railway_subtitle
from regional_route_reference import northeast_routes, trip_key

from qgis.PyQt.QtGui import QImage
from qgis.core import (
    QgsApplication,
    QgsGeometry,
    QgsLayoutItemLabel,
    QgsLayoutItemMap,
    QgsLayoutItemScaleBar,
    QgsProject,
    QgsPointXY,
)


SCRIPT_DIR = Path(__file__).resolve().parent
RAILWAY_ROOT = SCRIPT_DIR.parents[2]
DEFAULT_OUTPUT_DIR = RAILWAY_ROOT / "地图输出" / "全国专题图" / "全国足迹"
PARSED_SOURCE = SCRIPT_DIR / "parsed_source.json"
EXPECTED_COUNTS = {
    "全国省级行政区": 35,
    "全国地级行政区": 477,
    "重点城市标注": 7,
    "铁路图省级行政区": 35,
    "统一省界": 1,
    "统一市界": 1,
}
EXPECTED_NEW_ROUTES = {
    ("K957", "通辽", "乌兰浩特"): ["洮南", "白城"],
    ("K4259", "白城", "海拉尔"): ["齐齐哈尔", "免渡河", "牙克石"],
    ("4184", "海拉尔", "满归"): ["牙克石"],
    ("", "小榄", "中山北"): [],
    ("G7725", "合肥南", "芜湖"): ["无为", "铜陵"],
    ("D901", "北京西", "广州"): ["涿州东", "石家庄", "郑州东", "广州北"],
    ("G5689", "广州", "湛江北"): ["佛山", "茂名南"],
    ("K158", "湛江", "北京西"): [
            "遂溪", "廉江", "陆川", "玉林", "贵港", "柳州", "桂林北",
            "全州南", "永州", "衡阳", "长沙", "武昌", "花园", "广水",
            "信阳", "驻马店", "西平", "漯河", "许昌", "郑州", "新乡",
            "鹤壁", "安阳", "邯郸", "邢台", "石家庄", "定州", "保定",
            "高碑店",
    ],
    ("K1036", "合肥", "德州"): ["蚌埠", "宿州", "徐州"],
    ("G816", "德州东", "北京南"): [],
    ("D1091", "清河", "八达岭长城"): [],
    ("D1036", "八达岭长城", "清河"): [],
    ("K105", "北京西", "菏泽"): ["衡水"],
    ("G3935", "菏泽东", "合肥西"): ["曹县西", "商丘", "阜阳西"],
    ("K1036", "合肥", "北京丰台"): ["蚌埠", "宿州", "徐州", "德州", "沧州", "天津西", "广阳"],
    ("G8851", "北京西", "大兴机场"): [],
    ("K1786", "东营", "北京丰台"): ["利津南", "阳信", "商河北", "德州", "沧州", "杨柳青", "天津西", "广阳"],
    ("N1687", "北京", "蓟州"): [],
    ("V603", "北京西", "忻州"): [],
    ("D2778", "忻州西", "应县西"): [],
    ("D1130", "应县西", "北京北"): [],
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output_dir = args.output_dir.resolve()
    project_path = output_dir / "全国足迹.qgz"
    report_path = output_dir / "线路构建报告.json"
    image_paths = [
        output_dir / "去过的省市.png",
        output_dir / "铁路路线.png",
    ]
    parsed = json.loads(PARSED_SOURCE.read_text(encoding="utf-8"))
    expected_counts = {
        **EXPECTED_COUNTS,
        "去过的城市": parsed["city_count"],
        "去过的城市标注": parsed["city_count"],
        "去过的省级行政区": parsed["province_count"],
        "铁路行程轨迹": len(parsed["rail_records"]),
        "记录车站": len(parsed["stations"]),
    }

    app = QgsApplication([], False)
    app.initQgis()
    try:
        project = QgsProject.instance()
        if not project.read(str(project_path)):
            raise RuntimeError(f"Unable to read {project_path}")

        errors = []
        invalid_layers = [
            layer.name() for layer in project.mapLayers().values() if not layer.isValid()
        ]
        if invalid_layers:
            errors.append(f"Invalid layers: {', '.join(invalid_layers)}")

        counts = {}
        for name, expected in expected_counts.items():
            layers = project.mapLayersByName(name)
            if not layers:
                errors.append(f"Missing layer: {name}")
                continue
            counts[name] = layers[0].featureCount()
            if counts[name] != expected:
                errors.append(f"{name}: expected {expected}, got {counts[name]}")

        parsed = json.loads(PARSED_SOURCE.read_text(encoding="utf-8"))
        expected_records = {
            int(record["seq"]): record for record in parsed["rail_records"]
        }
        expected_network_overrides = {
            int(record["seq"]): ("highspeed", "conventional")
            for record in expected_records.values()
            if record["train"] == "D37"
        }
        web_path = RAILWAY_ROOT / "web/data/visited_routes.geojson"
        if not web_path.exists():
            errors.append("Missing railway web records")
        else:
            features = json.loads(web_path.read_text(encoding="utf-8"))["features"]
            web_records = {int(feature["properties"]["seq"]): feature["properties"] for feature in features}
            if len(features) != len(expected_records) or web_records.keys() != expected_records.keys():
                errors.append("Railway web record identities differ from the article")
            for seq, record in expected_records.items():
                expected = {
                    **{field: record.get(field, "") for field in ("date", "origin", "destination", "train", "time", "note")},
                    "table_km": record["distance_km"],
                    "service": record["service_class"],
                }
                web_record = web_records.get(seq, {})
                if any(web_record.get(field) != value for field, value in expected.items()):
                    errors.append(f"Route {seq}: web date, timetable or notes differ from the article")
        route_layers = project.mapLayersByName("铁路行程轨迹")
        service_summary = {}
        if route_layers:
            route_features = {
                int(feature["seq"]): feature
                for feature in route_layers[0].getFeatures()
            }
            station_layers = project.mapLayersByName("记录车站")
            national_by_trip = {
                trip_key(feature["date"], feature["origin"], feature["destination"]): feature
                for feature in route_features.values()
            }
            web_by_trip = {
                trip_key(item["properties"]["date"], item["properties"]["origin"], item["properties"]["destination"]): item
                for item in features
            } if web_path.exists() else {}
            for identity, (reference, _) in northeast_routes().items():
                national = national_by_trip.get(identity)
                if national is None or national.geometry().asWkb() != reference.geometry().asWkb():
                    errors.append(f"Northeast route {identity}: national map differs from regional reference")
                web = web_by_trip.get(identity)
                if web is None or web["geometry"] != json.loads(reference.geometry().asJson(6)):
                    errors.append(f"Northeast route {identity}: web differs from regional reference")
            station_points = {
                str(feature["name"]): feature.geometry().asPoint()
                for feature in station_layers[0].getFeatures()
            } if station_layers else {}
            endpoint_errors = []
            for seq, feature in route_features.items():
                geometry = feature.geometry()
                record = expected_records.get(seq)
                if geometry.isNull() or geometry.isEmpty() or not record:
                    continue
                origin = station_points.get(record["origin"])
                destination = station_points.get(record["destination"])
                if origin is not None and destination is not None:
                    origin_geometry = QgsGeometry.fromPointXY(origin)
                    destination_geometry = QgsGeometry.fromPointXY(destination)
                    if (
                        geometry.distance(origin_geometry) > 0.005
                        or geometry.distance(destination_geometry) > 0.005
                    ):
                        endpoint_errors.append(seq)
            if endpoint_errors:
                errors.append(f"Routes do not end at recorded stations: {endpoint_errors}")
            actual_services = {
                seq: str(feature["service"])
                for seq, feature in route_features.items()
            }
            service_mismatches = [
                {
                    "seq": seq,
                    "train": record["train"],
                    "expected": record["service_class"],
                    "actual": actual_services.get(seq),
                }
                for seq, record in expected_records.items()
                if actual_services.get(seq) != record["service_class"]
            ]
            if service_mismatches:
                errors.append(
                    "Route service classes differ from parsed records: "
                    + ", ".join(
                        f"{item['seq']} {item['train']}"
                        for item in service_mismatches
                    )
                )
            counts_by_service = Counter(actual_services.values())
            km_by_service = Counter()
            for seq, service in actual_services.items():
                if seq in expected_records:
                    km_by_service[service] += int(
                        expected_records[seq]["distance_km"]
                    )
            service_summary = {
                service: {
                    "trips": counts_by_service[service],
                    "table_km": km_by_service[service],
                }
                for service in ("conventional", "highspeed")
            }
            expected_summary = {
                service: {
                    "trips": sum(record["service_class"] == service for record in expected_records.values()),
                    "table_km": sum(int(record["distance_km"]) for record in expected_records.values() if record["service_class"] == service),
                }
                for service in ("conventional", "highspeed")
            }
            if service_summary != expected_summary:
                errors.append(
                    f"Unexpected railway service totals: {service_summary}"
                )
            def find_route(train, origin, destination):
                return next((feature for feature in route_features.values() if
                    (str(feature["train"]), str(feature["origin"]), str(feature["destination"]))
                    == (train, origin, destination)), None)

            d901 = find_route("D901", "北京西", "广州")
            if d901 is None:
                errors.append("Missing D901 geometry")
            else:
                d901_geometry = d901.geometry()
                zhengzhou_east_distance = d901_geometry.distance(
                    QgsGeometry.fromPointXY(QgsPointXY(113.7732527, 34.7601939))
                )
                zhengzhou_distance = d901_geometry.distance(
                    QgsGeometry.fromPointXY(QgsPointXY(113.6536663, 34.7475076))
                )
                guangzhou_north_distance = d901_geometry.distance(
                    QgsGeometry.fromPointXY(QgsPointXY(113.1984329, 23.3794468))
                )
                if zhengzhou_east_distance > 0.01:
                    errors.append("D901 does not pass Zhengzhou East")
                if zhengzhou_distance < 0.05:
                    errors.append("D901 incorrectly follows the conventional line at Zhengzhou")
                if guangzhou_north_distance > 0.01:
                    errors.append("D901 does not pass Guangzhou North before entering Guangzhou")
            g3935 = find_route("G3935", "菏泽东", "合肥西")
            if g3935 is None:
                errors.append("Missing G3935 geometry")
            else:
                g3935_geometry = g3935.geometry()
                for name, coordinate in {
                    "Caoxian West": (115.4993284, 34.8537083),
                    "Shangqiu": (115.6518561, 34.4460585),
                    "Fuyang West": (115.7476278, 32.8849409),
                }.items():
                    if g3935_geometry.distance(QgsGeometry.fromPointXY(QgsPointXY(*coordinate))) > 0.005:
                        errors.append(f"G3935 does not pass {name}")
                if g3935_geometry.distance(QgsGeometry.fromPointXY(QgsPointXY(114.8183029, 34.7720247))) < 0.1:
                    errors.append("G3935 incorrectly detours via Lankao South")
            k1036 = find_route("K1036", "合肥", "北京丰台")
            if k1036 is None:
                errors.append("Missing Hefei–Beijing Fengtai K1036 geometry")
            else:
                geometry = k1036.geometry()
                for name, coordinate in {
                    "Dezhou": (116.2826708, 37.4486663),
                    "Cangzhou": (116.8722034, 38.3090868),
                    "Tianjin West": (117.1571195, 39.157355),
                    "Guangyang": (116.6998726, 39.5115603),
                }.items():
                    if geometry.distance(QgsGeometry.fromPointXY(QgsPointXY(*coordinate))) > 0.005:
                        errors.append(f"K1036 does not pass {name}")
                if geometry.distance(QgsGeometry.fromPointXY(QgsPointXY(115.6850570, 37.7434930))) < 0.1:
                    errors.append("K1036 incorrectly detours via Hengshui")
            k1786 = find_route("K1786", "东营", "北京丰台")
            if k1786 is None:
                errors.append("Missing Dongying–Beijing Fengtai K1786 geometry")
            else:
                geometry = k1786.geometry()
                # Locate each control on the line to verify both presence and order.
                progress = []
                for name, coordinate in (
                    ("Lijin South", (118.1690204, 37.4064587)),
                    ("Yangxin", (117.6125701, 37.5686529)),
                    ("Shanghe North", (117.0933612, 37.4363824)),
                    ("Dezhou", (116.2826708, 37.4486663)),
                    ("Cangzhou", (116.8722034, 38.3090868)),
                    ("Yangliuqing", (116.9960349, 39.1414621)),
                    ("Tianjin West", (117.1571195, 39.157355)),
                    ("Guangyang", (116.6998726, 39.5115603)),
                ):
                    point = QgsGeometry.fromPointXY(QgsPointXY(*coordinate))
                    if geometry.distance(point) > 0.005:
                        errors.append(f"K1786 does not pass {name}")
                    progress.append(geometry.lineLocatePoint(point))
                if any(position < 0 for position in progress) or progress != sorted(progress):
                    errors.append("K1786 control stations are not in the recorded order")
            k957 = find_route("K957", "通辽", "乌兰浩特")
            if k957 is None:
                errors.append("Missing Tongliao–Ulanhot K957 geometry")
            else:
                geometry = k957.geometry()
                progress = []
                for name, coordinate in (
                    ("Taonan", (122.8030835, 45.3383817)),
                    ("Baicheng", (122.8591067, 45.6156263)),
                ):
                    point = QgsGeometry.fromPointXY(QgsPointXY(*coordinate))
                    if geometry.distance(point) > 0.005:
                        errors.append(f"K957 does not pass {name}")
                    progress.append(geometry.lineLocatePoint(point))
                if any(position < 0 for position in progress) or progress != sorted(progress):
                    errors.append("K957 does not pass Taonan before Baicheng")
        else:
            service_mismatches = []

        layouts = project.layoutManager().printLayouts()
        layout_names = sorted(layout.name() for layout in layouts)
        if layout_names != ["去过的省市", "铁路路线"]:
            errors.append(f"Unexpected layouts: {layout_names}")

        layout_maps = {}
        layout_map_layers = {}
        layout_geometry = {}
        expected_subtitle = railway_subtitle(railway_statistics(
            route_layers[0].getFeatures(), station_points,
            list(project.mapLayersByName("去过的城市")[0].getFeatures()),
        )) if route_layers else ""
        expected_months = railway_statistics(route_layers[0].getFeatures(), {}, [])["latest_month"] if route_layers else ""
        for layout in layouts:
            label_texts = [
                item.text()
                for item in layout.items()
                if isinstance(item, QgsLayoutItemLabel)
            ]
            if f"数据截至 {expected_months}" not in label_texts:
                errors.append(f"{layout.name()}: data cutoff is out of date")
            if layout.name() == "去过的省市" and f"{parsed['province_count']} 个省级行政区 · {parsed['city_count']} 个城市" not in label_texts:
                errors.append("Visited-city subtitle totals are out of date")
            if layout.name() == "铁路路线":
                label_texts = [
                    item.text()
                    for item in layout.items()
                    if isinstance(item, QgsLayoutItemLabel)
                ]
                if expected_subtitle not in label_texts:
                    errors.append("Railway subtitle totals are out of date")
            map_items = [
                item for item in layout.items() if isinstance(item, QgsLayoutItemMap)
            ]
            layout_maps[layout.name()] = len(map_items)
            if len(map_items) != 2:
                errors.append(
                    f"{layout.name()}: expected main map and South China Sea inset, "
                    f"got {len(map_items)} map items"
                )
            for item in map_items:
                item_name = item.id() or "未命名地图"
                layer_names = [layer.name() for layer in item.layers()]
                layout_map_layers[f"{layout.name()}/{item_name}"] = layer_names
                if layout.name() == "铁路路线" and item_name != "南海诸岛插图":
                    if "去过的城市" in layer_names or "去过的城市标注" in layer_names:
                        errors.append("Railway main map must not include visited-city highlights")

            map_by_id = {item.id(): item for item in map_items}
            main_map = map_by_id.get("主图")
            inset = map_by_id.get("南海诸岛插图")
            scales = [
                item for item in layout.items() if isinstance(item, QgsLayoutItemScaleBar)
            ]
            south_labels = [
                item
                for item in layout.items()
                if isinstance(item, QgsLayoutItemLabel) and item.text() == "南海诸岛"
            ]
            if main_map and inset:
                main_pos = main_map.positionWithUnits()
                main_size = main_map.sizeWithUnits()
                inset_pos = inset.positionWithUnits()
                inset_size = inset.sizeWithUnits()
                main_right = main_pos.x() + main_size.width()
                main_bottom = main_pos.y() + main_size.height()
                inset_right = inset_pos.x() + inset_size.width()
                inset_bottom = inset_pos.y() + inset_size.height()
                layout_geometry[layout.name()] = {
                    "main": [
                        main_pos.x(),
                        main_pos.y(),
                        main_size.width(),
                        main_size.height(),
                    ],
                    "inset": [
                        inset_pos.x(),
                        inset_pos.y(),
                        inset_size.width(),
                        inset_size.height(),
                    ],
                    "scale_y": [scale.positionWithUnits().y() for scale in scales],
                }
                if abs(main_size.width() - 406) > 0.1 or abs(main_size.height() - 248) > 0.1:
                    errors.append(f"{layout.name()}: unexpected main map size")
                if abs(inset_size.width() - 68) > 0.1 or abs(inset_size.height() - 80) > 0.1:
                    errors.append(f"{layout.name()}: unexpected inset size")
                if abs(main_right - inset_right) > 0.1 or abs(main_bottom - inset_bottom) > 0.1:
                    errors.append(f"{layout.name()}: inset is not attached to lower-right corner")
                if not scales or any(
                    scale.positionWithUnits().y() < main_bottom for scale in scales
                ):
                    errors.append(f"{layout.name()}: scale bar is not outside main map")
                if len(south_labels) != 1:
                    errors.append(f"{layout.name()}: expected one South China Sea label")
                else:
                    label = south_labels[0]
                    label_pos = label.positionWithUnits()
                    label_size = label.sizeWithUnits()
                    if not (
                        label_pos.x() >= inset_pos.x()
                        and label_pos.y() >= inset_pos.y()
                        and label_pos.x() + label_size.width() <= inset_right + 0.1
                        and label_pos.y() + label_size.height() <= inset_bottom + 0.1
                    ):
                        errors.append(f"{layout.name()}: South China Sea label is outside inset")
                if layout.name() == "铁路路线":
                    legend_labels = [
                        item
                        for item in layout.items()
                        if isinstance(item, QgsLayoutItemLabel)
                        and item.text() in {"高铁/动车（含城际、市郊）", "普铁"}
                    ]
                    if len(legend_labels) != 2 or any(
                        item.positionWithUnits().y() < main_bottom
                        for item in legend_labels
                    ):
                        errors.append("Railway legend is not outside main map")

        image_info = {}
        for path in image_paths:
            image = QImage(str(path))
            if image.isNull():
                errors.append(f"Unreadable image: {path.name}")
                continue
            image_info[path.name] = [image.width(), image.height(), path.stat().st_size]
            if image.width() < 4000 or image.height() < 2500:
                errors.append(f"Image resolution too low: {path.name}")

        if not report_path.exists():
            errors.append(f"Missing route report: {report_path.name}")
            route_report = {"review_count": None, "max_station_snap_km": None, "routes": []}
        else:
            route_report = json.loads(report_path.read_text(encoding="utf-8"))
            network_overrides = {
                int(route["seq"]): (
                    route["service_class"],
                    route["preferred_network"],
                )
                for route in route_report["routes"]
                if route["service_class"] != route["preferred_network"]
            }
            if network_overrides != expected_network_overrides:
                errors.append(
                    f"Unexpected service/network overrides: {network_overrides}"
                )
            for (train, origin, destination), controls in EXPECTED_NEW_ROUTES.items():
                matching_routes = [route for route in route_report["routes"] if
                    (route["train"], route["origin"], route["destination"]) == (train, origin, destination)]
                if not matching_routes:
                    errors.append(f"Missing route: {train} {origin}–{destination}")
                    continue
                for route in matching_routes:
                    if route.get("control_points", []) != controls:
                        errors.append(f"Route {route['seq']} does not match its expected itinerary")
                    if route["status"] != "ok":
                        errors.append(f"Route {route['seq']} requires review")

        project_crs = project.crs().authid()
        if not project_crs or project_crs.lower() == "unknown":
            project_crs = project.crs().toProj()

        summary = {
            "project": str(project_path),
            "project_crs": project_crs,
            "layers": counts,
            "layouts": layout_names,
            "layout_map_items": layout_maps,
            "layout_map_layers": layout_map_layers,
            "layout_geometry": layout_geometry,
            "images": image_info,
            "service_summary": service_summary,
            "service_mismatches": service_mismatches,
            "network_overrides": network_overrides if report_path.exists() else {},
            "route_review_count": route_report["review_count"],
            "max_station_snap_km": route_report["max_station_snap_km"],
            "review_routes": [
                {
                    "seq": route["seq"],
                    "train": route["train"],
                    "origin": route["origin"],
                    "destination": route["destination"],
                    "table_km": route["distance_km"],
                    "osm_route_km": route["route_km"],
                    "controls": route.get("control_points", []),
                }
                for route in route_report["routes"]
                if route["status"] == "review"
            ],
            "errors": errors,
        }
        (output_dir / "校验报告.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 1 if errors else 0
    finally:
        QgsProject.instance().clear()
        app.exitQgis()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
