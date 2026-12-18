param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("missing_python", "finish")]
    [string]$Action,

    [Parameter(Mandatory = $true)]
    [ValidateSet("production_start", "trial_start", "access_import", "access_probe", "imedic_check", "imedic_switch", "rename_app_db", "backup_setup", "restore", "update")]
    [string]$Batch,

    [Parameter(Mandatory = $false)]
    [AllowEmptyString()]
    [string]$LogPath = "",

    [int]$ExitCode = 0
)

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8NoBom

if ($Batch -eq "update") {
    $facilityEnv = Join-Path (Split-Path -Parent $PSScriptRoot) "facility.env"
    $targetDir = ""
    if (Test-Path -LiteralPath $facilityEnv) {
        foreach ($line in [System.IO.File]::ReadAllLines($facilityEnv, $utf8NoBom)) {
            if ($line -match '^\s*FACILITY_INSTALL_DIR\s*=\s*(.+)$') {
                $targetDir = $matches[1].Trim().Trim([char]39, [char]34)
                break
            }
        }
    }
    if ($targetDir -and (Test-Path -LiteralPath $targetDir -PathType Container)) {
        $LogPath = Join-Path $targetDir "esona.log"
    } else {
        $LogPath = ""
    }
}

$labels = @{
    "production_start" = "アプリ起動（本番）"
    "trial_start"      = "アプリ起動"
    "access_import"    = "Access帳票移行"
    "access_probe"     = "Access読み取りの調査"
    "imedic_check"     = "i-MEDIC データベースの調査"
    "imedic_switch"    = "i-MEDIC の読み先の切り替え"
    "rename_app_db"    = "施設DBの名前の変更"
    "backup_setup"     = "バックアップの設定"
    "restore"          = "バックアップからの復元"
    "update"           = "esona の更新"
}
$failMessages = @{
    "production_start" = "起動を完了できませんでした。施設担当者にご相談ください。"
    "trial_start"      = "起動を完了できませんでした。施設担当者にご相談ください。"
    "access_import"    = "移行を完了できませんでした。記録ファイルを開発担当に渡してください。"
    "access_probe"     = "読めなかった表があります。記録ファイルを開発担当に渡してください。"
    "imedic_check"     = "調べられなかった項目があります。記録ファイルを開発担当に渡してください。"
    "imedic_switch"    = "読み先は変わっていません。上の説明を読むか、記録ファイルを開発担当に渡してください。"
    "backup_setup"     = "バックアップを設定できませんでした。上の説明を読むか、記録ファイルを開発担当に渡してください。"
    "restore"          = "復元を完了できませんでした。上の説明を読むか、記録ファイルを開発担当に渡してください。"
    "rename_app_db"    = "名前の変更を完了できませんでした。上の説明を読むか、記録ファイルを開発担当に渡してください。"
    "update"           = "更新を完了できませんでした。記録ファイルを開発担当に渡してください。"
}

if ($Action -eq "missing_python") {
    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    if ($Batch -in @("production_start", "trial_start")) {
        $errorMessage = "[エラー] アプリの起動に必要な環境が見つかりません。"
        $failureStage = "Python runtime discovery"
        $errorDetail = "py -3.12 command was not found. Install or repair Python 3.12."
    } else {
        $errorMessage = "[エラー] Python 3.12 が見つかりません。"
        $failureStage = "Python 3.12 の確認"
        $errorDetail = "py -3.12 コマンドが見つかりません。Python 3.12 の導入状態を確認してください。"
    }
    $lines = @(
        "=== $stamp $($labels[$Batch]) ==="
        $errorMessage
        "失敗段階: $failureStage"
        "エラー種別: PythonNotFound"
        "エラー詳細: $errorDetail"
    )
    $prefix = ""
    $logParent = if ($LogPath) { Split-Path -Parent $LogPath } else { "" }
    if ($LogPath -and $logParent -and (Test-Path -LiteralPath $logParent -PathType Container)) {
        if ((Test-Path -LiteralPath $LogPath) -and ((Get-Item -LiteralPath $LogPath).Length -gt 0)) {
            $prefix = [Environment]::NewLine
        }
        $text = $prefix + ($lines -join [Environment]::NewLine) + [Environment]::NewLine
        [System.IO.File]::AppendAllText($LogPath, $text, $utf8NoBom)
    }
    if ($Batch -in @("production_start", "trial_start")) {
        [Console]::WriteLine("[エラー] アプリの起動に必要な環境が見つかりません。施設担当者にご相談ください。")
    } else {
        [Console]::WriteLine("[エラー] Python 3.12 が見つかりません。記録ファイルを開発担当に渡してください。")
    }
    [Console]::WriteLine("")
    if ($Batch -in @("production_start", "trial_start")) {
        [Console]::WriteLine("解決しない場合は、このフォルダーの esona.log を担当者にお渡しください。")
    } elseif ($LogPath) {
        [Console]::WriteLine("記録ファイル: $LogPath")
    }
    exit 0
}

if ($ExitCode -ne 0) {
    if ($Batch -eq "access_import") {
        $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        $lines = @(
            "=== $stamp Access帳票移行プロセス ==="
            "[エラー] Access帳票移行を完了できませんでした。"
            "失敗段階: Python 3.12 の起動または実行"
            "エラー種別: AccessImportProcessExit"
            "エラー詳細: py -3.12 -u -m app.access_migration の終了コード=$ExitCode。Python側の記録に詳細が無い場合は、配布一式と依存関係を確認してください。"
        )
        $prefix = ""
        if ((Test-Path -LiteralPath $LogPath) -and ((Get-Item -LiteralPath $LogPath).Length -gt 0)) {
            $prefix = [Environment]::NewLine
        }
        $text = $prefix + ($lines -join [Environment]::NewLine) + [Environment]::NewLine
        [System.IO.File]::AppendAllText($LogPath, $text, $utf8NoBom)
    }
    [Console]::WriteLine("")
    [Console]::WriteLine("[エラー] $($failMessages[$Batch])")
}
[Console]::WriteLine("")
if ($Batch -in @("production_start", "trial_start")) {
    if ($ExitCode -eq 0) {
        [Console]::WriteLine("アプリを終了しました。次回も esona.bat から起動してください。")
    } else {
        [Console]::WriteLine("解決しない場合は、このフォルダーの esona.log を担当者にお渡しください。")
    }
} elseif ($LogPath) {
    [Console]::WriteLine("記録ファイル: $LogPath")
}
