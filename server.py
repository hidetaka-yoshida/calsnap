import base64
import calendar
import datetime
import hashlib
import hmac
import json
import math
import mimetypes
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from estimator import (
    DEFAULT_VERTEX_MODEL,
    estimate_from_image_heuristic,
    estimate_from_text,
    estimate_with_vertex_ai,
    is_vertex_ai_configured,
    resolve_suggest_model_and_location,
    suggest_meals_with_vertex_ai,
)
from storage import (
    JST,
    PFC_PRESETS,
    StorageBackend,
    create_storage,
    normalize_pfc_guidelines,
    now_jst_naive,
)

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
MAX_JSON_BODY_BYTES = 5 * 1024 * 1024
MEAL_TYPE_ORDER = ("朝食", "昼食", "夕食", "間食")


def today_jst() -> datetime.date:
    return datetime.datetime.now(JST).date()


def resolve_session_secret(env_secret: str, auth_enabled: bool, is_production: bool) -> str:
    cleaned = env_secret.strip()
    if cleaned:
        if is_production and auth_enabled and len(cleaned) < 16:
            raise RuntimeError(
                "SESSION_SECRET must be at least 16 characters when authentication is enabled in production."
            )
        return cleaned
    if is_production and auth_enabled:
        raise RuntimeError(
            "SESSION_SECRET environment variable is required when authentication is enabled in production."
        )
    if auth_enabled:
        print(
            "[CalSnap] SESSION_SECRET not set; generated ephemeral secret for local session.",
            file=sys.stderr,
        )
    return secrets.token_hex(32)


def judge_day(
    calories: int,
    bmr: int,
    target_calories: int,
    meal_groups: Optional[List[Dict[str, Any]]] = None,
    is_day_view: bool = False,
) -> Dict[str, Any]:
    """Judge daily calorie intake against BMR, target calories, and meal-type progress."""
    effective_target = max(target_calories, bmr)
    if calories <= 0:
        return {
            "status": "no_data",
            "label": "記録なし",
            "color": "gray",
            "detail": "食事がまだ記録されていません。",
        }

    # Day-view progress-aware guidance while dinner has not been recorded yet
    if is_day_view and meal_groups:
        counts = {g["meal_type"]: int(g.get("count", 0)) for g in meal_groups}
        breakfast_n = counts.get("朝食", 0)
        lunch_n = counts.get("昼食", 0)
        dinner_n = counts.get("夕食", 0)
        snack_n = counts.get("間食", 0)

        if dinner_n == 0:
            pct = round((calories * 100.0) / effective_target)
            remaining = effective_target - calories
            recorded_names = [
                mt for mt, n in (("朝食", breakfast_n), ("昼食", lunch_n), ("間食", snack_n)) if n > 0
            ]
            recorded_str = "・".join(recorded_names) if recorded_names else "これまで"

            if calories > int(effective_target * 1.15):
                return {
                    "status": "over",
                    "label": "超過（夕食前）",
                    "color": "red",
                    "detail": f"夕食前ですが、{recorded_str}の時点で目標（{effective_target} kcal）を {calories - effective_target} kcal 大幅に超過しています。",
                }
            if calories > effective_target:
                return {
                    "status": "slightly_over",
                    "label": "目標超過（夕食前）",
                    "color": "orange",
                    "detail": f"夕食前ですが、{recorded_str}の時点で目標（{effective_target} kcal）を {calories - effective_target} kcal 超過しています。夕食は極力軽めにしましょう。",
                }

            # Breakfast only (before lunch & dinner)
            if breakfast_n > 0 and lunch_n == 0:
                if pct >= 45:
                    return {
                        "status": "pace_high",
                        "label": "ペース注意（朝）",
                        "color": "amber",
                        "detail": f"朝食の時点で目標の {pct}%（残り {remaining} kcal）です。昼食・夕食は少し控えめに配分しましょう。",
                    }
                return {
                    "status": "in_progress",
                    "label": "記録中（朝）",
                    "color": "blue",
                    "detail": f"朝食を記録しました（目標の {pct}%・残り {remaining} kcal）。昼食・夕食でバランスよく配分しましょう。",
                }

            # Lunch recorded (or breakfast + lunch, or snack), dinner still remaining
            if pct >= 85 or remaining < 300:
                return {
                    "status": "pace_high",
                    "label": "ペース注意（残り少）",
                    "color": "orange",
                    "detail": f"{recorded_str}の時点で目標の {pct}% に達しています（残り {remaining} kcal）。夕食は低脂質・軽めにして調整しましょう。",
                }
            if pct >= 70 or remaining < 450:
                return {
                    "status": "pace_high",
                    "label": "ペースやや高め",
                    "color": "amber",
                    "detail": f"{recorded_str}の時点で目標の {pct}% です（残り {remaining} kcal）。夕食のカロリーを少し抑えると適正範囲に収まります。",
                }
            if calories < bmr:
                min_dinner = bmr - calories
                return {
                    "status": "in_progress",
                    "label": "順調（夕食前）",
                    "color": "blue",
                    "detail": f"{recorded_str}までで目標の {pct}% です。夕食を {min_dinner}〜{remaining} kcal 程度にすると適正範囲に収まります。",
                }
            return {
                "status": "in_progress",
                "label": "順調（夕食前）",
                "color": "blue",
                "detail": f"{recorded_str}までで目標の {pct}% です（基礎代謝は達成済み・目標まであと {remaining} kcal）。夕食を {remaining} kcal 以内に抑えると良好です。",
            }

        # Dinner is recorded, but neither breakfast nor lunch is recorded yet
        missing_note = (
            "（※朝食・昼食が未記録です）"
            if breakfast_n == 0 and lunch_n == 0
            else ""
        )
    else:
        missing_note = ""

    if calories < int(bmr * 0.85):
        return {
            "status": "too_low",
            "label": "基礎代謝を大幅下回り",
            "color": "blue",
            "detail": f"基礎代謝量（{bmr} kcal）を大きく下回っています。栄養不足に注意してください。{missing_note}",
        }
    if calories < bmr:
        return {
            "status": "below_bmr",
            "label": "基礎代謝未満",
            "color": "amber",
            "detail": f"基礎代謝量（{bmr} kcal）をやや下回っています。あと {bmr - calories} kcal 以上の摂取が望ましいです。{missing_note}",
        }
    if calories <= effective_target:
        return {
            "status": "good",
            "label": "良好（適正）",
            "color": "green",
            "detail": f"基礎代謝量（{bmr} kcal）〜目標（{effective_target} kcal）の適正範囲内です。",
        }
    if calories <= int(effective_target * 1.15):
        return {
            "status": "slightly_over",
            "label": "やや超過",
            "color": "orange",
            "detail": f"目標（{effective_target} kcal）を {calories - effective_target} kcal 超過しています。",
        }
    return {
        "status": "over",
        "label": "超過",
        "color": "red",
        "detail": f"目標（{effective_target} kcal）を {calories - effective_target} kcal 大幅に超過しています。",
    }


def _classify_nutrient_ratio(pct: float, lo: float, hi: float, major_low: float, major_high: float) -> str:
    if pct < lo - major_low:
        return "too_low"
    if pct < lo:
        return "slightly_low"
    if pct > hi + major_high:
        return "too_high"
    if pct > hi:
        return "slightly_high"
    return "good"


def judge_pfc(
    protein_g: float,
    fat_g: float,
    carbs_g: float,
    guidelines: Dict[str, Any],
    period: str = "day",
    total_calories: int = 0,
    bmr: int = 1500,
    meal_count: int = 0,
    active_meal_types: int = 0,
) -> Dict[str, Any]:
    """Evaluate PFC energy ratio against configured guidelines and generate actionable comments."""
    g = normalize_pfc_guidelines(guidelines)
    p_cal = max(0.0, protein_g) * 4.0
    f_cal = max(0.0, fat_g) * 9.0
    c_cal = max(0.0, carbs_g) * 4.0
    total_pfc_cal = p_cal + f_cal + c_cal

    if meal_count <= 0 or total_pfc_cal <= 0:
        return {
            "status": "no_data",
            "label": "記録なし",
            "color": "gray",
            "ratios": {"p": 0.0, "f": 0.0, "c": 0.0},
            "nutrient_status": {"p": "none", "f": "none", "c": "none"},
            "comment": "食事を記録すると、ガイドラインに対するPFCバランス診断が表示されます。",
        }

    p_pct = round(p_cal * 100.0 / total_pfc_cal, 1)
    f_pct = round(f_cal * 100.0 / total_pfc_cal, 1)
    c_pct = round(c_cal * 100.0 / total_pfc_cal, 1)

    p_st = _classify_nutrient_ratio(p_pct, g["p_min"], g["p_max"], major_low=5.0, major_high=7.0)
    f_st = _classify_nutrient_ratio(f_pct, g["f_min"], g["f_max"], major_low=6.0, major_high=7.0)
    c_st = _classify_nutrient_ratio(c_pct, g["c_min"], g["c_max"], major_low=7.0, major_high=7.0)

    statuses = {"p": p_st, "f": f_st, "c": c_st}
    ratios = {"p": p_pct, "f": f_pct, "c": c_pct}

    # Partial-day check: 1 meal group & < 65% BMR, or total calories < 45% BMR on single-day view
    is_partial_day = period == "day" and (
        total_calories < int(bmr * 0.45)
        or (active_meal_types <= 1 and total_calories < int(bmr * 0.65))
    )

    if all(s == "good" for s in statuses.values()):
        return {
            "status": "good",
            "label": "適正バランス",
            "color": "green",
            "ratios": ratios,
            "nutrient_status": statuses,
            "comment": (
                "現時点でガイドライン範囲内の良いPFCバランスです。残りの食事もこの調子で続けましょう。"
                if is_partial_day
                else "P・F・Cすべてガイドラインの適正範囲内です！理想的な栄養バランスを維持できています。"
            ),
        }

    if is_partial_day:
        tips: List[str] = []
        if p_pct < g["p_min"]:
            tips.append("魚・鶏肉・卵・納豆や豆腐などのタンパク質をプラス")
        if f_pct > g["f_max"]:
            tips.append("次の食事は焼き物・蒸し物・和食中心で脂質を控えめに調整")
        elif c_pct > g["c_max"] and p_pct >= g["p_min"]:
            tips.append("次の食事では主菜と野菜を中心に調整")
        if c_pct < g["c_min"] and not tips:
            tips.append("ご飯やパンなど適量の主食でエネルギーを補給")
        if not tips:
            tips.append("残りの食事で主食・主菜・副菜を揃えて調整")
        return {
            "status": "in_progress",
            "label": "途中経過",
            "color": "blue",
            "ratios": ratios,
            "nutrient_status": statuses,
            "comment": f"ここまでの記録をもとにした途中経過です。{'、'.join(tips[:2])}すると1日のPFCバランスが整います。",
        }

    # Full-day / Week / Month evaluation: check for major deviations first
    major_msgs: List[str] = []
    if f_st == "too_high":
        diff = round(f_pct - g["f_max"], 1)
        major_msgs.append(
            f"脂質が上限を大きく超過しています（+{diff}%）。揚げ物・脂身の多い肉・洋菓子やドレッシングの重なりに注意しましょう。"
        )
    if p_st == "too_low":
        diff = round(g["p_min"] - p_pct, 1)
        major_msgs.append(
            f"タンパク質が大きく不足しています（-{diff}%）。麺・パン単品を避け、卵・納豆・鶏肉・魚などを1品追加しましょう。"
        )
    if c_st == "too_high":
        diff = round(c_pct - g["c_max"], 1)
        major_msgs.append(
            f"炭水化物比率が大きく超過しています（+{diff}%）。主食の大盛りや甘い飲料を控え、主菜・野菜を増やしましょう。"
        )
    if c_st == "too_low":
        diff = round(g["c_min"] - c_pct, 1)
        major_msgs.append(
            f"炭水化物が大きく下回っています（-{diff}%）。極端な糖質不足は代謝低下や脂質過多を招きやすいため適量の主食を摂りましょう。"
        )
    if p_st == "too_high":
        diff = round(p_pct - g["p_max"], 1)
        major_msgs.append(
            f"タンパク質比率が上限を大きく超えています（+{diff}%）。野菜や適量の主食も組み合わせて全体のバランスを整えましょう。"
        )
    if f_st == "too_low":
        diff = round(g["f_min"] - f_pct, 1)
        major_msgs.append(
            f"脂質が大きく下回っています（-{diff}%）。青魚・ナッツ・オリーブ油など良質な脂質も適度に摂りましょう。"
        )

    if major_msgs:
        return {
            "status": "major_deviation",
            "label": "大幅な偏りあり",
            "color": "red",
            "ratios": ratios,
            "nutrient_status": statuses,
            "comment": " ".join(major_msgs[:2]),
        }

    # Mild deviations only
    mild_parts: List[str] = []
    label_map = {"p": "タンパク質", "f": "脂質", "c": "炭水化物"}
    for key in ("p", "f", "c"):
        if statuses[key] == "slightly_high":
            mild_parts.append(f"{label_map[key]}がやや高め（{ratios[key]}%）")
        elif statuses[key] == "slightly_low":
            mild_parts.append(f"{label_map[key]}がやや少なめ（{ratios[key]}%）")

    return {
        "status": "slight_deviation",
        "label": "やや偏り",
        "color": "amber",
        "ratios": ratios,
        "nutrient_status": statuses,
        "comment": f"大きな逸脱はありませんが、{'・'.join(mild_parts)}です。次の食事で少し意識すると適正範囲に収まります。",
    }


def compute_summary(
    storage: StorageBackend,
    period: str,
    date_str: str,
    user_id: str = "default",
) -> Dict[str, Any]:
    try:
        ref_date = datetime.date.fromisoformat(date_str)
    except ValueError:
        ref_date = today_jst()

    settings = storage.get_settings(user_id=user_id)
    bmr = settings["bmr"]
    target = settings["target_calories"]

    if period == "week":
        start_date = ref_date - datetime.timedelta(days=ref_date.weekday())
        end_date = start_date + datetime.timedelta(days=6)
    elif period == "month":
        start_date = ref_date.replace(day=1)
        last_day = calendar.monthrange(ref_date.year, ref_date.month)[1]
        end_date = ref_date.replace(day=last_day)
    else:
        period = "day"
        start_date = ref_date
        end_date = ref_date

    start_iso = f"{start_date.isoformat()}T00:00:00"
    end_iso = f"{end_date.isoformat()}T23:59:59"

    meals = storage.list_meals(start_iso, end_iso, user_id=user_id)

    daily_map: Dict[str, Dict[str, Any]] = {}
    cur = start_date
    while cur <= end_date:
        d_iso = cur.isoformat()
        daily_map[d_iso] = {
            "date": d_iso,
            "label": f"{cur.month}/{cur.day}",
            "calories": 0,
            "protein": 0.0,
            "fat": 0.0,
            "carbs": 0.0,
            "count": 0,
        }
        cur += datetime.timedelta(days=1)

    total_cal = 0
    total_p = 0.0
    total_f = 0.0
    total_c = 0.0

    meal_group_map: Dict[str, Dict[str, Any]] = {
        mt: {
            "meal_type": mt,
            "calories": 0,
            "protein": 0.0,
            "fat": 0.0,
            "carbs": 0.0,
            "count": 0,
            "items": [],
        }
        for mt in MEAL_TYPE_ORDER
    }

    for m in meals:
        d_key = str(m["eaten_at"])[:10]
        cal = int(m["calories"])
        p = float(m["protein"])
        f = float(m["fat"])
        c = float(m["carbs"])
        total_cal += cal
        total_p += p
        total_f += f
        total_c += c
        if d_key in daily_map:
            daily_map[d_key]["calories"] += cal
            daily_map[d_key]["protein"] = round(daily_map[d_key]["protein"] + p, 1)
            daily_map[d_key]["fat"] = round(daily_map[d_key]["fat"] + f, 1)
            daily_map[d_key]["carbs"] = round(daily_map[d_key]["carbs"] + c, 1)
            daily_map[d_key]["count"] += 1

        mt_raw = str(m.get("meal_type", "間食"))
        mt_key = mt_raw if mt_raw in meal_group_map else "間食"
        grp = meal_group_map[mt_key]
        grp["calories"] += cal
        grp["protein"] = round(grp["protein"] + p, 1)
        grp["fat"] = round(grp["fat"] + f, 1)
        grp["carbs"] = round(grp["carbs"] + c, 1)
        grp["count"] += 1
        grp["items"].append(str(m.get("name", "食事")))

    meal_groups = [meal_group_map[mt] for mt in MEAL_TYPE_ORDER]
    active_meal_types = sum(1 for g in meal_groups if g["count"] > 0)

    days_list: List[Dict[str, Any]] = []
    recorded_days = 0
    good_days = 0
    for d_iso in sorted(daily_map.keys()):
        entry = daily_map[d_iso]
        j = judge_day(entry["calories"], bmr, target)
        entry["judgment"] = j
        if entry["count"] > 0:
            recorded_days += 1
            if j["status"] == "good":
                good_days += 1
        days_list.append(entry)

    avg_calories = round(total_cal / recorded_days) if recorded_days > 0 else 0
    day_judgment = (
        judge_day(total_cal, bmr, target, meal_groups=meal_groups, is_day_view=True)
        if period == "day"
        else judge_day(avg_calories, bmr, target)
    )
    pfc_guidelines = normalize_pfc_guidelines(settings)
    pfc_judgment = judge_pfc(
        protein_g=total_p,
        fat_g=total_f,
        carbs_g=total_c,
        guidelines=pfc_guidelines,
        period=period,
        total_calories=total_cal,
        bmr=bmr,
        meal_count=len(meals),
        active_meal_types=active_meal_types,
    )

    return {
        "period": period,
        "date": ref_date.isoformat(),
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "bmr": bmr,
        "target_calories": target,
        "total_calories": total_cal,
        "average_calories": avg_calories,
        "recorded_days": recorded_days,
        "total_days": len(days_list),
        "good_days": good_days,
        "protein": round(total_p, 1),
        "fat": round(total_f, 1),
        "carbs": round(total_c, 1),
        "judgment": day_judgment,
        "pfc_guidelines": pfc_guidelines,
        "pfc_judgment": pfc_judgment,
        "meal_groups": meal_groups,
        "days": days_list,
        "meals": meals,
    }


def _auto_detect_next_meal_type(meal_groups: List[Dict[str, Any]]) -> str:
    counts = {g["meal_type"]: int(g.get("count", 0)) for g in meal_groups}
    hour = now_jst_naive().hour
    if hour < 10 and counts.get("朝食", 0) == 0:
        return "朝食"
    if hour < 15 and counts.get("昼食", 0) == 0:
        return "昼食"
    if 14 <= hour < 17 and counts.get("昼食", 0) > 0 and counts.get("間食", 0) == 0:
        return "間食"
    if counts.get("夕食", 0) == 0:
        return "夕食"
    if counts.get("昼食", 0) == 0:
        return "昼食"
    if counts.get("朝食", 0) == 0:
        return "朝食"
    return "間食"


def compute_meal_suggestion_context(
    storage: StorageBackend,
    date_str: str,
    meal_type: str = "auto",
    user_id: str = "default",
) -> Dict[str, Any]:
    """Gather today's calorie/PFC progress, remaining meal slot allocation, and past 3 days' meals."""
    try:
        ref_date = datetime.date.fromisoformat(date_str)
    except ValueError:
        ref_date = today_jst()

    day_summary = compute_summary(storage, "day", ref_date.isoformat(), user_id=user_id)
    meal_groups = day_summary["meal_groups"]

    target_mt = meal_type.strip()
    if target_mt not in MEAL_TYPE_ORDER:
        target_mt = _auto_detect_next_meal_type(meal_groups)

    bmr = int(day_summary["bmr"])
    effective_target = max(int(day_summary["target_calories"]), bmr)
    today_cal = int(day_summary["total_calories"])
    remaining_cal = max(0, effective_target - today_cal)

    counts = {g["meal_type"]: int(g.get("count", 0)) for g in meal_groups}
    if target_mt == "間食":
        target_meal_cal = min(remaining_cal, 250) if remaining_cal > 0 else 150
    else:
        unrecorded_main = sum(1 for mt in ("朝食", "昼食", "夕食") if counts.get(mt, 0) == 0)
        if counts.get(target_mt, 0) > 0:
            # Target slot already has entries; treat remaining slots + 1
            remaining_slots = max(1, unrecorded_main + 1)
        else:
            remaining_slots = max(1, unrecorded_main)
        target_meal_cal = round(remaining_cal / remaining_slots) if remaining_cal > 0 else 350

    start_3d = ref_date - datetime.timedelta(days=2)
    meals_3d = storage.list_meals(
        f"{start_3d.isoformat()}T00:00:00",
        f"{ref_date.isoformat()}T23:59:59",
        user_id=user_id,
    )
    recent_meals = [
        {
            "date": str(m.get("eaten_at", ""))[:10],
            "meal_type": str(m.get("meal_type", "")),
            "name": str(m.get("name", "")),
            "calories": int(m.get("calories", 0)),
        }
        for m in meals_3d
    ]

    pfc_j = day_summary["pfc_judgment"]
    return {
        "date": ref_date.isoformat(),
        "meal_type": target_mt,
        "bmr": bmr,
        "target_calories": effective_target,
        "today_calories": today_cal,
        "remaining_calories": remaining_cal,
        "target_meal_calories": target_meal_cal,
        "pfc_guidelines": day_summary["pfc_guidelines"],
        "pfc_ratios": pfc_j.get("ratios", {"p": 0.0, "f": 0.0, "c": 0.0}),
        "pfc_comment": pfc_j.get("comment", ""),
        "recent_meals": recent_meals,
    }


def _sign_session(payload: Dict[str, Any], secret: str) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_session(token: str, secret: str) -> Optional[Dict[str, Any]]:
    if not token or not secret or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def verify_google_id_token(id_token: str, expected_client_id: str) -> Optional[Dict[str, str]]:
    """Verify Google Identity Services ID token via Google's tokeninfo endpoint."""
    if not id_token or not expected_client_id:
        return None
    url = f"https://oauth2.googleapis.com/tokeninfo?id_token={urllib.parse.quote(id_token)}"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as err:
        print(f"[Auth] Google tokeninfo verification error: {type(err).__name__}", file=sys.stderr)
        return None

    if info.get("aud") != expected_client_id:
        print("[Auth] Google token aud mismatch.", file=sys.stderr)
        return None
    if info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return None
    if str(info.get("email_verified", "")).lower() != "true":
        return None
    sub = str(info.get("sub", "")).strip()
    email = str(info.get("email", "")).strip().lower()
    if not sub or not email:
        return None
    return {
        "uid": f"google_{sub}",
        "email": email,
        "name": str(info.get("name") or email.split("@")[0]),
    }


class CalSnapHandler(BaseHTTPRequestHandler):
    storage: StorageBackend
    passcode: str = ""
    google_client_id: str = ""
    allowed_emails: Set[str] = set()
    session_secret: str = ""

    def log_message(self, format: str, *args: Any) -> None:
        # Log server/API errors (>=500) to stderr while keeping normal traffic quiet
        if len(args) >= 2 and str(args[1]).startswith("5"):
            sys.stderr.write(f"[HTTP] {self.command} {self.path} -> {args[1]}\n")

    def _is_https(self) -> bool:
        proto = self.headers.get("X-Forwarded-Proto", "").strip().lower()
        return proto == "https" or bool(os.environ.get("K_SERVICE"))

    def _build_session_cookie(self, token: str, max_age: int) -> str:
        parts = [
            f"cal_snap_session={token}",
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            f"Max-Age={max_age}",
        ]
        if self._is_https():
            parts.append("Secure")
        return "; ".join(parts)

    def _auth_mode(self) -> str:
        if self.google_client_id:
            return "google"
        if self.passcode:
            return "passcode"
        return "none"

    def _current_user(self) -> Optional[Dict[str, Any]]:
        mode = self._auth_mode()
        if mode == "none":
            return {"uid": "default", "email": "", "name": "ローカルユーザー"}
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return None
        token = None
        for part in raw_cookie.split(";"):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip() == "cal_snap_session":
                    token = v.strip().strip('"')
                    break
        if not token:
            return None
        session = _verify_session(token, self.session_secret)
        if session is None:
            return None
        if mode == "google" and not str(session.get("uid", "")).startswith("google_"):
            return None
        return session

    def _require_user(self) -> Optional[Dict[str, Any]]:
        user = self._current_user()
        if user is not None:
            return user
        self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Authentication required"})
        return None

    def _enrich_settings(self, raw_settings: Dict[str, Any]) -> Dict[str, Any]:
        enriched = dict(raw_settings)
        suggest_mdl, _ = resolve_suggest_model_and_location()
        enriched["vertex_ai_available"] = is_vertex_ai_configured()
        enriched["ai_model"] = os.environ.get("VERTEX_AI_MODEL", DEFAULT_VERTEX_MODEL).strip() or DEFAULT_VERTEX_MODEL
        enriched["suggest_model"] = suggest_mdl
        enriched["pfc_presets"] = PFC_PRESETS
        return enriched

    def _send_security_headers(self, include_csp: bool = False) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "geolocation=(), microphone=()")
        if include_csp:
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; "
                "script-src 'self' https://accounts.google.com; "
                "style-src 'self' 'unsafe-inline' https://accounts.google.com; "
                "img-src 'self' data: https://*.googleusercontent.com; "
                "connect-src 'self' https://accounts.google.com; "
                "frame-src https://accounts.google.com; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self'",
            )

    def _verify_same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        origin_clean = origin.strip()
        if not origin_clean or origin_clean.lower() == "null":
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid request origin"})
            return False
        parsed_origin = urllib.parse.urlparse(origin_clean)
        expected_host = (
            self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ""
        ).split(",")[0].strip().lower()
        if not expected_host or parsed_origin.netloc.lower() != expected_host:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin request rejected"})
            return False
        return True

    def _parse_finite_float(self, val: Any, default: float) -> Optional[float]:
        if val is None or isinstance(val, bool):
            return default if val is None else None
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(num):
            return None
        return num

    def _send_json(self, status: int, data: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers(include_csp=False)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > MAX_JSON_BODY_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "リクエストサイズが大きすぎます（上限5MB）"},
            )
            return None
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def _serve_file(self, file_path: Path) -> None:
        if not file_path.exists() or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        ctype, _ = mimetypes.guess_type(str(file_path))
        if not ctype:
            ctype = "application/octet-stream"
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header(
            "Content-Type",
            f"{ctype}; charset=utf-8"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml")
            else ctype,
        )
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers(include_csp=ctype == "text/html")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/healthz":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if path == "/api/auth/status":
            mode = self._auth_mode()
            user = self._current_user()
            self._send_json(HTTPStatus.OK, {
                "auth_mode": mode,
                "auth_required": mode != "none",
                "authenticated": user is not None,
                "google_client_id": self.google_client_id if mode == "google" else "",
                "user": {
                    "uid": user["uid"],
                    "email": user.get("email", ""),
                    "name": user.get("name", ""),
                } if user else None,
            })
            return

        if path == "/api/settings":
            user = self._require_user()
            if not user:
                return
            raw_settings = self.storage.get_settings(user_id=user["uid"])
            self._send_json(HTTPStatus.OK, self._enrich_settings(raw_settings))
            return

        if path == "/api/summary":
            user = self._require_user()
            if not user:
                return
            period = qs.get("period", ["day"])[0]
            date_str = qs.get("date", [today_jst().isoformat()])[0]
            summary = compute_summary(self.storage, period, date_str, user_id=user["uid"])
            self._send_json(HTTPStatus.OK, summary)
            return

        if path == "/api/meals":
            user = self._require_user()
            if not user:
                return
            start = qs.get("start", [""])[0]
            end = qs.get("end", [""])[0]
            start_iso = f"{start}T00:00:00" if start else None
            end_iso = f"{end}T23:59:59" if end else None
            meals = self.storage.list_meals(start_iso, end_iso, user_id=user["uid"])
            self._send_json(HTTPStatus.OK, {"meals": meals})
            return

        if path.startswith("/api/images/"):
            user = self._require_user()
            if not user:
                return
            blob_name = path[len("/api/images/"):]
            img = self.storage.read_image(blob_name, user_id=user["uid"])
            if img is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data, mime = img
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=86400")
            self._send_security_headers(include_csp=False)
            self.end_headers()
            self.wfile.write(data)
            return

        # Serve static frontend
        if path == "/":
            self._serve_file(PUBLIC_DIR / "index.html")
            return
        rel_static = path.lstrip("/")
        safe_static = (PUBLIC_DIR / rel_static).resolve()
        if PUBLIC_DIR.resolve() in safe_static.parents:
            self._serve_file(safe_static)
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if not self._verify_same_origin():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._read_json_body()
        if body is None:
            return

        if path == "/api/auth/google":
            if not self.google_client_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Google Sign-In is not configured"})
                return
            id_token = str(body.get("id_token", "")).strip()
            user_info = verify_google_id_token(id_token, self.google_client_id)
            if user_info is None:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Googleアカウントの認証に失敗しました"})
                return
            if self.allowed_emails and user_info["email"] not in self.allowed_emails:
                print(f"[Auth] Rejected non-whitelisted email: {user_info['email']}", file=sys.stderr)
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "このアカウントは利用許可リストに含まれていません"})
                return
            session_payload = {
                "uid": user_info["uid"],
                "email": user_info["email"],
                "name": user_info["name"],
                "exp": int(time.time()) + 2592000,
            }
            token = _sign_session(session_payload, self.session_secret)
            cookie_val = self._build_session_cookie(token, max_age=2592000)
            self._send_json(HTTPStatus.OK, {"authenticated": True, "user": user_info}, {"Set-Cookie": cookie_val})
            return

        if path == "/api/auth/login":
            if not self.passcode:
                self._send_json(HTTPStatus.OK, {"authenticated": True})
                return
            attempt = str(body.get("passcode", ""))
            if hmac.compare_digest(attempt, self.passcode):
                session_payload = {
                    "uid": "default",
                    "email": "",
                    "name": "オーナー",
                    "exp": int(time.time()) + 2592000,
                }
                token = _sign_session(session_payload, self.session_secret)
                cookie_val = self._build_session_cookie(token, max_age=2592000)
                self._send_json(HTTPStatus.OK, {"authenticated": True}, {"Set-Cookie": cookie_val})
            else:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "パスコードが違います"})
            return

        if path == "/api/auth/logout":
            cookie_val = self._build_session_cookie("", max_age=0)
            self._send_json(
                HTTPStatus.OK,
                {"authenticated": False},
                {"Set-Cookie": cookie_val},
            )
            return

        user = self._require_user()
        if not user:
            return

        if path == "/api/estimate":
            query = str(body.get("query", "")).strip()
            portion = str(body.get("portion", "normal"))
            image_data_url = str(body.get("image_data_url", ""))
            filename = str(body.get("filename", ""))
            color_profile = body.get("color_profile")
            force_local = bool(body.get("force_local", False))
            force_ai = bool(body.get("force_ai", False))

            settings = self.storage.get_settings(user_id=user["uid"])
            use_ai = bool(settings.get("use_ai", False))

            ai_attempted_and_failed = False
            if (force_ai or use_ai) and not force_local:
                ai_res = estimate_with_vertex_ai(
                    query=query,
                    image_data_url=image_data_url,
                    portion=portion,
                )
                if ai_res is not None:
                    self._send_json(HTTPStatus.OK, ai_res)
                    return
                if force_ai:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {
                            "error": (
                                "Vertex AIでの高精度推定を実行できませんでした。"
                                "GCP認証・Vertex AI API有効化・権限（roles/aiplatform.user）を確認してください。"
                            )
                        },
                    )
                    return
                ai_attempted_and_failed = True

            if image_data_url or color_profile:
                res = estimate_from_image_heuristic(
                    filename=filename,
                    hint_text=query,
                    color_profile=color_profile if isinstance(color_profile, dict) else None,
                    portion=portion,
                )
            else:
                res = estimate_from_text(query, portion=portion)

            if ai_attempted_and_failed:
                res["note"] = f"{res.get('note', '')}（※Vertex AI未接続のためローカル概算へ切り替えました）"

            self._send_json(HTTPStatus.OK, res)
            return

        if path == "/api/suggest-meals":
            date_str = str(body.get("date", "")).strip() or today_jst().isoformat()
            meal_type = str(body.get("meal_type", "auto")).strip()
            request_text = str(body.get("query", "")).strip()
            image_data_url = str(body.get("image_data_url", ""))

            ctx = compute_meal_suggestion_context(
                self.storage,
                date_str=date_str,
                meal_type=meal_type,
                user_id=user["uid"],
            )
            ai_res = suggest_meals_with_vertex_ai(
                context=ctx,
                request_text=request_text,
                image_data_url=image_data_url,
            )
            if ai_res is None:
                self._send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {
                        "error": (
                            "Vertex AIによる献立提案を実行できませんでした。"
                            "GCP認証・Vertex AI API有効化・権限（roles/aiplatform.user）を確認してください。"
                        )
                    },
                )
                return

            self._send_json(
                HTTPStatus.OK,
                {
                    "date": ctx["date"],
                    "meal_type": ctx["meal_type"],
                    "target_meal_calories": ctx["target_meal_calories"],
                    "remaining_calories": ctx["remaining_calories"],
                    "model": ai_res["model"],
                    "summary": ai_res["summary"],
                    "suggestions": ai_res["suggestions"],
                },
            )
            return

        if path == "/api/meals":
            cal_f = self._parse_finite_float(body.get("calories", 0), 0.0)
            p_f = self._parse_finite_float(body.get("protein", 0), 0.0)
            f_f = self._parse_finite_float(body.get("fat", 0), 0.0)
            c_f = self._parse_finite_float(body.get("carbs", 0), 0.0)
            if None in (cal_f, p_f, f_f, c_f):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "カロリー・PFCの数値が不正です"})
                return

            eaten_at = str(body.get("eaten_at", "")).strip()
            if not eaten_at:
                eaten_at = now_jst_naive().isoformat(timespec="minutes")
            meal_data = {
                "name": str(body.get("name", "")).strip() or "食事",
                "eaten_at": eaten_at,
                "meal_type": str(body.get("meal_type", "昼食")),
                "calories": max(0, int(round(cal_f))),
                "protein": max(0.0, round(p_f, 1)),
                "fat": max(0.0, round(f_f, 1)),
                "carbs": max(0.0, round(c_f, 1)),
                "source": str(body.get("source", "dictionary")),
                "memo": str(body.get("memo", "")),
            }
            image_data_url = str(body.get("image_data_url", ""))
            created = self.storage.create_meal(meal_data, image_data_url=image_data_url, user_id=user["uid"])
            self._send_json(HTTPStatus.CREATED, {"meal": created})
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_PUT(self) -> None:
        if not self._verify_same_origin():
            return
        user = self._require_user()
        if not user:
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._read_json_body()
        if body is None:
            return

        if path == "/api/settings":
            bmr_f = self._parse_finite_float(body.get("bmr", 1500), 1500.0)
            target_f = self._parse_finite_float(body.get("target_calories", 1800), 1800.0)
            if bmr_f is None or target_f is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "BMRまたは目標カロリーの数値が不正です"})
                return
            bmr = max(500, min(5000, int(round(bmr_f))))
            target_calories = max(500, min(6000, int(round(target_f))))
            use_ai = bool(body.get("use_ai", False))
            pfc_keys = ("pfc_preset", "p_min", "p_max", "f_min", "f_max", "c_min", "c_max")
            pfc_payload = {k: body[k] for k in pfc_keys if k in body} or None
            res = self.storage.update_settings(
                bmr=bmr,
                target_calories=target_calories,
                use_ai=use_ai,
                pfc_guidelines=pfc_payload,
                user_id=user["uid"],
            )
            self._send_json(HTTPStatus.OK, self._enrich_settings(res))
            return

        if path.startswith("/api/meals/"):
            for num_key in ("calories", "protein", "fat", "carbs"):
                if num_key in body and self._parse_finite_float(body[num_key], 0.0) is None:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "カロリー・PFCの数値が不正です"})
                    return
            meal_id = path[len("/api/meals/"):]
            updated = self.storage.update_meal(meal_id, body, user_id=user["uid"])
            if updated is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Meal not found"})
                return
            self._send_json(HTTPStatus.OK, {"meal": updated})
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_DELETE(self) -> None:
        if not self._verify_same_origin():
            return
        user = self._require_user()
        if not user:
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/meals/"):
            meal_id = path[len("/api/meals/"):]
            deleted = self.storage.delete_meal(meal_id, user_id=user["uid"])
            if not deleted:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Meal not found"})
                return
            self._send_json(HTTPStatus.OK, {"deleted": meal_id})
            return

        self.send_error(HTTPStatus.NOT_FOUND)


# Backward-compatible alias
DietHandler = CalSnapHandler


def run_server(host: str = "0.0.0.0", port: int = 8080) -> None:
    storage_backend = create_storage(BASE_DIR)
    passcode_val = os.environ.get("APP_PASSCODE", "").strip()
    google_cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    raw_allowed = os.environ.get("ALLOWED_EMAILS", "").strip()
    allowed_set = {e.strip().lower() for e in raw_allowed.split(",") if e.strip()}

    is_prod = (
        os.environ.get("STORAGE_BACKEND", "sqlite").strip().lower() == "gcp"
        or bool(os.environ.get("K_SERVICE"))
    )
    auth_enabled = bool(google_cid or passcode_val)
    secret_val = resolve_session_secret(
        env_secret=os.environ.get("SESSION_SECRET", ""),
        auth_enabled=auth_enabled,
        is_production=is_prod,
    )

    class ConfiguredHandler(CalSnapHandler):
        pass

    ConfiguredHandler.storage = storage_backend
    ConfiguredHandler.passcode = passcode_val
    ConfiguredHandler.google_client_id = google_cid
    ConfiguredHandler.allowed_emails = allowed_set
    ConfiguredHandler.session_secret = secret_val

    server = ThreadingHTTPServer((host, port), ConfiguredHandler)
    print(f"CalSnap (かるスナップ) running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.server_close()


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    run_server(host=host, port=port)
