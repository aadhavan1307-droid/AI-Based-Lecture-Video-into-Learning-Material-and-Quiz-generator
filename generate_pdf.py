#!/usr/bin/env python3
"""
Automatic PDF/DOCX generation from Markdown documentation.
Run: python generate_pdf.py
"""

import subprocess
import sys
import os
from pathlib import Path

def check_pandoc():
    """Check if pandoc is installed."""
    try:
        result = subprocess.run(['pandoc', '--version'], capture_output=True, text=True)
        if result.returncode == 0:
            return True
    except FileNotFoundError:
        return False
    return False

def install_pandoc():
    """Provide installation instructions for pandoc."""
    print("\n❌ Pandoc is not installed.\n")
    print("Install Pandoc using one of these methods:\n")
    print("Windows (Chocolatey):")
    print("  choco install pandoc miktex\n")
    print("Windows (Manual):")
    print("  Download from: https://pandoc.org/installing.html\n")
    print("macOS:")
    print("  brew install pandoc\n")
    print("Linux:")
    print("  sudo apt-get install pandoc texlive-latex-base\n")
    sys.exit(1)

def generate_pdf():
    """Generate PDF from Markdown."""
    md_file = Path("COMPREHENSIVE_DOCUMENTATION.md")
    pdf_file = Path("COMPREHENSIVE_DOCUMENTATION.pdf")
    
    if not md_file.exists():
        print(f"❌ Error: {md_file} not found in current directory")
        sys.exit(1)
    
    print(f"📄 Converting {md_file} to PDF...")
    print("⏳ This may take 30-60 seconds...\n")
    
    cmd = [
        'pandoc',
        str(md_file),
        '-o', str(pdf_file),
        '--toc',
        '--number-sections',
        '--pdf-engine=xelatex',
        '-V', 'geometry:margin=1in',
        '-V', 'documentclass=article',
        '-V', 'linestretch=1.5',
        '-V', 'colorlinks=true',
    ]
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if result.returncode == 0:
            file_size = pdf_file.stat().st_size / (1024 * 1024)
            print(f"✅ Success! PDF created: {pdf_file}")
            print(f"📊 File size: {file_size:.1f} MB")
            return True
        else:
            print(f"❌ Error during PDF generation:")
            print(result.stderr)
            return False
    except subprocess.TimeoutExpired:
        print("❌ PDF generation timed out (took more than 5 minutes)")
        return False
    except Exception as e:
        print(f"❌ Error: {e}")
        return False

def generate_docx():
    """Generate DOCX from Markdown."""
    md_file = Path("COMPREHENSIVE_DOCUMENTATION.md")
    docx_file = Path("COMPREHENSIVE_DOCUMENTATION.docx")
    
    if not md_file.exists():
        print(f"❌ Error: {md_file} not found in current directory")
        sys.exit(1)
    
    print(f"📄 Converting {md_file} to DOCX...")
    print("⏳ This may take 10-20 seconds...\n")
    
    cmd = [
        'pandoc',
        str(md_file),
        '-o', str(docx_file),
        '--toc',
        '--number-sections',
    ]
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode == 0:
            file_size = docx_file.stat().st_size / (1024 * 1024)
            print(f"✅ Success! DOCX created: {docx_file}")
            print(f"📊 File size: {file_size:.1f} MB")
            return True
        else:
            print(f"❌ Error during DOCX generation:")
            print(result.stderr)
            return False
    except subprocess.TimeoutExpired:
        print("❌ DOCX generation timed out")
        return False
    except Exception as e:
        print(f"❌ Error: {e}")
        return False

def main():
    """Main function."""
    print("\n" + "="*60)
    print("  📚 Documentation PDF/DOCX Generator")
    print("="*60 + "\n")
    
    # Check if pandoc is installed
    if not check_pandoc():
        install_pandoc()
    
    print("✅ Pandoc is installed\n")
    
    # Ask user what to generate
    print("What would you like to generate?\n")
    print("1. PDF only")
    print("2. DOCX only")
    print("3. Both PDF and DOCX")
    
    choice = input("\nEnter choice (1-3): ").strip()
    
    if choice == "1":
        generate_pdf()
    elif choice == "2":
        generate_docx()
    elif choice == "3":
        pdf_ok = generate_pdf()
        print()
        docx_ok = generate_docx()
        if pdf_ok and docx_ok:
            print("\n✅ Both PDF and DOCX generated successfully!")
    else:
        print("❌ Invalid choice")
        sys.exit(1)
    
    print("\n" + "="*60)
    print("  Generated files are ready!")
    print("="*60 + "\n")

if __name__ == "__main__":
    main()
