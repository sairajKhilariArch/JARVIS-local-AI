# Install Maya 2 Native for JARVIS (separate Python 3.12 environment).
# Run from the project root:  powershell -File maya_engine/install_maya.ps1
# Piper and the main .venv are not touched. Downloads come from PyPI,
# download.pytorch.org (cu128) and Hugging Face (official weights).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

Write-Host "1/4 Python 3.12 (uv-managed, isolated)"
uv python install 3.12

Write-Host "2/4 Environment at maya_engine/.venv"
if (-not (Test-Path "maya_engine/.venv")) {
    uv venv --python 3.12 maya_engine/.venv
}

Write-Host "3/4 Maya engine source (official GitHub)"
if (-not (Test-Path "maya_engine/src/maya2-native")) {
    New-Item -ItemType Directory -Force maya_engine/src | Out-Null
    git clone --depth 1 https://github.com/MayaResearch/maya2-native.git maya_engine/src/maya2-native
}

Write-Host "4/4 Dependencies (torch 2.8 cu128 + Maya pins)"
$env:VIRTUAL_ENV = (Resolve-Path maya_engine/.venv).Path
uv pip install `
    --index-url https://pypi.org/simple `
    --extra-index-url https://download.pytorch.org/whl/cu128 `
    "torch==2.8.0" "torchaudio==2.8.0" `
    "transformers==5.6.2" "tokenizers>=0.22,<0.23" `
    "numpy>=2.0" "scipy>=1.13" "soundfile>=0.12" `
    "speechbrain==1.1.2" "huggingface_hub>=1.0" `
    "safetensors>=0.6" "pyyaml>=6.0" "aiohttp>=3.10"

Write-Host ""
Write-Host "Done. First run downloads the official weights"
Write-Host "(about 5 GB) from huggingface.co/maya-research/maya2-native"
Write-Host "into the Hugging Face cache. Then start the service with:"
Write-Host "  maya_engine/.venv/Scripts/python.exe maya_engine/maya_service.py"
