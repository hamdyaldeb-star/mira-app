@echo off
cd /d "%~dp0"
echo ==== 1) identity ====
git config --global user.name "Hamdy Aldeb"
git config --global user.email "hamdyaldeb@gmail.com"
echo ==== 2) remote ====
git remote remove origin >nul 2>&1
git remote add origin https://github.com/hamdyaldeb-star/mira-app.git
git remote -v
echo ==== 3) stage ====
git add .
echo ==== 4) commit ====
git commit -m "Mira v3.2.1"
echo ==== 5) push ====
git push -f origin main
echo.
echo ==== DONE / FINISHED (read above) ====
pause
