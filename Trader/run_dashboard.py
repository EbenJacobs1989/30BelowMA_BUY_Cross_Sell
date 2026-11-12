from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv
import truststore

load_dotenv(ROOT / ".env")
truststore.inject_into_ssl()

from trader.dashboard import main


if __name__ == "__main__":
    main(ROOT)