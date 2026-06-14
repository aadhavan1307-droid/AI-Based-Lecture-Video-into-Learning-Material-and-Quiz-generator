# Generate PDF/DOCX from Markdown documentation
# Run: powershell -ExecutionPolicy Bypass -File generate_pdf.ps1

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Documentation PDF/DOCX Generator (PowerShell)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# Check if pandoc is installed
try {
    $pandocVersion = pandoc --version 2>$null
    if ($?) {
        Write-Host "✅ Pandoc found" -ForegroundColor Green
    }
} catch {
    Write-Host "❌ ERROR: Pandoc is not installed" -ForegroundColor Red
    Write-Host ""
    Write-Host "Install Pandoc using one of these methods:" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Windows (Chocolatey):" -ForegroundColor Yellow
    Write-Host "  choco install pandoc miktex" -ForegroundColor Gray
    Write-Host ""
    Write-Host "Windows (Manual):" -ForegroundColor Yellow
    Write-Host "  Download from: https://pandoc.org/installing.html" -ForegroundColor Gray
    Write-Host ""
    exit 1
}

Write-Host ""

# Check if markdown file exists
$mdFile = "COMPREHENSIVE_DOCUMENTATION.md"
if (-not (Test-Path $mdFile)) {
    Write-Host "❌ ERROR: $mdFile not found" -ForegroundColor Red
    exit 1
}

# Menu
Write-Host "What would you like to generate?" -ForegroundColor Cyan
Write-Host ""
Write-Host "1. PDF only"
Write-Host "2. DOCX only"
Write-Host "3. Both PDF and DOCX"
Write-Host ""
$choice = Read-Host "Enter choice (1-3)"

function Generate-PDF {
    Write-Host ""
    Write-Host "📄 Generating PDF..." -ForegroundColor Cyan
    
    $params = @(
        $mdFile,
        "-o", "COMPREHENSIVE_DOCUMENTATION.pdf",
        "--toc",
        "--number-sections",
        "-V", "geometry:margin=1in",
        "-V", "documentclass=article",
        "-V", "linestretch=1.5"
    )
    
    & pandoc $params
    
    if ($LASTEXITCODE -eq 0) {
        $file = Get-Item "COMPREHENSIVE_DOCUMENTATION.pdf"
        $size = "{0:N1} MB" -f ($file.Length / 1MB)
        Write-Host "✅ Success! PDF created" -ForegroundColor Green
        Write-Host "📊 File size: $size" -ForegroundColor Green
        Write-Host "📁 Location: $(Get-Location)\COMPREHENSIVE_DOCUMENTATION.pdf" -ForegroundColor Green
    } else {
        Write-Host "❌ PDF generation failed" -ForegroundColor Red
    }
}

function Generate-DOCX {
    Write-Host ""
    Write-Host "📄 Generating DOCX..." -ForegroundColor Cyan
    
    $params = @(
        $mdFile,
        "-o", "COMPREHENSIVE_DOCUMENTATION.docx",
        "--toc",
        "--number-sections"
    )
    
    & pandoc $params
    
    if ($LASTEXITCODE -eq 0) {
        $file = Get-Item "COMPREHENSIVE_DOCUMENTATION.docx"
        $size = "{0:N1} MB" -f ($file.Length / 1MB)
        Write-Host "✅ Success! DOCX created" -ForegroundColor Green
        Write-Host "📊 File size: $size" -ForegroundColor Green
        Write-Host "📁 Location: $(Get-Location)\COMPREHENSIVE_DOCUMENTATION.docx" -ForegroundColor Green
    } else {
        Write-Host "❌ DOCX generation failed" -ForegroundColor Red
    }
}

# Execute based on choice
switch ($choice) {
    "1" { Generate-PDF }
    "2" { Generate-DOCX }
    "3" { 
        Generate-PDF
        Generate-DOCX
    }
    default {
        Write-Host "❌ Invalid choice" -ForegroundColor Red
        exit 1
    }
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Done!" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""
