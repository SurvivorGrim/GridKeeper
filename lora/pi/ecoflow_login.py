"""Logs in to EcoFlow once and saves only the account's user ID, which the panel asks for over Bluetooth.
Your email and password go to api.ecoflow.com and nowhere else, and are not stored or printed."""
import base64, getpass, json, sys, urllib.error, urllib.request
from lora_hub import save

def login(email, password):
    body = {"scene": "IOT_APP", "appVersion": "1.0.0", "password": base64.b64encode(password.encode()).decode(),
            "oauth": {"bundleId": "com.ef.EcoFlow"}, "userType": "ECOFLOW", "email": email}
    req = urllib.request.Request("https://api.ecoflow.com/auth/login", json.dumps(body).encode(),
                                 {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r: got = json.load(r)
    if str(got.get("code")) != "0": sys.exit(f"EcoFlow said no: {got.get('message', 'unknown reason')}. Nothing was saved.")
    return str(got["data"]["user"]["userId"])

if __name__ == "__main__":
    if not sys.stdin.isatty(): sys.exit("Run this in a terminal")
    email = input("EcoFlow email: ").strip()
    password = getpass.getpass("EcoFlow password (won't show as you type): ")
    try: user = login(email, password)
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e: sys.exit(f"Couldn't log in ({type(e).__name__}: {e}). Nothing was saved.")
    if not user.isdigit(): print("Note: the ID isn't a plain number, which is unusual.")
    save("ecoflow.json", {"user_id": user})
    print("Done. The user ID is saved on the Pi, and your password was not kept.")
