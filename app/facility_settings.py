"""施設固有の設定（site/facility.env）のうち、一式から .env へ渡すキー。

準備処理は依存部品を入れる前に読み込まれるため、このモジュールは外部パッケージを import しない。
"""

FACILITY_SETTING_KEYS = (
    "DAILY_LOG_FLOORS", "FACILITY_NAME", "FACILITY_TEL", "FACILITY_FAX",
    "SPECIFIED_DISEASE_DOCTOR_NAME", "ACCESS_DATABASE_NAME",
)
