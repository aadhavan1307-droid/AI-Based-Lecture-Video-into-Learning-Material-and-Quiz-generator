@echo off
REM Generate PDF and DOCX from Markdown documentation
REM This script automates the conversion process on Windows

setlocal enabledelayedexpansion

echo.
echo ============================================================
echo   Documentation PDF Generator for Windows
echo ============================================================
echo.

REM Check if pandoc is installed
where pandoc >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo ERROR: Pandoc is not installed or not in PATH
    echo.
    echo Install Pandoc using Chocolatey:
    echo   choco install pandoc miktex
    echo.
    echo Or download from: https://pandoc.org/installing.html
    echo.
    pause
    exit /b 1
)

echo Pandoc found!
echo.

REM Check if markdown file exists
if not exist "COMPREHENSIVE_DOCUMENTATION.md" (
    echo ERROR: COMPREHENSIVE_DOCUMENTATION.md not found
    pause
    exit /b 1
)

echo What would you like to generate?
echo.
echo 1 - PDF only
echo 2 - DOCX only
echo 3 - Both PDF and DOCX
echo.

set /p choice="Enter choice (1-3): "

if "%choice%"=="1" goto PDF_ONLY
if "%choice%"=="2" goto DOCX_ONLY
if "%choice%"=="3" goto BOTH
goto INVALID

:PDF_ONLY
echo.
echo Generating PDF...
pandoc COMPREHENSIVE_DOCUMENTATION.md ^
  -o COMPREHENSIVE_DOCUMENTATION.pdf ^
  --toc ^
  --number-sections ^
  -V geometry:margin=1in ^
  -V documentclass=article
if %ERRORLEVEL% EQU 0 (
    echo SUCCESS: PDF created - COMPREHENSIVE_DOCUMENTATION.pdf
) else (
    echo ERROR: PDF generation failed
)
goto END

:DOCX_ONLY
echo.
echo Generating DOCX...
pandoc COMPREHENSIVE_DOCUMENTATION.md ^
  -o COMPREHENSIVE_DOCUMENTATION.docx ^
  --toc ^
  --number-sections
if %ERRORLEVEL% EQU 0 (
    echo SUCCESS: DOCX created - COMPREHENSIVE_DOCUMENTATION.docx
) else (
    echo ERROR: DOCX generation failed
)
goto END

:BOTH
echo.
echo Generating PDF...
pandoc COMPREHENSIVE_DOCUMENTATION.md ^
  -o COMPREHENSIVE_DOCUMENTATION.pdf ^
  --toc ^
  --number-sections ^
  -V geometry:margin=1in ^
  -V documentclass=article
if %ERRORLEVEL% EQU 0 (
    echo SUCCESS: PDF created - COMPREHENSIVE_DOCUMENTATION.pdf
) else (
    echo ERROR: PDF generation failed
)

echo.
echo Generating DOCX...
pandoc COMPREHENSIVE_DOCUMENTATION.md ^
  -o COMPREHENSIVE_DOCUMENTATION.docx ^
  --toc ^
  --number-sections
if %ERRORLEVEL% EQU 0 (
    echo SUCCESS: DOCX created - COMPREHENSIVE_DOCUMENTATION.docx
) else (
    echo ERROR: DOCX generation failed
)
goto END

:INVALID
echo ERROR: Invalid choice
goto END

:END
echo.
echo ============================================================
echo Done!
echo ============================================================
echo.
pause
