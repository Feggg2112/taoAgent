@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "TAO_BIN=%USERPROFILE%\.tao-dev\bin"
if "%~1"=="clean" if not exist "%USERPROFILE%\.tao-dev" exit /b 0
if not exist "%TAO_BIN%\uv.exe" (
  powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $d=New-Item -Force -Type Directory -Path $env:TAO_BIN; $z=Join-Path $d 'uv.zip'; Invoke-WebRequest -UseBasicParsing 'https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip' -OutFile $z; if ((Get-FileHash -LiteralPath $z -Algorithm SHA256).Hash -ne '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f') { throw 'uv checksum mismatch' }; Expand-Archive -LiteralPath $z -DestinationPath $d -Force; Remove-Item -LiteralPath $z"
  if errorlevel 1 exit /b 1
)
if "%~1"=="clean" if "%~2"=="" goto clean
"%TAO_BIN%\uv.exe" run --no-project --script tools\dev.py %*
exit /b %errorlevel%

:clean
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $uv=Join-Path ([IO.Path]::GetTempPath()) (([guid]::NewGuid().ToString())+'.exe'); Copy-Item -LiteralPath (Join-Path $env:TAO_BIN 'uv.exe') -Destination $uv; try { & $uv run --no-project --script tools\dev.py clean; $code=$LASTEXITCODE } finally { Remove-Item -LiteralPath $uv }; exit $code"
exit /b %errorlevel%
