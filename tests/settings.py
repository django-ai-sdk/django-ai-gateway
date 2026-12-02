import os

from cryptography.fernet import Fernet

os.environ.setdefault("SECRET_KEY", "test-only")
os.environ.setdefault("GATEWAY_FERNET_KEYS", Fernet.generate_key().decode())

from demo.settings import *
