@echo off
setlocal
cd /d "%~dp0"
set "GIT_CONFIG_COUNT=1"
set "GIT_CONFIG_KEY_0=safe.directory"
set "GIT_CONFIG_VALUE_0=*"
where git >nul 2>&1 || (
  echo Git isn't installed. Run this in a terminal, then open push.cmd again:
  echo   winget install --id Git.Git -e
  goto failed
)
git add -A || goto failed
git grep --cached -I -l -E "AIza[0-9A-Za-z_-]{30}|AQ\.[0-9A-Za-z_-]{30}|sk-ant-[0-9A-Za-z_-]{20}|gh[pousr]_[0-9A-Za-z]{30}" && (
  git reset -q
  echo.
  echo Nothing was pushed: the files above seem to contain an API key.
  goto failed
)
git diff --cached --quiet && goto push
git status --short
echo.
set "MSG="
set /p "MSG=What changed? (Enter for today's date) "
if defined MSG set "MSG=%MSG:"='%"
if not defined MSG set "MSG=Update %DATE%"
git commit -q -m "%MSG%" || goto failed
:push
git push -u origin main || goto failed
echo.
echo Pushed to https://github.com/SapientarchPrimus/mantrana
pause
exit /b 0
:failed
echo.
echo Not pushed. The reason is above.
pause
exit /b 1
