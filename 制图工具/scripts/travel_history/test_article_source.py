"""Regression checks for the article as the only editable railway timetable."""
import unittest
from parse_source import parse_rail_records, read_rail_records, DEFAULT_POST


class ArticleTimetableTests(unittest.TestCase):
    def parse(self, rows):
        return parse_rail_records([
            "{% hideToggle 展开铁路记录表 %}",
            "|日期|出发地|目的地|车次|里程（km）|时间|备注|",
            "|:---:|:---:|:---:|:---:|:---:|:---:|:---:|",
            *rows, "{% endhideToggle %}",
        ])

    def test_complete_rows_keep_clocks_with_their_routes(self):
        records = self.parse([
            "|2027.1.1|北京南|天津|C1234|120|08:00-09:00|备注一|",
            "|2027.1.1|天津|北京南|C1235|120|19:00-20:00|备注二|",
        ])
        self.assertEqual(records[1]["time"], "19:00-20:00")
        self.assertEqual(records[1]["note"], "备注二")
        self.assertEqual(records[1]["origin"], "天津")

    def test_malformed_row_fails_instead_of_shifting_later_fields(self):
        with self.assertRaises(ValueError):
            self.parse(["|2027.1.1|北京南|天津|C1234|120|08:00-09:00|"])

    def test_current_article_has_complete_timetable_and_correct_direction(self):
        records = read_rail_records(DEFAULT_POST)
        self.assertEqual(len(records), 155)
        self.assertEqual(sum(r["distance_km"] for r in records), 64270)
        def find(train, origin, destination):
            return next(r for r in records if (r["train"], r["origin"], r["destination"]) == (train, origin, destination))
        june_return = next(r for r in records if r["date"] == "2022.6.28" and r["origin"] == "广州南")
        self.assertEqual(june_return["destination"], "湛江西")
        self.assertEqual(find("G2694", "深圳北", "合肥西")["time"], "11:37-19:03")
        self.assertEqual(find("C2726", "大兴机场", "北京西")["date"], "2026.4.19")
        self.assertEqual(
            tuple(find("G8851", "北京西", "大兴机场")[field] for field in ("date", "origin", "destination", "train", "distance_km", "time")),
            ("2026.11.21", "北京西", "大兴机场", "G8851", 47, "7:31-8:00"),
        )
        self.assertEqual(
            tuple(find("K1786", "东营", "北京丰台")[field] for field in ("date", "origin", "destination", "train", "distance_km", "time", "note")),
            ("2026.11.23", "东营", "北京丰台", "K1786", 535, "8:07-15:10", ""),
        )
        self.assertEqual(
            tuple(find("N1687", "北京", "蓟州")[field] for field in ("date", "origin", "destination", "train", "distance_km", "time", "note", "service_class")),
            ("2026.12.5", "北京", "蓟州", "N1687", 83, "9:21-10:24", "11月25日车次变更后第一次乘车", "conventional"),
        )

    def test_december_shanxi_trips_keep_user_timetable(self):
        records = read_rail_records(DEFAULT_POST)
        self.assertEqual([
            tuple(r[field] for field in ("date", "origin", "destination", "train", "distance_km", "time", "service_class"))
            for r in records[-3:]
        ], [
            ("2026.12.18", "北京西", "忻州", "V603", 394, "22:11-次日6:56", "conventional"),
            ("2026.12.20", "忻州西", "应县西", "D2778", 149, "13:32-14:33", "highspeed"),
            ("2026.12.20", "应县西", "北京北", "D1130", 377, "19:25-22:39", "highspeed"),
        ])

    def test_k957_passes_taonan_then_baicheng(self):
        record = next(r for r in read_rail_records(DEFAULT_POST) if r["train"] == "K957")
        self.assertEqual(record["control_points"], ["洮南", "白城"])
        self.assertEqual((record["origin"], record["destination"], record["distance_km"]), ("通辽", "乌兰浩特", 357))

    def test_northeast_routes_keep_reviewed_intermediate_stations(self):
        records = {r["train"]: r for r in read_rail_records(DEFAULT_POST)}
        self.assertEqual(records["K4259"]["control_points"], ["齐齐哈尔", "免渡河", "牙克石"])
        self.assertEqual(records["4184"]["control_points"], ["牙克石"])
        self.assertEqual(records["K4259"]["distance_km"], 626)
        self.assertEqual(records["4184"]["distance_km"], 506)

    def test_blank_train_numbers_preserve_emu_classification(self):
        records = read_rail_records(DEFAULT_POST)
        blanks = [r for r in records if not r["train"]]
        self.assertEqual(len(blanks), 7)
        self.assertTrue(all(r["service_class"] == "highspeed" for r in blanks))
        self.assertFalse(any(r["train"] == "不详" for r in records))
        xiaolan = next(r for r in blanks if r["origin"] == "小榄")
        self.assertEqual((xiaolan["date"], xiaolan["destination"], xiaolan["distance_km"]), ("2018.8", "中山北", 19))

    def test_inserting_earlier_trip_keeps_route_controls_with_the_trip(self):
        records = self.parse([
            "|2018.8|小榄|中山北||19|||",
            "|2026.5.31|北京西|广州|D901|2298|20:10-07:45||",
            "|2024.1.1|合肥南|芜湖|G7725|200|||",
        ])
        self.assertEqual(records[1]["control_points"], ["涿州东", "石家庄", "郑州东", "广州北"])
        self.assertEqual(records[2]["control_points"], ["无为", "铜陵"])


if __name__ == "__main__":
    unittest.main()
