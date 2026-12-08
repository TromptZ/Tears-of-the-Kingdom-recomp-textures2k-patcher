@echo off
rem ===========================================================================
rem  Textures2K Patcher 2.0.0
rem  Created by Trompt.
rem
rem  Original 4K texture pack: HDPacks - not included and not redistributed.
rem  Bundled components: texconv.exe (Microsoft DirectXTex, MIT),
rem  txtg-cli.exe (TxtgSharp by Bladesaw Studios, AGPL-3.0) and the Python
rem  runtime. See README.txt and THIRD_PARTY_NOTICES.txt.
rem ===========================================================================
setlocal
title Textures2K Patcher 2.0.0 - by Trompt
cd /d "%~dp0"

"%~dp0python\python.exe" "%~dp0patcher.py" %*
set RC=%ERRORLEVEL%

rem keep the window open when the tool was started by double-click
if "%~1"=="" (
    echo.
    pause
)
exit /b %RC%
