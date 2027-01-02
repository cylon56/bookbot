@echo off
rem Prepare a Windows computer for bookbot: Git, uv, bookbot, and a demo book in the browser.
rem It needs no administrator, and it can run again: what is there already stays. It stops at the first problem.
rem Each line does one thing, from top to bottom, with no jumps: this file has LF line ends, and Windows finds no label
rem in such a file. See "Claude Desktop App on Windows" in docs/setup-with-claude.md.
setlocal DisableDelayedExpansion

rem The release of bookbot that this file installs.
set "BOOKBOT_VERSION=0.8.1"

rem All of it goes under your user folder, and nothing into AppData: an app from the Windows store sees another AppData.
set "UV_PYTHON_INSTALL_DIR=%USERPROFILE%\.bookbot\python"
set "UV_TOOL_DIR=%USERPROFILE%\.bookbot\tools"
set "UV_TOOL_BIN_DIR=%USERPROFILE%\.local\bin"
set "UV_LINK_MODE=copy"
set "BOOKBOT=%USERPROFILE%\.local\bin\bookbot.exe"
set "DEMO=%USERPROFILE%\bookbot-demo"
set "SPEC=bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v%BOOKBOT_VERSION%"
set "TAKE=--source winget --scope user --accept-source-agreements --accept-package-agreements"
set "PARTS=--with-executables-from beancount,beanquery,fava"

rem Where the installers put their programs: this window does not know the new ones yet.
set "PATH=%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
set "PATH=%PATH%;%LOCALAPPDATA%\Programs\Git\cmd;%ProgramFiles%\Git\cmd"
cd /d "%USERPROFILE%"

echo.
echo Step 1 of 5: Git, which keeps each version of your books.
where git >nul 2>nul || winget install --id Git.Git -e %TAKE%
where git >nul 2>nul || (echo Git is missing. Get it from https://git-scm.com, then try again. & pause & exit /b 1)

echo.
echo Step 2 of 5: uv, which installs bookbot.
where uv >nul 2>nul || winget install --id astral-sh.uv -e %TAKE%
where uv >nul 2>nul || (echo uv is missing. See https://docs.astral.sh/uv, then try again. & pause & exit /b 1)

echo.
echo Step 3 of 5: bookbot %BOOKBOT_VERSION%. This can take some minutes.
set "HAVE="
"%BOOKBOT%" --version 2>nul | findstr /x /c:"bookbot %BOOKBOT_VERSION%" >nul && set "HAVE=yes"
if not defined HAVE uv tool install --force --python 3.13 %PARTS% "%SPEC%"
"%BOOKBOT%" --version 2>nul | findstr /x /c:"bookbot %BOOKBOT_VERSION%" >nul && set "HAVE=yes"
if not defined HAVE (echo bookbot could not be installed. Is this computer online? & pause & exit /b 1)

echo.
echo Step 4 of 5: a demo book with invented data, in "%DEMO%".
if not exist "%DEMO%\books.yaml" "%BOOKBOT%" init "%DEMO%" --household --demo
if not exist "%DEMO%\books.yaml" (echo The demo could not be made in that folder. & pause & exit /b 1)
if not exist "%DEMO%\.git" git -C "%DEMO%" init -q
git -C "%DEMO%" config user.name "bookbot demo"
git -C "%DEMO%" config user.email "demo@example.com"
git -C "%DEMO%" rev-parse -q --verify HEAD >nul 2>nul || git -C "%DEMO%" add -A
git -C "%DEMO%" rev-parse -q --verify HEAD >nul 2>nul || git -C "%DEMO%" commit -q -m "bookbot demo"
git -C "%DEMO%" rev-parse -q --verify HEAD >nul 2>nul || (echo Git did not save the demo. & pause & exit /b 1)

echo.
echo Step 5 of 5: opening the demo in your browser.
"%BOOKBOT%" open --root "%DEMO%" || (echo The demo did not open. To see why, run: bookbot doctor & pause & exit /b 1)

echo.
echo Done. The demo is open in your browser. Nothing in it is yours, so press what you like.
exit /b 0
