"""Parse visited places and railway records from the travel-history post."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path


DEFAULT_POST = Path(__file__).resolve().parents[4] / "source/_posts/行旅杂记.md"
DEFAULT_OUTPUT = Path(__file__).with_name("parsed_source.json")
DEFAULT_RAIL_RECORDS = Path(__file__).with_name("railway_records.csv")

PROVINCE_NAME_MAP = {
    "广东": "广东省",
    "贵州": "贵州省",
    "安徽": "安徽省",
    "湖北": "湖北省",
    "湖南": "湖南省",
    "江苏": "江苏省",
    "陕西": "陕西省",
    "山西": "山西省",
    "江西": "江西省",
    "浙江": "浙江省",
    "河南": "河南省",
    "山东": "山东省",
    "福建": "福建省",
    "河北": "河北省",
    "辽宁": "辽宁省",
    "吉林": "吉林省",
    "甘肃": "甘肃省",
    "北京": "北京市",
    "上海": "上海市",
    "天津": "天津市",
    "广西": "广西壮族自治区",
    "内蒙古": "内蒙古自治区",
    "黑龙江": "黑龙江省",
}

# Map service classes follow the article's statistical convention: D/C/S
# services are counted with high-speed/EMU records even when they use a
# conventional physical line.
CONVENTIONAL_TRAIN_EXCEPTIONS: set[str] = set()
ROUTE_CONTROL_POINTS = {
    ("通辽", "乌兰浩特", "K957"): ["洮南", "白城"],
    ("白城", "海拉尔", "K4259"): ["齐齐哈尔", "免渡河", "牙克石"],
    ("海拉尔", "满归", "4184"): ["牙克石"],
    ("湛江", "北京西", "K158"): [
        "遂溪", "廉江", "陆川", "玉林", "贵港", "柳州", "桂林北",
        "全州南", "永州", "衡阳", "长沙", "武昌", "花园", "广水",
        "信阳", "驻马店", "西平", "漯河", "许昌", "郑州", "新乡",
        "鹤壁", "安阳", "邯郸", "邢台", "石家庄", "定州", "保定",
        "高碑店",
    ],
    ("合肥", "德州", "K1036"): ["蚌埠", "宿州", "徐州"],
    ("合肥", "北京丰台", "K1036"): ["蚌埠", "宿州", "徐州", "德州", "沧州", "天津西", "广阳"],
    ("北京西", "菏泽", "K105"): ["衡水"],
    ("菏泽东", "合肥西", "G3935"): ["曹县西", "商丘", "阜阳西"],
    ("东营", "北京丰台", "K1786"): ["利津南", "阳信", "商河北", "德州", "沧州", "杨柳青", "天津西", "广阳"],
    ("湛江西", "广州南", ""): ["江门"],
    ("广州南", "湛江西", ""): ["江门"],
    ("广州南", "湛江西", "C6945"): ["江门"],
    ("广州南", "湛江西", "C6961"): ["江门"],
    ("湛江西", "广州南", "C6914"): ["江门"],
    ("广州南", "湛江西", "C7731"): ["江门"],
    ("合肥", "郑州", "T326"): ["商丘", "开封"],
    ("郑州东", "合肥", "G1885"): ["兰考南", "亳州南"],
    ("合肥南", "芜湖", "G7725"): ["无为", "铜陵"],
    ("合肥南", "安庆", "G7071"): ["舒城东", "庐江西", "桐城南"],
    ("铜陵", "合肥南", "G7424"): ["铜陵北", "无为"],
    ("广州南", "湛江西", "C6967"): ["江门"],
    ("东莞", "深圳", "C7131"): ["常平", "樟木头", "平湖"],
    ("合肥南", "上海南", "C3020"): ["南京南", "句容西", "溧阳", "长兴", "湖州东", "苏州南"],
    ("赣州西", "广州东", "G1305"): ["龙南东", "龙川西", "河源东", "惠州北", "广州新塘"],
    ("广州南", "湛江西", "C6951"): ["江门"],
    ("北京丰台", "合肥", "Z225"): ["衡水", "阜阳", "六安"],
    ("合肥", "北京丰台", "Z227"): ["六安", "阜阳", "衡水"],
    ("白洋淀", "北京丰台", "C128"): ["白沟", "霸州西", "固安"],
    ("合肥", "新乡", "K2276"): ["商丘", "开封", "郑州"],
    ("永州", "柳州", "D3969"): ["桂林北"],
    ("北京丰台", "太原", "K609"): ["辛集"],
    ("大同南", "北京北", "G2514"): ["张家口"],
    ("北京丰台", "张家口", "Z183"): ["沙城"],
    ("北京西", "广州", "D901"): ["涿州东", "石家庄", "郑州东", "广州北"],
    ("广州", "湛江北", "G5689"): ["佛山", "茂名南"],
}


def route_control_points(origin: str, destination: str, train: str) -> list[str]:
    """Keep itinerary controls attached to trips when table rows are inserted."""
    return ROUTE_CONTROL_POINTS.get((origin, destination, "" if train == "不详" else train), [])


def split_markdown_row(line: str) -> list[str]:
    value = line.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    return [cell.strip() for cell in value.split("|")]


def parse_places(lines: list[str]) -> list[dict]:
    start = next(
        i for i, line in enumerate(lines) if re.search(r"至此，共计去过\d+个省级行政区", line)
    )
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("<figure"))
    places = []
    category = "province"
    for line in lines[start + 1 : end]:
        stripped = line.strip()
        if stripped == "- 直辖市":
            category = "municipality"
            continue
        if stripped == "- 自治区":
            category = "autonomous_region"
            continue
        if not stripped.startswith("- ") or stripped in {"- 省"}:
            continue
        body = stripped[2:].strip()
        if "：" in body:
            province_part, city_part = body.split("：", 1)
            province = re.sub(r"（.*?）", "", province_part).strip()
            cities = [value.strip() for value in city_part.split("、") if value.strip()]
            places.append(
                {
                    "category": category,
                    "province": province,
                    "province_full": PROVINCE_NAME_MAP[province],
                    "cities": cities,
                }
            )
        else:
            names = [value.strip() for value in body.split("、") if value.strip()]
            for name in names:
                places.append(
                    {
                        "category": category,
                        "province": name,
                        "province_full": PROVINCE_NAME_MAP[name],
                        "cities": [name],
                    }
                )
    return places


def classify_service(train: str, origin: str, destination: str) -> str:
    normalized = re.sub(r"\s+", "", train).upper()
    if normalized in CONVENTIONAL_TRAIN_EXCEPTIONS:
        return "conventional"
    if normalized.startswith(("G", "C", "D", "S")):
        return "highspeed"
    if normalized in {"", "不详"}:
        # Zhanjiang West services after the 2018 opening of the Jiangmao-
        # Shenzhen-Zhanjiang corridor used the passenger railway.
        if "湛江西" in {origin, destination} and (
            origin in {"小榄", "佛山西", "广州南", "湛江西"}
            or destination in {"小榄", "佛山西", "广州南", "湛江西"}
        ):
            return "highspeed"
        if {origin, destination} == {"小榄", "中山北"}:
            return "highspeed"
        return "unknown"
    return "conventional"


def parse_rail_records(lines: list[str]) -> list[dict]:
    start = next(i for i, line in enumerate(lines) if line.strip() == "{% hideToggle 展开铁路记录表 %}")
    header = next(i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("|"))
    columns = split_markdown_row(lines[header])
    date_column = "日期" if "日期" in columns else "时间"
    required = {date_column, "出发地", "目的地", "车次", "里程（km）"}
    if not required.issubset(columns):
        raise ValueError(f"Missing railway columns: {required - set(columns)}")
    end = next(i for i in range(header + 1, len(lines)) if lines[i].strip() == "{% endhideToggle %}")
    records = []
    current_date = ""
    for line in lines[header + 2 : end]:
        if not line.strip().startswith("|"):
            continue
        cells = split_markdown_row(line)
        if len(cells) != len(columns):
            raise ValueError(f"Unexpected railway row: {line}")
        row = dict(zip(columns, cells))
        date, origin, destination, train, distance = [row[key] for key in (date_column, "出发地", "目的地", "车次", "里程（km）")]
        current_date = date or current_date
        train = re.sub(r"\s+", "", train).upper()
        distance_value = int(re.sub(r"[^0-9]", "", distance))
        record = {
                "seq": len(records) + 1,
                "date": current_date,
                "origin": origin,
                "destination": destination,
                "train": train,
                "distance_km": distance_value,
                "service_class": classify_service(train, origin, destination),
                "time": row.get("时间", "") if date_column != "时间" else "",
                "note": row.get("备注", ""),
            }
        controls = route_control_points(origin, destination, train)
        if controls:
            record["control_points"] = controls
        records.append(record)
    return records


def read_rail_records(path: Path = DEFAULT_POST) -> list[dict]:
    """Read reviewed rows as complete records, keeping clocks with their trips."""
    if path.suffix.lower() != ".csv":
        return parse_rail_records(path.read_text(encoding="utf-8-sig").splitlines())
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source, delimiter="|"))
    records = []
    for index, row in enumerate(rows, 1):
        if int(row["seq"]) != index:
            raise ValueError(f"Unexpected railway sequence: {row['seq']}")
        record = {**row, "seq": index, "distance_km": int(row["distance_km"])}
        record["service_class"] = classify_service(row["train"], row["origin"], row["destination"])
        controls = route_control_points(row["origin"], row["destination"], row["train"])
        if controls:
            record["control_points"] = controls
        records.append(record)
    return records


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--post", type=Path, default=DEFAULT_POST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--rail-records", type=Path)
    args = parser.parse_args()

    lines = args.post.read_text(encoding="utf-8").splitlines()
    places = parse_places(lines)
    rail_source = args.rail_records or args.post
    rail_records = read_rail_records(rail_source)
    with DEFAULT_RAIL_RECORDS.open("w", encoding="utf-8", newline="") as cache:
        writer = csv.DictWriter(cache, fieldnames=["seq", "date", "origin", "destination", "train", "distance_km", "time", "note"], delimiter="|", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rail_records)
    city_count = sum(len(item["cities"]) for item in places)
    station_names = sorted(
        {record["origin"] for record in rail_records}
        | {record["destination"] for record in rail_records}
    )
    payload = {
        "source": str(args.post.resolve()),
        "railway_source": str(rail_source.resolve()),
        "province_count": len(places),
        "city_count": city_count,
        "places": places,
        "rail_record_count": len(rail_records),
        "station_count": len(station_names),
        "service_counts": Counter(record["service_class"] for record in rail_records),
        "stations": station_names,
        "rail_records": rail_records,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"provinces={payload['province_count']}; cities={city_count}; "
        f"records={len(rail_records)}; stations={len(station_names)}; "
        f"services={dict(payload['service_counts'])}"
    )
    print(args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
