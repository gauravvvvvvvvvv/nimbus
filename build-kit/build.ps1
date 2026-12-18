# Freefall Windows one-click build. Run BUILD.bat.
# Installs missing toolchain pieces, builds the shell exe + MSI,
# copies results to Desktop\Freefall-build and opens that folder.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$shell = Join-Path $root "shell"
$log = Join-Path $root "build.log"
Start-Transcript -Path $log -Force | Out-Null
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Winget($id, $extra = @()) {
    Write-Host "Installing $id ..."
    winget install --id $id -e --accept-source-agreements --accept-package-agreements @extra
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}
try {
    if (-not (Have winget)) { throw "winget not found. Update App Installer from Microsoft Store, then rerun." }
    if (-not (Have node))   { Winget "OpenJS.NodeJS.LTS" }
    if (-not (Have cargo))  { Winget "Rustlang.Rustup" }
    if (Have rustup) { rustup default stable-msvc }
    $cl = Get-ChildItem "C:\Program Files (x86)\Microsoft Visual Studio" -Recurse -Filter cl.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cl) {
        Winget "Microsoft.VisualStudio.2022.BuildTools" @("--override",
          "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended")
    }
    Set-Location $shell
    Write-Host "Installing frontend deps ..."
    npm install --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
    # esbuild postinstall may be blocked by npm allowScripts policy
    npm install-scripts approve esbuild 2>$null
    Write-Host "Building frontend ..."
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }
    if (-not (Test-Path "dist\index.html")) { throw "dist\index.html missing after frontend build" }
    Write-Host "Building Freefall exe + MSI (first build takes a while) ..."
    npx tauri build
    if ($LASTEXITCODE -ne 0) { throw "tauri build failed" }
    Get-Process Freefall -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Milliseconds 500
    $out = Join-Path $env:USERPROFILE "Desktop\Freefall-build"
    New-Item -ItemType Directory -Force $out | Out-Null
    Copy-Item "src-tauri\target\release\freefall-windows-shell.exe" "$out\Freefall.exe" -Force
    New-Item -ItemType Directory -Force "$out\agent" | Out-Null
    Copy-Item "src-tauri\agent\*.py" "$out\agent\" -Force
    Get-ChildItem "src-tauri\target\release\bundle\msi\*.msi" | Copy-Item -Destination $out -Force
    Write-Host ""
    Write-Host "DONE. Freefall.exe and the MSI are in $out"
    Write-Host "Run the MSI to install, or Freefall.exe directly."
    # No firewall rule: relay agent dials out, agent binds localhost.
    explorer $out
} catch {
    Write-Host ""
    Write-Host "BUILD FAILED: $_"
    Write-Host "Send Muse the build.log next to BUILD.bat"
} finally {
    Stop-Transcript | Out-Null
    Read-Host "Press Enter to close"
}
