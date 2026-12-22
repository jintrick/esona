"""設定。接続情報は環境変数（または .env）から読む。コードに書かない。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def env_file(root: Path = ROOT) -> Path:
    """読む設定ファイル。施設の本番は、起動するバッチが ESONA_ENV_FILE で別のファイルを指す。"""
    configured = os.environ.get("ESONA_ENV_FILE", "").strip()
    return Path(configured) if configured else root / ".env"


load_dotenv(env_file())


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    user: str
    password: str
    name: str


def _db(prefix: str) -> DbSettings:
    name = os.environ.get(f"{prefix}_NAME", "")
    if not name:
        raise RuntimeError(f"環境変数 {prefix}_NAME が未設定です。.env.example を参照してください。")
    return DbSettings(
        host=os.environ.get(f"{prefix}_HOST", "127.0.0.1"),
        port=int(os.environ.get(f"{prefix}_PORT", "5432")),
        user=os.environ.get(f"{prefix}_USER", "postgres"),
        password=os.environ.get(f"{prefix}_PASSWORD", ""),
        name=name,
    )


def imedic_db() -> DbSettings:
    """i-MEDIC参照用DB（読み取り専用）。"""
    return _db("IMEDIC_DB")


def app_db() -> DbSettings:
    """独自データ用DB（読み書き）。"""
    settings = _db("APP_DB")
    imedic = imedic_db()
    if (settings.host, settings.port, settings.name) == (imedic.host, imedic.port, imedic.name):
        raise RuntimeError("独自データ用DBにi-MEDICのDBが指定されています。別のデータベースを指定してください。")
    return settings


SQL_DIR = ROOT / "sql"


def operator_max_age_hours() -> int:
    """i-MEDIC の操作ログで、何時間前までの操作を「いまその端末を使っている職員」とみなすか。"""
    return int(os.environ.get("OPERATOR_MAX_AGE_HOURS", "12"))


def client_ip_override() -> str | None:
    """開発用。アクセス元IPの代わりに使うIP（開発機では接続元が 127.0.0.1 になり、操作ログと照合できないため）。"""
    return os.environ.get("DEV_CLIENT_IP") or None


def environment_label() -> str:
    """画面に出す、本番ではないことの表示。施設で開発用に起動したときだけ値がある。"""
    return "開発用" if os.environ.get("ESONA_ENVIRONMENT") == "trial" else ""


def facility_name() -> str:
    """帳票に表示する施設名。未設定なら表示しない。"""
    return os.environ.get("FACILITY_NAME", "").strip()


def facility_tel() -> str:
    """帳票に表示する施設の電話番号。未設定なら表示しない。"""
    return os.environ.get("FACILITY_TEL", "").strip()


def facility_fax() -> str:
    """帳票に表示する施設の FAX 番号。未設定なら表示しない。"""
    return os.environ.get("FACILITY_FAX", "").strip()


def access_database_name() -> str:
    """旧 Access データベースのファイル名。"""
    return os.environ.get("ACCESS_DATABASE_NAME", "").strip()


def specified_disease_doctor_name() -> str:
    """特定疾患帳票で医師の操作ログが無い場合に使う初期値。"""
    return os.environ.get("SPECIFIED_DISEASE_DOCTOR_NAME", "").strip()


def access_anonymization_rules_path() -> Path | None:
    """施設側で管理する Access 匿名化ルール表のパス。"""
    value = os.environ.get("ACCESS_ANONYMIZATION_RULES_PATH", "").strip()
    return Path(value) if value else None


def daily_log_floors() -> dict[str, tuple[str, ...]]:
    """施設業務日誌と看護処置状況のフロア（フロア名 → そのフロアとして数える i-MEDIC の病棟名）。並びは設定の順。

    環境変数 DAILY_LOG_FLOORS に JSON で書く。未設定なら空。書き方が正しくなければ起動時でなく使うときに止める。
    """
    return parse_daily_log_floors(os.environ.get("DAILY_LOG_FLOORS", ""))


def parse_daily_log_floors(raw: str) -> dict[str, tuple[str, ...]]:
    """DAILY_LOG_FLOORS の文字を読む。アプリと一式作成（make_bundle）が同じ解釈を使う。書き方が誤りなら RuntimeError。"""
    raw = raw.strip()
    if not raw:
        return {}
    problem = "環境変数 DAILY_LOG_FLOORS の書き方が正しくありません: "
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise RuntimeError(problem + "JSON として読めません。") from error
    if not isinstance(data, dict):
        raise RuntimeError(problem + "フロア名と病棟名の一覧（JSON のオブジェクト）にしてください。")
    floors: dict[str, tuple[str, ...]] = {}
    seen: set[str] = set()
    for name, wards in data.items():
        if (not name.strip() or not isinstance(wards, list) or not wards
                or not all(isinstance(w, str) and w.strip() for w in wards)):
            raise RuntimeError(problem + f"「{name}」の病棟名は空でない文字の一覧にしてください。")
        for ward in wards:
            if ward in seen:
                raise RuntimeError(problem + f"病棟「{ward}」が複数のフロアにあります。")
            seen.add(ward)
        floors[name] = tuple(wards)
    return floors
