import logging
import os
import tempfile
import time
from logging.handlers import RotatingFileHandler
from os import getenv

from dotenv import load_dotenv
from pyrogram import Client

botStartTime = time.time()

load_dotenv()

# Variables with safe defaults

api_id_str = getenv("API_ID")
api_id = int(api_id_str) if api_id_str else 0

api_hash = getenv("API_HASH")
bot_token = getenv("BOT_TOKEN")

database = getenv("DATABASE_PATH", "bot.db")

# Temporary working directories (system temp, created on start)
download_dir = os.path.join(tempfile.gettempdir(), "ENCODING-BOT", "downloads")
encode_dir = os.path.join(tempfile.gettempdir(), "ENCODING-BOT", "encodes")

# Stall timeout (seconds) and download retries — best settings, not configurable
stall_timeout = 60
download_retries = 1

owner_str = getenv("OWNER_ID")
owner = list(set(int(x) for x in owner_str.split())) if owner_str else []

# Allow non-owner users to use the bot (default: false — owner only)
allow_others = getenv("ALLOW_OTHERS", "false").strip().lower() in ("1", "true", "yes", "on")

data = []
# Max pending jobs in the queue before new ones are rejected
MAX_QUEUE = 50
pending_quality_videos = {}
download_progress = {}
encode_progress = {}
upload_progress = {}
# Live task registry: uid -> metadata, kept across download → encode → upload
# so /status can show a task even after it leaves the queue (data).
active_tasks = {}
downloading = False
encoding = False

PROGRESS = """
• {0} of {1}
• Speed: {2}
• ETA: {3}
"""

video_mimetype = [
    "video/x-flv",
    "video/mp4",
    "application/x-mpegURL",
    "video/MP2T",
    "video/3gpp",
    "video/quicktime",
    "video/x-msvideo",
    "video/x-wmv",
    "video/x-matroska",
    "video/webm",
    "video/x-m4v",
    "video/quicktime",
    "video/mpeg",
]


# Check Folder
if not os.path.isdir(download_dir):
    os.makedirs(download_dir, mode=0o700)
if not os.path.isdir(encode_dir):
    os.makedirs(encode_dir, mode=0o700)

if not os.path.isdir("VideoEncoder/utils/extras"):
    os.makedirs("VideoEncoder/utils/extras")

# the logging things
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%d-%b-%y %H:%M:%S",
    handlers=[
        RotatingFileHandler("VideoEncoder/utils/extras/logs.txt", backupCount=20, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)

logging.getLogger("pyrogram").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("aiosqlite").setLevel(logging.WARNING)
LOGGER = logging.getLogger(__name__)

# Client
app = Client(
    ":memory:",
    bot_token=bot_token,
    api_id=api_id,
    api_hash=api_hash,
    plugins={"root": os.path.join(__package__, "plugins")},
    sleep_threshold=30,
    max_concurrent_transmissions=16,
    workers=32,
    ipv6=False,
)
