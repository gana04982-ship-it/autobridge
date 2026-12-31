@echo off
setlocal
set "ROOT_DIR=C:\edi"
if not "%~1"=="" set "ROOT_DIR=%~1"
if not exist "%ROOT_DIR%\outgoing" mkdir "%ROOT_DIR%\outgoing" || exit /b 1
if not exist "%ROOT_DIR%\archive\reviews" mkdir "%ROOT_DIR%\archive\reviews" || exit /b 1
echo Place copies for read-only review in "%ROOT_DIR%\outgoing"
echo Review summaries go to "%ROOT_DIR%\archive\reviews"
echo Nothing is forwarded. Keep production folders separate.
