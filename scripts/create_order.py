import os

import httpx
from dotenv import load_dotenv

load_dotenv()

response = httpx.post(
    "https://api.razorpay.com/v1/orders",
    auth=(os.environ["RAZORPAY_KEY_ID"], os.environ["RAZORPAY_KEY_SECRET"]),
    json={"amount": 500000, "currency": "INR", "receipt": "INV-0001"},
)
print(response.status_code)
print(response.text)