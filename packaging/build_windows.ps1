# NuriGuard Windows 빌드 스크립트 (로컬 PC 용)
# 사전 준비: Python 3.12 (python.org), Visual Studio Build Tools(C++), CMake, Inno Setup 6
# 사용 예:
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1            # OCR 포함, sLLM 모델 제외
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 -WithLlm   # 기본 sLLM(약 1.1GB) 포함
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 -LlmUrl https://.../my-model.gguf
param(
    [switch]$WithLlm,
    [string]$LlmUrl = "",
    [switch]$SkipLlamaBuild,
    [switch]$SkipInstaller
)
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

if (-not (Test-Path ".venv-build")) { python -m venv .venv-build }
. .\.venv-build\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
python -m pip install --no-deps rapidocr==3.9.2

if (-not $SkipLlamaBuild) {
    # 평가 PC 호환성을 위해 AVX2 기준으로 빌드 (빌드 PC 의 최신 명령어(AVX-512 등)를 쓰지 않음)
    $env:CMAKE_ARGS = "-DGGML_NATIVE=OFF -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_AVX512=OFF -DGGML_OPENMP=OFF"
    python -m pip install llama-cpp-python==0.3.35 --no-binary llama-cpp-python --no-cache-dir
}

$dl = @("--ocr")
if ($WithLlm) { $dl += "--llm" }
if ($LlmUrl) { $dl += @("--llm-url", $LlmUrl) }
python packaging\download_models.py @dl

# Edge 를 쓸 수 없는 PC 대비 동봉용 Chromium (NURIGUARD_BUNDLE_BROWSER=0 이면 동봉 안 함)
if ($env:NURIGUARD_BUNDLE_BROWSER -ne "0") { python -m playwright install chromium-headless-shell }

python -m pytest -q
python -m PyInstaller packaging\nuriguard.spec --noconfirm --clean
python packaging\postbuild.py

$ver = (python -c "import nuriguard; print(nuriguard.__version__)").Trim()
$suffix = if ($WithLlm -or $LlmUrl) { "" } else { "-lite" }
New-Item -ItemType Directory -Force installer_output | Out-Null
Compress-Archive -Path dist\NuriGuard -DestinationPath "installer_output\NuriGuard-portable-$ver$suffix.zip" -Force

if (-not $SkipInstaller) {
    $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
    if (-not (Test-Path $iscc)) { $iscc = "$env:ProgramFiles\Inno Setup 6\ISCC.exe" }
    & $iscc "/DAppVersion=$ver" "/DSuffix=$suffix" packaging\installer.iss
}
Write-Host "완료: installer_output 폴더를 확인하세요."
