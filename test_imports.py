from stealth_browser.utils.logger import logger
from stealth_browser.recovery.monitor import DetectionMonitor
from stealth_browser.captcha_solver import solve_captcha

def main():
    logger.info("Logger import OK")
    monitor = DetectionMonitor()
    logger.info(f"Monitor instance: {monitor}")
    result = solve_captcha("dummy_challenge")
    logger.info(f"Captcha solver returned: {result}")

if __name__ == "__main__":
    main()
