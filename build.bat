@echo off
chcp 65001 >nul
echo ==========================================
echo    TEGG Touch 蛋挞 (PyQt6) - 打包构建
echo ==========================================
echo.

cd /d "%~dp0"

:: ── 从 constants.py 读取版本号 ──
for /f %%v in ('python _version.py') do set VER=%%v
if "%VER%"=="" (
    echo ✗ 无法读取版本号！请检查 core/constants.py
    pause
    exit /b 1
)
echo    版本号: v%VER%
echo.

echo [1/5] 安装依赖...
python -m pip install -r requirements.txt pyinstaller >nul 2>&1
echo      √ 依赖已就绪
echo.

echo [2/5] 清理旧的打包文件...
rmdir /s /q build 2>nul
rmdir /s /q dist 2>nul
echo      √ 已清理
echo.

echo [3/5] PyInstaller 打包 (--onedir)...
echo -------------------------------------------------------
python -m PyInstaller teggtouch.spec --clean
echo -------------------------------------------------------
echo.

if not exist "dist\TEGGTouch\TEGGTouch.exe" (
    echo ✗ 打包失败！请检查上方错误信息。
    pause
    exit /b 1
)

echo [4/5] 复制数据文件到发布目录...
set OUT=dist\TEGGTouch

:: 资源文件 (只读)
xcopy /E /I /Y "assets"  "%OUT%\assets"  >nul
xcopy /E /I /Y "locales" "%OUT%\locales" >nul
:: AI 接入: 给用户 AI 软件安装的技能 (设置 → AI 接入 → 安装技能)
xcopy /E /I /Y "skills"  "%OUT%\skills"  >nul

:: 语音模型 (用户可管理)
xcopy /E /I /Y "models\vosk" "%OUT%\models\vosk" >nul

:: 不复制开发机 settings：可能含 agent.json 密钥及运行缓存。
:: 缺少此目录时，程序从内置默认值初始化用户设置。
if not exist "%OUT%\settings" mkdir "%OUT%\settings"

:: 默认方案模板
if not exist "%OUT%\core" mkdir "%OUT%\core"
copy /Y "core\default_profile.json" "%OUT%\core\" >nul

:: 预置配置方案 (首次运行的默认方案集)
xcopy /E /I /Y "profiles" "%OUT%\profiles" >nul

echo      √ 数据文件已复制
echo.

:: ── 重命名为带版本号的文件夹 ──
set VOUT=dist\TEGGTouch_v%VER%
if exist "%VOUT%" rmdir /s /q "%VOUT%"
rename "dist\TEGGTouch" "TEGGTouch_v%VER%"
set OUT=%VOUT%

echo [5/5] 验证产物...
python scripts\check_release_config.py "%OUT%"
if errorlevel 1 (
    echo ✗ 发布配置检查失败，停止打包。
    exit /b 1
)
echo      - TEGGTouch.exe
if exist "%OUT%\TEGGTouch-mcp.exe" (echo      - TEGGTouch-mcp.exe √) else (echo      - TEGGTouch-mcp.exe ✗)
if exist "%OUT%\skills"         (echo      - skills         √) else (echo      - skills         ✗)
if exist "%OUT%\locales"        (echo      - locales        √) else (echo      - locales        ✗)
if exist "%OUT%\assets"         (echo      - assets         √) else (echo      - assets         ✗)
if exist "%OUT%\settings"       (echo      - settings       √) else (echo      - settings       ✗)
if exist "%OUT%\models\vosk"       (echo      - models/vosk       √) else (echo      - models/vosk       ✗)
if exist "%OUT%\core\default_profile.json" (echo      - default_profile √) else (echo      - default_profile ✗)
if exist "%OUT%\profiles"       (echo      - profiles       √) else (echo      - profiles       ✗)
echo.

:: ── 关键依赖 smoke test (退出码非 0 直接中止打包流程, 别让 v0.3.0 vgamepad DLL 漏装事故重演) ──
echo [smoke] 检查打包产物关键依赖...
python smoke_test_build.py "%OUT%"
if errorlevel 1 (
    echo.
    echo ==========================================
    echo    ✗ 打包失败 — Smoke test 未通过
    echo ==========================================
    echo 请按上方提示修复 spec, 然后重新 build
    pause
    exit /b 1
)
echo.

echo ==========================================
echo    ★ 打包完成！ v%VER% ★
echo ==========================================
echo.
echo 发布目录: %OUT%\
echo 主程序:   %OUT%\TEGGTouch.exe
echo.
echo 提示: 运行 pack_release.bat 可生成 ZIP 发布包
echo.
pause
