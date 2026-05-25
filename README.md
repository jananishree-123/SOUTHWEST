# Southwest V3 - Stealth Scraper Architecture

Production-grade stealth scraping architecture using Playwright, TypeScript, fingerprint-generator, and fingerprint-injector.

## Architecture Highlights
- **Fingerprint Engine**: Generates highly realistic and randomized browser fingerprints (Canvas, WebGL, Fonts, Screen sizes).
- **Stealth Injection**: Dynamically injects fingerprint parameters at the lowest Playwright CDP level to bypass standard JS bot detections.
- **Session Manager**: True browser isolation. Each session has its own `userDataDir` for persistent cookies/storage and its own generated fingerprint.
- **Human Behavior**: Simulates curved mouse movements, reading delays, and realistic typing (variable speed and typos) to mimic human usage.
- **Detection Recovery**: Built-in logic to detect bot challenges (Cloudflare, Datadome, reCAPTCHA) and basic interactive recovery strategies.
- **Proxy Manager**: Manage rotating proxy pools to avoid IP bans.

## Setup & Execution

### Local Setup
1. **Install Dependencies**:
```bash
npm install
```

2. **Environment Variables**:
Copy the example config and adjust as needed:
```bash
cp .env.example .env
```
*(Ensure `PLAYWRIGHT_HEADLESS=false` if you want to watch the bot in action).*

3. **Development (Hot-Reloading)**:
```bash
npm run dev
```

4. **Production Build**:
```bash
npm run build
npm start
```

### Docker Setup
This repository includes a `Dockerfile` built on top of the official Microsoft Playwright image to ensure all system dependencies are met.

```bash
docker build -t southwest-v3 .
docker run -it southwest-v3
```

## Legacy System (stealth_browser)
The legacy Python version of the scraping engine remains in the `stealth_browser` directory. We are actively migrating core utilities from the Python architecture to this robust TypeScript/Playwright architecture.
