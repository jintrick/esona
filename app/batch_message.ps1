param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("missing_python", "finish")]
    [string]$Action,

    [Parameter(Mandatory = $true)]
    [ValidateSet("trial_start", "access_import", "access_probe")]
    [string]$Batch,

    [Parameter(Mandatory = $true)]
    [string]$LogPath,

    [int]$ExitCode = 0
)

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8NoBom

$labels = @{
    "trial_start"      = "アプリの起動準備・起動 (trial_start)"
    "access_import"    = "Access帳票移行"
    "access_probe"     = "Access読み取りの調査"
}
$failMessages = @{
    "trial_start"      = "アプリを起動できませんでした。記録ファイルを開発担当に渡してください。"
    "access_import"    = "移行を完了できませんでした。記録ファイルを開発担当に渡してください。"
    "access_probe"     = "読めなかった表があります。記録ファイルを開発担当に渡してください。"
}

if ($Action -eq "missing_python") {
    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $lines = @(
        "=== $stamp $($labels[$Batch]) ==="
        "[エラー] Python 3.12 が見つかりません。"
        "失敗段階: Python 3.12 の確認"
        "エラー種別: PythonNotFound"
        "エラー詳細: py -3.12 コマンドが見つかりません。Python 3.12 の導入状態を確認してください。"
    )
    $prefix = ""
    if ((Test-Path -LiteralPath $LogPath) -and ((Get-Item -LiteralPath $LogPath).Length -gt 0)) {
        $prefix = [Environment]::NewLine
    }
    $text = $prefix + ($lines -join [Environment]::NewLine) + [Environment]::NewLine
    [System.IO.File]::AppendAllText($LogPath, $text, $utf8NoBom)
    [Console]::WriteLine("[エラー] Python 3.12 が見つかりません。記録ファイルを開発担当に渡してください。")
    [Console]::WriteLine("")
    [Console]::WriteLine("記録ファイル: $LogPath")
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
[Console]::WriteLine("記録ファイル: $LogPath")
