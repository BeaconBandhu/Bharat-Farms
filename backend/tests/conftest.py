import os
import sys
import tempfile
from pathlib import Path

# Isolated settings: never touch the developer's .env keys or database.
os.environ.update(
    DATABASE_URL=f"sqlite:///{Path(tempfile.mkdtemp()) / 'test.db'}",
    OPENAI_API_KEY="", DATA_GOV_IN_API_KEY="", OPENWEATHER_API_KEY="", AGRO_API_KEY="", KINDWISE_API_KEY="",
    OPENAI_STT_MODEL="gpt-transcribe", OPENAI_CHAT_MODEL="gpt-6-luna", OPENAI_VISION_MODEL="gpt-6-luna",
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
