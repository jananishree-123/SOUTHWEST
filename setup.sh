#!/usr/bin/env bash
set -e
CYAN='\033[0;36m' GREEN='\033[0;32m' YELLOW='\033[1;33m' NC='\033[0m' BOLD='\033[1m'

echo -e "\n${CYAN}${BOLD}============================================================"
echo   "  SOUTHWEST FARE INTELLIGENCE SUITE v3.0.0"
echo   "  One-Click Setup (Linux/Mac)"
echo -e "============================================================${NC}\n"

# Python check
if ! command -v python3 &>/dev/null; then
    echo "  ERROR: python3 not found. Install Python 3.11+ first."
    exit 1
fi
echo -e "  ${GREEN}[OK]${NC} Python: $(python3 --version)"

# Venv
if [ ! -d "venv" ]; then
    echo "  Creating virtual environment..."
    python3 -m venv venv
fi
echo -e "  ${GREEN}[OK]${NC} Virtual environment ready"

# Activate
source venv/bin/activate

# Upgrade pip + install
echo "  Installing requirements (this may take a minute)..."
pip install --upgrade pip --quiet
pip install -r requirements.txt --quiet
echo -e "  ${GREEN}[OK]${NC} Requirements installed"

# Directories
mkdir -p data logs templates downloaded_files/ad_block
echo -e "  ${GREEN}[OK]${NC} Directories created"

# .env
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo -e "  ${GREEN}[OK]${NC} .env created — edit it with your settings"
else
    echo -e "  ${GREEN}[OK]${NC} .env already exists"
fi

echo -e "\n${CYAN}${BOLD}============================================================"
echo   "  Setup Complete!"
echo -e "============================================================${NC}\n"
echo "  Start the app:"
echo "    source venv/bin/activate && python main.py"
echo ""
echo "  CLI modes:"
echo "    python main.py --cli"
echo "    python main.py --batch"
echo "    python main.py --multi-date BOS MDW next_7_days"
echo ""
echo "  Create a client:"
echo "    python create_client.py create --name \"Acme Corp\" --tier business"
echo ""
echo -e "  Dashboard : ${CYAN}http://localhost:5000${NC}"
echo -e "  API Docs  : ${CYAN}http://localhost:8000/docs${NC}"
echo ""
