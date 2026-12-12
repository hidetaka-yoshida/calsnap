import base64
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import estimator
import server
from storage import SQLiteStorage


class EstimatorTests(unittest.TestCase):
    def test_exact_dictionary_match(self):
        res = estimator.estimate_from_text("牛丼")
        self.assertEqual(res["calories"], 635)
        self.assertEqual(res["method"], "dictionary")
        self.assertGreater(res["protein"], 0)

    def test_portion_multiplier(self):
        normal = estimator.estimate_from_text("牛丼", portion="normal")
        large = estimator.estimate_from_text("牛丼", portion="large")
        small = estimator.estimate_from_text("牛丼", portion="small")
        self.assertEqual(large["calories"], round(normal["calories"] * 1.4))
        self.assertEqual(small["calories"], round(normal["calories"] * 0.7))

    def test_text_embedded_portion(self):
        res = estimator.estimate_from_text("カレーライス 大盛り")
        self.assertEqual(res["calories"], round(760 * 1.4))

    def test_keyword_fallback(self):
        res = estimator.estimate_from_text("特製チキン南蛮風揚げ")
        self.assertIn(res["method"], ("dictionary", "keyword_fallback"))
        self.assertGreater(res["calories"], 0)

    def test_image_heuristic_green_vs_warm(self):
        salad = estimator.estimate_from_image_heuristic(
            color_profile={"green_ratio": 0.45, "warm_ratio": 0.1, "brightness": 0.5}
        )
        fried = estimator.estimate_from_image_heuristic(
            color_profile={"green_ratio": 0.05, "warm_ratio": 0.6, "brightness": 0.4}
        )
        self.assertLess(salad["calories"], fried["calories"])
        self.assertTrue(len(salad["candidates"]) > 0)

    def test_image_heuristic_with_hint(self):
        res = estimator.estimate_from_image_heuristic(
            filename="IMG_1234.jpg",
            hint_text="親子丼",
        )
        self.assertEqual(res["calories"], 620)
        self.assertEqual(res["method"], "photo_hint")

    def test_vertex_ai_estimation_global_endpoint(self):
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                payload = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "thinking..."},
                                    {
                                        "text": json.dumps(
                                            {
                                                "matched_name": "鮭弁当",
                                                "calories": 640,
                                                "protein": 25.4,
                                                "fat": 16.2,
                                                "carbs": 92.1,
                                                "note": "Vertex AIによる写真解析",
                                            }
                                        )
                                    },
                                ]
                            }
                        }
                    ]
                }
                return json.dumps(payload).encode("utf-8")

        def fake_urlopen(req, timeout=20):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return FakeResp()

        with mock.patch.object(
            estimator, "_get_gcp_access_token_and_project", return_value=("fake-iam-token", "proj-test")
        ), mock.patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
            res = estimator.estimate_with_vertex_ai(
                query="幕の内",
                image_data_url="data:image/jpeg;base64,ZmFrZQ==",
                portion="normal",
            )

        self.assertIsNotNone(res)
        self.assertEqual(res["method"], "vertex_ai")
        self.assertEqual(res["matched_name"], "鮭弁当")
        self.assertEqual(res["calories"], 640)
        self.assertIn(
            "https://aiplatform.googleapis.com/v1/projects/proj-test/locations/global/publishers/google/models/gemini-3.1-flash-lite:generateContent",
            captured["url"],
        )
        self.assertEqual(captured["auth"], "Bearer fake-iam-token")
        self.assertEqual(captured["body"]["contents"][0]["role"], "user")
        self.assertEqual(captured["body"]["generationConfig"]["responseSchema"]["type"], "OBJECT")

    def test_vertex_ai_handles_list_json_response(self):
        class FakeListResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                payload = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            [
                                                {
                                                    "matched_name": "ご飯",
                                                    "calories": 240,
                                                    "protein": 4.0,
                                                    "fat": 0.5,
                                                    "carbs": 55.0,
                                                    "note": "白米と味噌汁",
                                                },
                                                {
                                                    "matched_name": "味噌汁",
                                                    "calories": 50,
                                                    "protein": 3.0,
                                                    "fat": 1.5,
                                                    "carbs": 6.0,
                                                    "note": "",
                                                },
                                            ]
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
                return json.dumps(payload).encode("utf-8")

        with mock.patch.object(
            estimator, "_get_gcp_access_token_and_project", return_value=("fake-iam-token", "proj-test")
        ), mock.patch.object(urllib.request, "urlopen", return_value=FakeListResp()):
            res = estimator.estimate_with_vertex_ai(query="定食")

        self.assertIsNotNone(res)
        self.assertEqual(res["matched_name"], "ご飯・味噌汁")
        self.assertEqual(res["calories"], 290)
        self.assertAlmostEqual(res["protein"], 7.0)

    def test_suggest_meals_uses_separate_suggest_model(self):
        captured = {}

        class FakeSuggestResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                payload = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "summary": "タンパク質を補う低脂質な夕食3案です。",
                                                "suggestions": [
                                                    {
                                                        "name": "鶏むね肉とブロッコリーの塩麹蒸し＋ご飯",
                                                        "calories": 540,
                                                        "protein": 38.0,
                                                        "fat": 9.0,
                                                        "carbs": 68.0,
                                                        "reason": "直近の揚げ物と被らない蒸し料理で高タンパク。",
                                                    },
                                                    {
                                                        "name": "鮭のホイル焼き定食",
                                                        "calories": 580,
                                                        "protein": 32.0,
                                                        "fat": 14.0,
                                                        "carbs": 74.0,
                                                        "reason": "魚中心で脂質を抑えつつバランス良好。",
                                                    },
                                                    {
                                                        "name": "豆腐と豚しゃぶの温サラダ定食",
                                                        "calories": 520,
                                                        "protein": 30.0,
                                                        "fat": 13.0,
                                                        "carbs": 64.0,
                                                        "reason": "さっぱりポン酢味で野菜も摂れます。",
                                                    },
                                                ],
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
                return json.dumps(payload).encode("utf-8")

        def fake_urlopen(req, timeout=25):
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return FakeSuggestResp()

        ctx = {
            "meal_type": "夕食",
            "bmr": 1500,
            "target_calories": 1800,
            "today_calories": 1100,
            "remaining_calories": 700,
            "target_meal_calories": 700,
            "pfc_guidelines": {"p_min": 13, "p_max": 20, "f_min": 20, "f_max": 30, "c_min": 50, "c_max": 65},
            "pfc_ratios": {"p": 12.0, "f": 35.0, "c": 53.0},
            "pfc_comment": "脂質がやや高め",
            "recent_meals": [
                {"date": "2026-12-10", "meal_type": "夕食", "name": "唐揚げ定食", "calories": 850},
                {"date": "2026-12-12", "meal_type": "昼食", "name": "醤油ラーメン", "calories": 480},
            ],
        }

        with mock.patch.dict(
            "os.environ",
            {"VERTEX_AI_MODEL": "gemini-3.1-flash-lite", "VERTEX_AI_SUGGEST_MODEL": "gemini-3-flash-preview"},
        ), mock.patch.object(
            estimator, "_get_gcp_access_token_and_project", return_value=("fake-iam-token", "proj-test")
        ), mock.patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
            res = estimator.suggest_meals_with_vertex_ai(
                context=ctx,
                request_text="鶏むね肉を使いたい",
                image_data_url="data:image/jpeg;base64,ZmFrZQ==",
            )

        self.assertIsNotNone(res)
        self.assertEqual(res["model"], "gemini-3-flash-preview")
        self.assertIn("models/gemini-3-flash-preview:generateContent", captured["url"])
        self.assertEqual(len(res["suggestions"]), 3)
        prompt_sent = captured["body"]["contents"][0]["parts"][0]["text"]
        self.assertIn("唐揚げ定食", prompt_sent)
        self.assertIn("鶏むね肉を使いたい", prompt_sent)


class JudgmentAndStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmpdir.name)
        self.storage = SQLiteStorage(
            db_path=tmp_path / "test_cal_snap.db",
            upload_dir=tmp_path / "uploads",
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_judge_day_thresholds(self):
        self.assertEqual(server.judge_day(0, 1500, 1800)["status"], "no_data")
        self.assertEqual(server.judge_day(1100, 1500, 1800)["status"], "too_low")
        self.assertEqual(server.judge_day(1400, 1500, 1800)["status"], "below_bmr")
        self.assertEqual(server.judge_day(1650, 1500, 1800)["status"], "good")
        self.assertEqual(server.judge_day(1950, 1500, 1800)["status"], "slightly_over")
        self.assertEqual(server.judge_day(2400, 1500, 1800)["status"], "over")

    def test_judge_day_progress_by_meal_groups(self):
        # Breakfast only (normal pace)
        groups_morning = [
            {"meal_type": "朝食", "count": 1},
            {"meal_type": "昼食", "count": 0},
            {"meal_type": "夕食", "count": 0},
            {"meal_type": "間食", "count": 0},
        ]
        res_m = server.judge_day(450, 1500, 1800, meal_groups=groups_morning, is_day_view=True)
        self.assertEqual(res_m["status"], "in_progress")
        self.assertIn("朝食", res_m["detail"])

        # Breakfast + Lunch at 80% of target (1440 / 1800 kcal) -> advise lighter dinner
        groups_lunch_80 = [
            {"meal_type": "朝食", "count": 1},
            {"meal_type": "昼食", "count": 1},
            {"meal_type": "夕食", "count": 0},
            {"meal_type": "間食", "count": 0},
        ]
        res_l = server.judge_day(1440, 1500, 1800, meal_groups=groups_lunch_80, is_day_view=True)
        self.assertEqual(res_l["status"], "pace_high")
        self.assertEqual(res_l["color"], "amber")
        self.assertIn("80%", res_l["detail"])
        self.assertIn("夕食", res_l["detail"])

        # Breakfast + Lunch normal pace (1000 / 1800 kcal) -> shows dinner target range
        res_ok = server.judge_day(1000, 1500, 1800, meal_groups=groups_lunch_80, is_day_view=True)
        self.assertEqual(res_ok["status"], "in_progress")
        self.assertIn("500〜800 kcal", res_ok["detail"])

        # Dinner recorded -> final daily judgment
        groups_dinner = [
            {"meal_type": "朝食", "count": 1},
            {"meal_type": "昼食", "count": 1},
            {"meal_type": "夕食", "count": 1},
            {"meal_type": "間食", "count": 0},
        ]
        res_d = server.judge_day(1650, 1500, 1800, meal_groups=groups_dinner, is_day_view=True)
        self.assertEqual(res_d["status"], "good")

    def test_settings_meals_images_update_and_summaries(self):
        settings = self.storage.update_settings(bmr=1400, target_calories=1750, use_ai=False)
        self.assertEqual(settings["bmr"], 1400)
        self.assertEqual(settings["target_calories"], 1750)
        self.assertNotIn("gemini_api_key", settings)

        dummy_jpg = "data:image/jpeg;base64," + base64.b64encode(b"fake-jpeg-bytes").decode("ascii")
        m1 = self.storage.create_meal(
            {
                "name": "バタートースト",
                "eaten_at": "2026-11-17T08:00",
                "meal_type": "朝食",
                "calories": 230,
                "protein": 5.5,
                "fat": 8.5,
                "carbs": 32.0,
                "source": "photo_color_heuristic",
                "memo": "ジャムなし",
            },
            image_data_url=dummy_jpg,
        )
        self.assertTrue(m1["image_path"].startswith("/api/images/"))
        self.assertEqual(m1["memo"], "ジャムなし")
        blob_name = m1["image_path"].split("/")[-1]
        read_back = self.storage.read_image(blob_name)
        self.assertIsNotNone(read_back)
        self.assertEqual(read_back[0], b"fake-jpeg-bytes")

        updated_m1 = self.storage.update_meal(
            m1["id"],
            {"calories": 250, "memo": "バター多め"},
        )
        self.assertIsNotNone(updated_m1)
        self.assertEqual(updated_m1["calories"], 250)
        self.assertEqual(updated_m1["memo"], "バター多め")

        self.storage.create_meal(
            {
                "name": "唐揚げ定食",
                "eaten_at": "2026-11-17T12:30",
                "meal_type": "昼食",
                "calories": 1300,
                "protein": 40.0,
                "fat": 45.0,
                "carbs": 120.0,
                "source": "dictionary",
                "memo": "",
            }
        )

        day_sum = server.compute_summary(self.storage, "day", "2026-11-17")
        self.assertEqual(day_sum["total_calories"], 1550)
        self.assertEqual(day_sum["judgment"]["status"], "pace_high")
        self.assertEqual(len(day_sum["meals"]), 2)

        week_sum = server.compute_summary(self.storage, "week", "2026-11-17")
        self.assertEqual(len(week_sum["days"]), 7)
        self.assertEqual(week_sum["recorded_days"], 1)
        self.assertEqual(week_sum["good_days"], 1)

        month_sum = server.compute_summary(self.storage, "month", "2026-11-17")
        self.assertEqual(len(month_sum["days"]), 30)
        self.assertEqual(month_sum["total_calories"], 1550)

        self.assertTrue(self.storage.delete_meal(m1["id"]))
        self.assertIsNone(self.storage.read_image(blob_name))

    def test_session_secret_and_token_security(self):
        # Production requires strong SESSION_SECRET when auth is enabled
        with self.assertRaises(RuntimeError):
            server.resolve_session_secret("", auth_enabled=True, is_production=True)
        with self.assertRaises(RuntimeError):
            server.resolve_session_secret("short-secret", auth_enabled=True, is_production=True)

        strong = "a" * 32
        self.assertEqual(server.resolve_session_secret(strong, auth_enabled=True, is_production=True), strong)

        # Local dev generates random ephemeral secret
        s1 = server.resolve_session_secret("", auth_enabled=True, is_production=False)
        s2 = server.resolve_session_secret("", auth_enabled=True, is_production=False)
        self.assertEqual(len(s1), 64)
        self.assertNotEqual(s1, s2)

        token = server._sign_session({"uid": "google_123", "exp": 9999999999}, strong)
        verified = server._verify_session(token, strong)
        self.assertIsNotNone(verified)
        self.assertEqual(verified["uid"], "google_123")
        self.assertIsNone(server._verify_session(token + "x", strong))
        self.assertIsNone(server._verify_session(token, ""))

    def test_multi_user_isolation(self):
        self.storage.update_settings(bmr=1300, target_calories=1600, use_ai=False, user_id="user_a")
        self.storage.update_settings(bmr=1700, target_calories=2100, use_ai=False, user_id="user_b")

        m_a = self.storage.create_meal(
            {
                "name": "サラダ",
                "eaten_at": "2026-11-17T12:00",
                "meal_type": "昼食",
                "calories": 150,
                "protein": 5.0,
                "fat": 6.0,
                "carbs": 12.0,
                "source": "dictionary",
                "memo": "",
            },
            user_id="user_a",
        )
        self.storage.create_meal(
            {
                "name": "カツ丼",
                "eaten_at": "2026-11-17T12:00",
                "meal_type": "昼食",
                "calories": 890,
                "protein": 28.0,
                "fat": 36.0,
                "carbs": 108.0,
                "source": "dictionary",
                "memo": "",
            },
            user_id="user_b",
        )

        sum_a = server.compute_summary(self.storage, "day", "2026-11-17", user_id="user_a")
        sum_b = server.compute_summary(self.storage, "day", "2026-11-17", user_id="user_b")
        self.assertEqual(sum_a["total_calories"], 150)
        self.assertEqual(sum_a["bmr"], 1300)
        self.assertEqual(sum_b["total_calories"], 890)
        self.assertEqual(sum_b["bmr"], 1700)
        self.assertFalse(self.storage.delete_meal(m_a["id"], user_id="user_b"))
        self.assertTrue(self.storage.delete_meal(m_a["id"], user_id="user_a"))

    def test_pfc_guidelines_and_meal_group_aggregation(self):
        # 1) Save diet preset & custom bounds
        diet_settings = self.storage.update_settings(
            bmr=1500,
            target_calories=1800,
            use_ai=False,
            pfc_guidelines={"pfc_preset": "diet"},
        )
        self.assertEqual(diet_settings["pfc_preset"], "diet")
        self.assertEqual(diet_settings["p_min"], 20)
        self.assertEqual(diet_settings["f_max"], 25)

        custom_settings = self.storage.update_settings(
            bmr=1500,
            target_calories=1800,
            use_ai=False,
            pfc_guidelines={
                "pfc_preset": "custom",
                "p_min": 18,
                "p_max": 28,
                "f_min": 18,
                "f_max": 28,
                "c_min": 48,
                "c_max": 60,
            },
        )
        self.assertEqual(custom_settings["pfc_preset"], "custom")
        self.assertEqual(custom_settings["p_min"], 18)

        # Reset back to standard guidelines (P:13-20, F:20-30, C:50-65)
        self.storage.update_settings(
            bmr=1500,
            target_calories=1800,
            use_ai=False,
            pfc_guidelines={"pfc_preset": "standard"},
        )

        # 2) Log multiple breakfast items at different timestamps -> partial day + grouped under 朝食
        self.storage.create_meal(
            {
                "name": "おにぎり",
                "eaten_at": "2026-11-20T07:30",
                "meal_type": "朝食",
                "calories": 180,
                "protein": 4.0,
                "fat": 1.2,
                "carbs": 38.0,
                "source": "dictionary",
                "memo": "",
            }
        )
        self.storage.create_meal(
            {
                "name": "味噌汁",
                "eaten_at": "2026-11-20T07:35",
                "meal_type": "朝食",
                "calories": 45,
                "protein": 2.5,
                "fat": 1.2,
                "carbs": 5.5,
                "source": "dictionary",
                "memo": "",
            }
        )

        morning_sum = server.compute_summary(self.storage, "day", "2026-11-20")
        self.assertEqual([g["meal_type"] for g in morning_sum["meal_groups"]], ["朝食", "昼食", "夕食", "間食"])
        self.assertEqual(morning_sum["meal_groups"][0]["count"], 2)
        self.assertEqual(morning_sum["meal_groups"][0]["calories"], 225)
        self.assertEqual(morning_sum["meal_groups"][1]["calories"], 0)
        self.assertEqual(morning_sum["pfc_judgment"]["status"], "in_progress")

        # 3) Add heavy fried lunch & dinner -> major fat deviation
        self.storage.create_meal(
            {
                "name": "とんかつ定食",
                "eaten_at": "2026-11-20T12:20",
                "meal_type": "昼食",
                "calories": 920,
                "protein": 28.0,
                "fat": 52.0,
                "carbs": 70.0,
                "source": "dictionary",
                "memo": "",
            }
        )
        self.storage.create_meal(
            {
                "name": "チキン南蛮",
                "eaten_at": "2026-11-20T19:15",
                "meal_type": "夕食",
                "calories": 650,
                "protein": 25.0,
                "fat": 45.0,
                "carbs": 30.0,
                "source": "dictionary",
                "memo": "",
            }
        )

        full_sum = server.compute_summary(self.storage, "day", "2026-11-20")
        self.assertEqual(full_sum["pfc_judgment"]["status"], "major_deviation")
        self.assertEqual(full_sum["pfc_judgment"]["nutrient_status"]["f"], "too_high")
        self.assertIn("脂質", full_sum["pfc_judgment"]["comment"])


class HttpServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmpdir.name)
        self.storage = SQLiteStorage(
            db_path=tmp_path / "http_cal_snap.db",
            upload_dir=tmp_path / "uploads",
        )

        class TestHandler(server.CalSnapHandler):
            pass

        TestHandler.storage = self.storage
        TestHandler.passcode = "9876"
        TestHandler.google_client_id = ""
        TestHandler.allowed_emails = set()
        TestHandler.session_secret = "x" * 32
        self.handler_cls = TestHandler

    def tearDown(self):
        self.tmpdir.cleanup()

    def _dispatch(self, raw_request: bytes):
        import socket

        s_client, s_server = socket.socketpair()
        try:
            s_client.sendall(raw_request)
            s_client.shutdown(socket.SHUT_WR)

            def _serve():
                try:
                    self.handler_cls(s_server, ("127.0.0.1", 12345), None)
                finally:
                    s_server.close()

            t = threading.Thread(target=_serve, daemon=True)
            t.start()
            chunks = []
            while True:
                data = s_client.recv(65536)
                if not data:
                    break
                chunks.append(data)
            t.join(timeout=2)
            resp = b"".join(chunks).decode("utf-8", errors="replace")
            head, _, body = resp.partition("\r\n\r\n")
            return head, body
        finally:
            s_client.close()
            s_server.close()

    def test_https_cookie_secure_flag_and_meal_crud(self):
        login_body = json.dumps({"passcode": "9876"}).encode("utf-8")
        head, body = self._dispatch(
            b"POST /api/auth/login HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            b"Content-Type: application/json\r\n"
            b"X-Forwarded-Proto: https\r\n"
            + f"Content-Length: {len(login_body)}\r\n\r\n".encode("ascii")
            + login_body
        )
        self.assertIn("200 OK", head)
        self.assertIn("HttpOnly", head)
        self.assertIn("Secure", head)

        cookie_pair = ""
        for line in head.split("\r\n"):
            if line.lower().startswith("set-cookie:"):
                cookie_pair = line.split(":", 1)[1].strip().split(";", 1)[0]
                break
        self.assertTrue(cookie_pair.startswith("cal_snap_session="))

        s_head, s_body = self._dispatch(
            b"GET /api/settings HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            + f"Cookie: {cookie_pair}\r\n\r\n".encode("ascii")
        )
        self.assertIn("200 OK", s_head)
        settings_data = json.loads(s_body)
        self.assertEqual(settings_data["ai_model"], "gemini-3.1-flash-lite")

        # Oversized body check (Content-Length > 5MB)
        o_head, _ = self._dispatch(
            b"POST /api/meals HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            b"Content-Type: application/json\r\n"
            + f"Cookie: {cookie_pair}\r\n".encode("ascii")
            + f"Content-Length: {server.MAX_JSON_BODY_BYTES + 100}\r\n\r\n{{}}".encode("ascii")
        )
        self.assertIn("413", o_head)

    def test_security_headers_csrf_origin_and_numeric_validation(self):
        # 1) HTML response includes CSP & security headers
        idx_head, _ = self._dispatch(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
        self.assertIn("200 OK", idx_head)
        self.assertIn("X-Content-Type-Options: nosniff", idx_head)
        self.assertIn("X-Frame-Options: DENY", idx_head)
        self.assertIn("Content-Security-Policy:", idx_head)

        # Login to get valid session cookie
        login_body = json.dumps({"passcode": "9876"}).encode("utf-8")
        head, _ = self._dispatch(
            b"POST /api/auth/login HTTP/1.1\r\n"
            b"Host: calsnap.example.com\r\n"
            b"Origin: https://calsnap.example.com\r\n"
            b"Content-Type: application/json\r\n"
            + f"Content-Length: {len(login_body)}\r\n\r\n".encode("ascii")
            + login_body
        )
        self.assertIn("200 OK", head)
        cookie_pair = ""
        for line in head.split("\r\n"):
            if line.lower().startswith("set-cookie:"):
                cookie_pair = line.split(":", 1)[1].strip().split(";", 1)[0]
                break

        # 2) Cross-origin POST/PUT/DELETE is rejected with 403
        bad_meal = json.dumps({"name": "おにぎり", "calories": 180}).encode("utf-8")
        csrf_head, _ = self._dispatch(
            b"POST /api/meals HTTP/1.1\r\n"
            b"Host: calsnap.example.com\r\n"
            b"Origin: https://evil.example.net\r\n"
            b"Content-Type: application/json\r\n"
            + f"Cookie: {cookie_pair}\r\n".encode("ascii")
            + f"Content-Length: {len(bad_meal)}\r\n\r\n".encode("ascii")
            + bad_meal
        )
        self.assertIn("403", csrf_head)

        # 3) Non-numeric or NaN calories returns 400 Bad Request instead of 500
        nan_meal = json.dumps({"name": "テスト", "calories": "not-a-number"}).encode("utf-8")
        val_head, _ = self._dispatch(
            b"POST /api/meals HTTP/1.1\r\n"
            b"Host: calsnap.example.com\r\n"
            b"Origin: https://calsnap.example.com\r\n"
            b"Content-Type: application/json\r\n"
            + f"Cookie: {cookie_pair}\r\n".encode("ascii")
            + f"Content-Length: {len(nan_meal)}\r\n\r\n".encode("ascii")
            + nan_meal
        )
        self.assertIn("400", val_head)

    def test_suggest_meals_context_3days_and_endpoint(self):
        # Record meals across 4 days (only latest 3 days should be in context)
        self.storage.create_meal({
            "name": "4日前のカツ丼",
            "eaten_at": "2026-12-09T12:00",
            "meal_type": "昼食",
            "calories": 890,
            "protein": 28.0,
            "fat": 36.0,
            "carbs": 108.0,
            "source": "dictionary",
            "memo": "",
        })
        self.storage.create_meal({
            "name": "一昨日のサバ塩焼き",
            "eaten_at": "2026-12-10T19:00",
            "meal_type": "夕食",
            "calories": 600,
            "protein": 25.0,
            "fat": 20.0,
            "carbs": 75.0,
            "source": "dictionary",
            "memo": "",
        })
        self.storage.create_meal({
            "name": "今日のトースト",
            "eaten_at": "2026-12-12T08:00",
            "meal_type": "朝食",
            "calories": 400,
            "protein": 12.0,
            "fat": 14.0,
            "carbs": 55.0,
            "source": "dictionary",
            "memo": "",
        })

        # Unrecorded: 昼食 and 夕食 (2 slots left out of 1800 - 400 = 1400 -> 700 kcal each)
        ctx = server.compute_meal_suggestion_context(self.storage, "2026-12-12", meal_type="昼食")
        self.assertEqual(ctx["remaining_calories"], 1400)
        self.assertEqual(ctx["target_meal_calories"], 700)
        recent_names = [m["name"] for m in ctx["recent_meals"]]
        self.assertIn("一昨日のサバ塩焼き", recent_names)
        self.assertIn("今日のトースト", recent_names)
        self.assertNotIn("4日前のカツ丼", recent_names)

        # Login and test /api/suggest-meals returns 503 when Vertex AI is unavailable
        login_body = json.dumps({"passcode": "9876"}).encode("utf-8")
        head, _ = self._dispatch(
            b"POST /api/auth/login HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            b"Content-Type: application/json\r\n"
            + f"Content-Length: {len(login_body)}\r\n\r\n".encode("ascii")
            + login_body
        )
        cookie_pair = ""
        for line in head.split("\r\n"):
            if line.lower().startswith("set-cookie:"):
                cookie_pair = line.split(":", 1)[1].strip().split(";", 1)[0]
                break

        suggest_req = json.dumps({"date": "2026-12-12", "meal_type": "夕食", "query": "和食"}).encode("utf-8")
        with mock.patch.object(server, "suggest_meals_with_vertex_ai", return_value=None):
            s_head, _ = self._dispatch(
                b"POST /api/suggest-meals HTTP/1.1\r\n"
                b"Host: localhost\r\n"
                b"Content-Type: application/json\r\n"
                + f"Cookie: {cookie_pair}\r\n".encode("ascii")
                + f"Content-Length: {len(suggest_req)}\r\n\r\n".encode("ascii")
                + suggest_req
            )
        self.assertIn("503", s_head)


if __name__ == "__main__":
    unittest.main()
