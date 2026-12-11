$envPath = Join-Path -Path $PSScriptRoot -ChildPath "..\.env"
$envPath = Resolve-Path -Path $envPath -ErrorAction SilentlyContinue
if (-not $envPath) {
    $envPath = Join-Path -Path $PSScriptRoot -ChildPath "..\.env"
}

Write-Host "=== PaperPlotxyAgent API Key Configuration ===" -ForegroundColor Cyan
Write-Host "This script will create/edit the .env file with your API keys." -ForegroundColor Yellow
Write-Host "Keys are stored locally and never transmitted outside this machine.`n" -ForegroundColor Yellow

$deepseek = Read-Host -Prompt "Enter your DeepSeek API Key (or press Enter to skip)"
$kimi = Read-Host -Prompt "Enter your Kimi API Key (or press Enter to skip)"

$lines = @()
if (Test-Path $envPath) {
    $existing = Get-Content $envPath
    $foundDeepSeek = $false
    $foundKimi = $false
    foreach ($line in $existing) {
        if ($line -match "^DEEPSEEK_API_KEY=") {
            if ($deepseek) {
                $lines += "DEEPSEEK_API_KEY=$deepseek"
            }
            $foundDeepSeek = $true
        } elseif ($line -match "^KIMI_API_KEY=") {
            if ($kimi) {
                $lines += "KIMI_API_KEY=$kimi"
            }
            $foundKimi = $true
        } else {
            $lines += $line
        }
    }
    if (-not $foundDeepSeek -and $deepseek) {
        $lines += "DEEPSEEK_API_KEY=$deepseek"
    }
    if (-not $foundKimi -and $kimi) {
        $lines += "KIMI_API_KEY=$kimi"
    }
} else {
    if ($deepseek) {
        $lines += "DEEPSEEK_API_KEY=$deepseek"
    }
    if ($kimi) {
        $lines += "KIMI_API_KEY=$kimi"
    }
}

if ($lines.Count -gt 0) {
    $lines | Set-Content $envPath -Encoding UTF8
    Write-Host "`n.env written to: $envPath" -ForegroundColor Green
} else {
    Write-Host "`nNo keys provided. .env not modified." -ForegroundColor Yellow
}

if ($deepseek) {
    Write-Host "DeepSeek API Key: configured" -ForegroundColor Green
} else {
    Write-Host "DeepSeek API Key: skipped" -ForegroundColor Red
}

if ($kimi) {
    Write-Host "Kimi API Key: configured" -ForegroundColor Green
} else {
    Write-Host "Kimi API Key: skipped" -ForegroundColor Red
}

Write-Host "`nRun this script again to update keys." -ForegroundColor Cyan
