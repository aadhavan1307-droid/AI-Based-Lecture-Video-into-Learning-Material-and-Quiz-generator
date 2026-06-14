#!/bin/bash
# Generate PDF and DOCX from Markdown documentation on Linux/macOS

echo ""
echo "============================================================"
echo "  Documentation PDF/DOCX Generator"
echo "============================================================"
echo ""

# Check if pandoc is installed
if ! command -v pandoc &> /dev/null; then
    echo "❌ ERROR: Pandoc is not installed"
    echo ""
    echo "Install Pandoc using one of these commands:"
    echo ""
    echo "macOS:"
    echo "  brew install pandoc"
    echo ""
    echo "Linux (Ubuntu/Debian):"
    echo "  sudo apt-get install pandoc texlive-latex-base"
    echo ""
    echo "Then run this script again."
    echo ""
    exit 1
fi

echo "✅ Pandoc found"
echo ""

# Check if markdown file exists
if [ ! -f "COMPREHENSIVE_DOCUMENTATION.md" ]; then
    echo "❌ ERROR: COMPREHENSIVE_DOCUMENTATION.md not found"
    exit 1
fi

# Menu
echo "What would you like to generate?"
echo ""
echo "1. PDF only"
echo "2. DOCX only"
echo "3. Both PDF and DOCX"
echo ""
read -p "Enter choice (1-3): " choice

case $choice in
    1)
        echo ""
        echo "📄 Generating PDF..."
        pandoc COMPREHENSIVE_DOCUMENTATION.md \
          -o COMPREHENSIVE_DOCUMENTATION.pdf \
          --toc \
          --number-sections \
          -V geometry:margin=1in \
          -V documentclass=article \
          -V linestretch=1.5
        
        if [ $? -eq 0 ]; then
            size=$(du -h COMPREHENSIVE_DOCUMENTATION.pdf | cut -f1)
            echo "✅ Success! PDF created"
            echo "📊 File size: $size"
            echo "📁 Location: $(pwd)/COMPREHENSIVE_DOCUMENTATION.pdf"
        else
            echo "❌ PDF generation failed"
        fi
        ;;
    2)
        echo ""
        echo "📄 Generating DOCX..."
        pandoc COMPREHENSIVE_DOCUMENTATION.md \
          -o COMPREHENSIVE_DOCUMENTATION.docx \
          --toc \
          --number-sections
        
        if [ $? -eq 0 ]; then
            size=$(du -h COMPREHENSIVE_DOCUMENTATION.docx | cut -f1)
            echo "✅ Success! DOCX created"
            echo "📊 File size: $size"
            echo "📁 Location: $(pwd)/COMPREHENSIVE_DOCUMENTATION.docx"
        else
            echo "❌ DOCX generation failed"
        fi
        ;;
    3)
        echo ""
        echo "📄 Generating PDF..."
        pandoc COMPREHENSIVE_DOCUMENTATION.md \
          -o COMPREHENSIVE_DOCUMENTATION.pdf \
          --toc \
          --number-sections \
          -V geometry:margin=1in \
          -V documentclass=article \
          -V linestretch=1.5
        
        if [ $? -eq 0 ]; then
            size=$(du -h COMPREHENSIVE_DOCUMENTATION.pdf | cut -f1)
            echo "✅ PDF created ($size)"
        else
            echo "❌ PDF generation failed"
        fi
        
        echo ""
        echo "📄 Generating DOCX..."
        pandoc COMPREHENSIVE_DOCUMENTATION.md \
          -o COMPREHENSIVE_DOCUMENTATION.docx \
          --toc \
          --number-sections
        
        if [ $? -eq 0 ]; then
            size=$(du -h COMPREHENSIVE_DOCUMENTATION.docx | cut -f1)
            echo "✅ DOCX created ($size)"
        else
            echo "❌ DOCX generation failed"
        fi
        ;;
    *)
        echo "❌ Invalid choice"
        exit 1
        ;;
esac

echo ""
echo "============================================================"
echo "  Done!"
echo "============================================================"
echo ""
