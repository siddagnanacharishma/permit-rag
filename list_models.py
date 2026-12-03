"""Prints the model IDs your Groq key can use.   Run: python list_models.py"""
import os

from dotenv import load_dotenv
from groq import Groq

load_dotenv()
key = os.getenv("GROQ_API_KEY")
if not key:
    raise SystemExit("GROQ_API_KEY not found. Check your .env file.")
for m in sorted(Groq(api_key=key).models.list().data, key=lambda m: m.id):
    print(m.id)
