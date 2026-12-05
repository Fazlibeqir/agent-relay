<# Builds dist\AgentRelay\AgentRelay.exe (a folder, fast to start) and dist\AgentRelay-windows-x64.zip. Needs Python 3 and an internet connection once
   (PyInstaller and the window library go into .build\venv-win, not into your system Python). The package includes the WebView2 bootstrapper. #>
$ErrorActionPreference = 'Stop'
$Kit = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Kit
$venv = '.build\venv-win\Scripts\python.exe'
$healthy = $false
if (Test-Path $venv) { & $venv -c "pass" 2>$null; $healthy = ($LASTEXITCODE -eq 0) }
if (-not $healthy) { python -m venv --clear .build\venv-win }
& $venv -m pip install --quiet --disable-pip-version-check pyinstaller pywebview segno tzdata pypdf
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
$bootstrapper = "$Kit\.build\MicrosoftEdgeWebview2Setup.exe"
if (-not (Test-Path -LiteralPath $bootstrapper)) {
	Invoke-WebRequest -Uri 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $bootstrapper -TimeoutSec 60
}
$signature = Get-AuthenticodeSignature -LiteralPath $bootstrapper
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(^|,\s*)CN=Microsoft Corporation(,|$)') {
	throw "Microsoft WebView2 bootstrapper signature verification failed"
}
if (-not (Test-Path "$Kit\VERSION")) {   # the release build writes it from the tag; a local build uses git, else 'dev'
	$v = (git describe --tags --always --dirty 2>$null)
	if (-not $v) { $v = 'dev' }
	Set-Content -LiteralPath "$Kit\VERSION" -Value $v.Trim().TrimStart('v') -Encoding ascii
}
if (Test-Path dist\AgentRelay) { Remove-Item dist\AgentRelay -Recurse -Force }
& $venv -m PyInstaller --noconfirm --onedir --noconsole --name AgentRelay --icon "$Kit\assets\agent-relay.ico" `
	--distpath dist --workpath .build\work --specpath .build `
	--paths dashboard `
	--add-data "$Kit\dashboard\index.html;." --add-data "$Kit\dashboard\providers.json;." --add-data "$Kit\dashboard\review.js;." `
	--add-data "$Kit\dashboard\dialogs.js;." --add-data "$Kit\dashboard\dialogs.css;." --add-data "$Kit\dashboard\phone.html;." --add-data "$Kit\dashboard\council.js;." --add-data "$Kit\dashboard\tests.js;." --add-data "$Kit\dashboard\storage.js;." --add-data "$Kit\dashboard\performance.js;." --add-data "$Kit\dashboard\reports.js;." --add-data "$Kit\VERSION;." `
	--add-data "$bootstrapper;." `
	--add-data "$Kit\template;template" --add-data "$Kit\relay.settings.example.json;." --add-data "$Kit\assets;assets" `
	--hidden-import appapi --hidden-import speech --hidden-import about --hidden-import appmenu --hidden-import osops --hidden-import planner --hidden-import customai --hidden-import existing --hidden-import digest --hidden-import reviewhistory --hidden-import appupdate --hidden-import services --hidden-import accounts --hidden-import launcher --hidden-import watchdog --hidden-import phone --hidden-import copilot_usage --hidden-import segno --collect-data tzdata `
	--collect-all webview `
	agent_relay_app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
if (Test-Path dist\AgentRelay-windows-x64.zip) { Remove-Item dist\AgentRelay-windows-x64.zip -Force }
Compress-Archive -Path dist\AgentRelay -DestinationPath dist\AgentRelay-windows-x64.zip
Write-Host "`nBuilt: $Kit\dist\AgentRelay\AgentRelay.exe and dist\AgentRelay-windows-x64.zip" -ForegroundColor Green
