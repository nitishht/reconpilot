import os

import httpx
from dotenv import load_dotenv

load_dotenv()

key_id = os.environ["RAZORPAY_KEY_ID"]
key_secret = os.environ["RAZORPAY_KEY_SECRET"]

response = httpx.get(
    "https://api.razorpay.com/v1/orders",
    auth=(key_id, key_secret),
)
print(response.status_code)
print(response.text)