from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient
import os
import re
import logging
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("server")

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get('ADMIN_EMAILS', '').split(',') if e.strip()]
SUPER_ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get('SUPER_ADMIN_EMAILS', '').split(',') if e.strip()]
GENERAL_ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get('GENERAL_ADMIN_EMAILS', '').split(',') if e.strip()]
AUTH_SESSION_URL = "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
