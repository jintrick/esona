"""施設固有の設定（site/facility.env）のうち、一式から .env へ渡すキー。

準備処理は依存部品を入れる前に読み込まれるため、このモジュールは外部パッケージを import しない。
"""

FACILITY_SETTING_KEYS = (
    "DAILY_LOG_FLOORS", "FACILITY_NAME", "FACILITY_TEL", "FACILITY_FAX",
    "SPECIFIED_DISEASE_DOCTOR_NAME", "ACCESS_DATABASE_NAME",
)

# 更新バッチのコピー先。一式作成時に検証・同梱するが、.env へは渡さない。
FACILITY_INSTALL_DIR_KEY = "FACILITY_INSTALL_DIR"
