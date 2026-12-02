import base64
import datetime
import math
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


JST = datetime.timezone(datetime.timedelta(hours=9), name="JST")

PFC_PRESETS: Dict[str, Dict[str, Any]] = {
    "standard": {
        "label": "標準（厚労省基準）",
        "p_min": 13,
        "p_max": 20,
        "f_min": 20,
        "f_max": 30,
        "c_min": 50,
        "c_max": 65,
    },
    "diet": {
        "label": "減量・引き締め",
        "p_min": 20,
        "p_max": 30,
        "f_min": 15,
        "f_max": 25,
        "c_min": 45,
        "c_max": 55,
    },
    "muscle": {
        "label": "筋力維持・増量",
        "p_min": 25,
        "p_max": 35,
        "f_min": 15,
        "f_max": 25,
        "c_min": 45,
        "c_max": 55,
    },
    "low_carb": {
        "label": "ゆる糖質オフ",
        "p_min": 20,
        "p_max": 30,
        "f_min": 30,
        "f_max": 40,
        "c_min": 30,
        "c_max": 45,
    },
}


def normalize_pfc_guidelines(
    raw: Optional[Dict[str, Any]] = None,
    fallback: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    base = dict(PFC_PRESETS["standard"])
    base["pfc_preset"] = "standard"
    if fallback:
        for k in ("pfc_preset", "p_min", "p_max", "f_min", "f_max", "c_min", "c_max"):
            if k in fallback and fallback[k] is not None:
                base[k] = fallback[k]

    if not raw:
        preset_key = str(base.get("pfc_preset", "standard"))
        if preset_key not in PFC_PRESETS and preset_key != "custom":
            preset_key = "standard"
        base["pfc_preset"] = preset_key
        base["pfc_preset_label"] = PFC_PRESETS[preset_key]["label"] if preset_key in PFC_PRESETS else "カスタム"
        return base

    preset_req = str(raw.get("pfc_preset", base.get("pfc_preset", "standard"))).strip()
    if preset_req not in PFC_PRESETS and preset_req != "custom":
        preset_req = "standard"

    # Start from requested preset defaults if a named preset is passed without explicit bounds
    template = PFC_PRESETS.get(preset_req, base)

    def _clamp(val: Any, default_val: int) -> int:
        try:
            num = float(val)
            if not math.isfinite(num):
                return default_val
            return max(5, min(85, int(round(num))))
        except (TypeError, ValueError):
            return default_val

    p_min = _clamp(raw.get("p_min", template["p_min"]), template["p_min"])
    p_max = max(p_min, _clamp(raw.get("p_max", template["p_max"]), template["p_max"]))
    f_min = _clamp(raw.get("f_min", template["f_min"]), template["f_min"])
    f_max = max(f_min, _clamp(raw.get("f_max", template["f_max"]), template["f_max"]))
    c_min = _clamp(raw.get("c_min", template["c_min"]), template["c_min"])
    c_max = max(c_min, _clamp(raw.get("c_max", template["c_max"]), template["c_max"]))

    # Detect whether values match a known preset
    matched_preset = "custom"
    if preset_req in PFC_PRESETS:
        pr = PFC_PRESETS[preset_req]
        if (
            (p_min, p_max, f_min, f_max, c_min, c_max)
            == (pr["p_min"], pr["p_max"], pr["f_min"], pr["f_max"], pr["c_min"], pr["c_max"])
        ):
            matched_preset = preset_req
    if matched_preset == "custom":
        for k, pr in PFC_PRESETS.items():
            if (
                (p_min, p_max, f_min, f_max, c_min, c_max)
                == (pr["p_min"], pr["p_max"], pr["f_min"], pr["f_max"], pr["c_min"], pr["c_max"])
            ):
                matched_preset = k
                break

    return {
        "pfc_preset": matched_preset,
        "pfc_preset_label": PFC_PRESETS[matched_preset]["label"] if matched_preset in PFC_PRESETS else "カスタム",
        "p_min": p_min,
        "p_max": p_max,
        "f_min": f_min,
        "f_max": f_max,
        "c_min": c_min,
        "c_max": c_max,
    }


def now_jst_naive() -> datetime.datetime:
    """Current local time in Japan Standard Time (naive ISO-compatible)."""
    return datetime.datetime.now(JST).replace(tzinfo=None)


class StorageBackend:
    def get_settings(self, user_id: str = "default") -> Dict[str, Any]:
        raise NotImplementedError

    def update_settings(
        self,
        bmr: int,
        target_calories: int,
        use_ai: bool,
        pfc_guidelines: Optional[Dict[str, Any]] = None,
        user_id: str = "default",
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def list_meals(
        self,
        start_iso: Optional[str] = None,
        end_iso: Optional[str] = None,
        user_id: str = "default",
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def create_meal(
        self,
        meal_data: Dict[str, Any],
        image_data_url: str = "",
        user_id: str = "default",
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def update_meal(
        self,
        meal_id: str,
        updates: Dict[str, Any],
        user_id: str = "default",
    ) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def delete_meal(self, meal_id: str, user_id: str = "default") -> bool:
        raise NotImplementedError

    def read_image(self, blob_name: str, user_id: str = "default") -> Optional[Tuple[bytes, str]]:
        raise NotImplementedError


def _decode_data_url(data_url: str) -> Optional[Tuple[bytes, str, str]]:
    if not data_url or "," not in data_url:
        return None
    header, b64_data = data_url.split(",", 1)
    ext = ".jpg"
    mime = "image/jpeg"
    if "image/png" in header:
        ext = ".png"
        mime = "image/png"
    elif "image/webp" in header:
        ext = ".webp"
        mime = "image/webp"
    try:
        raw = base64.b64decode(b64_data)
    except Exception:
        return None
    if len(raw) > 2 * 1024 * 1024:
        return None
    return raw, ext, mime


class SQLiteStorage(StorageBackend):
    def __init__(self, db_path: Path, upload_dir: Path) -> None:
        self.db_path = db_path
        self.upload_dir = upload_dir
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id TEXT PRIMARY KEY,
                    bmr INTEGER NOT NULL DEFAULT 1500,
                    target_calories INTEGER NOT NULL DEFAULT 1800,
                    use_ai INTEGER NOT NULL DEFAULT 0,
                    pfc_preset TEXT NOT NULL DEFAULT 'standard',
                    p_min INTEGER NOT NULL DEFAULT 13,
                    p_max INTEGER NOT NULL DEFAULT 20,
                    f_min INTEGER NOT NULL DEFAULT 20,
                    f_max INTEGER NOT NULL DEFAULT 30,
                    c_min INTEGER NOT NULL DEFAULT 50,
                    c_max INTEGER NOT NULL DEFAULT 65,
                    updated_at TEXT NOT NULL
                )
                """
            )
            setting_cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_settings)").fetchall()}
            pfc_migrations = [
                ("pfc_preset", "TEXT NOT NULL DEFAULT 'standard'"),
                ("p_min", "INTEGER NOT NULL DEFAULT 13"),
                ("p_max", "INTEGER NOT NULL DEFAULT 20"),
                ("f_min", "INTEGER NOT NULL DEFAULT 20"),
                ("f_max", "INTEGER NOT NULL DEFAULT 30"),
                ("c_min", "INTEGER NOT NULL DEFAULT 50"),
                ("c_max", "INTEGER NOT NULL DEFAULT 65"),
            ]
            for col_name, col_def in pfc_migrations:
                if col_name not in setting_cols:
                    conn.execute(f"ALTER TABLE user_settings ADD COLUMN {col_name} {col_def}")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS meals (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT 'default',
                    name TEXT NOT NULL,
                    eaten_at TEXT NOT NULL,
                    meal_type TEXT NOT NULL DEFAULT '昼食',
                    calories INTEGER NOT NULL,
                    protein REAL NOT NULL DEFAULT 0,
                    fat REAL NOT NULL DEFAULT 0,
                    carbs REAL NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'dictionary',
                    image_path TEXT NOT NULL DEFAULT '',
                    memo TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(meals)").fetchall()]
            if "user_id" not in cols:
                conn.execute("ALTER TABLE meals ADD COLUMN user_id TEXT NOT NULL DEFAULT 'default'")

            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_meals_user_eaten ON meals (user_id, eaten_at)"
            )
            conn.commit()

    def _ensure_user_settings(self, conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM user_settings WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row is not None:
            return row
        now = now_jst_naive().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO user_settings (user_id, bmr, target_calories, use_ai, updated_at)
            VALUES (?, 1500, 1800, 0, ?)
            """,
            (user_id, now),
        )
        conn.commit()
        return conn.execute(
            "SELECT * FROM user_settings WHERE user_id = ?", (user_id,)
        ).fetchone()

    def get_settings(self, user_id: str = "default") -> Dict[str, Any]:
        with self._conn() as conn:
            row = self._ensure_user_settings(conn, user_id)
        row_dict = dict(row)
        pfc = normalize_pfc_guidelines(row_dict)
        return {
            "bmr": int(row_dict["bmr"]),
            "target_calories": int(row_dict["target_calories"]),
            "use_ai": bool(row_dict["use_ai"]),
            **pfc,
        }

    def update_settings(
        self,
        bmr: int,
        target_calories: int,
        use_ai: bool,
        pfc_guidelines: Optional[Dict[str, Any]] = None,
        user_id: str = "default",
    ) -> Dict[str, Any]:
        now = now_jst_naive().isoformat(timespec="seconds")
        use_ai_int = 1 if use_ai else 0
        with self._conn() as conn:
            existing = dict(self._ensure_user_settings(conn, user_id))
            pfc = normalize_pfc_guidelines(pfc_guidelines, fallback=existing)
            conn.execute(
                """
                UPDATE user_settings
                SET bmr = ?, target_calories = ?, use_ai = ?,
                    pfc_preset = ?, p_min = ?, p_max = ?, f_min = ?, f_max = ?, c_min = ?, c_max = ?,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (
                    bmr,
                    target_calories,
                    use_ai_int,
                    pfc["pfc_preset"],
                    pfc["p_min"],
                    pfc["p_max"],
                    pfc["f_min"],
                    pfc["f_max"],
                    pfc["c_min"],
                    pfc["c_max"],
                    now,
                    user_id,
                ),
            )
            conn.commit()
        return self.get_settings(user_id)

    def list_meals(
        self,
        start_iso: Optional[str] = None,
        end_iso: Optional[str] = None,
        user_id: str = "default",
    ) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            if start_iso and end_iso:
                rows = conn.execute(
                    "SELECT * FROM meals WHERE user_id = ? AND eaten_at >= ? AND eaten_at <= ? ORDER BY eaten_at ASC",
                    (user_id, start_iso, end_iso),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM meals WHERE user_id = ? ORDER BY eaten_at DESC LIMIT 100",
                    (user_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def create_meal(
        self,
        meal_data: Dict[str, Any],
        image_data_url: str = "",
        user_id: str = "default",
    ) -> Dict[str, Any]:
        meal_id = uuid.uuid4().hex[:12]
        created_at = now_jst_naive().isoformat(timespec="seconds")
        image_path = ""
        decoded = _decode_data_url(image_data_url)
        if decoded is not None:
            raw, ext, _ = decoded
            user_dir = self.upload_dir / Path(user_id).name
            user_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{meal_id}{ext}"
            (user_dir / filename).write_bytes(raw)
            image_path = f"/api/images/{filename}"

        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO meals (id, user_id, name, eaten_at, meal_type, calories, protein, fat, carbs, source, image_path, memo, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    meal_id,
                    user_id,
                    meal_data["name"],
                    meal_data["eaten_at"],
                    meal_data["meal_type"],
                    meal_data["calories"],
                    meal_data["protein"],
                    meal_data["fat"],
                    meal_data["carbs"],
                    meal_data["source"],
                    image_path,
                    meal_data["memo"],
                    created_at,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM meals WHERE id = ?", (meal_id,)).fetchone()
        return dict(row)

    def update_meal(
        self,
        meal_id: str,
        updates: Dict[str, Any],
        user_id: str = "default",
    ) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM meals WHERE id = ? AND user_id = ?", (meal_id, user_id)
            ).fetchone()
            if existing is None:
                return None
            name = str(updates.get("name", existing["name"])).strip() or existing["name"]
            eaten_at = str(updates.get("eaten_at", existing["eaten_at"])).strip() or existing["eaten_at"]
            meal_type = str(updates.get("meal_type", existing["meal_type"]))
            calories = max(0, int(round(float(updates.get("calories", existing["calories"])))))
            protein = max(0.0, round(float(updates.get("protein", existing["protein"])), 1))
            fat = max(0.0, round(float(updates.get("fat", existing["fat"])), 1))
            carbs = max(0.0, round(float(updates.get("carbs", existing["carbs"])), 1))
            memo = str(updates.get("memo", existing["memo"]))
            conn.execute(
                """
                UPDATE meals
                SET name = ?, eaten_at = ?, meal_type = ?, calories = ?, protein = ?, fat = ?, carbs = ?, memo = ?
                WHERE id = ? AND user_id = ?
                """,
                (name, eaten_at, meal_type, calories, protein, fat, carbs, memo, meal_id, user_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM meals WHERE id = ? AND user_id = ?", (meal_id, user_id)
            ).fetchone()
        return dict(row)

    def delete_meal(self, meal_id: str, user_id: str = "default") -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT image_path FROM meals WHERE id = ? AND user_id = ?", (meal_id, user_id)
            ).fetchone()
            if row is None:
                return False
            img_path = row["image_path"]
            conn.execute("DELETE FROM meals WHERE id = ? AND user_id = ?", (meal_id, user_id))
            conn.commit()
        if img_path and img_path.startswith("/api/images/"):
            fname = Path(img_path[len("/api/images/"):]).name
            user_dir = (self.upload_dir / Path(user_id).name).resolve()
            f = (user_dir / fname).resolve()
            if user_dir in f.parents and f.exists():
                f.unlink()
        return True

    def read_image(self, blob_name: str, user_id: str = "default") -> Optional[Tuple[bytes, str]]:
        user_dir = (self.upload_dir / Path(user_id).name).resolve()
        safe = (user_dir / Path(blob_name).name).resolve()
        if user_dir not in safe.parents or not safe.exists():
            return None
        ext = safe.suffix.lower()
        mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        return safe.read_bytes(), mime


class FirestoreGCSStorage(StorageBackend):
    """
    GCP Native Backend (Multi-user isolated):
    - Firestore: cal_snap_users/{user_id} (settings) & cal_snap_users/{user_id}/meals/{meal_id}
    - Cloud Storage: meals/{user_id}/{meal_id}.jpg
    """

    def __init__(self, project_id: Optional[str], bucket_name: str) -> None:
        from google.cloud import firestore, storage  # type: ignore

        self._firestore_mod = firestore
        self.db = firestore.Client(project=project_id) if project_id else firestore.Client()
        self.gcs_client = storage.Client(project=project_id) if project_id else storage.Client()
        self.bucket = self.gcs_client.bucket(bucket_name) if bucket_name else None
        self.users_col = self.db.collection("cal_snap_users")

    def _user_doc_ref(self, user_id: str):
        return self.users_col.document(user_id)

    def _meals_col(self, user_id: str):
        return self._user_doc_ref(user_id).collection("meals")

    def _ensure_settings_doc(self, user_id: str) -> Dict[str, Any]:
        ref = self._user_doc_ref(user_id)
        snap = ref.get()
        if snap.exists:
            return snap.to_dict() or {}
        pfc = normalize_pfc_guidelines()
        default_doc = {
            "bmr": 1500,
            "target_calories": 1800,
            "use_ai": False,
            "pfc_preset": pfc["pfc_preset"],
            "p_min": pfc["p_min"],
            "p_max": pfc["p_max"],
            "f_min": pfc["f_min"],
            "f_max": pfc["f_max"],
            "c_min": pfc["c_min"],
            "c_max": pfc["c_max"],
            "updated_at": now_jst_naive().isoformat(timespec="seconds"),
        }
        ref.set(default_doc)
        return default_doc

    def get_settings(self, user_id: str = "default") -> Dict[str, Any]:
        doc = self._ensure_settings_doc(user_id)
        pfc = normalize_pfc_guidelines(doc)
        return {
            "bmr": int(doc.get("bmr", 1500)),
            "target_calories": int(doc.get("target_calories", 1800)),
            "use_ai": bool(doc.get("use_ai", False)),
            **pfc,
        }

    def update_settings(
        self,
        bmr: int,
        target_calories: int,
        use_ai: bool,
        pfc_guidelines: Optional[Dict[str, Any]] = None,
        user_id: str = "default",
    ) -> Dict[str, Any]:
        existing = self._ensure_settings_doc(user_id)
        pfc = normalize_pfc_guidelines(pfc_guidelines, fallback=existing)
        updates: Dict[str, Any] = {
            "bmr": bmr,
            "target_calories": target_calories,
            "use_ai": bool(use_ai),
            "pfc_preset": pfc["pfc_preset"],
            "p_min": pfc["p_min"],
            "p_max": pfc["p_max"],
            "f_min": pfc["f_min"],
            "f_max": pfc["f_max"],
            "c_min": pfc["c_min"],
            "c_max": pfc["c_max"],
            "gemini_api_key": self._firestore_mod.DELETE_FIELD,
            "updated_at": now_jst_naive().isoformat(timespec="seconds"),
        }
        self._user_doc_ref(user_id).update(updates)
        return self.get_settings(user_id)

    def list_meals(
        self,
        start_iso: Optional[str] = None,
        end_iso: Optional[str] = None,
        user_id: str = "default",
    ) -> List[Dict[str, Any]]:
        from google.cloud.firestore_v1.base_query import FieldFilter  # type: ignore

        col = self._meals_col(user_id)
        if start_iso and end_iso:
            query = (
                col
                .where(filter=FieldFilter("eaten_at", ">=", start_iso))
                .where(filter=FieldFilter("eaten_at", "<=", end_iso))
                .order_by("eaten_at")
            )
            return [d.to_dict() for d in query.stream()]
        docs = col.order_by("eaten_at", direction="DESCENDING").limit(100).stream()
        return [d.to_dict() for d in docs]

    def create_meal(
        self,
        meal_data: Dict[str, Any],
        image_data_url: str = "",
        user_id: str = "default",
    ) -> Dict[str, Any]:
        meal_id = uuid.uuid4().hex[:12]
        created_at = now_jst_naive().isoformat(timespec="seconds")
        image_path = ""

        decoded = _decode_data_url(image_data_url)
        if decoded is not None and self.bucket is not None:
            raw, ext, mime = decoded
            blob_name = f"{meal_id}{ext}"
            blob = self.bucket.blob(f"meals/{user_id}/{blob_name}")
            blob.upload_from_string(raw, content_type=mime)
            image_path = f"/api/images/{blob_name}"

        doc = {
            "id": meal_id,
            "user_id": user_id,
            "name": meal_data["name"],
            "eaten_at": meal_data["eaten_at"],
            "meal_type": meal_data["meal_type"],
            "calories": meal_data["calories"],
            "protein": meal_data["protein"],
            "fat": meal_data["fat"],
            "carbs": meal_data["carbs"],
            "source": meal_data["source"],
            "image_path": image_path,
            "memo": meal_data["memo"],
            "created_at": created_at,
        }
        self._meals_col(user_id).document(meal_id).set(doc)
        return doc

    def update_meal(
        self,
        meal_id: str,
        updates: Dict[str, Any],
        user_id: str = "default",
    ) -> Optional[Dict[str, Any]]:
        ref = self._meals_col(user_id).document(meal_id)
        snap = ref.get()
        if not snap.exists:
            return None
        existing = snap.to_dict() or {}
        new_data = {
            "name": str(updates.get("name", existing.get("name", ""))).strip() or existing.get("name", "食事"),
            "eaten_at": str(updates.get("eaten_at", existing.get("eaten_at", ""))).strip() or existing.get("eaten_at", ""),
            "meal_type": str(updates.get("meal_type", existing.get("meal_type", "昼食"))),
            "calories": max(0, int(round(float(updates.get("calories", existing.get("calories", 0)))))),
            "protein": max(0.0, round(float(updates.get("protein", existing.get("protein", 0))), 1)),
            "fat": max(0.0, round(float(updates.get("fat", existing.get("fat", 0))), 1)),
            "carbs": max(0.0, round(float(updates.get("carbs", existing.get("carbs", 0))), 1)),
            "memo": str(updates.get("memo", existing.get("memo", ""))),
        }
        ref.update(new_data)
        return ref.get().to_dict()

    def delete_meal(self, meal_id: str, user_id: str = "default") -> bool:
        ref = self._meals_col(user_id).document(meal_id)
        snap = ref.get()
        if not snap.exists:
            return False
        doc = snap.to_dict() or {}
        img_path = str(doc.get("image_path", ""))
        ref.delete()
        if img_path.startswith("/api/images/") and self.bucket is not None:
            blob_name = Path(img_path[len("/api/images/"):]).name
            blob = self.bucket.blob(f"meals/{user_id}/{blob_name}")
            if blob.exists():
                blob.delete()
        return True

    def read_image(self, blob_name: str, user_id: str = "default") -> Optional[Tuple[bytes, str]]:
        if self.bucket is None:
            return None
        safe_name = Path(blob_name).name
        blob = self.bucket.blob(f"meals/{user_id}/{safe_name}")
        if not blob.exists():
            return None
        data = blob.download_as_bytes()
        mime = blob.content_type or "image/jpeg"
        return data, mime


def create_storage(base_dir: Path) -> StorageBackend:
    backend = os.environ.get("STORAGE_BACKEND", "sqlite").strip().lower()
    if backend == "gcp":
        project_id = os.environ.get("FIRESTORE_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT")
        bucket_name = os.environ.get("GCS_BUCKET", "").strip()
        return FirestoreGCSStorage(project_id=project_id, bucket_name=bucket_name)
    return SQLiteStorage(
        db_path=base_dir / "data" / "cal_snap.db",
        upload_dir=base_dir / "data" / "uploads",
    )
